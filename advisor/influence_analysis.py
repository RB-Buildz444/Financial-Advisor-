"""Descriptive public-disclosure analytics; never produces orders or claims causation."""
from collections import defaultdict
from statistics import median, mean
from datetime import datetime, timedelta
import math, re

def timestamp(value):
    try:
        t=datetime.fromisoformat(value.replace('Z','+00:00'))
        return t if t.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None

def finite_positive(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>0

def analyze(filings, network, observations, articles, now):
    # One observation per owner, ticker and baseline; clustered filings do not inflate sample size.
    owners={p['id']:p['name'] for p in network.get('people',[])}
    by_filing={(r['id'],r['symbol']):r for r in filings if not r.get('amendment')}
    samples=defaultdict(dict)
    for obs in observations:
        f=by_filing.get((obs['filing_id'],obs['symbol']))
        if not f or obs['sessions']!=5: continue
        # Only attribute observations to a single disclosed reporting owner.
        p=f.get('people',[])
        if len(p)!=1: continue
        value=obs.get('excess_return')
        if not isinstance(value,(int,float)) or not math.isfinite(value): continue
        samples[p[0]['id']].setdefault((obs['symbol'],obs['baseline']),value)
    ranking=[]
    for pid,name in owners.items():
        # A descriptive association, not a forecast; overlapping periods may remain.
        values=list(samples[pid].values())
        ranking.append({'person':pid,'name':name,'observations':len(values),
            'mean_absolute_excess_5d':mean(map(abs,values)) if len(values)>=10 else None,
            'mean_signed_excess_5d':mean(values) if len(values)>=10 else None,
            'status':'descriptive_only' if len(values)>=10 else 'insufficient_sample'})
    ranking.sort(key=lambda r:(r['mean_absolute_excess_5d'] is not None,r['mean_absolute_excess_5d'] or 0,r['observations']),reverse=True)
    # Historical disclosed roles are not proof of a present relationship or supply chain.
    roles=defaultdict(dict)
    for edge in network.get('relationships',[]):
        roles[edge['person']][edge['symbol']]=edge
    connections=[{'person':p,'symbols':sorted(edges),'evidence':list(edges.values()),
                  'status':'shared_disclosed_owner_or_role_not_supplier_evidence'}
                 for p,edges in roles.items() if len(edges)>1]
    # Compare only like-kind, same-person and same-issuer reported transaction values.
    groups=defaultdict(list)
    for tx in network.get('capital_events',[]):
        if tx.get('amendment') or len(tx.get('people',[]))!=1: continue
        if tx.get('kind') not in ('open_market_or_private_purchase','open_market_or_private_sale'): continue
        if not finite_positive(tx.get('notional_usd')): continue
        pub=timestamp(tx.get('published_at'))
        if pub is None or pub>now: continue
        groups[(tx['people'][0],tx['symbol'],tx['kind'])].append((pub,tx))
    anomalies=[]
    for key,rows in groups.items():
        rows.sort(key=lambda pair:pair[0])
        for pub,tx in rows:
            if pub<now-timedelta(days=30): continue
            previous=[t['notional_usd'] for date,t in rows if pub-timedelta(days=365)<=date<pub]
            if len(previous)<5: continue
            baseline=median(previous)
            ratio=tx['notional_usd']/baseline
            if ratio>=3 and math.isfinite(ratio):
                anomalies.append({'person':key[0],'symbol':key[1],'kind':key[2],
                    'notional_usd':tx['notional_usd'],'prior_median_usd':baseline,
                    'multiple':ratio,'prior_count':len(previous),'filing_id':tx['filing_id'],
                    'published_at':tx['published_at'],'source_url':tx['source_url'],
                    'status':'unusual_reported_notional_not_trading_signal'})
    # News is only a candidate for review; a name mention is not a verified quote.
    mentions=[]
    for article in articles[:200]:
        title=article.get('headline') or ''
        pub=timestamp(article.get('updated_at') or article.get('created_at'))
        if pub is None or pub>now or not isinstance(title,str): continue
        for pid,name in owners.items():
            # SEC often uses surname-first formatting: no speculative name aliases.
            if len(name.split())<2 or len(name)<7: continue
            if re.search(r'(?<!\\w)'+re.escape(name)+r'(?!\\w)',title,re.I):
                mentions.append({'person':pid,'headline':title,'url':article.get('url'),
                    'published_at':pub.isoformat(),'symbols':article.get('symbols') or [],
                    'status':'unverified_name_mention_not_statement'})
                if len(mentions)>=100: break
        if len(mentions)>=100: break
    return {'influence_ranking':ranking,'cross_company_connections':connections,
            'unusual_transactions':sorted(anomalies,key=lambda r:r['multiple'],reverse=True),
            'news_mentions':mentions,'trade_eligible':False,
            'note':'Thresholds are exploratory. No personal surveillance, causal inference or trading instructions.'}
