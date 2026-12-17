import unittest
from datetime import date,timedelta
from advisor import financial_accuracy as f,v10

def flat(n=500,step=0.):
    days=[(date(2005,1,1)+timedelta(days=i)).isoformat() for i in range(n)]
    c=[100*(1+step)**i for i in range(n)]
    return v10.Market(days,{'SPY':(c[:],c[:],[1e10]*n,[True]*n)}, {},rates={})

class FinancialAccuracyTests(unittest.TestCase):
    def test_missing_cash_debit_detected(self):
        s=f.Shadow(100)
        s.fill('SPY',80,10,.12)
        with self.assertRaises(f.FinancialError): s.verify(100,{'SPY':8},{'SPY':10},.12)
        s.verify(19.88,{'SPY':8},{'SPY':10},.12)
    def test_exact_roundtrip_and_fee(self):
        s=f.Shadow(100)
        s.fill('A',50,10,.1)
        s.verify(49.9,{'A':5},{'A':10},.1)
        s.mark('A',12,'2025-01-02')
        s.verify(49.9,{'A':5},{'A':12},.1)
        s.fill('A',-60,12,.12)
        s.verify(109.78,{}, {},.22)
        self.assertAlmostEqual(s.equity(),109.78)
    def test_flat_market_never_creates_wealth(self):
        m=flat()
        for cap in (100,500,1000,5000):
            for policy in v10.BASE:
                r=v10.simulate(m,policy,201,500,cap)
                self.assertLessEqual(r['balance'],cap+1e-7)
                self.assertGreater(r['accounting']['reconciliations'],0)
    def test_one_day_exact_reference(self):
        m=flat(step=.001)
        r=v10.simulate(m,v10.Spec('spy_hold'),201,202,100,0)
        # Same open and close; only tiny modeled liquidity fee applies.
        self.assertAlmostEqual(r['balance'],100-r['costs'],places=7)
        self.assertAlmostEqual(r['accounting']['market_pnl'],0)
    def test_spy_bound_and_independent_buyhold(self):
        m=flat(step=.001)
        r=v10.simulate(m,v10.Spec('spy_hold'),201,500,100,.0015)
        self.assertLessEqual(r['balance'],f.daily_bound(m,201,500,100)+1e-7)
        self.assertAlmostEqual(f.benchmark_reference(m,201,500,100),20+80*1.001**298)
        self.assertLess(r['balance'],200)
    def test_split_and_dividend_no_double_payment(self):
        a=f.price_row(100,100,50,0,2)
        b=f.price_row(50,50,50,0,0)
        self.assertEqual(a,b)
        s=f.Shadow(100); s.fill('A',80,a[1],0); s.mark('A',b[1],'2025-01-02')
        s.verify(20,{'A':1.6},{'A':50},0)
        # Total-return adjusted series already reflects dividend. No separate cash credit.
        o,c=f.price_row(49,49,50,1,0)
        self.assertEqual(c,50)
        s.mark('A',c,'2025-01-03'); s.verify(20,{'A':1.6},{'A':50},0)
    def test_settlement_and_anomaly(self):
        s=f.Shadow(100); s.fill('A',80,10,0); s.mark('A',2,'2025-01-02')
        self.assertEqual(len(s.price_flags),1)
        s.settle('A',0); s.verify(20,{}, {},0)
        self.assertEqual(s.equity(),20)
    def test_old_results_and_unverified_provider_blocked(self):
        self.assertEqual(f.row_gate({'balance':577780202}),'quarantined_accounting')
        self.assertFalse(f.release_gate(None,[])['promotion_authorized'])
        self.assertFalse(f.release_gate(None,[])['provider_verified'])
if __name__=='__main__':unittest.main()
