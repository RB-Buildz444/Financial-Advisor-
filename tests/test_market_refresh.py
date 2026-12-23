import hashlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError

import refresh_v10 as market


class ReleaseTests(unittest.TestCase):
    @patch.dict(os.environ, {'GH_TOKEN':'placeholder'})
    @patch('refresh_v10.time.sleep')
    @patch('refresh_v10.time.time',return_value=1000)
    @patch('refresh_v10.urlopen')
    def test_auth_reset_and_backoff(self, read, clock, sleep):
        headers={'X-RateLimit-Remaining':'0','X-RateLimit-Reset':'1020','Retry-After':'10'}
        read.side_effect = [HTTPError('',403,'',headers,None), TimeoutError(), io.BytesIO(b'{}')]
        self.assertEqual(market.fetch_release(),{})
        req = read.call_args.args[0]
        self.assertEqual(req.get_header('Authorization'),'Bearer placeholder')
        self.assertNotIn('Authorization',req.headers)
        self.assertEqual(req.full_url,market.RELEASE_URL)
        self.assertEqual(sleep.call_args_list,[call(21),call(4)])

    @patch('refresh_v10.time.sleep')
    @patch('refresh_v10.urlopen')
    def test_no_early_retry_or_auth_loop(self, read, sleep):
        for code, headers in [(429,{'Retry-After':'1800'}),(403,{}),(401,{})]:
            read.side_effect = HTTPError('',code,'Forbidden',headers,None)
            with self.assertRaises(HTTPError):
                market.fetch_release()
        sleep.assert_not_called()
        self.assertEqual(read.call_count,3)

    @patch('refresh_v10.time.sleep')
    @patch('refresh_v10.urlopen',side_effect=TimeoutError())
    def test_bounded_network_retries(self, read, sleep):
        with self.assertRaises(TimeoutError):
            market.fetch_release()
        self.assertEqual(read.call_count,3)
        self.assertEqual(sleep.call_count,2)


class MarketCapture(unittest.TestCase):
    def setUp(self):
        try:
            import pandas as pd
            import pyarrow
            import pandas_market_calendars
        except ImportError:
            self.skipTest('Optional market dependencies')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)/'observations.json'
        self.status = self.out.with_name('refresh-status.json')
        self.args = ['refresh_v10','--output',str(self.out)]
        rows = [(d,'SPY') for d in pd.bdate_range(end='2026-12-21',periods=200)]
        rows += [(pd.Timestamp('2026-12-22'),s) for s in market.data.SYMBOLS]
        df = pd.DataFrame(rows,columns=['date','ticker'])
        df = df.assign(open=98.,close=100.,adj_close=100.,source='fixture')
        self.payload = df.to_parquet()
        self.release = {'assets':[{'name':'prices.parquet','browser_download_url':'https://github.com/example',
                         'digest':'sha256:'+hashlib.sha256(self.payload).hexdigest()}]}
        self.clock = self.enterContext(patch('refresh_v10.datetime',wraps=datetime))
        self.clock.now.return_value = datetime(2026,12,23,4,tzinfo=timezone.utc)
        self.enterContext(patch.dict(os.environ, {'GH_TOKEN':'placeholder'}, clear=True))
        self.fetch = self.enterContext(patch('refresh_v10.fetch_release',return_value=self.release))
        self.download = self.enterContext(patch('refresh_v10.urlopen',return_value=io.BytesIO(self.payload)))

    def invoke(self,*options):
        with patch('sys.argv',self.args+list(options)):
            market.main()

    def test_validation_only_and_repeat(self):
        with patch('refresh_v10.Archive') as archive:
            self.invoke('--check-only','--remote')
            archive.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertFalse(self.download.call_args.args[0].has_header('Authorization'))
        self.invoke()
        content = self.out.read_bytes()
        self.invoke()
        self.assertEqual(self.out.read_bytes(),content)
        self.assertEqual(json.loads(self.status.read_text())['status'],'already_observed')
        self.assertEqual(self.fetch.call_count,2)

    def test_previous_checkpoint_survives_failed_refresh(self):
        self.invoke()
        content = self.out.read_bytes()
        self.clock.now.return_value = datetime(2026,12,24,4,tzinfo=timezone.utc)
        self.fetch.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.invoke()
        self.assertEqual(self.out.read_bytes(),content)
        status = json.loads(self.status.read_text())
        self.assertEqual((status['status'],status['last_good_session']),('stale','2026-12-22'))

    def test_no_backdated_forecast(self):
        self.clock.now.return_value = datetime(2026,12,23,17,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,'too late'):
            self.invoke()
        self.assertFalse(self.out.exists())

    def test_incomplete_day_identifies_gaps_preserving_previous_file(self):
        prior = self.out.with_name('refresh-prices.parquet')
        prior.write_bytes(b'previous')
        self.clock.now.return_value = datetime(2026,12,24,4,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,'SPY through 2026-12-22'):
            self.invoke()
        self.assertEqual(prior.read_bytes(), b'previous')
        self.assertFalse(self.out.exists())

    def enable_backup(self):
        self.enterContext(patch.dict(os.environ,{'V11_ALPACA_API_KEY':'fixture','V11_ALPACA_API_SECRET':'fixture'}))
        self.fetch.side_effect = market.IncompleteRelease('late')
        rows = [dict(date='2026-12-22',c=99.,o=97.) for _ in range(200)]
        rows.append(dict(date='2026-12-22',c=100.,o=98.))
        history = {s:rows for s in market.data.SYMBOLS}
        return self.enterContext(patch.object(market.v11_expand,'prospective_prices',return_value=(history,'validated_calendar_iex')))

    def test_derived_backup_is_separate_and_idempotent(self):
        backup = self.enable_backup()
        self.invoke()
        self.assertFalse(self.out.exists())
        out = self.out.with_name('observations-alpaca-iex.json')
        saved = json.loads(out.read_text())['rows']['2026-12-22']
        self.assertEqual(saved['source'],'alpaca_iex')
        self.assertNotIn('bars',saved)
        self.assertEqual(saved['exposure'],.8)
        self.invoke()
        backup.assert_called_once()
        self.assertEqual(self.fetch.call_count,1)

    def test_wrong_day_backup_fails_closed(self):
        self.enable_backup()
        self.clock.now.return_value = datetime(2026,12,24,4,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,'session mismatch'):
            self.invoke()
        self.assertEqual(json.loads(self.status.read_text())['status'],'unavailable')

    def test_corruption_does_not_switch_sources(self):
        backup = self.enable_backup()
        self.fetch.side_effect = ValueError('checksum failure')
        with self.assertRaisesRegex(ValueError,'checksum failure'):
            self.invoke()
        backup.assert_not_called()
