"""Deterministic strategy search and cost-aware synthetic portfolio accounting."""
from dataclasses import dataclass, asdict
from statistics import mean
import math

START = 100.0
BASE_COST = 0.001
SLIPPAGE = 0.0005
COST = BASE_COST + SLIPPAGE
MAX_WEIGHT = 0.80
MAX_DRAWDOWN = 0.20
BENCHMARK = 'SPY'
CASH = 'CASH'

@dataclass(frozen=True)
class Strategy:
    kind: str
    lookback: int = 20
    trend: int = 50
    threshold: float = 0.0

    @property
    def name(self):
        return f'{self.kind}:{self.lookback}:{self.trend}:{self.threshold}'


def candidates():
    result = [Strategy('cash'), Strategy('benchmark')]
    result += [Strategy('momentum', n, t, x) for n in (5, 20, 60, 120) for t in (20, 50, 100) for x in (0., .02)]
    result += [Strategy('reversion', n, t, x) for n in (3, 5, 10) for t in (50, 100) for x in (.01, .03)]
    result += [Strategy('trend', n, t) for n in (5, 20, 50) for t in (50, 100) if n < t]
    return result


def build_index(history):
    """Precompute close arrays and prefix sums for O(1) rolling means."""
    closes = {}
    prefix = {}
    for symbol, bars in history.items():
        cs = [b['c'] for b in bars]
        ps = [0.0] * (len(cs) + 1)
        acc = 0.0
        for idx, val in enumerate(cs):
            acc += val
            ps[idx + 1] = acc
        closes[symbol] = cs
        prefix[symbol] = ps
    return closes, prefix


def target(strategy, history, i, index=None):
    if strategy.kind == 'cash':
        return CASH
    if strategy.kind == 'benchmark':
        return BENCHMARK
    if i < max(strategy.lookback, strategy.trend):
        return CASH
    if index is None:
        index = build_index(history)
    closes, prefix = index
    scores = []
    lb = strategy.lookback
    tr = strategy.trend
    th = strategy.threshold
    kind = strategy.kind
    for symbol in closes:
        cs = closes[symbol]
        ps = prefix[symbol]
        close = cs[i]
        slow = (ps[i + 1] - ps[i - tr + 1]) / tr
        if close < slow:
            continue
        momentum = close / cs[i - lb] - 1
        if kind == 'momentum' and momentum > th:
            scores.append((momentum, symbol))
        elif kind == 'reversion' and momentum < -th:
            scores.append((-momentum, symbol))
        elif kind == 'trend':
            fast = (ps[i + 1] - ps[i - lb + 1]) / lb
            if fast > slow:
                scores.append((fast / slow - 1, symbol))
    return max(scores)[1] if scores else CASH


def account():
    return {'cash': START, 'asset': CASH, 'holding': 0., 'peak': START,
            'max_drawdown': 0., 'halted': False, 'costs': 0., 'trades': 0}


def equity(a):
    return a['cash'] + a['holding']


def mark(a):
    value = equity(a)
    a['peak'] = max(a['peak'], value)
    dd = 1 - value / a['peak']
    a['max_drawdown'] = max(a['max_drawdown'], dd)
    if dd >= MAX_DRAWDOWN:
        a['halted'] = True


def step(a, history, i, desired=None, cost_rate=COST, *, marker=mark):
    """Close-to-close: old holding gaps to open, fill prior decision, then mark close.

    Values are synthetic adjusted-price exposure, not executable broker shares.
    Rebase ratios within the same data snapshot to avoid share-count restatements.
    """
    if not 0<=cost_rate<1: raise ValueError('Invalid modeled cost')
    old = a['asset']
    if old != CASH:
        bars = history[old]
        a['holding'] *= bars[i]['o'] / bars[i-1]['c']
    marker(a)
    desired = CASH if a['halted'] else desired
    fills = []
    if desired is not None and (desired != old or (old != CASH and a['holding'] > equity(a)*MAX_WEIGHT + 1e-9)):
        if old != CASH and old != desired:
            gross = a['holding']; fee = gross * cost_rate
            a['cash'] += gross - fee; a['holding'] = 0.; a['asset'] = CASH
            a['costs'] += fee; a['trades'] += 1
            fills.append({'side':'SELL','symbol':old,'notional':gross,'cost':fee,'open':history[old][i]['o']})
        if desired != CASH:
            delta = (MAX_WEIGHT * equity(a) - a['holding'])
            if delta > 0 and desired != old:
                gross = min(delta/(1+MAX_WEIGHT*cost_rate), a['cash']/(1+cost_rate)); fee = gross*cost_rate
                a['cash'] -= gross+fee; a['holding'] += gross; a['asset'] = desired
                a['costs'] += fee; a['trades'] += 1
                fills.append({'side':'BUY','symbol':desired,'notional':gross,'cost':fee,'open':history[desired][i]['o']})
            elif delta < -1e-9:
                gross = -delta/(1-MAX_WEIGHT*cost_rate); fee = gross*cost_rate
                a['holding'] -= gross; a['cash'] += gross-fee
                a['costs'] += fee; a['trades'] += 1
                fills.append({'side':'SELL','symbol':desired,'notional':gross,'cost':fee,'open':history[desired][i]['o']})
    if a['asset'] != CASH:
        bar = history[a['asset']][i]
        a['holding'] *= bar['c']/bar['o']
    marker(a)
    if not math.isfinite(equity(a)) or a['cash'] < -1e-8 or a['holding'] < 0:
        raise ValueError('Invalid account state')
    return fills


def simulate(s, history, start, stop, cost_rate=COST, index=None):
    if index is None:
        index = build_index(history)
    a = account()
    for i in range(start, stop):
        step(a, history, i, target(s, history, i-1, index=index), cost_rate=cost_rate)
    ret = equity(a)/START-1
    return {'return':ret,'drawdown':a['max_drawdown'],'trades':a['trades'],
            'score':ret-a['max_drawdown'], 'costs':a['costs']}


def search(history, end):
    """Rank on 252 sessions, validate finalists on following 126 sessions.
    Validation is selection, not an untouched final test.
    """
    split = end-126; start = split-252
    if start < 121:
        raise ValueError('Need at least 499 complete daily sessions')
    index = build_index(history)
    ranked = [(s, simulate(s, history, start, split, index=index)) for s in candidates()]
    ranked.sort(key=lambda x:(x[1]['score'], x[0].name), reverse=True)
    shortlist = ranked[:8]
    for s, m in ranked:
        if s.kind in ('cash','benchmark') and all(s != x[0] for x in shortlist):
            shortlist.append((s,m))
    results = []
    for s,m in shortlist:
        v = simulate(s,history,split,end,index=index)
        results.append({'strategy':asdict(s),'name':s.name,'training':m,'validation':v})
    results.sort(key=lambda x:(x['validation']['score'], x['name']),reverse=True)
    winner = next((x for x in results if x['validation']['score'] > 0 and x['validation']['return'] > 0 and x['training']['score']>0), None)
    return (Strategy(**winner['strategy']) if winner else Strategy('cash')), results
