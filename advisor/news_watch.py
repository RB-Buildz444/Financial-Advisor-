"""Private news metadata only. Independent of portfolio state and settlement."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from . import context

OVERLAP = timedelta(minutes=30)
KEEP = timedelta(days=7)
PAGES = 4
TOPICS = {
    'Earnings': r'earnings|guidance|profit warning|quarterly results',
    'Legal': r'fraud|lawsuit|antitrust|indictment|recall|investigation|sanctions',
    'Company': r'acquisition|merger|takeover|bankruptcy|chapter 11|trading halt|cyberattack',
    'Economy': r'fomc|federal reserve|fed rate|rate cut|rate hike|inflation|cpi|tariffs?|payrolls',
}


def instant(value):
    if not isinstance(value, str):
        raise ValueError('Missing news timestamp')
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError('Missing timezone')
    return ts.astimezone(timezone.utc)


def article(item, start, end):
    key = item['id']
    if type(key) not in (int, str) or not str(key).strip():
        raise ValueError('Invalid news ID')
    created = instant(item['created_at'])
    updated = instant(item.get('updated_at') or item['created_at'])
    if not (created <= updated <= end and start <= updated):
        raise ValueError('Article outside requested interval')
    title, symbols = item['headline'], item['symbols']
    if (not isinstance(title, str) or not title.strip() or not isinstance(symbols, list)
            or any(v is not None and not isinstance(v, str) for v in (item.get('url'), item.get('source')))):
        raise ValueError('Incomplete news metadata')
    tickers = sorted(set(context.SYMBOLS).intersection(symbols))
    if not tickers:
        raise ValueError('No tracked symbol')
    return dict(id=key, created_at=context.stamp(created), updated_at=context.stamp(updated),
                headline=' '.join(title.split()), symbols=tickers,
                source=item.get('source'), url=item.get('url'))


def fetch(start, end, token=None):
    """Read the newest pages first. Keep a fixed time range for continuation."""
    params = dict(symbols=','.join(context.SYMBOLS), start=context.stamp(start),
                  end=context.stamp(end), limit=50, sort='desc', include_content='false')
    seen, rows, invalid = set(), {}, 0
    for page in range(1, PAGES + 1):
        if token:
            params['page_token'] = token
            seen.add(token)
        data = context.request_json('/v1beta1/news', dict(params))
        if not isinstance(data, dict) or not isinstance(data.get('news'), list):
            raise ValueError('Missing article list')
        for item in data['news']:
            try:
                row = article(item, start, end)
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                invalid += 1
                continue
            key = str(row['id'])
            if key not in rows or row['updated_at'] > rows[key]['updated_at']:
                rows[key] = row
        token = data.get('next_page_token')
        if token is None or token == '':
            break
        if not isinstance(token, str) or token in seen or len(token) > 4096:
            raise ValueError('Invalid news pagination')
    return list(rows.values()), token, invalid, page


def snapshot(rows):
    items = sorted(rows, key=lambda row: row['updated_at'], reverse=True)
    return dict(articles=items, coverage_counts={
        s: sum(s in r['symbols'] for r in items) for s in context.SYMBOLS})


def merge(records, articles, now):
    added = revised = 0
    for row in articles:
        key = str(row['id'])
        old = records.get(key)
        if old and row['updated_at'] <= old['updated_at']:
            continue
        changed = not old or any(old[k] != row[k] for k in ('headline', 'symbols'))
        added += int(not old)
        revised += int(bool(old) and changed)
        records[key] = dict(row, first_seen_at=old['first_seen_at'] if old else now,
                            changed_at=now if changed else old['changed_at'])
    return added, revised


def highlights(rows, now):
    found = []
    for row in rows:
        if now - instant(row['updated_at']) > timedelta(days=4):
            continue
        for topic, pattern in TOPICS.items():
            if re.search(r'\b(?:' + pattern + r')\b', row['headline'], re.I):
                found.append(dict(topic=topic, symbols=', '.join(row['symbols']),
                                  headline=row['headline'], updated=row['updated_at'],
                                  seen=row['first_seen_at']))
                break
    return found[:15]


ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError, AttributeError)


def refresh(output, now):
    """Always check the present first. Resume at most one older window per pass."""
    path = output / 'news_watch.json'
    stamp = context.stamp(now)
    floor = now - KEEP
    previous = json.loads(path.read_text()) if path.exists() else dict(
        schema=1, through=context.stamp(now - timedelta(days=2)), records={}, pending=[])
    through = instant(previous['through'])
    if (previous['schema'] != 1 or through > now
            or instant(previous.get('checked_at', previous['through'])) > now):
        raise ValueError('Invalid news checkpoint')
    records = {k: r for k, r in previous['records'].items() if floor <= instant(r['updated_at']) <= now}
    pending = [job for job in previous['pending'] if instant(job['end']) >= floor]
    expired = len(previous['pending']) - len(pending) + int(through < floor)
    window = dict(start=context.stamp(max(floor, through - OVERLAP)), end=stamp)
    jobs = [window]
    if pending:
        jobs.append(pending.pop(0))
    added = revised = invalid = pages = failed = 0
    for idx, job in enumerate(jobs):
        try:
            rows, token, bad, count = fetch(instant(job['start']), instant(job['end']), job.get('token'))
        except ERRORS:
            failed += 1
            # Keep the original live boundary on failure. Retry expired cursors from page one.
            if idx:
                pending.append(dict(start=job['start'], end=job['end']))
            continue
        pages += count
        invalid += bad
        new, changes = merge(records, rows, stamp)
        added += new
        revised += changes
        if idx == 0:
            through = now
        if bad:
            # Retry the damaged page range before advancing its cursor.
            pending.append(job)
        elif token:
            pending.append(dict(job, token=token))
    pending = list({(j['start'], j['end'], j.get('token')): j for j in pending}.values())
    status = 'unavailable' if failed and not pages else 'partial' if (
        pending or failed or invalid or expired) else 'ok'
    last_ok = stamp if status == 'ok' else previous.get('last_complete')
    summary = dict(status=status, checked_at=stamp, last_complete=last_ok, new=added,
                   revised=revised, invalid=invalid, pending=len(pending), expired=expired, pages=pages)
    records = {k: r for k, r in records.items() if instant(r['updated_at']) >= floor}
    # Preserve the original 48-hour, 200-story input to the daily analysts.
    recent = sorted(records.values(), key=lambda r: r['updated_at'], reverse=True)
    daily = [r for r in recent if now - instant(r['updated_at']) <= timedelta(days=2)]
    data = snapshot(daily[:200])
    data.update(truncated=bool(pending) or len(daily) > 200, watch=summary,
                highlights=highlights(recent, now))
    context.atomic_json(path, dict(schema=1, through=context.stamp(through), records=records,
                                   pending=pending, **{k:v for k,v in summary.items() if k != 'pending'}))
    return dict(status=status, collected_at=stamp, cached=False, data=data)


def collect(output, now):
    try:
        return refresh(output, now)
    except ERRORS:
        # Preserve unreadable checkpoints for inspection. Do not reset history.
        return dict(status='unavailable', collected_at=context.stamp(now), cached=False)


def main(output):
    result = collect(output, datetime.now(timezone.utc))
    data = result.get('data', {})
    info = data.get('watch', {})
    status = result['status']
    lines = ['## News check', '', f"Coverage **{status}** at {result['collected_at']}",
             f"Last complete check {info.get('last_complete') or 'unknown'}", '']
    if info:
        lines.append(f"{info['new']} new, {info['revised']} revised, {info['pending']} pending windows, "
                     f"{info['invalid']} invalid records, {info['expired']} expired windows.")
        lines.extend(['', 'Recent keyword matches for review only. Cached headlines may be incomplete.', ''])
        for row in data['highlights']:
            # Indented code keeps provider text inert in the private Actions summary.
            lines.append(f"    {row['updated']}  {row['topic']}  {row['symbols']}  {row['headline'][:300]}")
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as file:
            file.write('\n'.join(lines)+'\n')
    print('News check', status, 'new', info.get('new'), 'revised', info.get('revised'))
    if status != 'ok':
        print('::warning::News coverage incomplete. See private news checkpoint and run summary.')
    if status == 'unavailable':
        raise SystemExit(1)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
