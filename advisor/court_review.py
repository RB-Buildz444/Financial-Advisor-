"""Local review of the public archive. Never send the private ranking upstream."""
from datetime import timedelta
from . import context, court_status, evidence, v11


def priorities(state, watchlist):
    accounts = [state, *state.get('capital_tiers', {}).get('accounts', {}).values()]
    held = set()
    for item in accounts:
        account = item.get('account', {})
        held.update(s for s, amount in account.get('positions', {}).items() if amount > 0)
        if 'positions' not in account and account.get('holding', 0) > 0:
            held.add(account.get('asset'))
    watched = {s.strip().upper() for s in watchlist.split(',') if s.strip()} or set(context.STOCKS)
    watched.update(state.get('watchlist', []))
    # ETFs are not issuer-level coverage. Avoid inferring constituent exposure.
    return {symbol: label for label, symbols in (
        ('holding', held), ('watchlist', watched-held), ('other', set(context.STOCKS)-held-watched))
        for symbol in sorted(symbols & set(context.STOCKS))}


def review(folder, now, state, watchlist=''):
    priority = priorities(state or {}, watchlist)
    try:
        snapshot = court_status.read(folder, now)
        if snapshot and v11.stamp(snapshot['collected_at']) > now:
            raise ValueError('Future checkpoint')
        coverage = court_status.coverage(snapshot, now)
    except (ValueError, TypeError, AttributeError, OSError, KeyError):
        snapshot, coverage = {}, {}
    try:
        rows, _ = evidence.archive(folder, now)
    except (ValueError, TypeError, AttributeError, OSError, KeyError):
        # A damaged archive must never look like a completed check.
        rows, coverage = [], {}
    companies = []
    for symbol, label in priority.items():
        status = coverage.get(symbol, dict(status='stale', check='unavailable', last_success=None))
        companies.append(dict(symbol=symbol, priority=label, **status))
    matches = []
    for row in rows:
        if row['source'] != 'courtlistener':
            continue
        historical = row.get('collection_mode') == 'historical_backfill'
        if not historical and now-v11.stamp(row['first_seen_at']) > timedelta(days=7):
            continue
        symbol = next((s for s in priority if s in row['direct_candidates']), None)
        if symbol:
            matches.append(dict(symbol=symbol, priority='historical' if historical else priority[symbol],
                                title=row['title'], url=row['source_url'], seen=row['first_seen_at']))
    matches.sort(key=lambda x: x['seen'], reverse=True)
    matches.sort(key=lambda x: ('holding','watchlist','other','historical').index(x['priority']))
    return dict(as_of=now.isoformat(), last_cycle=snapshot.get('collected_at'), companies=companies,
                stale=[r['symbol'] for r in companies if r['status']=='stale'],
                pending_extras=len(snapshot.get('queue', [])), matches=matches[:30])
