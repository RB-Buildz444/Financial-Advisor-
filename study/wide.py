"""Expand only training. Archive every trial and reuse the stock validation code."""
from .source import SEED, WIDTH, Source, ROOT, atomic, read, save
from advisor import engine as e, lab
from collections import Counter
import ctypes as ct
from dataclasses import asdict
from pathlib import Path
from functools import lru_cache
import gzip, multiprocessing as mp, random, subprocess, sys, time, resource, tempfile
import numpy as np

KINDS=('cash','benchmark','momentum','reversion','trend')
KEYS=('return','drawdown','trades','score','costs')
CONTROLS=('random1','random2','random3')

@lru_cache(None)
def additions():
    rng=random.Random(SEED)
    # Exclude all generated lookback/trend pairs that could collide with
    # a data-dependent original. This keeps the same extras every week.
    used=set(e.candidates())
    extras=[]
    for kind,qty in [('momentum',10500),('reversion',5433),('trend',4000)]:
        while qty:
            if kind=='trend':
                n=rng.randint(2,119)
                t=rng.randint(max(n+1,20),120)
                threshold=0.
            elif kind=='reversion':
                n=rng.randint(2,20)
                t=rng.randint(20,120)
                threshold=rng.randint(1,32)/400
            else:
                n=rng.randint(3,120)
                t=rng.randint(20,120)
                threshold=rng.randint(0,48)/400
            if n in (8,13,34,89) and t in (40,80,120) and kind!='reversion':
                continue
            if n in (4,7,12) and t in (40,80) and kind=='reversion':
                continue
            s=e.Strategy(kind,n,t,threshold)
            if s not in used:
                used.add(s)
                extras.append(s)
                qty-=1
    return extras


def matrix(pool):
    return np.array([(KINDS.index(x.kind),x.lookback,x.trend,x.threshold) for x in pool],dtype='<f8')


def build():
    if (e.START,e.MAX_DRAWDOWN,e.MAX_WEIGHT,e.COST)!=(100.,.2,.8,.0015):
        raise RuntimeError('Native training requires the pinned engine constants')
    with tempfile.TemporaryDirectory(dir=ROOT) as d:
        library=Path(d)/'train.so'
        subprocess.run(['g++','-std=c++17','-O3','-ffp-contract=off','-fno-fast-math','-shared',
                        '-fPIC',str(ROOT/'train.cpp'),'-o',str(library)],check=True)
        library.replace(ROOT/'train.so')


@lru_cache(None)
def native():
    train=ct.CDLL(str(ROOT/'train.so')).train
    train.argtypes=[ct.c_int]*6+[ct.c_void_p]*5
    train.restype=ct.c_int
    return train


def batch(h,params):
    syms=sorted(h)
    stop=len(h['SPY'])-126
    start=stop-252
    params=np.require(params,dtype=np.float64,requirements='C')
    if params.ndim!=2 or params.shape[1]!=4 or len(params)>WIDTH or not len(params):
        raise ValueError('Unexpected parameter matrix')
    prices=[np.array([[bar[key] for bar in h[s]] for s in syms],dtype=np.float64).T.copy()
            for key in ('o','c')]
    out=np.empty((len(params),5),np.float64)
    signals=np.empty((len(params),252),np.uint8)
    err=native()(len(syms),stop+126,start,stop,len(params),syms.index('SPY'),
                 *(arr.ctypes.data for arr in [*prices,params,out,signals]))
    if err or not np.isfinite(out).all():
        raise ValueError('Native training returned invalid results')
    return out,signals


def trials(h):
    orig=e.candidates()+lab.generated(h,len(h['SPY'])-126)
    pool=orig+additions()
    if len(pool)!=WIDTH or len(set(pool))!=WIDTH:
        raise ValueError('Candidate count changed')
    params=matrix(pool)
    out,sig=batch(h,params)
    return pool,params,out,sig


def to_dict(row):
    d=dict(zip(KEYS,row))
    d['trades']=int(d['trades'])
    return d


def validate(h,pool,stats,signals,indices):
    idx=e.build_index(h)
    end=len(h['SPY'])-126
    symbols=sorted(h)
    for k in indices:
        strategy=pool[k]
        m=e.simulate(strategy,h,end-252,end,index=idx)
        if to_dict(stats[k].tolist())!=m:
            raise AssertionError((strategy,to_dict(stats[k]),m))
        if k<67 or k%100==0:
            codes={s:i+1 for i,s in enumerate(symbols)}
            ref=bytes(codes.get(e.target(strategy,h,t-1,idx),0) for t in range(end-252,end))
            if signals[k].tobytes()!=ref:
                raise AssertionError(('signal mismatch',strategy))


def controls(pool):
    counts=Counter(s.kind for s in pool[:67])
    groups={kind:[j for j,s in enumerate(pool) if s.kind==kind] for kind in KINDS}
    for i,key in enumerate(CONTROLS,1):
        r=random.Random(SEED+i)
        yield key,[j for kind in KINDS for j in r.sample(groups[kind],counts[kind])]


def finalize(h,pool,stats,indices):
    rows=[(pool[k],to_dict(stats[k].tolist())) for k in indices]
    winner,shortlist,info=lab.finalize(h,len(h['SPY']),rows,e.build_index(h),compact=True)
    return dict(winner=asdict(winner),rows=shortlist,info=info)


def one(job):
    i,verify=job
    date=src.d[i]
    dest=base/'20000'/(date+'.json.gz')
    archive=base/'trials'/(date+'.bin.gz')
    if not verify and dest.exists() and archive.exists() and all((base/k/dest.name).exists() for k in CONTROLS):
        read(dest)
        return
    h=src.window(i)
    pool,params,out,sig=trials(h)
    if verify:
        validate(h,pool,out,sig,range(len(pool)))
        print('Full parity',date,len(pool),flush=True)
        return
    baseline=read(base/'67'/dest.name)
    expected={row['name']:row['metrics'] for row in baseline['info']['training_results']}
    if any(to_dict(out[k].tolist())!=expected[pool[k].name] for k in range(67)):
        raise AssertionError('Training parity '+date)
    full=finalize(h,pool,out,range(WIDTH))
    lookup={s.name:j for j,s in enumerate(pool)}
    validate(h,pool,out,sig,[lookup[row['name']] for row in full['rows']])
    full['distinct_training_signals']=len({r.tobytes() for r in sig})
    full['identical_signal_extras']=WIDTH-full['distinct_training_signals']
    # Per-week compressed matrix of 9 little-endian float64 columns, one per trial.
    data=np.column_stack((params,out)).astype('<f8',copy=False).tobytes()
    atomic(archive,gzip.compress(data,compresslevel=1,mtime=0))
    for key,ix in controls(pool):
        save(base/key/dest.name,finalize(h,pool,out,ix))
    save(dest,full)


def run(snapshot,root,workers,parity=False):
    global src,base
    build()
    src=Source(snapshot)
    base=Path(root)
    additions()
    indices=[src.select[k] for k in (0,len(src.select)//2,-1)] if parity else src.select
    tic=time.time()
    with mp.get_context('fork').Pool(workers) as p:
        for n,_ in enumerate(p.imap_unordered(one,[(i,parity) for i in indices]),1):
            if n%50==0 or n==len(indices):
                print(n,'weeks',round(time.time()-tic,2),'s',flush=True)
    print('Peak child KiB',resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,flush=True)


if __name__=='__main__':
    run(sys.argv[1],sys.argv[2],int(sys.argv[3]),'--parity' in sys.argv)
