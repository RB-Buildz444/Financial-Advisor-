"""Public filing intelligence. Research only; no portfolio mutation."""
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from pathlib import PurePosixPath
import hashlib, json, math, os, re, time
from xml.etree import ElementTree as ET
from . import context, influence_analysis, institutional, intelligence_experiments, corporate_links

FORMS = {'3','4','5','3/A','4/A','5/A','8-K','8-K/A','DEF 14A','SC 13D','SC 13G','SC 13D/A','SC 13G/A','13D','13G','13D/A','13G/A'}
HORIZONS=(1,5,30,90)
def utc(value):
    x=datetime.fromisoformat(value.replace('Z','+00:00'))
    if x.tzinfo is None: raise ValueError('Missing timezone')
    return x.astimezone(timezone.utc)

def text(node,path):
    return (node.findtext(path) or '').strip()

def number(value):
    try:
        x=float(value)
        return x if math.isfinite(x) and x>=0 else None
    except (ValueError,TypeError): return None

def form4(xml, filing):
    """Only explicit non-derivative transactions; amendments remain distinct."""
    root=ET.fromstring(xml)
    for node in root.iter():
        node.tag=node.tag.split('}')[-1]
    if root.tag!='ownershipDocument': raise ValueError('Not ownership XML')
    issuer=text(root,'issuer/issuerCik').lstrip('0')
    if issuer!=str(filing['issuer_cik']).lstrip('0'): raise ValueError('Issuer mismatch')
    people=[]
    for owner in root.findall('reportingOwner'):
        cik=text(owner,'reportingOwnerId/rptOwnerCik').lstrip('0')
        name=text(owner,'reportingOwnerId/rptOwnerName')
        if not cik.isdigit() or not name: continue
        rel=owner.find('reportingOwnerRelationship')
        roles=[]
        if rel is not None:
            for field,role in [('isDirector','director'),('isOfficer','officer'),('isTenPercentOwner','ten_percent_owner'),('isOther','other_reported_owner')]:
                if text(rel,field).lower() in ('1','true'): roles.append(role)
        people.append({'id':'cik:'+cik,'name':name,'roles':roles,'title':text(rel,'officerTitle') if rel is not None else ''})
    transactions=[]
    for i,tx in enumerate(root.findall('nonDerivativeTable/nonDerivativeTransaction')):
        qty=number(text(tx,'transactionAmounts/transactionShares/value'))
        price=number(text(tx,'transactionAmounts/transactionPricePerShare/value'))
        code=text(tx,'transactionCoding/transactionCode')
        side=text(tx,'transactionAmounts/transactionAcquiredDisposedCode/value')
        value=qty*price if qty is not None and price is not None else None
        if value is not None and not math.isfinite(value): value=None
        transactions.append({'index':i,'date':text(tx,'transactionDate/value'),'security':text(tx,'securityTitle/value'),
            'code':code,'side':side,'shares':qty,'price_usd_reported':price,'notional_usd':value,
            'ownership':text(tx,'ownershipNature/directOrIndirectOwnership/value'),
            'nature':text(tx,'ownershipNature/natureOfOwnership/value'),
            'kind':'open_market_or_private_purchase' if code=='P' and side=='A' else
                   'open_market_or_private_sale' if code=='S' and side=='D' else 'other_reported_transaction'})
    return people,transactions

def filing_rows(raw,cik,symbol,now,days=30):
    rows=raw.get('filings',{}).get('recent',{})
    out=[]
    for i,form in enumerate(rows.get('form',[])):
        if form not in FORMS: continue
        try:
            accepted=utc(rows['acceptanceDateTime'][i])
            accession=rows['accessionNumber'][i]
            doc=PurePosixPath(rows['primaryDocument'][i]).name
            if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',accession) or not re.fullmatch(r'[A-Za-z0-9_.-]+',doc): continue
            if not now-timedelta(days=days)<=accepted<=now: continue
            base=f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace("-","")}/'
            out.append({'id':accession,'form':form,'symbol':symbol,'issuer_cik':str(int(cik)),
                'published_at':accepted.isoformat(),'filing_date':rows['filingDate'][i],
                'source_url':base+accession+'-index.htm','document_url':base+doc,
                'amendment':form.endswith('/A'),'items':re.findall(r'\d\.\d{2}',str((rows.get('items') or ['']*len(rows['form']))[i]))})
        except (IndexError,KeyError,ValueError,TypeError): continue
    return sorted(out,key=lambda r:r['published_at'],reverse=True)

