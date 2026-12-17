"""V7 offline-only research. No orders, primary state, or automatic promotion."""
import argparse
import json
import math
from datetime import date
from pathlib import Path
from statistics import mean, stdev
from . import engine as e, v3, v6, data

WARMUP=201
CADENCES=(1,5,21)
POLICIES=('momentum','balanced','trend_spy','buy_hold_spy','risk_spy','cash')
SOFT=.10
HARD=e.MAX_DRAWDOWN
COOLDOWN=10

def indicators(h,i):
    if i<200: raise ValueError('Need 201 prior closes')
    c=[b['c'] for b in h['SPY'][i-200:i+1]]
    ret=c[-1]/c[-64]-1
    vol=stdev([y/x-1 for x,y in zip(c[-21:-1],c[-20:])])*math.sqrt(252)
    trend=c[-1]>mean(c[-200:])
    short=c[-1]>mean(c[-50:])
    draw=c[-1]/max(c[-63:])-1
    stable=trend and short and ret>0 and vol<.30
    crash=draw<-.12 or (ret<-.08 and vol>.35)
    return {'stable':stable,'crash':crash,'trend':trend,'short':short,'return63':ret,'vol':vol,
            'regime':'crash' if crash else 'bear' if not trend and ret<0 else
            'bull' if stable and ret>.08 else 'growth' if stable else 'sideways'}

