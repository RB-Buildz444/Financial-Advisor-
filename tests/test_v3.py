import copy, unittest
from unittest.mock import patch
from advisor import engine as e,v3,intelligence
from advisor.run import run_cycle,report
from test_engine import fixture

class TestV3(unittest.TestCase):
    def test_diversification_and_costs(self):
        h=fixture(); a=v3.account()
        f=v3.portfolio_step(a,h,200,{'SPY':.35,'QQQ':.35})
        self.assertEqual(len(f),2)
        self.assertEqual(len(a['positions']),2)
        self.assertGreater(a['cash'],0)
        self.assertGreater(a['costs'],0)
        self.assertAlmostEqual(a['holding'],sum(a['positions'].values()))
        v3.portfolio_step(a,h,201,{})
        self.assertEqual(a['positions'],{})
    def test_legacy_migration_preserves_value(self):
        h=fixture(); a=e.account(); e.step(a,h,200,'SPY')
        before=e.equity(a); v3.migrate(a)
        self.assertAlmostEqual(e.equity(a),before)
        self.assertEqual(a['asset'],'SPY')
    def test_risk_rejects_invalid_weights(self):
        h=fixture(); a=v3.account()
        for w in ({'SPY':.5},{'QQQ':float('nan')},{'FAKE':.2},{'SPY':.3,'QQQ':.3,'TLT':.3}):
            with self.assertRaises(ValueError): v3.portfolio_step(a,h,200,w)
        self.assertEqual(e.equity(a),100)
    def test_no_future_price_signal(self):
        h=fixture(); original=v3.target('momentum_lowvol',h,200)
        h['SPY'][201]['c']=1e30
        self.assertEqual(v3.target('momentum_lowvol',h,200),original)
    def test_day_proxy_closes(self):
        h=fixture(); a=v3.account()
        v3.portfolio_step(a,h,200,{'SPY':.3},day=True)
        self.assertEqual(a['positions'],{})
        self.assertEqual(a['trades'],2)
    def test_primary_multi_halt(self):
        h=fixture(); a=v3.account()
        v3.portfolio_step(a,h,200,{'SPY':.35,'QQQ':.35})
        for s in ('SPY','QQQ'):
            h[s][201]['o']*=.2; h[s][201]['c']*=.2
        v3.portfolio_step(a,h,201,{'SPY':.35,'QQQ':.35})
        self.assertTrue(a['halted']); self.assertEqual(a['positions'],{})
    def test_forward_gate_and_separation(self):
        h=fixture(); s=run_cycle(h)
        x=s['v3']; self.assertEqual(len(x['accounts']),12)
        self.assertIsNone(x['active'])
        self.assertEqual(e.equity(s['account']),100)
        self.assertTrue(all(e.equity(i['account'])==100 for i in x['accounts'].values()))
        self.assertTrue(all(not v3.review(x,n)['eligible'] for n in v3.CHALLENGERS))
        self.assertIn('V3 research laboratory',report(s))
        old_hash=x['hash_head']
        s=run_cycle(fixture(541),s)
        self.assertEqual(len(s['v3']['outcomes']),1)
        self.assertNotEqual(s['v3']['hash_head'],old_hash)
        self.assertEqual(s['v3']['decisions'][-1]['previous_hash'],old_hash)
        saved=copy.deepcopy(s); self.assertEqual(run_cycle(fixture(541),s),saved)
    def test_missing_crisis_data(self):
        x=v3.crisis_replay(fixture())
        self.assertEqual(x['covid_crash']['status'],'insufficient_history')
        self.assertEqual(x['worst_observed_21_sessions']['status'],'ex_post_diagnostic')
    def test_paired_gate_requires_consistency(self):
        def item(r):
            return {'returns':[{'date':str(i).zfill(3),'return':v,'observed':True} for i,v in enumerate(r)]}
        self.assertFalse(v3.compare(item([.01]*125),item([0]*125))['pass'])
        self.assertTrue(v3.compare(item([.002]*126),item([0]*126))['pass'])
        self.assertFalse(v3.compare(item([-.002]*63+[.01]*63),item([0]*126))['pass'])
    def test_metadata_only_and_abstention(self):
        from datetime import datetime,timezone
        raw={'message':{'items':[{'DOI':'10.1/test','title':['A study']}]}}
        with patch('advisor.context.external',return_value=raw):
            x=intelligence.literature(datetime(2026,1,1,tzinfo=timezone.utc))
        self.assertEqual(len(x['papers']),1)
        self.assertEqual(x['papers'][0]['status'],'metadata_only_unverified_hypothesis')
        self.assertEqual(intelligence.analysts({})['sentiment']['status'],'abstain')

    def test_journal_tampering(self):
        s=run_cycle(fixture())
        v3.verify_journal(s['v3'])
        s['v3']['decisions'][0]['policy']='tampered'
        with self.assertRaises(ValueError): v3.verify_journal(s['v3'])

    def test_bounded_invention_isolated(self):
        s=run_cycle(fixture()); x=s['v3']
        x['accounts']['control_v2']['returns']=[{'observed':True}]*5
        passed={'return':.1,'halted':False}
        with patch('advisor.v3.replay',return_value=passed):
            v3.invent(x,fixture(),540)
        self.assertEqual(len(x['invention']),3)
        self.assertEqual(len(x['accounts']),15)
        self.assertTrue(all(row['accepted_for_shadow'] and row['parents'] for row in x['invention']))
        self.assertTrue(all(e.equity(x['accounts'][row['name']]['account'])==100 for row in x['invention']))
        self.assertEqual(e.equity(s['account']),100)
        self.assertIs(v3.init(s),x)
