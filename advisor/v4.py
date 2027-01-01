"""V4 research prioritization, forward evidence and portfolio risk diagnostics.
Research only: never modifies portfolio targets, universe or execution.
"""
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from statistics import mean, stdev, correlation
from urllib.parse import urlsplit
import hashlib, json, math, re
from . import context, engine

SYMBOL = re.compile(r'^[A-Z][A-Z0-9.-]{0,9}$')
SECTORS = {'AAPL':'technology','MSFT':'technology','NVDA':'technology','GOOGL':'communication',
           'AMZN':'consumer discretionary','JPM':'financials','WMT':'consumer staples','XOM':'energy',
           'XLK':'technology','XLF':'financials','XLE':'energy','XLP':'consumer staples','XLV':'healthcare','XLU':'utilities'}
def timestamp(value):
    try:
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError,TypeError,AttributeError): return None

def valid_url(value):
    try:
        u=urlsplit(value or '')
        return u.scheme=='https' and bool(u.hostname) and not u.username and not u.password
    except (ValueError,TypeError): return False

def identifier(*values):
    return hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()

def issuer_key(name):
    return re.sub(r'[^a-z0-9]','',str(name or '').lower())

def directory(now):
    import os
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured','companies':{}}
    raw=context.external('www.sec.gov','/files/company_tickers.json',agent=agent)
    return {'companies':{r['ticker']:{'name':r['title'],'cik':r['cik_str']} for r in raw.values()
            if SYMBOL.fullmatch(r['ticker'])}}

def opportunities(intel,companies,now):
    """Rank research priority, not predicted returns. No ticker guess from fuzzy names."""
    names=defaultdict(list)
    for sym,c in companies.items(): names[issuer_key(c['name'])].append(sym)
    candidates=defaultdict(dict)
    def add(symbol,kind,source,pub=None,detail='',direction='unknown',weight=1):
        if symbol not in companies or not valid_url(source): return
        date=timestamp(pub)
        if pub and (date is None or date>now or date<now-timedelta(days=180)): return
        key=identifier(kind,source,direction)
        candidates[symbol][key]={'kind':kind,'source_url':source,'published_at':pub,
            'detail':str(detail)[:300],'direction':direction,'weight':weight}
    for r in intel.get('institutional_changes',[]):
        syms=names.get(issuer_key(r.get('issuer')),[])
        # Exact unique issuer match is still not a security-class/CUSIP mapping.
        if len(syms)==1 and r.get('share_change'):
            add(syms[0],'institutional_issuer_candidate',r.get('source_url'),r.get('published_at'),
                r.get('manager'),'increase' if r['share_change']>0 else 'decrease',2)
    for r in intel.get('capital_events',[]):
        if r.get('amendment') or len(r.get('people',[]))!=1: continue
        kind=r.get('kind')
        if kind in ('open_market_or_private_purchase','open_market_or_private_sale') and r.get('notional_usd',0):
            add(r.get('symbol'),'insider_disclosure',r.get('source_url'),r.get('published_at'),kind,
                'increase' if kind.endswith('purchase') else 'decrease',3)
    for r in intel.get('corporate_link_candidates',[]):
        add(r.get('to_symbol'),'unverified_corporate_link',r.get('source_url'),r.get('published_at') or r.get('first_seen_at'),r.get('from_symbol'),weight=1)
    for r in intel.get('reviewed_evidence',{}).get('relationships',[]):
        add(r.get('to_symbol'),'reviewed_economic_link',r.get('source_url'),r.get('published_at'),r.get('kind'),weight=2)
    for r in intel.get('government_award_observations',[]):
        add(r.get('symbol_candidate'),'unverified_award_recipient',r.get('source_url'),r.get('first_seen_at'),r.get('agency'),weight=1)
    for r in intel.get('material_company_events',[]):
        add(r.get('symbol'),'official_material_event',r.get('source_url'),r.get('published_at'),r.get('items'),weight=2)
    rows=[]
    for sym,items in candidates.items():
        # Keep recent filings visible when a long history exceeds the display limit.
        evidence=sorted(items.values(), key=lambda x: (timestamp(x['published_at']) or
                        datetime.min.replace(tzinfo=timezone.utc), x['source_url']), reverse=True)
        kinds=sorted(set(x['kind'] for x in evidence))
        # Bound repeated disclosures per evidence family and flag disagreement.
        score=sum(max(x['weight'] for x in evidence if x['kind']==k) for k in kinds)
        directions={x['direction'] for x in evidence}
        conflict={'increase','decrease'}<=directions
        rows.append({'symbol':sym,'issuer':companies[sym]['name'],'priority':max(0,score-2*conflict),
            'conflicting_flows':conflict,'families':kinds,'evidence':evidence[:30],
            'status':'research_candidate_not_trade','outside_existing_universe':sym not in context.SYMBOLS})
    return sorted(rows,key=lambda r:(-r['priority'],r['symbol']))[:100]