def fetch_xml(url,agent):
    if not url.startswith('https://www.sec.gov/Archives/edgar/data/') or not url.endswith('.xml'):
        raise ValueError('Not a supported SEC XML document')
    req=Request(url,headers={'User-Agent':agent,'Accept':'application/xml'})
    with urlopen(req,timeout=15) as res:
        payload=res.read(2_000_001)
    if len(payload)>2_000_000 or b'<!DOCTYPE' in payload.upper() or b'<!ENTITY' in payload.upper():
        raise ValueError('Unsupported XML')
    return payload

def collect(now,known_parsed=None,cache=None,mapping=None,previous=None):
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured','filings':[]}
    mapping=mapping if mapping is not None else context.sec_tickers(now,cache=cache,agent=agent)
    ids={x['ticker']:x['cik_str'] for x in mapping.values()}
    known_parsed=known_parsed or set()
    rows=[]; errors=[]; parsed=0; deferred=0
    for symbol in context.STOCKS:
        if symbol not in ids:
            errors.append(symbol); continue
        cik=ids[symbol]
        try:
            time.sleep(.25)
            raw=context.external('data.sec.gov',f'/submissions/CIK{int(cik):010d}.json',agent=agent)
            filings=filing_rows(raw,cik,symbol,now)
        except (RuntimeError,ValueError,TypeError,KeyError,OSError):
            errors.append(symbol); continue
        for row in filings:
            row['people']=[]; row['transactions']=[]; row['detail_status']='metadata_only'
            rows.append(row)
    # Always give fresh disclosures priority, then the existing backlog, then retries.
    # The previous attempt count keeps an unavailable XML file from starving its peers.
    previous = previous or {}
    tasks = []
    for row in rows:
        if row['form'] not in ('4', '4/A'):
            continue
        key = row['id']+':'+row['symbol']
        if key in known_parsed:
            row['detail_status'] = 'already_parsed'
            continue
        row['xml_attempts'] = previous.get(key, {}).get('xml_attempts', 0)
        tasks.append(row)
    tasks.sort(key=lambda r: utc(r['published_at']), reverse=True)
    tasks.sort(key=lambda r: r['xml_attempts'])
    # Allow two more bounded batches for a backlog. Keep the SEC pacing unchanged.
    limit = 72 if previous else 24
    stop = time.monotonic() + 65
    for row in tasks:
        if parsed >= limit or time.monotonic() >= stop:
            deferred += 1
            row['detail_status'] = 'budget_deferred'
            continue
        parsed += 1
        row['xml_attempts'] += 1
        try:
            time.sleep(.25)
            row['people'], row['transactions'] = form4(fetch_xml(row['document_url'],agent), row)
            row['detail_status'] = 'parsed'
        except (ValueError, ET.ParseError, OSError) as exc:
            row['detail_status'] = 'unavailable'
            if isinstance(exc, HTTPError) and exc.code in (403, 429):
                limit = 0
    return {'status':'partial' if errors or deferred or any(r['detail_status']=='unavailable' for r in rows) else 'ok',
            'filings':rows,'failed_symbols':errors,'deferred_xml':deferred,
            'note':'Bounded current-watchlist SEC research; Form 4 transaction date is not disclosure time.'}

AWARD_NAMES={'AAPL':'Apple Inc','MSFT':'Microsoft Corporation','AMZN':'Amazon.com Inc',
    'GOOGL':'Alphabet Inc','NVDA':'NVIDIA Corporation','JPM':'JPMorgan Chase & Co',
    'WMT':'Walmart Inc','XOM':'Exxon Mobil Corporation'}

def normalized_name(value):
    return re.sub(r'[^a-z0-9]','',str(value or '').lower())

