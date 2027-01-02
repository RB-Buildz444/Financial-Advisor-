"""One post-hoc diagnostic. Allow opening a new position or rotating at the
first close of each ISO week. Continue to accept cash and risk exits daily."""
import sys
from pathlib import Path
from advisor import engine as e
from .risk import Ledger
from .source import Source, save, read
from .compare import csv_file


def order(account,record):
    signal=record['target']
    if record['week'] or signal in (e.CASH,{}):
        account.order(signal,record['strategy'])
    elif account.a['halted'] or account.a['asset']==e.CASH:
        account.order(e.CASH,record['strategy'])
    # Otherwise retain the last weekly target. Settlement can trim positions
    # to those weights but can neither top them up nor rotate intraweek.


def run(snapshot,root,pools=('67','20000')):
    source=Source(snapshot)
    root=Path(root)
    rows=[]
    for pool in pools:
        base=read(root/'report'/pool/'results.json')
        for key,first,last in source.jobs():
            t=read(root/'tapes'/pool/(key+'-A.json.gz'))['tape']
            accounts={p:Ledger(p) for p in ('A','B','C')}
            if key=='continuous':
                for p in ('A','B','C'):
                    accounts['free-'+p]=Ledger(p,0.)
                    accounts['double-'+p]=Ledger(p,.003)
            for i,rec in enumerate(t,first):
                for a in accounts.values():
                    if i>first:
                        a.settle(source.h,i,trim_only=not t[i-first-1]['week'])
                    order(a,rec)
            for tag,a in accounts.items():
                r=a.result(source.d[first])
                b=base[key][tag]
                rows.append(dict(pool=pool,period=key,arm=tag,weekly_end=r['end'],daily_end=b['end'],
                                 net_difference=r['net']-b['net'],weekly_fees=r['fees'],daily_fees=b['fees'],
                                 weekly_drawdown=r['drawdown'],daily_drawdown=b['drawdown'],
                                 weekly_fills=r['trades'],daily_fills=b['trades'],weekly_halts=len(r['halts']),
                                 daily_halts=len(b['halts']),weekly_exposure=r['average_exposure'],
                                 daily_exposure=b['average_exposure']))
    csv_file(root/'report'/'weekly-entry.csv',rows)


if __name__=='__main__':
    run(*sys.argv[1:])
