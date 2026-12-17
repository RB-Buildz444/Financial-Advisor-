import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from advisor import v5, data, run
from types import SimpleNamespace

class V5Tests(unittest.TestCase):
    def test_readiness_fails_closed(self):
        probes = {k:"ok" for k in v5.REQUIRED}
        probes["fred"] = "not_configured"
        self.assertTrue(v5.readiness(probes)["ready"])
        probes["sec"] = "partial"
        self.assertFalse(v5.readiness(probes)["ready"])
        del probes["market_bars"]
        self.assertIn("market_bars", v5.readiness(probes)["blocking_sources"])

    def test_source_health_stale_future(self):
        now = datetime(2026,1,1,tzinfo=timezone.utc)
        snap = {"news":{"status":"ok","collected_at":(now-timedelta(hours=2)).isoformat()},
                "intraday":{"status":"ok","collected_at":(now+timedelta(minutes=1)).isoformat()}}
        rows = v5.source_health(snap,now)
        self.assertEqual(rows["news"]["status"],"stale")
        self.assertEqual(rows["intraday"]["status"],"stale")
        self.assertEqual(rows["macro"]["status"],"not_collected")

    def test_health_redacts_and_preserves_heartbeat(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            v5.health(p,"daily","complete","completed")
            row = v5.health(p,"research","collect","failed",error=RuntimeError("secret"))
            self.assertIn("daily",row["last_success"])
            self.assertNotIn("secret",(p/"operations.json").read_text())
            self.assertFalse((p/"state.json").exists())

    def test_checkpoint_not_reset(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            self.assertIsNone(v5.read_state(p))
            (p/"dashboard.html").write_text("prior")
            with self.assertRaises(RuntimeError): v5.read_state(p)
            (p/"state.json").write_text("{}")
            with self.assertRaises(ValueError): v5.read_state(p)

    def test_overlapping_learning_not_promoted(self):
        rows = {str(i):{"families":["insider"],"outcome":{"baseline":"2026-01-01",
                    "end":"2026-01-08","excess":.1}} for i in range(50)}
        r = v5.signal_review({"hypotheses":rows})[0]
        self.assertEqual(r["independent_windows"],1)
        self.assertFalse(r["trade_authorized"])
        self.assertEqual(r["status"],"insufficient_or_inconsistent")

    def test_run_failure_does_not_reset_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            original = '{"schema":1,"account":{}}'
            (p/"state.json").write_text(original)
            args = SimpleNamespace(output=p,research_only=False,no_context=True)
            with patch.object(run,"collect_cached",side_effect=RuntimeError("network")):
                with self.assertRaises(RuntimeError): run.execute(args)
            self.assertEqual((p/"state.json").read_text(),original)
            health = json.loads((p/"operations.json").read_text())
            self.assertEqual(health["stage"],"market_data")
            self.assertEqual(health["status"],"failed")

    def test_offline_window_and_validation(self):
        start = datetime(2020,1,1)
        bars = [{"date":(start+timedelta(days=i)).date().isoformat(),"o":100+i,
                 "h":101+i,"l":99+i,"c":100+i,"v":1000} for i in range(252)]
        h = {s:list(bars) for s in data.SYMBOLS}
        with patch.object(v5.v3,"replay",return_value={"return":.02}), patch.object(v5.v3,"crisis_replay",return_value={}):
            r = v5.historical(h)
        self.assertEqual(len(r["windows"]),2)
        self.assertEqual(r["status"],"diagnostic_only")
        h["SPY"] = bars[:-1]
        with self.assertRaises(ValueError): v5.historical(h)
