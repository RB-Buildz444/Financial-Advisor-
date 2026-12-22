"""Public-only point-in-time research engine. No brokerage or primary portfolio state."""
from dataclasses import dataclass, asdict
from datetime import date
from functools import lru_cache
from statistics import mean, stdev
import math
import random
from . import engine as e, v7, v8, financial_accuracy as fa

NAN=float('nan')
WARMUP=201

def valid(x):
    return math.isfinite(x) and x>0

@dataclass(frozen=True)
class Spec:
    kind: str
    lookback: int=63
    cadence: int=21
    count: int=4
    def __post_init__(self):
        if self.kind not in ('momentum','balanced','blend','breakout','spy_trend','spy_hold','cash') or self.lookback not in (21,63,126) or self.cadence not in (5,21) or self.count not in (4,8):
            raise ValueError('Unsupported strategy')
    @property
    def id(self):
        return self.kind+':'+str(self.lookback)+':'+str(self.cadence)+':'+str(self.count)

BASE=(Spec('momentum'),Spec('balanced'),Spec('blend'),Spec('breakout'),Spec('spy_trend'),Spec('spy_hold'),Spec('cash'))

def evolve():
    # Immutable, bounded proposals, no arbitrary code or automatic promotion.
    return tuple(Spec(k,n,c,b) for k,n,c,b in (
        ('momentum',126,21,8),('balanced',21,5,8),('blend',126,21,4),
        ('breakout',63,5,4),('blend',21,21,8)))

class Market:
    """Column sequences by ticker: adjusted open/close, prior-day dollar-volume proxy,
    and actual-trade mask. Missing data remain NaN; never interpolate executions."""
    def __init__(self,days,columns,membership,settlements=None,rates=None,excluded=()):
        self.days=tuple(days); self.columns=columns; self.membership=membership
        self.settlements=settlements or {}; self.rates=rates or {}
        self.excluded=frozenset(excluded)
        if self.days!=tuple(sorted(set(self.days))) or len(self.days)<=WARMUP:
            raise ValueError('Invalid session calendar')
        if 'SPY' not in columns or any(len(x)!=len(self.days) for cols in columns.values() for x in cols):
            raise ValueError('Invalid price columns')
        for s,spans in membership.items():
            for a,b in spans:
                if b is not None and b<=a: raise ValueError('Invalid membership interval')
        for (d,s),ratio in self.settlements.items():
            if d not in self.days or s not in columns or not math.isfinite(ratio) or ratio<0:
                raise ValueError('Invalid settlement')
        spy=columns['SPY']
        if any(not valid(x) for x in spy[1]):
            raise ValueError('Missing SPY benchmark close')
        self.spy={'SPY':[{'date':d,'c':float(c)} for d,c in zip(self.days,spy[1])]}
        self._dates=tuple(date.fromisoformat(d) for d in self.days)
    @lru_cache(maxsize=8192)
    def members(self,i):
        d=self.days[i]
        return frozenset(s for s,spans in self.membership.items() if s not in self.excluded and s in self.columns
                         and any(a<=d and (b is None or d<b) for a,b in spans))
    @lru_cache(maxsize=8192)
    def regime(self,i):
        x=v7.indicators(self.spy,i)
        if x['stable'] and x['return63']<=.08 and self.spy['SPY'][i]['c']/max(b['c'] for b in self.spy['SPY'][i-125:i+1])-1<-.04:
            x['regime']='recovery'
        elif x['vol']>.30 and not x['crash']: x['regime']='volatile'
        return dict(x,date=self.days[i])
    def traded(self,s,i):
        o,c,liq,trade=self.columns[s]
        return bool(trade[i]) and valid(o[i]) and valid(c[i])
    @lru_cache(maxsize=1024)
    def features(self,i,n):
        result=[]
        for s in sorted(self.members(i)):
            o,c,liq,trade=self.columns[s]
            # Require actual, consecutive prices; suspended sessions do not look low-volatility.
            lo=i-max(60,n)
            if lo<0 or not all(bool(x) for x in trade[lo:i+1]): continue
            values=c[lo:i+1]
            if not all(valid(x) for x in values): continue
            if not valid(liq[i]): continue
            vol=max(.0001,stdev(float(y/x-1) for x,y in zip(values[-61:-1],values[-60:])))
            mom=float(c[i]/c[i-n]-1); trend=float(c[i]/mean(float(x) for x in values[-60:])-1)
            breakout=float(c[i]/max(c[i-n:i])-1)
            result.append((s,mom,trend,vol,breakout))
        return tuple(result)
    @lru_cache(maxsize=8192)
    def target(self,i,spec):
        if spec.kind=='cash': return ()
        if spec.kind in ('spy_hold','spy_trend'):
            return ('SPY',) if spec.kind=='spy_hold' or self.regime(i)['trend'] else ()
        scored=[]
        for s,mom,trend,vol,breakout in self.features(i,spec.lookback):
            if trend<=0: continue
            if spec.kind=='momentum': score=mom/vol if mom>0 else 0
            elif spec.kind=='balanced': score=1/vol
            elif spec.kind=='breakout': score=breakout/vol if breakout>0 else 0
            else: score=(mom+trend)/vol if mom>0 else 0
            if score>0: scored.append((score,s))
        return tuple(s for _,s in sorted(scored,reverse=True)[:spec.count])
    def interest(self,i):
        # Rates are observation-date quotes; only earlier dates are eligible.
        if not self.rates: return 0.
        d=self._dates[i]
        for j in range(i-1,max(-1,i-10),-1):
            key=self.days[j]
            if key in self.rates and (d-self._dates[j]).days<=10:
                r=self.rates[key]
                if not math.isfinite(r) or not -.1<=r<=.25: raise ValueError('Invalid annual cash rate')
                return r
        return 0.

