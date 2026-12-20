import random
import unittest

from agentrun.config import JobConfig
from agentrun.scheduler import job_schedule, lane_of, summarize


def job(name, rate):
    return JobConfig(name=name, kind="tracker_qa", tracker_url="http://x", questions="q.jsonl", dispatch_per_min=rate)


class SchedulerTest(unittest.TestCase):
    def test_rate(self):
        specs = [{"qid": f"q{i}"} for i in range(600)]
        sched = job_schedule(job("a", 60), random.Random(0), specs)
        self.assertEqual(len(sched), 600)
        span = sched[-1].at_s - sched[0].at_s
        self.assertAlmostEqual(span / 599, 1.0, delta=0.1)
        self.assertEqual([r.spec["qid"] for r in sched], [s["qid"] for s in specs])

    def test_deterministic(self):
        specs = [{"qid": f"q{i}"} for i in range(10)]
        a = job_schedule(job("a", 10), random.Random(3), specs)
        b = job_schedule(job("a", 10), random.Random(3), specs)
        self.assertEqual([r.at_s for r in a], [r.at_s for r in b])

    def test_lanes_stable_and_spread(self):
        projects = [f"proj-{i}" for i in range(200)]
        lanes = [lane_of(p, 8) for p in projects]
        self.assertEqual(lanes, [lane_of(p, 8) for p in projects])
        self.assertEqual(set(lanes), set(range(8)))

    def test_summary(self):
        specs = [{"qid": "a"}, {"qid": "b"}]
        sched = job_schedule(job("x", 30), random.Random(0), specs)
        self.assertEqual(summarize(sched)["per_job"], {"x": 2})
        self.assertEqual(summarize([]), {"releases": 0})


if __name__ == "__main__":
    unittest.main()