def government_awards(now):
    """Public contracts and grants, not a measurement of recent cash transfers."""
    endpoint='https://api.usaspending.gov/api/v2/search/spending_by_award/'
    fields=['Award ID','Recipient Name','Recipient UEI','Awarding Agency','Award Amount','Total Outlays',
            'Start Date','Last Modified Date','generated_internal_id']
    rows=[]; truncated=False; errors=[]
    names={normalized_name(v):k for k,v in AWARD_NAMES.items()}
    for codes in (['A','B','C','D'],['02','03','04','05']):
        for page in range(1,3):
            body={'filters':{'award_type_codes':codes,'recipient_search_text':list(AWARD_NAMES.values()),
                'time_period':[{'start_date':(now.date()-timedelta(days=90)).isoformat(),'end_date':now.date().isoformat()}]},
                'fields':fields,'page':page,'limit':100,'sort':'Award Amount','order':'desc'}
            req=Request(endpoint,data=json.dumps(body).encode(),headers={'Content-Type':'application/json','Accept':'application/json',
                'User-Agent':'Financial-Advisor research'},method='POST')
            raw=None
            for attempt in range(3):
                try:
                    with urlopen(req,timeout=20) as res: raw=json.load(res)
                    break
                except HTTPError as exc:
                    if exc.code not in (429,500,502,503,504) or attempt==2: break
                    retry=exc.headers.get('Retry-After','')
                    time.sleep(min(30,int(retry)) if retry.isdigit() else 2**attempt)
                except (URLError,TimeoutError,OSError,ValueError):
                    if attempt==2: break
                    time.sleep(2**attempt)
            if raw is None:
                errors.append(codes[0]); break
            for x in raw.get('results',[]):
                symbol=names.get(normalized_name(x.get('Recipient Name')))
                key=x.get('generated_internal_id')
                if not symbol or not key: continue
                rows.append({'id':key,'symbol_candidate':symbol,'recipient':x.get('Recipient Name'),'uei':x.get('Recipient UEI'),
                    'agency':x.get('Awarding Agency'),'award_amount_usd':x.get('Award Amount'),
                    'total_outlays_usd':x.get('Total Outlays'),'start_date':x.get('Start Date'),
                    'last_modified_date':x.get('Last Modified Date'),'source_url':'https://www.usaspending.gov/award/'+key,
                    'identity_status':'legal_name_match_requires_uei_verification',
                    'kind':'contract' if codes[0]=='A' else 'grant'})
            if not raw.get('page_metadata',{}).get('hasNext'): break
            if page==2: truncated=True
    return {'status':'partial' if errors or truncated else 'ok','awards':rows,'truncated':truncated,'failed_categories':errors,
        'note':'Award totals and cumulative outlays are different; changes are not new cash transfers. Name matches are candidates, not verified subsidiaries.'}

def graph(filings):
    people={}; edges={}; flows=[]
    for row in filings:
        for person in row.get('people',[]):
            key=person['id']; people[key]={'id':key,'name':person['name']}
            for role in person['roles']:
                edge=(key,row['symbol'],role)
                edges[edge]={'person':key,'symbol':row['symbol'],'role':role,'source_url':row['source_url'],
                             'published_at':row['published_at']}
        for tx in row.get('transactions',[]):
            flows.append({**tx,'filing_id':row['id'],'symbol':row['symbol'],
                          'people':[p['id'] for p in row.get('people',[])],
                          'published_at':row['published_at'],'source_url':row['source_url'],
                          'amendment':row['amendment']})
    return {'people':list(people.values()),'relationships':list(edges.values()),'capital_events':flows,
            'note':'Joint reporting does not establish individual allocation. Amendments not summed; no inferred family links.'}

def impact_observations(filings,history):
    """Strictly after first observation; close-to-close excess, not causal attribution."""
    bench=history.get('SPY',[])
    bm={r['date']:r['c'] for r in bench}
    days=sorted(bm)
    results=[]
    for f in filings:
        sym=f['symbol']
        bars={r['date']:r['c'] for r in history.get(sym,[])}
        # A filing known intraday may be actionable earlier; conservative next-session baseline.
        # Require a full session following observation, so no retroactive profits.
        try:
            cutoff=max(utc(f['published_at']),utc(f['first_seen_at'])).date().isoformat()
        except (ValueError,KeyError,TypeError): continue
        candidates=[i for i,d in enumerate(days) if d>cutoff and d in bars]
        if not candidates: continue
        i=candidates[0]; start=days[i]
        for n in HORIZONS:
            if i+n>=len(days): continue
            end=days[i+n]
            if end not in bars or min(bars[start],bm[start],bars[end],bm[end])<=0: continue
            raw=bars[end]/bars[start]-1; ref=bm[end]/bm[start]-1
            results.append({'filing_id':f['id'],'symbol':sym,'sessions':n,'baseline':start,'end':end,
                            'asset_return':raw,'benchmark_return':ref,'excess_return':raw-ref})
    return results

