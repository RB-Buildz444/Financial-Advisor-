"""Separate public data audit and aligned version report. No portfolio state."""
import argparse
import csv
import io
import json
from pathlib import Path
from urllib.request import Request,urlopen
from advisor import v9,v8,v7,engine
from validation_v8 import load_market,file_hash

def fetch_stooq(symbol):
    url='https://stooq.com/q/d/l/?s='+symbol.lower()+'.us&i=d&d1=20050103&d2=20251231'
    with urlopen(Request(url,headers={'User-Agent':'FinancialAdvisorResearch/9'}),timeout=12) as response:
        text=response.read(3_000_000).decode('utf-8')
    rows=[{'date':r['Date'],'c':float(r['Close'])} for r in csv.DictReader(io.StringIO(text))]
    if not rows:
        raise ValueError('Empty second-source response')
    return rows

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path('/tmp/market-prices.parquet'))
    p.add_argument('--membership-json',type=Path)
    p.add_argument('--membership-parquet',type=Path)
    p.add_argument('--second-source-json',type=Path)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    h=load_market(a.data,'fixed_20')
    second={}; errors={}
    if a.second_source_json:
        second=json.loads(a.second_source_json.read_text())
    else:
        for symbol in h:
            try:
                second[symbol]=fetch_stooq(symbol)
            except Exception as exc:
                errors[symbol]=type(exc).__name__
    data_check=v9.compare_data(h,second)
    data_check.update(source='supplied JSON' if a.second_source_json else 'Stooq daily CSV',errors=errors,
                      source_digest=v8.digest(second),corporate_actions_separately_verified=False)
    membership={'status':'not_supplied','survivorship_bias_resolved':False}
    if a.membership_json or a.membership_parquet:
        source=a.membership_json or a.membership_parquet
        if a.membership_json:
            intervals=json.loads(source.read_text())
        else:
            import pandas as pd
            frame=pd.read_parquet(source,columns=['ticker','start','end'])
            intervals={}
            for row in frame.itertuples(index=False):
                intervals.setdefault(str(row.ticker),[]).append({'from':pd.Timestamp(row.start).date().isoformat(),
                    'until':None if pd.isna(row.end) else pd.Timestamp(row.end).date().isoformat()})
        membership=v9.membership_audit(intervals,h,h['SPY'][0]['date'],h['SPY'][-1]['date'])
        membership['source_sha256']=file_hash(source)
    report={'source_check':data_check,'membership':membership,'holdout':v9.holdout_status(h),
            'dataset_sha256':file_hash(a.data),'promotion_authorized':False,'comparisons':[]}
    for start in (v7.WARMUP,len(h['SPY'])-63):
        for cost in (engine.COST,2*engine.COST):
            result=v9.aligned_versions(h,start,start+63,cost)
            controls={r['version']:r for r in result['rows'] if r['policy'] in ('control_spy','spy_control','buy_hold_spy')}
            result['evaluations']=[dict(version=r['version'],policy=r['policy'],**v9.evaluate(r,controls[r['version']])) for r in result['rows']]
            report['comparisons'].append(result)
    v8.atomic_json(a.output,report)
    print('V9 audit:',data_check['status'],'membership:',membership['status'],'holdout:',report['holdout']['status'],flush=True)

if __name__=='__main__':
    main()
