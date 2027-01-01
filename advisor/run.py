"""Atomic persistent paper account, audit log, and Markdown/JSON reports."""
import argparse, json, os, tempfile
from pathlib import Path
from dataclasses import asdict
from datetime import datetime, timezone
from . import engine as e
from .data import collect_cached
from . import lab, monitor, stress, context, dashboard, v3, intelligence, capital, v4, v5, v6, v12


def atomic(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            f.write(content); f.flush(); os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def run_cycle(history, state=None, feed='fixture', observed_at=None):
    dates = [b['date'] for b in history[e.BENCHMARK]]
    if len(dates)<499 or dates!=sorted(set(dates)) or any([b['date'] for b in bars]!=dates for bars in history.values()):
        raise ValueError('Unaligned or insufficient daily history')
    last=len(dates)-1
    if state is None:
        state={'schema':1,'account':e.account(),'last_date':None,'pending':None,'strategy':None,
               'benchmark':e.START,'events':[],'research':[],'feed':feed,'universe':sorted(history)}
    if state['schema']!=1 or state['feed']!=feed or state['universe']!=sorted(history):
        raise ValueError('State schema, feed, or universe changed; refusing to mix experiments')
    if 'v3' in state: v3.verify_journal(state['v3'])
    if 'capital_tiers' in state: capital.validate(state)
    prev=state['last_date']
    if prev == dates[-1]: return state
    if prev and prev not in dates: raise ValueError('Checkpoint absent from market history; refusing to reset')
    monitor.track(state, history, observed_at)
    lab.init(state,dates[-1])
    v3.init(state)
    if prev:
        for i in range(dates.index(prev)+1,last+1):
            pending=state['pending']; desired=pending['target'] if pending else None
            before=e.equity(state['account'])
            fills=v3.primary_step(state['account'],history,i,desired)
            v3.advance(state,history,i)
            capital.advance(state,history,i)
            lab.advance(state,history,i)
            state['pending']=None
            state['benchmark']*=history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-1]['c']
            state['events'].append({'date':dates[i],'kind':'settlement','fills':fills,'equity':e.equity(state['account']),
                                    'benchmark':state['benchmark'],'missed_session':i!=last,'order':pending,
                                    'outcome':v12.outcome(pending,before,e.equity(state['account']),
                                        history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-1]['c']-1)})
    week=datetime.fromisoformat(dates[-1]).isocalendar()[:2]
    state['market_regime']=lab.regime(history,last)
    state['opportunities']=lab.opportunities(history,last)
    weekly=state['strategy'] is None or tuple(state.get('selection_week',[]))!=week or 'primary_policy' not in state
    if weekly:
        winner,research,info=lab.discover(history,len(dates))
        info['stress_holdout']=e.simulate(winner,history,len(dates)-63,len(dates),cost_rate=e.COST*2)
        lab.record_library(state,research,info,dates[-1])
        lab.configure(state,winner,info)
        policy=lab.choose_policy(state)
        strategy=e.Strategy(**state['experiments'][policy]['strategy'])
        if state.get('primary_policy')!=policy:
            state['promotion_history'].append({'date':dates[-1],'from':state.get('primary_policy'),'to':policy,
                'scores':{k:lab.score(x) for k,x in state['experiments'].items()}})
        state['primary_policy']=policy
        state['strategy']=asdict(strategy); state['selection_week']=list(week)
        state['research'].append({'date':dates[-1],'selected':strategy.name,'candidates':research,'lab':info})
    lab.signal(state,history,last)
    strategy=e.Strategy(**state['strategy']); a=state['account']
    desired=e.CASH if a['halted'] else e.target(strategy,history,last)
    pending={'signal_date':dates[-1],'target':desired,'strategy':strategy.name,
             'reason':monitor.explain(strategy, desired, a['halted'], state['research'][-1]['candidates']),
             'market_regime':state['market_regime'],'policy':state['primary_policy']}
    state['pending']=pending
    legacy=pending.copy()
    v3.signal(state,history,last,weekly)
    pending['review']=v12.challenge(pending['target'],history,a)
    capital.signal(state,history,last,legacy)
    state['last_date']=dates[-1]
    state['events'].append({'kind':'decision','date':dates[-1],**pending,'equity':e.equity(a),'benchmark':state['benchmark']})
    return state


