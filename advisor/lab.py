"""Bounded strategy discovery and independent forward experiments."""
from dataclasses import asdict
from statistics import stdev
from . import engine as e

MIN_SESSIONS=60
PROMOTION_MARGIN=.02

def regime(history,i):
    if i<60: return {'trend':'unknown','volatility':'unknown'}
    c=[b['c'] for b in history[e.BENCHMARK][i-60:i+1]]
    ret=c[-1]/c[0]-1
    vol=stdev([b/a-1 for a,b in zip(c[-21:],c[-20:])])*252**.5
    return {'trend':'rising' if ret>.05 else 'falling' if ret<-.05 else 'sideways',
            'volatility':'high' if vol>.25 else 'normal','return_60':ret,'annualized_volatility':vol}

def generated(history,end):
    bars=history[e.BENCHMARK]
    scale=min(.035,max(.005,stdev([bars[i]['c']/bars[i-1]['c']-1 for i in range(end-60,end)])))
    pool=[]
    for n in (8,13,34,89):
        for t in (40,80,120):
            if n<t:
                pool.extend([e.Strategy('momentum',n,t,round(scale*n**.5,4)),e.Strategy('trend',n,t)])
    for n in (4,7,12):
        for t in (40,80):
            pool.append(e.Strategy('reversion',n,t,round(scale*n**.5,4)))
    existing=set(e.candidates())
    return [s for s in dict.fromkeys(pool) if s not in existing][:24]

def discover(history,end):
    """Disjoint 252/63/63 windows. Holdout is diagnostic only.
    Rolling weekly windows overlap; subsequent forward results are the real test.
    """
    hold=end-63; val=hold-63; start=val-252
    if start<121: raise ValueError('Need 499 complete sessions')
    extra=generated(history,val)
    pool=list(dict.fromkeys(e.candidates()+extra))
    index=e.build_index(history)
    train=[(s,e.simulate(s,history,start,val,index=index)) for s in pool]
    return finalize(history,end,train,index)


def finalize(history,end,train,index,*,compact=False):
    """Use the same shortlist and validation gates for precomputed training rows."""
    hold=end-63; val=hold-63; start=val-252
    train.sort(key=lambda x:(x[1]['score'],x[0].name),reverse=True)
    shortlist=list(dict.fromkeys([s for s,_ in train[:8]]+[next(s for s,_ in train if s.kind==k) for k in ('cash','benchmark','momentum','trend','reversion')]))
    lookup=dict(train)
    rows=[{'strategy':asdict(s),'name':s.name,'training':lookup[s],
           'validation':e.simulate(s,history,val,hold,index=index)} for s in shortlist]
    rows.sort(key=lambda x:(x['validation']['score'],x['name']),reverse=True)
    best=next((x for x in rows if x['training']['score']>0 and x['validation']['score']>0 and x['validation']['return']>0),None)
    winner=e.Strategy(**best['strategy']) if best else e.Strategy('cash')
    families={}
    for kind in ('momentum','trend','reversion'):
        row=next((x for x in rows if x['strategy']['kind']==kind and x['training']['score']>0 and x['validation']['score']>0),None)
        families[kind]=row['strategy'] if row else asdict(e.Strategy('cash'))
    for x in rows:
        x['holdout']=e.simulate(e.Strategy(**x['strategy']),history,hold,end,index=index)
    return winner,rows,{'candidate_count':len(train),'generated_count':len(train)-len(e.candidates()),'families':families,
        'holdout':e.simulate(winner,history,hold,end,index=index),'training_results':[{'name':s.name,'strategy':asdict(s),'metrics':m} for s,m in train if not compact or s in shortlist], 'periods':{'training':[start,val],'validation':[val,hold],'holdout':[hold,end]}}

def init(state,date):
    if 'experiments' in state: return
    state['experiments']={k:{'account':e.account(),'strategy':asdict(e.Strategy('benchmark' if k=='benchmark' else 'cash')),
        'pending':None,'sessions':0,'started':date,'last_date':None,'returns':[]}
        for k in ('adaptive','momentum','trend','reversion','benchmark','cash')}
    state['promotion_history']=[]
    state['strategy_library']={}

def advance(state,history,i):
    date=history[e.BENCHMARK][i]['date']
    market=regime(history,i-1)
    for item in state.get('experiments',{}).values():
        if item['last_date'] is None or item['last_date']>=date: continue
        before=e.equity(item['account'])
        prior=item['pending']
        fills=e.step(item['account'],history,i,prior)
        item['pending']=None; item['sessions']+=1; item['last_date']=date
        item['returns'].append({'date':date,'return':e.equity(item['account'])/before-1,'equity':e.equity(item['account']),'regime':market,'target':prior,'fills':fills})

