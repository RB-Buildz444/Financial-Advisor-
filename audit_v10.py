"""Alternative endpoint comparison; network failures are unverified, never a pass."""
import argparse,json,time,tempfile,csv,io,math
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from advisor import market_integrity as mi
from validation_v8 import file_hash
from pathlib import Path
from advisor import v10,v8,v9
from validation_v8 import load_market

def yahoo(first):
    import yfinance as yf
    # Serial requests, isolated cache and bounded retries avoid SQLite write contention.
    out={}; errors={}
    with tempfile.TemporaryDirectory() as cache:
        yf.set_tz_cache_location(cache)
        for batch_start in range(0,len(first),5):
            batch=sorted(first)[batch_start:batch_start+5]
            for attempt in range(2):
                try:
                    raw=yf.download(batch,start='2005-01-03',end='2026-01-01',
                        auto_adjust=True,progress=False,threads=False,timeout=12)
                    prices=raw['Close']
                    for s in batch:
                        if s in prices:
                            rows=[{'date':d.date().isoformat(),'c':float(x)} for d,x in prices[s].dropna().items() if x>0]
                            if rows: out[s]=rows; errors.pop(s,None)
                    if all(s in out for s in batch): break
                except Exception as exc:
                    for s in batch:
                        if s not in out:
                            errors[s]=type(exc).__name__+': '+str(exc)[:120]
                if attempt==0: time.sleep(2)
    return out,errors

def stooq(first):
    out={}; errors={}
    for symbol in sorted(first):
        url='https://stooq.com/q/d/l/?'+urlencode(dict(s=symbol.lower()+'.us',d1='20050103',d2='20251231',i='d'))
        for attempt in range(2):
            try:
                with urlopen(Request(url,headers={'User-Agent':'Financial-Advisor research/10.2'}),timeout=5) as response:
                    raw=response.read(4_000_000).decode('utf-8-sig')
                reader=csv.DictReader(io.StringIO(raw))
                if not reader.fieldnames or not {'Date','Close'}<=set(reader.fieldnames): raise ValueError('unexpected CSV schema or access challenge')
                rows=[dict(date=r['Date'],c=float(r['Close'])) for r in reader]
                if not rows or any(not math.isfinite(r['c']) or r['c']<=0 for r in rows): raise ValueError('empty or invalid prices')
                out[symbol]=sorted(rows,key=lambda r:r['date']); break
            except Exception as exc:
                errors[symbol]=type(exc).__name__+': '+str(exc)[:120]
                if attempt==0: time.sleep(.5)
        if symbol in out: errors.pop(symbol,None)
    return out,errors

def main():
    p=argparse.ArgumentParser(); p.add_argument('--prices',type=Path,required=True)
    p.add_argument('--second-source',type=Path); p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); first=load_market(a.prices,'fixed_20')
    providers={}; errors={}
    try: providers['Yahoo_adjusted'],errors['Yahoo_adjusted']=yahoo(first)
    except Exception as exc: providers['Yahoo_adjusted']={}; errors['Yahoo_adjusted']=type(exc).__name__
    providers['Stooq_candidate'],errors['Stooq_candidate']=stooq(first)
    if a.second_source:
        providers['supplied_independent_candidate']=json.loads(a.second_source.read_text())
    report={'providers':{k:mi.adjacent_comparison(first,v) for k,v in providers.items()},
        'primary_sha256':file_hash(a.prices),'scope':'fixed_20_only',
        'independent_upstream_proven':False,'corporate_actions_independently_verified':False,'promotion_authorized':False}
    report['coverage']={k:len(v) for k,v in providers.items()}
    report['missing_symbols']={k:sorted(set(first)-set(v)) for k,v in providers.items()}
    report.update(errors=errors,previous_stooq_status='V9 unverified; all 20 requests failed',
        note='Yahoo and Stooq may overlap primary upstream; provider lineage and action conventions need independent review. Fixed-20 matches do not certify the dynamic universe.')
    v8.atomic_json(a.output,report)
    print('V10 data audit',json.dumps({s:r['status'] for s,r in report['providers'].items()}),flush=True)
if __name__=='__main__': main()
