"""Decision explanations and one unpromotable, forward-only paper account."""
from datetime import datetime, timezone

from . import data, engine as e

TREND = e.Strategy('trend', 34, 40)
FALLBACK = 'Cash fallback. No qualifying rule for this policy'


def verdict(row):
    if row['strategy']['kind'] == 'cash':
        return 'Cash baseline'
    reasons = []
    if row['training']['score'] <= 0:
        reasons.append('training score ≤ 0')
    if row['validation']['return'] <= 0:
        reasons.append('validation return ≤ 0')
    elif row['validation']['score'] <= 0:
        reasons.append('return did not exceed drawdown')
    return 'Rejected. ' + ', '.join(reasons) if reasons else 'Eligible'


def explain(strategy, desired, halted, rows):
    if halted:
        return 'Drawdown halt. No new exposure'
    if strategy.kind != 'cash':
        if desired == e.CASH:
            return 'Qualified rule, but no symbol met the entry conditions'
        return 'Qualified rule. Target set for the next available open'
    others = [r for r in rows if r['strategy']['kind'] != 'cash']
    if not others:
        return FALLBACK
    top = max(others, key=lambda r: r['validation']['score'])
    v = top['validation']
    return (f"{FALLBACK}. Highest validation score outside cash was {top['name']} "
            f"({v['return']:+.2%} return minus {v['drawdown']:.2%} drawdown "
            f"= {v['score']*100:+.2f} points). {verdict(top)}")


def reason(record):
    """Correct old presentation without rewriting previous decisions."""
    why = record.get('reason', '')
    if record.get('strategy', '').startswith('cash:') and why.startswith('validated'):
        return FALLBACK
    return why


def track(state, history, now=None):
    """Separate from all eligibility, selection and risk budgets. Never replay missed orders."""
    bars = history[e.BENCHMARK]
    day = bars[-1]['date']
    now = now or datetime.now(timezone.utc)
    item = state.get('trend_observer')
    if item is None:
        item = dict(strategy=TREND.name, started=day, last_date=day, account=e.account(),
                    benchmark=e.START, journal=[], skipped=0, pending=None)
        state['trend_observer'] = item
    else:
        if item['strategy'] != TREND.name or item['last_date'] != state['last_date']:
            raise ValueError('Inconsistent trend observer checkpoint')
        if day == item['last_date']:
            return
        start = [b['date'] for b in bars].index(item['last_date']) + 1
        pending = item['pending']
        for i in range(start, len(bars)):
            d = bars[i]['date']
            opening = datetime.fromisoformat(d+'T09:30:00').replace(tzinfo=data.ET)
            observed = pending is not None and datetime.fromisoformat(pending['seen']) < opening
            target = pending['target'] if observed else None
            if not observed:
                item['skipped'] += 1
            fills = e.step(item['account'], history, i, target)
            item['benchmark'] *= bars[i]['c']/bars[i-1]['c']
            item['journal'].append(dict(date=d, order=pending if observed else None,
                                        fills=fills, balance=e.equity(item['account']),
                                        benchmark=item['benchmark']))
            pending = None
    item['last_date'] = day
    target = e.CASH if item['account']['halted'] else e.target(TREND, history, len(bars)-1)
    item['pending'] = dict(target=target, signal_date=day, seen=now.isoformat())


def summary(state):
    item = state.get('trend_observer')
    if item is None:
        return 'The isolated 34/40 trend test starts on the next daily run.'
    a = item['account']
    value = e.equity(a)
    return (f"Since {item['started']} · {len(item['journal'])-item['skipped']} observed sessions "
            f"· {item['skipped']} missed · balance ${value:.2f} · SPY ${item['benchmark']:.2f} "
            f"· excess {(value-item['benchmark'])/e.START:+.2%} · drawdown {a['max_drawdown']:.2%} "
            f"· costs ${a['costs']:.4f} · next target {item['pending']['target']} "
            f"· {'halted' if a['halted'] else 'active'}. No promotion or trading authority.")
