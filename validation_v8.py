"""Public research CLI. Does not read or write primary portfolio state."""
import argparse
import hashlib
import json
import os
import resource
from pathlib import Path
from advisor import data, v6, v8

DATA_SHA='0e01cd5b16af4eb5cd3a86b9981440e0c347a1493eeded0f2951b0b288ef84ba'
def file_hash(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def load_market(path, universe):
    import pandas as pd
    import pandas_market_calendars as mcal
    if file_hash(path)!=DATA_SHA:
        raise ValueError('Unexpected pinned dataset')
    df=pd.read_parquet(path,columns=['date','ticker','open','high','low','close','volume','adj_close','source'])
    df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
    days=[d.date().isoformat() for d in mcal.get_calendar('NYSE').schedule(start_date='2005-01-03',end_date='2025-12-31').index]
    h={}
    for s in (data.SYMBOLS[:12] if universe=='etf_only' else data.SYMBOLS):
        rows=df[(df.ticker==s)&(~df.source.astype(str).str.contains('carried',case=False,na=False))].copy()
        rows=rows[rows.date.isin(days)]
        if rows.date.duplicated().any():
            raise ValueError('Duplicate trading session')
        rows=rows.set_index('date').loc[days].reset_index()
        for col,k in [('open','o'),('high','h'),('low','l'),('close','c')]:
            rows[k]=rows[col]*rows.adj_close/rows.close
        rows['v']=rows.volume
        h[s]=rows[['date','o','h','l','c','v']].to_dict('records')
    return h

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path('/tmp/market-prices.parquet'))
    p.add_argument('--history-json',type=Path,help='Independent aligned OHLCV history; no claim of unseen data.')
    p.add_argument('--second-source',type=Path)
    p.add_argument('--membership',type=Path)
    p.add_argument('--universe',choices=['fixed_20','etf_only'],required=True)
    p.add_argument('--window',choices=['continuous','early','late'],required=True)
    p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--quick',action='store_true')
    p.add_argument('--seconds',type=float,default=1800)
    args=p.parse_args()
    source=args.history_json or args.data
    h=json.loads(source.read_text()) if args.history_json else load_market(source,args.universe)
    if args.history_json and args.universe=='etf_only':
        h={s:h[s] for s in data.SYMBOLS[:12]}
    membership=json.loads(args.membership.read_text()) if args.membership else None
    if membership is not None:
        if 'SPY' not in membership or not isinstance(membership,dict):
            raise ValueError('Dated membership must include SPY')
        from datetime import date
        for symbol, intervals in membership.items():
            if not isinstance(intervals,list):
                raise ValueError('Invalid membership intervals')
            for interval in intervals:
                start=date.fromisoformat(interval['from'])
                if interval.get('until') and date.fromisoformat(interval['until'])<=start:
                    raise ValueError('Invalid membership interval')
    identity={'dataset':file_hash(source),'membership':file_hash(args.membership) if args.membership else None,
              'code':v8.digest({s:file_hash(Path(__file__).parent/s) for s in
                   ('advisor/v8.py','advisor/v7.py','advisor/v6.py','advisor/v3.py','advisor/engine.py','advisor/data.py','validation_v8.py')})}
    verification=v6.compare_sources(h,json.loads(args.second_source.read_text())) if args.second_source else {'status':'not_supplied'}
    stats=v8.replay(h,args.universe,args.window,args.checkpoint,identity,membership,args.quick,args.seconds,
                    progress=lambda line:print(line,flush=True))
    stats.update(peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                 cpu_seconds=sum(resource.getrusage(resource.RUSAGE_SELF)[:2]),source_check=verification,
                 membership='supplied_intervals' if membership is not None else 'fixed_survivors',
                 source=str(source),historical_holdout_verified=False)
    v8.atomic_json(args.checkpoint.with_name('metrics.json'),stats)
    print(json.dumps(stats,allow_nan=False),flush=True)
    if not stats['complete']:
        raise SystemExit(75)

if __name__=='__main__':
    main()
