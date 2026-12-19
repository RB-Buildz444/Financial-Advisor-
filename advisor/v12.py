"""Prospective paired paper experiments. This module cannot promote policies."""
import json
from collections import defaultdict
from datetime import datetime, timezone
from math import sqrt
from statistics import mean, stdev
from . import context, data, engine as e, evidence, v3, v4, v6, v8, v10, v11

TRAIN, GAP, TEST = 126, 21, 126
NAMES = ('full', 'technical', 'spy', 'cash') + tuple('without_'+k for k in evidence.FAMILIES)
SCENARIOS = {'base': e.COST, 'double': 2*e.COST}


def challenge(target, h, account):
    """Record a falsifiable forecast and risks before the next paper fill."""
    w = v3.weights(target, h)
    daily = [sum(weight*(h[s][i]['c']/h[s][i-1]['c']-1) for s, weight in w.items())
             for i in range(-20, 0)]
    vol = stdev(daily)*sqrt(252)
    exposure = sum(w.values())
    largest = max(w.values(), default=0)
    dd = 1 - e.equity(account)/account['peak']
    sector = defaultdict(float)
    for s, weight in w.items():
        if s in v4.SECTORS:
            sector[v4.SECTORS[s]] += weight
    reasons = []
    if account['halted']:
        reasons.append('The drawdown halt requires cash even if prices recover.')
    if not w:
        reasons.append('Cash can miss a market rebound.')
    if dd >= .10:
        reasons.append('The account is already down at least 10% from peak.')
    if largest > v3.CAP:
        reasons.append('One position exceeds the diversified 35% target limit.')
    if max(sector.values(), default=0) > .5:
        reasons.append('Over half of the portfolio targets one mapped sector.')
    if vol > .25:
        reasons.append('Recent weighted volatility exceeds 25% annualized.')
    if min(daily) < -.02:
        reasons.append('These weights would have lost over 2% on a recent day.')
    reasons.append('A price reversal and round-trip costs can erase the signal.')
    return dict(prediction='positive_net_return' if w else 'cash',
                counterargument=reasons[0], objections=reasons[:-1] or reasons,
                target_exposure=exposure, largest_weight=largest, sector_weights=dict(sector),
                annual_volatility_20=vol, worst_day_20=min(daily), current_drawdown=dd,
                uniform_10pct_shock=-.10*exposure)


def outcome(order, before, after, spy_return):
    if not order or 'review' not in order:
        return None
    net = after/before-1
    return dict(signal_date=order['signal_date'], net_return=net, excess_spy=net-spy_return,
                prediction_correct=net>0 if order['review']['prediction']=='positive_net_return' else None)


def plan(h, signals, accounts):
    """Recompute selection, sizing and risk for each single-family omission."""
    i = len(h['SPY'])-1
    market = v6.regime(h, i)
    features = v3.features(h, i, 20)
    effects = defaultdict(set)
    for x in signals:
        effects[x['symbol'], x['family']].add(x['effect'])
    # Repeated or contradictory reports cannot amplify a vote.
    votes = {s: {k: next(iter(values)) if len(values)==1 else 0.
                 for (ticker, k), values in effects.items() if ticker==s}
             for s in context.STOCKS}
    cap = {'crash':0., 'bear':.4}.get(market['label'], e.MAX_WEIGHT)
    if market['annual_volatility_20'] > .25:
        cap = min(cap, .4)
    plans = {}
    for name in NAMES:
        if name in ('spy', 'cash'):
            plans[name] = 'SPY' if name=='spy' else e.CASH
            continue
        ranked = []
        for s in sorted(votes):
            x = features[s]
            change = sum(v for k, v in votes[s].items() if name not in ('technical','without_'+k))
            score = x['momentum'] + .02*change
            if score>0 and x['trend']>0:
                ranked.append((score, s))
        target = {}
        sectors = defaultdict(float)
        for _, s in sorted(ranked, reverse=True)[:4]:
            group = v4.SECTORS[s]
            weight = min(cap/4, .35-sectors[group], .10/(sqrt(252)*features[s]['vol']))
            if weight > 1e-9:
                target[s] = weight
                sectors[group] += weight
        plans[name] = target
    full = plans['full']
    review = challenge(full, h, accounts['base']['full'])
    if accounts['base']['full']['halted']:
        review['prediction'] = 'halted_cash'
    opposing = [x for x in signals if x['symbol'] in full and x['effect']<0]
    if opposing and not accounts['base']['full']['halted']:
        strongest = min(opposing, key=lambda x:x['effect'])
        review['opposing_evidence'] = strongest['id']
        review['counterargument'] = strongest['symbol']+' — '+strongest['mechanism']
    return dict(targets=plans, votes=votes, regime=market, evidence=signals, review=review,
                rationale='Positive trend, 20-session momentum and bounded disclosure weights. '
                          'Exposure falls in stressed markets. All positions close the same day.',
                momentum={s:features[s]['momentum'] for s in votes},
                conflicts=sorted([s,k] for (s,k), values in effects.items() if len(values)>1))


