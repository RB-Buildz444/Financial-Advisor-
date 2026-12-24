"""Real-data diagnostic with point-in-time membership and durable research cases."""
import argparse
import csv
import json
import os
from pathlib import Path
from functools import partial
from advisor import v10,v8,v9,engine,data,financial_accuracy as fa
from validation_v8 import file_hash
from advisor import market_integrity as mi, v10_bundle

def load_market(root,end='2025-12-31'):
    import numpy as np
    import pandas as pd
    import pandas_market_calendars as mcal
    root=Path(root)
    snapshot = v10_bundle.verify(root)
    days=pd.DatetimeIndex(mcal.get_calendar('NYSE').schedule(start_date='2005-01-03',end_date=end).index).tz_localize(None)
    dates=[d.date().isoformat() for d in days]
    spans=pd.read_parquet(root/'membership_intervals.parquet',columns=['ticker','start','end'])
    membership={}
    for row in spans.itertuples(index=False):
        a=pd.Timestamp(row.start).date().isoformat(); b=None if pd.isna(row.end) else pd.Timestamp(row.end).date().isoformat()
        if a<=dates[-1] and (b is None or b>dates[0]): membership.setdefault(str(row.ticker),[]).append((a,b))
    excluded=set()
    with (root/'recycled_tickers.csv').open() as f:
        reader=csv.DictReader(f)
        if reader.fieldnames and 'ticker' in reader.fieldnames:
            excluded={str(row['ticker']) for row in reader}
        elif reader.fieldnames and 'label' in reader.fieldnames:
            excluded={str(row['label']) for row in reader}
        elif reader.fieldnames:
            # Refuse an unrecognized nonempty exclusion file rather than guess identities.
            if any(True for _ in reader): raise ValueError('Unknown recycled ticker schema')
    df=pd.read_parquet(root/'prices.parquet',columns=['date','ticker','open','close','volume','adj_close','source','dividends','stock_splits'])
    df['date']=pd.to_datetime(df.date).dt.tz_localize(None).dt.normalize()
    df=df[df.date.isin(days)&df.ticker.isin(set(membership)|set(data.SYMBOLS))].copy()
    if df.duplicated(['date','ticker']).any(): raise ValueError('Duplicate prices')
    df['o']=df.open*df.adj_close/df.close
    actions=df[(df.dividends.fillna(0)!=0)|(df.stock_splits.fillna(0)!=0)]
    # Corporate action rows with valid raw OHLC are checked on the same adjusted-unit basis.
    action_checked=0
    for row in actions.itertuples(index=False):
        if all(fa.math.isfinite(float(x)) and float(x)>0 for x in (row.open,row.close,row.adj_close)):
            fa.price_row(float(row.open),float(row.close),float(row.adj_close),
                float(row.dividends) if pd.notna(row.dividends) else 0.,
                float(row.stock_splits) if pd.notna(row.stock_splits) else 0.)
            action_checked+=1
    # Record suspicious returns, do not silently delete days or change execution history.
    ordered=df.sort_values(['ticker','date'])
    ratio=ordered.groupby('ticker').adj_close.pct_change(fill_method=None)
    abnormal=ordered.loc[(ratio.abs()>.50)&np.isfinite(ratio),['ticker','date']]
    flagged_prices=int(len(abnormal))

    df['liq']=df.close*df.volume
    df['trade']=(~df.source.astype(str).str.contains('carried',case=False,na=False)) & (df.open>0)&(df.close>0)&(df.adj_close>0)&(df.volume>0)
    # Explicit source halt list takes precedence over observed price rows.
    halted=pd.read_csv(root/'no_trade_days.csv')
    if {'date','ticker'}<=set(halted):
        halted['date']=pd.to_datetime(halted.date).dt.tz_localize(None).dt.normalize()
        bad=pd.MultiIndex.from_frame(halted[['date','ticker']])
        df.loc[pd.MultiIndex.from_frame(df[['date','ticker']]).isin(bad),'trade']=False
    else: raise ValueError('Unrecognized no-trade schema')
    symbols=sorted(set(df.ticker))
    indexed=df.set_index(['date','ticker'])
    arrays=[]
    for name in ('o','adj_close','liq','trade'):
        frame=indexed[name].unstack().reindex(index=days,columns=symbols)
        if name=='trade': arrays.append(frame.fillna(False).to_numpy(dtype=bool))
        else: arrays.append(frame.to_numpy(dtype=float))
    columns={s:tuple(a[:,j] for a in arrays) for j,s in enumerate(symbols)}
    rates={}
    ratepath=root/'rates.csv'
    if ratepath.exists():
        with ratepath.open() as f:
            for row in csv.DictReader(f):
                try: rates[row.get('observation_date',row.get('DATE'))]=float(row['DGS3MO'])/100
                except (ValueError,TypeError,KeyError): continue
    # Explicit verified cash payout / last marked value ratios, if supplied. Never infer a payout from disappearance.
    settlements,settlement_records=mi.cash_events(df,dates,excluded)
    eventpath=root/'settlements.json'
    if eventpath.exists():
        for event in json.loads(eventpath.read_text()):
            if not event.get('source'): raise ValueError('Settlement requires provenance')
            key=(event['date'],event['ticker'])
            if key in settlements: raise ValueError('Duplicate settlement event')
            settlements[key]=float(event['payout_ratio'])
    market=v10.Market(dates,columns,membership,settlements,rates,excluded)
    return market,dict(snapshot=snapshot,historical_labels=len(membership),priced_labels=len(set(membership)&set(columns)),
        missing_labels=sorted(set(membership)-set(columns)),excluded_recycled=sorted(excluded),
        former_labels=sum(all(b is not None and b<=dates[-1] for _,b in spans) for spans in membership.values()),
        member_count_first=len(market.members(0)),member_count_last=len(market.members(len(dates)-1)),
        explicit_settlements=len(settlements),settlement_evidence=settlement_records,cash_rate_observations=len(rates),
        corporate_action_rows=int(len(actions)),corporate_action_rows_checked=action_checked,
        large_adjusted_price_moves=flagged_prices,corporate_actions_independently_verified=False,
        exit_gap_metadata_rows=len(pd.read_csv(root/'exit_gaps.csv')),survivorship_bias_resolved=False,
        limitations='Adjusted-unit reinvestment proxy, no actual quotes, published membership dates assumed observable, unresolved exits not fabricated.')

