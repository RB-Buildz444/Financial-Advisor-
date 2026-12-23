"""Bounded source requests, durable public-only journal, no portfolio writes."""
import argparse,json,os,time
from pathlib import Path
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from urllib.request import Request,HTTPRedirectHandler,build_opener
from urllib.error import HTTPError
from urllib.parse import urlencode
from advisor import v11,v8,v9,v11_expand as expand,v11_quality as quality
from validation_v10 import Archive as BaseArchive

FEEDS={'ftc':'https://www.ftc.gov/feeds/press-release.xml',
 'doj':'https://www.justice.gov/news/rss?field_component=376&require_all=0&search_api_language=en&show_public_archived=0&type%5B1%5D=press_release',
 'sec':'https://www.sec.gov/enforcement-litigation/litigation-releases/rss'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):return None
class DeferredSource(RuntimeError):
    def __init__(self,reason,retry_at=None):
        super().__init__(reason);self.reason=reason;self.retry_at=retry_at

def provider(source):
    return 'sec' if source in ('sec','sec_data') else source

class Fetch:
    # Limits count attempts, not merely successful responses; SEC hostnames share a budget.
    LIMITS={'ftc':2,'doj':2,'sec':6,'federal_register':10,'fda':5,'courtlistener':5}
    def __init__(self,budget=32,now=None,previous_health=()):
        self.remaining=budget;self.requests=0;self.memo={};self.cache_hits=0
        self.now=now or datetime.now(timezone.utc);self.provider_requests={};self.cooldowns={}
        self._opener_pair=(None,None)
        self.started=time.monotonic()
        for run in previous_health:
            for name,h in run.get('sources',{}).items():
                if name.startswith('courtlistener') or name in ('supreme_court','historical_court'):
                    until=h.get('retry_at')
                    if until:
                        try:
                            stamp=v11.stamp(until)
                            if stamp>self.now:self.cooldowns['courtlistener']=max(stamp,self.cooldowns.get('courtlistener',stamp))
                        except (ValueError,TypeError):pass
    def delay(self,source,exc):
        # Never retry 429 in this run. Honor both Retry-After forms, default to one hour for legal search.
        now=self.now+timedelta(seconds=time.monotonic()-self.started);until=now+timedelta(hours=1)
        retry=(exc.headers or {}).get('Retry-After','')
        try:
            if retry.isdigit():until=now+timedelta(seconds=max(60,int(retry)))
            elif retry:until=max(now+timedelta(seconds=60),parsedate_to_datetime(retry).astimezone(timezone.utc))
        except (ValueError,TypeError,OverflowError):pass
        self.cooldowns[provider(source)]=until
        return until.isoformat()
    def get(self,url,source,headers=None):
        v11.safe_url(source,url)
        # Same-run only, including auth scope in memory; never serialize headers or raw responses.
        key=(source,url,tuple(sorted((headers or {}).items())))
        if key in self.memo:self.cache_hits+=1;return self.memo[key]
        p=provider(source)
        court = p == 'courtlistener'
        attempts = 2
        if court:
            # Reserve a first attempt for each other outstanding search.
            available = min(self.remaining, self.LIMITS[p]-self.provider_requests.get(p,0))
            attempts = max(1, min(3, available-getattr(self,'court_reserved',0)))
        for attempt in range(attempts):
            if p in self.cooldowns:raise DeferredSource('provider_cooldown',self.cooldowns[p].isoformat())
            if self.remaining<=0:raise DeferredSource('global_budget')
            if self.provider_requests.get(p,0)>=self.LIMITS.get(p,2):raise DeferredSource('provider_budget')
            self.remaining-=1;self.requests+=1
            self.provider_requests[p]=self.provider_requests.get(p,0)+1
            try:
                agent=os.environ.get('SEC_USER_AGENT') if source in ('sec','sec_data') else 'FinancialAdvisorResearch/11'
                req=Request(url,headers={'User-Agent':agent or 'FinancialAdvisorResearch/11','Accept':'application/json, application/rss+xml, application/xml, text/xml',**(headers or {})})
                if self._opener_pair[0] is not build_opener:
                    self._opener_pair=(build_opener,build_opener(NoRedirect()))
                phase = 'opening_request'
                with self._opener_pair[1].open(req,timeout=30 if court else 8) as resp:
                    phase = 'reading_response'
                    raw=resp.read(2_000_001)
                    if len(raw)>2_000_000:raise ValueError('response size limit')
                    self.memo[key]=raw
                    return raw
            except HTTPError as exc:
                if exc.code==429:
                    until=self.delay(source,exc)
                    raise DeferredSource('rate_limited',until) from None
                if exc.code not in (500,502,503,504):
                    raise
                last_error=exc
                retry=(exc.headers or {}).get('Retry-After','')
                if court and retry:
                    raise DeferredSource('provider_cooldown', self.delay(source,exc)) from None
                if retry.isdigit() and int(retry)>10:
                    raise
                wait=int(retry) if retry.isdigit() else 2
            except OSError as exc:
                if court:
                    self.court_error_phase = phase
                last_error=exc
                wait=1
            if attempt+1 == attempts or not self.remaining or self.provider_requests[p]>=self.LIMITS.get(p,2):
                raise last_error
            time.sleep(2**(attempt+1) if court else wait)
    def json(self,url,source,headers=None):return json.loads(self.get(url,source,headers))
