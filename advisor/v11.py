"""Public legal-event research. Never a trading signal or a finding of liability."""
import hashlib,json,re,math
from datetime import datetime,date,timedelta,timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit,urljoin
from xml.etree import ElementTree as ET
from collections import defaultdict

HORIZONS=(1,5,21,63)
COMPANIES={'AAPL':('Apple Inc','Apple Incorporated'),'MSFT':('Microsoft Corporation','Microsoft Corp','Microsoft'),
 'AMZN':('Amazon.com','Amazon Web Services'),'GOOGL':('Alphabet Inc','Google LLC','Google Inc','Google'),
 'NVDA':('NVIDIA',),'JPM':('JPMorgan Chase','JP Morgan Chase','JPMorgan Securities'),
 'WMT':('Walmart','Wal-Mart Stores'),'XOM':('ExxonMobil','Exxon Mobil')}
SECTORS={'AAPL':'XLK','MSFT':'XLK','NVDA':'XLK','JPM':'XLF','WMT':'XLP','XOM':'XLE'}
HOSTS={'ftc':'www.ftc.gov','doj':'www.justice.gov','sec':'www.sec.gov',
 'federal_register':'www.federalregister.gov','fda':'api.fda.gov','courtlistener':'www.courtlistener.com','sec_data':'data.sec.gov'}
TOPICS={'antitrust':r'antitrust|anticompetitive|anti-competitive|monopoli[sz]',
 'merger':r'\bmerger\b|acquisition','patent':r'\bpatent\b|intellectual property|section 337',
 'bankruptcy':r'bankruptcy|chapter 11|liquidation','class_action':r'class.action',
 'trade':r'\btariff|import restriction|antidumping|countervailing|export control|sanctions',
 'fraud':r'\bfraud\b|false claims|misrepresentation','recall':r'\brecall',
 'environment':r'clean air act|clean water act|emissions|environmental',
 'enforcement':r'enforcement|penalty|lawsuit|complaint|charges',
 'regulation':r'proposed rule|final rule|regulation|legislation',
 'credit_debt':r'credit rating|debt covenant|debt restructuring',
 'earnings':r'earnings guidance|financial results|revenue guidance',
 'contract':r'government contract|contract award'}
MECHANISMS={'antitrust':'competition restrictions or remedies','merger':'transaction timing and consideration',
 'patent':'licensing, damages or product restrictions','bankruptcy':'creditor and counterparty exposure',
 'trade':'import/export costs and market access','fraud':'potential liability and financing costs',
 'recall':'inventory and remediation costs','environment':'compliance and remediation costs',
 'class_action':'potential claims and defense costs'}

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def stamp(s):
    if not isinstance(s,str): raise ValueError('Timestamp required')
    try: x=datetime.fromisoformat(s.replace('Z','+00:00'))
    except ValueError: x=parsedate_to_datetime(s)
    if x.tzinfo is None: raise ValueError('Timezone required')
    return x.astimezone(timezone.utc)

class Text(HTMLParser):
    def __init__(self): super().__init__(); self.parts=[]; self.skip=0
    def handle_starttag(self,t,a):
        if t in ('script','style'):self.skip+=1
    def handle_endtag(self,t):
        if t in ('script','style'):self.skip=max(0,self.skip-1)
    def handle_data(self,s):
        if not self.skip:self.parts.append(s)
def plain(s,limit=500):
    p=Text();p.feed(str(s or '')[:20000]);return ' '.join(' '.join(p.parts).split())[:limit]
def norm(s):return ' '.join(re.findall(r'[a-z0-9]+',s.lower()))
def matching_aliases(text):
    n=norm(text).split()
    key=tuple(sorted((s,tuple(aliases)) for s,aliases in COMPANIES.items()))
    if getattr(matches,'index',None) is None or getattr(matches,'key',None)!=key:
        index=defaultdict(list)
        for s,aliases in COMPANIES.items():
            for alias in aliases:
                words=tuple(norm(alias).split())
                if words:index[words[0]].append((words,s))
        matches.index=index;matches.key=key;matches.size=len(COMPANIES)
    found=defaultdict(set)
    for i,w in enumerate(n):
        for a,s in matches.index.get(w,()):
            if tuple(n[i:i+len(a)])==a:found[s].add(' '.join(a))
    return {s:sorted(a) for s,a in sorted(found.items())}
