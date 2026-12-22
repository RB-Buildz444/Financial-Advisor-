"""Read-only public market observation capture. Never backdate a forecast."""
import argparse,json,os,hashlib
from pathlib import Path
from datetime import datetime,timezone
from urllib.request import urlopen,Request
from advisor import data,v8,v9,v10
from validation_v10 import Archive

# Fixed prospective diagnostic: SPY 200-close trend, 80% exposure, next open-close only.
# Protocol is deliberately independent of ongoing strategy search.
PROTOCOL={'version':1,'freeze':'2026-12-17','instrument':'SPY','rule':'close_above_previous_200_close_mean',
          'exposure':.8,'round_trip_cost':.003,'forecast':'next_session_open_to_close'}

def main():
    import pandas as pd
    import pandas_market_calendars as mcal
    p=argparse.ArgumentParser(); p.add_argument('--output',type=Path,required=True); p.add_argument('--remote',action='store_true')
    a=p.parse_args(); now=datetime.now(timezone.utc)
    schedule=mcal.get_calendar('NYSE').schedule(start_date=now.date()-pd.Timedelta(days=14),end_date=now.date()+pd.Timedelta(days=10))
    complete=schedule[schedule.market_close<now]
    if complete.empty: raise ValueError('No completed session')
    day=complete.index[-1].date().isoformat()
    if day<=PROTOCOL['freeze']:
        print('Forward window has not started'); return
    nextday=next(d.date().isoformat() for d in schedule.index if d.date().isoformat()>day)
    identity={'protocol':PROTOCOL,'record_type':'first_seen_market_observations'}
    archive=Archive(identity) if a.remote else None
    old,_=archive.read() if archive else (json.loads(a.output.read_text()) if a.output.exists() else None,None)
    rows=dict(v9.checked(old)['rows']) if old else {}
    if day in rows:
        print('Already observed',day); return
    with urlopen(Request('https://api.github.com/repos/Johnbrick123/sp500-data/releases/tags/data',headers={'User-Agent':'FinancialAdvisorResearch/10','Accept':'application/vnd.github+json'}),timeout=30) as resp:
        release=json.load(resp)
    asset=next(x for x in release['assets'] if x['name']=='prices.parquet')
    sha=asset.get('digest','')
    if not sha.startswith('sha256:') or len(sha)!=71: raise ValueError('Missing release digest')
    path=a.output.parent/'refresh-prices.parquet'; path.parent.mkdir(parents=True,exist_ok=True)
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
        os.replace(temp,path)
    df=pd.read_parquet(path,columns=['date','ticker','open','close','adj_close','source'])
    df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
    df=df[df.ticker.isin(data.SYMBOLS)&(df.date<=day)&(~df.source.astype(str).str.contains('carried',case=False,na=False))]
    if df.duplicated(['date','ticker']).any(): raise ValueError('Duplicate provider row')
    latest=df[df.date==day]
    if set(latest.ticker)!=set(data.SYMBOLS): raise ValueError('Latest session not fully available; no historical backfill')
    bars={}
    for r in latest.itertuples(index=False):
        if not all(v10.valid(float(x)) for x in (r.open,r.close,r.adj_close)): raise ValueError('Invalid latest bar')
        bars[str(r.ticker)]={'open':float(r.open*r.adj_close/r.close),'close':float(r.adj_close)}
    spy=df[df.ticker=='SPY'].sort_values('date').tail(201)
    if len(spy)!=201 or not all(v10.valid(float(x)) for x in spy.adj_close): raise ValueError('Insufficient trend history')
    exposure=PROTOCOL['exposure'] if float(spy.adj_close.iloc[-1])>float(spy.adj_close.iloc[:-1].mean()) else 0.
    captured=datetime.now(timezone.utc)
    nextopen=schedule.loc[nextday,'market_open'].to_pydatetime()
    if captured>=nextopen: raise ValueError('Capture too late for prospective forecast')
    record={'session':day,'captured_at':captured.isoformat(),'protocol':v8.digest(PROTOCOL),
            'source_sha256':sha,'bars':bars,'target_session':nextday,'exposure':exposure}
    previous=rows[max(rows)] if rows else None
    if previous and previous['target_session']==day and datetime.fromisoformat(previous['captured_at'])<schedule.loc[day,'market_open'].to_pydatetime():
        b=bars['SPY']; raw=b['close']/b['open']-1
        record['observed_prior_forecast']={'session':day,'net_return_proxy':previous['exposure']*(raw-PROTOCOL['round_trip_cost']),
                                         'control_return_proxy':.8*(raw-PROTOCOL['round_trip_cost'])}
    records=v10.prospective_append([rows[k] for k in sorted(rows)],record)
    rows={x['session']:x for x in records}
    doc={'version':v8.VERSION,'identity':identity,'rows':rows,'checksum':v8.digest(rows)}
    if archive: archive.put(doc)
    v8.atomic_json(a.output,doc)
    observed=sum('observed_prior_forecast' in x for x in rows.values())
    print('Prospective matched observations',observed,'of 252; promotion disabled',flush=True)
if __name__=='__main__': main()
