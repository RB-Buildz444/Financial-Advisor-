"""V10.2 conservative cash merger and secondary-source diagnostics."""
import math
from datetime import date

EVENTS=(
    dict(ticker='CTLT',date='2024-12-18',kind='cash',cash=63.50,source='https://www.catalent.com/news/novo-holdings-completes-acquisition-of-catalent'),
    dict(ticker='JNPR',date='2025-07-02',kind='cash',cash=40.,source='https://www.sec.gov/Archives/edgar/data/1645590/000114036125034206/ef20055124_ex99-3.htm'),
    dict(ticker='ANSS',date='2025-07-17',kind='stock_and_cash',cash=199.91,successor='SNPS',shares=.3399,source='https://www.sec.gov/Archives/edgar/data/883241/000114036125026139/ef20051970_8k.htm'),
    dict(ticker='WBA',date='2025-08-28',kind='contingent_right',cash=11.45,contingent_max=3.,source='https://www.sec.gov/Archives/edgar/data/1618921/000119312525190603/d87240d8k.htm'),
)

def cash_ratio(event, prior_date, raw_close, adjusted_close):
    """Convert cash per actual share to a ratio on last adjusted marked value.
    Closing-day cash availability is a diagnostic assumption, not observed payment timing.
    """
    if event['kind']!='cash': raise ValueError('Complex consideration not supported')
    lag=(date.fromisoformat(event['date'])-date.fromisoformat(prior_date)).days
    if not 0<lag<=10: raise ValueError('Missing recent pre-close price')
    if not all(math.isfinite(x) and x>0 for x in (raw_close,adjusted_close,event['cash'])):
        raise ValueError('Invalid settlement price')
    ratio=event['cash']/raw_close
    if not .5<=ratio<=1.5: raise ValueError('Unusual settlement ratio requires review')
    return ratio

def cash_events(df, dates, excluded):
    """Use last valid raw close, never a carried quote or post-close trade."""
    import pandas as pd
    settlements={}; records=[]
    for event in EVENTS:
        s=event['ticker']; day=event['date']
        rec=dict(event,status='unresolved')
        if day not in dates: rec['status']='outside_window'
        elif event['kind']!='cash': rec['reason']='requires successor shares or contingent-right ledger'
        elif s in excluded: rec['reason']='ambiguous security identity'
        else:
            series=df[(df.ticker==s)&df.trade].sort_values('date')
            cutoff=pd.Timestamp(day)
            prior=series[series.date<cutoff]
            if prior.empty or not series[series.date>=cutoff].empty:
                rec['reason']='missing prior trade or contradictory trade at/after closing'
            else:
                row=prior.iloc[-1]
                try:
                    last=row.date.date().isoformat()
                    ratio=cash_ratio(event,last,float(row.close),float(row.adj_close))
                    settlements[(day,s)]=ratio
                    rec.update(status='modeled_cash_close',prior_date=last,raw_close=float(row.close),
                               adjusted_close=float(row.adj_close),payout_ratio=ratio,
                               limitation='cash availability at legal closing is a proxy')
                except ValueError as exc: rec['reason']=str(exc)
        records.append(rec)
    return settlements,records

def adjacent_comparison(primary, alternate, tolerance=.005, min_coverage=.99):
    """Compare only consecutive primary sessions; never bridge missing alternate dates."""
    out={}
    for symbol,rows in primary.items():
        alt=alternate.get(symbol,[])
        lookup={r['date']:r['c'] for r in alt}
        if len(lookup)!=len(alt) or any(not math.isfinite(x) or x<=0 for x in lookup.values()):
            out[symbol]={'status':'invalid_second_source'}; continue
        count=0; bad=[]; max_delta=0.
        for a,b in zip(rows,rows[1:]):
            if a['date'] not in lookup or b['date'] not in lookup: continue
            delta=abs(b['c']/a['c']-lookup[b['date']]/lookup[a['date']])
            count+=1; max_delta=max(max_delta,delta)
            if delta>tolerance: bad.append({'date':b['date'],'absolute_return_delta':delta})
        coverage=count/max(1,len(rows)-1)
        out[symbol]=dict(coverage=coverage,overlapping_returns=count,discrepancies=len(bad),
                         examples=bad[:10],max_return_delta=max_delta,
                         status='insufficient_overlap' if coverage<min_coverage or not count else
                         'discrepancies' if bad else 'matched_within_tolerance')
    return dict(symbols=out,tolerance=tolerance,minimum_coverage=min_coverage,
                status='matched' if out and all(r['status']=='matched_within_tolerance' for r in out.values()) else 'unverified_or_discrepant')
