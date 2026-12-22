import unittest
from datetime import datetime, timezone, timedelta
from advisor.influence_analysis import analyze

class InfluenceTests(unittest.TestCase):
    def test_anomalies_use_only_prior_comparable_transactions(self):
        now=datetime(2026,12,17,tzinfo=timezone.utc)
        events=[]
        for i,amount in enumerate([100,100,100,100,100,400,10000]):
            events.append({'people':['cik:1'],'symbol':'ABC','kind':'open_market_or_private_purchase',
                'notional_usd':amount,'published_at':(now+timedelta(days=i-5)).isoformat(),
                'filing_id':str(i),'source_url':'https://www.sec.gov/example','amendment':False})
        net={'people':[{'id':'cik:1','name':'Example Officer'}],'capital_events':events}
        result=analyze([],net,[],[],now)
        self.assertEqual(len(result['unusual_transactions']),1)
        self.assertEqual(result['unusual_transactions'][0]['multiple'],4)
        self.assertEqual(result['influence_ranking'][0]['status'],'insufficient_sample')
        self.assertFalse(result['trade_eligible'])

    def test_shared_roles_and_headlines_not_verified_supply_chain_or_quotes(self):
        now=datetime(2026,12,17,tzinfo=timezone.utc)
        net={'people':[{'id':'cik:1','name':'Example Officer'}],
             'relationships':[{'person':'cik:1','symbol':s} for s in ['ABC','DEF']]}
        result=analyze([],net,[],[
            {'headline':'Example Officer speaks','created_at':now.isoformat()},
            {'headline':'FakeExample Officerhood report','created_at':now.isoformat()}
        ],now)
        self.assertEqual(result['cross_company_connections'][0]['symbols'],['ABC','DEF'])
        self.assertEqual(len(result['news_mentions']),1)
        self.assertEqual(result['news_mentions'][0]['status'],'unverified_name_mention_not_statement')

    def test_rank_requires_distinct_baselines_and_excludes_joint_filings(self):
        now=datetime(2026,12,17,tzinfo=timezone.utc)
        p={'id':'cik:1','name':'Example Officer'}
        filings=[{'id':str(i),'symbol':'ABC','people':[p]} for i in range(10)]
        obs=[{'filing_id':str(i),'symbol':'ABC','baseline':str(i),'sessions':5,'excess_return':.02} for i in range(10)]
        result=analyze(filings,{'people':[p]},obs+obs,[],now)
        self.assertEqual(result['influence_ranking'][0]['observations'],10)
        self.assertAlmostEqual(result['influence_ranking'][0]['mean_absolute_excess_5d'],.02)
