"""Isolated, deterministic V7 replay with cached causal features and resumable shards."""
import hashlib
import json
import math
import os
import tempfile
import time
from pathlib import Path
from statistics import mean, stdev
from . import v7, v6, engine as e

VERSION = 1

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name+'.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(canonical(value) + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

class Prepared:
    """Cache only account-independent, as-of-close computations per immutable universe."""
    def __init__(self, history, membership=None):
        self.h = history
        self.membership = membership
        self.signals = {}
        self.members = {}
        self.targets = {}

    def signal(self, i):
        if i not in self.signals:
            d = self.h['SPY'][i]['date']
            self.signals[i] = dict(v7.indicators(self.h, i), date=d)
            self.members[i] = frozenset(v7.eligible_on(self.membership, d, self.h))
        return self.signals[i], self.members[i]

    def target(self, policy, i):
        key = policy, i
        if key not in self.targets:
            signal, members = self.signal(i)
            self.targets[key] = v7.target(policy, self.h, i, signal, members)
        return self.targets[key]

def simulate(prepared, start, stop, policy, cadence, capital, cost):
    """Same execution and risk semantics as V7; no account-dependent state is cached."""
    h = prepared.h
    if policy not in v7.POLICIES or cadence not in v7.CADENCES or capital <= 0 or not 0 <= cost < .5:
        raise ValueError('Invalid simulation')
    if not v7.WARMUP <= start < stop <= len(h['SPY']):
        raise ValueError('Invalid window')
    a = v7.new_account(capital)
    r = v7.new_risk()
    old_cap = None
    last = -cadence
    returns = []
    cash_sessions = 0
    prior_members = None
    for i in range(start, stop):
        signal, members = prepared.signal(i-1)
        cap = v7.risk_state(a, r, signal)
        if policy == 'buy_hold_spy':
            cap = 0. if a['halted'] else e.MAX_WEIGHT
        forced = old_cap is None or cap < old_cap-1e-9 or members != prior_members
        if i-last >= cadence or forced or cap > (old_cap or 0.)+1e-9:
            raw = prepared.target(policy, i-1)
            last = i
            desired = v7.size(raw, cap, signal['vol'], policy)
        else:
            desired = None
        if cap == 0:
            desired = {}
            forced = True
        if policy == 'buy_hold_spy' and old_cap is not None and not a['halted'] and members == prior_members:
            desired = None
        before = e.equity(a)
        v7.execute(a, h, i, desired, cost, force=forced, minimum=min(25., max(2., capital*.01)))
        returns.append(e.equity(a)/before-1)
        cash_sessions += not bool(a['positions'])
        old_cap, prior_members = cap, members
    value = e.equity(a)
    vol = stdev(returns) if len(returns)>1 else 0.
    return {'policy':policy,'cadence':cadence,'start':capital,'balance':value,
            'return':value/capital-1,'annualized_return':(value/capital)**(252/len(returns))-1,
            'drawdown':a['max_drawdown'],'costs':a['costs'],'fills':a['trades'],'halted':a['halted'],
            'cash_sessions':cash_sessions,'episodes':r['episodes'],'reentries':r['reentries'],
            'transitions':r['transitions'],
            'risk_ratio':mean(returns)/vol*math.sqrt(252) if vol>1e-12 else None}

def cases(n, window, quick=False):
    split = int(n*.7)
    windows = {'continuous':(v7.WARMUP,n), 'early':(v7.WARMUP,split), 'late':(split,n)}
    start, stop = windows[window]
    if start < v7.WARMUP or stop <= start:
        raise ValueError('Insufficient history for requested window')
    if quick:
        stop = min(stop, start+63)
    out = {}
    for scenario,cost in v6.COSTS.items():
        if quick and scenario != 'base':
            continue
        for policy in v7.POLICIES:
            for cadence in (v7.CADENCES if policy in ('momentum','balanced','trend_spy','risk_spy') else (21,)):
                for capital in ((100,) if quick else v6.TIERS):
                    key = f'{scenario}:{policy}:{cadence}:{capital}'
                    out[key] = dict(start=start,stop=stop,policy=policy,cadence=cadence,
                                    capital=capital,cost=cost,scenario=scenario)
    return out

