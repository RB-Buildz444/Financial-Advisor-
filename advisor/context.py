"""Timestamped read-only market context; never executes orders or backfills signals."""
from datetime import datetime,timedelta,timezone
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError,URLError
import os,json,time,math,tempfile
from .data import SYMBOLS,ET,request_json

STOCKS=('AAPL','MSFT','AMZN','GOOGL','NVDA','JPM','WMT','XOM')
MACRO=('DFF','CPIAUCSL','UNRATE','DGS10')

def stamp(now): return now.astimezone(timezone.utc).isoformat()

def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            json.dump(data,f,allow_nan=False,separators=(',',':')); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def external(host,path,params=None,agent='Financial-Advisor/2'):
    url='https://'+host+path+('?' + urlencode(params) if params else '')
    req=Request(url,headers={'User-Agent':agent,'Accept':'application/json'})
    for i in range(3):
        try:
            with urlopen(req,timeout=20) as response: return json.load(response)
        except HTTPError as exc:
            if exc.code not in (429,500,502,503,504) or i==2: raise RuntimeError(f'HTTP {exc.code}') from None
            retry=exc.headers.get('Retry-After','')
            time.sleep(min(30,int(retry)) if retry.isdigit() else 2**i)
        except (URLError,TimeoutError):
            if i==2: raise RuntimeError('Source unavailable') from None
            time.sleep(2**i)
    raise RuntimeError('Source unavailable')

def news(now):
    params={'symbols':','.join(SYMBOLS),'start':stamp(now-timedelta(days=2)),'end':stamp(now),
            'limit':50,'sort':'desc','include_content':'false'}
    seen=set(); tokens=set(); rows=[]; truncated=False
    for _ in range(4):
        data=request_json('/v1beta1/news',params)
        for item in data.get('news') or []:
            key=item.get('id')
            if key is None or key in seen: continue
            created=datetime.fromisoformat(item['created_at'].replace('Z','+00:00'))
            updated=datetime.fromisoformat((item.get('updated_at') or item['created_at']).replace('Z','+00:00'))
            if created>now or updated>now: continue
            seen.add(key)
            rows.append({k:item.get(k) for k in ('id','created_at','updated_at','source','symbols','url','headline')})
        token=data.get('next_page_token')
        if not token: break
        if token in tokens: raise RuntimeError('Repeated news token')
        tokens.add(token); params['page_token']=token
    else: truncated=True
    return {'articles':rows,'coverage_counts':{s:sum(s in (x.get('symbols') or []) for x in rows) for s in SYMBOLS},'truncated':truncated}

def fundamentals(now,cache=None):
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured'}
    mapping=sec_tickers(now,cache=cache,agent=agent)
    ids={v['ticker']:v['cik_str'] for v in mapping.values()}
    cutoff=(now.astimezone(ET).date()-timedelta(days=1)).isoformat()
    results={}
    for symbol in STOCKS:
        if symbol not in ids: continue
        time.sleep(.2)
        try:
            raw=external('data.sec.gov',f'/api/xbrl/companyfacts/CIK{ids[symbol]:010d}.json',agent=agent)
            facts=raw.get('facts',{}).get('us-gaap',{}); chosen={}
            for concept,unit in [('RevenueFromContractWithCustomerExcludingAssessedTax','USD'),('Revenues','USD'),
                    ('NetIncomeLoss','USD'),('Assets','USD'),('EarningsPerShareDiluted','USD/shares')]:
                rows=[x for x in facts.get(concept,{}).get('units',{}).get(unit,[])
                    if x.get('filed','9999')<=cutoff and x.get('end','9999')<=cutoff
                    and x.get('form') in ('10-K','10-Q','10-K/A','10-Q/A')
                    and isinstance(x.get('val'),(float,int)) and math.isfinite(x['val'])]
                if rows:
                    x=max(rows,key=lambda x:(x['end'],x['filed'],x.get('start','')))
                    chosen[concept]={**{k:x.get(k) for k in ('val','start','end','filed','form','accn','fp','fy')},'unit':unit}
            results[symbol]={'status':'ok' if chosen else 'no_facts','facts':chosen}
        except (ValueError,RuntimeError,KeyError,TypeError): results[symbol]={'status':'unavailable'}
    good=sum(x['status']=='ok' for x in results.values())
    return {'status':'ok' if good==len(STOCKS) else ('partial' if good else 'unavailable'),'as_of_filed_date':cutoff,'companies':results}

def macro(now):
    key=os.environ.get('FRED_API_KEY')
    if not key:
        from .public_economy import latest
        return latest(now, MACRO)
    vintage=(now.astimezone(ET).date()-timedelta(days=1)).isoformat(); results={}
    for series in MACRO:
        try:
            data=external('api.stlouisfed.org','/fred/series/observations',{'series_id':series,'api_key':key,
                'file_type':'json','limit':8,'sort_order':'desc','realtime_start':vintage,'realtime_end':vintage,'observation_end':vintage})
            rows=[{'date':x['date'],'value':float(x['value'])} for x in data.get('observations',[])
                if x['value']!='.' and math.isfinite(float(x['value']))]
            results[series]={'status':'ok' if rows else 'no_observations','observations':rows}
        except (RuntimeError,ValueError,KeyError,TypeError): results[series]={'status':'unavailable'}
    good=sum(x['status']=='ok' for x in results.values())
    return {'status':'ok' if good==len(MACRO) else ('partial' if good else 'unavailable'),'vintage':vintage,'series':results}

