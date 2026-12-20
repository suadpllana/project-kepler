import unittest

from agentrun.teacher import Planner
from agentrun.teacher.templates import TEMPLATES

from .fake_tracker import FakeRun, FakeTools


def spec(template, qid="qa-1", **slots):
    return {"qid": qid, "project": "p", "template": template, "slots": slots, "question": "?"}


RUNS = [
    FakeRun("baseline", tags=["repro"]),
    FakeRun("sweep-a", tags=["repro"], config={"lr": 1e-3, "batch_size": 256}, curve=lambda k, s: 1.5 / (1 + s / 800.0)),
    FakeRun("pilot", state="running", step=4000, tags=["repro"]),
    FakeRun("smoke", state="crashed", step=120, tags=["repro"]),
]


class PlannerTest(unittest.IsolatedAsyncioTestCase):
    async def run_plan(self, s):
        tools = FakeTools(RUNS)
        t = await Planner(s, tools).run()
        return t, tools

    def tools_used(self, t):
        return [c["name"] for m in t.messages for c in m.get("tool_calls") or ()]

    async def test_every_template_answers_and_stays_in_its_tools(self):
        slots = {
            "best_of_tag": {"tag": "repro", "key": "val_loss"},
            "run_config": {"run": "baseline"},
            "curve_summary": {"run": "sweep-a", "key": "val_loss"},
            "metric_at_step": {"run": "baseline", "key": "val_loss", "step": 2000},
            "compare_two": {"a": "baseline", "b": "sweep-a", "key": "val_loss"},
            "plateau": {"run": "baseline", "key": "train_loss"},
            "config_diff": {"a": "baseline", "b": "sweep-a"},
        }
        self.assertEqual(set(slots), set(TEMPLATES))
        for name, sl in slots.items():
            t, _ = await self.run_plan(spec(name, **sl))
            last = t.messages[-1]
            self.assertEqual(last["role"], "assistant", name)
            self.assertFalse(last.get("tool_calls"), name)
            self.assertTrue(last["content"], name)
            self.assertTrue(set(self.tools_used(t)) <= set(TEMPLATES[name].tools), name)

    async def test_crashed_runs_left_out_of_ranking(self):
        t, tools = await self.run_plan(spec("best_of_tag", tag="repro", key="val_loss"))
        asked = [a["run"] for n, a in tools.calls if n == "get_metric"]
        self.assertNotIn("smoke", asked)

    async def test_missing_run(self):
        t, _ = await self.run_plan(spec("run_config", run="nope"))
        self.assertIn("nope", t.messages[-1]["content"])

    async def test_step_not_reached(self):
        t, tools = await self.run_plan(spec("metric_at_step", run="pilot", key="val_loss", step=9000))
        self.assertIn("hasn't logged step 9,000", t.messages[-1]["content"])
        self.assertEqual([n for n, _ in tools.calls], ["get_run"])

    async def test_metric_at_step_reports_requested_step(self):
        t, _ = await self.run_plan(spec("metric_at_step", run="baseline", key="val_loss", step=2000))
        self.assertIn("2,000", t.messages[-1]["content"])
        self.assertIn("0.6667", t.messages[-1]["content"])

    async def test_compare_two_names_winner(self):
        t, _ = await self.run_plan(spec("compare_two", a="baseline", b="sweep-a", key="val_loss"))
        self.assertTrue(t.messages[-1]["content"].startswith("`sweep-a`"))
        self.assertIn("lr 0.0003 vs 0.001", t.messages[-1]["content"])

    async def test_call_ids_unique(self):
        t, _ = await self.run_plan(spec("best_of_tag", tag="repro", key="val_acc"))
        ids = [c["id"] for m in t.messages for c in m.get("tool_calls") or ()]
        self.assertEqual(len(ids), len(set(ids)))
        answered = [m["tool_call_id"] for m in t.messages if m["role"] == "tool"]
        self.assertEqual(ids, answered)

    async def test_same_question_same_transcript(self):
        a, _ = await self.run_plan(spec("plateau", qid="qa-7", run="baseline", key="val_loss"))
        b, _ = await self.run_plan(spec("plateau", qid="qa-7", run="baseline", key="val_loss"))
        self.assertEqual(a.messages, b.messages)


if __name__ == "__main__":
    unittest.main()
