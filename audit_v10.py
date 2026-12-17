"""Alternative endpoint comparison; network failures are unverified, never a pass."""
import argparse,json,time,tempfile
from pathlib import Path
from advisor import v10,v8,v9
from validation_v8 import load_market

def yahoo(first):
    import yfinance as yf
    # Serial requests, isolated cache and bounded retries avoid SQLite write contention.
    out={}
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
                            if rows: out[s]=rows
                    if all(s in out for s in batch): break
                except Exception: pass
                if attempt==0: time.sleep(2)
    return out

def main():
    p=argparse.ArgumentParser(); p.add_argument('--prices',type=Path,required=True)
    p.add_argument('--second-source',type=Path); p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); first=load_market(a.prices,'fixed_20')
    providers={}; errors={}
    try: providers['Yahoo_adjusted']=yahoo(first)
    except Exception as exc: providers['Yahoo_adjusted']={}; errors['Yahoo_adjusted']=type(exc).__name__
    if a.second_source:
        providers['supplied_independent_candidate']=json.loads(a.second_source.read_text())
    report=v10.compare_providers(first,providers)
    report['coverage']={k:len(v) for k,v in providers.items()}
    report['missing_symbols']={k:sorted(set(first)-set(v)) for k,v in providers.items()}
    report.update(errors=errors,previous_stooq_status='V9 unverified; all 20 requests failed',
        note='Yahoo may overlap primary upstream; adjusted total returns can legitimately differ on dividend dates.')
    v8.atomic_json(a.output,report)
    print('V10 data audit',json.dumps({s:r['status'] for s,r in report['providers'].items()}),flush=True)
if __name__=='__main__': main()
