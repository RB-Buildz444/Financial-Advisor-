"""Public, isolated replay of the prior V6 dataset. Never writes portfolio state."""
import hashlib,json
from pathlib import Path
import pandas as pd
import pandas_market_calendars as mcal
from advisor import v7,data
p=Path('/tmp/market-prices.parquet')
with p.open('rb') as f:
    digest=hashlib.file_digest(f,'sha256').hexdigest()
assert digest=='0e01cd5b16af4eb5cd3a86b9981440e0c347a1493eeded0f2951b0b288ef84ba',digest
df=pd.read_parquet(p,columns=['date','ticker','open','high','low','close','volume','adj_close','source'])
df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
days=[d.date().isoformat() for d in mcal.get_calendar('NYSE').schedule(start_date='2005-01-03',end_date='2025-12-31').index]
h={}
for s in data.SYMBOLS:
    rows=df[(df.ticker==s)&(~df.source.astype(str).str.contains('carried',case=False,na=False))].copy()
    rows=rows[rows.date.isin(days)]
    assert not rows.date.duplicated().any()
    rows=rows.set_index('date').loc[days].reset_index()
    for col,k in [('open','o'),('high','h'),('low','l'),('close','c')]: rows[k]=rows[col]*rows.adj_close/rows.close
    rows['v']=rows.volume
    h[s]=rows[['date','o','h','l','c','v']].to_dict('records')
for name,prices in [('fixed_20',h),('etf_only',{s:h[s] for s in data.SYMBOLS[:12]})]:
    # All tiers, three costs and three windows; output compact per-run metrics.
    result=v7.tournament(prices,etf_only=name=='etf_only')
    rows=result['results']
    assert len(rows)==504
    assert all(r['balance']==r['start'] and r['fills']==0 for r in rows if r['policy']=='cash')
    for r in rows:
        r.pop('transitions')
        print('V7_RESULT',name,json.dumps(r,allow_nan=False))
    print('V7_PASS',name,len(rows),flush=True)