class ShockSeries:
    def __init__(self,base,day,factor):
        self.base=base; self.day=day; self.factor=factor
    def __len__(self): return len(self.base)
    def __getitem__(self,i):
        if isinstance(i,slice): return [self[j] for j in range(*i.indices(len(self)))]
        if i<0: i+=len(self)
        if not 0<=i<len(self): raise IndexError(i)
        return self.base[i]*(self.factor if i>=self.day else 1.)

def shocked(m,day,factor):
    if not 0<=day<len(m.days) or not 0<factor<=1: raise ValueError('Invalid stress shock')
    cols={s:(ShockSeries(o,day,factor),ShockSeries(c,day,factor),liq,trade)
          for s,(o,c,liq,trade) in m.columns.items()}
    return Market(m.days,cols,m.membership,m.settlements,m.rates,m.excluded)

def simulate(m,spec,start,stop,capital=100.,cost=.0015,delay=1,shock=None,trace=False):
    """Close-observed signals, next executable open; unresolved holdings never sold fictitiously.
    Adjusted units embed dividends/splits. Liquidity/fees are scenario assumptions, not quotes."""
    if not WARMUP<=start<stop<=len(m.days) or not 0<capital or not 0<=cost<.05 or delay not in (1,2,3):
        raise ValueError('Invalid replay configuration')
    if shock is not None: m=shocked(m,*shock)
    a=v7.new_account(capital); risk=v7.new_risk(); shadow=fa.Shadow(capital)
    units={}; marks={}; pending=(); cap=0.; last=-10000; previous=capital
    fills=0; costs=0.; interest=0.; stale_days=0; settled=0; blocked=0; exits=0
    exposed=0; returns=[]; regimes={}; peak_day=start; recovery=0; longest=0; max_stale=0.
    seen=set(); removed=set()
    def price(s,i,which):
        return float(m.columns[s][which][i])
    def mark():
        a['holding']=sum(units[s]*marks[s] for s in units)
        e.mark(a)
        shadow.verify(a['cash'],units,marks,costs)
    for i in range(start,stop):
        # Cash accrues over actual calendar days; observation is lagged.
        dt=(m._dates[i]-m._dates[i-1]).days
        rate=m.interest(i)
        earned=a['cash']*((1+rate)**(dt/365)-1)
        a['cash']+=earned; interest+=earned
        shadow.accrue(rate,dt)
        j=i-delay
        signal=m.regime(j) if j>=200 else {'regime':'warmup','vol':1.}
        mark()
        next_cap=v7.risk_state(a,risk,signal) if j>=200 else 0.
        if spec.kind=='spy_hold' and j>=200: next_cap=0. if a['halted'] else e.MAX_WEIGHT
        if spec.kind=='cash': next_cap=0.
        members=m.members(j)
        # Membership decisions use the same delayed, as-of-close information.
        if j>=200 and (i-last>=spec.cadence or abs(next_cap-cap)>1e-9):
            pending=m.target(j,spec); last=i
        cap=next_cap
        for s in list(units):
            if (m.days[i],s) in m.settlements:
                ratio=m.settlements[(m.days[i],s)]
                a['cash']+=units.pop(s)*marks.pop(s)*ratio
                shadow.settle(s,ratio)
                settled+=1; continue
            if m.traded(s,i):
                marks[s]=price(s,i,0); shadow.mark(s,marks[s],m.days[i])
        mark()
        if a['halted']: cap=0.; pending=()
        if cap==0: desired={}
        else:
            exposure=cap if spec.kind.startswith('spy') else min(cap,.18/max(.01,signal['vol']))
            w=exposure/max(1,len(pending))
            desired={s:min(w, .80 if s=='SPY' else .35) for s in pending if s=='SPY' or s in members}
        eq=e.equity(a); budget=eq*(1-2*cost)
        def trade(s,dollars):
            nonlocal fills,costs,blocked
            if abs(dollars)<1e-8: return
            if not m.traded(s,i): blocked+=1; return
            p=price(s,i,0)
            # Never use today's full volume to decide today's opening trade.
            liq=next((float(m.columns[s][2][k]) for k in range(i-1,max(-1,i-64),-1)
                      if m.traded(s,k) and valid(m.columns[s][2][k])),0.)
            if not valid(liq): blocked+=1; return
            gross=min(abs(dollars),.001*liq)
            fee_rate=min(.10,cost+.0005*math.sqrt(gross/max(1.,liq)*1000))
            if dollars<0:
                gross=min(gross,units[s]*p)
                units[s]-=gross/p; a['cash']+=gross*(1-fee_rate)
                signed=-gross
                if units[s]*p<1e-8: units.pop(s); marks.pop(s)
            else:
                gross=min(gross,max(0.,a['cash'])/(1+fee_rate))
                if gross<1e-8:return
                units[s]=units.get(s,0.)+gross/p; marks[s]=p
                a['cash']-=gross*(1+fee_rate)  # V10.1: debit purchase and fee
                signed=gross
                seen.add(s)
            fills+=1; costs+=gross*fee_rate
            shadow.fill(s,signed,p,gross*fee_rate)
            shadow.verify(a['cash'],units,marks,costs)
        for s in sorted(list(units)):
            current=units[s]*marks[s]
            delta=budget*desired.get(s,0.)-current
            forced=s not in desired or a['halted']
            if s!='SPY' and s not in members:
                removed.add(s); forced=True
            if delta<0 and (forced or -delta>=max(2.,eq*.03)):
                trade(s,delta)
                if forced and s not in units: exits+=1
        mark()
        remaining=max(0.,budget*cap-a['holding'])
        for s,w in sorted(desired.items()):
            if (m.days[i],s) in m.settlements: continue
            if not m.traded(s,i): blocked+=1; continue
            delta=min(remaining,budget*w-units.get(s,0.)*price(s,i,0))
            if delta>=max(2.,eq*.03) and not a['halted']:
                before=a['cash']; trade(s,delta); remaining=max(0.,remaining-(before-a['cash']))
        stale=0.
        for s in units:
            if m.traded(s,i):
                marks[s]=price(s,i,1); shadow.mark(s,marks[s],m.days[i])
            else: stale+=units[s]*marks[s]
        if stale>0: stale_days+=1; max_stale=max(max_stale,stale)
        mark(); value=e.equity(a)
        returns.append(value/previous-1 if previous>0 else 0.)
        previous=value
        exposed+=bool(units)
        regime=signal['regime']; bucket=regimes.setdefault(regime,[0,1.])
        bucket[0]+=1; bucket[1]*=1+returns[-1]
        if value>=a['peak']-1e-9:
            longest=max(longest,recovery); recovery=0; peak_day=i
        else: recovery=i-peak_day
        if not math.isfinite(value) or a['cash']< -1e-7 or value<0: raise ValueError('Invalid ledger')
    unresolved={s:units[s]*marks[s] for s in units if not m.traded(s,stop-1) or (s!='SPY' and s not in m.members(stop-1))}
    value=e.equity(a); sigma=stdev(returns) if len(returns)>1 else 0.
    result=dict(policy=spec.id,capital=capital,first=m.days[start],last=m.days[stop-1],
        balance=value,return_=value/capital-1,cagr=(value/capital)**(252/len(returns))-1,
        drawdown=a['max_drawdown'],costs=costs,fills=fills,halted=a['halted'],
        reentries=risk['reentries'],cash_interest=interest,exposed_sessions=exposed,
        stale_sessions=stale_days,max_stale_value=max_stale,blocked_orders=blocked,
        settlements=settled,membership_exits=exits,removed_names=len(removed),distinct_traded=len(seen),
        unresolved_positions=unresolved,zero_recovery_balance=max(0.,value-sum(unresolved.values())),
        max_underwater_sessions=max(longest,recovery),regimes=regimes,
        sharpe_zero_rf=mean(returns)/sigma*math.sqrt(252) if sigma>1e-12 else None,
        stress=shock,delay=delay,cost_rate=cost,promotion_authorized=False)
    result['accounting']=shadow.report()
    result['financial_status']=fa.row_gate(result)
    if spec.kind.startswith('spy'):
        result['spy_hindsight_upper_bound']=fa.daily_bound(m,start,stop,capital)
        if value>result['spy_hindsight_upper_bound']*(1+1e-9):
            raise fa.FinancialError('SPY/cash strategy exceeds frictionless hindsight bound')
    if trace: result['daily_returns']=returns
    return result

