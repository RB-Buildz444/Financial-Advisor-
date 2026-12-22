"""Bounded discovery of candidate corporate connections in official SEC 8-K text."""
from html.parser import HTMLParser
from urllib.request import Request,urlopen
from urllib.parse import urlsplit
from collections import defaultdict
import os,re,time
from . import context

class Text(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts=[]; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','ix:hidden'): self.skip+=1
        if tag in ('p','div','br','tr'): self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style','ix:hidden'): self.skip=max(0,self.skip-1)
        if tag in ('p','div','tr'): self.parts.append('\n')
    def handle_data(self,data):
        if not self.skip: self.parts.append(data)

def norm(s):
    return ' '.join(re.findall(r'[a-z0-9]+',s.lower()))

def candidates(text,issuer,mapping):
    names=defaultdict(list)
    for row in mapping.values():
        ticker=row.get('ticker'); label=row.get('title')
        if not ticker or ticker==issuer or not label: continue
        n=norm(label)
        if len(n)<12 or len(n.split())<2: continue
        names[n.split()[0]].append((n,ticker,label))
    results={}
    for para in text.splitlines():
        if not 30<=len(para)<=6000: continue
        normalized=norm(para); tokens=set(normalized.split())
        if not re.search(r'\b(supply|supplier|customer|acquisition|acquire|acquired|agreement|joint venture|partnership|subsidiary)\b',normalized): continue
        for word in tokens.intersection(names):
            for name,ticker,label in names[word]:
                if ' '+name+' ' not in ' '+normalized+' ': continue
                results.setdefault(ticker,{'from_symbol':issuer,'to_symbol':ticker,'legal_name':label,
                    'status':'official_document_name_and_relationship_term_cooccurrence_requires_review'})
                if len(results)>=20: return list(results.values())
    return list(results.values())

def collect(now,filings,cache=None,mapping=None):
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured','links':[]}
    mapping=mapping if mapping is not None else context.sec_tickers(now,cache=cache,agent=agent)
    rows=[]; failures=[]
    selected=sorted([r for r in filings if r.get('form')=='8-K' and set(r.get('items',[]))&{'1.01','2.01','8.01'}],key=lambda r:r['published_at'],reverse=True)[:6]
    for f in selected:
        url=f['document_url']; u=urlsplit(url)
        if u.scheme!='https' or u.hostname!='www.sec.gov' or not u.path.startswith('/Archives/edgar/data/'): continue
        try:
            time.sleep(.25)
            with urlopen(Request(url,headers={'User-Agent':agent}),timeout=15) as response: raw=response.read(2_000_001)
            if len(raw)>2_000_000: raise ValueError('Document budget exceeded')
            parser=Text(); parser.feed(raw.decode('utf8','replace'))
            for r in candidates(' '.join(parser.parts).replace(' \n ','\n'),f['symbol'],mapping):
                rows.append({**r,'source_url':url,'filing_id':f['id'],'published_at':f['published_at']})
        except (OSError,ValueError): failures.append(f['id'])
    return {'status':'partial' if failures else 'ok','links':rows,'failed':failures,'documents_selected':len(selected)}
