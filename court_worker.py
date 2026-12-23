"""Public, bounded CourtListener-only worker. No private or portfolio inputs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

from advisor import court_status, v8, v11, v11_expand as expand, v11_quality as quality
from collect_v11 import Fetch, DeferredSource, load

SEARCH = 'https://www.courtlistener.com/api/rest/v4/search/'
DAY = timedelta(days=1)


def live_job(symbols, now, previous):
    name = '+'.join(symbols)
    old = previous.get('live', {}).get(name, {})
    if old.get('pending'):
        return old['pending']
    last = old.get('last_success')
    # Dates are inclusive. Revisit the last filing day for late indexing.
    start = date.fromisoformat(old['through']) if old.get('through') else (
        v11.stamp(last).date() if last else now.date()-6*DAY)
    end = min(now.date(), start+6*DAY)
    terms = ' OR '.join('caseName:"'+v11.COMPANIES[s][0]+'"' for s in symbols)
    return dict(name=name, symbols=symbols, term='('+terms+')', start=str(start), end=str(end))


def extra_jobs(now, issuers, previous, legacy, records):
    """Rotate one spare slot, retaining failed windows across day changes."""
    queue = list(previous.get('queue', []))
    if 'planned_day' not in previous:
        # Existing core searches are covered by the new paired scans.
        prior = max((r for r in legacy if 'court_pending' in r),
                    key=lambda r: r['collected_at'], default={})
        for item in prior.get('court_pending', []):
            symbol = item['name'].removeprefix('courtlistener_')
            if symbol in expand.BASE:
                continue
            job = dict(name=item['name'], term=item['query'].split(' filedAfter:')[0],
                       start=item.get('start', str(now.date()-6*DAY)),
                       end=item.get('end', str(now.date())))
            queue.append(job)
    if previous.get('planned_day') != str(now.date()):
        start, end, topic = expand.backfill_window(now)
        core = expand.rotating_symbols(issuers, now)
        follow = quality.followup_symbol(records, set(expand.BASE), now)
        optional = expand.discovery_symbols(issuers, now)
        if follow and (now.date().toordinal()%2 == 0 or not optional):
            optional = [follow]
        queue.append(dict(name='supreme_court', term=topic, start=str(now.date()-6*DAY), end=str(now.date())))
        for s in optional:
            queue.append(dict(name='courtlistener_'+s, term='"'+v11.COMPANIES[s][0]+'"',
                              start=str(now.date()-6*DAY), end=str(now.date())))
        queue.append(dict(name='historical_court', term='"'+v11.COMPANIES[core[0]][0]+'"',
                          start=str(start), end=str(end)))
    return list({v11.digest(j): j for j in queue}.values())


def params(job):
    opinion = job['name'] == 'supreme_court'
    window = '['+job['start']+' TO '+job['end']+']'
    dates = 'dateFiled:'+window
    if not opinion:
        dates = '('+dates+' OR entry_date_filed:'+window+')'
    result = dict(q=job['term']+' AND '+dates, type='o' if opinion else 'r', order_by='dateFiled desc')
    if opinion:
        result['court'] = 'scotus'
    result.update(job.get('page', {}))
    return result


def continuation(url):
    # Only extract the pagination parameter. Never follow a provider-supplied URL.
    parts = urlsplit(v11.safe_url('courtlistener', url))
    if parts.path != urlsplit(SEARCH).path:
        raise ValueError('Wrong pagination endpoint')
    query = parse_qs(parts.query)
    for key in ('cursor', 'page'):
        value = query.get(key, [''])[0]
        if value and len(value) <= 2048 and (key == 'cursor' or value.isdecimal()):
            return {key: value}
    raise ValueError('Missing pagination parameter')


def fetch_page(job, now, token):
    # Per-thread opener and exactly one request. All retries wait for another run.
    f = Fetch(budget=1, now=now)
    started = monotonic()
    result = dict(name=job['name'])
    rows = []
    try:
        raw = f.json(SEARCH+'?'+urlencode(params(job)), 'courtlistener',
                     {'Authorization':'Token '+token, 'Accept':'application/json'})
        if not isinstance(raw.get('results'), list):
            raise ValueError('Missing results')
        parser = expand.opinion_rows if job['name'] == 'supreme_court' else v11.court
        records, count, bad = parser(raw, now)
        for row in records:
            if job['start'] <= (row.get('published_date') or '') <= job['end']:
                if job['name'] == 'historical_court':
                    row['collection_mode'] = 'historical_backfill'
                rows.append(row)
        result.update(status='partial' if bad else 'ok', received=count, invalid=bad)
        if not bad and raw.get('next'):
            page = continuation(raw['next'])
            if page == job.get('page'):
                raise ValueError('Repeated page')
            result.update(status='more_pages', page=page)
    except DeferredSource as exc:
        result.update(status=exc.reason, retry_at=exc.retry_at)
    except HTTPError as exc:
        result.update(status='http_error', code=exc.code)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result.update(status=type(exc).__name__, phase=getattr(f, 'court_error_phase', 'parse'))
    result['seconds'] = round(monotonic()-started, 2)
    return result, rows


def cycle(now, token, previous, queue, fetch=fetch_page):
    symbols = sorted(expand.BASE)
    jobs = [live_job(symbols[i:i+2], now, previous) for i in range(0,len(symbols),2)]
    queue = list(queue)
    if queue:
        jobs.append(queue.pop(0))
    until = previous.get('retry_at')
    blocked = bool(until and v11.stamp(until) > now)
    if not blocked:
        until = None
    current = dict(collected_at=now.isoformat(), planned_day=str(now.date()), live={},
                   companies={}, attempts=0, queue=queue, checks=[])
    fresh = []
    stopped = 'cooldown' if blocked else None
    if not token:
        stopped = 'not_configured'
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0, len(jobs), 2):
            batch = jobs[i:i+2]
            if stopped or current['attempts']+len(batch) > Fetch.LIMITS['courtlistener']:
                replies = [(dict(name=j['name'], status=stopped or 'deferred'), []) for j in batch]
            else:
                current['attempts'] += len(batch)
                replies = list(pool.map(lambda j: fetch(j, now, token), batch))
            for job, (check, rows) in zip(batch, replies):
                fresh.extend(rows)
                current['checks'].append(check)
                if check.get('retry_at'):
                    until = max(until or '', check['retry_at'])
                    stopped = 'cooldown'
                if check.get('code') in (401,403):
                    stopped = 'auth_error'
                if check.get('page'):
                    job = dict(job, page=check['page'])
                if 'symbols' not in job:
                    if check['status'] != 'ok':
                        queue.append(job)
                    continue
                name = job['name']
                old = previous.get('live', {}).get(name, {})
                last = old.get('last_success')
                through = old.get('through')
                status = check['status']
                pending = job
                if status == 'ok':
                    end = date.fromisoformat(job['end'])
                    pending = None
                    through = job['end']
                    last = now.isoformat()
                    if end < now.date():
                        status = 'catching_up'
                current['live'][name] = dict(last_success=last, through=through, pending=pending)
                for s in job['symbols']:
                    current['companies'][s] = dict(status=status, last_success=last)
    current['retry_at'] = until
    return current, fresh


def save(doc, archive):
    doc['checksum'] = v8.digest(doc['rows'])
    archive.put(doc)


def run(now, folder):
    month, prior = court_status.months(now)
    state, store, _ = load('court-health/'+month, True, folder)
    previous = court_status.latest(state, month)
    if not previous:
        old, _, _ = load('court-health/'+prior, True, folder)
        previous = court_status.latest(old, prior) or {}
    if previous and v11.stamp(previous['collected_at']) >= now:
        raise ValueError('Court checkpoint is newer than run')
    legacy = []
    if not previous:
        for key in (month, prior):
            old, _, _ = load('quality/'+key, True, folder)
            legacy.extend(old['rows'].values())
        until = Fetch(now=now, previous_health=legacy).cooldowns.get('courtlistener')
        if until:
            previous = dict(retry_at=until.isoformat())
    events, journal, _ = load(month, True, folder)
    registry = {}
    issuers = expand.configure_registry(Fetch(now=now), registry, bool(os.getenv('SEC_USER_AGENT')))
    queue = extra_jobs(now, issuers, previous, legacy, list(events['rows'].values()))
    current, rows = cycle(now, os.getenv('COURTLISTENER_API_TOKEN'), previous, queue)
    # Commit immutable revisions before recording a successful time or next page.
    before = len(events['rows'])
    for row in rows:
        events['rows'].setdefault(row['revision'], row)
    if len(events['rows']) != before:
        save(events, journal)
    state['rows'][now.isoformat()] = current
    save(state, store)
    stale = sum(x['status']=='stale' for x in court_status.coverage(current, now).values())
    print('CourtListener attempts',current['attempts'],'new revisions',len(events['rows'])-before,
          'stale companies',stale,'queued extras',len(current['queue']), flush=True)
    for item in current['checks']:
        print(item['name'], item['status'], item.get('seconds'), item.get('code'), flush=True)
    if stale or current['queue']:
        print('::warning::Court coverage incomplete. Cached records retained. Unfinished work queued.')
    return current


if __name__ == '__main__':
    if os.environ.get('GITHUB_REPOSITORY') != 'RB-Buildz444/Financial-Advisor-':
        raise SystemExit('Public collector repository required')
    with tempfile.TemporaryDirectory() as tmp:
        run(datetime.now(timezone.utc), Path(tmp))
