"""Alternative endpoint comparison; network failures are unverified, never a pass."""
import argparse,json
from pathlib import Path
from advisor import v10,v8,v9
from validation_v8 import load_market

def yahoo(first):
    import yfinance as yf
    raw=yf.download(sorted(first),start='2005-01-03',end='2026-01-01',
        auto_adjust=True,progress=False,threads=True,timeout=15)
    prices=raw['Close']
    return {s:[{'date':d.date().isoformat(),'c':float(x)} for d,x in prices[s].dropna().items() if x>0]
            for s in first if s in prices}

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
    report.update(errors=errors,previous_stooq_status='V9 unverified; all 20 requests failed',
        note='Yahoo may overlap primary upstream; adjusted total returns can legitimately differ on dividend dates.')
    v8.atomic_json(a.output,report)
    print('V10 data audit',json.dumps({s:r['status'] for s,r in report['providers'].items()}),flush=True)
if __name__=='__main__': main()
