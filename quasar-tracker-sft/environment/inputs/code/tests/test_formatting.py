import unittest

from agentrun.tools import formatting
from agentrun.tracker_client import MalformedResponse


class ViewsTest(unittest.TestCase):
    def test_run_view_keeps_only_answer_fields(self):
        body = {"name": "baseline", "state": "finished", "step": 100, "total_steps": 100, "tags": ["a"],
                "config": {"lr": 0.1}, "created_at": "x", "updated_at": "y"}
        self.assertEqual(formatting.run_view(body), {"state": "finished", "step": 100, "total_steps": 100,
                                                     "tags": ["a"], "config": {"lr": 0.1}, "updated_at": "y"})

    def test_run_view_rejects_other_shapes(self):
        with self.assertRaises(MalformedResponse):
            formatting.run_view({"key": "val_loss", "agg": "last", "step": 5, "value": 1.0})
        with self.assertRaises(MalformedResponse):
            formatting.run_view({"state": "finished", "step": 1, "total_steps": 1, "config": "lr=0.1"})
        with self.assertRaises(MalformedResponse):
            formatting.run_view([1, 2])

    def test_metric_view(self):
        self.assertEqual(formatting.metric_view({"key": "k", "step": 10, "value": 0.5}, None), {"value": 0.5})
        self.assertEqual(formatting.metric_view({"key": "k", "agg": "min", "step": 10, "value": 0.5}, "min"),
                         {"agg": "min", "step": 10, "value": 0.5})
        with self.assertRaises(MalformedResponse):
            formatting.metric_view({"key": "k", "step": 10, "value": "high"}, None)
        with self.assertRaises(MalformedResponse):
            formatting.metric_view({"runs": []}, "last")

    def test_history_view_regrids_and_caps(self):
        pts = [[s, 1.0 / (s + 1)] for s in range(0, 1001, 50)]
        out = formatting.history_view({"key": "k", "every": 50, "points": pts}, 250)
        self.assertEqual([p[0] for p in out["points"]], [0, 250, 500, 750, 1000])
        many = [[s, 0.0] for s in range(0, 2000)]
        capped = formatting.history_view({"points": many}, 1)["points"]
        self.assertLessEqual(len(capped), formatting.MAX_POINTS + 1)
        self.assertEqual(capped[-1][0], 1999)

    def test_history_view_rejects_bad_points(self):
        with self.assertRaises(MalformedResponse):
            formatting.history_view({"points": [[1, 2, 3]]}, 1)
        with self.assertRaises(MalformedResponse):
            formatting.history_view({"name": "baseline", "state": "running"}, 1)

    def test_list_view(self):
        body = {"runs": [{"name": f"r{i}", "state": "finished", "tags": [], "updated_at": "t", "extra": 1} for i in range(5)]}
        out = formatting.list_view(body, 3)
        self.assertEqual([r["name"] for r in out["runs"]], ["r0", "r1", "r2"])
        self.assertNotIn("extra", out["runs"][0])


if __name__ == "__main__":
    unittest.main()
