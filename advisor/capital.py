"""Independent capital-tier paper accounts, using shared gated research.
The original primary ledger and all shadow accounts are left intact.
"""
from statistics import mean, stdev
from math import sqrt
from . import engine as e, v3, v12, monitor

# Maximum diversified holdings; these are explicit experimental assumptions.
TIERS = {500: 3, 1000: 4, 5000: 5}
MIN_TARGET = 25.0
VERSION = 1

def init(state, date):
    if 'capital_tiers' not in state:
        accounts = {}
        for start in TIERS:
            a = v3.account()
            a.update(cash=float(start), peak=float(start))
            accounts[str(start)] = {'start': start, 'account': a, 'benchmark': float(start),
                'started': date, 'last_date': date, 'pending': None, 'events': []}
        state['capital_tiers'] = {'version': VERSION, 'accounts': accounts}
    return validate(state)

def validate(state):
    x = state['capital_tiers']
    if x['version'] != VERSION or set(x['accounts']) != {str(k) for k in TIERS}:
        raise ValueError('Capital-tier registry changed; refusing to reset accounts')
    for key, item in x['accounts'].items():
        if item['start'] != int(key):
            raise ValueError('Capital-tier starting balance changed')
    return x

def fit(target, item):
    """Trim diversified targets without reallocating rejected weight.
    Minimum is a modeled target size, not a broker minimum or a fill limit.
    Legacy single-asset rules retain their existing exposure cap.
    """
    if not isinstance(target, dict):
        if target == e.CASH or e.equity(item['account'])*e.MAX_WEIGHT >= MIN_TARGET:
            return target
        return e.CASH
    value = e.equity(item['account'])
    ranked = sorted(target.items(), key=lambda pair: (-pair[1], pair[0]))
    return {s: w for s, w in ranked[:TIERS[item['start']]] if value*w >= MIN_TARGET}

def advance(state, history, i):
    if 'capital_tiers' not in state:
        return
    d = history[e.BENCHMARK][i]['date']
    for item in validate(state)['accounts'].values():
        if d <= item['last_date']:
            continue
        a = item['account']; before = e.equity(a)
        pending = item['pending']
        fills = v3.portfolio_step(a, history, i, pending['target'] if pending else None)
        item['benchmark'] *= history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-1]['c']
        item['events'].append({'kind': 'settlement', 'date': d, 'order': pending,
            'fills': fills, 'equity': e.equity(a), 'benchmark': item['benchmark'],
            'return': e.equity(a)/before-1 if before else 0.,
            'observed': pending is not None,
            'outcome': v12.outcome(pending, before, e.equity(a),
                history[e.BENCHMARK][i]['c']/history[e.BENCHMARK][i-1]['c']-1)})
        item['pending'] = None
        item['last_date'] = d

def turnover(target, item, history):
    a = item['account']; value = e.equity(a)
    if value <= 0:
        return 0.
    desired = v3.weights(target, history)
    positions = a['positions']
    return sum(abs(desired.get(s, 0.)-positions.get(s, 0.)/value)
               for s in set(desired)|set(positions))

def choose(item, state, history, legacy):
    a = item['account']
    if a['halted']:
        return 'cash', {}, 'independent drawdown circuit breaker'
    x = state['v3']
    # Never bypass V3's existing independent forward and stress gates.
    # The shared approved shadow evidence is not proof for a new capital tier.
    reviews = x['reviews'][-1]['candidates'] if x['reviews'] else []
    approved = [r for r in reviews if r['eligible'] and not x['accounts'][r['name']]['account']['halted']]
    ranked = []
    for review in approved:
        name = review['name']; raw = x['accounts'][name]['pending']['target']
        target = fit(raw, item)
        m = review['metrics']
        score = m['return']-m['drawdown']-2*e.COST*turnover(target, item, history)
        ranked.append((score, name, target))
    if ranked:
        _, name, target = max(ranked, key=lambda row: (row[0], row[1]))
        return name, target, 'shared forward gate; tier-specific sizing and turnover score'
    return legacy['strategy'], fit(legacy['target'], item), monitor.reason(legacy) + '. No approved V3 challenger'