def critic(row,baseline):
    reasons=[]
    if fa.row_gate(row)!='reconciled_diagnostic': reasons.append(fa.row_gate(row))
    if row['unresolved_positions']: reasons.append('unresolved_security_exit')
    if row['halted']: reasons.append('hard_risk_halt')
    if row['return_']<=baseline['return_']: reasons.append('does_not_beat_matched_control')
    if row['drawdown']>baseline['drawdown']: reasons.append('higher_drawdown')
    if row['costs']>row['capital']*.10: reasons.append('high_cumulative_cost')
    if row['max_underwater_sessions']>252: reasons.append('long_recovery')
    return dict(reasons=reasons,descriptive_pass=not reasons,promotion_authorized=False)

def paired_blocks(candidate,control,seed=10,replicates=499,block=21,comparisons=1):
    if len(candidate)!=len(control) or len(candidate)<2*block or comparisons<1 or replicates<99:
        return {'status':'insufficient_observations','promotion_authorized':False}
    delta=[a-b for a,b in zip(candidate,control)]
    rng=random.Random(seed); n=len(delta); draws=[]
    for _ in range(replicates):
        sample=[]
        while len(sample)<n:
            j=rng.randrange(n)
            sample.extend(delta[(j+k)%n] for k in range(block))
        draws.append(mean(sample[:n])*252)
    draws.sort()
    # Descriptive circular block bootstrap; dependence/nonstationarity remain.
    alpha=.05/comparisons
    return dict(status='diagnostic_only',annualized_mean_excess=mean(delta)*252,
        lower=draws[int((alpha/2)*(replicates-1))],upper=draws[int((1-alpha/2)*(replicates-1))],
        one_sided_p_heuristic=(1+sum(x<=0 for x in draws))/(replicates+1),
        multiplicity=comparisons,promotion_authorized=False)

