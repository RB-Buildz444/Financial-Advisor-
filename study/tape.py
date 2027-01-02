"""Offline projection of the pinned decision paths onto a pre-stop signal tape.

Only risk-accounting and selection dependencies are evaluated. Observer, reports,
capital tiers and v12 commentary never feed primary selection in the pinned code.
"""
import time, multiprocessing as mp, sys
from pathlib import Path
from dataclasses import asdict
from advisor import engine as e, lab, v3
from .source import Source, read, save
from .risk import Ledger


def forward_first(x,h,end):
    # Same conjunctive gates as v3.review. Expensive historical tests are
    # necessary only after every independent forward requirement passed.
    x['historical']={'offline': True}
    rows=[]
    for name in v3.active_challengers(x):
        a=x['accounts'][name]['account']
        if a['halted'] or a['max_drawdown']>=.15:
            continue
        if not all(v3.compare(x['accounts'][name],x['accounts'][c])['pass']
                   for c in ('control_cash','control_spy','control_v2')):
            continue
        x['historical'].update(v3.historical(h,end,[name]))
        rows.append(v3.review(x,name))
    return rows


def project(source, folder, first, last, feedback='A', checkpoint=None):
    state={'last_date':None}
    ledger=Ledger(feedback)
    tape=[]
    start=first
    if checkpoint and checkpoint.exists():
        prior=read(checkpoint)
        if prior['key']!=[first,last,folder.name,feedback]:
            raise ValueError('Mismatched replay checkpoint')
        state=prior['state']
        v3.verify_journal(state['v3'])
        ledger=Ledger(**prior['ledger'])
        tape=prior['tape']
        start=first+len(tape)
        if not tape or state['last_date']!=source.d[start-1]:
            raise ValueError('Checkpoint through date mismatch')
    state['account']=ledger.a
    for i in range(start,last+1):
        h=source.window(i)
        j=len(h['SPY'])-1
        d=source.d[i]
        lab.init(state,d)
        x=v3.init(state)
        fills=[]
        if i!=first:
            _,fills=ledger.settle(h,j)
            v3.advance(state,h,j)
            lab.advance(state,h,j)
        weekly=i==first or source.week[i]!=source.week[i-1]
        if weekly:
            pack=read(folder/(d+'.json.gz'))
            lab.configure(state,e.Strategy(**pack['winner']),pack['info'])
            policy=lab.choose_policy(state)
            state['primary_policy']=policy
            state['strategy']=state['experiments'][policy]['strategy']
        lab.signal(state,h,j)
        strat=e.Strategy(**state['strategy'])
        raw=e.target(strat,h,j)
        state['pending']={'target':e.CASH if ledger.a['halted'] else raw}
        state['market_regime']=lab.regime(h,j)
        v3.signal(state,h,j,weekly,offline_filter=forward_first)
        active=x['active']
        if active:
            raw=x['accounts'][active]['pending']['target']
        name='v3:'+active if active else strat.name
        ledger.order(raw,name)
        if ledger.pending!=state['pending']['target']:
            raise AssertionError('Target did not reproduce the primary gate')
        tape.append(dict(date=d,target=raw,strategy=name,policy=state['primary_policy'],week=weekly,
                         active=active,eq=e.equity(ledger.a),trades=ledger.a['trades'],
                         costs=ledger.a['costs'],halted=ledger.a['halted'],fills=fills))
        state['last_date']=d
        # Only the most recent 126 observed sessions enter v3 comparisons.
        # No missing observations in this one-session-at-a-time harness.
        for item in x['accounts'].values():
            if len(item['returns'])>130:
                del item['returns'][:-130]
        for item in state['experiments'].values():
            item['returns'].clear()  # metrics use account and sessions
        x['outcomes'].clear()
        x['reviews'].clear()
        if checkpoint and (i-first+1)%1000==0:
            v3.verify_journal(x)
            save(checkpoint,dict(key=[first,last,folder.name,feedback],state=state,ledger=asdict(ledger),tape=tape))
    v3.verify_journal(state['v3'])
    return dict(tape=tape,account=ledger.result(source.d[first]),shadow_end={
        k:e.equity(v['account']) for k,v in state['experiments'].items()},
        v3_control=e.equity(state['v3']['accounts']['control_v2']['account']))


def run_job(job):
    label,first,last,feedback=job
    tick=time.time()
    dst=base/'tapes'/folder.name/(label+'-'+feedback+'.json.gz')
    if dst.exists():
        read(dst)
        return
    checkpoint=dst.with_suffix('.resume.gz') if label=='continuous' else None
    result=project(source,folder,first,last,feedback,checkpoint)
    save(dst,result)
    if checkpoint:
        checkpoint.unlink(missing_ok=True)
    print(folder.name,label,feedback,len(result['tape']),round(result['account']['end'],4),
          round(time.time()-tick,1),flush=True)


def run(snapshot, root, pool, workers, scope='all'):
    global source, folder, base
    source=Source(snapshot)
    base=Path(root)
    folder=base/str(pool)
    jobs=[(*job,'A') for job in source.jobs()]
    if scope=='continuous':
        jobs=jobs[:1]
    if scope not in ('continuous','windows'):
        jobs[1:1]=[(*jobs[0][:3],fb) for fb in ('B','C')]
    if scope=='feedback':
        jobs=jobs[:3]
    with mp.get_context('fork').Pool(workers) as p:
        for _ in p.imap_unordered(run_job,jobs):
            pass

if __name__=='__main__':
    run(sys.argv[1],sys.argv[2],sys.argv[3],int(sys.argv[4]),*sys.argv[5:])