def settle(ledger, h, i):
    """Fill once at the first open after the observed decision. Never backdate."""
    p = ledger['pending']
    day = h['SPY'][i]['date']
    opening = datetime.fromisoformat(day+'T09:30:00').replace(tzinfo=data.ET)
    if opening <= v11.stamp(p['observed_at']):
        return False
    results = {}
    for scenario, cost in SCENARIOS.items():
        rows = {}
        for name, account in ledger['accounts'][scenario].items():
            before = e.equity(account)
            fees = account['costs']
            target = p['targets'][name]
            fills = v3.portfolio_step(account, h, i, target, cost_rate=cost, day=True)
            rows[name] = dict(net=e.equity(account)/before-1, costs=account['costs']-fees,
                              halted=account['halted'], fills=len(fills))
        results[scenario] = rows
    base = results['base']
    contributions = {k:base['full']['net']-base['without_'+k]['net'] for k in evidence.FAMILIES}
    ledger['journal'].append(dict(decision=p, date=day, results=results,
        marginal_net=contributions, excess_spy=base['full']['net']-base['spy']['net'],
        prediction_correct=base['full']['net']>0 if p['review']['prediction']=='positive_net_return' else None))
    return True


def metrics(returns):
    path = peak = 1.
    dd = 0.
    for r in returns:
        path *= 1+r
        peak = max(path, peak)
        dd = max(dd, 1-path/peak)
    vol = stdev(returns)*sqrt(252) if len(returns)>1 else 0.
    return dict(net=path-1, drawdown=dd, annual_volatility=vol,
                return_to_volatility=mean(returns)*252/vol if vol>1e-10 else None,
                positive_fraction=mean(r>0 for r in returns),
                score=path-1-dd-.25*vol)


def compare(journal, scenario, holdout=False):
    if not journal:
        return {}
    paths = {name:[row['results'][scenario][name]['net'] for row in journal] for name in NAMES}
    table = {name:metrics(rr) for name,rr in paths.items()}
    deltas = {}
    for family in evidence.FAMILIES:
        name = 'without_'+family
        changed = sum(r['decision']['targets']['full']!=r['decision']['targets'][name] for r in journal)
        delta = [a-b for a,b in zip(paths['full'],paths[name])]
        valid = changed>=30 and not any(r['results'][scenario][n]['halted']
                                        for r in journal for n in ('full',name))
        stats = (v10.paired_blocks(paths['full'], paths[name], comparisons=len(evidence.FAMILIES))
                 if valid and holdout else {})
        mid = len(delta)//2
        stable = valid and all(mean(part)>0 for part in (delta[:mid], delta[mid:]))
        deltas[family] = dict(changed_sessions=changed,
            net_difference=table['full']['net']-table[name]['net'],
            mean_daily_delta=mean(delta), positive_in_both_halves=stable, uncertainty=stats,
            status='review_only' if stable and stats.get('lower',0)>0 else 'insufficient_or_inconsistent')
    return dict(first=journal[0]['date'], last=journal[-1]['date'], sessions=len(journal),
                policies=table, ablations=deltas)


