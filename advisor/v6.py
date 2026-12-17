"""V6 isolated research: continuous simulations, causal regimes and turnover controls.
No real trades, no primary-account changes, no automatic promotion.
"""
import argparse, json, math
from datetime import date
from pathlib import Path
from statistics import mean, stdev
from collections import defaultdict
from . import engine as e, v3, data, context

VERSION=1
TIERS=(100,500,1000,5000)
POLICIES=('legacy_momentum','banded_momentum','banded_risk','adaptive','spy_control','cash')
COSTS={'base':e.COST,'double':2*e.COST,'wide_spread':3*e.COST}
WARMUP=126

def validate(h,etf_only=False):
    expected=set(data.SYMBOLS[:12] if etf_only else data.SYMBOLS)
    if set(h)!=expected: raise ValueError('Expected complete selected research universe')
    dates=[b['date'] for b in h['SPY']]
    if len(dates)<=WARMUP or dates!=sorted(set(dates)): raise ValueError('Insufficient or unordered sessions')
    for d in dates:
        if date.fromisoformat(d).isoformat()!=d: raise ValueError('Invalid date')
    for bars in h.values():
        if [b['date'] for b in bars]!=dates: raise ValueError('Unaligned sessions')
        for b in bars:
            if not all(math.isfinite(b[k]) and b[k]>0 for k in ('o','h','l','c','v')): raise ValueError('Invalid OHLCV')
            if b['l']>min(b['o'],b['c']) or b['h']<max(b['o'],b['c']): raise ValueError('Invalid OHLC range')
    return dates

def regime(h,i):
    if i<120: raise ValueError('Regime warmup required')
    c=[b['c'] for b in h['SPY'][i-120:i+1]]
    ret=c[-1]/c[-61]-1
    vol=stdev([y/x-1 for x,y in zip(c[-21:-1],c[-20:])])*math.sqrt(252)
    dd=c[-1]/max(c[-21:])-1
    if dd<=-.12 or (vol>=.40 and ret<-.06): label='crash'
    elif ret<=-.06 and c[-1]<mean(c): label='bear'
    elif ret>=.10 and c[-1]>mean(c): label='strong_bull'
    elif ret>=.025 and c[-1]>mean(c): label='slow_growth'
    else: label='sideways'
    return {'label':label,'return_60':ret,'annual_volatility_20':vol,'drawdown_20':dd}

def plans(h,i,previous):
    """Only bars through the decision close; cadence uses the existing calendar-day convention."""
    r=regime(h,i); d=h['SPY'][i]['date']
    result={}
    for policy,spec in [('legacy_momentum','momentum_lowvol'),('banded_momentum','momentum_lowvol'),('banded_risk','risk_balanced')]:
        if policy=='banded_momentum':
            signal=result['legacy_momentum']['signal']
        else:
            signal=v3.rebalance_signal(spec,h,i,previous.get(policy,{}).get('signal'))
        result[policy]={'target':signal['target'],'signal':signal,'regime':r['label'],'strategy':spec,'date':d}
    label=r['label']
    spec,exposure={'strong_bull':('momentum_lowvol',.80),'slow_growth':('risk_balanced',.65),
        'sideways':('contrarian',.45),'bear':('low_volatility',.30),'crash':('control_cash',0.)}[label]
    old=previous.get('adaptive',{})
    prior=old.get('signal') if old.get('strategy')==spec and old.get('regime')==label else None
    signal=v3.rebalance_signal(spec,h,i,prior)
    # Volatility scaling is a predetermined hypothesis, not fitted to the test.
    scale=min(1.,.20/max(.01,r['annual_volatility_20']))
    raw=signal['target']
    target={s:w*exposure/e.MAX_WEIGHT*scale for s,w in raw.items()} if isinstance(raw,dict) else {}
    result['adaptive']={'target':target,'signal':signal,'regime':label,'strategy':spec,'date':d}
    for policy,t in [('spy_control','SPY'),('cash',{})]:
        result[policy]={'target':t,'regime':label,'strategy':policy,'date':d}
    return result

def account(start):
    a=v3.account(); a.update(cash=float(start),peak=float(start))
    return {'start':start,'account':a,'basis':{},'exits':[],'daily':[],
            'regime_growth':{},'pending':None,'retired':False,'retirement':None,'turnover':0.,
            'skipped_rebalances':0,'cash_sessions':0}

