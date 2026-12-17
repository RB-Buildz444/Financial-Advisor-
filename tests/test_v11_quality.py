import unittest
from datetime import datetime,timezone,timedelta
from advisor import v11,v11_quality as q
NOW=datetime(2026,12,17,20,tzinfo=timezone.utc)
def event(key='1',source='ftc',title='Microsoft Corporation patent complaint against Example',**kw):
    args=dict(source=source,key=key,url='https://'+v11.HOSTS[source]+'/example',title=title,now=NOW,day='2026-12-17')
    args.update(kw);return v11.event(**args)
class QualityTests(unittest.TestCase):
    def test_exact_and_detail_identity(self):
        issuers={'MSFT':{'cik':789019,'name':'Microsoft Corporation'}}
        self.assertEqual(q.entity_checks(event(),issuers)[0]['status'],'current_directory_exact_title')
        r=event(title='Agency files patent complaint',detail='Microsoft Corporation')
        x=q.entity_checks(r,issuers)[0]
        self.assertEqual(x['status'],'detail_only_unreviewed');self.assertFalse(x['party_role_verified'])
    def test_duplicate_candidates_not_merge(self):
        a=event();b=event(source='doj');c=event(key='2',day='2026-12-16')
        g=q.duplicate_candidates([a,b,c])
        self.assertEqual(len(g),1);self.assertEqual(set(g[0]['event_ids']),{a['id'],b['id']})
        self.assertFalse(g[0]['independent_confirmation'])
    def test_case_updates_not_outcomes(self):
        a=event(source='courtlistener',key='docket:123',case_id='123',explicit='docket_discovery')
        b=event(source='courtlistener',key='document:4',case_id='/docket/123/example/',explicit='docket_update',title='Microsoft Corporation — motion to dismiss')
        x=q.case_timelines([a,b])[0]
        self.assertEqual(len(x['events']),2);self.assertIn('dismissal_motion_mentioned',[r['stage'] for r in x['events']])
        self.assertFalse(x['outcome_verified'])
        self.assertEqual(q.followup_symbol([a],set(),NOW),'MSFT')
        self.assertIsNone(q.followup_symbol([a],{'MSFT'},NOW))
    def test_earliest_revision(self):
        a=event();b=event(title='Microsoft Corporation settlement reported',now=NOW+timedelta(days=1))
        self.assertEqual(q.earliest([b,a])[a['id']]['revision'],a['revision'])
    def test_market_first_seen_and_no_backfill(self):
        a=event();b=event(key='old');b['collection_mode']='historical_backfill'
        dates=['2026-12-18','2026-12-21','2026-12-22','2026-12-23','2026-12-24','2026-12-28']
        h={s:[dict(date=d,c=100+i*(2 if s=='MSFT' else 1)) for i,d in enumerate(dates)] for s in ('SPY','MSFT')}
        o=q.market_observations([a,b],h,NOW+timedelta(days=20))
        self.assertEqual({x['horizon'] for x in o},{1,5});self.assertEqual({x['event_id'] for x in o},{a['id']})
        self.assertTrue(all(not x['promotion_authorized'] for x in o))
        self.assertEqual(q.topic_summary(o)[0]['n'],1)
    def test_health_and_same_day_reuse(self):
        p={'collected_at':NOW.isoformat(),'sources':{'historical_federal_register':{'status':'ok_bounded'},'sec':{'status':'ok_bounded'}}}
        self.assertTrue(q.historical_windows_done([p],NOW))
        self.assertFalse(q.historical_windows_done([p],NOW+timedelta(days=1)))
        x=q.health_audit({'sec':{'status':'unavailable'},'ftc':{'status':'empty_response'}},[],NOW,[p])
        self.assertTrue(x['sec']['attention']);self.assertIsNotNone(x['sec']['last_success_at'])
        self.assertFalse(x['ftc']['attention'])
    def test_metadata_changes_not_new_events(self):
        a=event();b=dict(a,match_evidence={},revision='metadata')
        c=event(title='Microsoft Corporation settlement reported')
        x=q.classify_changes([a],[a,b,c,event(key='new')])
        self.assertEqual(x,dict(new_event_ids=1,meaningful_updated_event_ids=1,metadata_only_event_ids=0))
        self.assertEqual(q.classify_changes([a],[b])['metadata_only_event_ids'],1)
    def test_historical_dedup(self):
        a=event();a['collection_mode']='historical_backfill'
        b=dict(a,revision='later',first_seen_at=(NOW+timedelta(days=1)).isoformat())
        self.assertEqual(q.historical_events([b,a]),{a['id']:a})
    def test_completed_queries_and_followup(self):
        a=event(source='courtlistener',case_id='123')
        p={'collected_at':NOW.isoformat(),'sources':{'courtlistener_MSFT':{'status':'ok_bounded'}}}
        self.assertTrue(q.completed_today([p],'courtlistener_MSFT',NOW))
        self.assertFalse(q.completed_today([p],'courtlistener_MSFT',NOW+timedelta(days=1)))
        self.assertIsNone(q.followup_symbol([a],set(),NOW,[p]))
    def test_provider_cooldown_and_budget(self):
        from collect_v11 import Fetch,DeferredSource
        from urllib.error import HTTPError
        from unittest.mock import patch
        f=Fetch(now=NOW)
        url='https://www.courtlistener.com/api/rest/v4/search/'
        error=HTTPError(url,429,'rate limit',{'Retry-After':'600'},None)
        with patch('collect_v11.build_opener') as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaises(DeferredSource) as cm:f.get(url,'courtlistener')
            self.assertEqual(cm.exception.reason,'rate_limited')
            with self.assertRaises(DeferredSource) as cm2:f.get(url+'?q=2','courtlistener')
            self.assertEqual(cm2.exception.reason,'provider_cooldown')
            self.assertEqual(opener.return_value.open.call_count,1)
            self.assertEqual(f.requests,1)
        prev=[{'sources':{'supreme_court':{'retry_at':cm.exception.retry_at}}}]
        g=Fetch(now=NOW,previous_health=prev)
        with self.assertRaises(DeferredSource):g.get(url,'courtlistener')
        self.assertEqual(g.requests,0)
        g.provider_requests['fda']=g.LIMITS['fda']
        with self.assertRaises(DeferredSource):g.get('https://api.fda.gov/test','fda')
        self.assertEqual(g.requests,0)
    def test_report_no_promotion(self):
        a=event();x=q.report([a],{}, {a['id']:v11.assess(a)}, {}, [a],NOW,[])
        self.assertFalse(x['promotion_authorized']);self.assertEqual(x['events'],1)
        self.assertIsNone(x['evidence'][0]['exposure']['direction'])
if __name__=='__main__':unittest.main()
