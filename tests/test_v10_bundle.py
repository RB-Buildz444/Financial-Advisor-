"""Offline V10.3 download, audit, and interrupted replay tests."""
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.util import find_spec
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import audit_v10
import validation_v10 as replay
from advisor import data, v8, v10_bundle as bundle, financial_accuracy as fa


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'bundle'
        self.spec = bundle.manifest()
        self.payload = {name: name.encode() for name in bundle.FILES}
        self.enterContext(patch.object(bundle, 'MANIFEST', self.root / 'test.json'))
        self.pin()

    def pin(self):
        self.spec['files'] = {k: sha256(v).hexdigest() for k, v in self.payload.items()}
        bundle.MANIFEST.write_text(json.dumps(self.spec))

    def download(self, name, dest):
        dest.write_bytes(self.payload[name])

    def test_download_then_restore_without_network(self):
        with patch.object(bundle, 'download', side_effect=self.download) as fetch:
            self.assertEqual(bundle.prepare(self.folder), self.spec)
            self.assertEqual(bundle.prepare(self.folder), self.spec)
            self.assertEqual(fetch.call_count, 5)
        (self.folder / 'rates.csv').touch()
        with self.assertRaisesRegex(ValueError, 'Unexpected contents'):
            bundle.prepare(self.folder)

    def test_failed_download_never_publishes_partial_files(self):
        def interrupt(name, path):
            if name == bundle.FILES[-1]:
                raise OSError('interrupted')
            self.download(name, path)
        with patch.object(bundle, 'download', side_effect=interrupt), self.assertRaises(OSError):
            bundle.prepare(self.folder)
        self.assertEqual(list(self.root.iterdir()), [bundle.MANIFEST])
        self.payload['prices.parquet'] = b'new revision'
        with patch.object(bundle, 'download', side_effect=self.download), self.assertRaisesRegex(ValueError, 'prices.parquet'):
            bundle.prepare(self.folder)
        self.assertFalse(self.folder.exists())

    def test_reject_mixed_missing_or_linked_files(self):
        with patch.object(bundle, 'download', side_effect=self.download):
            bundle.prepare(self.folder)
        (self.folder / 'membership_intervals.parquet').write_bytes(b'stale')
        (self.folder / 'exit_gaps.csv').unlink()
        price = self.folder / 'prices.parquet'
        price.rename(self.root / 'outside')
        price.symlink_to(self.root / 'outside')
        with self.assertRaises(ValueError) as error:
            bundle.prepare(self.folder)
        for name in ('prices.parquet', 'membership_intervals.parquet', 'exit_gaps.csv'):
            self.assertIn(name, str(error.exception))

    def test_incomplete_manifest_stops_before_download(self):
        del self.payload['no_trade_days.csv']
        self.pin()
        with patch.object(bundle, 'download') as fetch, self.assertRaises(ValueError):
            bundle.prepare(self.folder)
        fetch.assert_not_called()

    def test_release_changes_cannot_replace_reviewed_digests(self):
        assets = [dict(name=n, digest='sha256:' + s) for n, s in self.spec['files'].items()]
        assets[-1]['digest'] = 'sha256:' + '0' * 64
        output = io.StringIO()
        with patch.object(bundle, 'urlopen', return_value=io.BytesIO(json.dumps(dict(assets=assets)).encode())), redirect_stdout(output):
            bundle.check_upstream()
        self.assertIn(assets[-1]['name'], output.getvalue())
        self.assertEqual(bundle.manifest(), self.spec)

    def test_reject_stale_audit_even_if_prices_match(self):
        audit = self.root / 'audit.json'
        stale = bundle.manifest()
        stale['files']['no_trade_days.csv'] = '0' * 64
        audit.write_text(json.dumps(dict(snapshot=stale, primary_sha256=stale['files']['prices.parquet'],
                                         scope='fixed_20_only', promotion_authorized=False)))
        with self.assertRaisesRegex(ValueError, 'dataset mismatch'):
            replay.read_audit(audit, self.spec, True)
        with self.assertRaisesRegex(ValueError, 'requires'):
            replay.read_audit(None, self.spec, True)

    def test_checkpoint_filters_before_writing_or_simulating(self):
        job = Mock()
        jobs = {'walk_forward': job}
        doc = dict(identity={'schema': 4}, version=v8.VERSION, rows={}, checksum=v8.digest({}))
        archive = Mock()
        path = self.root / 'checkpoint.json'
        for bad in (dict(doc, checksum='stale'), dict(doc, identity={'schema': 3}),
                    dict(doc, rows={'extra': {}}, checksum=v8.digest({'extra': {}}))):
            archive.read.return_value = bad, None
            with self.assertRaises(ValueError):
                replay.run_cases(doc['identity'], jobs, path, archive)
            self.assertFalse(path.exists())
        archive.put.assert_not_called()
        job.assert_not_called()

    def test_invalid_fold_and_accounting_rejected(self):
        row = dict(promotion_authorized=False, accounting={})
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            replay.validate_case('walk_forward', dict(row, folds=[]))
        with self.assertRaises(fa.FinancialError):
            replay.validate_case('walk_forward', dict(row, folds=[dict(candidate=row, control=row)]))

    def test_full_tournament_stays_locked(self):
        with patch('sys.argv', ['replay', '--root', str(self.root), '--output', 'unused']), \
                self.assertRaisesRegex(ValueError, 'Full tournament disabled'):
            replay.main()

    @unittest.skipUnless(all(find_spec(m) for m in ('pandas', 'pyarrow', 'pandas_market_calendars')),
                         'V10 workflow installs Parquet and NYSE calendar dependencies')
    def test_audit_replay_and_cross_runner_recovery(self):
        import pandas as pd
        import pandas_market_calendars as mcal

        days = mcal.get_calendar('NYSE').schedule('2005-01-03', '2025-12-31').index
        frame = pd.MultiIndex.from_product([data.SYMBOLS, days], names=['ticker', 'date']).to_frame(index=False)
        frame['open'] = frame['close'] = frame['adj_close'] = 100 + (frame.index % len(days)) / 10
        frame['volume'] = 1000000
        frame['source'] = 'synthetic'
        frame['dividends'] = frame['stock_splits'] = 0.
        self.payload['prices.parquet'] = frame.to_parquet(index=False)
        self.payload['membership_intervals.parquet'] = pd.DataFrame(
            [dict(ticker='AAPL', start=days[0], end=None)]).to_parquet(index=False)
        self.payload.update({n: b'ticker,date\n' for n in bundle.FILES if n.endswith('.csv')})
        self.pin()
        with patch.object(bundle, 'download', side_effect=self.download):
            bundle.prepare(self.folder)
        audit = self.root / 'audit.json'
        report = self.root / 'report.json'
        checkpoint = self.root / 'checkpoint-v10.3.json'
        self.enterContext(redirect_stdout(io.StringIO()))
        with patch('sys.argv', ['audit', '--prices', str(self.folder / 'prices.parquet'), '--output', str(audit)]), \
                patch.object(audit_v10, 'yahoo', return_value=({}, {})), patch.object(audit_v10, 'stooq', return_value=({}, {})):
            audit_v10.main()

        self.enterContext(patch('sys.argv', ['replay', '--root', str(self.folder), '--audit', str(audit),
                                             '--output', str(report), '--remote', '--quick']))
        journal, summary = Mock(), Mock()
        journal.read.return_value = None, None
        self.enterContext(patch.object(replay, 'Archive', side_effect=lambda i: summary if 'record_type' in i else journal))
        simulate = replay.v10.simulate

        def interrupt(m, spec, *args):
            if spec == replay.v10.BASE[1]:
                raise InterruptedError()
            return simulate(m, spec, *args)

        with patch.object(replay.v10, 'simulate', side_effect=interrupt), self.assertRaises(InterruptedError):
            replay.main()
        saved = journal.put.call_args.args[0]
        self.assertEqual(len(saved['rows']), 1)
        self.assertEqual(saved, json.loads(checkpoint.read_text()))
        checkpoint.unlink()
        journal.read.return_value = saved, 'sha'
        with patch.object(replay.v10, 'simulate', wraps=simulate) as restarted:
            replay.main()
        self.assertEqual(restarted.call_args_list[0].args[1], replay.v10.BASE[1])
        result = json.loads(report.read_text())
        self.assertEqual(len(result['experiments']), 11)
        self.assertEqual(result['coverage']['snapshot'], result['market_data_audit']['snapshot'])
        self.assertFalse(result['promotion_authorized'])
        self.assertFalse(result['financial_release']['provider_verified'])
        self.assertEqual(journal.put.call_count, 11)
        journal.read.return_value = journal.put.call_args.args[0], 'sha2'
        with patch.object(replay.v10, 'simulate', side_effect=AssertionError('duplicate case')):
            replay.main()
        (self.folder / 'rates.csv').write_text('DATE,DGS3MO\n2005-01-03,2.5\n')
        with self.assertRaisesRegex(ValueError, 'Incompatible experiment'):
            replay.main()
