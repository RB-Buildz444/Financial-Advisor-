"""Keyless current observations and published schedules. Never provide historical signals."""
import csv
import io
import json
from xml.etree import ElementTree as XML
import math
import re
from datetime import date, datetime, timedelta
from urllib.request import Request, urlopen
from .data import ET


def read(url):
    with urlopen(Request(url, headers={'User-Agent': 'FinancialAdvisorResearch/12.1'}), timeout=10) as r:
        raw = r.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Unexpected economic response size')
    return raw.decode('utf-8-sig')



def agency(name, cutoff):
    """Official current data if the public CSV is offline. Keep its provenance."""
    if name in ('CPIAUCSL', 'UNRATE'):
        code = {'CPIAUCSL':'CUSR0000SA0', 'UNRATE':'LNS14000000'}[name]
        url = 'https://api.bls.gov/publicAPI/v2/timeseries/data/'+code
        result = json.loads(read(url))
        series = result['Results']['series'][0]
        if result['status']!='REQUEST_SUCCEEDED' or series['seriesID']!=code:
            raise ValueError('Unexpected labor series')
        rows = [(date(int(r['year']),int(r['period'][1:]),1),float(r['value'])) for r in series['data']
                if re.fullmatch(r'M(0[1-9]|1[0-2])', r['period']) and r['value'] not in ('-', '.')]
        source = 'BLS '+code
    elif name == 'DFF':
        url = 'https://markets.newyorkfed.org/api/rates/unsecured/effr/last/20.json'
        rows = [(date.fromisoformat(r['effectiveDate']),float(r['percentRate']))
                for r in json.loads(read(url))['refRates'] if r['type']=='EFFR']
        source = 'New York Fed EFFR, business days only'
    elif name == 'DGS10':
        year = (cutoff-timedelta(days=14)).year
        url = ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml'
               '?data=daily_treasury_yield_curve&field_tdr_date_value='+str(year))
        raw = read(url)
        if '<!DOCTYPE' in raw.upper() or '<!ENTITY' in raw.upper():
            raise ValueError('Invalid Treasury response')
        rows = []
        for item in XML.fromstring(raw).iterfind('.//{*}properties'):
            value = item.findtext('{*}BC_10YEAR')
            if value:
                rows.append((date.fromisoformat(item.findtext('{*}NEW_DATE')[:10]),float(value)))
        source = 'US Treasury 10-year par yield'
    else:
        raise ValueError('Unknown macro series')
    values = {d:v for d,v in rows if d<=cutoff and math.isfinite(v)}
    if not values:
        raise ValueError('Empty release')
    return values, source, url


def latest(now, series):
    cutoff = now.astimezone(ET).date() - timedelta(days=1)
    start = cutoff - timedelta(days=400)
    result = {}
    for name in series:
        url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+name
        source = 'FRED public CSV'
        try:
            rows = csv.DictReader(io.StringIO(read(url)))
            values = {}
            if rows.fieldnames not in (['observation_date', name], ['DATE', name]):
                raise ValueError('Unexpected series')
            for row in rows:
                day = date.fromisoformat(row[rows.fieldnames[0]])
                if start <= day <= cutoff and row[name] not in ('', '.'):
                    value = float(row[name])
                    if not math.isfinite(value) or day in values:
                        raise ValueError('Invalid observation')
                    values[day] = value
            if not values:
                raise ValueError('No observations')
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            try:
                values, source, url = agency(name, cutoff)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, XML.ParseError) as exc:
                result[name] = dict(status='unavailable', observations=[], reason=type(exc).__name__)
                continue
        observations = [dict(date=d.isoformat(), value=values[d]) for d in sorted(values, reverse=True)[:8]]
        days = 10 if name in ('DFF','DGS10') else 75
        fresh = (cutoff-max(values)).days <= days
        result[name] = dict(status='ok' if fresh else 'stale', observations=observations, source=source, source_url=url)
    good = sum(r['status']=='ok' for r in result.values())
    return dict(status='ok' if good == len(series) else 'partial' if good else 'unavailable',
                series=result, source=', '.join(sorted({r['source'] for r in result.values() if 'source' in r})) or 'unavailable', vintage=None, as_of=cutoff.isoformat(),
                note='Current revisions only. Excluded from historical decisions.')


CALENDARS = {
    'https://www.bls.gov/schedule/news_release/bls.ics': {
        'Consumer Price Index': 10, 'Employment Situation': 50},
    'https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics': {
        'Gross Domestic Product': 53},
}


# Date-only BLS schedules reviewed January 1, 2027. Live revisions take precedence.
# Only fill a missing series, and never extrapolate beyond published dates.
BLS_BACKUP = {
    10: ('cpi', (13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10)),
    50: ('empsit', (8, 5, 5, 2, 7, 4, 2, 6, 3, 8, 5, 3)),
}


def calendar(now):
    start = now.astimezone(ET).date()
    events, failed, backup = {}, [], []
    for url, releases in CALENDARS.items():
        found = set()
        try:
            body = re.sub(r'\r?\n[ \t]', '', read(url))
            for block in re.findall(r'BEGIN:VEVENT(.*?)END:VEVENT', body, re.S):
                fields = {}
                for line in block.splitlines():
                    key, _, value = line.partition(':')
                    fields[key.split(';')[0]] = value.strip()
                if fields.get('STATUS') == 'CANCELLED':
                    continue
                name = fields.get('SUMMARY', '').removeprefix('The ')
                if name.startswith('GDP ('):
                    name = 'Gross Domestic Product'
                raw = fields.get('DTSTART', '')
                if not re.fullmatch(r'\d{8}(?:T\d{6}Z?)?', raw):
                    continue
                day = datetime.fromisoformat(raw)
                d = day.astimezone(ET).date() if day.tzinfo else day.date()
                if not start <= d <= start+timedelta(days=45):
                    continue
                for title, rid in releases.items():
                    if name.startswith(title) and not name.startswith(title+' by State'):
                        events[d, rid] = dict(title=title, date=d.isoformat(), release_id=rid,
                                              source_url=url, status='published_schedule_subject_to_change')
                        found.add(title)
        except (OSError, ValueError, TypeError):
            pass
        for title in sorted(set(releases)-found):
            rid = releases[title]
            used = False
            if rid in BLS_BACKUP and start >= date(2027, 1, 1):
                filename, schedule = BLS_BACKUP[rid]
                for month, number in enumerate(schedule, 1):
                    day = date(2027, month, number)
                    if start <= day <= start+timedelta(days=45):
                        events[day, rid] = dict(title=title, date=day.isoformat(), release_id=rid,
                            source_url=f'https://www.bls.gov/schedule/news_release/{filename}.htm',
                            status='BLS schedule saved 2027-01-01, subject to change')
                        used = True
            if used:
                backup.append(title)
            if not used or start+timedelta(days=45)>date(2027,12,31):
                failed.append(title)
    return dict(status='ok' if not failed else 'partial' if events else 'unavailable',
                events=[events[k] for k in sorted(events)], failed=failed, backup=backup, source='BLS and BEA calendars')