def enrich(output,snapshot,now,history=None):
    path=output/'market_intelligence.json'
    ledger=json.loads(path.read_text()) if path.exists() else {'schema':1,'filings':{}}
    if ledger.get('schema')!=1: raise ValueError('Unknown intelligence schema')
    known_parsed={k for k,v in ledger['filings'].items() if v.get('detail_status')=='parsed'}
    retry_xml=any(r.get('detail_status') in ('budget_deferred','unavailable') for r in ledger['filings'].values())
    source=context.cached('public-filings',lambda t:collect(t,known_parsed=known_parsed,cache=output/'cache',previous=ledger['filings']),now,output/'cache',900 if retry_xml else 21600)
    snapshot['public_filings']=source
    government=context.cached('government-awards',government_awards,now,output/'cache',86400)
    snapshot['government_awards']=government
    for row in source.get('data',{}).get('filings',[]):
        key=row['id']+':'+row['symbol']
        old=ledger['filings'].get(key)
        if old and old.get('detail_status')=='parsed': continue
        ledger['filings'][key]={**row,'first_seen_at':old['first_seen_at'] if old else now.isoformat(),
            'detail_seen_at':now.isoformat() if row.get('detail_status')=='parsed' else None}
    awards=ledger.setdefault('government_awards',{})
    for row in government.get('data',{}).get('awards',[]):
        version=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
        awards.setdefault(version,{**row,'first_seen_at':now.isoformat()})
    if history is not None:
        observed=ledger.setdefault('impact',{})
        for row in impact_observations(list(ledger['filings'].values()),history):
            key=f"{row['filing_id']}:{row['symbol']}:{row['sessions']}"
            observed.setdefault(key,row)
    network=graph(list(ledger['filings'].values()))
    snapshot['market_intelligence']={'status':source['status'],'collected_at':source['collected_at'],
        'filing_count':len(ledger['filings']),**network,'impact_observations':list(ledger.get('impact',{}).values()),'government_award_observations':list(awards.values()),'trade_eligible':False}
    snapshot['market_intelligence']['analytics']=influence_analysis.analyze(
        list(ledger['filings'].values()),network,list(ledger.get('impact',{}).values()),
        snapshot.get('news',{}).get('data',{}).get('articles',[]),now)
    settled = len(ledger.get('institutional_reports',{})) >= 2*len(institutional.MANAGERS)
    holdings=context.cached('institutional-holdings',
        lambda t: institutional.collect(t,ledger.get('institutional_reports')),now,output/'cache',21600 if settled else 900)
    policy=context.cached('federal-reserve-publications',institutional.federal_reserve,now,output/'cache',21600)
    snapshot['institutional_holdings']=holdings
    snapshot['official_policy']=policy
    calendar=context.cached('economic-calendar',institutional.economic_calendar,now,output/'cache',86400)
    snapshot['economic_calendar']=calendar
    reports=ledger.setdefault('institutional_reports',{})
    for row in holdings.get('data',{}).get('reports',[]):
        key=row['manager_cik']+':'+row['accession']
        if key not in reports: reports[key]={**row,'first_seen_at':now.isoformat()}
        elif row.get('amendment_present'): reports[key]['amendment_present']=True
    official=ledger.setdefault('official_policy',{})
    for row in policy.get('data',{}).get('events',[]):
        official.setdefault(row['source_url'],{**row,'first_seen_at':now.isoformat()})
    # Only the latest report for each manager and period is used, with amendments flagged.
    latest={}
    for row in reports.values():
        key=(row['manager_cik'],row['period'])
        if key not in latest or row['published_at']>latest[key]['published_at']: latest[key]=row
    changes=institutional.changes(list(latest.values()))
    link_source=context.cached('official-corporate-links',lambda t:corporate_links.collect(t,list(ledger['filings'].values()),cache=output/'cache'),now,output/'cache',21600)
    snapshot['official_corporate_links']=link_source
    links=ledger.setdefault('corporate_link_candidates',{})
    for row in link_source.get('data',{}).get('links',[]):
        key=row['filing_id']+':'+row['from_symbol']+':'+row['to_symbol']
        links.setdefault(key,{**row,'first_seen_at':now.isoformat()})
    reviewed=intelligence_experiments.evidence(output,now)
    intel=snapshot['market_intelligence']
    intel.update(institutional_changes=changes,official_publications=list(official.values()),
        reviewed_evidence=reviewed,scheduled_economic_events=calendar.get('data',{}).get('events',[]),
        material_company_events=[{'symbol':r['symbol'],'published_at':r['published_at'],'items':r.get('items',[]),'source_url':r['source_url'],'status':'official_filing_metadata'} for r in ledger['filings'].values() if r.get('form') in ('8-K','8-K/A')],
        words_vs_actions=intelligence_experiments.compare_words(reviewed,network['capital_events']),
        opportunity_candidates=intelligence_experiments.discover(network,changes,reviewed,set(context.STOCKS)),
        event_experiment=intelligence_experiments.advance(ledger,history,now))
    intel['corporate_link_candidates']=list(links.values())
    intel['opportunity_candidates'].extend({'symbol':r['to_symbol'],'origin':r['from_symbol'],'source_url':r['source_url'],'status':r['status']} for r in list(links.values())[-100:] if r['to_symbol'] not in context.STOCKS)
    context.atomic_json(path,ledger)
    return snapshot
