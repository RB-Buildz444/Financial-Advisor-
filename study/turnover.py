"""Cross two fixed selection rules with three execution schedules.

Base and stressed ranking each have a pre-stop signal sequence. Timing changes
are applied to that sequence without feeding performance back into selection.
"""
import csv
import statistics
import sys
from pathlib import Path

from advisor import engine as e
from . import frequency
from .compare import csv_file
from .risk import Ledger
from .source import Source, read, save

TIMING = ('daily', 'weekly', 'confirm')
RANKINGS = ('base', 'stress')
POLICIES = ('A', 'B', 'C')


class Execution:
    def __init__(self, timing, policy, cost):
        if timing not in TIMING:
            raise ValueError(timing)
        self.timing = timing
        self.book = Ledger(policy, cost)
        self.previous = None
        self.trim = False
        self.deferred = 0
        self.buy_sessions = 0
        self.switches = 0

    def decide(self, row):
        target = row['target']
        # The first signal of a week is actionable immediately. On other
        # days require two matching closes, unless the target is cash.
        confirmed = self.timing == 'confirm' and self.previous == target
        immediate = self.timing == 'daily' or row['week'] or confirmed
        self.trim = not immediate
        if immediate:
            self.book.order(target, row['strategy'])
        else:
            frequency.order(self.book, row)
        if self.book.a['halted'] or target in (e.CASH, {}):
            self.previous = None
        else:
            self.previous = target
            if self.book.pending != target:
                self.deferred += 1

    def settle(self, h, index):
        old = self.book.a['asset']
        _, fills = self.book.settle(h, index, trim_only=self.trim)
        if any(f['side'] == 'BUY' for f in fills):
            if self.trim:
                raise AssertionError('Unexpected off-schedule buy')
            self.buy_sessions += 1
            if old != e.CASH and any(f['side'] == 'SELL' for f in fills):
                self.switches += 1
        if self.book.a['halted']:
            self.previous = None

    def result(self, first):
        r = self.book.result(first)
        return dict(ending=r['end'], net=r['net'], annualized=r['cagr'],
                    drawdown=r['drawdown'], fees=r['fees'], fills=r['trades'],
                    buy_days=self.buy_sessions, buy_and_sell_days=self.switches,
                    deferred_signals=self.deferred, turnover=r['turnover'],
                    exposure=r['average_exposure'], halted_days=r['days']['halt'],
                    halts=len(r['halts']))


def evaluate(src, start, end, signals, continuous):
    costs = [0., e.COST, 2*e.COST] if continuous else [e.COST]
    books = {(p,t,c): Execution(t,p,c) for p in POLICIES for t in TIMING for c in costs}
    if len(signals) != end-start+1:
        raise ValueError('Incomplete signal tape')
    for i, row in enumerate(signals, start):
        if row['date'] != src.d[i]:
            raise ValueError('Misaligned signal dates')
        for book in books.values():
            if i != start:
                book.settle(src.h, i)
            book.decide(row)
    return {key: account.result(src.d[start]) for key, account in books.items()}


def summarize(rows):
    results = []
    for pool in sorted({row['pool'] for row in rows}):
        for years in (1, 3):
            for policy in POLICIES:
                group = {(r['period'], r['ranking'], r['timing']): r['net'] for r in rows
                         if r['pool'] == pool and r['period'].startswith(str(years)+'y-')
                         and r['policy'] == policy}
                starts = sorted({k[0] for k in group})
                for ranking in RANKINGS:
                    for timing in TIMING:
                        for control in ('daily', 'weekly'):
                            if ranking == 'base' and timing == control:
                                continue
                            diff = [group[d,ranking,timing] - group[d,'base',control] for d in starts]
                            results.append(dict(pool=pool,years=years,policy=policy,ranking=ranking,
                                                timing=timing,base_control=control,starts=len(diff),
                                                wins=sum(d>0 for d in diff),ties=diff.count(0.),
                                                losses=sum(d<0 for d in diff),
                                                median_net_diff=statistics.median(diff),
                                                mean_net_diff=statistics.mean(diff)))
    return results


def run(snapshot, root, pools=('67','20000')):
    src = Source(snapshot)
    root = Path(root)
    out = root/'report'
    rows = []
    checks = 0
    with (out/'weekly-entry.csv').open() as f:
        reference = {(r['pool'],r['period'],r['arm']):r for r in csv.DictReader(f)}
    for pool in pools:
        for ranking in RANKINGS:
            folder = root/'tapes'/('stress-'+pool if ranking == 'stress' else pool)
            for label,first,last in src.jobs():
                signals = read(folder/(label+'-A.json.gz'))['tape']
                for (policy,timing,cost), result in evaluate(src,first,last,signals,label=='continuous').items():
                    if ranking == 'base' and timing in ('daily','weekly'):
                        key = {0.:'free-',e.COST:'',2*e.COST:'double-'}[cost]+policy
                        expected = reference[pool,label,key]
                        for dst, col in [('ending','end'),('fees','fees'),('fills','fills'),('drawdown','drawdown')]:
                            if result[dst] != float(expected[timing+'_'+col]):
                                raise AssertionError((pool,label,key,timing,dst))
                        checks += 1
                    rows.append(dict(pool=pool,period=label,policy=policy,ranking=ranking,
                                     timing=timing,cost=cost,**result))
            print('Completed turnover comparisons', pool, ranking, flush=True)
    csv_file(out/'turnover.csv',rows)
    csv_file(out/'turnover-paired.csv',summarize(rows))
    save(out/'turnover-checks.json',{'accounts':len(rows),'matched_controls':checks})


if __name__ == '__main__':
    run(*sys.argv[1:])
