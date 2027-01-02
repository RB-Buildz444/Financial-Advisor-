import sys, time, multiprocessing as mp
from pathlib import Path
from dataclasses import asdict
from .source import Source, save, read
from advisor import lab, engine as e

def single(i):
    dest = folder/(src.d[i]+'.json.gz')
    if dest.exists():
        read(dest)
        return
    h=src.window(i)
    winner, rows, info=lab.discover(h,len(h['SPY']))
    save(dest,dict(winner=asdict(winner),rows=rows,info=info))

def run(snapshot, directory, workers):
    global src, folder
    src = Source(snapshot)
    folder = Path(directory)/'67'
    folder.mkdir(parents=True,exist_ok=True)
    print(len(src.d),len(src.select),len(src.special),src.special[:4],flush=True)
    tic=time.time()
    with mp.get_context('fork').Pool(workers) as pool:
        for n,_ in enumerate(pool.imap_unordered(single,src.select,chunksize=3),1):
            if n%100==0 or n==len(src.select):
                print('baseline weeks',n,round(time.time()-tic,2),flush=True)

if __name__=='__main__':
    run(sys.argv[1],sys.argv[2],int(sys.argv[3]))
