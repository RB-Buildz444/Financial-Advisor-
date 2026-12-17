import unittest
from datetime import datetime, timezone
from advisor import v4
NOW=datetime(2026,1,10,tzinfo=timezone.utc)
URL='https://www.sec.gov/example'
class V4Tests(unittest.TestCase):
    def test_priority_conflict_and_unique_issuer(self):
        companies={'ABC':{'name':'Example Inc'},'XYZ':{'name':'Other'}}
        intel={'institutional_changes':[{'issuer':'Example Inc','source_url':URL,'published_at':NOW.isoformat(),'share_change':1}],
               'capital_events':[{'symbol':'ABC','people':['cik:1'],'kind':'open_market_or_private_sale','source_url':URL,'published_at':NOW.isoformat(),'notional_usd':100}]}
        rows=v4.opportunities(intel,companies,NOW)
        self.assertEqual(rows[0]['symbol'],'ABC')
        self.assertTrue(rows[0]['conflicting_flows'])
        self.assertTrue(rows[0]['outside_existing_universe'])
        self.assertEqual(v4.opportunities({'institutional_changes':intel['institutional_changes']},{'ABC':{'name':'Example Inc'},'DEF':{'name':'Example Inc'}},NOW),[])
    def test_future_and_invalid_source(self):
        companies={'ABC':{'name':'Example'}}
        intel={'material_company_events':[{'symbol':'ABC','source_url':URL,'published_at':'2027-01-01T00:00:00Z'},{'symbol':'ABC','source_url':'http://invalid','published_at':NOW.isoformat()}]}
        self.assertEqual(v4.opportunities(intel,companies,NOW),[])
    def test_forward_no_backfill_and_deduplication(self):
        row={'symbol':'ABC','families':['insider_disclosure'],'conflicting_flows':False,'evidence':[{'kind':'insider_disclosure','source_url':URL,'direction':'increase'}]}
        ledger={}
        days=['2026-01-%02d'%i for i in range(8,18)]
        history={'SPY':[{'date':d,'c':100} for d in days],'ABC':[{'date':d,'c':100+i} for i,d in enumerate(days)]}
        self.assertEqual(v4.forward(ledger,[row],None,NOW),[])
        result=v4.forward(ledger,[row],history,datetime(2026,1,18,tzinfo=timezone.utc))
        self.assertEqual(len(ledger['hypotheses']),1)
        self.assertEqual(result[0]['observations'],1)
        self.assertEqual(next(iter(ledger['hypotheses'].values()))['outcome']['baseline'],'2026-01-11')
    def test_risk_is_read_only(self):
        state={'account':{'cash':20,'holding':80,'asset':'AAPL','max_drawdown':0}}
        rows=v4.risk(state)
        self.assertEqual(rows[0]['largest_weight'],.8)
        self.assertIn('single_asset_concentration',rows[0]['flags'])
        self.assertEqual(state['account']['cash'],20)
    def test_calendar_excludes_past(self):
        intel={'scheduled_economic_events':[{'date':'2026-01-09','title':'past','source_url':URL},{'date':'2026-01-20','title':'future','source_url':URL}]}
        self.assertEqual([x['title'] for x in v4.calendar(intel,NOW)],['future'])

    def test_shared_exposure(self):
        a={'cash':20,'holding':80,'asset':'AAPL'}
        b={'cash':300,'holding':200,'positions':{'AAPL':200}}
        s={'account':a,'capital_tiers':{'accounts':{'500':{'account':b}}}}
        self.assertEqual(v4.shared_exposure(s)[0]['account_weights'],{'100':.8,'500':.4})