def matches(text):return sorted(matching_aliases(text))
def safe_url(source,url):
    u=urlsplit(url)
    if u.scheme!='https' or u.hostname!=HOSTS[source] or u.username or u.password or u.port not in (None,443):
        raise ValueError('Invalid source host')
    return url
def stage(title):
    for p,s in [(r'appeal|certiorari','appeal_reported'),(r'preliminary injunction|temporary restraining','interim_order_reported'),
      (r'settl|consent decree','settlement_reported'),(r'complaint|charges|sues|files suit|alleges','allegation_reported'),
      (r'court (rules|orders)|judgment|verdict|ruling','decision_reported'),(r'investigat|subpoena','investigation_reported')]:
        if re.search(p,title,re.I):return s
    return 'announcement_unclassified'
def event(source,key,url,title,now,published=None,day=None,detail='',explicit=None,case_id=None,upcoming=None):
    if not key:raise ValueError('No source identity')
    title=plain(title);detail=plain(detail,1000)
    if not title:raise ValueError('Empty title')
    if published:
        published=stamp(published).isoformat()
        if stamp(published)>now:raise ValueError('Future publication')
    if day:
        day=date.fromisoformat(day).isoformat()
        if day>now.date().isoformat():raise ValueError('Future publication date')
    title_aliases=matching_aliases(title)
    all_aliases=matching_aliases(title+' '+detail)
    syms=sorted(all_aliases)
    tags=sorted(k for k,p in TOPICS.items() if re.search(p,title+' '+detail,re.I))
    if not syms and not (source=='federal_register' and set(tags)&{'trade','environment','patent','antitrust','regulation'}):return None
    # Store only short public titles and source links; no full text or unrelated personal cases.
    row=dict(source=source,source_id=str(key),source_url=safe_url(source,url),title=title,
        published_at=published,published_date=day,stage=explicit or stage(title),topics=tags,
        direct_candidates=syms,case_id=str(case_id) if case_id else None,
        match_evidence={s:{'title_aliases':title_aliases.get(s,[]),'matched_aliases':all_aliases[s]} for s in syms},
        upcoming_date=date.fromisoformat(upcoming).isoformat() if upcoming else None,
        evidence_status='official_metadata_entity_match_unreviewed',liability_established=False,promotion_authorized=False)
    row['id']=digest([source,str(key)]);row['revision']=digest(row);row['first_seen_at']=now.isoformat()
    return row
def rss(source,raw,now):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe XML')
    root=ET.fromstring(raw)
    if root.tag.split('}')[-1] not in ('rss','feed','RDF'):raise ValueError('Not a feed')
    items=[x for x in root.iter() if x.tag.split('}')[-1] in ('item','entry')]
    def field(n,*names):
        for name in names:
            for x in n:
                if x.tag.split('}')[-1]!=name:continue
                if name=='link' and x.attrib.get('rel','alternate')!='alternate':continue
                value=(x.text or '').strip() or x.attrib.get('href')
                if value:return value
        return None
    out=[];invalid=0
    for n in items[:100]:
        try:
            target=field(n,'link')
            if not target:raise ValueError('Missing feed link')
            link=urljoin('https://'+HOSTS[source],target)
            published=field(n,'pubDate','published','updated','date')
            # Date-only RSS/Atom metadata is not a timezone-aware timestamp.
            day=published if published and re.fullmatch(r'\d{4}-\d{2}-\d{2}',published) else None
            r=event(source,field(n,'guid','id') or link,link,field(n,'title'),now,
                published=None if day else published,day=day,detail=field(n,'description','summary') or '')
            if r:out.append(r)
        except (ValueError,TypeError,OverflowError):invalid+=1
    return out,len(items),invalid
def federal(raw,now):
    out=[];invalid=0
    for n in raw['results']:
        kind={'Rule':'final_rule','Proposed Rule':'proposed_rule','Notice':'notice'}.get(n.get('type'))
        if not kind:continue
        try:
            r=event('federal_register',n['document_number'],n['html_url'],n['title'],now,day=n['publication_date'],
                detail=n.get('abstract') or '',explicit=kind,upcoming=n.get('effective_on') or n.get('comments_close_on'))
            if r:out.append(r)
        except (ValueError,TypeError,KeyError):invalid+=1
    return out,len(raw['results']),invalid
