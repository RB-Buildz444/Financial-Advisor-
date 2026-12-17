import unittest
from datetime import date,timedelta
from advisor import v7,engine as e

def history(n=260):
    h={}
    for s in ('SPY','QQQ'):
        bars=[]
        for i in range(n):
            c=100+i*.1
            bars.append(dict(date=(date(2000,1,1)+timedelta(days=i)).isoformat(),o=c,h=c,l=c,c=c,v=100))
        h[s]=bars
    return h

class V7Tests(unittest.TestCase):
    def test_recovery_and_hard_limit(self):
        a=v7.new_account(100); r=v7.new_risk()
        a['cash']=89
        sig={'stable':True,'crash':False,'trend':True,'short':True}
        self.assertEqual(v7.risk_state(a,r,sig),0)
        for _ in range(v7.COOLDOWN): cap=v7.risk_state(a,r,sig)
        self.assertEqual(r['mode'],'recovering'); self.assertGreater(cap,0)
        self.assertEqual(a['peak'],100)
        a['cash']=79; e.mark(a)
        self.assertEqual(v7.risk_state(a,r,sig),0)
        a['cash']=99
        self.assertEqual(v7.risk_state(a,r,sig),0)

    def test_cash_and_causal_features(self):
        h=history()
        before=v7.indicators(h,210)
        h['SPY'][211]['c']=999
        self.assertEqual(before,v7.indicators(h,210))
        row=v7.simulate(h,201,260,'cash')
        self.assertEqual(row['balance'],100); self.assertEqual(row['fills'],0)

    def test_gap_hard_halt(self):
        h=history(); a=v7.new_account(100)
        v7.execute(a,h,201,{'SPY':.8},0,True)
        h['SPY'][202]['o']=50; h['SPY'][202]['c']=50
        v7.execute(a,h,202,{'SPY':.8},0,True)
        self.assertTrue(a['halted']); self.assertEqual(a['positions'],{})

    def test_membership_as_of(self):
        m={'SPY':[{'from':'2000-01-01'}],'QQQ':[{'from':'2001-01-01','until':'2002-01-01'}]}
        self.assertEqual(v7.eligible_on(m,'2000-12-31',m),{'SPY'})
        self.assertEqual(v7.eligible_on(m,'2002-01-01',m),{'SPY'})

    def test_cadence_and_cost(self):
        h=history()
        a=v7.simulate(h,201,260,'risk_spy',1)
        b=v7.simulate(h,201,260,'risk_spy',21)
        self.assertLessEqual(b['fills'],a['fills'])
        self.assertGreaterEqual(a['costs'],0)
        self.assertLessEqual(a['drawdown'],1)

    def test_no_future_execution(self):
        h=history(); a=v7.new_account(100)
        v7.execute(a,h,201,{'SPY':.8},0,True)
        self.assertAlmostEqual(e.equity(a),100)
        self.assertAlmostEqual(a['cash'],20)

if __name__=='__main__': unittest.main()
