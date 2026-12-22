"""V11.1–V11.9 public research expansion. No trading or promotion."""
import calendar,math,re
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta,timezone
from urllib.parse import urlencode,urljoin
from . import v11

FR='https://www.federalregister.gov/api/v1/documents.json?'
SEC='https://www.sec.gov/files/company_tickers.json'
AGENCIES={
 'trade':['international-trade-commission','international-trade-administration','industry-and-security-bureau','trade-representative-office-of-united-states'],
 'treasury':['treasury-department','foreign-assets-control-office'],
 'environment':['environmental-protection-agency'],
 'communications':['federal-communications-commission'],
 'auto':['national-highway-traffic-safety-administration'],
 'labor':['labor-department'],
 'finance':['consumer-financial-protection-bureau','securities-and-exchange-commission']}
TOPICS=('antitrust','patent','recall','sanctions','fraud','merger','tariff','bankruptcy')
BASE={k:tuple(v) for k,v in v11.COMPANIES.items()}
SYMBOL=re.compile(r'^[A-Z][A-Z0-9.-]{0,9}$')
SUFFIX=re.compile(r'\b(inc|incorporated|corp|corporation|company|co|limited|ltd|plc|llc|lp|holdings|group)\b')
def registry(raw):
    """Current SEC directory; no historical membership or alias inference."""
    names=defaultdict(set); issuers={}
    for x in raw.values():
        try:
            s=x['ticker']; name=' '.join(x['title'].split()); cik=int(x['cik_str'])
            if not SYMBOL.fullmatch(s) or not 0<cik<10**10 or not name:continue
            issuers[s]={'name':name,'cik':cik}
            n=v11.norm(name); core=SUFFIX.sub('',n).strip()
            if len(core.replace(' ',''))>=5 and len(n)>=8 and len(n.split())>=2:
                names[n].add(s)
        except (KeyError,TypeError,ValueError,AttributeError):continue
    # Multiple share classes/ambiguous names are intentionally not expanded automatically.
    aliases={s:[n] for n,ss in names.items() if len(ss)==1 for s in ss if s not in BASE}
    return issuers,aliases

def configure_registry(f,health,enabled):
    v11.COMPANIES.clear();v11.COMPANIES.update(BASE);v11.matches.index=None
    if not enabled:
        health['company_registry']={'status':'not_configured','companies':len(BASE)};return {}
    try:
        issuers,aliases=registry(f.json(SEC,'sec'))
        if not issuers:raise ValueError('empty SEC registry')
        v11.COMPANIES.update({s:tuple(a) for s,a in aliases.items()})
        health['company_registry']={'status':'ok_current_directory','companies':len(issuers),'matchable':len(v11.COMPANIES)}
        return issuers
    except Exception as e:
        health['company_registry']={'status':'unavailable','error_type':type(e).__name__,'companies':len(BASE)};return {}

def rotating_symbols(issuers,now,n=2):
    keys=sorted(set(issuers)&set(BASE)) or sorted(BASE)
    i=now.date().toordinal()*n
    return [keys[(i+j)%len(keys)] for j in range(min(n,len(keys)))]

def discovery_symbols(issuers,now,n=1):
    keys=sorted(set(issuers)&set(v11.COMPANIES)-set(BASE))
    if not keys:return []
    i=now.date().toordinal()*n
    return [keys[(i+j)%len(keys)] for j in range(min(n,len(keys)))]

def federal_url(start,end,agency=None,term=None,page=1):
    q={'per_page':100,'page':page,'order':'oldest','conditions[publication_date][gte]':start.isoformat(),'conditions[publication_date][lte]':end.isoformat()}
    if agency:q['conditions[agencies][]']=agency
    if term:q['conditions[term]']=term
    return FR+urlencode(q,doseq=True)