def report(state, diagnostics=None, sources=None):
    a=state['account']; value=e.equity(a); profit=value-e.START; b=state['benchmark']; p=state['pending']
    lines=['# Financial Advisor — paper portfolio','',f"**Market session:** {state['last_date']} | **Data feed:** {state['feed']}",
           '', '| Metric | Value |','|---|---:|',f'| Starting balance | ${e.START:.2f} |',f'| Current balance | ${value:.4f} |',
           f'| Profit / loss | ${profit:+.4f} ({profit/e.START:+.2%}) |',f'| Cash | ${a["cash"]:.4f} |',
           f'| Exposure ({a["asset"]}) | ${a["holding"]:.4f} |',f'| SPY comparison | ${b:.4f} |',
           f'| Cash comparison | ${e.START:.2f} |',f'| Excess return vs SPY | {(value-b)/e.START:+.2%} |',
           f'| Maximum drawdown | {a["max_drawdown"]:.2%} |',f'| Simulated trading costs | ${a["costs"]:.4f} |',f'| Fills | {a["trades"]} |',
           '',f'**Next-open target:** {p["target"]} ({p["strategy"]})',f'**Risk halt:** {a["halted"]}',
           '', '**Decision reason**  '+monitor.reason(p), '', '## Isolated 34/40 trend test', '', monitor.summary(state),
           '', '## Latest strategy research','', '| Strategy | Train return | Validation return | Validation drawdown | Score (points) | Assessment |','|---|---:|---:|---:|---:|---|']
    if p.get('review'):
        lines.insert(lines.index('## Latest strategy research'), '**Counterargument:** '+p['review']['counterargument']+'\n')
    for x in state['research'][-1]['candidates']:
        lines.append(f'| {x["name"]} | {x["training"]["return"]:+.2%} | {x["validation"]["return"]:+.2%} | {x["validation"]["drawdown"]:.2%} | {100*x["validation"]["score"]:+.2f} | {monitor.verdict(x)} |')
    lines += ['', '## Recent audit events','']
    for event in state['events'][-10:]:
        if event['kind']=='decision': lines.append(f'- {event["date"]}: target {event["target"]}; {monitor.reason(event)}.')
        else:
            lines.append(f'- {event["date"]}: {len(event["fills"])} simulated fill(s); balance ${event["equity"]:.4f}'+ (' (catch-up)' if event['missed_session'] else '')+'.')
            for f in event['fills']: lines.append(f'  - {f["side"]} {f["symbol"]}: ${f["notional"]:.4f} notional; ${f["cost"]:.4f} cost.')
    if diagnostics:
        lines += ['', '## Crash and recovery diagnostics', ''] + ['- '+x for x in stress.summary(diagnostics)]
    if sources:
        lines += ['', '## Research coverage', '']
        for name, detail in sources.items():
            extra = ', '.join(f'{k.replace("_"," ")} {v}' for k,v in detail.items()
                              if k not in ('age_seconds','status','checked_at') and v is not None)
            lines.append(f"- {name.replace('_',' ')} · {detail['status']}" + (' · '+extra if extra else ''))
    lines += lab.report_lines(state)
    lines += v3.report_lines(state)
    lines += capital.report_lines(state)
    info=state['research'][-1].get('lab',{})
    if 'stress_holdout' in info:
        lines.append(f'**Double-cost holdout stress:** {info["stress_holdout"]["return"]:+.2%} return.')
    lines += ['', 'Simulation only. Adjusted-price returns and IEX/SIP bars are not executable quotes. No real orders, taxes, guaranteed returns, or personalized financial advice.',
              'Validation selects rules; the later holdout is diagnostic only. Rolling holdouts overlap; forward performance is the meaningful experiment.']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--legal-archive',type=Path,help='Read-only research-v11 directory from the public archive')
    parser.add_argument('--output',type=Path,default=Path('output'))
    parser.add_argument('--research-only',action='store_true',help='Collect context without settling or generating paper trades')
    parser.add_argument('--same-session', action='store_true', help='Refresh only the saved session on deployment')
    parser.add_argument('--no-context',action='store_true',help='Daily portfolio only')
    parser.add_argument('--check-data',action='store_true',help='Read-only daily provider and alignment preflight; no portfolio writes')
    parser.add_argument('--check-sources',action='store_true',help='Read-only provider connectivity probes')
    args=parser.parse_args()
    if sum((args.research_only,args.no_context,args.check_data,args.check_sources))>1: parser.error('Conflicting modes')
    if args.check_sources:
        result=v5.readiness(v4.preflight())
        print(json.dumps(result,allow_nan=False))
        if not result['ready']: raise SystemExit(2)
        return
    if args.check_data:
        from .data import collect
        h,feed=collect()
        print(json.dumps({'status':'validated','feed':feed,'symbols':len(h),'sessions':len(h[e.BENCHMARK]),'last_session':h[e.BENCHMARK][-1]['date']},allow_nan=False))
        return
    execute(args)

