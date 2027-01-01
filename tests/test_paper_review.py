import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from urllib.error import HTTPError

from advisor import (monitor, run, engine, dashboard, context, schedule,
                     public_economy, institutional, market_intelligence as mi, stress, v5)
from test_engine import fixture

NOW = datetime(2027, 1, 1, 17, tzinfo=timezone.utc)


class ReviewTests(unittest.TestCase):
    def test_cash_baseline_and_all_tiers_explain_fallback(self):
        h = fixture()
        for bars in h.values():
            for b in bars:
                b['c'] = b['o'] = 100
        s = run.run_cycle(h)
        self.assertEqual(s['pending']['target'], 'CASH')
        self.assertIn(monitor.FALLBACK,s['pending']['reason'])
        for x in s['capital_tiers']['accounts'].values():
            self.assertIn(monitor.FALLBACK, x['pending']['reason'])
        self.assertEqual(s['strategy_library'][engine.Strategy('cash').name]['status'], 'baseline')
        self.assertIn('Cash baseline', run.report(s))
        self.assertIn('Cash fallback', dashboard.render(s))
        self.assertIn('halt',monitor.explain(monitor.TREND,'CASH',True,[]))
        self.assertIn('entry',monitor.explain(monitor.TREND,'CASH',False,[]))
        self.assertEqual(monitor.reason(dict(strategy='cash:20:50:0.0', reason='validated rule')),monitor.FALLBACK)

    def test_eligible_and_rejection_reasons(self):
        x = dict(strategy=dict(kind='trend'), name=monitor.TREND.name, training=dict(score=.1),
                 validation=dict(score=-.0028, drawdown=.0512, **{'return':.0484}))
        self.assertIn('-0.28 points',monitor.explain(engine.Strategy('cash'),'CASH',False,[x]))
        self.assertIn('drawdown', monitor.verdict(x))
        x['validation'].update(score=.01,drawdown=.0384)
        self.assertEqual(monitor.verdict(x),'Eligible')

    def test_no_retroactive_fills_or_promotion(self):
        h = fixture()
        s = run.run_cycle(h, observed_at=NOW)
        self.assertEqual(len(s['experiments']),6)
        baseline = copy.deepcopy(s)
        self.assertEqual(run.run_cycle(h,s),baseline)
        s = run.run_cycle(fixture(541),s,observed_at=NOW)
        self.assertEqual(s['trend_observer']['skipped'],1)
        self.assertEqual(s['trend_observer']['account']['trades'],0)
        self.assertNotIn('trend_observer',s['experiments'])

    def test_isolation_gap_and_costs(self):
        initial = datetime(2024,1,1,tzinfo=timezone.utc)
        original = run.run_cycle(fixture(),observed_at=initial)
        alternate = copy.deepcopy(original)
        alternate['trend_observer']['pending']['target']='CASH'
        s,t = [run.run_cycle(fixture(543),x,observed_at=initial) for x in (original,alternate)]
        observed = s.pop('trend_observer')
        t.pop('trend_observer')
        self.assertEqual(s,t)
        self.assertGreater(observed['account']['costs'],0)
        self.assertEqual(observed['skipped'],2)
        self.assertEqual(len(observed['journal']),3)
        self.assertIsNone(observed['journal'][-1]['order'])

    def test_schedule(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(schedule.data,'expected_session',return_value='2026-12-31'):
            root = Path(tmp)
            with self.assertRaises(RuntimeError):
                schedule.due(root,NOW)
            for day, status, expected in [('2026-12-30','completed',True),('2026-12-31','completed',False),
                                          ('2026-12-31','failed',True)]:
                context.atomic_json(root/'state.json',dict(schema=1,account={},last_date=day))
                context.atomic_json(root/'operations.json',dict(mode='daily',status=status))
                self.assertEqual(schedule.due(root,NOW),expected)

    def test_deploy_cannot_advance_saved_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = run.run_cycle(fixture())
            del s['trend_observer']
            context.atomic_json(root/'state.json',s)
            args = SimpleNamespace(output=root,research_only=False,no_context=True,same_session=True)
            with patch.object(run,'collect_cached',return_value=(fixture(541),'fixture')), self.assertRaises(RuntimeError):
                run.execute(args)
            self.assertEqual(v5.read_state(root),s)
            with patch.object(run,'collect_cached',return_value=(fixture(),'fixture')),patch('builtins.print'):
                run.execute(args)
            new = v5.read_state(root)
            self.assertEqual(new.pop('trend_observer')['journal'],[])
            self.assertEqual(s,new)

    def test_crash_and_recovery_do_not_reset_halt(self):
        h = fixture(320)
        for bars in h.values():
            for bar in bars[131:]:
                bar['o'] *= .55
                bar['c'] *= .55
        result = stress.evaluate(h,126,155)
        self.assertTrue(result['crash']['spy_control']['halted'])
        self.assertTrue(result['combined']['spy_control']['halted'])
        self.assertAlmostEqual(result['follow_up']['spy_control'],0.)
        self.assertIn('trend_34_40',result['combined'])
        with self.assertRaises(ValueError):
            stress.evaluate(h,126,205)

    def test_no_missing_session_substitutions(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest('Calendar dependencies')
        days = pd.bdate_range(start='2020-01-01',periods=350)
        frame = pd.DataFrame(100., index=days, columns=pd.MultiIndex.from_product([['Open','Close'],stress.data.SYMBOLS]))
        bounds = days[130],days[170]
        result = stress.replay(frame,days,*bounds)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'stress.json'
            context.atomic_json(path,result)
            self.assertEqual(json.loads(path.read_text())['sessions'],41)
        with self.assertRaises(ValueError):
            stress.replay(frame.drop(days[160]),days,*bounds)


class CoverageTests(unittest.TestCase):
    def test_csv_filter_revisions_and_missing(self):
        feed = 'observation_date,DGS10\n2026-12-30,4.3\n2026-12-31,.\n2027-01-01,9\n'
        with patch.object(public_economy,'read',side_effect=[feed,'error','invalid']),patch.dict(os.environ,{},clear=True):
            result = public_economy.latest(NOW, ['DGS10','UNRATE'])
        self.assertIsNone(result['vintage'])
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['series']['DGS10']['observations'],[dict(date='2026-12-30',value=4.3)])

    def test_official_fallback_and_date_filter(self):
        rows = [dict(type='EFFR',effectiveDate=d,percentRate=4) for d in ('2026-12-31','2027-01-01')]
        with patch.object(public_economy,'read',side_effect=[TimeoutError(),json.dumps(dict(refRates=rows))]):
            result = public_economy.latest(NOW,['DFF'])
        self.assertEqual(result['status'],'ok')
        self.assertEqual(len(result['series']['DFF']['observations']),1)
        self.assertIn('New York Fed',result['source'])

    def test_no_key_calendar_filters_and_unfolds(self):
        def event(name,day='20270108'):
            return 'BEGIN:VEVENT\nSUMMARY:'+name+'\nDTSTART;VALUE=DATE-TIME:'+day+'T133000Z\nEND:VEVENT\n'
        bls = event('The Employment Situation') + event('Consumer Price Index') + event('Consumer Price Index','20260305')
        bea = event('GDP (Advance Estimate)') + event('Gross Domestic\r\n  Product, Q4')
        with patch.object(public_economy,'read',side_effect=[bls,bea]),patch.dict(os.environ,{},clear=True):
            result = institutional.economic_calendar(NOW)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(len(result['events']),3)

    def test_schedule_fallback_expiry_and_live_precedence(self):
        with patch.object(public_economy, 'read', side_effect=TimeoutError):
            result = public_economy.calendar(NOW)
            self.assertEqual([r['date'] for r in result['events']],
                             ['2027-01-08','2027-01-13','2027-02-05','2027-02-11'])
            self.assertEqual(result['failed'],['Gross Domestic Product'])
            self.assertFalse(public_economy.calendar(NOW.replace(year=2028))['events'])
        corrected = 'BEGIN:VEVENT\nSUMMARY:Consumer Price Index\nDTSTART:20270114T133000Z\nEND:VEVENT'
        with patch.object(public_economy,'read',side_effect=[corrected,TimeoutError()]):
            result = public_economy.calendar(NOW)
        self.assertEqual([e['date'] for e in result['events'] if e['release_id']==10],['2027-01-14'])

    def test_backlog_retry_and_cooldown(self):
        rows = [dict(id=str(i), symbol='X',form='4',published_at=NOW.isoformat(),document_url='xml') for i in range(55)]
        with patch.dict(os.environ,{'SEC_USER_AGENT':'fixture'}), patch.object(context,'STOCKS',['X']), \
             patch.object(context,'external',return_value={}), patch.object(mi,'filing_rows',return_value=rows), \
             patch.object(mi.time,'sleep'), patch.object(mi,'form4',return_value=([],[])), \
             patch.object(mi,'fetch_xml',return_value=b'') as get:
            opts = dict(mapping={'0':dict(ticker='X',cik_str=1)},known_parsed={'0:X'},previous={'1:X':{'xml_attempts':1}})
            self.assertEqual(mi.collect(NOW,**opts)['deferred_xml'],0)
            self.assertEqual(get.call_count,54)
            get.side_effect = HTTPError('xml',429,'wait',{},None)
            report = mi.collect(NOW,**opts)
            self.assertEqual(get.call_count,55)
            self.assertEqual(report['deferred_xml'],53)
            self.assertEqual(report['status'],'partial')

    def test_source_health_exposes_backlogs(self):
        snap = dict(public_filings=dict(status='partial',data=dict(deferred_xml=4)),
                    institutional_holdings=dict(status='partial',data=dict(failures=['manager'])),
                    court_review=dict(stale=[],pending_extras=3,last_cycle=NOW.isoformat()))
        result = v5.source_health(snap,NOW)
        self.assertEqual(result['public_filings']['deferred'],4)
        self.assertEqual(result['courtlistener']['stale_issuers'],0)
        self.assertEqual(result['courtlistener']['pending_extras'],3)
        self.assertEqual(result['institutional_holdings']['failures'],1)


class NewsReportingTests(unittest.TestCase):
    def test_news_status_and_sanitized_display(self):
        from advisor import news_watch
        article = dict(id=8, headline='Earnings <script>example</script>', symbols=['MSFT'],
                       created_at=NOW.isoformat())
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                context, 'request_json', return_value=dict(news=[article, {}])):
            snapshot = dict(news=news_watch.collect(Path(tmp), NOW))
        sources = v5.source_health(snapshot, NOW)
        self.assertEqual(sources['news']['status'], 'partial')
        self.assertEqual(sources['news']['pending'], 1)
        self.assertEqual(sources['news']['keyword_matches_shown'], 1)
        state = run.run_cycle(fixture())
        original = copy.deepcopy(state)
        html = dashboard.render(state, snapshot)
        self.assertIn('Incomplete coverage', html)
        self.assertIn('&lt;script&gt;example&lt;/script&gt;', html)
        self.assertNotIn('<script>example', html)
        self.assertIn('pending 1', run.report(state, sources=sources))
        self.assertEqual(state, original)
