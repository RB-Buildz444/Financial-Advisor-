"""One-off validation of unchanged V5, with external historical OHLCV. No account state."""
import json, math, hashlib, statistics
from pathlib import Path
from datetime import date
from advisor import v5, v3, data, engine
import pandas as pd
import pandas_market_calendars as mcal

def load_parquet():
    p=Path('/tmp/market-prices.parquet')
    print("SOURCE: https://github.com/Johnbrick123/sp500-data/releases/download/data/prices.parquet",flush=True)
    print("SHA256:",hashlib.file_digest(p.open('rb'),'sha256').hexdigest(),flush=True)
    df=pd.read_parquet(p,columns=['date','ticker','open','high','low','close','volume','adj_close','source'])
    df=df[df.ticker.isin(data.SYMBOLS)].copy()
    df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
    df=df[(df.date>='2005-01-01')&(df.date<='2025-12-31')]
    result={}
    for s in data.SYMBOLS:
        rows=df[df.ticker==s].copy()
        if rows.empty: raise ValueError('Missing ticker '+s)
        rows=rows[~rows.source.astype(str).str.contains('carried',case=False,na=False)]
        cols=['open','high','low','close','volume','adj_close']
        rows=rows.dropna(subset=cols)
        rows=rows[(rows[cols]>0).all(axis=1)]
        if rows.date.duplicated().any(): raise ValueError('Duplicate dates '+s)
        factor=rows.adj_close/rows.close
        for col,k in [('open','o'),('high','h'),('low','l'),('close','c')]:
            rows[k]=rows[col]*factor
        rows['v']=rows.volume
        result[s]={r['date']:r for r in rows[['date','o','h','l','c','v']].to_dict('records')}
    return result

def load_kaggle():
    import zipfile,csv,io
    p=Path('/tmp/market-kaggle.zip')
    print("SOURCE: https://www.kaggle.com/datasets/borismarjanovic/price-volume-data-for-all-us-stocks-etfs",flush=True)
    print("SHA256:",hashlib.file_digest(p.open('rb'),'sha256').hexdigest(),flush=True)
    result={}
    with zipfile.ZipFile(p) as z:
        for s in data.SYMBOLS:
            names=[n for n in z.namelist() if n.rsplit('/',1)[-1].lower()==s.lower()+'.us.txt']
            if not names: raise ValueError('Missing ticker '+s)
            rows={}
            with z.open(names[0]) as f:
                for r in csv.DictReader(io.TextIOWrapper(f)):
                    d=r['Date']
                    if d<'2005-01-01' or d>'2017-11-10': continue
                    a={'date':d,**{k:float(r[col]) for k,col in [('o','Open'),('h','High'),('l','Low'),('c','Close'),('v','Volume')]}}
                    if d in rows: raise ValueError('Duplicate date '+s+' '+d)
                    if all(math.isfinite(a[k]) and a[k]>0 for k in ('o','h','l','c','v')): rows[d]=a
            result[s]=rows
    return result

def validate(by):
    first=max(min(x) for x in by.values())
    last=min(max(x) for x in by.values())
    calendar=[x.date().isoformat() for x in mcal.get_calendar('NYSE').schedule(start_date=first,end_date=last).index]
    common=set.intersection(*(set(x) for x in by.values()))
    missing=[d for d in calendar if d not in common]
    print('COVERAGE',json.dumps({'first_available':first,'last_available':last,'symbols':len(by),'expected_sessions':len(calendar),'missing_sessions':len(missing),'missing_examples':missing[:12],'by_symbol_missing':{s:sum(d not in rows for d in calendar) for s,rows in by.items()}}),flush=True)
    # Preserve contiguous exchange-calendar sessions; never fill missing prices.
    blocks=[]; current=[]
    for d in calendar:
        if d in common: current.append(d)
        elif current: blocks.append(current); current=[]
    if current: blocks.append(current)
    blocks=[b for b in blocks if len(b)>=189]
    if not blocks: raise ValueError('No contiguous block with 126 warmup and 63 test sessions')
    print('BLOCKS',json.dumps([(b[0],b[-1],len(b)) for b in blocks]),flush=True)
    for dates in blocks:
        h={s:[by[s][d] for d in dates] for s in data.SYMBOLS}
        r=v5.historical(h)
        print('ENGINE_RESULT',json.dumps({'first':dates[0],'last':dates[-1],'sessions':len(dates),'status':r['status'],'regimes':r['regimes'],'windows':len(r['windows']),'crises':r['crises']},allow_nan=False),flush=True)
        # Compare no-cost cash, independent manual SPY control first two sessions, prefix invariance, bad-input rejection.
        assert v3.replay('control_cash',h,126,189)['return']==0
        a=v3.account()
        v3.portfolio_step(a,h,126,'SPY',0)
        assert abs(engine.equity(a)/100-1-.8*(h['SPY'][126]['c']/h['SPY'][126]['o']-1))<1e-10
        prefix={s:bars[:189] for s,bars in h.items()}
        short=v5.historical(prefix)
        assert r['windows'][0]==short['windows'][0], 'future data altered first window'
        malformed={**h,'SPY':h['SPY'][:-1]}
        try: v5.historical(malformed)
        except ValueError: pass
        else: raise AssertionError('unaligned input accepted')
        for name in ('momentum_lowvol','risk_balanced','control_spy'):
            vals=[w['results'][name] for w in r['windows']]
            for v in vals:
                assert all(math.isfinite(v[k]) for k in ('return','drawdown','costs'))
                assert v['costs']>=0 and 0<=v['drawdown']<=1 and v['return']>=-1
            print('STRATEGY',json.dumps({'name':name,'windows':len(vals),'mean_return':statistics.mean(v['return'] for v in vals),'median_return':statistics.median(v['return'] for v in vals),'positive_windows':sum(v['return']>0 for v in vals),'worst_return':min(v['return'] for v in vals),'max_drawdown':max(v['drawdown'] for v in vals),'halts':sum(v['halted'] for v in vals),'mean_cost_usd':statistics.mean(v['costs'] for v in vals)}),flush=True)
        print('VALIDATION_CHECKS PASS: cash control, independent SPY one-day accounting, no future leakage in first window, invalid alignment rejected, metric bounds',flush=True)

if __name__=='__main__':
    import sys
    validate(load_parquet() if sys.argv[1]=='parquet' else load_kaggle())
