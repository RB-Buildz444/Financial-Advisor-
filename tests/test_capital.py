import copy, unittest
from advisor import capital, engine as e, v3
from advisor.run import run_cycle, report
from advisor.dashboard import render
from test_engine import fixture

class TestCapital(unittest.TestCase):
    def test_initial_and_reports(self):
        s=run_cycle(fixture())
        rows=capital.summary(s)
        self.assertEqual([r['start'] for r in rows],[100,500,1000,5000])
        self.assertEqual(sum(r['balance'] for r in rows),6600)
        self.assertTrue(all(r['fills']==0 and r['return']==0 for r in rows))
        self.assertEqual(len(s['experiments']),6)
        self.assertEqual(len(s['v3']['accounts']),12)
        self.assertIn('$5,000',report(s))
        self.assertIn('Independent capital tiers',render(s))

    def test_independent_settlement_and_duplicate(self):
        h=fixture(); s=run_cycle(h)
        tiers=s['capital_tiers']['accounts']
        tiers['500']['pending']['target']={'SPY':.3}
        tiers['1000']['pending']['target']={'QQQ':.3}
        tiers['5000']['pending']['target']={}
        s=run_cycle(fixture(541),s)
        self.assertIn('SPY',tiers['500']['account']['positions'])
        self.assertIn('QQQ',tiers['1000']['account']['positions'])
        self.assertEqual(tiers['5000']['account']['cash'],5000)
        self.assertEqual(tiers['5000']['account']['trades'],0)
        self.assertEqual(len(tiers['500']['events']),3)
        for item in [s, *tiers.values()]:
            self.assertIn('counterargument', item['pending']['review'])
            self.assertIn('excess_spy', item['events'][-2]['outcome'])
        snapshot=copy.deepcopy(s)
        self.assertEqual(run_cycle(fixture(541),s),snapshot)

    def test_migration_starts_fresh(self):
        s=run_cycle(fixture())
        del s['capital_tiers']
        s['account']['cash']=93.
        s=run_cycle(fixture(542),s)
        self.assertNotEqual(e.equity(s['account']),100)
        for item in s['capital_tiers']['accounts'].values():
            self.assertEqual(item['started'],s['last_date'])
            self.assertEqual(e.equity(item['account']),item['start'])
            self.assertEqual(len(item['events']),1)

    def test_sizing_and_halt_are_local(self):
        state={}; tiers=capital.init(state,'2025-01-01')['accounts']
        weights={s:.16 for s in ('A','B','C','D','E')}
        self.assertEqual(len(capital.fit(weights,tiers['500'])),3)
        self.assertEqual(len(capital.fit(weights,tiers['1000'])),4)
        self.assertEqual(len(capital.fit(weights,tiers['5000'])),5)
        tiers['500']['account']['halted']=True
        self.assertEqual(capital.choose(tiers['500'],{},fixture(),{} )[1],{})
        self.assertFalse(tiers['1000']['account']['halted'])

    def test_no_retroactive_catchup_orders(self):
        s=run_cycle(fixture())
        s=run_cycle(fixture(543),s)
        for item in s['capital_tiers']['accounts'].values():
            settlements=[x for x in item['events'] if x['kind']=='settlement']
            self.assertEqual([x['observed'] for x in settlements],[True,False,False])
            self.assertEqual(len([x for x in item['events'] if x['kind']=='decision']),2)

    def test_tier_registry_invalid(self):
        s=run_cycle(fixture())
        s['capital_tiers']['accounts']['500']['start']=1000
        with self.assertRaises(ValueError):
            run_cycle(fixture(),s)
