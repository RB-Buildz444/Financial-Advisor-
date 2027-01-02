"""Apply the second cost scenario only to already eligible finalists."""
from dataclasses import asdict
import multiprocessing as mp
from pathlib import Path

from advisor import engine as e
from .source import Source, read, save


def passes(metrics):
    return metrics['score'] > 0 and metrics['return'] > 0


def rescore(h, shortlist):
    # The last 63 sessions never affect either ranking or acceptance.
    end = len(h[e.BENCHMARK])
    valid, hold = end - 126, end - 63
    start = valid - 252
    if start < 121:
        raise ValueError('Insufficient history')
    index = e.build_index(h)
    accepted = []
    for row in shortlist:
        if not passes(row['training']) or not passes(row['validation']):
            continue
        rule = e.Strategy(**row['strategy'])
        training = e.simulate(rule, h, start, valid, cost_rate=2*e.COST, index=index)
        validation = e.simulate(rule, h, valid, hold, cost_rate=2*e.COST, index=index)
        if passes(training) and passes(validation):
            score = min(validation['score'], row['validation']['score'])
            accepted.append((score, rule.name, rule))
    accepted.sort(key=lambda row: row[:2], reverse=True)
    cash = e.Strategy('cash')
    families = {
        kind: asdict(next((s for _, _, s in accepted if s.kind == kind), cash))
        for kind in ('momentum', 'trend', 'reversion')
    }
    winner = accepted[0][2] if accepted else cash
    return dict(winner=asdict(winner), info=dict(families=families),
                accepted=[name for _, name, _ in accepted])


def rank(job):
    pool, index = job
    name = source.d[index] + '.json.gz'
    path = base / ('stress-' + pool) / name
    if path.exists():
        read(path)
        return
    original = read(base / pool / name)
    save(path, rescore(source.window(index), original['rows']))


def run(snapshot, directory, workers, pools):
    global source, base
    source = Source(snapshot)
    base = Path(directory)
    with mp.get_context('fork').Pool(workers) as proc:
        tasks = [(pool, ix) for pool in pools for ix in source.select]
        for n, _ in enumerate(proc.imap_unordered(rank, tasks, chunksize=4), 1):
            if n % 250 == 0 or n == len(tasks):
                print('Cost stress rankings', n, flush=True)
