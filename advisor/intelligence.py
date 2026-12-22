"""Independent, read-only specialist research and scholarly metadata.
Untrusted text is never executed or used as an order instruction.
"""
from datetime import timedelta
from . import context, market_intelligence, v4

TOPICS={'momentum':'cross sectional stock momentum transaction costs',
        'risk':'portfolio diversification volatility risk allocation',
        'validation':'financial backtest overfitting out of sample'}

def literature(now):
    found={}
    for topic,query in TOPICS.items():
        raw=context.external('api.crossref.org','/works',{'query.bibliographic':query,'rows':8,
            'filter':'from-pub-date:'+(now.date()-timedelta(days=730)).isoformat()+',until-pub-date:'+now.date().isoformat(),
            'select':'DOI,title,published,container-title,type'})
        for item in raw.get('message',{}).get('items',[]):
            doi=item.get('DOI')
            if not doi: continue
            row=found.setdefault(doi,{'doi':doi,'title':(item.get('title') or [''])[0],
                 'published':item.get('published'),'venue':(item.get('container-title') or [''])[0],
                 'type':item.get('type'),'topics':[],'status':'metadata_only_unverified_hypothesis'})
            if topic not in row['topics']: row['topics'].append(topic)
    return {'papers':list(found.values()),'note':'Metadata discovery only; no study results or evidence of profitability inferred.'}

def analysts(snapshot,state=None):
    """Separate evidence channels; missing sources abstain. No LLM required."""
    def source(name):
        row=snapshot.get(name,{})
        return {'status':row.get('status','not_collected'),'as_of':row.get('collected_at'),'data':row.get('data',{})}
    news=source('news'); fundamental=source('fundamentals'); macro=source('macro'); intraday=source('intraday')
    articles=news['data'].get('articles',[])
    return {
        'technical':{'status':'ok' if state else 'not_collected','evidence':(state or {}).get('opportunities',[])[:5],
                     'as_of':(state or {}).get('last_date')},
        'fundamental':{'status':fundamental['status'],'as_of':fundamental['as_of'],'evidence':fundamental['data'].get('companies',{})},
        'economic':{'status':macro['status'],'as_of':macro['as_of'],'evidence':macro['data'].get('series',{})},
        'news':{'status':news['status'],'as_of':news['as_of'],'evidence':articles[:20],
                'note':'Headlines are not verified or scored as trade signals.'},
        'sentiment':{'status':'abstain','reason':'No validated sentiment model or historical labels.'},
        'intraday':{'status':intraday['status'],'as_of':intraday['as_of'],'evidence':intraday['data'].get('symbols',{})},
        'quantitative':{'status':'ok' if state else 'not_collected','evidence':(state or {}).get('v3',{}).get('historical',{})},
        'contrarian':{'status':'ok' if state else 'not_collected','evidence':((state or {}).get('v3',{}).get('reviews') or [{}])[-1]},
        'literature':source('literature'),
    }

def enrich(output,snapshot,state=None,now=None,slow=True,history=None,write_latest=True):
    from datetime import datetime,timezone
    now=now or datetime.now(timezone.utc)
    if slow:
        snapshot['literature']=context.cached('literature',literature,now,output/'cache',7*86400)
    snapshot['analysts']=analysts(snapshot,state)
    market_intelligence.enrich(output,snapshot,now,history)
    v4.enrich(output,snapshot,state,history,now)
    if write_latest:
        context.atomic_json(output/'research_latest.json',snapshot)
    context.atomic_json(output/'research'/(now.strftime('%Y-%m-%dT%H%M%SZ')+'-analysts.json'),snapshot)
    return snapshot