def court_plan(core, optional, start, end, term):
    # Only public query fields are persisted. Never store a URL from an external response.
    def company(symbol):
        return dict(name='courtlistener_'+symbol, query='"'+v11.COMPANIES[symbol][0]+'"')
    plan = [company(s) for s in core]
    plan.append(dict(name='supreme_court', query=term))
    window = ' filedAfter:'+start.isoformat()+' filedBefore:'+(end+timedelta(days=1)).isoformat()
    plan.append(dict(name='historical_court', query=company(core[0])['query']+window,
                     start=start.isoformat(), end=end.isoformat()))
    return plan + [company(s) for s in optional[:1]]


def court_queue(plan, previous):
    # Resume the exact searches even when the daily issuer/topic rotation changes.
    # Give unattempted work priority over repeated timeouts. Coalesce identical searches.
    prior = max((r for r in previous if 'court_pending' in r),
                key=lambda r:r['collected_at'], default={})
    pending = prior.get('court_pending', [])
    seen = set()
    for item in pending + plan:
        key = v11.digest(item)
        if key in seen:
            continue
        seen.add(key)
        yield item


def search_court(f, token, item, now):
    params = {'q':item['query'], 'type':'r', 'order_by':'dateFiled desc'}
    if item['name']=='supreme_court':
        params.update(type='o', court='scotus')
    url = 'https://www.courtlistener.com/api/rest/v4/search/?'+urlencode(params)
    raw = f.json(url, 'courtlistener', {'Authorization':'Token '+token, 'Accept':'application/json'})
    if item['name']=='supreme_court':
        return expand.opinion_rows(raw, now)
    rr,n,bad = v11.court(raw,now)
    if item['name']!='historical_court':
        return rr,n,bad
    start,end = item['start'],item['end']
    rr = [r for r in rr if r.get('published_date') and start<=r['published_date']<=end]
    for row in rr:
        row['collection_mode']='historical_backfill'
    return rr,n,bad,dict(start=start,end=end,bounded_first_page=True)


def run_courts(f, token, plan, previous, now, run, health):
    deferred, failed = [], []
    completed = {h['query_id'] for r in previous if r['collected_at'][:10]==now.date().isoformat()
                 for h in r['sources'].values() if 'query_id' in h and h['status'] in ('ok_bounded','empty_response')}
    queue = list(court_queue(plan, previous))
    untried = sum(v11.digest(item) not in completed for item in queue)
    for item in queue:
        key = v11.digest(item)
        name = item['name']
        if name in health:
            name += '_'+key[:12]
        if key in completed:
            health[name] = dict(status='reused_completed_daily_query',query_id=key)
            continue
        untried -= 1
        if f.provider_requests.get('courtlistener',0)>=f.LIMITS['courtlistener'] or f.remaining<=0:
            deferred.append(item)
            health.setdefault(name,dict(status='deferred',reason='request_budget',query_id=key))
            continue
        f.court_reserved = untried
        f.court_error_phase = None
        before = f.requests
        started = time.monotonic()
        run(name, lambda: search_court(f, token, item, now))
        result = health[name]
        result.update(query_id=key, attempts=f.requests-before,
                      elapsed_seconds=round(time.monotonic()-started,2))
        if result['status']=='unavailable' and f.court_error_phase:
            result['failure_phase'] = f.court_error_phase
        print('CourtListener', name, result['status'], result['attempts'], 'attempts',
              result['elapsed_seconds'], 'seconds', flush=True)
        if result['status']=='deferred':
            deferred.append(item)
        elif result['status']=='unavailable' and result.get('http_status') in (None,500,502,503,504):
            failed.append(item)
    f.court_reserved = 0
    f.court_pending = deferred + failed