def fit(raw,item):
    if not isinstance(raw,dict): return raw
    equity=e.equity(item['account'])
    limit={100:4,500:3,1000:4,5000:5}[item['start']]
    minimum=5. if item['start']==100 else 25.
    return {s:w for s,w in sorted(raw.items(),key=lambda x:(-x[1],x[0]))[:limit] if w*equity>=minimum}

def band_target(a,h,i,target,minimum=5.,band=.035):
    """Decide whether to rebalance at the open; no use of today's close.
    Existing exits and target-limit corrections override tolerance. A skipped rebalance
    preserves drift, not a guarantee of intraday limits.
    """
    if target is None: return None,False
    desired=v3.weights(target,h)
    pos={s:v*h[s][i]['o']/h[s][i-1]['c'] for s,v in a['positions'].items()}
    eq=a['cash']+sum(pos.values())
    if eq<=0 or a['halted'] or not desired: return target,False
    if 1-eq/a['peak']>=e.MAX_DRAWDOWN: return target,False
    if set(pos)!=set(desired): return target,False
    weights={s:v/eq for s,v in pos.items()}
    cap=e.MAX_WEIGHT if isinstance(target,str) else v3.CAP
    if sum(weights.values())>e.MAX_WEIGHT+1e-9 or any(w>cap+1e-9 for w in weights.values()):
        return target,False
    differences=[abs(weights[s]-desired[s]) for s in desired]
    if max(differences,default=0.)<=band or max(differences,default=0.)*eq<minimum:
        return None,True
    return target,False

def record_exits(item,h,i,fills,opening,plan):
    """Average-cost synthetic lots, including fees; SPY is a hindsight comparison, not a signal."""
    basis=item['basis']; day=h['SPY'][i]['date']; spy=h['SPY'][i]['o']
    for f in fills:
        s=f['symbol']; n=f['notional']; fee=f['cost']
        if f['side']=='BUY':
            b=basis.setdefault(s,{'cost':0.,'spy_units':0.,'first':day,'entry_strategy':(plan or {}).get('strategy','prior'),
                'entry_regime':(plan or {}).get('regime','unknown')})
            b['cost']+=n+fee; b['spy_units']+=(n+fee)/spy
            opening[s]=opening.get(s,0.)+n
        else:
            b=basis[s]; frac=min(1.,n/opening[s])
            cost=b['cost']*frac; ref=b['spy_units']*frac*spy; proceeds=n-fee
            item['exits'].append({'symbol':s,'entry_date':b['first'],'exit_date':day,'basis':cost,
                'proceeds':proceeds,'net_pnl':proceeds-cost,'spy_counterfactual_pnl':ref-cost,
                'excess_dollars':proceeds-ref,'full_exit':frac>=1-1e-9,'entry_strategy':b['entry_strategy'],
                'entry_regime':b['entry_regime'],'exit_strategy':(plan or {}).get('strategy','risk_or_prior'),
                'exit_reason':'drawdown_halt' if item['account']['halted'] else 'allocation_change',
                'note':'Descriptive comparison, not a causal explanation'})
            b['cost']-=cost; b['spy_units']*=1-frac; opening[s]-=n
            if frac>=1-1e-9: basis.pop(s)

def step(item,policy,h,i,plan,cost):
    a=item['account']; before=e.equity(a)
    opening={s:v*h[s][i]['o']/h[s][i-1]['c'] for s,v in a['positions'].items()}
    target=plan['target'] if plan is not None else None
    if item['retired']: target={}
    if policy not in ('legacy_momentum','spy_control','cash') and target is not None:
        target=fit(target,item)
        target,skipped=band_target(a,h,i,target,5. if item['start']==100 else 10.)
        item['skipped_rebalances']+=int(skipped)
    fills=v3.portfolio_step(a,h,i,target,cost)
    if fills: record_exits(item,h,i,fills,opening,plan)
    value=e.equity(a); r=value/before-1 if before else 0.
    label=(plan or {}).get('regime','unobserved')
    item['regime_growth'][label]=item['regime_growth'].get(label,1.)*(1+r)
    item['turnover']+=sum(f['notional'] for f in fills)/max(before,1e-9)
    item['cash_sessions']+=int(not a['positions'])
    item['daily'].append({'date':h['SPY'][i]['date'],'return':r,'equity':value,'observed':plan is not None,
        'regime':label,'fills':len(fills)})

