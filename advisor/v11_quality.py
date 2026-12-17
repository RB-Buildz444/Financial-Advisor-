"""V11.9.1 conservative public research quality, no execution or promotion."""
import re, math
from collections import Counter, defaultdict
from datetime import date, timedelta
from urllib.parse import urlsplit
from . import v11

def day(row):
    return row.get('published_date') or (row.get('published_at') or '')[:10] or None

def earliest(rows):
    out={}
    for r in sorted(rows,key=lambda r:(r['first_seen_at'],r['revision'])):
        out.setdefault(r['id'],r)
    return out

def entity_checks(row,issuers):
    """Current directory corroborates identity, not participation, liability or historic ticker."""
    aliases=v11.matching_aliases(row['title'])
    out=[]
    for s in row['direct_candidates']:
        entry=issuers.get(s,{})
        recorded=row.get('match_evidence',{}).get(s,{})
        hits=recorded.get('title_aliases',aliases.get(s,[]))
        official=v11.norm(entry.get('name',''))
        full=bool(official and official in hits and len(official.split())>=2)
        # Distinguish exact legal names, known aliases and body-only legacy matches.
        level=('current_directory_exact_title' if full else
               'title_alias_current_directory' if hits and entry else
               'title_alias_unverified_directory' if hits else
               'detail_only_unreviewed' if recorded.get('matched_aliases') else 'legacy_match_unreviewed')
        out.append(dict(symbol=s,cik=entry.get('cik'),matched_title_aliases=hits,status=level,
            historical_identity_verified=False,party_role_verified=False))
    return out

def duplicate_candidates(rows):
    """Exact normalized title + publication day + overlapping entity, never destructive merging."""
    buckets=defaultdict(list); groups=[]
    for r in rows:
        d=day(r); title=v11.norm(r['title'])
        if d and len(title.split())>=5 and r['direct_candidates']:
            buckets[d,title].append(r)
    for (d,title),rs in sorted(buckets.items()):
        if len(rs)<2:continue
        by_symbol=defaultdict(list)
        for r in rs:
            for s in r['direct_candidates']:by_symbol[s].append(r)
        seen=set()
        for s,rr in sorted(by_symbol.items()):
            ids=tuple(sorted({r['id'] for r in rr}))
            if len(ids)<2 or ids in seen:continue
            seen.add(ids)
            groups.append(dict(group_id=v11.digest([d,title,ids]),event_ids=list(ids),
                source_families=sorted({r['source'] for r in rr}),publication_date=d,
                status='possible_duplicate_review_required',independent_confirmation=False))
    return groups

def case_key(r):
    if r['source']!='courtlistener' or not r.get('case_id'):return None
    key=str(r['case_id'])
    if key.isdigit():return key
    m=re.match(r'^/docket/(\d+)(?:/|$)',urlsplit(key).path)
    return m.group(1) if m else None

def case_stage(row):
    """A title mention is not a ruling or proof of a legal outcome."""
    if row['stage']!='docket_update':return row['stage']
    title=row['title'].partition(' — ')[2].lower()
    for pat,name in [(r'notice of appeal|petition for certiorari','appeal_mentioned'),
                     (r'motion to dismiss','dismissal_motion_mentioned'),
                     (r'order.{0,60}dismiss|judgment of dismissal','dismissal_order_mentioned'),
                     (r'settlement|consent decree','settlement_mentioned'),
                     (r'judgment|verdict|order','order_or_judgment_mentioned'),
                     (r'complaint|petition','filing_mentioned')]:
        if re.search(pat,title):return name
    return 'docket_update'

def case_timelines(rows):
    cases=defaultdict(dict); first=earliest(rows)
    for r in sorted(rows,key=lambda r:(r['first_seen_at'],r['revision'])):
        k=case_key(r)
        if k:cases[k][r['id']]=r
    out=[]
    for k,rr in sorted(cases.items()):
        ordered=sorted(rr.values(),key=lambda r:(day(r) or r['first_seen_at'][:10],r['first_seen_at'],r['id']))
        out.append(dict(case_id=k,source='courtlistener',symbols=sorted({s for r in ordered for s in r['direct_candidates']}),
            events=[dict(event_id=r['id'],revision=r['revision'],date=day(r),first_seen_at=first[r['id']]['first_seen_at'],
                         title=r['title'],source_url=r['source_url'],stage=case_stage(r)) for r in ordered],
            coverage='observed_metadata_only_not_complete_docket',outcome_verified=False))
    return out

