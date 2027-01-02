"""V3: bounded hypotheses, diversified paper accounting and forward evidence.
No executable strategy generation, broker orders, or external-text instructions.
"""
import math, hashlib, json
from statistics import mean, stdev
from datetime import date
from . import engine as e

MIN_FORWARD=126
CAP=.35
# Immutable named hypotheses. Changing a specification requires a new ID.
SPECS={
    'swing_momentum':('momentum',10,3,5),
    'long_trend':('momentum',120,4,21),
    'low_volatility':('lowvol',60,4,5),
    'risk_balanced':('inversevol',60,5,5),
    'breakout':('breakout',55,3,5),
    'contrarian':('reversion',5,3,1),
    'momentum_lowvol':('blend',60,4,5),
    'momentum_lowvol_fast':('blend',20,3,5),
    'day_open_close':('momentum',10,3,1),
    'control_spy':('benchmark',1,1,1),
    'control_cash':('cash',1,1,1),
    'control_v2':('legacy',1,1,1),
}
BASE_NAMES=tuple(SPECS)
CHALLENGERS=tuple(k for k in BASE_NAMES if not k.startswith('control') and k!='day_open_close')
# Bounded factor grammar; a new composition has its own version and forward account.
for _kind in ('dual_momentum','risk_breakout','blend'):
    for _n in (20,40,80):
        for _count in (3,5):
            for _interval in (5,21):
                SPECS[f'invent_{_kind}_{_n}_{_count}_{_interval}']=(_kind,_n,_count,_interval)
MAX_INVENTIONS=8

def active_challengers(x):
    return tuple(k for k in x['accounts'] if k in CHALLENGERS or k.startswith('invent_'))
CRISES=(('global_financial_crisis','2008-09-01','2009-03-31'),
        ('covid_crash','2020-02-19','2020-04-30'),
        ('2022_bear_market','2022-01-03','2022-10-31'))

def account():
    return {**e.account(),'positions':{}}

def synchronize(a):
    a['holding']=sum(a['positions'].values())
    a['asset']=next(iter(a['positions'])) if len(a['positions'])==1 else ('MULTI' if a['positions'] else e.CASH)

def migrate(a):
    if 'positions' not in a:
        a['positions']={a['asset']:a['holding']} if a['asset']!=e.CASH and a['holding']>0 else {}
    synchronize(a)
    return a

def weights(target,history):
    if target is None: return None
    if isinstance(target,str):
        if target==e.CASH: return {}
        if target not in history: raise ValueError('Unknown target')
        return {target:e.MAX_WEIGHT}
    if not isinstance(target,dict): raise ValueError('Invalid target')
    if any(s not in history or not isinstance(w,(float,int)) or not math.isfinite(w) or w<=0 or w>CAP+1e-9 for s,w in target.items()):
        raise ValueError('Invalid diversified weights')
    if sum(target.values())>e.MAX_WEIGHT+1e-9: raise ValueError('Exposure limit')
    return target

def portfolio_step(a,history,i,target=None,cost_rate=e.COST,day=False,*,marker=e.mark,trim_only=False):
    """Prior signal, next open. Synthetic notional, self-financing after costs."""
    if not 0<=cost_rate<1: raise ValueError('Invalid cost')
    desired=weights(target,history)
    migrate(a); pos=a['positions']; fills=[]
    def fill(s,side,gross,price):
        if gross<=1e-10: return
        fee=gross*cost_rate
        if side=='SELL':
            pos[s]-=gross; a['cash']+=gross-fee
            if pos[s]<=1e-9: pos.pop(s,None)
        else:
            pos[s]=pos.get(s,0.)+gross; a['cash']-=gross+fee
        a['costs']+=fee; a['trades']+=1
        fills.append({'symbol':s,'side':side,'notional':gross,'cost':fee,'open':price})
    for s in list(pos):
        b=history[s]; pos[s]*=b[i]['o']/b[i-1]['c']
    synchronize(a); marker(a)
    if a['halted']: desired={}
    if desired is not None:
        # Reserve worst-case turnover costs before sizing targets; sell first.
        budget=e.equity(a)*(1-2*cost_rate)
        for s in sorted(pos):
            excess=pos[s]-budget*desired.get(s,0.)
            if excess>1e-9: fill(s,'SELL',excess,history[s][i]['o'])
        for s,w in sorted(desired.items()) if not trim_only else ():
            gross=min(max(0.,budget*w-pos.get(s,0.)),max(0.,a['cash'])/(1+cost_rate))
            fill(s,'BUY',gross,history[s][i]['o'])
    for s in list(pos):
        b=history[s][i]; pos[s]*=b['c']/b['o']
    synchronize(a); marker(a)
    if day:
        for s in sorted(pos):
            count=len(fills)
            fill(s,'SELL',pos[s],history[s][i]['c'])
            if len(fills)>count: fills[-1]['execution']='close'
    synchronize(a); marker(a)
    if a['cash'] < -1e-8 or not math.isfinite(e.equity(a)) or any(v<0 or not math.isfinite(v) for v in pos.values()):
        raise ValueError('Invalid diversified ledger')
    return fills

