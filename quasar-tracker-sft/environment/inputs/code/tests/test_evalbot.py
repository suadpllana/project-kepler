import math
import unittest

from agentrun.jobs import get_job_kind
from agentrun.jobs.evalbot import RegressionChecker, final_value, stall_step

from .fake_tracker import FakeRun, FakeTools


def spec(run, reference=None, keys=("val_loss",)):
    slots = {"run": run, "keys": list(keys)}
    if reference:
        slots["reference"] = reference
    return {"qid": "eb-1", "project": "p", "template": "regression", "slots": slots}


GATE = {"tolerance": 0.02, "smooth": 3, "min_points": 8, "every": 500, "stall_frac": 0.35}


class CurveTest(unittest.TestCase):
    def test_final_value_smooths(self):
        pts = [[i, 1.0] for i in range(10)] + [[10, 0.0]]
        self.assertGreater(final_value(pts, 5), 0.0)
        self.assertEqual(final_value(pts, 1), 0.0)
        self.assertIsNone(final_value([[0, float("nan")]], 3))

    def test_stall_step(self):
        flat_early = [[s, 1.0 if s >= 1000 else 2.0 - s / 1000] for s in range(0, 10001, 500)]
        self.assertLessEqual(stall_step(flat_early, "val_loss", 1), 1500)
        improving = [[s, 2.0 - s / 10000] for s in range(0, 10001, 500)]
        self.assertGreaterEqual(stall_step(improving, "val_loss", 1), 9000)
        self.assertIsNone(stall_step([[0, 1.0]], "val_loss", 1))


class CheckerTest(unittest.IsolatedAsyncioTestCase):
    async def check(self, runs, s):
        checker = RegressionChecker(s, FakeTools(runs), GATE)
        await checker.run()
        return checker.verdict

    async def test_pass_against_equal_reference(self):
        v = await self.check([FakeRun("cand"), FakeRun("ref")], spec("cand", "ref"))
        self.assertEqual(v.status, "pass", v.reasons)
        self.assertAlmostEqual(v.metrics["val_loss"]["rel_vs_reference"], 0.0)

    async def test_regression_vs_reference(self):
        worse = FakeRun("cand", curve=lambda k, s: 1.1 * 2.0 / (1 + s / 1000.0))
        v = await self.check([worse, FakeRun("ref")], spec("cand", "ref"))
        self.assertEqual(v.status, "fail")
        self.assertIn("vs ref", v.reasons[0])

    async def test_accuracy_direction(self):
        def acc(top):
            return lambda k, s: top * (1 - math.exp(-s / 3000.0))

        v = await self.check([FakeRun("cand", curve=acc(0.9)), FakeRun("ref", curve=acc(0.8))],
                             spec("cand", "ref", keys=("val_acc",)))
        self.assertEqual(v.status, "pass", v.reasons)

    async def test_crashed_and_missing(self):
        v = await self.check([FakeRun("cand", state="crashed", step=100)], spec("cand"))
        self.assertEqual((v.status, v.reasons), ("fail", ["run crashed"]))
        v = await self.check([], spec("ghost"))
        self.assertEqual(v.status, "skipped")

    async def test_short_curve_is_not_judged(self):
        v = await self.check([FakeRun("cand", total_steps=2000)], spec("cand"))
        self.assertEqual(v.metrics["val_loss"]["status"], "insufficient_data")

    async def test_kind_summary(self):
        kind = get_job_kind("regression")
        checker = RegressionChecker(spec("cand"), FakeTools([FakeRun("cand")]), GATE)
        await checker.run()
        self.assertEqual(kind.summarize(spec("cand"), checker, None)["run"], "cand")
        self.assertEqual(kind.validate_spec({"qid": "x", "project": "p", "template": "t", "slots": {}}),
                         ["regression spec without a run"])


if __name__ == "__main__":
    unittest.main()
