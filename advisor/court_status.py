"""Shared, read-only court checkpoint checks. No network calls."""
import json
from datetime import timedelta
from . import v9, v11


def months(now):
    return (now.strftime('%Y-%m'), (now.date().replace(day=1) - timedelta(days=1)).strftime('%Y-%m'))


def latest(doc, month):
    v9.checked(doc)
    if doc['identity'] != dict(module='v11', key='court-health/'+month, schema=1):
        raise ValueError('Wrong court health checkpoint')
    return max(doc['rows'].values(), key=lambda r: r['collected_at'], default=None)


def read(folder, now):
    if folder is not None:
        for month in months(now):
            path = folder/'court-health'/month/'checkpoint.json'
            if path.exists():
                state = latest(json.loads(path.read_text()), month)
                if state:
                    return state
    return {}


def coverage(state, now):
    """A timeout, pending page or missed cycle cannot mean 'no cases'."""
    result = {}
    for symbol, item in state.get('companies', {}).items():
        last = item.get('last_success')
        fresh = (item['status'] == 'ok' and last and
                 timedelta(0) <= now-v11.stamp(last) <= timedelta(hours=4))
        result[symbol] = dict(status='current' if fresh else 'stale',
                              last_success=last, check=item['status'])
    return result
