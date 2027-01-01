"""Bounded public institutional holdings and official policy disclosures."""
import os, re, time, math
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from collections import defaultdict
from . import context

MANAGERS={'1067983':'Berkshire Hathaway','1350694':'Bridgewater Associates',
          '1009207':'D. E. Shaw & Co.', '1037389':'Renaissance Technologies',
          '1423053':'Citadel Advisors', '2012383':'BlackRock', '2100119':'Vanguard Capital Management'}
FED_FEEDS=('https://www.federalreserve.gov/feeds/press_all.xml','https://www.federalreserve.gov/feeds/speeches.xml')
def xml(url, agent, limit=12_000_000):
    u=urlsplit(url)
    if u.scheme!='https' or u.hostname not in ('www.sec.gov','www.federalreserve.gov'): raise ValueError('Unexpected source')
    with urlopen(Request(url,headers={'User-Agent':agent,'Accept':'application/xml'}),timeout=15) as res:
        raw=res.read(limit+1)
    if len(raw)>limit or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper(): raise ValueError('Unsupported XML')
    root=ET.fromstring(raw)
    for node in root.iter(): node.tag=node.tag.split('}')[-1]
    return root

def parse_holdings(root):
    if root.tag.lower()!='informationtable': raise ValueError('Not 13F information table')
    rows={}
    for n in root.findall('infoTable'):
        cusip=(n.findtext('cusip') or '').strip().upper()
        if not re.fullmatch(r'[A-Z0-9]{9}',cusip): continue
        if n.findtext('putCall') or n.findtext('shrsOrPrnAmt/sshPrnamtType')!='SH': continue
        try:
            shares=int(n.findtext('shrsOrPrnAmt/sshPrnamt'))
            value=int(n.findtext('value'))
        except (ValueError,TypeError): continue
        if shares<0 or value<0: continue
        r=rows.setdefault(cusip,{'cusip':cusip,'issuer':n.findtext('nameOfIssuer'),'security_class':n.findtext('titleOfClass'),'shares':0,'reported_value_usd':0})
        r['shares']+=shares; r['reported_value_usd']+=value
    return list(rows.values())

def collect(now, known=None):
    agent=os.environ.get('SEC_USER_AGENT')
    if not agent: return {'status':'not_configured','reports':[]}
    reports=[]; failures=[]; known = known or {}
    for cik,name in MANAGERS.items():
        try:
            raw=context.external('data.sec.gov',f'/submissions/CIK{int(cik):010d}.json',agent=agent)
            pages=[raw.get('filings',{}).get('recent',{})]
            def scan_page(page):
                for i,form in enumerate(page.get('form',[])):
                    if form not in ('13F-HR','13F-HR/A'): continue
                    accepted=datetime.fromisoformat(page['acceptanceDateTime'][i].replace('Z','+00:00'))
                    period=page['reportDate'][i]
                    if accepted.tzinfo is None or accepted>now or period<'2023-01-01': continue
                    if form.endswith('/A'): amended.add(period); continue
                    if any(x[0]==period for x in selected): continue
                    selected.append((period,accepted,page['accessionNumber'][i],page['primaryDocument'][i]))
            selected=[]; amended=set()
            scan_page(pages[0])
            if len(selected)<2:
                for entry in raw.get('filings',{}).get('files',[])[:3]:
                    fname=entry.get('name','')
                    if not re.fullmatch(r'CIK\d+-submissions-\d+\.json',fname): continue
                    time.sleep(.25)
                    scan_page(context.external('data.sec.gov','/submissions/'+fname,agent=agent))
                    if len(selected)>=2: break
            for period,accepted,acc,primary in sorted(selected,reverse=True)[:2]:
                if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',acc): continue
                saved = known.get(cik+':'+acc)
                if (saved and saved['period']==period and saved.get('positions')
                        and saved['published_at']==accepted.isoformat()):
                    reports.append({**saved, 'amendment_present':period in amended or saved['amendment_present']})
                    continue
                base=f'/Archives/edgar/data/{cik}/{acc.replace("-","")}/'
                try:
                    time.sleep(.25)
                    index=context.external('www.sec.gov',base+'index.json',agent=agent)
                    names=[x['name'] for x in index['directory']['item'] if re.fullmatch(r'[\w.-]+\.xml',x['name'],re.I) and x['name']!=primary.split('/')[-1]]
                    names.sort(key=lambda n:('info' not in n.lower(),n))
                    positions=None; source=None
                    for filename in names[:4]:
                        try:
                            time.sleep(.25)
                            source='https://www.sec.gov'+base+filename
                            # Large 13F filings can exceed the default document limit.
                            rows = parse_holdings(xml(source, agent, 48_000_000))
                            if rows:
                                positions = rows
                                break
                        except (ValueError,ET.ParseError,OSError): continue
                    if positions is None: raise ValueError('No information table')
                    reports.append({'manager_cik':cik,'manager':name,'period':period,'published_at':accepted.isoformat(),
                        'accession':acc,'source_url':source,'amendment_present':period in amended,'positions':positions})
                except (RuntimeError,ValueError,KeyError,TypeError,OSError): failures.append(name+':'+period)
        except (RuntimeError,ValueError,KeyError,TypeError,OSError,IndexError): failures.append(name)
    return {'status':'partial' if failures or len(reports)<2*len(MANAGERS) else 'ok','reports':reports,'failures':failures}

