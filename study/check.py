"""Fail closed on replay differences and summarize the prespecified comparisons."""
import gzip, hashlib, json, statistics, sys, zipfile
from pathlib import Path
from .source import Source, ID, FIRST, WIDTH, read, save
from .compare import csv_file


def same(a,b,what):
    if a!=b:
        raise AssertionError((what,a,b))


def run(snapshot,root):
    src=Source(snapshot)
    root=Path(root)
    out=root/'report'
    with zipfile.ZipFile(snapshot) as f:
        ref='results/metrics.json'
        if ref in f.namelist():
            if f.namelist().count(ref)!=1 or f.getinfo(ref).file_size > 2000000:
                raise ValueError('Unexpected baseline reference')
            reference=json.loads(f.read(ref))
        else:
            reference=None
    orig=read(out/'67/results.json')
    expanded=read(out/'20000/results.json')
    checks=[] if reference is None else [reference['continuous']]+reference['years']
    for old in checks:
        key=old['label'].replace('year_','1y-')
        new=orig[key]['A']
        for k,l in [('end','final_equity'),('fees','costs'),('drawdown','account_max_drawdown_mark'),('trades','trades')]:
            same(new[k],old[l],(key,k))
        same(next((h['trigger'] for h in new['halts']),None),old['halt_date'],key)
        same(orig[key]['spy-A']['net'],old['spy_cost_matched']['return'],key)
        same(orig[key]['spy100']['net'],old['benchmark_frictionless_return'],key)
        same(new['days']['invested'],old['cash_reasons']['invested'],key)
        if abs(new['average_exposure']-old['avg_exposure'])>1.e-12:
            raise AssertionError('exposure divergence')
    sel=read(out/'67/selectors.json')
    if reference is not None:
        same(sel['weekly'],reference['selection_kinds'],'weekly counts')
        same(sel['shadow_end'],{k:x['equity'] for k,x in reference['experiments_final'].items()},'shadows')
    for pool in ['67','20000']:
        res=read(out/pool/'results.json')
        for label,first,last in src.jobs():
            for name,record in res[label].items():
                if 'days' not in record:
                    continue
                same(sum(record['days'].values()),last-first,(label,name))
                if 'spy-' in name or name in ('A','fixed','B','C'):
                    for event in record['halts']:
                        if event['eligible']:
                            same(src.d.index(event['eligible'])-src.d.index(event['flat']),126,'wait')
                        if event['reentry'] and event['reentry']<=event['eligible']:
                            raise AssertionError(event)
            same(res[label]['spy100'],orig[label]['spy100'],'identical benchmark')
    paired=[]
    for years in (1,3):
        for mode in ('A','B','C'):
            deltas=[expanded[k][mode]['net']-orig[k][mode]['net'] for k in orig if k.startswith(str(years)+'y-')]
            paired.append(dict(years=years,policy=mode,starts=len(deltas),wins=sum(v>0 for v in deltas),
                               ties=deltas.count(0.),losses=sum(v<0 for v in deltas),
                               mean_diff=statistics.mean(deltas),median_diff=statistics.median(deltas)))
    csv_file(out/'pool-comparison.csv',paired)
    trials=[]
    all_counts=[]
    for i in src.select:
        d=src.d[i]
        file=root/'trials'/(d+'.bin.gz')
        with gzip.open(file,'rb') as fh:
            b=fh.read()
        same(len(b),9*8*WIDTH,'wrong trial file length')
        info=read(root/'20000'/(d+'.json.gz'))
        same(info['info']['candidate_count'],WIDTH,'pool size')
        distinct=info['distinct_training_signals']
        trials.append(dict(date=d,count=WIDTH,unique_training_paths=distinct,
                           uncompressed_sha256=hashlib.sha256(b).hexdigest()))
        if i==FIRST or src.week[i]!=src.week[i-1]:
            all_counts.append(distinct)
    csv_file(out/'trial-index.csv',trials)
    same(len(all_counts),sum(sel['weekly'].values()),'weeks')
    report=dict(revision=ID,sessions=len(src.d),comparisons_to_reference=len(checks),
                weeks=len(all_counts),rankings=len(src.select),trials=len(src.select)*WIDTH,
                distinct_signal_paths=dict(min=min(all_counts),median=statistics.median(all_counts),
                                           max=max(all_counts)),bad_bars=src.special)
    save(out/'checks.json',report)
    print(report)


if __name__=='__main__':
    run(*sys.argv[1:])