def primary_step(a,history,i,target):
    if isinstance(target,dict) or 'positions' in a:
        return portfolio_step(a,history,i,target)
    return e.step(a,history,i,target)

def features(history,i,n):
    if i<max(n,60): return {}
    out={}
    for s,b in history.items():
        closes=[x['c'] for x in b[i-60:i+1]]
        rets=[y/x-1 for x,y in zip(closes,closes[1:])]
        avg_r=sum(rets)/60
        vol=max(.0001,math.sqrt(sum((r-avg_r)*(r-avg_r) for r in rets)/59))
        cur=closes[-1]
        out[s]={'momentum':cur/b[i-n]['c']-1,'vol':vol,'trend':cur/(sum(closes)/61)-1,
                'breakout':cur/max(x['c'] for x in b[i-n:i])-1}
    return out

def target(name,history,i,legacy=None,previous=None):
    kind,n,count,interval=SPECS[name]
    if kind=='cash': return {}
    if kind=='benchmark': return e.BENCHMARK
    if kind=='legacy': return legacy if legacy is not None else e.CASH
    # Rebalance cadence anchored to the observed date, not the rolling cache index.
    if previous is not None and interval>1 and (date.fromisoformat(history[e.BENCHMARK][i]['date'])-date.fromisoformat(previous['date'])).days<interval:
        return previous['target']
    f=features(history,i,n)
    ranked=[]
    for s,x in f.items():
        if kind=='momentum': score=x['momentum'] if x['trend']>0 and x['momentum']>0 else None
        elif kind=='lowvol': score=-x['vol'] if x['trend']>0 else None
        elif kind=='inversevol': score=1/x['vol'] if x['trend']>0 else None
        elif kind=='breakout': score=x['breakout'] if x['breakout']>0 else None
        elif kind=='reversion': score=-x['momentum'] if x['trend']>0 and x['momentum']<0 else None
        elif kind=='dual_momentum':
            relative=x['momentum']-f[e.BENCHMARK]['momentum']
            score=relative if relative>0 and x['momentum']>0 and x['trend']>0 else None
        elif kind=='risk_breakout':
            score=x['breakout']/x['vol'] if x['breakout']>0 and x['trend']>0 else None
        else: score=x['momentum']/x['vol'] if x['trend']>0 and x['momentum']>0 else None
        if score is not None: ranked.append((score,s))
    picks=[s for _,s in sorted(ranked,reverse=True)[:count]]
    if not picks: return {}
    raw={s:(1/f[s]['vol'] if kind=='inversevol' else 1.) for s in picks}
    return {s:min(CAP,e.MAX_WEIGHT*w/sum(raw.values())) for s,w in raw.items()}

def rebalance_signal(name,h,i,previous=None,legacy=None):
    result=target(name,h,i,legacy,previous)
    d=h[e.BENCHMARK][i]['date']
    interval=SPECS[name][3]
    if previous is not None and interval>1 and (date.fromisoformat(d)-date.fromisoformat(previous['date'])).days<interval:
        return previous
    return {'date':d,'target':result}

def metrics(a):
    return {'return':e.equity(a)/e.START-1,'drawdown':a['max_drawdown'],
            'costs':a['costs'],'fills':a['trades'],'halted':a['halted']}