def review(item,control):
    """Retire only a forward experiment after paired observations; never select a primary strategy."""
    x={r['date']:r['return'] for r in item['daily'] if r['observed']}
    y={r['date']:r['return'] for r in control['daily'] if r['observed']}
    days=sorted(x.keys()&y.keys())
    if len(days)<126: return {'status':'insufficient_forward_data','paired_sessions':len(days)}
    # Two chronological halves, compounded relative returns.
    def excess(ds): return math.prod(1+x[d] for d in ds)-math.prod(1+y[d] for d in ds)
    split=len(days)//2; halves=[excess(days[:split]),excess(days[split:])]
    return {'status':'retirement_candidate' if max(halves)<-.02 else 'continue_research',
            'paired_sessions':len(days),'half_excess':halves,'trade_authorized':False}

def hypotheses(item):
    """Bounded follow-up research proposals; nothing is auto-promoted or traded."""
    exits=item['exits']
    rows=[]
    if len(exits)>=20:
        poor=sum(x['excess_dollars']<0 for x in exits)
        if poor/len(exits)>=.6:
            rows.append({'hypothesis':'test_slower_exit_or_alternative_entry_filter','evidence':'at least 60% of exit events lagged SPY counterfactual',
                         'observations':len(exits),'status':'unvalidated_followup'})
    if len(item['daily'])>=63 and item['account']['costs']/item['start']>=.02:
        rows.append({'hypothesis':'test_wider_rebalance_band','candidate_bands':[.05,.075],
                     'evidence':'cumulative modeled fees exceed 2% of initial capital','status':'unvalidated_followup'})
    if item['account']['halted']:
        rows.append({'hypothesis':'test_lower_volatility_target','candidate_vol_targets':[.10,.15],
                     'evidence':'permanent drawdown halt triggered','status':'unvalidated_followup'})
    return rows

def summary(item):
    a=item['account']; start=item['start']; n=len(item['daily'])
    value=e.equity(a); rs=[r['return'] for r in item['daily']]
    closed=[x for x in item['exits'] if x['full_exit']]
    return {'start':start,'balance':value,'return':value/start-1,
        'annualized_return':(value/start)**(252/n)-1 if n else None,
        'drawdown':a['max_drawdown'],'costs':a['costs'],'fills':a['trades'],'halted':a['halted'],
        'retired':item['retired'],'retirement':item['retirement'],'sessions':n,
        'turnover':item['turnover'],'skipped_rebalances':item['skipped_rebalances'],
        'cash_sessions':item['cash_sessions'],'risk_ratio':mean(rs)/stdev(rs)*math.sqrt(252) if len(rs)>1 and stdev(rs)>1e-12 else None,
        'regime_returns':{k:v-1 for k,v in item['regime_growth'].items()},
        'exit_events':len(item['exits']),'full_exits':len(closed),'losing_exit_events':sum(x['net_pnl']<0 for x in item['exits']),
        'worse_than_spy_exit_events':sum(x['excess_dollars']<0 for x in item['exits']),
        'recent_exits':item['exits'][-10:],'followup_hypotheses':hypotheses(item)}

def continuous(h,costs=None,etf_only=False):
    dates=validate(h,etf_only); costs=COSTS if costs is None else costs
    if not costs or any(not 0<=x<1 for x in costs.values()): raise ValueError('Invalid cost scenarios')
    registry={(scenario,policy,start):account(start) for scenario in costs for policy in POLICIES for start in TIERS}
    previous={}; regimes=defaultdict(int)
    for i in range(WARMUP,len(dates)):
        previous=plans(h,i-1,previous); regimes[previous['adaptive']['regime']]+=1
        for (scenario,policy,start),item in registry.items():
            step(item,policy,h,i,previous[policy],costs[scenario])
    # No retrospective retirement or balance resets; compare fixed rules.
    rows=[{'scenario':scenario,'policy':policy,**summary(item),
        'retirement_diagnostic':review(item,registry[(scenario,'spy_control',start)])}
        for (scenario,policy,start),item in registry.items()]
    spy=h['SPY'][-1]['c']/h['SPY'][WARMUP]['o']-1
    return {'status':'historical_diagnostic_only','first':dates[WARMUP],'last':dates[-1],
        'universe':'etf_only' if etf_only else 'fixed_20','warmup_sessions':WARMUP,'sessions':len(dates)-WARMUP,'regimes':dict(regimes),'results':rows,
        'unrestricted_spy_return_before_costs':spy,'cost_rates':costs,
        'limitations':'Fixed surviving universe; ex-post sample choice; adjusted daily prices; no interest, taxes or actual spreads. Permanent risk halt. No evidence of future profit.'}

