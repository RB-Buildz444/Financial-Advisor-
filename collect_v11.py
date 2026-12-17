"""Bounded source requests, durable public-only journal, no portfolio writes."""
import argparse,json,os,time
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.request import Request,HTTPRedirectHandler,build_opener
from urllib.error import HTTPError
from urllib.parse import urlencode
from advisor import v11,v8,v9
from validation_v10 import Archive as BaseArchive

FEEDS={'ftc':'https://www.ftc.gov/feeds/press-release.xml',
 'doj':'https://www.justice.gov/news/rss?field_component=376&require_all=0&search_api_language=en&show_public_archived=0&type%5B1%5D=press_release',
 'sec':'https://www.sec.gov/rss/litigation/litreleases.htm'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):return None
class Fetch:
    def __init__(self,budget=24):self.remaining=budget;self.requests=0
    def get(self,url,source,headers=None):
        v11.safe_url(source,url)
        for attempt in range(2):
            if self.remaining<=0:raise RuntimeError('request budget exhausted')
            self.remaining-=1;self.requests+=1
            try:
                agent=os.environ.get('SEC_USER_AGENT') if source=='sec' else 'FinancialAdvisorResearch/11'
                req=Request(url,headers={'User-Agent':agent or 'FinancialAdvisorResearch/11','Accept':'application/json, application/rss+xml, application/xml, text/xml',**(headers or {})})
                with build_opener(NoRedirect()).open(req,timeout=8) as resp:
                    raw=resp.read(2_000_001)
                    if len(raw)>2_000_000:raise ValueError('response size limit')
                    return raw
            except HTTPError as exc:
                if exc.code not in (429,500,502,503,504) or attempt:raise
                retry=exc.headers.get('Retry-After','')
                if retry.isdigit() and int(retry)>10:raise
                time.sleep(int(retry) if retry.isdigit() else 2)
            except OSError:
                if attempt:raise
                time.sleep(1)
    def json(self,url,source,headers=None):return json.loads(self.get(url,source,headers))
def collect(now,f):
    rows=[];health={}
    def run(name,fn):
        try:
            rr,n,bad=fn();rows.extend(rr)
            health[name]=dict(status='partial_parse' if bad else 'ok_bounded' if n else 'empty_response',received=n,retained=len(rr),invalid=bad)
        except Exception as e:health[name]=dict(status='unavailable',error_type=type(e).__name__,http_status=getattr(e,'code',None))
    for s,u in FEEDS.items():
        if s=='sec' and not os.environ.get('SEC_USER_AGENT'):
            health[s]={'status':'not_configured','reason':'SEC_USER_AGENT required'};continue
        run(s,lambda s=s,u=u:v11.rss(s,f.get(u,s),now))
    fr='https://www.federalregister.gov/api/v1/documents.json?'+urlencode({'per_page':100,'order':'newest','conditions[publication_date][gte]':(now.date()-timedelta(days=7)).isoformat()})
    run('federal_register',lambda:v11.federal(f.json(fr,'federal_register'),now))
    for kind in ('food','drug','device'):
        u='https://api.fda.gov/'+kind+'/enforcement.json?'+urlencode({'search':'report_date:['+(now.date()-timedelta(days=21)).strftime('%Y%m%d')+' TO '+now.date().strftime('%Y%m%d')+']','limit':100,'sort':'report_date:desc'})
        run('fda_'+kind,lambda u=u,k=kind:v11.recalls(f.json(u,'fda'),now,k))
    token=os.environ.get('COURTLISTENER_API_TOKEN')
    if token:
        symbols=sorted(v11.COMPANIES)
        for i in range(2):
            s=symbols[(now.weekday()*2+i)%len(symbols)]
            u='https://www.courtlistener.com/api/rest/v4/search/?'+urlencode({'q':'"'+v11.COMPANIES[s][0]+'"','type':'r','order_by':'dateFiled desc'})
            run('courtlistener_'+s,lambda u=u:v11.court(f.json(u,'courtlistener',{'Authorization':'Token '+token}),now))
    else:health['courtlistener']={'status':'not_configured','reason':'COURTLISTENER_API_TOKEN required by this adapter'}
    return rows,health
