import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import collect_v11 as c
import court_worker as w
from advisor import court_review, court_status, v8, v11

NOW = datetime(2026, 12, 23, 17, 17, tzinfo=timezone.utc)
FOUR = timedelta(hours=4)


def ok(job, now, token):
    return dict(name=job['name'], status='ok'), []


def checkpoint(key, rows):
    return dict(version=v8.VERSION, identity=c.identity(key), rows=rows, checksum=v8.digest(rows))


class BackgroundTests(unittest.TestCase):
    def test_two_in_flight_no_inline_retries_and_all_covered(self):
        barrier = Barrier(2, timeout=3)
        def pair(job, now, token):
            barrier.wait()
            return ok(job, now, token)
        run, _ = w.cycle(NOW, 'dummy', {}, [], pair)
        self.assertEqual(run['attempts'], 4)
        self.assertEqual(set(run['companies']), set(w.expand.BASE))
        self.assertTrue(all(x['status']=='current' for x in court_status.coverage(run,NOW).values()))
        self.assertTrue(all(x['status']=='stale' for x in court_status.coverage(run,NOW+FOUR+timedelta(seconds=1)).values()))

    def test_mixed_timeout_sleep_until_next_cycle(self):
        first, _ = w.cycle(NOW, 'dummy', {}, [], ok)
        def mixed(job, now, token):
            if 'AAPL' in job['symbols']:
                return dict(name=job['name'],status='TimeoutError'), []
            return ok(job, now, token)
        second, _ = w.cycle(NOW+FOUR, 'dummy', first, [], mixed)
        self.assertEqual(second['companies']['AAPL']['last_success'], NOW.isoformat())
        self.assertEqual(court_status.coverage(second, NOW+FOUR)['AAPL']['status'],'stale')
        self.assertEqual(court_status.coverage(second, NOW+FOUR)['MSFT']['status'],'current')
        self.assertEqual(w.live_job(['AAPL','AMZN'], NOW+2*FOUR, second)['start'],'2026-12-23')
        third, _ = w.cycle(NOW+2*FOUR, 'dummy', second, [], ok)
        self.assertIsNone(third['live']['AAPL+AMZN']['pending'])

    def test_cooldown_stops_later_batches_and_crosses_runs(self):
        def throttled(job, now, token):
            return dict(name=job['name'],status='rate_limited',retry_at=(now+FOUR*2).isoformat()), []
        first, _ = w.cycle(NOW,'dummy',{},[dict(name='supreme_court')],throttled)
        self.assertEqual(first['attempts'],2)
        self.assertEqual(len(first['queue']),1)
        second, _ = w.cycle(NOW+FOUR,'dummy',first,list(first['queue']),Mock(side_effect=AssertionError))
        self.assertEqual(second['attempts'],0)
        third, _ = w.cycle(NOW+2*FOUR,'dummy',second,list(second['queue']),ok)
        self.assertEqual(third['attempts'],5)
        self.assertFalse(third['queue'])

    def test_auth_and_missing_secret_do_not_loop(self):
        no_key, _ = w.cycle(NOW,None,{},[],Mock(side_effect=AssertionError))
        self.assertEqual(no_key['attempts'],0)
        with patch.object(c.Fetch,'json',side_effect=HTTPError(w.SEARCH,401,'',{},None)):
            bad, _ = w.cycle(NOW,'dummy',{},[])
        self.assertEqual(bad['attempts'],2)
        self.assertNotIn('dummy',json.dumps(bad))

    def test_pagination_keeps_window_and_rejects_redirects(self):
        with patch.object(c.Fetch,'json',return_value=dict(results=[],next=w.SEARCH+'?cursor=abc&token=secret')):
            first, _ = w.cycle(NOW,'dummy',{},[])
        self.assertNotIn('secret',json.dumps(first))
        job = w.live_job(['AAPL','AMZN'],NOW+2*FOUR,first)
        self.assertEqual(w.params(job)['cursor'],'abc')
        self.assertEqual(job['end'],'2026-12-23')
        self.assertIsNone(first['companies']['AAPL']['last_success'])
        with self.assertRaises(ValueError):
            w.continuation('https://example.org/?cursor=test')
        with patch.object(c.Fetch,'json',return_value=dict(results=[],next='https://example.org/?page=3')):
            check, _ = w.fetch_page(job,NOW,'dummy')
        self.assertEqual(check['status'],'ValueError')

    def test_new_filing_on_old_docket_and_partial_response(self):
        job = w.live_job(['AAPL','AMZN'],NOW,{})
        self.assertIn('entry_date_filed:[',w.params(job)['q'])
        raw = dict(results=[dict(caseName='Apple Inc lawsuit',docket_id=200,dateFiled='2012-01-01',
                           recap_documents=[dict(id=22,entry_date_filed='2026-12-22',description='complaint')])])
        with patch.object(c.Fetch,'json',return_value=raw):
            check, rows = w.fetch_page(job,NOW,'dummy')
            self.assertEqual(check['status'],'ok')
            self.assertEqual([r['source_id'] for r in rows],['document:22'])
            raw['results'].append({})
            check, _ = w.fetch_page(job,NOW,'dummy')
            self.assertEqual(check['status'],'partial')

    def test_migrate_failed_core_discovery_and_backfill(self):
        plan = c.court_plan(w.expand.rotating_symbols({},NOW)[:1],[],*w.expand.backfill_window(NOW))
        plan.append(dict(name='courtlistener_ABNB',query='"airbnb inc"'))
        legacy = [dict(collected_at=NOW.isoformat(),court_pending=plan)]
        jobs = w.extra_jobs(NOW,{}, {}, legacy, [])
        self.assertEqual([j['name'] for j in jobs], ['supreme_court','historical_court','courtlistener_ABNB'])
        distinct = dict(plan[1], query='"Microsoft Corporation" filedAfter:2022-06-01')
        more = [dict(legacy[0], court_pending=plan+[distinct])]
        self.assertEqual(len(w.extra_jobs(NOW,{}, {}, more, [])),4)
        self.assertNotIn('filedAfter:',w.params(jobs[1])['q'])
        run, _ = w.cycle(NOW,'dummy',{},jobs,ok)
        self.assertIn('JPM',run['companies'])
        self.assertEqual(len(run['queue']),2)
        self.assertEqual(w.extra_jobs(NOW,{},run,legacy,[]),run['queue'])

    def test_journal_commits_before_success_and_first_seen_is_stable(self):
        docs, writes = {}, []
        def load(key,remote,folder):
            def put(doc):
                docs[key] = json.loads(json.dumps(doc))
                writes.append(key)
            archive = Mock()
            archive.put.side_effect = put
            return json.loads(json.dumps(docs.get(key,checkpoint(key,{})))), archive, None
        raw = dict(results=[dict(caseName='Apple Inc complaint',docket_id=200,dateFiled='2026-12-22')])
        with patch.dict(os.environ,{'COURTLISTENER_API_TOKEN':'dummy'},clear=True), \
             patch.object(w,'load',side_effect=load), patch.object(c.Fetch,'json',return_value=raw):
            w.run(NOW,Path('.'))
            self.assertEqual(writes,['2026-12','court-health/2026-12'])
            w.run(NOW+FOUR,Path('.'))
            self.assertEqual(writes.count('2026-12'),1)
            row, = docs['2026-12']['rows'].values()
            self.assertEqual(row['first_seen_at'],NOW.isoformat())
            self.assertNotIn('dummy',json.dumps(docs))

    @patch.dict(os.environ,{'COURTLISTENER_API_TOKEN':'dummy'},clear=True)
    def test_regular_collection_uses_cache_even_if_token_present(self):
        with patch.object(c.Fetch,'get',side_effect=TimeoutError), patch.object(c,'run_courts') as network:
            _, health = c.collect(NOW,c.Fetch(),cached_courts={'status':'partial'})
        network.assert_not_called()
        self.assertEqual(health['courtlistener']['status'],'partial')

    def test_private_priority_and_cached_results_with_failed_checks(self):
        state = dict(account=dict(positions={'XOM':5,'AMZN':0}),capital_tiers=dict(accounts={
            '500':dict(account=dict(asset='MSFT',holding=1))}))
        self.assertEqual(list(court_review.priorities(state,'JPM, XOM'))[:3],['MSFT','XOM','JPM'])
        run, _ = w.cycle(NOW,None,{},[],ok)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = 'court-health/2026-12'
            v8.atomic_json(root/key/'checkpoint.json',checkpoint(key,{'id':run}))
            rows = {}
            for i, name in enumerate(['JPMorgan Chase','Apple Inc','ExxonMobil','Microsoft Corporation']):
                row = v11.event('courtlistener',str(i),w.SEARCH,name+' <test> lawsuit',NOW,day='2026-12-23')
                if i==3:
                    row['collection_mode']='historical_backfill'
                rows[row['revision']]=row
            v8.atomic_json(root/'2026-12/checkpoint.json',checkpoint('2026-12',rows))
            summary = court_review.review(root,NOW,state,'JPM')
            self.assertEqual([x['priority'] for x in summary['matches']],['holding','watchlist','other','historical'])
            self.assertEqual(len(summary['stale']),8)
            self.assertNotIn('holding',json.dumps(run))
            (root/key/'checkpoint.json').write_text('{}')
            self.assertEqual(len(court_review.review(root,NOW,state)['stale']),8)

    def test_previous_month_and_tamper_detection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = 'court-health/2026-12'
            path = root/key/'checkpoint.json'
            run, _ = w.cycle(NOW,'dummy',{},[],ok)
            doc = checkpoint(key,{'first':run})
            v8.atomic_json(path,doc)
            self.assertEqual(court_status.read(root,NOW+timedelta(days=9)),run)
            doc['rows']['first']['attempts']+=1
            v8.atomic_json(path,doc)
            with self.assertRaises(ValueError):
                court_status.read(root,NOW)

    def test_stale_on_prolonged_catchup(self):
        previous, _ = w.cycle(NOW,'dummy',{},[],ok)
        later = NOW+timedelta(days=20)
        job = w.live_job(['AAPL','AMZN'],later,previous)
        self.assertEqual(job['start'],'2026-12-23')
        self.assertEqual(job['end'],'2026-12-29')
        current, _ = w.cycle(later,'dummy',previous,[],ok)
        self.assertEqual(current['companies']['AAPL']['status'],'catching_up')
        self.assertEqual(w.live_job(['AAPL','AMZN'],later+FOUR,current)['start'],'2026-12-29')
        self.assertEqual(court_status.coverage(current,later)['AAPL']['status'],'stale')

    def test_only_valid_pagination_advances_and_cooldown_honored(self):
        job = w.live_job(['AAPL','AMZN'],NOW,{})
        error = HTTPError(w.SEARCH,429,'',{'Retry-After':'18000'},None)
        with patch('collect_v11.build_opener') as opener:
            opener.return_value.open.side_effect = error
            check, _ = w.fetch_page(job,NOW,'dummy')
            self.assertEqual(opener.return_value.open.call_count,1)
            self.assertEqual(check['status'],'rate_limited')
            self.assertGreater(v11.stamp(check['retry_at']),NOW+FOUR)

    def test_private_dashboard_and_operations_expose_staleness(self):
        from advisor import dashboard, run, v5
        from test_engine import fixture
        state = run.run_cycle(fixture())
        review = court_review.review(None,NOW,state,'WMT')
        snapshot = dict(court_review=review)
        self.assertEqual(v5.source_health(snapshot,NOW)['courtlistener']['status'],'stale')
        self.assertIn('Stale or missing searches', dashboard.render(state,snapshot))
        self.assertEqual(review['companies'][0]['symbol'],'WMT')
