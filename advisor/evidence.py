"""Read-only input adapters for the private, prospective signal experiment."""
import json
from collections import defaultdict
from datetime import timedelta
from statistics import mean
from . import context, data, v4, v9, v11, v11_quality

# Direction is a hypothesis about relative performance. Strength is a fixed
# rule weight, never a calibrated probability or a finding of wrongdoing.
FAMILIES = ('legal', 'insider', 'institutional', 'relationship', 'filing', 'statement')
FLOW = {'insider_disclosure': 'insider', 'institutional_issuer_candidate': 'institutional'}
ADVERSE = {'enforcement', 'bankruptcy', 'fraud', 'recall', 'class_action', 'antitrust'}
NOTES = {
    'insider': ('Reported ownership change may reflect conviction.', 'Sales may be routine diversification.'),
    'institutional': ('Reported share changes may indicate demand.', 'Holdings are delayed and issuer matching is tentative.'),
    'legal': ('Potential claims or operating costs could reduce earnings.', 'A title match does not establish a company role or liability.'),
    'relationship': ('A disruption could spread through a reviewed business link.', 'The actual exposure may be immaterial.'),
    'filing': ('Test lower exposure around material filings.', 'An announcement could be favorable.'),
    'statement': ('Test lower exposure around reviewed statements.', 'A statement alone has no verified direction.'),
}


def archive(folder, now):
    """Only parse checked data shards. Never import or execute archive files."""
    if folder is None:
        return [], 'not_configured'
    rows = []
    cursor = now.date().replace(day=1)
    found = []
    for _ in range(6):
        month = cursor.strftime('%Y-%m')
        path = folder / month / 'checkpoint.json'
        cursor = (cursor - timedelta(days=1)).replace(day=1)
        if not path.exists():
            continue
        doc = v9.checked(json.loads(path.read_text()))
        if doc['identity'] != {'module': 'v11', 'key': month, 'schema': 1}:
            raise ValueError('Mismatched legal archive')
        found.append(month)
        for key, row in doc['rows'].items():
            if key != row['revision']:
                raise ValueError('Mismatched legal revision')
            seen = v11.stamp(row['first_seen_at'])
            if seen <= now and set(row['direct_candidates']).intersection(context.STOCKS):
                v11.safe_url(row['source'], row['source_url'])
                rows.append(row)
    return list(v11_quality.earliest(rows).values()), found or 'no_recent_shards'


def signals(snapshot, legal, now):
    """Deduplicate sources and keep conflicting evidence visible."""
    out = {}
    reviewed = snapshot.get('market_intelligence', {}).get('reviewed_evidence', {})
    links = v11.reviewed_edges(reviewed, now)

    def add(s, family, url, published, effect, confidence, **detail):
        if s not in context.STOCKS or not v4.valid_url(url) or not published:
            return
        if not timedelta(0) <= now - published <= timedelta(days=7):
            return
        key = v4.identifier(s, family, url, effect, detail.get('via'))
        reason, objection = NOTES[family]
        out[key] = dict(id=key, symbol=s, family=family, source_url=url,
                        published_at=published.isoformat(), effect=effect,
                        confidence=confidence, mechanism=reason, counterargument=objection, **detail)

    for row in snapshot.get('v4', {}).get('opportunities', []):
        for item in row['evidence']:
            published = v4.timestamp(item.get('published_at'))
            kind = item['kind']
            if kind in FLOW and item['direction'] in ('increase', 'decrease'):
                weight = 1 if kind == 'insider_disclosure' else .5
                add(row['symbol'], FLOW[kind], item['source_url'], published,
                    weight if item['direction'] == 'increase' else -weight,
                    'direct_disclosure' if weight == 1 else 'tentative_issuer_match',
                    detail=item.get('detail'))
            elif kind == 'official_material_event':
                add(row['symbol'], 'filing', item['source_url'], published, -.25, 'filing_metadata')
    for row in reviewed.get('statements', []):
        if row.get('reviewed') is True and row.get('person') and row.get('evidence'):
            add(row['symbol'], 'statement', row['source_url'], v4.timestamp(row['published_at']),
                -.25, 'human_reviewed', person=row['person'])
    for row in legal:
        seen = v11.stamp(row['first_seen_at'])
        if seen > now or row.get('collection_mode') == 'historical_backfill':
            continue
        day = v11_quality.day(row)
        published = v4.timestamp(row.get('published_at') or (day + 'T00:00:00Z' if day else None))
        if not published or published > seen or not ADVERSE.intersection(row['topics']):
            continue
        for s in row['direct_candidates']:
            if not row.get('match_evidence', {}).get(s, {}).get('title_aliases'):
                continue
            add(s, 'legal', row['source_url'], published, -.5, 'title_match_unreviewed',
                event=row['id'], topics=row['topics'], first_seen_at=seen.isoformat())
            for link in links:
                if link['from_symbol'] == s and v11.stamp(link['published_at']) <= seen:
                    add(link['to_symbol'], 'relationship', row['source_url'], published,
                        -.25, 'reviewed_link_unverified_impact', via=s, link=link,
                        event=row['id'], first_seen_at=seen.isoformat())
    return [out[k] for k in sorted(out)]


def historical(rows, history):
    """Exploratory analogues only. Never supplied to the decision function."""
    groups = defaultdict(dict)
    first = history['SPY'][0]['date']
    sectors = {s:{b['date']:b['c'] for b in history[s]}
               for s in set(v11.SECTORS.values()) if s in history}
    for row in rows:
        day = v11_quality.day(row)
        if not day or day < first:
            continue
        # Conservatively wait until after the publication calendar day.
        event = dict(row, first_seen_at=day + 'T23:59:59Z')
        for s, horizons in v11.study(event, history).items():
            for n, outcome in horizons.items():
                if outcome['status'] != 'descriptive_only':
                    continue
                a, b = outcome['baseline'], outcome['end']
                sector = v11.SECTORS.get(s)
                relative = None
                if sector in history:
                    prices = sectors[sector]
                    relative = outcome['return_'] - (prices[b] / prices[a] - 1)
                for topic in row['topics']:
                    groups[s, topic, int(n)][a, b] = (outcome['excess'], relative)
    results = []
    for (symbol, topic, horizon), observations in sorted(groups.items()):
        end, samples = '', []
        for (a, b), pair in sorted(observations.items()):
            if a > end:
                samples.append(pair)
                end = b
        sector = [r for _, r in samples if r is not None]
        results.append(dict(symbol=symbol, topic=topic, sessions=horizon, windows=len(samples),
                            mean_excess_spy=mean(r for r, _ in samples),
                            sector_proxy=v11.SECTORS.get(symbol),
                            mean_excess_sector=mean(sector) if sector else None,
                            positive_fraction=mean(r > 0 for r, _ in samples),
                            status='small_sample' if len(samples)<30 else 'descriptive_only'))
    return results


def observed_events(journal):
    """Build event analogues from already frozen evidence across all families."""
    first = {}
    for entry in journal:
        p = entry['decision']
        for x in p['evidence']:
            first.setdefault(x['id'], (p['observed_at'], x))
    for observed, x in first.values():
        day = v11.stamp(observed).astimezone(data.ET).date().isoformat()
        direction = 'increase' if x['effect']>0 else 'decrease'
        topic = x['family']
        if topic in ('insider','institutional'):
            topic += '_'+direction
        yield dict(direct_candidates=[x['symbol']], topics=[topic],
                   published_date=day, first_seen_at=observed)
