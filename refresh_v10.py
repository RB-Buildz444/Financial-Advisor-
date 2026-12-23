"""Read-only public market observation capture. Never backdate a forecast."""
import argparse,json,os,hashlib
import time
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from pathlib import Path
from datetime import datetime,timezone
from urllib.request import urlopen,Request
from advisor import data,v8,v9,v10,v11_expand
from validation_v10 import Archive

# Fixed prospective diagnostic: SPY 200-close trend, 80% exposure, next open-close only.
# Protocol is deliberately independent of ongoing strategy search.
PROTOCOL={'version':1,'freeze':'2026-12-17','instrument':'SPY','rule':'close_above_previous_200_close_mean',
          'exposure':.8,'round_trip_cost':.003,'forecast':'next_session_open_to_close'}

RELEASE_URL = 'https://api.github.com/repos/Johnbrick123/sp500-data/releases/tags/data'


class IncompleteRelease(ValueError):
    """Valid release file but no complete set of bars for the requested session."""


def retry_delay(exc, attempt):
    headers = exc.headers or {}
    retry = headers.get('Retry-After')
    exhausted = headers.get('X-RateLimit-Remaining') == '0'
    if exc.code == 403 and not (retry or exhausted or 'rate limit' in str(exc.reason).lower()):
        return None
    if exc.code not in (403, 429, 500, 502, 503, 504):
        return None
    waits = []
    try:
        if retry:
            waits.append(int(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp() - time.time())
        if exhausted and headers.get('X-RateLimit-Reset'):
            waits.append(int(headers['X-RateLimit-Reset']) - time.time() + 1)
    except (ValueError, TypeError, OverflowError):
        return None
    fallback = 60 if exc.code in (403, 429) else 2
    return max(1, max(waits, default=fallback * 2**attempt))


def fetch_release():
    req = Request(RELEASE_URL, headers={'User-Agent': 'FinancialAdvisorResearch/10',
                                       'Accept': 'application/vnd.github+json'})
    token = os.environ.get('GH_TOKEN')
    if token:
        # Keep the workflow credential off redirects and the separate asset download.
        req.add_unredirected_header('Authorization', 'Bearer ' + token)
    for attempt in range(3):
        try:
            with urlopen(req, timeout=30) as response:
                return json.load(response)
        except HTTPError as exc:
            wait = retry_delay(exc, attempt)
            if wait is None or wait > 120 or attempt == 2:
                raise
        except OSError:
            if attempt == 2:
                raise
            wait = 2 ** (attempt + 1)
        print(f'Retrying release metadata in {wait:.1f} seconds', flush=True)
        time.sleep(wait)


def report_status(output, status, message):
    v8.atomic_json(output.with_name('refresh-status.json'), status)
    print(message, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8') as summary:
            print(message, file=summary)


def main():
    p=argparse.ArgumentParser(); p.add_argument('--output',type=Path,required=True); p.add_argument('--remote',action='store_true')
    p.add_argument('--check-only',action='store_true',help='Validate the latest completed session without making a forecast')
    a=p.parse_args()
    status = {'status': 'unavailable', 'last_good_session': None}
    try:
        capture(a, status)
    except Exception as exc:
        last = status['last_good_session']
        status.update(status='stale' if last else 'unavailable', error=type(exc).__name__)
        report_status(a.output, status, f"Market refresh {status['status']}. Last verified session: {last or 'none verified'}. No forecast added.")
        raise
    source = status.get('source','public release')
    warning = ' Public release stale or unavailable.' if status.get('primary_error') else ''
    report_status(a.output, status, f"Market refresh {status['status']} for {status.get('session', 'pre-launch')} via {source}.{warning}")


def capture(a, status):
    import pandas as pd
    import pandas_market_calendars as mcal
    now=datetime.now(timezone.utc)
    schedule=mcal.get_calendar('NYSE').schedule(start_date=now.date()-pd.Timedelta(days=14),end_date=now.date()+pd.Timedelta(days=10))
    complete=schedule[schedule.market_close<now]
    if complete.empty: raise ValueError('No completed session')
    day=complete.index[-1].date().isoformat()
    status['session'] = day
    if day<=PROTOCOL['freeze']:
        status['status'] = 'not_started'
        print('Forward window has not started'); return
    nextday=next(d.date().isoformat() for d in schedule.index if d.date().isoformat()>day)
    primary = {'protocol':PROTOCOL,'record_type':'first_seen_market_observations'}
    backup = {'protocol':PROTOCOL,'record_type':'derived_observations_alpaca_iex'}
    enabled = bool(os.environ.get('V11_ALPACA_API_KEY') and os.environ.get('V11_ALPACA_API_SECRET'))
    # One session, one source. A later run must never replace the first decision.
    sources = [(primary, a.output)]
    backup_output = a.output.with_name('observations-alpaca-iex.json')
    if enabled or a.remote or backup_output.exists():
        sources.append((backup, backup_output))
    checkpoints = {}
    for identity, output in sources:
        archive = Archive(identity) if a.remote and not a.check_only else None
        old,_ = archive.read() if archive else (json.loads(output.read_text()) if output.exists() else None,None)
        if old and v9.checked(old)['identity'] != identity:
            raise ValueError('Unexpected observation archive')
        rows = dict(old['rows']) if old else {}
        checkpoints[identity['record_type']] = archive,rows,output
        if rows:
            status['last_good_session'] = max(max(rows),status['last_good_session'] or '')
        if day in rows and not a.check_only:
            status.update(status='already_observed',source=identity['record_type'])
            return
    try:
        bars, exposure, sha = public_prices(a.output, day, status)
        identity = primary
        fields = {'source_sha256':sha, 'bars':bars}
    except (IncompleteRelease, OSError) as exc:
        if not enabled:
            raise
        status.update(primary_error=type(exc).__name__,source='Alpaca IEX')
        print(f"Public release stale or unavailable ({type(exc).__name__}). Checking the separate research feed.")
        bars, exposure = backup_prices(now,day)
        identity = backup
        # Only the research decision and derived performance may leave the runner.
        fields = {'source':'alpaca_iex', 'validated_symbols':len(bars)}
    archive,rows,output = checkpoints[identity['record_type']]
    if a.check_only:
        status['status'] = 'verified_read_only'
        print(f'Verified {len(bars)} symbols and 201 SPY sessions. No forecast written.')
        return
    captured=datetime.now(timezone.utc)
    nextopen=schedule.loc[nextday,'market_open'].to_pydatetime()
    if captured>=nextopen: raise ValueError('Capture too late for prospective forecast')
    record={'session':day,'captured_at':captured.isoformat(),'protocol':v8.digest(PROTOCOL),
            'target_session':nextday,'exposure':exposure,**fields}
    previous=rows[max(rows)] if rows else None
    if previous and previous['target_session']==day and datetime.fromisoformat(previous['captured_at'])<schedule.loc[day,'market_open'].to_pydatetime():
        b=bars['SPY']; raw=b['close']/b['open']-1
        record['observed_prior_forecast']={'session':day,'net_return_proxy':previous['exposure']*(raw-PROTOCOL['round_trip_cost']),
                                         'control_return_proxy':.8*(raw-PROTOCOL['round_trip_cost'])}
    records=v10.prospective_append([rows[k] for k in sorted(rows)],record)
    rows={x['session']:x for x in records}
    doc={'version':v8.VERSION,'identity':identity,'rows':rows,'checksum':v8.digest(rows)}
    if archive: archive.put(doc)
    v8.atomic_json(output,doc)
    status.update(status='captured', last_good_session=day)
    observed=sum('observed_prior_forecast' in x for x in rows.values())
    print('Prospective matched observations',observed,'of 252; promotion disabled',flush=True)


def backup_prices(now, day):
    history, feed = v11_expand.prospective_prices(now)
    if feed != 'validated_calendar_iex' or set(history) != set(data.SYMBOLS):
        raise ValueError('No complete validated Alpaca IEX history')
    if any(not rows or rows[-1]['date'] != day for rows in history.values()):
        raise ValueError('Backup session mismatch')
    bars = {s:dict(open=r[-1]['o'],close=r[-1]['c']) for s,r in history.items()}
    closes = [r['c'] for r in history['SPY'][-201:]]
    if len(closes)!=201 or not all(v10.valid(x) for x in closes):
        raise ValueError('Insufficient backup trend history')
    return bars, PROTOCOL['exposure'] if closes[-1]>sum(closes[:-1])/200 else 0.


def public_prices(output, day, status):
    import pandas as pd
    release = fetch_release()
    asset=next(x for x in release['assets'] if x['name']=='prices.parquet')
    sha=asset.get('digest','')
    if not sha.startswith('sha256:') or len(sha)!=71: raise ValueError('Missing release digest')
    path=output.parent/'refresh-prices.parquet'; path.parent.mkdir(parents=True,exist_ok=True)
    def sha256_file(p):
        with p.open('rb') as fh:
            return hashlib.file_digest(fh,'sha256').hexdigest()
    if not path.exists() or sha256_file(path)!=sha[7:]:
        temp=path.with_suffix('.tmp')
        with urlopen(Request(asset['browser_download_url'],headers={'User-Agent':'FinancialAdvisorResearch/10'}),timeout=90) as resp,temp.open('wb') as f:
            import shutil
            shutil.copyfileobj(resp,f)
        with temp.open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=sha[7:]: raise ValueError('Release changed during download')
        candidate=temp
    else:
        candidate=path
    df=pd.read_parquet(candidate,columns=['date','ticker','open','close','adj_close','source'])
    df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
    df=df[df.ticker.isin(data.SYMBOLS)&(df.date<=day)&(~df.source.astype(str).str.contains('carried',case=False,na=False))]
    if df.duplicated(['date','ticker']).any(): raise ValueError('Duplicate provider row')
    latest=df[df.date==day]
    missing = sorted(set(data.SYMBOLS)-set(latest.ticker))
    if missing:
        through = df.groupby('ticker',observed=True)['date'].max().to_dict()
        detail = ', '.join(f"{symbol} through {through.get(symbol, 'unknown')}" for symbol in missing)
        status['missing_symbols'] = missing
        raise IncompleteRelease(f'Incomplete {day} release: {detail}. No historical backfill')
    bars={}
    for r in latest.itertuples(index=False):
        if not all(v10.valid(float(x)) for x in (r.open,r.close,r.adj_close)): raise ValueError('Invalid latest bar')
        bars[str(r.ticker)]={'open':float(r.open*r.adj_close/r.close),'close':float(r.adj_close)}
    spy=df[df.ticker=='SPY'].sort_values('date').tail(201)
    if len(spy)!=201 or not all(v10.valid(float(x)) for x in spy.adj_close): raise ValueError('Insufficient trend history')
    exposure=PROTOCOL['exposure'] if float(spy.adj_close.iloc[-1])>float(spy.adj_close.iloc[:-1].mean()) else 0.
    if candidate != path:
        os.replace(candidate,path)
    return bars, exposure, sha


if __name__=='__main__': main()