def walk_forward(m,start,stop,capital=100.,cost=.0015):
    candidates=BASE[:5]+evolve(); reports=[]
    # Freeze candidates per fold; select on preceding 252 sessions only.
    for split in range(start+252,stop-125,126):
        train=[(simulate(m,s,split-252,split,capital,cost),s) for s in candidates]
        good=[(r,s) for r,s in train if fa.row_gate(r)=='reconciled_diagnostic' and not r['halted']]
        if not good: chosen=Spec('cash')
        else: chosen=max(good,key=lambda x:(x[0]['return_']-x[0]['drawdown'],x[1].id))[1]
        a=simulate(m,chosen,split,split+126,capital,cost,trace=True)
        b=simulate(m,Spec('spy_hold'),split,split+126,capital,cost,trace=True)
        stats=paired_blocks(a.pop('daily_returns'),b.pop('daily_returns'),comparisons=len(candidates))
        reports.append(dict(train_first=m.days[split-252],train_last=m.days[split-1],chosen=chosen.id,
            candidate=a,control=b,statistics=stats,critic=critic(a,b)))
    return {'folds':reports,'status':'previously_seen_diagnostic','promotion_authorized':False}

def stress_cases(start,stop,seed=10):
    rng=random.Random(seed)
    return [(rng.randrange(start,stop),1-rng.uniform(.10,.30),rng.choice((1,2,3))) for _ in range(3)]

def compare_providers(first,providers,tolerance=.005):
    from . import v9
    return {'providers':{name:v9.compare_data(first,rows,tolerance) for name,rows in providers.items()},
            'independent_upstream_proven':False,'corporate_actions_independently_verified':False,
            'promotion_authorized':False}

def prospective_append(records,observation,freeze='2026-12-17'):
    """Append only genuine first-seen observations; never rewrite prior decisions."""
    from datetime import datetime
    d=observation['session']; captured=datetime.fromisoformat(observation['captured_at'])
    if captured.tzinfo is None or d>captured.date().isoformat() or d<=freeze:
        raise ValueError('Not an eligible future observation')
    if records and d<=records[-1]['session']:
        if d==records[-1]['session']: return records
        raise ValueError('Out-of-order observation')
    if records and observation['protocol']!=records[-1]['protocol']:
        raise ValueError('Prospective protocol changed')
    return [*records,observation]