def risk_state(a,r,signal):
    """Close-observed state; never resets lifetime peak or the hard halt."""
    dd=1-e.equity(a)/a['peak']
    old=r['mode']
    if a['halted'] or dd>=HARD:
        r['mode']='hard_halt'; r['streak']=0
    elif r['mode']=='normal' and (dd>=SOFT or signal['crash']):
        r['mode']='defensive'; r['streak']=0; r['episodes']+=1
    elif r['mode']=='defensive':
        r['streak']=r['streak']+1 if signal['stable'] and not signal['crash'] else 0
        if r['streak']>=COOLDOWN:
            r['mode']='recovering'; r['streak']=0; r['reentries']+=1
    elif r['mode']=='recovering':
        if signal['crash'] or (not signal['trend'] and not signal['short']):
            r['mode']='defensive'; r['streak']=0; r['episodes']+=1
        elif dd<.05 and signal['stable']:
            r['mode']='normal'; r['streak']=0
        else:
            r['streak']=r['streak']+1 if signal['stable'] else 0
    if old!=r['mode']: r['transitions'].append([signal.get('date'),old,r['mode'],dd])
    if r['mode'] in ('defensive','hard_halt'): return 0.
    if r['mode']=='normal': return e.MAX_WEIGHT
    # Staged reentry, smaller than normal exposure, with remaining lifetime risk budget.
    return min(.60,.20+.20*(r['streak']//10),max(0.,(HARD-dd)*4))

def new_account(start):
    a=v3.account(); a.update(cash=float(start),peak=float(start))
    return a

def new_risk():
    return {'mode':'normal','streak':0,'episodes':0,'reentries':0,'transitions':[]}

def eligible_on(schedule,d,symbols):
    if schedule is None: return set(symbols)
    # Explicit dated membership intervals, inclusive start / exclusive end.
    return {s for s,intervals in schedule.items() if s in symbols and
            any(x['from']<=d and (x.get('until') is None or d<x['until']) for x in intervals)}

def target(policy,h,i,signal,eligible):
    if policy=='cash': return {}
    if policy in ('buy_hold_spy','risk_spy','trend_spy'):
        return {'SPY':1.} if 'SPY' in eligible and (policy!='trend_spy' or signal['trend']) else {}
    f=v3.features({s:h[s] for s in sorted(eligible)},i,63)
    scores=[]
    for s,x in f.items():
        if x['trend']<=0 or (policy=='momentum' and x['momentum']<=0): continue
        score=x['momentum']/x['vol'] if policy=='momentum' else 1/x['vol']
        scores.append((score,s))
    picks=sorted(scores,reverse=True)[:4]
    total=sum(max(0.,x[0]) for x in picks)
    return {s:score/total for score,s in picks} if total else {}

def size(raw,cap,vol,policy):
    if policy in ('risk_spy','buy_hold_spy','trend_spy'):
        return {s:min(cap,w*cap) for s,w in raw.items() if cap>0}
    exposure=min(cap,.18/max(vol,.01))
    return {s:min(v3.CAP,w*exposure) for s,w in raw.items() if exposure>0}

def execute(a,h,i,desired,cost,force=False,band=.05,minimum=5.):
    """Independent long-only synthetic ledger; next-open execution and daily risk marks."""
    pos=a['positions']
    for s in list(pos): pos[s]*=h[s][i]['o']/h[s][i-1]['c']
    v3.synchronize(a); e.mark(a)
    if a['halted']: desired={}; force=True
    if desired is not None:
        if any(s not in h or not math.isfinite(w) or not 0<w<=e.MAX_WEIGHT for s,w in desired.items()) or sum(desired.values())>e.MAX_WEIGHT+1e-9:
            raise ValueError('Invalid weights')
        eq=e.equity(a)
        budget=eq*(1-2*cost)
        def trade(s,delta):
            gross=abs(delta)
            if gross<1e-9: return
            fee=gross*cost
            if delta<0:
                pos[s]-=gross; a['cash']+=gross-fee
                if pos[s]<1e-9: pos.pop(s,None)
            else:
                pos[s]=pos.get(s,0.)+gross; a['cash']-=gross+fee
            a['trades']+=1; a['costs']+=fee
        for s in sorted(pos):
            delta=budget*desired.get(s,0.)-pos[s]
            if delta<0 and (force or s not in desired or -delta>=max(minimum,eq*band)):
                trade(s,delta)
        for s,w in sorted(desired.items()):
            delta=min(budget*w-pos.get(s,0.),a['cash']/(1+cost))
            if delta>0 and (force or delta>=max(minimum,eq*band)):
                trade(s,delta)
    for s in list(pos): pos[s]*=h[s][i]['c']/h[s][i]['o']
    v3.synchronize(a); e.mark(a)
    if a['cash']< -1e-8 or not math.isfinite(e.equity(a)) or any(x<0 for x in pos.values()):
        raise ValueError('Invalid ledger')

def simulate(h,start,stop,policy,cadence=5,capital=100,cost=e.COST,schedule=None):
    if policy not in POLICIES or cadence not in CADENCES or capital<=0 or not 0<=cost<.5:
        raise ValueError('Invalid simulation')
    if not WARMUP<=start<stop<=len(h['SPY']): raise ValueError('Invalid window')
    a=new_account(capital); r=new_risk(); raw={}; old_cap=None; last=-cadence
    returns=[]; cash_sessions=0; prior_members=None
    for i in range(start,stop):
        signal=indicators(h,i-1); d=h['SPY'][i-1]['date']; signal['date']=d
        members=eligible_on(schedule,d,h)
        cap=risk_state(a,r,signal)
        # Buy-and-hold control uses same hard halt but no soft overlay.
        if policy=='buy_hold_spy': cap=0. if a['halted'] else e.MAX_WEIGHT
        forced=old_cap is None or cap<old_cap-1e-9 or members!=prior_members
        cadence_due=i-last>=cadence
        if cadence_due or forced or cap> (old_cap or 0.)+1e-9:
            raw=target(policy,h,i-1,signal,members); last=i
            desired=size(raw,cap,signal['vol'],policy)
        else: desired=None
        # Exposure reduction at next open overrides trade minimum. Hard stops checked again at open.
        if cap==0: desired={}; forced=True
        if policy=='buy_hold_spy' and old_cap is not None and not a['halted'] and members==prior_members:
            desired=None
        before=e.equity(a)
        execute(a,h,i,desired,cost,force=forced,minimum=min(25.,max(2.,capital*.01)))
        returns.append(e.equity(a)/before-1)
        cash_sessions+=not bool(a['positions']); old_cap=cap; prior_members=members
    value=e.equity(a)
    vol=stdev(returns) if len(returns)>1 else 0.
    return {'policy':policy,'cadence':cadence,'start':capital,'balance':value,'return':value/capital-1,
            'annualized_return':(value/capital)**(252/len(returns))-1,'drawdown':a['max_drawdown'],
            'costs':a['costs'],'fills':a['trades'],'halted':a['halted'],'cash_sessions':cash_sessions,
            'episodes':r['episodes'],'reentries':r['reentries'],'transitions':r['transitions'],
            'risk_ratio':mean(returns)/vol*math.sqrt(252) if vol>1e-12 else None}

def tournament(h,etf_only=False,schedule=None,costs=None,tiers=v6.TIERS):
    dates=v6.validate(h,etf_only)
    costs=v6.COSTS if costs is None else costs
    windows={'continuous':(WARMUP,len(dates))}
    # Disjoint chronological diagnostics; previously seen history is NOT a virgin holdout.
    split=int(len(dates)*.7)
    if split>WARMUP and split<len(dates):
        windows.update(early=(WARMUP,split),late=(split,len(dates)))
    results=[]
    for window,(start,stop) in windows.items():
        benchmark=h['SPY'][stop-1]['c']/h['SPY'][start]['o']-1
        for scenario,cost in costs.items():
            for policy in POLICIES:
                for cadence in (CADENCES if policy in ('momentum','balanced','trend_spy','risk_spy') else (21,)):
                    for capital in tiers:
                        row=simulate(h,start,stop,policy,cadence,capital,cost,schedule)
                        results.append(dict(row,window=window,scenario=scenario,first=dates[start],last=dates[stop-1],
                                            unrestricted_spy_return_before_costs=benchmark))
    return {'status':'diagnostic_only','results':results,'membership':'supplied_intervals' if schedule else 'fixed_survivors',
            'limitations':'Previously inspected sample; adjusted daily prices; modeled costs; cash earns zero; gap losses may exceed stop; no promotion.'}

def main():
    p=argparse.ArgumentParser(); p.add_argument('history',type=Path); p.add_argument('--etf-only',action='store_true')
    p.add_argument('--second-source',type=Path); p.add_argument('--membership',type=Path); p.add_argument('--output',type=Path)
    args=p.parse_args(); h=json.loads(args.history.read_text())
    if args.etf_only: h={s:h[s] for s in data.SYMBOLS[:12]}
    result=tournament(h,args.etf_only,json.loads(args.membership.read_text()) if args.membership else None)
    result['source_check']=v6.compare_sources(h,json.loads(args.second_source.read_text())) if args.second_source else {'status':'not_supplied'}
    result['promotion_authorized']=False
    s=json.dumps(result,allow_nan=False,indent=2)
    if args.output: args.output.write_text(s+'\n')
    else: print(s)
if __name__=='__main__': main()