def risk(state,history=None):
    if not state: return []
    accounts=[('100',state['account'])]+[(k,v['account']) for k,v in state.get('capital_tiers',{}).get('accounts',{}).items()]
    rows=[]
    returns_cache={}
    def returns(s):
        if s not in returns_cache:
            bars=history.get(s,[])[-61:]
            returns_cache[s]={b['date']:b['c']/p['c']-1 for p,b in zip(bars,bars[1:]) if p['c']>0}
        return returns_cache[s]
    for key,a in accounts:
        equity=engine.equity(a)
        positions=a.get('positions') or ({a['asset']:a['holding']} if a.get('holding',0)>0 and a.get('asset') else {})
        weights={s:v/equity for s,v in positions.items() if equity>0 and v>0}
        groups=defaultdict(float)
        for s,w in weights.items(): groups[SECTORS.get(s,'unmapped_or_broad_fund')]+=w
        pairs=[]
        if history:
            syms=sorted(weights)
            for i,s in enumerate(syms):
                x=returns(s)
                for t in syms[i+1:]:
                    y=returns(t); days=sorted(x.keys()&y.keys())
                    if len(days)<30: continue
                    xs,ys=[x[d] for d in days],[y[d] for d in days]
                    if stdev(xs)>0 and stdev(ys)>0:
                        c=correlation(xs,ys)
                        if c>=.8: pairs.append({'symbols':[s,t],'correlation':c,'sessions':len(days)})
        rows.append({'account':key,'exposure':sum(weights.values()),'largest_weight':max(weights.values(),default=0),
            'sector_weights':dict(groups),'correlated_pairs':pairs,'correlation_available':history is not None,
            'drawdown':a.get('max_drawdown'),'halted':a.get('halted',False),
            'flags':(['single_asset_concentration'] if max(weights.values(),default=0)>.35 else [])+
                    (['sector_concentration'] if any(w>.5 for s,w in groups.items() if s!='unmapped_or_broad_fund') else [])+
                    (['correlated_holdings'] if pairs else [])})
    return rows

def calendar(intel,now):
    rows={}
    for r in intel.get('scheduled_economic_events',[])+intel.get('reviewed_evidence',{}).get('upcoming',[]):
        date=r.get('event_at') or r.get('date')
        try: day=datetime.fromisoformat(date.replace('Z','+00:00')).date()
        except (ValueError,AttributeError,TypeError): continue
        if not now.date()<=day<=now.date()+timedelta(days=45) or not valid_url(r.get('source_url')): continue
        rows[identifier(date,r.get('title'),r['source_url'])]={'date':date,'title':r.get('title') or r.get('symbol') or 'Reviewed event',
            'source_url':r['source_url'],'status':r.get('verification') or r.get('status')}
    return sorted(rows.values(),key=lambda x:x['date'])

def forward(ledger,rows,history,now):
    """Freeze daily hypotheses and settle five-session relative returns after observation."""
    journal=ledger.setdefault('hypotheses',{})
    for r in rows[:20]:
        if r['conflicting_flows'] or not any(e['direction']=='increase' for e in r['evidence']): continue
        key=identifier(r['symbol'], sorted(identifier(e['kind'],e['source_url'],e['direction']) for e in r['evidence']))
        journal.setdefault(key,{'symbol':r['symbol'],'first_seen_at':now.isoformat(),
            'families':r['families'],'hypothesis':'positive_five_session_excess','outcome':None})
    if history:
        bm={x['date']:x['c'] for x in history.get('SPY',[])}
        days=sorted(bm)
        for h in journal.values():
            if h['outcome'] is not None: continue
            cutoff=timestamp(h['first_seen_at']).date().isoformat()
            i=next((i for i,d in enumerate(days) if d>cutoff),len(days))
            if i+5>=len(days): continue
            bars={x['date']:x['c'] for x in history.get(h['symbol'],[])}
            a,b=days[i],days[i+5]
            if a not in bars or b not in bars or min(bars[a],bars[b],bm[a],bm[b])<=0: continue
            h['outcome']={'baseline':a,'end':b,'excess':bars[b]/bars[a]-bm[b]/bm[a]}
    by=defaultdict(list)
    for h in journal.values():
        if h['outcome'] is not None:
            for kind in h['families']: by[kind].append(h['outcome']['excess'])
    return [{'family':k,'observations':len(v),'mean_excess':mean(v),'positive_fraction':sum(x>0 for x in v)/len(v),
             'status':'descriptive_overlapping_not_validated'} for k,v in sorted(by.items())]

