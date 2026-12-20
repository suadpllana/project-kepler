import json
import tempfile
import unittest
from pathlib import Path

from agentrun.report import build_report, endpoint_family, per_minute


def ev(ts, name, **f):
    return json.dumps({"ts": ts, "ev": name, "worker": 0, **f}) + "\n"


class ReportTest(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "worker-0.jsonl"
            path.write_text(
                ev("2024-01-01T00:00:00.000Z", "worker_start")
                + ev("2024-01-01T00:00:01.000Z", "http_retry", reason="status 429", path="/v2/runs/a/history/val_loss")
                + ev("2024-01-01T00:00:05.000Z", "session_end", job="tracker-qa", status="ok",
                     calls=[{"tool": "get_run", "status": 200, "attempts": 2}, {"tool": "get_metric", "status": 502, "attempts": 1}])
                + ev("2024-01-01T00:01:05.000Z", "session_end", job="tracker-qa", status="failed", error="boom", calls=[])
                + ev("2024-01-01T00:01:06.000Z", "pool_stats", open=3, requests=10, read_timeouts=1)
                + ev("2024-01-01T00:01:11.000Z", "pool_stats", open=2, requests=14, read_timeouts=1)
            )
            rep = build_report(tmp).as_dict()
            mins = per_minute(tmp)
        self.assertEqual(rep["sessions"], {"tracker-qa/failed": 1, "tracker-qa/ok": 1})
        self.assertEqual(rep["tool_errors"], {"tracker-qa/get_metric/502": 1})
        self.assertEqual(rep["attempts_per_call"], {"1": 1, "2": 1})
        self.assertEqual(rep["retries_by_endpoint"], {"runs/*/history": 1})
        self.assertEqual(rep["pool"]["requests"], 14)
        self.assertEqual(rep["workers"][0]["max_open_conns"], 3)
        self.assertEqual(mins, [(0, 1), (1, 1)])

    def test_endpoint_family(self):
        self.assertEqual(endpoint_family("/v2/runs"), "runs")
        self.assertEqual(endpoint_family("/v2/runs/x"), "runs/*")
        self.assertEqual(endpoint_family("/v2/runs/x/metrics/val_loss"), "runs/*/metrics")


if __name__ == "__main__":
    unittest.main()
