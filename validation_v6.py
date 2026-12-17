"""One-off public historical sensitivity validation, no private state."""
import json,hashlib
from pathlib import Path
import pandas as pd
import pandas_market_calendars as mcal
from advisor import v6,data

p=Path('/tmp/market-prices.parquet')
print('SOURCE_SHA256',hashlib.file_digest(p.open('rb'),'sha256').hexdigest(),flush=True)
df=pd.read_parquet(p,columns=['date','ticker','open','high','low','close','volume','adj_close','source'])
df=df[df.ticker.isin(data.SYMBOLS)].copy()
df['date']=pd.to_datetime(df.date).dt.strftime('%Y-%m-%d')
df=df[(df.date>='2005-01-01')&(df.date<='2025-12-31')]
days=[d.date().isoformat() for d in mcal.get_calendar('NYSE').schedule(start_date='2005-01-03',end_date='2025-12-31').index]
h={}
for s in data.SYMBOLS:
    rows=df[df.ticker==s].copy()
    rows=rows[~rows.source.astype(str).str.contains('carried',case=False,na=False)]
    if rows.date.duplicated().any(): raise ValueError('Duplicate date '+s)
    rows=rows.set_index('date').loc[days].reset_index()
    factor=rows.adj_close/rows.close
    for col,k in [('open','o'),('high','h'),('low','l'),('close','c')]: rows[k]=rows[col]*factor
    rows['v']=rows.volume
    h[s]=rows[['date','o','h','l','c','v']].to_dict('records')
print('COVERAGE',len(days),len(h),days[0],days[-1],flush=True)
for name,prices in [('fixed_20',h),('etf_only',{s:h[s] for s in data.SYMBOLS[:12]})]:
    r=v6.continuous(prices,etf_only=name=='etf_only')
    assert len(r['results'])==72
    assert all(x['sessions']==r['sessions'] for x in r['results'])
    assert all(x['return']==0 for x in r['results'] if x['policy']=='cash')
    print('SUMMARY',json.dumps({k:r[k] for k in ['universe','first','last','sessions','regimes','unrestricted_spy_return_before_costs']}),flush=True)
    for row in r['results']:
        print('RESULT',name,json.dumps({k:row[k] for k in ['scenario','policy','start','balance','return','annualized_return','drawdown','costs','fills','halted','skipped_rebalances','cash_sessions','exit_events']},allow_nan=False),flush=True)
    print('VALIDATION PASS',name,flush=True)
