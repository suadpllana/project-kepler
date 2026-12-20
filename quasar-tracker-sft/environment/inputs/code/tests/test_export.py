import json
import tempfile
import unittest
from pathlib import Path

from agentrun.export import export, keep, to_example
from agentrun.export.dedup import Deduper, fingerprint
from agentrun.export.inspect import check_example, summarize_export
from agentrun.export.split import split_of
from agentrun.tools import TRACKER_TOOLS


def record(session="qa-1", project="p", tool_content=None, final="Answer.", status="ok", **kw):
    content = tool_content if tool_content is not None else {"value": 0.5}
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "What is val_loss at step 100?"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_1", "name": "get_metric", "arguments": {"run": "a", "key": "val_loss", "step": 100}}]},
        {"role": "tool", "tool_call_id": "call_1", "name": "get_metric", "content": content},
        {"role": "assistant", "content": final},
    ]
    rec = {"session": session, "job": "tracker-qa", "project": project, "template": "metric_at_step",
           "teacher": "planner-v3", "status": status, "n_tool_calls": 1, "messages": msgs}
    rec.update(kw)
    return rec


class FilterTest(unittest.TestCase):
    def test_keep_ok(self):
        self.assertEqual(keep(record(), 12, TRACKER_TOOLS), (True, "ok"))

    def test_drops(self):
        self.assertEqual(keep(record(status="failed"), 12)[1], "session_failed")
        self.assertEqual(keep(record(n_tool_calls=0), 12)[1], "no_tool_use")
        self.assertEqual(keep(record(n_tool_calls=20), 12)[1], "too_many_calls")
        self.assertEqual(keep(record(final=""), 12)[1], "no_final_answer")
        bad = record(tool_content={"error": "tracker_error", "status": 502, "detail": "x"})
        self.assertEqual(keep(bad, 12)[1], "tracker_error_in_trajectory")

    def test_not_found_is_kept(self):
        rec = record(tool_content={"error": "not_found", "detail": "no run"})
        self.assertTrue(keep(rec, 12)[0])


class DedupTest(unittest.TestCase):
    def test_prose_does_not_matter(self):
        self.assertEqual(fingerprint(record(final="A")), fingerprint(record(final="B")))
        self.assertNotEqual(fingerprint(record()), fingerprint(record(tool_content={"value": 0.6})))
        self.assertNotEqual(fingerprint(record()), fingerprint(record(project="q")))
        d = Deduper()
        self.assertTrue(d.first_time(record(session="a")))
        self.assertFalse(d.first_time(record(session="b")))


class ExampleTest(unittest.TestCase):
    def test_to_example(self):
        ex = to_example(record(), salt="s")
        self.assertEqual(len(ex["id"]), 12)
        self.assertEqual(ex["messages"][3]["content"], '{"value": 0.5}')
        self.assertEqual(check_example(ex), [])
        self.assertNotEqual(ex["id"], to_example(record(), salt="t")["id"])

    def test_check_example_catches_orphans(self):
        ex = to_example(record())
        ex["messages"][3]["tool_call_id"] = "call_9"
        self.assertTrue(any("unknown call" in p for p in check_example(ex)))

    def test_split_is_stable(self):
        self.assertEqual(split_of("proj-x", 0.5), split_of("proj-x", 0.5))
        self.assertEqual(split_of("proj-x", 0.0), "train")

    def test_export_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sessions-w0.jsonl"
            with open(src, "w") as fh:
                for rec in (record("a"), record("b"), record("c", tool_content={"value": 0.7}), record("d", status="failed")):
                    fh.write(json.dumps(rec) + "\n")
            out = Path(tmp) / "out"
            counts = export([src], out, 12, salt="x", job="tracker-qa")
            self.assertEqual(counts, {"ok": 2, "duplicate": 1, "session_failed": 1})
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["examples"], 2)
            summary = summarize_export(out)
            self.assertEqual(summary.examples, 2)
            self.assertEqual(summary.problems, [])


if __name__ == "__main__":
    unittest.main()