def followup(now,companies,rows):
    """Fetch only a bounded set of newly discovered issuers, not the whole exchange."""
    import os,time
    from .market_intelligence import filing_rows
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured','companies':{}}
    results={}
    for row in [r for r in rows if r['outside_existing_universe']][:5]:
        s=row['symbol']; cik=companies[s]['cik']
        try:
            time.sleep(.25)
            raw=context.external('data.sec.gov',f'/submissions/CIK{int(cik):010d}.json',agent=agent)
            filings=filing_rows(raw,cik,s,now)
            results[s]={'status':'ok','issuer_cik':cik,'filings':filings[:20]}
        except (RuntimeError,ValueError,KeyError,TypeError,OSError): results[s]={'status':'unavailable'}
    return {'status':'partial' if any(r['status']!='ok' for r in results.values()) else 'ok','companies':results}

def shared_exposure(state):
    """Show common exposure without combining the independent accounts into one fund."""
    if not state: return []
    accounts=[('100',state['account'])]+[(k,v['account']) for k,v in state.get('capital_tiers',{}).get('accounts',{}).items()]
    by=defaultdict(dict)
    for name,a in accounts:
        eq=engine.equity(a)
        if eq<=0: continue
        positions=a.get('positions') or ({a['asset']:a['holding']} if a.get('holding',0)>0 and a.get('asset') else {})
        for sym,value in positions.items():
            if value>0: by[sym][name]=value/eq
    return [{'symbol':s,'account_weights':w,'account_count':len(w)} for s,w in sorted(by.items()) if len(w)>1]

def enrich(output,snapshot,state,history,now):
    path=output/'v4_intelligence.json'
    ledger=json.loads(path.read_text()) if path.exists() else {'schema':1}
    if ledger.get('schema')!=1: raise ValueError('V4 ledger schema changed')
    source=context.cached('sec-directory',directory,now,output/'cache',7*86400)
    intel=snapshot.get('market_intelligence',{})
    companies=source.get('data',{}).get('companies',{})
    rows=opportunities(intel,companies,now)
    wanted=[r['symbol'] for r in rows if r['outside_existing_universe']][:5]
    scan=context.cached('v4-candidate-filings',lambda t:followup(t,companies,rows),now,output/'cache',21600) if companies else {'status':'not_collected','data':{}}
    if companies and scan.get('cached') and not set(wanted)<=set(scan.get('data',{}).get('companies',{})):
        scan=context.cached('v4-candidate-filings',lambda t:followup(t,companies,rows),now,output/'cache',0)
    details=scan.get('data',{}).get('companies',{})
    for row in rows:
        row['followup']=details.get(row['symbol'],{'status':'not_collected'})
        facts=snapshot.get('fundamentals',{}).get('data',{}).get('companies',{}).get(row['symbol'],{}).get('facts',{})
        row['financial_context']={k:v for k,v in facts.items() if k in ('RevenueFromContractWithCustomerExcludingAssessedTax','Revenues','NetIncomeLoss','Assets','EarningsPerShareDiluted')}
    reliability=forward(ledger,rows,history,now)
    latest={'status':'research_only','collected_at':now.isoformat(),'directory_status':source['status'],
            'opportunities':rows,'risk':risk(state,history),'calendar':calendar(intel,now),
            'signal_history':reliability,'shared_exposure':shared_exposure(state),'followup_status':scan['status'],'hypotheses':len(ledger.get('hypotheses',{})),
            'limitations':'Research priority, not probability or trade approval. No out-of-universe price history; sector mapping excludes ETF look-through.'}
    context.atomic_json(path,ledger)
    snapshot['v4']=latest
    return latest

def preflight(now=None):
    """Bounded live probes, no state writes or order endpoint calls."""
    import os
    from . import data, market_intelligence, institutional
    now=now or datetime.now(timezone.utc)
    def probe(fn):
        try: return fn()
        except (RuntimeError,ValueError,KeyError,TypeError,OSError): return 'unavailable'
    return {'market_bars':probe(lambda: 'ok' if data.collect(now)[0] else 'no_data'),
            'news':probe(lambda: context.news(now).get('status','ok')),
            'sec':probe(lambda: directory(now).get('status','ok')),
            'fred':probe(lambda: context.macro(now).get('status','ok')) if os.environ.get('FRED_API_KEY') else 'not_configured',
            'government_awards':probe(lambda: market_intelligence.government_awards(now)['status']),
            'federal_reserve':probe(lambda: institutional.federal_reserve(now)['status'])}
