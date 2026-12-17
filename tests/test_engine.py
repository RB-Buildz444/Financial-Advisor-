import unittest, copy
from datetime import date, timedelta
from advisor import engine as e
from advisor.run import run_cycle, report


def fixture(n=540):
    days=[(date(2023,1,1)+timedelta(days=i)).isoformat() for i in range(n)]
    return {s:[{'date':d,'o':100*(1+rate)**i,'c':100*(1+rate)**(i+.5),'h':1e9,'l':1,'v':1000} for i,d in enumerate(days)] for s,rate in [('SPY',.001),('QQQ',.002),('TLT',-.001)]}

class TestEngine(unittest.TestCase):
    def test_cost_and_cash(self):
        h=fixture(); a=e.account(); fills=e.step(a,h,200,'SPY')
        self.assertEqual(fills[0]['side'],'BUY'); self.assertGreater(a['cash'],0); self.assertGreater(a['costs'],0)
        e.step(a,h,201,e.CASH); self.assertEqual(a['holding'],0); self.assertEqual(a['asset'],e.CASH)
    def test_no_lookahead(self):
        h=fixture(); s=e.Strategy('momentum',20,50)
        before=e.target(s,h,200)
        h['SPY'][201]['c']=1e20
        self.assertEqual(before,e.target(s,h,200))
    def test_first_session_no_fills(self):
        s=run_cycle(fixture()); self.assertEqual(e.equity(s['account']),100); self.assertEqual(s['account']['trades'],0)
        self.assertEqual(s['pending']['signal_date'],s['last_date'])
        self.assertEqual(s['benchmark'],100)
        self.assertEqual(s['account']['peak'],100)
        self.assertIn('| Starting balance | $100.00 |',report(s))
        self.assertIn('| Current balance | $100.0000 |',report(s))
        self.assertIn('| Cash comparison | $100.00 |',report(s))
        self.assertIn('| Profit / loss | $+0.0000 (+0.00%) |',report(s))
    def test_duplicate_run(self):
        h=fixture(); s=run_cycle(h); old=copy.deepcopy(s)
        self.assertEqual(run_cycle(h,s),old)
    def test_next_session_execution(self):
        s=run_cycle(fixture()); s['pending']['target']='SPY'
        s=run_cycle(fixture(541),s)
        self.assertEqual(s['events'][-2]['fills'][0]['side'],'BUY')
        self.assertEqual(s['events'][-2]['order']['signal_date'],fixture()['SPY'][-1]['date'])
    def test_catchup_no_fake_decisions(self):
        s=run_cycle(fixture()); s=run_cycle(fixture(543),s)
        self.assertEqual(sum(x['kind']=='decision' for x in s['events']),2)
        self.assertEqual(sum(x['kind']=='settlement' for x in s['events']),3)
    def test_drawdown_halt(self):
        h=fixture(); a=e.account(); e.step(a,h,200,'SPY'); h['SPY'][201]['o']*=.5; h['SPY'][201]['c']*=.5
        e.step(a,h,201,'QQQ'); self.assertTrue(a['halted']); self.assertEqual(a['asset'],e.CASH)
        self.assertEqual(e.step(a,h,202,'QQQ'),[])
    def test_strategy_search(self):
        h=fixture(); s, rows=e.search(h,540); self.assertTrue(rows); self.assertIn(s,e.candidates())
    def test_feed_change_rejected(self):
        h=fixture(); s=run_cycle(h)
        with self.assertRaises(ValueError): run_cycle(h,s,'sip')
    def test_missing_checkpoint_rejected(self):
        h=fixture(); s=run_cycle(h); s['last_date']='1999-01-01'
        with self.assertRaises(ValueError): run_cycle(h,s)
    def test_adjustment_rebase(self):
        h=fixture(); a=e.account(); b=e.account(); h2=copy.deepcopy(h)
        for row in h2['SPY']:
            for k in ('o','c'): row[k]*=.5
        e.step(a,h,200,'SPY'); e.step(b,h2,200,'SPY')
        self.assertAlmostEqual(e.equity(a),e.equity(b))

if __name__=='__main__': unittest.main()
