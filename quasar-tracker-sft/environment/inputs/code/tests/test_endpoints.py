import unittest

from agentrun.tools.registry import ToolArgumentError, check_args
from agentrun.tracker_client import endpoints as ep


class EndpointsTest(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(ep.run_info("sweep-a/2").path, "/v2/runs/sweep-a%2F2")
        m = ep.metric("baseline", "val_loss", agg="min")
        self.assertEqual((m.path, m.params), ("/v2/runs/baseline/metrics/val_loss", {"agg": "min"}))
        m = ep.metric("baseline", "val_loss", step=4000)
        self.assertEqual(m.params, {"step": 4000})
        self.assertEqual(ep.history("b", "val_acc", 250).params, {"every": 250})

    def test_rejects(self):
        for bad in (lambda: ep.metric("r", "k"), lambda: ep.metric("r", "k", agg="last", step=1),
                    lambda: ep.metric("r", "k", agg="mean"), lambda: ep.history("r", "k", 0),
                    lambda: ep.list_runs(limit=0), lambda: ep.list_runs(state="paused"), lambda: ep.run_info("")):
            with self.assertRaises(ep.EndpointError):
                bad()

    def test_family(self):
        self.assertEqual(ep.family("/tracker/v2/runs?limit=5"), "runs")
        self.assertEqual(ep.family("/tracker/v2/runs/baseline"), "run")
        self.assertEqual(ep.family("/tracker/v2/runs/baseline/metrics/val_loss?agg=last"), "metric")
        self.assertEqual(ep.family("/tracker/v2/runs/baseline/history/val_loss?every=50"), "history")


class ArgsTest(unittest.TestCase):
    def test_check_args(self):
        self.assertEqual(check_args("get_metric", {"run": "a", "key": "val_loss", "agg": "max"}),
                         {"run": "a", "key": "val_loss", "agg": "max"})
        with self.assertRaises(ToolArgumentError):
            check_args("get_metric", {"run": "a"})
        with self.assertRaises(ToolArgumentError):
            check_args("get_history", {"run": "a", "key": "k", "every": True})
        with self.assertRaises(ToolArgumentError):
            check_args("get_run", {"run": "a", "project": "p"})
        with self.assertRaises(ToolArgumentError):
            check_args("delete_run", {"run": "a"})


if __name__ == "__main__":
    unittest.main()
