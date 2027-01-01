"""Keyless current observations and published schedules. Never provide historical signals."""
import csv
import io
import math
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from .data import ET


def read(url):
    with urlopen(Request(url, headers={'User-Agent': 'FinancialAdvisorResearch/12.1'}), timeout=10) as r:
        raw = r.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Unexpected economic response size')
    return raw.decode('utf-8-sig')


def latest(now, series):
    cutoff = now.astimezone(ET).date() - timedelta(days=1)
    start = cutoff - timedelta(days=400)
    result = {}
    for name in series:
        url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?' + urlencode(
            dict(id=name, cosd=start.isoformat(), coed=cutoff.isoformat()))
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
            observations = [dict(date=d.isoformat(), value=values[d]) for d in sorted(values, reverse=True)[:8]]
            days = 10 if name in ('DFF','DGS10') else 75
            fresh = bool(values) and (cutoff-max(values)).days <= days
            result[name] = dict(status='ok' if fresh else 'stale', observations=observations, source_url=url)
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            result[name] = dict(status='unavailable', observations=[])
    good = sum(r['status']=='ok' for r in result.values())
    return dict(status='ok' if good == len(series) else 'partial' if good else 'unavailable',
                series=result, source='FRED public CSV', vintage=None, as_of=cutoff.isoformat(),
                note='Current revisions only. Excluded from historical decisions.')


CALENDARS = {
    'https://www.bls.gov/schedule/news_release/bls.ics': {
        'Consumer Price Index': 10, 'Employment Situation': 50},
    'https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics': {
        'Gross Domestic Product': 53},
}


def calendar(now):
    start = now.astimezone(ET).date()
    events, failed = {}, []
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
        failed.extend(sorted(set(releases)-found))
    return dict(status='ok' if not failed else 'partial' if events else 'unavailable',
                events=[events[k] for k in sorted(events)], failed=failed, source='BLS and BEA calendars')
