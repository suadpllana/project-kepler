import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from agentrun.config import HttpConfig, JobConfig, PoolConfig
from agentrun.logutil import EventLog, read_events
from agentrun.session import run_session
from agentrun.tracker_client import ClientRegistry
from agentrun.worker import RecordBatcher

from .helpers import Reply, ScriptedServer

RUNS = {
    "proj-a": {"baseline": {"state": "finished", "step": 1000, "total_steps": 1000, "tags": ["repro"],
                            "config": {"lr": 0.001, "batch_size": 128}}},
}


def tracker(target, headers, n):
    """Just enough of the tracker v2 API for one metric_at_step session."""
    parts = urlsplit(target)
    path = [p for p in parts.path.split("/") if p][2:]   # drop "tracker", "v2"
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    runs = RUNS.get(headers.get("x-project", ""), {})
    if path[0] != "runs" or len(path) < 2:
        return Reply.json({"error": "bad_request"}, status=400)
    run = runs.get(path[1])
    if run is None:
        return Reply.json({"error": "not_found", "detail": "no such run"}, status=404, cache_control="private, max-age=30",
                          vary="X-Project")
    if len(path) == 2:
        return Reply.json({"name": path[1], **run}, cache_control="private, max-age=300", vary="X-Project")
    step = int(q.get("step", run["step"]))
    return Reply.json({"key": path[3], "step": step, "value": round(1.0 / (1 + step / 100), 4)},
                      cache_control="private, max-age=300", vary="X-Project")


def make_job(out_dir):
    return JobConfig(name="tracker-qa", kind="tracker_qa", tracker_url="", questions="q.jsonl", export=True, out_dir=out_dir)


class SessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = EventLog(Path(self.tmp.name) / "worker-0.jsonl", level="debug", worker=0)
        self.pool = PoolConfig(http=HttpConfig(token="t", rate_limit_per_s=1000, rate_limit_burst=1000))

    async def asyncTearDown(self):
        self.log.close()
        self.tmp.cleanup()

    async def run_one(self, srv, slots, project="proj-a"):
        job = make_job(self.tmp.name)
        job.tracker_url = srv.base_url + "/tracker"
        registry = ClientRegistry(0)
        spec = {"qid": "qa-00001", "project": project, "template": "metric_at_step", "slots": slots,
                "question": "What was val_loss at step 500?"}
        try:
            return await run_session(spec, job, self.pool, registry, self.log, 0)
        finally:
            await registry.aclose()

    async def test_session_record_and_calls(self):
        async with ScriptedServer(tracker) as srv:
            result = await self.run_one(srv, {"run": "baseline", "key": "val_loss", "step": 500})
        rec = result.record
        self.assertEqual(rec["status"], "ok")
        self.assertEqual([m["role"] for m in rec["messages"][:2]], ["system", "user"])
        self.assertIn("0.1667", rec["messages"][-1]["content"])
        self.assertEqual(result.calls[0].tool, "get_run")
        self.assertEqual(result.calls[0].rid, "qa-00001.1")
        self.assertTrue(all(c.status == 200 for c in result.calls))

    async def test_missing_run_answers_without_error_event(self):
        async with ScriptedServer(tracker) as srv:
            result = await self.run_one(srv, {"run": "nope", "key": "val_loss", "step": 5})
        self.assertEqual(result.calls[0].status, 404)
        self.assertIn("nope", result.record["messages"][-1]["content"])
        self.log.close()
        self.assertFalse(list(read_events(self.log.path, "tool_error")))

    async def test_batcher_writes_record_and_event(self):
        async with ScriptedServer(tracker) as srv:
            result = await self.run_one(srv, {"run": "baseline", "key": "val_loss", "step": 500})
        sink = io.StringIO()
        batcher = RecordBatcher(self.log, {"tracker-qa": sink})
        batcher.add("tracker-qa", result)
        self.assertEqual(batcher.flush(), 1)
        self.assertEqual(json.loads(sink.getvalue())["session"], "qa-00001")
        self.log.close()
        (end,) = list(read_events(self.log.path, "session_end"))
        self.assertEqual(end["n_tool_calls"], len(end["calls"]))
        self.assertEqual(end["calls"][0]["rid"], "qa-00001.1")


if __name__ == "__main__":
    unittest.main()
