"""Aggregate completed and partial shards; never silently label incomplete research as complete."""
import argparse
import json
from pathlib import Path
from advisor import v7, v8

def main():
    p=argparse.ArgumentParser()
    p.add_argument('directory',type=Path)
    p.add_argument('--quick',action='store_true')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    rows=[]
    shards={}
    metrics={}
    for f in sorted(a.directory.rglob('checkpoint.json')):
        doc=json.loads(f.read_text())
        ident=doc['identity']
        key=ident['universe']+'/'+ident['window']
        if key in shards or ident['quick']!=a.quick or doc['checksum']!=v8.digest(doc['rows']):
            raise ValueError('Duplicate, mixed or corrupt shard')
        shards[key]=len(doc['rows'])
        rows.extend(doc['rows'].values())
        if f.with_name('metrics.json').exists():
            metrics[key]=json.loads(f.with_name('metrics.json').read_text())
    expected=len(v8.cases(v7.WARMUP+100,'continuous',a.quick))
    required={u+'/'+w for u in ('fixed_20','etf_only') for w in ('continuous','early','late')}
    complete=set(shards)==required and all(n==expected for n in shards.values())
    report=v8.summarize(rows)
    report.update(complete=complete,expected=expected*6,shards=shards,metrics=metrics)
    v8.atomic_json(a.output,report)
    print(f"V8: {len(rows)}/{expected*6} complete; complete={complete}; hard halts={report['hard_halts']}; reentries={report['reentries']}")
    if not complete:
        raise SystemExit(75)
if __name__=='__main__':
    main()