def intraday(now):
    from .data import nyse_calendar
    day=now.astimezone(ET).date()
    schedule=nyse_calendar().schedule(start_date=day,end_date=day)
    if schedule.empty: return {'status':'market_closed'}
    start=schedule.iloc[0]['market_open'].to_pydatetime()
    close=schedule.iloc[0]['market_close'].to_pydatetime()
    end=min(close,now-timedelta(minutes=20))
    if end<start+timedelta(minutes=15): return {'status':'no_completed_bars'}
    params={'symbols':','.join(SYMBOLS),'start':stamp(start),'end':stamp(end),'timeframe':'15Min',
            'adjustment':'raw','feed':os.environ.get('ALPACA_FEED','iex'),'limit':10000}
    groups={s:{} for s in SYMBOLS}; tokens=set(); truncated=False
    for _ in range(5):
        data=request_json('/v2/stocks/bars',params)
        for sym,bars in (data.get('bars') or {}).items():
            if sym not in groups: continue
            for b in bars:
                ts=datetime.fromisoformat(b['t'].replace('Z','+00:00'))
                if start<=ts and ts+timedelta(minutes=15)<=end and all(math.isfinite(float(b[k])) and float(b[k])>0 for k in ('o','c','v')):
                    groups[sym][ts]=tuple(float(b[k]) for k in ('o','c','v'))
        token=data.get('next_page_token')
        if not token: break
        if token in tokens: raise RuntimeError('Repeated intraday token')
        tokens.add(token); params['page_token']=token
    else: truncated=True
    rows={}
    for sym,by in groups.items():
        ts=sorted(by)
        if ts: rows[sym]={'return_first_to_last_observed':by[ts[-1]][1]/by[ts[0]][0]-1,'volume_observed':sum(x[2] for x in by.values()),
            'bars':len(ts),'first_bar':stamp(ts[0]),'last_bar':stamp(ts[-1])}
    return {'status':'ok' if rows else 'no_data','as_of':stamp(end),'feed':params['feed'],'truncated':truncated,'symbols':rows}

def sec_tickers(now,cache=None,agent=None):
    """Reuse cached SEC company directory when available to avoid repeat downloads."""
    agent=agent or os.environ.get('SEC_USER_AGENT')
    if not agent: raise RuntimeError('SEC_USER_AGENT required')
    if cache is not None:
        path=cache/'sec-directory.json'
        if path.exists():
            try:
                old=json.loads(path.read_text()); age=(now-datetime.fromisoformat(old['collected_at'])).total_seconds()
                companies=old.get('data',{}).get('companies',{})
                if 0<=age<7*86400 and old.get('status')=='ok' and companies:
                    return {str(i):{'ticker':s,'cik_str':v['cik'],'title':v['name']} for i,(s,v) in enumerate(companies.items())}
            except (ValueError,OSError,KeyError,TypeError): pass
    return external('www.sec.gov','/files/company_tickers.json',agent=agent)

def cached(name,fetch,now,cache,ttl):
    path=cache/(name+'.json')
    if path.exists():
        try:
            old=json.loads(path.read_text()); age=(now-datetime.fromisoformat(old['collected_at'])).total_seconds()
            if 0<=age<ttl and old.get('status') in ('ok','partial'): return {**old,'cached':True}
        except (ValueError,OSError,KeyError,TypeError): pass
    try:
        data=fetch(now)
        result={'collected_at':stamp(now),'status':data.get('status','ok'),'data':data,'cached':False}
        if result['status'] in ('ok','partial'): atomic_json(path,result)
        return result
    except (RuntimeError,ValueError,KeyError,TypeError,OSError):
        return {'collected_at':stamp(now),'status':'unavailable','cached':False}

def collect_context(output,now=None,include_slow=True,write_latest=True):
    now=now or datetime.now(timezone.utc); cache=output/'cache'
    feed=os.environ.get('ALPACA_FEED','iex')
    if feed not in ('iex','sip'): raise ValueError('Unsupported feed')
    result={'collected_at':stamp(now),'purpose':'research only; no order execution or historical backfill',
        'news':cached('news',news,now,cache,1800),'intraday':cached('intraday-'+feed,intraday,now,cache,600)}
    if include_slow:
        result['fundamentals']=cached('fundamentals',lambda t:fundamentals(t,cache=cache),now,cache,43200)
        result['macro']=cached('macro',macro,now,cache,43200)
    atomic_json(output/'research'/(now.strftime('%Y-%m-%dT%H%M%SZ')+'.json'),result)
    if write_latest:
        atomic_json(output/'research_latest.json',result)
    return result