def configure(state,winner,info):
    state['experiments']['adaptive']['strategy']=asdict(winner)
    for k,s in info['families'].items(): state['experiments'][k]['strategy']=s

def score(item):
    return e.equity(item['account'])/e.START-1-item['account']['max_drawdown']

def choose_policy(state):
    ex=state['experiments']; baseline=max(0.,score(ex['adaptive']))
    eligible=[(score(ex[k]),k) for k in ('momentum','trend','reversion')
        if ex[k]['sessions']>=MIN_SESSIONS and not ex[k]['account']['halted'] and score(ex[k])>baseline+PROMOTION_MARGIN]
    return max(eligible)[1] if eligible else 'adaptive'

def signal(state,history,i):
    date=history[e.BENCHMARK][i]['date']
    for item in state['experiments'].values():
        item['pending']=e.CASH if item['account']['halted'] else e.target(e.Strategy(**item['strategy']),history,i)
        item['last_date']=date

def report_lines(state):
    lines=['','## Independent forward experiments','','| Policy | Balance | Sessions | Drawdown | Score |','|---|---:|---:|---:|---:|']
    for k,item in state.get('experiments',{}).items():
        a=item['account']
        lines.append(f'| {k} | USD {e.equity(a):.4f} | {item["sessions"]} | {a["max_drawdown"]:.2%} | {score(item):+.2%} |')
    market=state.get('market_regime',{})
    lines+=['',f'**Market regime:** {market.get("trend","unknown")} / {market.get("volatility","unknown")} volatility',
            f'**Selected forward policy:** {state.get("primary_policy","adaptive")}']
    info=state['research'][-1].get('lab')
    if info:
        lines += [f'**Search:** {info["candidate_count"]} candidates; {info["generated_count"]} generated.',
                  f'**Holdout:** {info["holdout"]["return"]:+.2%} return; {info["holdout"]["drawdown"]:.2%} drawdown.',
                  'Holdout is diagnostic, not a promotion criterion. Rolling holdouts overlap; forward accounts are independent.']
    library=state.get('strategy_library',{})
    lines += [f'**Strategy library:** {len(library)} distinct rules; {sum(x["status"]=="inactive" for x in library.values())} inactive after repeated validation failures.']
    lines += ['', '## Relative-strength research (observations only)', '', '| Symbol | 20-session return | Excess vs SPY | Annualized volatility |', '|---|---:|---:|---:|']
    for x in state.get('opportunities',[])[:5]:
        lines.append(f'| {x["symbol"]} | {x["return_20"]:+.2%} | {x["relative_to_spy"]:+.2%} | {x["annualized_volatility"]:.2%} |')
    return lines


def record_library(state, rows, info, date):
    """Keep failed and successful candidates; inactive labels are diagnostic,
    not a permanent ban that would contaminate temporal holdout selection."""
    library=state.setdefault('strategy_library',{})
    for x in info['training_results']:
        row=library.setdefault(x['name'],{'strategy':x['strategy'],'evaluations':0,
            'validation_passes':0,'validation_failures':0,'status':'training_only'})
        row['evaluations']+=1; row['last_seen']=date; row['latest_training']=x['metrics']
    for x in rows:
        row=library[x['name']]
        if x['strategy']['kind']=='cash':
            row.update(status='baseline', latest_validation=x['validation'], latest_holdout=x['holdout'])
            continue
        passed=x['training']['score']>0 and x['validation']['score']>0 and x['validation']['return']>0
        row['validation_passes' if passed else 'validation_failures']+=1
        row['latest_validation']=x['validation']; row['latest_holdout']=x['holdout']
        row['status']='eligible' if passed else ('inactive' if row['validation_failures']>=3 else 'rejected')
    finalists={x['name'] for x in rows}
    for name,row in library.items():
        if name not in finalists and row['status']=='eligible':
            row['status']='not_shortlisted'

def opportunities(history,i):
    """Descriptive scanner, not a trading recommendation or price prediction."""
    from statistics import mean
    if i<20: return []
    benchmark=history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-20]['c']-1
    result=[]
    for symbol,bars in history.items():
        c=[x['c'] for x in bars[i-20:i+1]]
        ret=c[-1]/c[0]-1
        vol=stdev([b/a-1 for a,b in zip(c,c[1:])])*252**.5
        volume=mean(x['v'] for x in bars[i-20:i])
        result.append({'symbol':symbol,'return_20':ret,'relative_to_spy':ret-benchmark,
                       'annualized_volatility':vol,'volume_ratio':bars[i]['v']/volume if volume else None})
    return sorted(result,key=lambda x:(x['relative_to_spy'],x['symbol']),reverse=True)
