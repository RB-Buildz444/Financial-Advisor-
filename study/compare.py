"""Compare matched accounts using only each prior close's pre-stop target."""
import csv, statistics as stats, sys, io, collections
from pathlib import Path
from .source import Source, read, save, atomic
from .risk import Ledger
from advisor import engine as e

WINDOWS={
    '2008-09':('2008-01-01','2009-12-31'),
    '2008 crash':('2008-09-01','2009-03-31'),
    '2009 recovery':('2009-03-10','2010-03-09'),
    '2020':('2020-01-01','2020-12-31'),
    '2020 crash':('2020-02-19','2020-04-30'),
    '2020 recovery':('2020-03-24','2021-03-23'),
    '2022':('2022-01-01','2022-12-31'),
    '2022 recovery':('2022-10-13','2023-10-12')}


def csv_file(path,rows):
    b=io.StringIO()
    writer=csv.DictWriter(b,fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    atomic(path,b.getvalue().encode())


def matched(src,tape,first,full):
    policies=('A','fixed','B','C')
    arms={p:Ledger(p) for p in policies}
    arms.update({'spy-'+p:Ledger(p) for p in policies})
    if full:
        for k,cost in [('free',0.),('double',.003)]:
            for p in ('A','B','C'):
                arms[k+'-'+p]=Ledger(p,cost)
                arms[k+'-spy-'+p]=Ledger(p,cost)
        for p in ('A','B'):
            arms['delayed-'+p]=Ledger(p,delayed=True)
            arms['delayed-spy-'+p]=Ledger(p,delayed=True)
    rows=[]
    audit=[]
    spy=100.
    for offset,r in enumerate(tape):
        i=first+offset
        d=src.d[i]
        if r['date']!=d:
            raise ValueError('Mismatched decision date')
        if offset:
            spy*=src.h['SPY'][i]['c']/src.h['SPY'][i-1]['c']
        row=dict(date=d,spy100=spy,cash=100.)
        for name,l in arms.items():
            if offset:
                prior=l.pending
                opening,fills=l.settle(src.h,i)
                if name=='A':
                    if (l.a['halted'],e.equity(l.a),l.a['costs'],l.a['trades'],fills)!=(
                            r['halted'],r['eq'],r['costs'],r['trades'],r['fills']):
                        raise AssertionError('Control diverged '+d)
                    if full and ('2007-10-17'<=d<='2007-10-23' or '2006-12-27'<=d<='2006-12-28'):
                        audit.append(dict(date=d,target=prior,open=opening,fills=fills,close=e.equity(l.a),
                                          peak=l.a['peak'],halted=l.a['halted'],drawdown=1-e.equity(l.a)/l.a['peak']))
            row[name]=e.equity(l.a)
            l.order('SPY' if 'spy-' in name else r['target'],r['strategy'])
        rows.append(row)
    result={k:l.result(src.d[first]) for k,l in arms.items()}
    result['spy100']={'end':spy,'net':spy/100-1}
    result['cash']={'end':100.,'net':0.}
    windows={}
    if full:
        for key,(lo,hi) in WINDOWS.items():
            before=max(i for i,r in enumerate(rows) if r['date']<lo)
            end=max(i for i,r in enumerate(rows) if r['date']<=hi)
            windows[key]={n:rows[end][n]/rows[before][n]-1 for n in result}
    return result,rows,audit,windows


def summary(record,outdir):
    flat=[]
    for job,accounts in record.items():
        for name,a in accounts.items():
            d=a.get('days',{})
            flat.append(dict(period=job,arm=name,final=a['end'],net_return=a['net'],annualized=a.get('cagr'),
                       worst_drawdown=a.get('drawdown'),days_under_peak_max=a.get('max_underwater'),
                       total_fees=a.get('fees'),traded_notional=a.get('turnover'),fills=a.get('trades'),
                       invested=d.get('invested'),halt_cash=d.get('halt'),cash_strategy=d.get('selection'),
                       no_entry=d.get('no_entry'),avg_exposure=a.get('average_exposure'),
                       halt_count=len(a.get('halts',[])),gap_overrides=a.get('gap_overrides')))
    csv_file(outdir/'accounts.csv',flat)
    paired=[]
    for years in [1,3]:
        jobs=[r for k,r in record.items() if k.startswith(str(years)+'y-')]
        if not jobs:
            continue
        for p,q in [('B','fixed'),('B','C'),('C','fixed'),('A','spy-A'),('B','spy-B'),('C','spy-C')]:
            diff=[r[p]['net']-r[q]['net'] for r in jobs]
            paired.append(dict(years=years,left=p,right=q,starts=len(jobs),wins=sum(x>0 for x in diff),
                         ties=sum(x==0 for x in diff),losses=sum(x<0 for x in diff),
                         median_diff=stats.median(diff),mean_diff=stats.mean(diff)))
    if paired:
        csv_file(outdir/'paired.csv',paired)


def run(snapshot,root,pool):
    src=Source(snapshot)
    root=Path(root)
    folder=root/'tapes'/pool
    outdir=root/'report'/pool
    results={}
    weekly=collections.Counter()
    for key,f,last in src.jobs():
        path=folder/(key+'-A.json.gz')
        if not path.exists() and pool.startswith('random') and key!='continuous':
            continue
        proj=read(path)
        tape=proj['tape']
        if len(tape)!=last-f+1:
            raise ValueError('Short tape '+key)
        full=key=='continuous'
        rec,rows,audit,windows=matched(src,tape,f,full)
        results[key]=rec
        if full:
            weekly.update(r['strategy'].split(':')[0] for r in tape if r['week'])
            csv_file(outdir/'equity.csv',rows)
            save(outdir/'audit.json',audit)
            save(outdir/'windows.json',windows)
            feedback={}
            for p in ('B','C'):
                check=folder/(key+'-'+p+'.json.gz')
                if check.exists():
                    alt=read(check)
                    diff=[a['date'] for a,b in zip(tape,alt['tape']) if a['target']!=b['target']]
                    feedback[p]=dict(ending=alt['account']['end'],different_targets=len(diff),
                                     first_difference=next(iter(diff),None),v3_control=alt['v3_control'])
            save(outdir/'selectors.json',dict(weekly=weekly,feedback=feedback,
                 shadow_end=proj['shadow_end'],v3_control=proj['v3_control'],
                 v3_active_sessions=sum(bool(t['active']) for t in tape)))
    save(outdir/'results.json',results)
    summary(results,outdir)
    for k,v in results['continuous'].items():
        print(pool,k,round(v['end'],3),round(v.get('drawdown',0),4),len(v.get('halts',[])),flush=True)

if __name__=='__main__':
    run(*sys.argv[1:])
