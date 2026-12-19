import copy
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from advisor import context, data, evidence, v8, v11, v12
from test_v6 import fixture


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.h = fixture(150)
        self.now = datetime.fromisoformat(self.h['SPY'][-1]['date']+'T23:00:00+00:00')
        self.event = v11.event('sec','case1','https://www.sec.gov/case',
                               'ExxonMobil enforcement complaint',self.now,day=self.now.date().isoformat())
        self.url = 'https://www.sec.gov/report'
        item = dict(kind='insider_disclosure', direction='increase', published_at=self.now.isoformat(),
                    source_url=self.url)
        self.snapshot = dict(v4=dict(opportunities=[dict(symbol='AAPL', evidence=[item])]))

    def archive(self, rows):
        month = self.now.strftime('%Y-%m')
        path = self.root/month/'checkpoint.json'
        payload = {r['revision']:r for r in rows}
        context.atomic_json(path, dict(rows=payload, checksum=v8.digest(payload), version=v8.VERSION,
                                      identity=dict(module='v11', key=month, schema=1)))
        return path

    def cycle(self, n=150, now=None):
        return v12.forward(self.root, fixture(n), 'iex', self.snapshot, self.root,
                           now or self.now+timedelta(days=n-150))

    def test_legal_archive_dedup_and_checked_input(self):
        path = self.archive([self.event, dict(self.event, revision='2',first_seen_at=(self.now+timedelta(hours=1)).isoformat())])
        rows, status = evidence.archive(self.root,self.now+timedelta(hours=2))
        self.assertEqual(rows,[self.event])
        self.assertEqual(len(status),1)
        path.write_text(path.read_text().replace('case1','case2'))
        with self.assertRaises(ValueError):
            evidence.archive(self.root,self.now)

    def test_legal_timing_and_connection(self):
        link = dict(from_symbol='XOM', to_symbol='JPM', kind='supplier', source_url=self.url,
                    reviewed=True, evidence='contract', published_at=self.now.isoformat())
        snapshot = dict(market_intelligence=dict(reviewed_evidence=dict(relationships=[link])))
        def read(row, when):
            return evidence.signals(snapshot,[row],when)
        self.assertEqual({x['family'] for x in read(self.event,self.now)}, {'legal','relationship'})
        link['reviewed'] = False
        self.assertEqual([x['family'] for x in read(self.event,self.now)], ['legal'])
        self.assertFalse(read(dict(self.event,collection_mode='historical_backfill'),self.now))
        self.assertFalse(read(self.event,self.now-timedelta(hours=1)))
        self.assertFalse(read(self.event,self.now+timedelta(days=8)))
        self.assertFalse(read(dict(self.event,match_evidence={}),self.now))

    def test_historical_overlaps_and_sector(self):
        event = dict(self.event, published_date=self.h['SPY'][-10]['date'])
        report = evidence.historical([event, event, dict(event,published_date=self.h['SPY'][-9]['date'])],self.h)
        item = next(x for x in report if x['sessions']==5)
        self.assertEqual(item['windows'],1)
        self.assertEqual(item['sector_proxy'],'XLE')
        self.assertIsNotNone(item['mean_excess_sector'])
        self.assertFalse(any(x['sessions']>=21 for x in report))

    def test_future_and_conflicting_flows(self):
        rows = self.snapshot['v4']['opportunities'][0]['evidence']
        rows.append(dict(rows[0], direction='decrease'))
        rows.append(dict(rows[0], published_at=(self.now+timedelta(hours=1)).isoformat(),source_url=self.url+'2'))
        pending = self.cycle()['pending']
        self.assertEqual(len(pending['evidence']),2)
        self.assertEqual(pending['votes']['AAPL']['insider'],0)
        self.assertEqual(pending['targets']['full'], pending['targets']['technical'])

    def test_paired_orders_and_costs(self):
        self.archive([self.event])
        first = self.cycle()
        self.assertIsNone(first['latest'])
        targets = first['pending']['targets']
        self.assertNotEqual(targets['full'],targets['without_insider'])
        self.assertNotEqual(targets['full'],targets['without_legal'])
        self.assertEqual(targets['full'],targets['without_statement'])
        self.assertLessEqual(sum(targets['full'].values()),.8)
        self.assertLessEqual(sum(targets['full'].get(s,0.) for s in ('AAPL','MSFT','NVDA')),.35)
        self.snapshot.clear()
        self.assertEqual(first,self.cycle())
        second = self.cycle(151)
        self.assertEqual(second['latest']['decision'],first['pending'])
        results = second['latest']['results']
        self.assertGreater(results['base']['full']['costs'],0)
        self.assertGreater(results['double']['full']['costs'],results['base']['full']['costs'])
        self.assertEqual(results['base']['cash']['net'],0)
        self.assertEqual(second['latest']['marginal_net']['statement'],0)
        self.assertEqual(second,self.cycle(151))
        self.assertFalse(second['promotion_authorized'])
        self.assertFalse((self.root/'state.json').exists())

    def test_delayed_open_and_catchup(self):
        first = self.cycle(now=self.now+timedelta(hours=18))
        self.assertIsNone(self.cycle(151)['latest'])
        last = self.cycle(155)
        self.assertEqual(last['latest']['decision'],first['pending'])
        self.assertEqual(last['latest']['date'],fixture(152)['SPY'][-1]['date'])
        self.assertEqual(last['tournament']['settled'],1)
        self.assertEqual(last['skipped'],4)

    def test_restore_guards(self):
        self.cycle()
        with self.assertRaises(ValueError):
            v12.forward(self.root,self.h,'sip',self.snapshot,now=self.now)
        path = self.root/'v12_research.json'
        path.write_text(path.read_text().replace('"iex"','"sip"'))
        with self.assertRaises(ValueError):
            self.cycle(151)
        path.unlink()
        with self.assertRaises(ValueError):
            self.cycle(151)

    def test_holdout_cannot_reselect(self):
        self.cycle()
        row = self.cycle(151)['latest']
        rows = [copy.deepcopy(row) for _ in range(273)]
        for i, r in enumerate(rows):
            r['date'] = (self.now+timedelta(days=i)).date().isoformat()
        earlier = v12.tournament(rows[:126])
        self.assertNotIn('holdout',v12.tournament(rows[:272]))
        for r in rows[147:]:
            r['results']['base']['spy']['net'] = .2
        later = v12.tournament(rows)
        self.assertEqual(later['training'],earlier['training'])
        self.assertEqual(later['selected_on_training'],earlier['selected_on_training'])
        self.assertEqual(later['holdout']['base']['first'],rows[147]['date'])
        self.assertFalse(later['promotion_authorized'])
        self.assertEqual(later['holdout']['base']['ablations']['legal']['changed_sessions'],0)

    def test_risk_challenge_and_halt(self):
        self.cycle()
        ledger = v12.read(self.root)
        for scenario in ledger['accounts'].values():
            scenario['full']['halted'] = True
        v12.settle(ledger,fixture(151),150)
        self.assertEqual(ledger['journal'][0]['results']['base']['full']['fills'],0)
        r = v12.challenge('XOM', self.h, ledger['accounts']['base']['full'])
        self.assertIn('halt',r['counterargument'])
        self.assertAlmostEqual(r['uniform_10pct_shock'],-.08)

    def test_provider_rejects_conflicting_duplicate(self):
        bar = dict(t='2020-01-03T05:00:00Z',o=5,h=8,l=4,c=6,v=500)
        with patch.object(data,'expected_session',return_value='2020-01-03'), \
             patch.object(data,'request_json',return_value={'bars':{'SPY':[bar,dict(bar,c=7)]}}):
            with self.assertRaisesRegex(ValueError,'Conflicting'):
                data.collect(self.now)

    def test_observed_analogues_use_first_decision(self):
        self.cycle()
        self.cycle(151)
        latest = self.cycle(160)
        row = next(x for x in latest['observed_studies'] if x['sessions']==5)
        self.assertEqual(row['topic'],'insider_increase')
        self.assertEqual(row['windows'],1)

    def test_crash_reduces_all_risky_targets(self):
        self.h['SPY'][-1].update(o=60, c=60, l=59)
        result = v12.forward(self.root,self.h,'iex',self.snapshot,now=self.now)
        self.assertEqual(result['pending']['regime']['label'],'crash')
        self.assertEqual(result['pending']['targets']['full'],{})
        self.assertEqual(result['pending']['targets']['spy'],'SPY')

    def test_readonly_alpaca_pagination(self):
        from types import SimpleNamespace
        import sys
        days = [self.now-timedelta(days=i) for i in reversed(range(499))]
        rows = [dict(t=d.date().isoformat()+'T05:00:00Z',o=1,h=2,l=.5,c=1,v=10) for d in days]
        pages = [{'bars':{'SPY':rows}, 'next_page_token':'page2'}, {'bars':{'JPM':rows}}]
        calendar = SimpleNamespace(schedule=lambda **kw:SimpleNamespace(index=days))
        module = SimpleNamespace(get_calendar=lambda name:calendar)
        with patch.dict(sys.modules,{'pandas_market_calendars':module}), \
             patch.object(data,'SYMBOLS',('SPY','JPM')), \
             patch.object(data,'expected_session',return_value=days[-1].date().isoformat()), \
             patch.object(data,'request_json',side_effect=pages) as request:
            bars,_ = data.collect(self.now)
        self.assertEqual(len(bars['JPM']),499)
        self.assertEqual(request.call_args.args[1]['page_token'],'page2')
        self.assertEqual(request.call_args.args[0],'/v2/stocks/bars')

    def test_private_daily_retry_and_research_reporting(self):
        import json
        from types import SimpleNamespace
        from contextlib import redirect_stdout
        from io import StringIO
        from advisor import run
        from test_engine import fixture as small
        args = SimpleNamespace(output=self.root, research_only=False, no_context=False, legal_archive=None)
        state = run.run_cycle(small())
        with patch.object(run,'collect_cached',return_value=(self.h,'iex')), \
             patch.object(run,'run_cycle',return_value=state), \
             patch.object(run.context,'collect_context',return_value={}), redirect_stdout(StringIO()):
            run.execute(args)
            before = (self.root/'v12_research.json').read_bytes()
            run.execute(args)
            args.research_only = True
            run.execute(args)
        self.assertEqual((self.root/'v12_research.json').read_bytes(),before)
        self.assertIn('Do these signals help?',(self.root/'dashboard.html').read_text())
        self.assertIn('Counterargument',(self.root/'latest.md').read_text())
        self.assertEqual(json.loads((self.root/'research_latest.json').read_text())['v12']['tournament']['settled'],0)
