import copy,json,tempfile,unittest
from pathlib import Path
from datetime import datetime,timezone
from unittest.mock import patch
from advisor import engine as e,lab,context,dashboard,data
from advisor.run import run_cycle,report,main
from test_engine import fixture

class TestLab(unittest.TestCase):
    def test_holdout_does_not_select(self):
        h=fixture()
        w,rows,info=lab.discover(h,540)
        changed=copy.deepcopy(h)
        for bars in changed.values():
            bars[-1]['c']*=.25
        w2,rows2,info2=lab.discover(changed,540)
        self.assertEqual(w,w2)
        self.assertEqual([(x['name'],x['training'],x['validation']) for x in rows],
                         [(x['name'],x['training'],x['validation']) for x in rows2])
        self.assertGreater(info['generated_count'],0)
        self.assertEqual(info['periods']['validation'][1],info['periods']['holdout'][0])
        benchmark=lambda rs: next(x['holdout']['return'] for x in rs if x['strategy']['kind']=='benchmark')
        self.assertNotEqual(benchmark(rows),benchmark(rows2))

    def test_experiments_separate_and_persistent(self):
        h=fixture(); state=run_cycle(h)
        self.assertEqual(len(state['experiments']),6)
        self.assertEqual(e.equity(state['account']),100)
        self.assertTrue(all(e.equity(x['account'])==100 and x['sessions']==0 for x in state['experiments'].values()))
        state['experiments']['adaptive']['pending']='SPY'
        state['pending']['target']=e.CASH
        state=run_cycle(fixture(541),state)
        self.assertEqual(e.equity(state['account']),100)
        self.assertEqual(state['experiments']['adaptive']['sessions'],1)
        self.assertEqual(state['experiments']['adaptive']['account']['trades'],1)
        saved=copy.deepcopy(state)
        self.assertEqual(run_cycle(fixture(541),state),saved)

    def test_promotion_gate(self):
        state={}; lab.init(state,'2026-01-01')
        item=state['experiments']['trend']; item['account']['cash']=120
        item['sessions']=59
        self.assertEqual(lab.choose_policy(state),'adaptive')
        item['sessions']=60
        self.assertEqual(lab.choose_policy(state),'trend')
        item['account']['halted']=True
        self.assertEqual(lab.choose_policy(state),'adaptive')

    def test_cost_stress(self):
        h=fixture(); s=e.Strategy('benchmark')
        a=e.simulate(s,h,400,420); b=e.simulate(s,h,400,420,cost_rate=e.COST*2)
        self.assertGreater(b['costs'],a['costs'])
        self.assertLess(b['return'],a['return'])

    def test_regime_and_dashboard(self):
        h=fixture(); state=run_cycle(h)
        self.assertEqual(state['market_regime']['trend'],'rising')
        self.assertGreater(len(state['strategy_library']),43)
        self.assertEqual(state['opportunities'][0]['symbol'],'QQQ')
        self.assertIn('Independent forward experiments',report(state))
        html=dashboard.render(state,{'test':{'status':'<script>','collected_at':'now'}})
        self.assertIn('100.00',html); self.assertIn('&lt;script&gt;',html); self.assertNotIn('<script>',html)

    def test_source_cache_and_failure(self):
        now=datetime(2026,1,2,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            f=lambda n:{'rows':[1]}
            a=context.cached('fixture',f,now,p,60)
            self.assertFalse(a['cached'])
            def fail(n): raise RuntimeError('secret')
            b=context.cached('fixture',fail,now,p,60)
            self.assertTrue(b['cached'])
            bad=context.cached('other',fail,now,p,60)
            self.assertEqual(bad['status'],'unavailable'); self.assertNotIn('secret',json.dumps(bad))

    def test_news_dedup_and_future_exclusion(self):
        now=datetime(2026,1,2,tzinfo=timezone.utc)
        article={'id':1,'created_at':'2026-01-01T12:00:00Z','updated_at':'2026-01-01T12:00:00Z','symbols':['SPY'],'headline':'Fixture'}
        with patch('advisor.context.request_json',return_value={'news':[article,article,{**article,'id':2,'created_at':'2026-01-03T00:00:00Z'}]}):
            result=context.news(now)
        self.assertEqual(len(result['articles']),1); self.assertEqual(result['coverage_counts']['SPY'],1)

    def test_daily_cache_reuse(self):
        now=datetime(2026,1,2,tzinfo=timezone.utc); h=fixture()
        date=h['SPY'][-1]['date']
        with tempfile.TemporaryDirectory() as tmp, patch.object(data,'SYMBOLS',tuple(h)), patch.object(data,'expected_session',return_value=date), patch.object(data,'collect',return_value=(h,'iex')) as collector, patch.dict('os.environ',{'ALPACA_FEED':'iex'}):
            cache=Path(tmp)
            self.assertEqual(data.collect_cached(cache,now),(h,'iex'))
            self.assertEqual(data.collect_cached(cache,now),(h,'iex'))
            self.assertEqual(collector.call_count,1)

    def test_research_only_keeps_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); state=run_cycle(fixture())
            raw=json.dumps(state); (p/'state.json').write_text(raw)
            with patch('sys.argv',['advisor.run','--output',tmp,'--research-only']), patch('advisor.run.collect_cached',side_effect=AssertionError('no daily collection')), patch('advisor.context.collect_context',return_value={}):
                main()
            self.assertEqual((p/'state.json').read_text(),raw)

if __name__=='__main__': unittest.main()