def load_checkpoint(path, identity, expected):
    if not Path(path).exists():
        return {}
    doc = json.loads(Path(path).read_text())
    if doc.get('identity') != identity or doc.get('version') != VERSION:
        raise ValueError('Checkpoint belongs to a different dataset, revision or configuration')
    rows = doc['rows']
    if not isinstance(rows, dict) or not set(rows) <= set(expected):
        raise ValueError('Unexpected checkpoint cases')
    if doc.get('checksum') != digest(rows):
        raise ValueError('Checkpoint checksum mismatch')
    for key,row in rows.items():
        spec = expected[key]
        if any(row[k] != spec[k] for k in ('policy','cadence','scenario')) or row['start'] != spec['capital']:
            raise ValueError('Checkpoint row mismatch')
    return rows

def replay(history, universe, window, checkpoint, identity, membership=None, quick=False,
           seconds=1800, progress=print, prior=None):
    dates = v6.validate(history, universe == 'etf_only')
    specs = cases(len(dates),window,quick)
    identity = dict(identity,universe=universe,window=window,quick=quick,cases=digest(specs))
    rows = load_checkpoint(checkpoint,identity,specs)
    initial = len(rows)
    prepared = Prepared(history,membership)
    started = time.monotonic()
    def save():
        atomic_json(checkpoint,{'version':VERSION,'identity':identity,'rows':rows,'checksum':digest(rows)})
    save()
    for key,spec in specs.items():
        if key in rows:
            continue
        elapsed = time.monotonic()-started
        if elapsed >= seconds:
            break
        args = {k:v for k,v in spec.items() if k != 'scenario'}
        row = simulate(prepared,**args)
        row.pop('transitions')
        row.update(scenario=spec['scenario'],window=window,universe=universe,
                   first=dates[spec['start']],last=dates[spec['stop']-1],
                   unrestricted_spy_return_before_costs=history['SPY'][spec['stop']-1]['c']/history['SPY'][spec['start']]['o']-1)
        if row['policy']=='cash' and (row['balance']!=row['start'] or row['fills']):
            raise ValueError('Cash control mismatch')
        rows[key] = row
        save()
        elapsed = time.monotonic()-started
        done = len(rows)
        eta = elapsed/(done-initial)*(len(specs)-done)
        progress(f'V8 {universe}/{window} {done}/{len(specs)} ({100*done/len(specs):.1f}%) elapsed={elapsed:.1f}s eta={eta:.1f}s')
    return {'complete':len(rows)==len(specs),'completed':len(rows),'expected':len(specs),
            'resumed':initial,'elapsed_seconds':time.monotonic()-started,
            'cached_signals':len(prepared.signals),'cached_targets':len(prepared.targets)}

def summarize(rows):
    groups = {}
    for row in rows:
        key = (row['universe'],row['window'],row['scenario'],row['start'])
        groups.setdefault(key,[]).append(row)
    comparisons = []
    for key, group in sorted(groups.items()):
        ranked = sorted(group,key=lambda r:r['return'],reverse=True)
        control = next((r for r in group if r['policy']=='buy_hold_spy'),None)
        comparisons.append(dict(universe=key[0],window=key[1],scenario=key[2],capital=key[3],
                                best=ranked[0],worst=ranked[-1],control=control,
                                rows=len(group)))
    return {'simulations':len(rows),'profitable':sum(r['return']>0 for r in rows),
            'hard_halts':sum(r['halted'] for r in rows),'defensive_episodes':sum(r['episodes'] for r in rows),
            'reentries':sum(r['reentries'] for r in rows),'fills':sum(r['fills'] for r in rows),
            'comparisons':comparisons,'promotion_authorized':False,
            'limitations':'Previously inspected fixed universe unless independently supplied membership; modeled costs; no evidence of future returns.'}
