"""Atomic persistent paper account, audit log, and Markdown/JSON reports."""
import argparse, json, os, tempfile
from pathlib import Path
from dataclasses import asdict
from datetime import datetime, timezone
from . import engine as e
from .data import collect


def atomic(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            f.write(content); f.flush(); os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def run_cycle(history, state=None, feed='fixture'):
    dates = [b['date'] for b in history[e.BENCHMARK]]
    if len(dates)<499 or dates!=sorted(set(dates)) or any([b['date'] for b in bars]!=dates for bars in history.values()):
        raise ValueError('Unaligned or insufficient daily history')
    last=len(dates)-1
    if state is None:
        state={'schema':1,'account':e.account(),'last_date':None,'pending':None,'strategy':None,
               'benchmark':e.START,'events':[],'research':[],'feed':feed,'universe':sorted(history)}
    if state['schema']!=1 or state['feed']!=feed or state['universe']!=sorted(history):
        raise ValueError('State schema, feed, or universe changed; refusing to mix experiments')
    prev=state['last_date']
    if prev == dates[-1]: return state
    if prev and prev not in dates: raise ValueError('Checkpoint absent from market history; refusing to reset')
    if prev:
        for i in range(dates.index(prev)+1,last+1):
            pending=state['pending']; desired=pending['target'] if pending else None
            fills=e.step(state['account'],history,i,desired)
            state['pending']=None
            state['benchmark']*=history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-1]['c']
            state['events'].append({'date':dates[i],'kind':'settlement','fills':fills,'equity':e.equity(state['account']),
                                    'benchmark':state['benchmark'],'missed_session':i!=last,'order':pending})
    week=datetime.fromisoformat(dates[-1]).isocalendar()[:2]
    if state['strategy'] is None or tuple(state.get('selection_week',[]))!=week:
        strategy, research=e.search(history,len(dates))
        state['strategy']=asdict(strategy); state['selection_week']=list(week)
        state['research'].append({'date':dates[-1],'selected':strategy.name,'candidates':research})
    strategy=e.Strategy(**state['strategy']); a=state['account']
    desired=e.CASH if a['halted'] else e.target(strategy,history,last)
    pending={'signal_date':dates[-1],'target':desired,'strategy':strategy.name,
             'reason':'drawdown circuit breaker' if a['halted'] else 'validated rule; next available session open'}
    state['pending']=pending; state['last_date']=dates[-1]
    state['events'].append({'kind':'decision','date':dates[-1],**pending,'equity':e.equity(a),'benchmark':state['benchmark']})
    return state


def report(state):
    a=state['account']; value=e.equity(a); profit=value-e.START; b=state['benchmark']; p=state['pending']
    lines=['# Financial Advisor — paper portfolio','',f"**Market session:** {state['last_date']} | **Data feed:** {state['feed']}",
           '', '| Metric | Value |','|---|---:|',f'| Starting balance | ${e.START:.2f} |',f'| Current balance | ${value:.4f} |',
           f'| Profit / loss | ${profit:+.4f} ({profit/e.START:+.2%}) |',f'| Cash | ${a["cash"]:.4f} |',
           f'| Exposure ({a["asset"]}) | ${a["holding"]:.4f} |',f'| SPY comparison | ${b:.4f} |',
           f'| Cash comparison | ${e.START:.2f} |',f'| Excess return vs SPY | {(value-b)/e.START:+.2%} |',
           f'| Maximum drawdown | {a["max_drawdown"]:.2%} |',f'| Simulated trading costs | ${a["costs"]:.4f} |',f'| Fills | {a["trades"]} |',
           '',f'**Next-open target:** {p["target"]} ({p["strategy"]})',f'**Risk halt:** {a["halted"]}',
           '', '## Latest strategy research','', '| Strategy | Train return | Validation return | Validation drawdown |','|---|---:|---:|---:|']
    for x in state['research'][-1]['candidates']:
        lines.append(f'| {x["name"]} | {x["training"]["return"]:+.2%} | {x["validation"]["return"]:+.2%} | {x["validation"]["drawdown"]:.2%} |')
    lines += ['', '## Recent audit events','']
    for event in state['events'][-10:]:
        if event['kind']=='decision': lines.append(f'- {event["date"]}: target {event["target"]}; {event["reason"]}.')
        else:
            lines.append(f'- {event["date"]}: {len(event["fills"])} simulated fill(s); balance ${event["equity"]:.4f}'+ (' (catch-up)' if event['missed_session'] else '')+'.')
            for f in event['fills']: lines.append(f'  - {f["side"]} {f["symbol"]}: ${f["notional"]:.4f} notional; ${f["cost"]:.4f} cost.')
    lines += ['', 'Simulation only. Adjusted-price returns and IEX/SIP bars are not executable quotes. No real orders, taxes, guaranteed returns, or personalized financial advice.',
              'Validation is used for strategy selection, not an independent final test. Forward results are the meaningful experiment.']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,default=Path('output')); args=parser.parse_args()
    p=args.output/'state.json'
    if not p.exists() and (args.output/'latest.md').exists(): raise RuntimeError('Missing state; refusing to reset portfolio')
    state=json.loads(p.read_text()) if p.exists() else None
    history,feed=collect(); state=run_cycle(history,state,feed)
    atomic(p,json.dumps(state,indent=2,allow_nan=False)+'\n')
    atomic(args.output/'latest.md',report(state))
    print(report(state))

if __name__=='__main__': main()