def collect(now,f,previous_rows=(),previous_health=(),cached_courts=None):
    rows=[];health={}
    issuers=expand.configure_registry(f,health,bool(os.environ.get('SEC_USER_AGENT')))
    matches=getattr(v11.matches,'index',None)
    if matches is not None:v11.matches.index=None
    f.issuers=issuers
    def run(name,fn):
        try:
            result=fn();rr,n,bad=result[:3];rows.extend(rr)
            health[name]=dict(status='partial_parse' if bad else 'ok_bounded' if n else 'empty_response',received=n,retained=len(rr),invalid=bad)
            if len(result)>3:health[name].update(result[3])
        except DeferredSource as e:health[name]=dict(status='deferred',reason=e.reason,retry_at=e.retry_at,http_status=429 if e.reason=='rate_limited' else None)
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
    for name,agencies in expand.AGENCIES.items():
        url=expand.federal_url(now.date()-timedelta(days=7),now.date(),agency=agencies)
        run('agency_'+name,lambda url=url:expand.federal_batch(f,url,now))
    start,end,term=expand.backfill_window(now)
    def historical():
        rr,n,bad,meta=expand.federal_batch(f,expand.federal_url(start,end,term=term),now)
        pages=1
        if isinstance(meta.get('page_count'),int) and meta['page_count']>1 and getattr(f,'remaining',0)>12:
            try:
                extra,n2,bad2,_=expand.federal_batch(f,expand.federal_url(start,end,term=term,page=2),now)
                rr.extend(extra);n+=n2;bad+=bad2;pages=2
            except Exception as exc:meta['second_page_error']=type(exc).__name__
        for r in rr:r['collection_mode']='historical_backfill'
        return rr,n,bad,dict(meta,start=start.isoformat(),end=end.isoformat(),topic=term,pages_fetched=pages,bounded_first_page=pages==1)
    if quality.historical_windows_done(previous_health,now):
        health['historical_federal_register']={'status':'reused_completed_daily_window','start':start.isoformat(),'end':end.isoformat(),'topic':term}
    else:run('historical_federal_register',historical)
    token=os.environ.get('COURTLISTENER_API_TOKEN')
    if cached_courts is not None:
        health['courtlistener']=cached_courts
    elif token:
        core=expand.rotating_symbols(issuers,now)
        selected=core+expand.discovery_symbols(issuers,now)
        followup=quality.followup_symbol(previous_rows,set(core),now,previous_health)
        # Alternate optional discovery/follow-up; never spend an extra request on both.
        optional=([followup] if followup and now.date().toordinal()%2==0 else selected[len(core):] or ([followup] if followup else []))
        plan=court_plan(core,optional,start,end,term)
        run_courts(f, token, plan, previous_health, now, run, health)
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
def cached_health(now, remote, folder):
    from advisor import court_status
    try:
        for month in court_status.months(now):
            doc, _, _ = load('court-health/'+month, remote, folder)
            run = court_status.latest(doc, month)
            if run:
                coverage = court_status.coverage(run, now)
                stale = [s for s in expand.BASE if coverage.get(s,{}).get('status') != 'current']
                return dict(status='partial' if stale or run['queue'] else 'ok_bounded',
                            checked_at=run['collected_at'], stale=stale, pending_extras=len(run['queue']))
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        pass
    return dict(status='unavailable', stale=sorted(expand.BASE))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,required=True);p.add_argument('--remote',action='store_true')
    p.add_argument('--context',type=Path);p.add_argument('--relationships',type=Path);p.add_argument('--history',type=Path);p.add_argument('--pinned-history',type=Path)
    p.add_argument('--cached-courts',action='store_true',help='Use the independent court worker archive only')
    a=p.parse_args()
    if a.remote and os.environ.get('GITHUB_REPOSITORY')!='RB-Buildz444/Financial-Advisor-':raise ValueError('Public repository only')
    now=datetime.now(timezone.utc);month=now.strftime('%Y-%m');folder=a.output.parent
    doc,archive,path=load(month,a.remote,folder)
    allrows=dict(doc['rows']);cursor=now.replace(day=1)
    # Six-month overlap gives 63-session studies time to mature.
    for _ in range(5):
        cursor=(cursor-timedelta(days=1)).replace(day=1)
        old,_,_=load(cursor.strftime('%Y-%m'),a.remote,folder)
        for k,r in old['rows'].items():allrows.setdefault(k,r)
    qdoc,qarchive,qpath=load('quality/'+month,a.remote,folder)
    previous_health=[x for x in qdoc['rows'].values() if x.get('kind')=='run_health']
    if not any('court_pending' in r for r in previous_health) or now.day==1:
        last_month=(now-timedelta(days=1)).strftime('%Y-%m')
        prev,_,_=load('quality/'+last_month,a.remote,folder)
        previous_health.extend(x for x in prev['rows'].values() if x.get('kind')=='run_health')
    prior_ids={r['id'] for r in allrows.values()}
    court_cache = cached_health(now,a.remote,folder) if a.cached_courts else None
    f=Fetch(now=now,previous_health=previous_health);fresh,health=collect(now,f,list(allrows.values()),previous_health,court_cache);new=0
    changes=quality.classify_changes(list(allrows.values()),fresh)
    fresh_ids={r['id'] for r in fresh}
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
    live_ctx,ctx_health=expand.public_context(f,getattr(f,'issuers',{}),now)
    ctx.extend(live_ctx)
    health['corporate_context']=ctx_health
    history={};price_status='not_configured'
    if a.pinned_history:
        try:
            history=expand.history_from_pinned(a.pinned_history,{s for r in rows for s in r['direct_candidates']}|set(v11.SECTORS.values()),now)
            price_status='pinned_adjusted_history' if history.get('SPY') else 'pinned_history_missing_benchmark'
        except Exception as e:price_status='unavailable_'+type(e).__name__
    elif a.history:
        history=json.loads(a.history.read_text());price_status='supplied_unverified'
    first=quality.earliest(rows)
    assessments=[v11.assess(dict(r,first_seen_at=first[r['id']]['first_seen_at']),edges,ctx) for r in latest.values()]
    impacts=[expand.impact(r,x) for r,x in zip(latest.values(),assessments)]
    historical={r['revision']:expand.historical_study(r,history) for r in quality.historical_events(rows).values()} if history.get('SPY') else {}
    live,live_status=expand.prospective_prices(now)
    # Mature observations survive the four-month event overlap window. Immutable annual shards.
    prior=[]
    for year in range(max(2026,now.year-4),now.year+1):
        ev,ev_archive,ev_path=load('evaluation/'+str(year),a.remote,folder)
        if live and year==now.year:
            for o in expand.observations_from_rows(list(first.values()),live,now):
                if o['first'][:4] not in (str(year),str(year-1)):continue
                key=o['symbol']+':'+o['first'][:7]
                ev['rows'].setdefault(key,o)
            ev['checksum']=v8.digest(ev['rows'])
            if ev_archive:ev_archive.put(ev)
            v8.atomic_json(ev_path,ev)
        prior.extend(ev['rows'].values())
    tournament=expand.tournament([],{},now,prior=prior)
    if not live and not prior:tournament['status']='no_prospective_price_feed'
    # Keep paid-source raw bars out of artifacts and the repository; only derived observations.
    study_history=live or history
    # Durable derived per-event/horizon observations, sharded by first-seen month.
    observations=[]
    market_new=quality.market_observations(list(first.values()),live,now)
    months=sorted({r['first_seen_at'][:7] for r in first.values()}|{month})
    for m in months:
        md,ma,mp=load('market-quality/'+m,a.remote,folder)
        changed=False
        for o in market_new:
            if o['first_seen_at'][:7]!=m:continue
            k=v11.digest([o['event_id'],o['symbol'],o['horizon']])
            if k not in md['rows']:md['rows'][k]=o;changed=True
        if changed:
            md['checksum']=v8.digest(md['rows'])
            if ma:ma.put(md)
            v8.atomic_json(mp,md)
        observations.extend(md['rows'].values())
    audit=quality.report(list(latest.values()),getattr(f,'issuers',{}),{x['event_id']:x for x in assessments},health,fresh,now,observations,previous_health)
    audit['cases']=quality.case_timelines(rows)
    audit['market_coverage']={'validated_live_symbols':sorted(live),'uncovered_event_symbols':sorted({s for r in first.values() for s in r['direct_candidates']}-set(live)),
        'status':live_status,'raw_prices_archived':False}
    audit['metrics'].update(changes,new_revisions=new,cache_hits=f.cache_hits,requests=f.requests,
        provider_requests=f.provider_requests,provider_deferrals=sum(h.get('status')=='deferred' for h in health.values()))
    run_health=dict(kind='run_health',collected_at=now.isoformat(),sources=health,metrics=audit['metrics'])
    if hasattr(f, 'court_pending'):
        run_health['court_pending'] = f.court_pending
        audit['metrics']['court_pending'] = len(f.court_pending)
    qdoc['rows'][v11.digest([now.isoformat(),os.environ.get('GITHUB_RUN_ID','local')])]=run_health
    qdoc['checksum']=v8.digest(qdoc['rows'])
    if qarchive:qarchive.put(qdoc)
    v8.atomic_json(qpath,qdoc)
    study_idx=v11.study_index(study_history)
    report=dict(version=11,quality_version='11.9.1',quality=audit,collected_at=now.isoformat(),sources=health,requests=f.requests,new_or_updated=changes['new_event_ids']+changes['meaningful_updated_event_ids'],raw_new_revisions=new,
      events=list(latest.values()),revisions=len(rows),assessments=sorted(assessments,key=lambda r:(-r['research_priority'],r['event_id'])),
      **v11.summarize(rows,now),
      calendar=[dict(event_id=r['id'],date=r['upcoming_date'],status='source_reported_verify_before_use') for r in latest.values() if r['upcoming_date'] and r['upcoming_date']>=now.date().isoformat()],
      event_studies={r['revision']:v11.study(r,study_history,index=study_idx) for r in first.values()},sector_studies={r['revision']:expand.sector_study(r,study_history,index=study_idx) for r in first.values() if r['direct_candidates']},
      market_history_status=price_status,prospective_price_status=live_status,price_symbols=sorted(history),financial_impacts=impacts,historical_studies=historical,tournament=tournament,
      relationships_status='reviewed_input' if edges else 'no_reviewed_relationships',
      corporate_context_status=ctx_health['status'],corporate_context=ctx,
      promotion_authorized=False,limitations=['bounded coverage, not complete dockets','research priority not a prediction','no calibrated impact scores','no automatic portfolio action'])
    v8.atomic_json(a.output,report)
    # Persist per-run health, without rewriting the first-seen event journal.
    if a.remote:
        key='health/'+os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
        payload={'health':{k:report[k] for k in ('collected_at','sources','requests','new_or_updated','market_history_status')}}
        Archive(key).put(dict(version=v8.VERSION,identity=identity(key),rows=payload,checksum=v8.digest(payload)))
    print('V11.9.1 quality',json.dumps(dict(metrics=audit['metrics'],market_observations=len(observations),case_count=len(audit['cases']),duplicate_groups=len(audit['duplicate_candidate_groups']))),flush=True)
    print('V11 result',json.dumps(dict(events=len(latest),new=changes['new_event_ids'],meaningful_updated=changes['meaningful_updated_event_ids'],metadata_only=changes['metadata_only_event_ids'],raw_new_revisions=new,revisions=len(rows),requests=f.requests,sources=health,market_history=price_status,prospective_prices=live_status,historical_studies=len(historical),tournament=tournament['status'])),flush=True)
if __name__=='__main__':main()