def tournament(journal):
    # Do not inspect the test block during selection or move the split with time.
    train = journal[:TRAIN]
    report = dict(status='collecting', settled=len(journal), promotion_authorized=False,
                  training={k:compare(train,k) for k in SCENARIOS})
    if len(train)<TRAIN:
        return report
    scores = report['training']
    winner = max(NAMES, key=lambda n:min(scores[k]['policies'][n]['score'] for k in SCENARIOS))
    report.update(selected_on_training=winner, status='waiting_for_complete_holdout')
    if len(journal) >= TRAIN+GAP+TEST:
        test = journal[TRAIN+GAP:TRAIN+GAP+TEST]
        report.update(status='diagnostic_only', holdout={k:compare(test,k,True) for k in SCENARIOS})
        report['review_only'] = [f for f in evidence.FAMILIES if all(
            r['ablations'][f]['status']=='review_only' for r in report['holdout'].values())]
    return report


def summary(ledger):
    journal = ledger['journal']
    return dict(status='isolated_paper_only', last_date=ledger['last_date'],
                pending=ledger['pending'], latest=journal[-1] if journal else None,
                tournament=tournament(journal), historical=ledger['historical'], observed_studies=ledger['observed_studies'],
                legal_shards=ledger['legal_shards'], skipped=ledger['skipped'],
                promotion_authorized=False)


def read(output):
    path = output/'v12_research.json'
    if not path.exists():
        if (output/'v12_started.json').exists():
            raise ValueError('Missing V12 checkpoint. Restore before resuming.')
        return None
    doc = json.loads(path.read_text())
    if doc['checksum'] != v8.digest(doc['ledger']):
        raise ValueError('Invalid V12 checkpoint checksum')
    ledger = doc['ledger']
    if ledger['schema'] != 1 or set(ledger['accounts']) != set(SCENARIOS) or any(
            set(items)!=set(NAMES) for items in ledger['accounts'].values()):
        raise ValueError('Incompatible signal experiment')
    return ledger


def forward(output, history, feed, snapshot, folder=None, now=None):
    dates = v6.validate(history)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or dates[-1] > now.astimezone(data.ET).date().isoformat():
        raise ValueError('Invalid observation time')
    ledger = read(output)
    if ledger is None:
        ledger = dict(schema=1, feed=feed, journal=[], skipped=0,
                      accounts={k:{n:v3.account() for n in NAMES} for k in SCENARIOS})
    else:
        if ledger['feed']!=feed or ledger['last_date'] not in dates:
            raise ValueError('Incompatible V12 feed or missing session')
        if ledger['last_date']==dates[-1]:
            return summary(ledger)
        if v11.stamp(ledger['pending']['observed_at'])>=now:
            raise ValueError('Observation clock moved backwards')
        start = dates.index(ledger['last_date'])+1
        for i in range(start, len(dates)):
            if settle(ledger, history, i):
                ledger['skipped'] += len(dates)-start-1
                break
        else:
            # A delayed run may have observed the decision after today's open.
            # Retain that decision until its first genuinely available open.
            ledger['skipped'] += len(dates)-start
            ledger['last_date'] = dates[-1]
            return save(output, ledger)
    legal, shards = evidence.archive(folder, now)
    inputs = evidence.signals(snapshot, legal, now)
    pending = plan(history, inputs, ledger['accounts'])
    pending.update(observed_at=now.isoformat(), price_session=dates[-1])
    ledger.update(last_date=dates[-1], pending=pending, legal_shards=shards,
                  historical=evidence.historical(legal, history),
                  observed_studies=evidence.historical(evidence.observed_events(ledger['journal']), history))
    return save(output, ledger)


def save(output, ledger):
    context.atomic_json(output/'v12_research.json', dict(ledger=ledger, checksum=v8.digest(ledger)))
    marker = output/'v12_started.json'
    if not marker.exists():
        context.atomic_json(marker, {'started':ledger['last_date']})
    return summary(ledger)