def replay(name,h,start,stop,cost=e.COST):
    a=account(); prev=None
    for i in range(start,stop):
        prev=rebalance_signal(name,h,i-1,prev)
        portfolio_step(a,h,i,prev['target'],cost,day=name=='day_open_close')
    return metrics(a)

def historical(h,end,names=None):
    # Train, validation and diagnostic holdout are disjoint within a cycle.
    # Fixed hypotheses are not fitted to holdout results.
    start=end-378; split=end-126; hold=end-63
    results={}
    for name in (names if names is not None else (*CHALLENGERS,'day_open_close','control_spy','control_cash')):
        train=replay(name,h,start,split)
        validation=replay(name,h,split,hold)
        stress=replay(name,h,split,hold,e.COST*2)
        results[name]={'train':train,'validation':validation,'double_cost_validation':stress,
                       'holdout_diagnostic':replay(name,h,hold,end),
                       'eligible':all(x['return']>0 and not x['halted'] for x in (train,validation,stress))}
    return results

def crisis_replay(h,names=('momentum_lowvol','risk_balanced','control_spy')):
    dates=[b['date'] for b in h[e.BENCHMARK]]; out={}
    for label,first,last in CRISES:
        ix=[i for i,d in enumerate(dates) if first<=d<=last]
        if not ix or dates[0]>first or dates[-1]<last or ix[0]<121:
            out[label]={'status':'insufficient_history'}
        else:
            out[label]={'status':'historical_replay','first':dates[ix[0]],'last':dates[ix[-1]],
                        'results':{n:replay(n,h,ix[0],ix[-1]+1) for n in names}}
    # Ex-post worst observed 21-session benchmark interval, diagnostic only.
    if len(dates)>=143:
        b=h[e.BENCHMARK]; i=min(range(142,len(b)),key=lambda j:b[j]['c']/b[j-21]['c'])
        out['worst_observed_21_sessions']={'status':'ex_post_diagnostic','first':dates[i-20],'last':dates[i],
            'results':{n:replay(n,h,i-20,i+1,e.COST*2) for n in names}}
    return out

def identity(name):
    return hashlib.sha256(json.dumps([name,SPECS[name]],separators=(',',':')).encode()).hexdigest()[:16]

def init(state):
    if 'v3' in state:
        old=state['v3']['registry']
        if set(old)!=set(state['v3']['accounts']) or not set(BASE_NAMES)<=set(old) or any(n not in SPECS or identity(n)!=value for n,value in old.items()): raise ValueError('V3 hypothesis registry changed; preserve existing experiment')
        return state['v3']
    x={'registry':{n:identity(n) for n in BASE_NAMES},'created':state['last_date'],
       'accounts':{n:{'account':account(),'pending':None,'rebalance':None,'returns':[]} for n in BASE_NAMES},
       'invention':[],'decisions':[],'outcomes':[],'reviews':[],'historical':{},'replay':{},'promotion_history':[],
       'active':None,'hash_head':'0'*64}
    state['v3']=x
    return x

def verify_journal(x):
    previous='0'*64
    for row in x['decisions']:
        event={k:v for k,v in row.items() if k not in ('hash','previous_hash')}
        payload=json.dumps(event,sort_keys=True,separators=(',',':'),allow_nan=False)
        digest=hashlib.sha256((previous+payload).encode()).hexdigest()
        if row['previous_hash']!=previous or row['hash']!=digest:
            raise ValueError('V3 decision journal integrity check failed')
        previous=digest
    if previous!=x['hash_head']: raise ValueError('V3 decision journal head mismatch')

def invent(x,h,end):
    """Generate bounded new factor combinations, pre-screen without holdout selection.
    Each candidate gets at most one trial at its immutable version.
    """
    if len(x['accounts'])-len(BASE_NAMES)>=MAX_INVENTIONS: return
    if sum(r['observed'] for r in x['accounts']['control_v2']['returns'])<5: return
    seen={row['name'] for row in x['invention']}
    candidates=[n for n in SPECS if n.startswith('invent_') and n not in seen]
    d=h[e.BENCHMARK][end-1]['date']
    candidates.sort(key=lambda n:hashlib.sha256((d+n).encode()).hexdigest())
    for n in candidates[:3]:
        spec=SPECS[n]; start=end-378; split=end-126; hold=end-63
        train=replay(n,h,start,split); valid=replay(n,h,split,hold,e.COST*2)
        passed=all(a['return']>0 and not a['halted'] for a in (train,valid))
        row={'name':n,'id':identity(n),'date':d,'spec':list(spec),
             'parents':{'dual_momentum':['long_trend','control_spy'],
                        'risk_breakout':['breakout','low_volatility'],
                        'blend':['swing_momentum','low_volatility']}[spec[0]],
             'training':train,'double_cost_validation':valid,'accepted_for_shadow':False}
        if passed and len(x['accounts'])-len(BASE_NAMES)<MAX_INVENTIONS:
            x['registry'][n]=identity(n)
            x['accounts'][n]={'account':account(),'pending':None,'rebalance':None,'returns':[]}
            row['accepted_for_shadow']=True
        x['invention'].append(row)