def recalls(raw,now,kind):
    from urllib.parse import urlencode
    out=[];invalid=0
    for n in raw['results']:
        try:
            day=datetime.strptime(n['report_date'],'%Y%m%d').date().isoformat()
            key=n['recall_number'];url='https://api.fda.gov/'+kind+'/enforcement.json?'+urlencode({'search':'recall_number:"'+key+'"'})
            r=event('fda',kind+':'+key,url,plain(n['recalling_firm'])+' — recall report',now,day=day,
                detail=n.get('reason_for_recall') or '',explicit='recall_report')
            if r:out.append(r)
        except (ValueError,TypeError,KeyError):invalid+=1
    return out,len(raw['results']),invalid
def court(raw,now):
    """RECAP v4 docket and nested document metadata; isolate malformed children."""
    out=[];invalid=0
    for n in raw['results']:
        try:
            name=n.get('caseName') or n.get('case_name') or n.get('case_name_full')
            link=n.get('docket_absolute_url') or n.get('absolute_url')
            docket=n.get('docket_id') or n.get('docketId')
            if not link and docket and str(docket).isdigit():
                link='/docket/'+str(docket)+'/'
            if not name or not link:raise ValueError('Missing docket metadata')
            url=safe_url('courtlistener',urljoin('https://www.courtlistener.com',link))
            # Do not mistake an opinion or document URL for a docket.
            if not re.match(r'^/docket/\d+(?:/[^/]+)?/?$',urlsplit(url).path):
                raise ValueError('Invalid docket URL')
            docket=docket or re.match(r'^/docket/(\d+)',urlsplit(url).path).group(1)
            day=n.get('dateFiled') or n.get('date_filed')
            r=event('courtlistener','docket:'+str(docket),url,name,now,
                day=day,explicit='docket_discovery',case_id=docket)
            if r:out.append(r)
        except (ValueError,TypeError,KeyError,AttributeError):invalid+=1;continue
        documents=n.get('recap_documents') or []
        if not isinstance(documents,list):invalid+=1;continue
        for doc in documents[:3]:
            try:
                ident=doc.get('id') or doc.get('recap_document_id')
                day=doc.get('entry_date_filed') or doc.get('date_filed')
                desc=doc.get('description') or doc.get('short_description')
                if not ident or not day or not desc:continue
                target=doc.get('absolute_url') or url
                r=event('courtlistener','document:'+str(ident),urljoin('https://www.courtlistener.com',target),
                    name+' — '+plain(desc),now,day=day,explicit='docket_update',case_id=docket)
                if r:out.append(r)
            except (ValueError,TypeError,KeyError,AttributeError):invalid+=1
    return out,len(raw['results']),invalid
def reviewed_edges(snapshot,asof):
    out=[]
    for r in snapshot.get('relationships',[])[:500]:
        try:
            a,b=r['from_symbol'],r['to_symbol'];u=urlsplit(r['source_url'])
            if r.get('reviewed') is not True or not r.get('evidence') or stamp(r['published_at'])>asof or u.scheme!='https' or not u.hostname:continue
            if not all(re.fullmatch('[A-Z][A-Z0-9.-]{0,9}',s) for s in (a,b)) or a==b:continue
            if r['kind'] not in ('supplier','customer','subsidiary','joint_venture','business_partner','competitor'):continue
            out.append({k:r[k] for k in ('from_symbol','to_symbol','kind','source_url','published_at')})
        except (KeyError,ValueError,TypeError):continue
    return out
def context_rows(snapshot,asof):
    # Existing official V4 metadata only, not personal location, private information or guessed motives.
    out=[]
    intel=snapshot.get('market_intelligence',snapshot)
    for name in ('filings','transactions','government_awards','institutional_changes','links'):
        rr=intel.get(name,[])
        if not isinstance(rr,list):continue
        for r in rr[:500]:
            try:
                u=urlsplit(r['source_url']);p=stamp(r['published_at']);s=r.get('symbol') or r.get('from_symbol')
                if not s or p>asof or u.scheme!='https' or u.hostname not in ('www.sec.gov','data.sec.gov','www.usaspending.gov','api.usaspending.gov'):continue
                out.append(dict(symbol=s,kind=name,published_at=p.isoformat(),source_url=r['source_url']))
            except (KeyError,ValueError,TypeError):continue
    return out