def changes(reports):
    by=defaultdict(list)
    for r in reports: by[r['manager_cik']].append(r)
    out=[]
    for manager,rows in by.items():
        rows=sorted(rows,key=lambda r:r['period'],reverse=True)
        if len(rows)<2 or any(r['amendment_present'] for r in rows[:2]): continue
        a,b=rows[:2]
        # Only compare consecutive quarters; changes are not cash flows or trade dates.
        da=datetime.fromisoformat(a['period']); db=datetime.fromisoformat(b['period'])
        if not 80<=(da-db).days<=100: continue
        prev={p['cusip']:p for p in b['positions']}
        for p in a['positions']:
            q=prev.get(p['cusip'])
            if q and p['security_class']!=q['security_class']: continue
            prior=q['shares'] if q else 0
            if p['shares']==prior: continue
            out.append({**p,'manager':a['manager'],'manager_cik':manager,'period':a['period'],'published_at':a['published_at'],
                'source_url':a['source_url'],'prior_source_url':b['source_url'],'prior_shares':prior,'share_change':p['shares']-prior,
                'status':'reported_share_change_not_cash_flow_or_trade_date'})
        current={p['cusip'] for p in a['positions']}
        for q in b['positions']:
            if q['cusip'] in current: continue
            out.append({**q,'shares':0,'reported_value_usd':0,'manager':a['manager'],'manager_cik':manager,'period':a['period'],
                'published_at':a['published_at'],'source_url':a['source_url'],'prior_source_url':b['source_url'],
                'prior_shares':q['shares'],'share_change':-q['shares'],'status':'no_longer_reported_not_confirmed_sale'})
    return sorted(out,key=lambda r:abs(r['share_change']),reverse=True)

def federal_reserve(now):
    rows=[]; seen=set(); failed=[]
    for url in FED_FEEDS:
        try:
            root=xml(url,'Financial Advisor public research',2_000_000)
            for n in root.findall('.//item')[:50]:
                link=n.findtext('link') or ''
                if urlsplit(link).hostname!='www.federalreserve.gov' or link in seen: continue
                try: pub=parsedate_to_datetime(n.findtext('pubDate'))
                except (ValueError,TypeError): continue
                if pub.tzinfo is None or pub>now or pub<now-timedelta(days=90): continue
                seen.add(link)
                rows.append({'title':n.findtext('title'),'published_at':pub.isoformat(),'source_url':link,
                    'status':'official_publication_metadata_not_interpreted_statement'})
        except (OSError,ET.ParseError,ValueError): failed.append(url)
    return {'status':'partial' if failed else 'ok','events':rows,'failed_feeds':failed}


def economic_calendar(now):
    """Published release dates are schedules, not predictions or availability guarantees."""
    key=os.environ.get('FRED_API_KEY')
    if not key:
        from .public_economy import calendar
        return calendar(now)
    start=now.date(); end=start+timedelta(days=45)
    events=[]; failed=[]
    for rid,label in [(10,'Consumer Price Index'),(50,'Employment Situation'),(53,'Gross Domestic Product')]:
        try:
            raw=context.external('api.stlouisfed.org','/fred/release/dates',{'api_key':key,'file_type':'json',
                'release_id':rid,'realtime_start':start.isoformat(),'realtime_end':'9999-12-31',
                'include_release_dates_with_no_data':'true','sort_order':'asc','limit':100})
            for row in raw.get('release_dates',[]):
                day=row.get('date','')
                if start.isoformat()<=day<=end.isoformat():
                    events.append({'title':label,'date':day,'release_id':rid,'source_url':f'https://fred.stlouisfed.org/releases/calendar?rid={rid}',
                        'status':'published_schedule_subject_to_change'})
        except (RuntimeError,ValueError,KeyError,TypeError,OSError): failed.append(label)
    return {'status':'partial' if failed else 'ok','events':sorted(events,key=lambda r:r['date']),'failed':failed}