class Archive(BaseArchive):
    def __init__(self,key):
        super().__init__({'module':'v11','key':key,'schema':1})
        self.path='research-v11/'+key+'/checkpoint.json'
def identity(key):return {'module':'v11','key':key,'schema':1}
def load(key,remote,folder):
    path=folder/(key+'.json');archive=Archive(key) if remote else None
    if archive:v9.recover(path,archive)
    doc=json.loads(path.read_text()) if path.exists() else dict(version=v8.VERSION,identity=identity(key),rows={},checksum=v8.digest({}))
    v9.checked(doc)
    if doc['identity']!=identity(key):raise ValueError('Wrong archive identity')
    return doc,archive,path
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,required=True);p.add_argument('--remote',action='store_true')
    p.add_argument('--context',type=Path);p.add_argument('--relationships',type=Path);p.add_argument('--history',type=Path)
    a=p.parse_args()
    if a.remote and os.environ.get('GITHUB_REPOSITORY')!='RB-Buildz444/Financial-Advisor-':raise ValueError('Public repository only')
    now=datetime.now(timezone.utc);month=now.strftime('%Y-%m');folder=a.output.parent
    doc,archive,path=load(month,a.remote,folder)
    allrows=dict(doc['rows']);cursor=now.replace(day=1)
    for _ in range(3):
        cursor=(cursor-timedelta(days=1)).replace(day=1)
        old,_,_=load(cursor.strftime('%Y-%m'),a.remote,folder)
        for k,r in old['rows'].items():allrows.setdefault(k,r)
    f=Fetch();fresh,health=collect(now,f);new=0
    for row in fresh:
        key=row['revision']
        if key not in allrows:doc['rows'][key]=row;allrows[key]=row;new+=1
    doc['checksum']=v8.digest(doc['rows'])
    if archive:archive.put(doc)
    v8.atomic_json(path,doc)
    rows=list(allrows.values());latest={}
    for row in sorted(rows,key=lambda x:x['first_seen_at']):latest[row['id']]=row
    edges=v11.reviewed_edges(json.loads(a.relationships.read_text()),now) if a.relationships else []
    ctx=v11.context_rows(json.loads(a.context.read_text()),now) if a.context else []
    history=json.loads(a.history.read_text()) if a.history else {}
    report=dict(version=11,collected_at=now.isoformat(),sources=health,requests=f.requests,new_or_updated=new,
      events=list(latest.values()),revisions=len(rows),assessments=sorted([v11.assess(r,edges,ctx) for r in latest.values()],key=lambda r:(-r['research_priority'],r['event_id'])),
      **v11.summarize(rows,now),
      calendar=[dict(event_id=r['id'],date=r['upcoming_date'],status='source_reported_verify_before_use') for r in latest.values() if r['upcoming_date'] and r['upcoming_date']>=now.date().isoformat()],
      event_studies={r['revision']:v11.study(r,history) for r in rows},
      market_history_status='supplied_unverified' if a.history else 'not_configured',
      relationships_status='reviewed_input' if a.relationships else 'not_configured',
      corporate_context_status='supplied' if a.context else 'not_configured',
      promotion_authorized=False,limitations=['bounded coverage, not complete dockets','research priority not a prediction','no calibrated impact scores','no automatic portfolio action'])
    v8.atomic_json(a.output,report)
    # Persist per-run health, without rewriting the first-seen event journal.
    if a.remote:
        key='health/'+os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
        payload={'health':{k:report[k] for k in ('collected_at','sources','requests','new_or_updated','market_history_status')}}
        Archive(key).put(dict(version=v8.VERSION,identity=identity(key),rows=payload,checksum=v8.digest(payload)))
    print('V11 result',json.dumps(dict(events=len(latest),new=new,revisions=len(rows),requests=f.requests,sources=health)),flush=True)
if __name__=='__main__':main()