def journal(x,event):
    payload=json.dumps(event,sort_keys=True,separators=(',',':'),allow_nan=False)
    digest=hashlib.sha256((x['hash_head']+payload).encode()).hexdigest()
    record={**event,'previous_hash':x['hash_head'],'hash':digest}
    x['hash_head']=digest
    x['decisions'].append(record)

def advance(state,h,i):
    x=init(state); d=h[e.BENCHMARK][i]['date']
    results={}
    for name,item in x['accounts'].items():
        a=item['account']; before=e.equity(a); p=item['pending']
        # Do not invent missing signals; mark existing holdings only.
        portfolio_step(a,h,i,p['target'] if p else None,day=name=='day_open_close')
        ret=e.equity(a)/before-1 if before else 0.
        row={'date':d,'return':ret,'equity':e.equity(a),'observed':p is not None}
        if p:
            row['signal_date']=p['signal_date']; row['forecast']=p['forecast']
            if p['forecast'] is not None: row['brier']=(p['forecast']-float(ret>0))**2
        item['returns'].append(row); item['pending']=None
        results[name]=row
    if any(v['observed'] for v in results.values()):
        eligible={k:v['return'] for k,v in results.items() if v['observed']}
        active=x['active'] or 'control_v2'
        rejected={k:v for k,v in eligible.items() if k!=active}
        best=max(rejected,key=rejected.get) if rejected else active
        x['outcomes'].append({'date':d,'policy':active,'realized_shadow_return':eligible.get(active),
            'best_counterfactual':best,'best_shadow_return':eligible[best],
            'regret':max(0.,eligible[best]-eligible[active]) if active in eligible else None,
            'label':'ex post comparison, not achievable foresight','returns':eligible})

def compare(item,control):
    left={r['date']:r['return'] for r in item['returns'] if r['observed']}
    right={r['date']:r['return'] for r in control['returns'] if r['observed']}
    dates=sorted(left.keys()&right.keys())[-MIN_FORWARD:]
    if len(dates)<MIN_FORWARD: return {'pass':False,'sessions':len(dates)}
    diffs=[left[d]-right[d] for d in dates]
    blocks=[mean(diffs[i:i+7]) for i in range(0,126,7)]
    se=stdev(blocks)/math.sqrt(len(blocks))
    # Conservative heuristic, not a formal multiple-testing-adjusted p-value.
    lower=mean(blocks)-3.5*se
    return {'pass':lower>0 and mean(diffs[:63])>0 and mean(diffs[63:])>0,
            'sessions':len(dates),'mean_excess':mean(diffs),'heuristic_lower':lower}

def review(x,name):
    item=x['accounts'][name]; a=item['account']; hist=x['historical'].get(name,{})
    checks={k:compare(item,x['accounts'][k]) for k in ('control_cash','control_spy','control_v2')}
    reasons=[]
    if not hist.get('eligible'): reasons.append('historical and double-cost validation not passed')
    if a['halted'] or a['max_drawdown']>=.15: reasons.append('forward drawdown or risk halt')
    if not all(c['pass'] for c in checks.values()): reasons.append('insufficient persistent paired forward edge')
    return {'name':name,'eligible':not reasons,'reasons':reasons,'comparisons':checks,'metrics':metrics(a)}