def followup_symbol(rows,exclude,now,previous=()):
    """One additional issuer scan, chosen from recently observed cases, not an assumed outcome."""
    candidates={}
    for r in rows:
        if not case_key(r) or r.get('collection_mode')=='historical_backfill':continue
        seen=v11.stamp(r['first_seen_at'])
        if seen<now-timedelta(days=90):continue
        for s in r['direct_candidates']:
            if s not in exclude and s in v11.COMPANIES:
                candidates[s]=max(candidates.get(s,seen),seen)
    last={}
    for run in previous:
        for s in candidates:
            h=run.get('sources',{}).get('courtlistener_'+s,{})
            if h.get('status') in ('ok_bounded','empty_response','partial_parse'):
                stamp=v11.stamp(run['collected_at'])
                last[s]=max(last.get(s,stamp),stamp)
    candidates={s:d for s,d in candidates.items() if s not in last or now-last[s]>=timedelta(days=3)}
    return min(candidates,key=lambda s:(last.get(s,candidates[s]-timedelta(days=365)),s)) if candidates else None

def health_audit(health,fresh,now,previous=()):
    dates=defaultdict(list)
    for r in fresh:
        if day(r):dates[r['source']].append(day(r))
    out={}
    for name,h in sorted(health.items()):
        status=h.get('status','unknown')
        source='courtlistener' if name.startswith('courtlistener_') or name=='supreme_court' else 'federal_register' if name.startswith('agency_') or name=='historical_federal_register' else 'fda' if name.startswith('fda_') else name
        last=next((p['collected_at'] for p in sorted(previous,key=lambda p:p['collected_at'],reverse=True)
                   if p.get('sources',{}).get(name,{}).get('status') in ('ok_bounded','ok_current_directory','empty_response')),None)
        latest=max(dates.get(source,[]),default=None)
        old=bool(latest and (now.date()-date.fromisoformat(latest)).days>30 and not name.startswith('historical'))
        out[name]=dict(status=status,attention=status in ('unavailable','partial_parse','partial','not_configured','unknown','deferred') or old,
            last_success_at=now.isoformat() if status in ('ok_bounded','ok_current_directory','empty_response') else last,
            newest_retained_family_date=latest,older_than_30_days=old,
            empty_is_not_outage=status=='empty_response',coverage='bounded_source_family_not_exhaustive')
    return out

def evidence_quality(rows,issuers,groups,assessments):
    duplicate_ids={i for g in groups for i in g['event_ids']}
    out=[]
    for r in rows:
        entities=entity_checks(r,issuers)
        title_hits=sum(x['status'] in ('current_directory_exact_title','title_alias_current_directory') for x in entities)
        # Metadata completeness, not probability of truth, independence or return.
        score=30+20*bool(day(r))+20*bool(title_hits)+10*bool(r.get('topics'))+10*bool(r.get('case_id'))+10*bool(r.get('published_at'))
        a=assessments[r['id']]
        out.append(dict(event_id=r['id'],revision=r['revision'],metadata_score=score,
            score_type='heuristic_metadata_completeness_not_calibrated_accuracy',
            entities=entities,possible_duplicate=r['id'] in duplicate_ids,corroboration_verified=False,
            exposure=dict(direct=entities,reviewed_relationship_candidates=[x for x in a['indirect_candidates'] if x.get('source_url')],
                          sector_proxies=[x for x in a['indirect_candidates'] if not x.get('source_url')],
                          mechanisms=a['channels'],amount_usd=None,direction=None),
            human_review_required=True,promotion_authorized=False))
    return out

