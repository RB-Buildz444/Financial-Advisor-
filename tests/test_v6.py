import tempfile, unittest, copy
from datetime import date,timedelta
from pathlib import Path
from advisor import v6, data, engine, v3

def fixture(n=150):
    h={}
    for j,s in enumerate(data.SYMBOLS):
        bars=[]
        for i in range(n):
            p=100*(1+.001*(1+j/20))**i
            bars.append({'date':(date(2020,1,1)+timedelta(days=i)).isoformat(),'o':p,'h':p*1.01,'l':p*.99,'c':p,'v':1000})
        h[s]=bars
    return h

class V6Tests(unittest.TestCase):
    def test_regime_and_plan_prefix_invariance(self):
        h=fixture(); p={s:b[:130] for s,b in h.items()}
        self.assertEqual(v6.plans(h,129,{}),v6.plans(p,129,{}))
        self.assertEqual(v6.regime(h,129),v6.regime(p,129))
    def test_band_avoids_micro_trade_and_does_not_block_exit(self):
        h=fixture(); a=v3.account(); a.update(cash=80,positions={'AAPL':20},holding=20,asset='AAPL')
        self.assertEqual(v6.band_target(a,h,130,{'AAPL':.20}),(None,True))
        self.assertEqual(v6.band_target(a,h,130,{}),({},False))
        a['halted']=True
        self.assertFalse(v6.band_target(a,h,130,{'AAPL':.20})[1])
    def test_costs_basis_and_cash(self):
        h=fixture(); a=v6.account(100)
        p={'target':{'AAPL':.2},'strategy':'test','regime':'sideways'}
        v6.step(a,'adaptive',h,130,p,.003)
        v6.step(a,'adaptive',h,131,{**p,'target':{}},.003)
        self.assertEqual(len(a['basis']),0)
        self.assertTrue(a['exits'][0]['full_exit'])
        self.assertAlmostEqual(engine.equity(a['account'])-100,a['exits'][0]['net_pnl'])
        self.assertGreater(a['account']['costs'],0)
    def test_continuous_no_reset_and_four_tiers(self):
        r=v6.continuous(fixture(),{'base':.0015})
        self.assertEqual(len(r['results']),24)
        self.assertEqual(r['sessions'],24)
        self.assertEqual({x['start'] for x in r['results']},set(v6.TIERS))
        self.assertTrue(all(x['return']==0 for x in r['results'] if x['policy']=='cash'))
        self.assertTrue(all(x['sessions']==24 for x in r['results']))
    def test_forward_checkpoint_and_no_retroactive_decisions(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); h=fixture(150); a=v6.forward(p,h)
            self.assertTrue(all(x['sessions']==0 for x in a['accounts']))
            self.assertEqual(a,v6.forward(p,h))
            b=v6.forward(p,fixture(153))
            self.assertTrue(all(x['sessions']==3 for x in b['accounts']))
            import json
            ledger=json.loads((p/'v6_research.json').read_text())
            self.assertEqual(sum(r['observed'] for r in ledger['accounts']['adaptive:100']['daily']),1)
            self.assertFalse((p/'state.json').exists())
    def test_retirement_gate_and_provider_compare(self):
        a=v6.account(100); b=v6.account(100)
        a['daily']=[{'date':str(i),'return':-.001,'observed':True} for i in range(126)]
        b['daily']=[{'date':str(i),'return':.001,'observed':True} for i in range(126)]
        self.assertEqual(v6.review(a,b)['status'],'retirement_candidate')
        a['daily'].pop()
        self.assertEqual(v6.review(a,b)['status'],'insufficient_forward_data')
        h=fixture()
        self.assertEqual(v6.compare_sources(h,h)['SPY']['discrepancies'],0)

    def test_etf_sensitivity_and_hypothesis_proposals(self):
        h=fixture()
        etfs={s:h[s] for s in data.SYMBOLS[:12]}
        self.assertEqual(v6.continuous(etfs,{'base':.0015},etf_only=True)['universe'],'etf_only')
        with self.assertRaises(ValueError): v6.continuous(etfs,{'base':.0015})
        a=v6.account(100); a['account']['halted']=True
        self.assertEqual(v6.hypotheses(a)[0]['hypothesis'],'test_lower_volatility_target')
