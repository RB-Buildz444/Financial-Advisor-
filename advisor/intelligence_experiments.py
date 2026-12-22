"""Research-only opportunity discovery and isolated, timestamped paper experiment."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from . import data, engine as e, v3

def stamp(s):
    try:
        x=datetime.fromisoformat(s.replace('Z','+00:00'))
        return x.astimezone(timezone.utc) if x.tzinfo else None
    except (ValueError,TypeError,AttributeError): return None

def evidence(output,now):
    # Optional human-reviewed official evidence, not scraped personal data.
    import json
    p=output/'reviewed_public_evidence.json'
    if not p.exists(): return {'status':'not_configured','relationships':[],'statements':[],'upcoming':[]}
    raw=json.loads(p.read_text())
    result={'status':'user_reviewed_not_independently_verified','relationships':[],'statements':[],'upcoming':[]}
    for section in ('relationships','statements','upcoming'):
        for row in raw.get(section,[])[:500]:
            url=urlsplit(str(row.get('source_url','')))
            published=stamp(row.get('published_at'))
            if url.scheme!='https' or not url.hostname or not published or published>now: continue
            if row.get('reviewed') is not True or not row.get('evidence'): continue
            if section=='relationships' and (row.get('kind') not in ('supplier','customer','subsidiary','joint_venture','business_partner') or not row.get('from_symbol') or not row.get('to_symbol')): continue
            if section=='statements' and (not row.get('person') or not row.get('symbol')): continue
            if section=='upcoming' and (not stamp(row.get('event_at')) or stamp(row['event_at'])<=now): continue
            result[section].append({**row,'verification':'user_reviewed_public_evidence'})
    return result

def discover(network,changes,reviewed,watchlist):
    opportunities=[]
    # No automatic ticker assignment from a 13F issuer label or CUSIP.
    for r in changes[:200]:
        if r['share_change']>0:
            opportunities.append({'issuer':r['issuer'],'cusip':r['cusip'],'manager':r['manager'],
                'source_url':r['source_url'],'status':'institutional_holding_research_candidate_not_trade'})
    # Traverse at most two directed, human-reviewed economic links, retaining evidence.
    edges=reviewed['relationships']
    for source in sorted(watchlist):
        for a in edges:
            if a['from_symbol']!=source: continue
            for path in ([a],*([a,b] for b in edges if b['from_symbol']==a['to_symbol'] and b['to_symbol']!=source and b['to_symbol']!=a['to_symbol'])):
                dest=path[-1]['to_symbol']
                if dest not in watchlist:
                    opportunities.append({'symbol':dest,'origin':source,'path':path,
                        'status':'reviewed_relationship_research_candidate_no_assumed_benefit'})
                if len(opportunities)>=500: return opportunities
    return opportunities

def compare_words(reviewed,flows):
    pairs=[]
    for s in reviewed['statements']:
        start=stamp(s['published_at'])
        for tx in flows:
            if tx.get('amendment') or tx.get('people')!=[s['person']] or tx.get('symbol')!=s['symbol']: continue
            date=stamp(tx.get('published_at'))
            if date and start<=date<=start+timedelta(days=90):
                pairs.append({'statement':s,'transaction':tx,'status':'temporal_comparison_only_not_intent_or_contradiction'})
                if len(pairs)>=100: return pairs
    return pairs

def advance(ledger,history,now):
    """One independent $100 insider-disclosure trial and an exposure-matched SPY control.
    Signals are made only on observation, filled only on a later session, never in primary accounts.
    """
    if history is None or len(history.get('SPY',[]))<2: return ledger.get('event_experiment',{})
    dates=[b['date'] for b in history['SPY']]
    if 'event_experiment' not in ledger:
        ledger['event_experiment']={'version':1,'accounts':{'insider_purchase':v3.account(),'matched_spy':v3.account()},
            'last_date':dates[-1],'pending':None,'remaining':0,'consumed':[],'events':[]}
    x=ledger['event_experiment']
    if x['last_date'] not in dates: raise ValueError('Intelligence experiment checkpoint missing')
    for i in range(dates.index(x['last_date'])+1,len(dates)):
        d=dates[i]; targets=None
        if x['pending'] and d>x['pending']['decision_date']:
            p=x['pending']; x['pending']=None
            targets=({'insider_purchase':{p['symbol']:.35},'matched_spy':{'SPY':.35}} if p['symbol'] else {'insider_purchase':{},'matched_spy':{}})
            x['remaining']=5 if p['symbol'] else 0
        elif x['remaining']==0 and any(a['positions'] for a in x['accounts'].values()):
            targets={'insider_purchase':{},'matched_spy':{}}
        fills={}
        for name,a in x['accounts'].items():
            fills[name]=v3.portfolio_step(a,history,i,targets[name] if targets is not None else None)
        if x['remaining']>0: x['remaining']-=1
        x['events'].append({'date':d,'kind':'settlement','fills':fills,'equity':{k:e.equity(a) for k,a in x['accounts'].items()}})
        x['last_date']=d
    if not x['pending'] and not x['remaining'] and not any(a['positions'] or a['halted'] for a in x['accounts'].values()):
        candidates=[]
        for f in ledger['filings'].values():
            key=f['id']+':'+f['symbol']; pub=stamp(f.get('published_at')); seen=stamp(f.get('detail_seen_at'))
            if key in x['consumed'] or f.get('amendment') or f['symbol'] not in history or f['symbol']=='SPY': continue
            if not pub or not seen or not now-timedelta(days=3)<=pub<=seen<=now: continue
            if len(f.get('people',[]))!=1: continue
            if any(t['kind']=='open_market_or_private_purchase' and t.get('notional_usd') and t['notional_usd']>0 for t in f.get('transactions',[])):
                candidates.append((pub,key,f['symbol']))
        if candidates:
            _,key,symbol=max(candidates)
            x['pending']={'symbol':symbol,'decision_date':now.astimezone(data.ET).date().isoformat(),'observed_at':now.isoformat(),'filing':key}
            x['consumed'].append(key)
            x['events'].append({'kind':'decision',**x['pending']})
    return x