def market_observations(rows,history,now):
    """Immutable derived first-seen observations, no raw bars or retroactive predictions."""
    if not history.get('SPY'):return []
    out=[]
    for r in earliest(rows).values():
        if r.get('collection_mode')=='historical_backfill' or not day(r):continue
        first=v11.stamp(r['first_seen_at'])
        if first.date()<date(2026,12,17) or (first.date()-date.fromisoformat(day(r))).days not in range(8):continue
        for symbol,horizons in v11.study(r,history).items():
            for n,z in horizons.items():
                if z.get('status')!='descriptive_only' or z['end']>=now.date().isoformat():continue
                out.append(dict(event_id=r['id'],symbol=symbol,horizon=int(n),first_seen_at=r['first_seen_at'],
                    topics=r['topics'],baseline=z['baseline'],end=z['end'],excess=z['excess'],
                    return_=z['return_'],benchmark=z['benchmark'],status='descriptive_only',
                    promotion_authorized=False))
    return out

def topic_summary(observations):
    """Descriptive samples with unique event/issuer/horizon; no causal inference."""
    groups=defaultdict(dict)
    for o in observations:
        for t in o['topics']:
            groups[t,o['horizon']][o['event_id'],o['symbol']]=o['excess']
    return [dict(topic=t,horizon=n,n=len(v),mean_excess=sum(v.values())/len(v),
                 positive_fraction=sum(x>0 for x in v.values())/len(v),
                 status='small_sample' if len(v)<30 else 'descriptive_only_not_independent')
            for (t,n),v in sorted(groups.items())]

def completed_today(previous,name,now):
    return any(p['collected_at'][:10]==now.date().isoformat() and
               p.get('sources',{}).get(name,{}).get('status') in ('ok_bounded','empty_response')
               for p in previous)

def substantive_signature(row):
    """Only source-reported facts, not registry aliases, scoring or parser schema."""
    return v11.digest([row.get(k) for k in ('title','published_at','published_date','stage','upcoming_date')])

def classify_changes(previous,fresh):
    known=defaultdict(set);revisions=set()
    for r in previous:
        known[r['id']].add(substantive_signature(r));revisions.add(r['revision'])
    new=set();meaningful=set();metadata=set()
    for r in fresh:
        key=r['id']
        if r['revision'] in revisions:continue
        if key not in known:new.add(key)
        elif substantive_signature(r) not in known[key]:meaningful.add(key)
        else:metadata.add(key)
    return dict(new_event_ids=len(new),meaningful_updated_event_ids=len(meaningful-new),
                metadata_only_event_ids=len(metadata-new-meaningful))

def historical_events(rows):
    # One study per source event; earliest retained backfill avoids using later edits.
    return earliest([r for r in rows if r.get('collection_mode')=='historical_backfill'])

def historical_windows_done(previous,now):
    for p in previous:
        if p['collected_at'][:10]!=now.date().isoformat():continue
        s=p.get('sources',{}).get('historical_federal_register',{})
        if s.get('status') in ('ok_bounded','empty_response') and not s.get('second_page_error'):return True
    return False

def report(rows,issuers,assessments,health,fresh,now,observations,previous=()):
    groups=duplicate_candidates(rows); evidence=evidence_quality(rows,issuers,groups,assessments)
    checks=health_audit(health,fresh,now,previous)
    return dict(version='11.9.1',events=len(rows),duplicate_candidate_groups=groups,
        cases=case_timelines(rows),evidence=evidence,source_health=checks,
        market_observations=len(observations),topic_reactions=topic_summary(observations),
        metrics=dict(entity_status_counts=dict(Counter(x['status'] for e in evidence for x in e['entities'])),
                     metadata_score_average=round(sum(e['metadata_score'] for e in evidence)/len(evidence),2) if evidence else None,
                     possible_duplicate_events=len({i for g in groups for i in g['event_ids']}),
                     sources_requiring_attention=sum(x['attention'] for x in checks.values()),
                     source_errors=sum(x['status'] in ('unavailable','partial_parse','partial') for x in checks.values())),
        limitations=['current directory not historical identity','case coverage limited to retained event window',
                     'no verified party role or legal outcome','fixed market data universe; no prices for unsupported issuers',
                     'descriptive market reactions not causal or investment recommendations'],
        promotion_authorized=False)