def signal(state,h,i,weekly,*,offline_filter=None):
    x=init(state); d=h[e.BENCHMARK][i]['date']; legacy=state['pending']['target']
    if weekly or not x['historical']:
        invent(x,h,i+1)
        if offline_filter is None:
            x['historical']=historical(h,i+1,(*active_challengers(x),'day_open_close','control_spy','control_cash'))
            x['replay']=crisis_replay(h)
            reviews=[review(x,n) for n in active_challengers(x)]
        else:
            reviews=offline_filter(x,h,i+1)
        x['reviews'].append({'date':d,'candidates':reviews})
        passed=[r for r in reviews if r['eligible']]
        selected=max(passed,key=lambda r:r['metrics']['return']-r['metrics']['drawdown'])['name'] if passed else None
        if selected!=x['active']:
            x['promotion_history'].append({'date':d,'from':x['active'],'to':selected})
        x['active']=selected
    if x['active'] and x['accounts'][x['active']]['account']['halted']:
        x['promotion_history'].append({'date':d,'from':x['active'],'to':None,'reason':'shadow risk halt'})
        x['active']=None
    options={}
    for name,item in x['accounts'].items():
        if item['account']['halted']: proposed={}
        else:
            item['rebalance']=rebalance_signal(name,h,i,item['rebalance'],legacy)
            proposed=item['rebalance']['target']
        weights(proposed,h)
        observed=[r['return'] for r in item['returns'] if r['observed']][-60:]
        forecast=(1+sum(r>0 for r in observed))/(2+len(observed)) if len(observed)>=20 else None
        item['pending']={'signal_date':d,'target':proposed,'forecast':forecast}
        options[name]=item['pending'].copy()
    a=state['account']
    if x['active'] and not a['halted']:
        chosen=options[x['active']]['target']
        state['pending'].update(target=chosen,strategy='v3:'+x['active'],reason='independent forward and stress gates passed; next open')
    journal(x,{'date':d,'policy':x['active'] or 'control_v2','primary_target':state['pending']['target'],
               'hypotheses':options,'market_regime':state['market_regime']})

def report_lines(state):
    x=state.get('v3')
    if not x: return []
    rows=['','## V3 research laboratory','',f"**Primary policy:** {x['active'] or 'V2 (V3 challengers isolated)'}",
          f"**Decision audit hash:** {x['hash_head']}",'','| Hypothesis | USD | Observed sessions | Drawdown | Brier loss |','|---|---:|---:|---:|---:|']
    for n,item in x['accounts'].items():
        a=item['account']; b=[r['brier'] for r in item['returns'] if 'brier' in r]
        calibration=f'{mean(b):.4f}' if b else 'not enough observations'
        rows.append(f'| {n} | {e.equity(a):.4f} | {sum(r["observed"] for r in item["returns"])} | {a["max_drawdown"]:.2%} | {calibration} |')
    rows+=['',f"Bounded new combinations tested: {len(x['invention'])}; admitted to isolated forward trials: {sum(r['accepted_for_shadow'] for r in x['invention'])}.",'','### Independent challenge review']
    for r in x['reviews'][-1]['candidates'] if x['reviews'] else []:
        rows.append('- '+r['name']+': '+('; '.join(r['reasons']) or 'passed experimental gates'))
    rows+=['','### Market replay coverage (V3 daily feed only)']
    rows += [f'- {n}: {r["status"]}' for n,r in x['replay'].items()]
    if x['outcomes']:
        o=x['outcomes'][-1]
        rows += ['',f"Latest rejected alternative (ex post): {o['best_counterfactual']}; shadow return {o['best_shadow_return']:+.2%}."]
    rows += ['','All V3 accounts use isolated synthetic capital. Day open-close is a prior-day-signal approximation, not intraday execution. Research metadata cannot authorize trades. No statistical proof or guaranteed return.']
    return rows

def main():
    """Offline replay of a user-supplied aligned daily JSON history, no ledger writes."""
    import argparse
    from pathlib import Path
    p=argparse.ArgumentParser(); p.add_argument('history',type=Path); args=p.parse_args()
    h=json.loads(args.history.read_text()); dates=[b['date'] for b in h[e.BENCHMARK]]
    if dates!=sorted(set(dates)) or any([b['date'] for b in bars]!=dates for bars in h.values()): raise ValueError('Unaligned history')
    print(json.dumps(crisis_replay(h),indent=2,allow_nan=False))

if __name__=='__main__': main()