def backfill_window(now):
    # Deterministic daily rotation: 60 completed calendar months x 8 topics.
    slot=now.date().toordinal()%480; offset=slot%60+1
    index=now.year*12+now.month-1-offset; year,month=divmod(index,12);month+=1
    return date(year,month,1),date(year,month,calendar.monthrange(year,month)[1]),TOPICS[slot//60]

def federal_batch(f,url,now):
    raw=f.json(url,'federal_register')
    rows,n,bad=v11.federal(raw,now)
    return rows,n,bad,{'total_available':raw.get('count'),'page_count':raw.get('total_pages'),'bounded_first_page':True}

def opinion_rows(raw,now):
    out=[];bad=0
    for x in raw['results']:
        try:
            name=x['caseName'];link=x['absolute_url'];key=x.get('cluster_id') or x.get('id') or link
            row=v11.event('courtlistener','opinion:'+str(key),urljoin('https://www.courtlistener.com',link),name,now,
                day=x['dateFiled'],detail=x.get('snippet') or '',explicit='opinion_reported',case_id=x.get('docket_id'))
            if row:out.append(row)
        except (ValueError,TypeError,KeyError):bad+=1
    return out,len(raw['results']),bad

def filings(f,issuers,now):
    from .market_intelligence import filing_rows
    out=[];failed=[]
    for s in rotating_symbols(issuers,now):
        if s not in issuers:continue
        try:
            cik=issuers[s]['cik']
            raw=f.json('https://data.sec.gov/submissions/CIK%010d.json'%cik,'sec_data')
            for r in filing_rows(raw,cik,s,now):
                out.append({'symbol':s,'kind':'filing_'+r['form'],'published_at':r['published_at'],
                    'source_url':r['source_url'],'observed_at':now.isoformat(),'status':'official_filing_metadata'})
        except Exception as e:failed.append({'symbol':s,'error_type':type(e).__name__})
    return out,failed

def public_context(f,issuers,now):
    rows,failed=filings(f,issuers,now)
    return rows,{'status':'partial' if failed else 'ok_bounded' if issuers else 'not_configured','filings':len(rows),'failed':failed}

def impact(row,assessment):
    channels=assessment['channels']
    needs={'antitrust':['remedy scope','affected segment revenue','market share'],
      'patent':['licensing terms','product sales exposure','injunction scope'],
      'recall':['units affected','remediation costs','insurance coverage'],
      'trade':['affected products','geographic revenue','supplier alternatives'],
      'fraud':['alleged amounts','verified liabilities','cash and financing'],
      'merger':['deal terms','termination fees','approval conditions'],
      'bankruptcy':['debt seniority','counterparty exposure','recovery evidence']}
    return {'event_id':row['id'],'stage':row['stage'],'direct_candidates':row['direct_candidates'],
      'indirect_candidates':assessment['indirect_candidates'],'possible_channels':channels,
      'evidence_gaps':sorted({v for t in row['topics'] for v in needs.get(t,['verified issuer disclosure','financial exposure'])}),
      'legal_outcome_confirmed':False,'financial_impact_usd':None,'direction':None,'confidence':'unreviewed_metadata',
      'status':'research_required','promotion_authorized':False}

def history_from_pinned(path,symbols,asof):
    """Verified bytes, adjusted closes, explicit missing coverage; no historical ticker matching claim."""
    import hashlib
    import pandas as pd
    expected='0e01cd5b16af4eb5cd3a86b9981440e0c347a1493eeded0f2951b0b288ef84ba'
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
    if h.hexdigest()!=expected:raise ValueError('pinned history checksum mismatch')
    symbols=set(symbols)|{'SPY'}
    df=pd.read_parquet(path,columns=['date','ticker','adj_close','source','volume'],filters=[('ticker','in',sorted(symbols))])
    df['date']=pd.to_datetime(df['date']).dt.date.astype(str)
    df=df[df['date']<asof.date().isoformat()]
    if df.duplicated(['date','ticker']).any():raise ValueError('duplicate price bars')
    out=defaultdict(list)
    for r in df.sort_values('date').itertuples(index=False):
        c=float(r.adj_close)
        if not math.isfinite(c) or c<=0 or not math.isfinite(float(r.volume)) or r.volume<=0 or not r.source or str(r.source).lower()=='nan' or 'carried' in str(r.source).lower():continue
        out[str(r.ticker)].append({'date':r.date,'c':c})
    return dict(out)

def historical_study(row,history):
    """Publication-date replay is exploratory, NOT a first-seen signal or point-in-time identity verification."""
    day=row.get('published_date') or (row.get('published_at') or '')[:10]
    if not day:return {'status':'missing_publication_date'}
    shadow=dict(row,first_seen_at=day+'T23:59:59+00:00')
    return {'status':'retrospective_current_identity_unverified','published_date':day,
            'results':v11.study(shadow,history)}

def observations_from_rows(rows,history,now):
    """Predeclared prospective-only research comparison; chronological split, 63-day embargo.
    No retrospective backfill labels, no rule promotion, no trading return claims."""
    observations=[];seen=set()
    # One earliest event per issuer/month, no duplicated event revisions.
    for r in sorted(rows,key=lambda x:(x['first_seen_at'],x['id'])):
        if r.get('collection_mode')=='historical_backfill':continue
        if v11.stamp(r['first_seen_at']).date()<date(2026,12,17):continue
        first=v11.stamp(r['first_seen_at']); published=r.get('published_date') or (r.get('published_at') or '')[:10]
        if not published or (first.date()-date.fromisoformat(published)).days not in range(8):continue
        for s,x in v11.study(r,history).items():
            z=x.get('21',{}); key=(s,first.strftime('%Y-%m'))
            if z.get('status')!='descriptive_only' or key in seen or z['end']>=now.date().isoformat():continue
            seen.add(key)
            observations.append({'first':first.date().isoformat(),'end':z['end'],'symbol':s,'y':z['excess'],
               'adverse':bool(set(r['topics'])&{'fraud','recall','bankruptcy','enforcement'})})
    return observations

def tournament(rows,history,now,prior=()):
    observations=sorted({(o['symbol'],o['first'][:7]):o for o in [*observations_from_rows(rows,history,now),*prior]}.values(),key=lambda o:(o['first'],o['symbol']))
    result={'observations':len(observations),'promotion_authorized':False,'status':'insufficient_prospective_data',
      'rules':['always_nonnegative','always_negative','adverse_topic_negative'],'horizon_sessions':21,'embargo_calendar_days':63}
    if len(observations)<80:return result
    cutoff=observations[int(len(observations)*.7)]['first']
    train=[o for o in observations if o['end']<(date.fromisoformat(cutoff)-timedelta(days=63)).isoformat()]
    test=[o for o in observations if o['first']>=cutoff]
    if min(len(train),len(test))<25:return result
    if min(len({o['first'][:7] for o in train}),len({o['first'][:7] for o in test}))<6:return result
    def scores(rr):
        return {rule:sum((o['y']>=0)==(True if rule=='always_nonnegative' else False if rule=='always_negative' else not o['adverse']) for o in rr)/len(rr) for rule in result['rules']}
    a,b=scores(train),scores(test);winner=max(result['rules'],key=lambda k:a[k])
    return dict(result,status='exploratory_holdout_no_promotion',training=len(train),holdout=len(test),cutoff=cutoff,
                training_accuracy=a,holdout_accuracy=b,selected_on_training=winner,selected_holdout_accuracy=b[winner])

def prospective_prices(now):
    """Opt-in, separate public-research credentials only; no raw bars archived."""
    import os
    if not os.environ.get('V11_ALPACA_API_KEY') or not os.environ.get('V11_ALPACA_API_SECRET'):
        return {},'not_configured'
    from . import data
    # Existing validated read-only data adapter. Do not borrow any private credentials.
    saved={k:os.environ.get(k) for k in ('ALPACA_API_KEY','ALPACA_API_SECRET','ALPACA_FEED')}
    os.environ['ALPACA_API_KEY']=os.environ['V11_ALPACA_API_KEY']
    os.environ['ALPACA_API_SECRET']=os.environ['V11_ALPACA_API_SECRET']
    os.environ['ALPACA_FEED']='iex'
    try:
        h,feed=data.collect(now)
        return h,'validated_calendar_'+feed
    except Exception as exc:
        return {},'unavailable_'+type(exc).__name__
    finally:
        for k,v in saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v

def sector_study(row,history,index=None):
    out={}
    for s in row['direct_candidates']:
        sector=v11.SECTORS.get(s)
        if sector and history.get(sector):
            if index is not None and sector in index[2]:
                sec_map=index[2][sector]
                sector_index=(sorted(sec_map),sec_map,index[2])
                res=v11.study(dict(row,direct_candidates=[s]),history,index=sector_index)[s]
            else:
                res=v11.study(dict(row,direct_candidates=[s]),dict(history,SPY=history[sector]))[s]
            out[s]={'benchmark':sector,'status':'sector_proxy_descriptive','results':res}
    return out
