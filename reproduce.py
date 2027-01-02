"""Private offline study. Requires an existing snapshot ZIP and a private output directory."""
import argparse
import hashlib
import os
from pathlib import Path
from study import basic, check, compare, frequency, rescore, tape, turnover
from study.source import ID, Source, read, save

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot',type=Path)
    parser.add_argument('--work',type=Path,default=Path('private-replay'))
    parser.add_argument('--workers',type=int,default=3)
    parser.add_argument('--base-only',action='store_true')
    parser.add_argument('--turnover',action='store_true',
                        help='Include the cost screen and midweek confirmation study')
    parser.add_argument('--hashes',type=Path,help='Optional private JSON map of ticker to SHA-256')
    args=parser.parse_args()
    if not 1<=args.workers<=8:
        parser.error('Use between 1 and 8 workers')
    os.umask(0o077)
    root=args.work.resolve()
    src=Source(args.snapshot,read(args.hashes) if args.hashes else None)
    if src.special:
        raise ValueError('Invalid OHLC rows in the replay')
    code=Path(__file__).resolve().parent
    files=sorted([*code.glob('advisor/*.py'),*code.glob('study/*.py'),code/'study/train.cpp',
                  code/'reproduce.py'])
    manifest={'revision':ID,'snapshot':hashlib.sha256(args.snapshot.read_bytes()).hexdigest(),
              'code':{str(p.relative_to(code)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    stamp=root/'manifest.json'
    if stamp.exists():
        if read(stamp)!=manifest:
            raise ValueError('Changed data or code. Use a new --work directory.')
    elif root.exists() and any(root.iterdir()):
        raise ValueError('Choose an empty --work directory.')
    else:
        save(stamp,manifest)
    print('Price checks passed.',len(src.d),'sessions.',flush=True)
    args0=(args.snapshot,root)
    basic.run(*args0,args.workers)
    tape.run(*args0,'67',args.workers)
    compare.run(*args0,'67')
    if args.base_only:
        if args.turnover:
            extra(args0,args.workers,('67',))
        return
    os.environ['OPENBLAS_NUM_THREADS']='1'
    from study import wide
    if not (root/'parity.json').exists():
        wide.run(*args0,min(3,args.workers),True)
        save(root/'parity.json',{'training_rows':60000})
    wide.run(*args0,args.workers)
    tape.run(*args0,'20000',args.workers)
    compare.run(*args0,'20000')
    for control in wide.CONTROLS:
        tape.run(*args0,control,1,'continuous')
        compare.run(*args0,control)
    check.run(*args0)
    frequency.run(*args0)
    if args.turnover:
        extra(args0,args.workers,('67','20000'))
    print('Complete. Private output directory',root/'report')

def extra(args0,workers,pools):
    if len(pools)==1:
        frequency.run(*args0,pools=pools)
    rescore.run(*args0,workers,pools)
    for pool in pools:
        name='stress-'+pool
        tape.run(*args0,name,workers)
        compare.run(*args0,name)
    turnover.run(*args0,pools=pools)


if __name__=='__main__':
    main()