def compare_sources(first,second,tolerance=.005):
    """Compare consecutive aligned adjusted close returns, not incompatible absolute prices.
    Report discrepancies rather than certify identity. Inputs must be independently sourced.
    """
    out={}
    for s in sorted(first.keys()&second.keys()):
        a={b['date']:b['c'] for b in first[s]}; b={r['date']:r['c'] for r in second[s]}
        # Only adjacent observations in both original calendars.
        pairs=set(zip(sorted(a),sorted(a)[1:]))&set(zip(sorted(b),sorted(b)[1:]))
        errors=[abs(a[y]/a[x]-b[y]/b[x]) for x,y in pairs if min(a[x],a[y],b[x],b[y])>0]
        out[s]={'overlapping_returns':len(errors),'discrepancies':sum(x>tolerance for x in errors),
            'max_difference':max(errors,default=None),'status':'compared' if errors else 'insufficient_overlap'}
    return out

def forward(output,h):
    """Separate checkpoint; only observed decisions can be filled. Never backfill signals."""
    dates=validate(h); p=output/'v6_research.json'
    if p.exists():
        ledger=json.loads(p.read_text())
        if ledger.get('schema')!=VERSION or ledger.get('universe')!=sorted(h): raise ValueError('V6 checkpoint incompatible')
    else:
        ledger={'schema':VERSION,'universe':sorted(h),'last_date':dates[-1],'plans':{},
            'accounts':{f'{policy}:{start}':account(start) for policy in POLICIES for start in (TIERS if policy=='adaptive' else (100,))}}
    if ledger['last_date'] not in dates: raise ValueError('V6 checkpoint outside history; do not reset')
    for i in range(dates.index(ledger['last_date'])+1,len(dates)):
        for key,item in ledger['accounts'].items():
            policy=key.split(':')[0]
            step(item,policy,h,i,item['pending'],e.COST); item['pending']=None
        ledger['last_date']=dates[i]
    today=dates[-1]
    if not ledger['plans'] or ledger['plans']['adaptive']['date']!=today:
        ledger['plans']=plans(h,len(dates)-1,ledger['plans'])
        control=ledger['accounts']['spy_control:100']
        for key,item in ledger['accounts'].items():
            policy=key.split(':')[0]
            if policy not in ('cash','spy_control') and not item['retired']:
                # Evaluate periodically, not every noisy market day.
                n=sum(r['observed'] for r in item['daily'])
                if n>=126 and n%63==0:
                    r=review(item,control)
                    if r['status']=='retirement_candidate':
                        item['retired']=True; item['retirement']={**r,'date':today}
            item['pending']={**ledger['plans'][policy]}
            if item['retired']: item['pending']['target']={}
        context.atomic_json(p,ledger)
    return {'status':'isolated_forward_research','last_date':today,'regime':ledger['plans']['adaptive']['regime'],
        'accounts':[{'policy':k.split(':')[0],**summary(a)} for k,a in ledger['accounts'].items()]}

def main():
    p=argparse.ArgumentParser(); p.add_argument('history',type=Path)
    p.add_argument('--etf-only',action='store_true'); p.add_argument('--second-source',type=Path); p.add_argument('--output',type=Path)
    args=p.parse_args(); h=json.loads(args.history.read_text())
    if args.etf_only: h={s:h[s] for s in data.SYMBOLS[:12]}
    r=continuous(h,etf_only=args.etf_only)
    r['cross_provider_check']=compare_sources(h,json.loads(args.second_source.read_text())) if args.second_source else {'status':'not_supplied'}
    content=json.dumps(r,indent=2,allow_nan=False)
    if args.output: args.output.write_text(content+'\n')
    else: print(content)
if __name__=='__main__': main()
