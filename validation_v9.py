"""Public V9 historical replay with periodic remote persistence and bounded retries."""
import argparse
import json
import os
import time
from pathlib import Path
from advisor import v8,v9,v7,v6,data,engine
from validation_v8 import load_market,file_hash

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path('/tmp/market-prices.parquet'))
    p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--universe',choices=['fixed_20','etf_only'],required=True)
    p.add_argument('--window',choices=['continuous','early','late'],required=True)
    p.add_argument('--quick',action='store_true')
    p.add_argument('--seconds',type=float,default=1700)
    p.add_argument('--remote',action='store_true')
    a=p.parse_args()
    h=load_market(a.data,a.universe)
    identity={'dataset':file_hash(a.data),'code':v8.digest({s:file_hash(Path(__file__).parent/s) for s in
      ('advisor/v8.py','advisor/v7.py','advisor/v6.py','advisor/v3.py','advisor/engine.py','advisor/data.py','advisor/v9.py','validation_v9.py','validation_v8.py')})}
    archive=None
    if a.remote:
        shard=a.universe+'-'+a.window
        archive=v9.GitArchive(os.environ['GITHUB_REPOSITORY'],os.environ['GH_TOKEN'],
            'v9-research-'+shard,os.environ['GITHUB_SHA'],'quick' if a.quick else 'full',shard)
        print('Restored completed cases:',v9.recover(a.checkpoint,archive),flush=True)
    progress=v9.DurableProgress(a.checkpoint,archive) if archive else lambda line:print(line,flush=True)
    started=time.monotonic()
    for attempt in range(3):
        try:
            stats=v8.replay(h,a.universe,a.window,a.checkpoint,identity,quick=a.quick,
                seconds=max(0,a.seconds-(time.monotonic()-started)),progress=progress)
            if archive:
                progress.flush()
            break
        except (OSError,TimeoutError) as exc:
            print('Transient persistence failure; retry',attempt+1,type(exc).__name__,flush=True)
            if attempt==2:
                raise
            time.sleep(2**attempt)
            if archive:
                v9.recover(a.checkpoint,archive)
    stats.update(holdout=v9.holdout_status(h),promotion_authorized=False)
    v8.atomic_json(a.checkpoint.with_name('metrics.json'),stats)
    print(json.dumps(stats),flush=True)
    if not stats['complete']:
        raise SystemExit(75)

if __name__=='__main__':
    main()