def execute(args):
    mode='research' if args.research_only else 'daily'
    stage='checkpoint'
    result=None
    v6_result=None
    v5.health(args.output,mode,stage,'running')
    try:
        p=args.output/'state.json'
        state=v5.read_state(args.output)
        if not args.research_only:
            stage='market_data'
            v5.health(args.output,mode,stage,'running')
            history,feed=collect_cached(args.output/'cache')
            if getattr(args,'same_session',False) and (not state or state['last_date'] != history[e.BENCHMARK][-1]['date']):
                raise RuntimeError('Deployment refresh cannot settle a new session')
            stage='portfolio'
            v5.health(args.output,mode,stage,'running')
            state=run_cycle(history,state,feed)
            if 'trend_observer' not in state:
                # Install the new observer on a same-session upgrade. No account replay.
                monitor.track(state, history)
            atomic(p,json.dumps(state,indent=2,allow_nan=False)+'\n')
            stage='reports'
            v5.health(args.output,mode,stage,'running')
            atomic(args.output/'latest.md',report(state))
            atomic(args.output/'dashboard.html',dashboard.render(state))
            if not args.no_context:
                stage='v6_research'
                v5.health(args.output,mode,stage,'running')
                v6_result=v6.forward(args.output,history)
        if not args.no_context:
            stage='research'
            v5.health(args.output,mode,stage,'running')
            result=context.collect_context(args.output,include_slow=not args.research_only,write_latest=False)
            if result:
                result=intelligence.enrich(args.output,result,state,slow=not args.research_only,history=None if args.research_only else history,write_latest=False)
                ledger_path=args.output/'v4_intelligence.json'
                if ledger_path.exists():
                    result['v5_signal_review']=v5.signal_review(json.loads(ledger_path.read_text()))
        if v6_result is not None:
            result=result or {}
            result['v6']=v6_result
            stage='signal_comparison'
            v5.health(args.output,mode,stage,'running')
            result['v12']=v12.forward(args.output,history,feed,result,getattr(args,'legal_archive',None))
        elif result is not None and (args.output/'research_latest.json').exists():
            # Research-only snapshots do not advance the V6 accounts.
            p6=args.output/'v6_research.json'
            if p6.exists():
                x6=json.loads(p6.read_text())
                result['v6']={'status':'isolated_forward_research','last_date':x6['last_date'],'regime':x6['plans']['adaptive']['regime'],'accounts':[{'policy':k.split(':')[0],**v6.summary(a)} for k,a in x6['accounts'].items()]}
        if args.research_only and result is not None:
            ledger=v12.read(args.output)
            if ledger is not None:
                result['v12']=v12.summary(ledger)
        if result is not None:
            from . import court_review
            result['court_review'] = court_review.review(
                getattr(args, 'legal_archive', None), datetime.now(timezone.utc), state,
                os.environ.get('ADVISOR_WATCHLIST', ''))
        diagnostics = None
        path = args.output/'stress.json'
        if path.exists():
            diagnostics = json.loads(path.read_text())
            if result is not None:
                result['stress'] = diagnostics
        elif not args.research_only and not args.no_context:
            diagnostics = {'status':'unavailable', 'windows':{}}
            if result is not None:
                result['stress'] = diagnostics
        stage='final_reports'
        operational=v5.health(args.output,mode,stage,'running',snapshot=result)
        if state is not None:
            display=dict(result or {})
            display['operations']={**operational,'status':'completed','stage':'complete'}
            atomic(args.output/'dashboard.html',dashboard.render(state,display))
        if result is not None:
            context.atomic_json(args.output/'research_latest.json',result)
        if not args.research_only:
            final = report(state, diagnostics, operational['sources'])
            atomic(args.output/'latest.md', final)
            print(final)
        else:
            print('Research snapshot collected; no portfolio changes.')
        stage='complete'
        v5.health(args.output,mode,stage,'completed',snapshot=result)
    except Exception as exc:
        v5.health(args.output,mode,stage,'failed',snapshot=result,error=exc)
        raise

if __name__=='__main__': main()
