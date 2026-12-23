import io
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, call
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import collect_v11 as c

NOW = datetime(2026, 12, 23, 17, tzinfo=timezone.utc)
URL = 'https://www.courtlistener.com/api/rest/v4/search/'


class CourtRecovery(unittest.TestCase):
    @patch('collect_v11.time.sleep')
    @patch('collect_v11.build_opener')
    def test_timeout_gateway_success_and_cache(self, opener, sleep):
        get = opener.return_value.open
        get.side_effect = [TimeoutError(), HTTPError(URL, 502, '', {}, None), io.BytesIO(b'{}')]
        f = c.Fetch(now=NOW)
        for _ in range(2):
            self.assertEqual(f.json(URL, 'courtlistener'), {})
        self.assertEqual([x.kwargs['timeout'] for x in get.call_args_list], [30]*3)
        self.assertEqual(sleep.call_args_list, [call(2),call(4)])
        self.assertEqual((f.requests,f.cache_hits), (3,1))

    @patch('collect_v11.time.sleep')
    @patch('collect_v11.build_opener')
    def test_global_and_per_query_limit(self, opener, sleep):
        get = opener.return_value.open
        get.side_effect = TimeoutError()
        for budget, tries in [(1,1), (8,3)]:
            f = c.Fetch(now=NOW, budget=budget)
            with self.assertRaises(TimeoutError):
                f.get(URL, 'courtlistener')
            self.assertEqual(f.requests, tries)
        self.assertEqual(sleep.call_count, 2)

    @patch('collect_v11.time.sleep')
    @patch('collect_v11.build_opener')
    def test_no_retries_for_auth_or_server_cooldown(self, opener, sleep):
        get = opener.return_value.open
        get.side_effect = [HTTPError(URL,401,'',{},None),HTTPError(URL,503,'',{'Retry-After':'900'},None)]
        f = c.Fetch(now=NOW)
        with self.assertRaises(HTTPError):
            f.get(URL, 'courtlistener')
        with self.assertRaises(c.DeferredSource):
            f.get(URL, 'courtlistener')
        with self.assertRaises(c.DeferredSource):
            f.get(URL+'?q=next','courtlistener')
        self.assertGreaterEqual(f.cooldowns['courtlistener'],NOW+timedelta(seconds=900))
        self.assertEqual(get.call_count, 2)
        sleep.assert_not_called()

    @patch.dict(os.environ, {'COURTLISTENER_API_TOKEN':'example-token'}, clear=True)
    @patch('collect_v11.time.sleep')
    @patch('collect_v11.build_opener')
    def test_save_success_resume_only_missing_within_five(self, opener, sleep):
        requests = []
        def respond(req, timeout):
            if not req.full_url.startswith(URL):
                raise ValueError('other feeds disabled')
            requests.append(req.full_url)
            if 3 <= len(requests) <= 5:
                raise TimeoutError()
            return io.BytesIO(b'{"results":[]}')
        opener.return_value.open.side_effect = respond
        first = c.Fetch(now=NOW)
        _, health = c.collect(NOW,first)
        self.assertEqual(len(requests),5)
        self.assertEqual(len(set(requests)),4)
        self.assertEqual(len(first.court_pending),2)
        self.assertEqual(health['supreme_court']['failure_phase'],'opening_request')
        prev = dict(collected_at=NOW.isoformat(), sources=health, court_pending=first.court_pending)
        self.assertNotIn('example-token',json.dumps(prev))
        later = c.Fetch(now=NOW,previous_health=[prev])
        _, results = c.collect(NOW,later,previous_health=[prev])
        self.assertEqual(len(requests),7)
        self.assertNotIn(requests[0],requests[5:])
        self.assertFalse(later.court_pending)
        self.assertIn('reused_completed_daily_query', {x['status'] for x in results.values()})

    def test_previous_window_survives_rotation(self):
        plan = c.court_plan(['AAPL'],[],*c.expand.backfill_window(NOW))
        pending = plan[-1]
        nextday = NOW+timedelta(days=1)
        new = c.court_plan(['MSFT'],[],*c.expand.backfill_window(nextday))
        queue = list(c.court_queue(new,[dict(collected_at=NOW.isoformat(),court_pending=[pending])]))
        self.assertEqual(queue[0],pending)
        self.assertEqual(queue[1:],new)
        f = c.Fetch()
        with patch.object(f,'json',return_value={'results':[]}) as read:
            _,_,_,window = c.search_court(f,'test',queue[0],nextday)
        query = parse_qs(urlsplit(read.call_args.args[0]).query)
        self.assertEqual(query['q'],[pending['query']])
        self.assertEqual(window['start'],pending['start'])

    @patch.dict(os.environ, {'COURTLISTENER_API_TOKEN':'example-token'}, clear=True)
    @patch('collect_v11.time.sleep')
    @patch('collect_v11.build_opener')
    def test_all_five_searches_attempted_before_repeats(self, opener, sleep):
        calls = []
        def respond(req, timeout):
            if not req.full_url.startswith(URL):
                raise ValueError('other feeds disabled')
            calls.append(req.full_url)
            raise TimeoutError()
        opener.return_value.open.side_effect = respond
        f = c.Fetch(now=NOW)
        with patch.object(c.expand,'discovery_symbols',return_value=['MSFT']):
            c.collect(NOW,f)
        self.assertEqual(len(set(calls)),5)
        self.assertEqual(len(f.court_pending),5)
        self.assertEqual(f.provider_requests['courtlistener'],5)
        sleep.assert_not_called()
