import unittest
from datetime import datetime,timezone,date
from advisor import v11,v11_expand as e
NOW=datetime(2026,12,17,20,tzinfo=timezone.utc)
class Expansion(unittest.TestCase):
    def test_registry(self):
        issuers,aliases=e.registry({'0':{'ticker':'XYZ','title':'Example Manufacturing Corporation','cik_str':1},'1':{'ticker':'ABC','title':'ABC Inc','cik_str':2},'2':{'ticker':'DUP','title':'Same Corporation','cik_str':3},'3':{'ticker':'DUPE','title':'Same Corporation','cik_str':3}})
        self.assertIn('XYZ',aliases);self.assertNotIn('ABC',aliases);self.assertNotIn('DUP',aliases)
        self.assertEqual(issuers['XYZ']['cik'],1)
    def test_backfill(self):
        start,end,term=e.backfill_window(NOW)
        self.assertLess(end,NOW.date());self.assertEqual(start.day,1);self.assertIn(term,e.TOPICS)
        self.assertIn('conditions%5Bagencies%5D%5B%5D',e.federal_url(start,end,['test']))
    def test_trade_agency_slug(self):
        from urllib.parse import parse_qs,urlsplit
        url=e.federal_url(date(2026,12,1),date(2026,12,17),e.AGENCIES['trade'])
        agencies=parse_qs(urlsplit(url).query)['conditions[agencies][]']
        self.assertIn('trade-representative-office-of-united-states',agencies)
        self.assertNotIn('trade-representative-office',agencies)
        self.assertEqual(len(agencies),4)
    def test_impact(self):
        r=v11.event('ftc','x','https://www.ftc.gov/x','Microsoft Corporation patent complaint',NOW,day='2026-12-17')
        x=e.impact(r,v11.assess(r));self.assertIsNone(x['financial_impact_usd']);self.assertIsNone(x['direction']);self.assertFalse(x['promotion_authorized'])
        self.assertIn('licensing terms',x['evidence_gaps'])
    def test_retro(self):
        r=v11.event('ftc','x','https://www.ftc.gov/x','Microsoft Corporation patent complaint',NOW,day='2022-01-01')
        x=e.historical_study(r,{});self.assertEqual(x['status'],'retrospective_current_identity_unverified')
        self.assertEqual(r['first_seen_at'],NOW.isoformat())
    def test_tournament_sparse(self):
        self.assertEqual(e.tournament([],{},NOW)['status'],'insufficient_prospective_data')
    def test_persisted_observations(self):
        t=e.tournament([],{},NOW,prior=[dict(symbol='MSFT',first='2026-12-17',end='2027-01-20',y=.01,adverse=False)])
        self.assertEqual(t['observations'],1);self.assertFalse(t['promotion_authorized'])
    def test_opinion(self):
        rr,n,bad=e.opinion_rows({'results':[{'caseName':'Microsoft Corporation v. Example','absolute_url':'/opinion/123/','dateFiled':'2026-01-01','cluster_id':123}]},NOW)
        self.assertEqual((n,bad),(1,0));self.assertEqual(rr[0]['stage'],'opinion_reported');self.assertFalse(rr[0]['liability_established'])
    def test_reset_registry(self):
        h={};e.configure_registry(None,h,False);self.assertEqual(set(v11.COMPANIES),set(e.BASE));self.assertEqual(h['company_registry']['status'],'not_configured')
    def test_pinned_bad_hash(self):
        import tempfile
        with tempfile.NamedTemporaryFile() as f:
            # no pandas is required by the pure unit suite; skip if optional dependency absent
            try:import pandas
            except ImportError:self.skipTest('optional pandas dependency')
            with self.assertRaises(ValueError):e.history_from_pinned(f.name,[],NOW)
if __name__=='__main__':unittest.main()
