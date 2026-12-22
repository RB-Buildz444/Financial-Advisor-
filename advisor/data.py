"""Read-only market data. No order endpoints or brokerage integration."""
import os, json, time, math
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

SYMBOLS = ('SPY','QQQ','IWM','DIA','TLT','GLD','XLF','XLV','XLE','XLK','XLP','XLU','AAPL','MSFT','AMZN','GOOGL','NVDA','JPM','WMT','XOM')
ET = ZoneInfo('America/New_York')


def request_json(path, params):
    key = os.environ.get('ALPACA_API_KEY'); secret = os.environ.get('ALPACA_API_SECRET')
    if not key or not secret:
        raise RuntimeError('Set ALPACA_API_KEY and ALPACA_API_SECRET for market data; no brokerage orders are used.')
    url = 'https://data.alpaca.markets'+path+'?'+urlencode(params)
    req = Request(url, headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret,'Accept':'application/json'})
    for attempt in range(4):
        try:
            with urlopen(req, timeout=30) as response:
                return json.load(response)
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt == 3:
                raise RuntimeError(f'Market data HTTP {e.code}') from None
            delay = e.headers.get('Retry-After','')
            time.sleep(min(60,int(delay)) if delay.isdigit() else 2**attempt)
        except (URLError, TimeoutError):
            if attempt == 3: raise RuntimeError('Market data unavailable') from None
            time.sleep(2**attempt)
    raise RuntimeError('Market data retries exhausted')


_CAL_MOD = None
_CAL_OBJ = None


def nyse_calendar():
    """Return a cached NYSE calendar, refreshed if tests replace the module."""
    global _CAL_MOD, _CAL_OBJ
    import pandas_market_calendars as mcal
    if _CAL_MOD is not mcal or _CAL_OBJ is None:
        _CAL_MOD = mcal
        _CAL_OBJ = mcal.get_calendar('NYSE')
    return _CAL_OBJ


def expected_session(now):
    local = now.astimezone(ET)
    cutoff = local.date() if local.hour >= 21 else local.date()-timedelta(days=1)
    schedule = nyse_calendar().schedule(start_date=cutoff-timedelta(days=14),end_date=cutoff)
    if schedule.empty: raise RuntimeError('No recent trading session in calendar')
    return schedule.index[-1].date().isoformat()


def collect(now=None):
    now = now or datetime.now(timezone.utc)
    expected = expected_session(now)
    feed = os.environ.get('ALPACA_FEED','iex')
    if feed not in ('iex','sip'): raise ValueError('Unsupported feed')
    params = {'symbols':','.join(SYMBOLS),'timeframe':'1Day',
              'start':(now-timedelta(days=1100)).date().isoformat(), 'end':now.isoformat(),
              'adjustment':'all','feed':feed,'limit':10000,'sort':'asc'}
    by = {s:{} for s in SYMBOLS}; seen = set()
    for _ in range(20):
        response = request_json('/v2/stocks/bars',params)
        for sym, rows in (response.get('bars') or {}).items():
            if sym not in by: continue
            for b in rows:
                date = datetime.fromisoformat(b['t'].replace('Z','+00:00')).astimezone(ET).date().isoformat()
                if date > expected: continue
                row = {'date':date, **{k:float(b[k]) for k in ('o','h','l','c','v')}}
                if not all(math.isfinite(row[k]) and row[k]>0 for k in ('o','h','l','c','v')) or row['l']>min(row['o'],row['c']) or row['h']<max(row['o'],row['c']):
                    raise ValueError(f'Invalid bar: {sym} {date}')
                if date in by[sym] and by[sym][date] != row:
                    raise ValueError(f'Conflicting daily bars: {sym} {date}')
                by[sym][date]=row
        token = response.get('next_page_token')
        if not token: break
        if token in seen: raise RuntimeError('Repeated pagination token')
        seen.add(token); params['page_token']=token
    else: raise RuntimeError('Market data pagination limit exceeded')
    dates = sorted(by['SPY'])
    if len(dates)<499 or dates[-1]!=expected: raise RuntimeError(f'Missing or stale benchmark data; expected {expected}')
    expected_dates = [d.date().isoformat() for d in nyse_calendar().schedule(start_date=dates[-499],end_date=expected).index]
    if dates[-499:] != expected_dates: raise RuntimeError('Missing benchmark sessions')
    for sym in SYMBOLS:
        if any(d not in by[sym] for d in dates): raise RuntimeError(f'Incomplete series: {sym}')
    return {s:[by[s][d] for d in dates] for s in SYMBOLS}, feed


def collect_cached(cache,now=None):
    """Reuse a validated same-session snapshot; refresh full adjusted history
    on each new session to avoid mixing corporate-action adjustments.
    """
    from .context import atomic_json
    now=now or datetime.now(timezone.utc)
    expected=expected_session(now)
    feed=os.environ.get('ALPACA_FEED','iex')
    if feed not in ('iex','sip'): raise ValueError('Unsupported feed')
    path=cache/('daily-'+feed+'.json')
    if path.exists():
        try:
            obj=json.loads(path.read_text())
            h=obj['history']; dates=[b['date'] for b in h['SPY']]
            if (obj['session']==expected and obj['feed']==feed and set(h)==set(SYMBOLS)
                and len(dates)>=499 and dates[-1]==expected and dates==sorted(set(dates))
                and all([b['date'] for b in bars]==dates and all(
                all(math.isfinite(b[k]) and b[k]>0 for k in ('o','h','l','c','v'))
                and b['l']<=min(b['o'],b['c']) and b['h']>=max(b['o'],b['c'])
                for b in bars) for bars in h.values())):
                return h,feed
        except (OSError,ValueError,KeyError,TypeError): pass
    h,feed=collect(now)
    atomic_json(path,{'session':expected,'feed':feed,'history':h})
    return h,feed
