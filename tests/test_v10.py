import unittest
from datetime import date,timedelta
from advisor import v10

def market(n=600,settlements=None,halt=False):
    days=[(date(2005,1,1)+timedelta(days=i)).isoformat() for i in range(n)]
    prices=[100+i*.1 for i in range(n)]
    dead=[100+i*.3 for i in range(n)]
    trad=[True]*n
    if halt:
        for i in range(225,240): trad[i]=False; dead[i]=float('nan')
    columns={'SPY':(prices[:],prices[:],[1e8]*n,[True]*n),
             'OLD':(dead[:],dead[:],[1e8]*n,trad)}
    return v10.Market(days,columns,{'OLD':[(days[0],days[225])]},settlements or {},{days[200]:.05})

class V10Tests(unittest.TestCase):
    def test_no_future_membership(self):
        m=market()
        self.assertIn('OLD',m.members(224)); self.assertNotIn('OLD',m.members(225))
        self.assertEqual(m.target(225,v10.Spec('momentum')),())
    def test_halt_not_tradeable_and_settlement(self):
        m=market(halt=True)
        self.assertFalse(m.traded('OLD',230))
        r=v10.simulate(m,v10.Spec('momentum'),201,230)
        self.assertIn('OLD',r['unresolved_positions'])
        self.assertLess(r['zero_recovery_balance'],r['balance'])
        m2=market(halt=True,settlements={(m.days[226],'OLD'):0.})
        r2=v10.simulate(m2,v10.Spec('momentum'),201,230)
        self.assertEqual(r2['settlements'],1)
        self.assertEqual(r2['unresolved_positions'],{})
    def test_cash_interest_and_causal_rate(self):
        m=market()
        self.assertEqual(m.interest(200),0)
        self.assertEqual(m.interest(201),.05)
        r=v10.simulate(m,v10.Spec('cash'),201,230)
        self.assertGreater(r['balance'],100)
        self.assertEqual(r['fills'],0)
    def test_gap_and_safety(self):
        m=market()
        r=v10.simulate(m,v10.Spec('spy_hold'),201,300,shock=(220,.6))
        self.assertTrue(r['halted'])
        self.assertGreaterEqual(r['drawdown'],.20)
        self.assertFalse(r['promotion_authorized'])
    def test_walk_forward_and_statistics(self):
        m=market(650)
        r=v10.walk_forward(m,201,650)
        self.assertTrue(r['folds'])
        for fold in r['folds']:
            self.assertLess(fold['train_last'],fold['candidate']['first'])
        a=v10.paired_blocks([.001]*126,[0]*126)
        self.assertGreater(a['lower'],0)
        self.assertFalse(a['promotion_authorized'])
    def test_prospective_append(self):
        item={'session':'2026-12-18','captured_at':'2026-12-18T23:00:00+00:00','protocol':'abc'}
        rows=v10.prospective_append([],item)
        self.assertEqual(v10.prospective_append(rows,item),rows)
        with self.assertRaises(ValueError):v10.prospective_append(rows,dict(item,session='2026-12-17'))
    def test_delayed_warmup_and_shocked_signals(self):
        m=market()
        shifted=v10.shocked(m,220,.6)
        self.assertEqual(shifted.spy['SPY'][219],m.spy['SPY'][219])
        self.assertTrue(shifted.regime(220)['crash'])
        r=v10.simulate(m,v10.Spec('spy_hold'),201,300,delay=3)
        self.assertEqual(r['first'],m.days[201])
    def test_reproducibility(self):
        self.assertEqual(v10.stress_cases(201,600),v10.stress_cases(201,600))
        self.assertEqual(len({s.id for s in v10.BASE+v10.evolve()}),12)
if __name__=='__main__':unittest.main()