def signal(state, history, i, legacy):
    d = history[e.BENCHMARK][i]['date']
    for item in init(state, d)['accounts'].values():
        name, target, reason = choose(item, state, history, legacy)
        v3.weights(target, history)
        pending = {'signal_date': d, 'strategy': name, 'target': target, 'reason': reason}
        pending['review'] = v12.challenge(target, history, item['account'])
        item['pending'] = pending
        item['events'].append({'kind': 'decision', 'date': d, **pending,
            'equity': e.equity(item['account']), 'benchmark': item['benchmark']})

def risk_stats(returns):
    ratio = None
    if len(returns) >= 20 and stdev(returns) > 1e-12:
        ratio = mean(returns)/stdev(returns)*sqrt(252)
    return ratio, (sum(r > 0 for r in returns)/len(returns) if returns else None)

def summary(state):
    a = state['account']; prior = e.START; returns = []
    for event in state['events']:
        if event['kind'] == 'settlement':
            returns.append(event['equity']/prior-1 if prior else 0.)
            prior = event['equity']
    started = next((x['date'] for x in state['events'] if x['kind']=='decision'), state['last_date'])
    items = [(e.START, a, state['benchmark'], started, returns, state.get('pending'))]
    for item in state.get('capital_tiers', {}).get('accounts', {}).values():
        items.append((item['start'], item['account'], item['benchmark'], item['started'],
            [x['return'] for x in item['events'] if x['kind']=='settlement'], item['pending']))
    rows = []
    for start, account, benchmark, date, rs, pending in items:
        value = e.equity(account); sharpe, positive = risk_stats(rs)
        rows.append({'start': start, 'balance': value, 'profit': value-start,
            'return': value/start-1, 'benchmark_return': benchmark/start-1,
            'excess': (value-benchmark)/start, 'drawdown': account['max_drawdown'],
            'risk_ratio': sharpe, 'positive_sessions': positive, 'sessions': len(rs),
            'started': date, 'cash': account['cash'], 'costs': account['costs'],
            'fills': account['trades'], 'halted': account['halted'],
            'policy': pending['strategy'] if pending else 'none'})
    return rows

def table_rows(state):
    def pct(value):
        return 'n/a' if value is None else f'{value:+.2%}'
    return [(f'${r["start"]:,.0f}', f'${r["balance"]:,.2f}', f'${r["profit"]:+,.2f}',
        pct(r['return']), pct(r['benchmark_return']), pct(r['excess']),
        f'{r["drawdown"]:.2%}', 'n/a' if r['risk_ratio'] is None else f'{r["risk_ratio"]:.2f}',
        pct(r['positive_sessions']), r['sessions'], r['started'], r['policy'],
        'halted' if r['halted'] else 'active') for r in summary(state)]

HEADERS = ['Start', 'Balance', 'P/L', 'Return', 'SPY return', 'Excess', 'Max drawdown',
           'Risk ratio', 'Positive sessions', 'Sessions', 'Start date', 'Policy', 'Risk status']
NOTE = ('Independent paper accounts; zero real money. Risk ratio is annualized mean/volatility '
        'with zero assumed risk-free rate, shown only after 20 sessions with nonzero volatility. '
        'Different start dates are not directly comparable. SPY is an unrestricted, frictionless '
        'reference; cash return is zero. Capital profiles are modeled assumptions; fractional '
        'notional and proportional costs alone can yield identical percentage results.')

def report_lines(state):
    rows = ['', '## Independent capital tiers', '', '| ' + ' | '.join(HEADERS) + ' |',
            '|' + '|'.join(['---']*len(HEADERS)) + '|']
    rows.extend('| ' + ' | '.join(map(str, row)) + ' |' for row in table_rows(state))
    rows += ['', NOTE]
    for key, item in state.get('capital_tiers', {}).get('accounts', {}).items():
        a = item['account']
        rows += ['', f'### ${int(key):,} account',
                 f'Cash: ${a["cash"]:.2f}; costs: ${a["costs"]:.4f}; fills: {a["trades"]}.',
                 f'Next target: {item["pending"]["target"] if item["pending"] else "none"}.']
        for event in item['events'][-6:]:
            if event['kind'] == 'settlement':
                rows.append(f'- {event["date"]}: ${event["equity"]:.4f}; {len(event["fills"])} simulated fills.')
                for f in event['fills']:
                    rows.append(f'  - {f["side"]} {f["symbol"]}: ${f["notional"]:.4f}, cost ${f["cost"]:.4f}.')
            else:
                rows.append(f'- {event["date"]}: {event["strategy"]}; {monitor.reason(event)}.')
    return rows