class Archive(v9.GitArchive):
    def __init__(self,identity):
        import re
        self.root='https://api.github.com/repos/'+os.environ['GITHUB_REPOSITORY']
        self.token=os.environ['GH_TOKEN']; self.branch='v10-research'
        self.path='research-v10/'+v8.digest(identity)+'/checkpoint.json'
        revision=os.environ['GITHUB_SHA']
        if not re.fullmatch('[0-9a-f]{40}',revision): raise ValueError('Invalid revision')
        if self.api('GET','')['private']: raise ValueError('Public research only')
        if self.api('GET','/git/ref/heads/'+self.branch,missing=True) is None:
            from urllib.error import HTTPError
            try: self.api('POST','/git/refs',{'ref':'refs/heads/'+self.branch,'sha':revision})
            except HTTPError as exc:
                if exc.code!=422 or self.api('GET','/git/ref/heads/'+self.branch,missing=True) is None: raise

def quick_cases(m, start, stop):
    jobs = {f'100:{engine.COST}:{spec.id}': partial(v10.simulate, m, spec, start, stop, 100, engine.COST)
            for spec in v10.BASE}
    for gap, factor, delay in v10.stress_cases(start, stop):
        jobs[f'stress:{gap}:{factor}:{delay}'] = partial(
            v10.simulate, m, v10.Spec('blend'), start, stop, 100, engine.COST * 2, delay, (gap, factor))
    jobs['walk_forward'] = partial(v10.walk_forward, m, start, stop)
    return jobs


def validate_case(key, result):
    if not isinstance(result, dict) or result.get('promotion_authorized') is not False:
        raise ValueError('Invalid diagnostic case')
    if key == 'walk_forward':
        folds = result.get('folds')
        if not isinstance(folds, list) or len(folds) != 1 or not isinstance(folds[0], dict):
            raise ValueError('Incomplete quick walk-forward case')
        for side in ('candidate', 'control'):
            validate_case(side, folds[0].get(side))
        return
    if fa.row_gate(result) in ('quarantined_accounting', 'quarantined_invalid_balance'):
        raise fa.FinancialError('Unreconciled case cannot enter research archive')
    if key.startswith('stress:'):
        gap, factor = result['stress']
        expected = f"stress:{gap}:{factor}:{result['delay']}"
        if result['policy'] != v10.Spec('blend').id or result['cost_rate'] != engine.COST * 2:
            raise ValueError('Incompatible stress settings')
    elif key not in ('candidate', 'control'):
        expected = f"{result['capital']}:{result['cost_rate']}:{result['policy']}"
    else:
        return
    if key != expected:
        raise ValueError('Case key does not match result')


