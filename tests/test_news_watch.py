"""Dependency-free tests also run before the private news-only job."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from advisor import context, news_watch as watch

NOW = datetime(2027, 1, 1, 19, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def story(key=1, when=NOW, title='Earnings report'):
    return dict(id=key, created_at=when.isoformat(), updated_at=when.isoformat(),
                headline=title, symbols=['MSFT', 'SPY'], content='PRIVATE BODY')


class NewsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'news_watch.json'

    def scan(self, when, *responses):
        with patch.object(context, 'request_json', side_effect=responses) as get:
            result = watch.collect(self.root, when)
        for call in get.call_args_list:
            self.assertEqual(call.args[0], '/v1beta1/news')
            self.assertEqual(call.args[1]['include_content'], 'false')
        self.requests = [call.args[1] for call in get.call_args_list]
        return result

    def state(self):
        return json.loads(self.path.read_text())

    def test_long_weekend_with_failed_checks(self):
        self.scan(NOW, dict(news=[]))
        failure = self.scan(NOW+24*HOUR, RuntimeError('API SECRET'))
        self.assertEqual(failure['status'], 'unavailable')
        self.assertEqual(self.state()['last_complete'], NOW.isoformat())
        self.assertNotIn('API SECRET', self.path.read_text())
        monday = self.scan(NOW+78*HOUR, dict(news=[story(when=NOW+HOUR)]))
        self.assertLess(watch.instant(self.requests[0]['start']), NOW)
        self.assertEqual(monday['data']['watch']['new'], 1)
        self.assertEqual(monday['data']['articles'], [])  # Preserve daily 48-hour semantics.
        self.assertEqual(monday['data']['highlights'][0]['topic'], 'Earnings')

    def test_duplicate_and_revised_headlines(self):
        row = story()
        result = self.scan(NOW, dict(news=[row, row]))
        self.assertEqual(result['data']['watch']['new'], 1)
        self.assertNotIn('PRIVATE BODY', self.path.read_text())
        repeated = self.scan(NOW+HOUR, dict(news=[row, dict(row, symbols=['SPY','MSFT'])]))
        self.assertEqual(repeated['data']['watch']['revised'], 0)
        self.assertEqual(repeated['data']['watch']['new'], 0)
        changed = dict(row, updated_at=(NOW+2*HOUR).isoformat(), headline='Trading halt')
        self.scan(NOW+2*HOUR, dict(news=[changed]))
        state = self.state()
        self.assertEqual(state['records']['1']['first_seen_at'], NOW.isoformat())
        self.assertEqual(state['records']['1']['changed_at'], (NOW+2*HOUR).isoformat())
        self.assertEqual(state['revised'], 1)
        bumped = dict(changed, updated_at=(NOW+3*HOUR).isoformat())
        self.scan(NOW+3*HOUR, dict(news=[bumped]))
        self.assertEqual(self.state()['revised'], 0)
        self.assertEqual(self.state()['records']['1']['changed_at'], (NOW+2*HOUR).isoformat())

    def test_busy_window_resumes_after_latest_headlines(self):
        pages = [dict(news=[story(i*50+j) for j in range(50)], next_page_token=str(i+1))
                 for i in range(4)]
        first = self.scan(NOW, *pages)
        self.assertEqual(first['status'], 'partial')
        self.assertIsNone(self.state()['last_complete'])
        self.assertEqual(len(self.requests), 4)
        next_run = self.scan(NOW+4*HOUR, dict(news=[story(210, NOW+3*HOUR)]),
                             dict(news=[story(205)]))
        self.assertNotIn('page_token', self.requests[0])
        self.assertEqual(self.requests[1]['page_token'], '4')
        self.assertEqual(self.requests[1]['end'], NOW.isoformat())
        self.assertEqual(next_run['status'], 'ok')
        self.assertEqual(next_run['data']['watch']['new'], 2)
        self.assertEqual(len(self.state()['records']), 202)
        self.assertTrue(next_run['data']['truncated'])
        self.assertEqual(len(next_run['data']['articles']), 200)

    def test_unavailable_live_check_and_recovery(self):
        self.scan(NOW, dict(news=[story()]))
        for response in ({}, dict(news=None), TimeoutError('private')):
            result = self.scan(NOW+4*HOUR, response)
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(len(self.state()['records']), 1)
            self.assertEqual(self.state()['through'], NOW.isoformat())
        result = self.scan(NOW+8*HOUR, dict(news=[]))
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['data']['watch']['new'], 0)

    def test_repeated_token_does_not_advance(self):
        self.scan(NOW, dict(news=[]))
        page = dict(news=[], next_page_token='repeated')
        result = self.scan(NOW+4*HOUR, page, page)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(self.state()['through'], NOW.isoformat())

    def test_future_stale_and_incomplete_rows_are_not_fresh_news(self):
        self.scan(NOW, dict(news=[]))
        bad = [story(2, NOW+5*HOUR), story(3, NOW-HOUR), {}, dict(story(4), symbols=None),
               dict(story(5), updated_at='2027-01-01T19:00:00'), dict(story(6), headline='')]
        result = self.scan(NOW+4*HOUR, dict(news=[story(), *bad]))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(self.state()['records']), 1)
        self.assertEqual(self.state()['invalid'], len(bad))
        self.assertEqual(self.state()['last_complete'], NOW.isoformat())
        self.assertEqual(len(self.state()['pending']), 1)
        recovered = self.scan(NOW+8*HOUR, dict(news=[]), dict(news=[story()]))
        self.assertEqual(recovered['status'], 'ok')
        self.assertEqual(recovered['data']['watch']['new'], 0)

    def test_gap_beyond_retention_disclosed_and_records_expire(self):
        self.scan(NOW, dict(news=[story()]))
        gap = self.scan(NOW+8*24*HOUR, dict(news=[]))
        self.assertEqual(gap['status'], 'partial')
        self.assertEqual(gap['data']['watch']['expired'], 1)
        self.assertEqual(self.state()['records'], {})

    def test_corrupt_or_future_checkpoint_preserved(self):
        self.scan(NOW, dict(news=[]))
        for original in (self.path.read_text(), 'bad', '{"schema":0}'):
            self.path.write_text(original)
            result = self.scan(NOW-HOUR)
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(self.requests, [])
            self.assertEqual(self.path.read_text(), original)

    def test_scan_has_no_portfolio_or_daily_health_writes(self):
        original = {self.root/name: 'preserve' for name in (
            'state.json','operations.json','research_latest.json','v12_research.json','dashboard.html')}
        for path, value in original.items():
            path.write_text(value)
        summary = self.root/'summary'
        with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(summary)}), \
                patch.object(context, 'request_json', return_value={'news': []}), patch('builtins.print'):
            watch.main(self.root)
            with patch.object(context, 'request_json', side_effect=TimeoutError('SECRET')), self.assertRaises(SystemExit):
                watch.main(self.root)
        self.assertEqual({p:p.read_text() for p in original}, original)
        self.assertNotIn('SECRET', summary.read_text())
        self.assertEqual(set(self.root.iterdir()), set(original) | {self.path, summary})

    def test_daily_collection_uses_intermediate_stories(self):
        self.scan(NOW, dict(news=[story()]))
        with patch.object(context, 'request_json', return_value={'news': []}) as get, \
                patch.object(context, 'intraday', return_value={'status':'market_closed'}):
            daily = context.collect_context(self.root, NOW+4*HOUR, include_slow=False)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(daily['news']['data']['articles'][0]['id'], 1)
        self.assertEqual(daily['news']['data']['watch']['new'], 0)