def assess(row,edges=(),context=()):
    direct=row['direct_candidates'];indirect=[];cutoff=stamp(row['first_seen_at'])
    for s in direct:
        if s in SECTORS:indirect.append(dict(symbol=SECTORS[s],via=s,kind='sector_proxy_not_verified_etf_holding'))
        for edge in edges:
            if stamp(edge['published_at'])>cutoff:continue
            if s in (edge['from_symbol'],edge['to_symbol']):
                other=edge['to_symbol'] if edge['from_symbol']==s else edge['from_symbol']
                if other not in direct:indirect.append(dict(symbol=other,via=s,kind=edge['kind'],source_url=edge['source_url']))
    materiality=min(100,20+15*len(row['topics'])+20*bool(direct))
    urgency=65 if row['stage'] in ('interim_order_reported','recall_report','final_rule','decision_reported') else 35
    return dict(event_id=row['id'],revision=row['revision'],direct_candidates=direct,indirect_candidates=indirect[:50],
        research_priority=round(.65*materiality+.35*urgency),materiality_proxy=materiality,urgency_proxy=urgency,
        evidence_confidence='unreviewed',risk=None,opportunity=None,
        channels=[dict(topic=t,possible_mechanism=MECHANISMS.get(t,'financial exposure requires review')) for t in row['topics']],
        related_context=[r for r in context if r['symbol'] in direct and stamp(r['published_at'])<=cutoff][:20],
        promotion_authorized=False)
def study_index(history):
    by_symbol={s:{x['date']:x['c'] for x in bars} for s,bars in history.items()}
    bm=by_symbol.get('SPY',{})
    return sorted(bm),bm,by_symbol
def study(row,history,index=None):
    """First-seen-time baseline, full later sessions; descriptive, never causal."""
    from zoneinfo import ZoneInfo
    cutoff=stamp(row['first_seen_at']).astimezone(ZoneInfo('America/New_York')).date().isoformat()
    if index is None:
        days,bm,by_symbol=study_index(history)
    else:
        days,bm,by_symbol=index
    start=next((i for i,x in enumerate(days) if x>cutoff),len(days));out={}
    for s in row['direct_candidates']:
        vals=by_symbol.get(s,{});result={}
        for n in HORIZONS:
            if start+n>=len(days):result[str(n)]={'status':'pending'};continue
            a,b=days[start],days[start+n]
            if any(x not in vals or not math.isfinite(vals[x]) or vals[x]<=0 or not math.isfinite(bm[x]) or bm[x]<=0 for x in days[start:start+n+1]):
                result[str(n)]={'status':'missing_or_invalid_prices'};continue
            sr=vals[b]/vals[a]-1;br=bm[b]/bm[a]-1
            result[str(n)]=dict(status='descriptive_only',baseline=a,end=b,return_=sr,benchmark=br,excess=sr-br)
        out[s]=result
    return out
def summarize(rows,now):
    by=defaultdict(list);cases=defaultdict(list)
    for row in rows:
        if row.get('case_id'):cases[(row['source'],row['case_id'])].append(row)
        if stamp(row['first_seen_at'])>=now-timedelta(days=30):
            for s in row['direct_candidates']:by[s].append(row)
    return {'combined':[dict(symbol=s,event_ids=sorted({r['id'] for r in rr}),source_families=sorted({r['source'] for r in rr}),
        status='cooccurrence_not_independent_confirmation') for s,rr in sorted(by.items())],
        'cases':[dict(source=k[0],case_id=k[1],events=[dict(id=r['id'],revision=r['revision'],stage=r['stage'],first_seen_at=r['first_seen_at']) for r in sorted(rr,key=lambda x:x['first_seen_at'])],
        status='observed_updates_not_complete_docket') for k,rr in sorted(cases.items())]}