def run_cases(identity, jobs, path, archive):
    local = json.loads(path.read_text()) if path.exists() else None
    remote = archive.read()[0] if archive else None
    doc = v9.merge(local, remote)
    if doc is None:
        doc = dict(version=v8.VERSION, identity=identity, rows={}, checksum=v8.digest({}))
    if doc.get('identity') != identity:
        raise ValueError('Incompatible experiment checkpoint')
    rows = doc['rows']
    if rows.keys() - jobs.keys():
        raise ValueError('Unexpected case in checkpoint')
    for key, row in rows.items():
        validate_case(key, row)
    print(f'Restored {len(rows)} of {len(jobs)} verified V10.3 cases', flush=True)
    if rows:
        v8.atomic_json(path, doc)
        if archive and doc != remote:
            archive.put(doc)
    for key, run in jobs.items():
        if key in rows:
            continue
        result = run()
        validate_case(key, result)
        rows[key] = result
        doc['checksum'] = v8.digest(rows)
        v8.atomic_json(path, doc)
        if archive:
            archive.put(json.loads(path.read_text()))
        print('V10 completed', key, flush=True)
    return rows


def read_audit(path, snapshot, required):
    if path is None and not required:
        return None
    if path is None:
        raise ValueError('Remote replay requires a V10 audit')
    audit = json.loads(path.read_text())
    if (audit.get('snapshot') != snapshot or audit.get('scope') != 'fixed_20_only'
            or audit.get('primary_sha256') != snapshot['files']['prices.parquet']
            or audit.get('promotion_authorized') is not False):
        raise ValueError('Audit dataset mismatch')
    return audit


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,required=True); p.add_argument('--output',type=Path,required=True)
    p.add_argument('--remote',action='store_true'); p.add_argument('--quick',action='store_true')
    p.add_argument('--audit',type=Path)
    a=p.parse_args()
    if not a.quick:
        raise ValueError('Full tournament disabled until independent market data and accuracy review are approved')
    audit = read_audit(a.audit, v10_bundle.manifest(), a.remote)
    m, coverage = load_market(a.root)
    stop = len(m.days)
    start = stop - 378
    if start < v10.WARMUP:
        raise ValueError('Insufficient trading sessions for quick replay')
    snapshot = coverage['snapshot']
    sources = ('advisor/v10.py', 'advisor/v7.py', 'advisor/engine.py', 'advisor/v3.py',
               'advisor/v6.py', 'advisor/v8.py', 'advisor/v9.py', 'advisor/data.py',
               'advisor/financial_accuracy.py', 'advisor/market_integrity.py',
               'advisor/v10_bundle.py', 'validation_v10.py')
    optional = {s: file_hash(a.root / s) for s in ('rates.csv', 'settlements.json') if (a.root / s).exists()}
    identity = dict(engine={s: file_hash(Path(__file__).parent / s) for s in sources},
                    inputs={**snapshot['files'], **optional}, snapshot=snapshot['version'],
                    sessions=v8.digest(m.days), start=start, stop=stop, quick=True, schema=4,
                    financial_accuracy=fa.VERSION, market_integrity='10.3')
    path = a.output.with_name('checkpoint-v10.3.json')
    archive = Archive(identity) if a.remote else None
    rows = run_cases(identity, quick_cases(m, start, stop), path, archive)
    evaluations={}
    for key,row in rows.items():
        if key.startswith(('stress:','walk_forward')): continue
        control=f"{row['capital']}:{row['cost_rate']}:{v10.Spec('spy_hold').id}"
        if control in rows: evaluations[key]=v10.critic(row,rows[control])
    # Keep the old tournament separate; comparable execution requires same engine/data.
    release=fa.release_gate(audit,[row for key,row in rows.items() if key!='walk_forward'])
    result=dict(market_data_audit=audit,financial_release=release,invalidated_revisions=fa.INVALID_REVISIONS,coverage=coverage,identity=identity,experiments=rows,evaluations=evaluations,
        unrestricted_spy_return=float(m.columns['SPY'][1][stop-1]/m.columns['SPY'][0][start]-1),
        prior_tournament={'version':'V8','simulations':1008,'run_id':50115527983,'reused_as_prior_evidence':True},
        promotion_authorized=False,holdout='prospective_only',status='diagnostic_only_unverified_market_data')
    v8.atomic_json(a.output,result)
    if archive:
        report_identity=dict(identity,record_type='summary',audit_digest=v8.digest(audit))
        summary = {'summary': json.loads(a.output.read_text())}
        Archive(report_identity).put(dict(version=v8.VERSION,identity=report_identity,rows=summary,checksum=v8.digest(summary)))
    print('V10 result',json.dumps({'cases':len(rows),'coverage':coverage,'folds':len(rows['walk_forward']['folds']),'financial_release':release,'balances':{k:round(v['balance'],4) for k,v in rows.items() if k!='walk_forward'}},allow_nan=False),flush=True)
if __name__=='__main__': main()
