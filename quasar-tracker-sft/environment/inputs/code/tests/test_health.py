import tempfile
import unittest
from pathlib import Path

from agentrun.config import HttpConfig, JobConfig, PoolConfig
from agentrun.health import check_configs, check_disk, check_questions_files, check_tracker

from .helpers import Reply, ScriptedServer


class OfflineChecksTest(unittest.TestCase):
    def test_configs_and_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = Path(tmp) / "q.jsonl"
            q.write_text('{"qid": "a", "project": "p", "template": "run_config", "slots": {"run": "x"}, "question": "?"}\n'
                         '{"qid": "a", "project": "p", "template": "plateau", "slots": {"run": "x"}, "question": "?"}\n')
            job = JobConfig(name="j", kind="tracker_qa", tracker_url="http://x", questions=str(q))
            checks, projects = check_questions_files([job])
            self.assertFalse(checks[0].ok)
            self.assertIn("2 problems", checks[0].detail)
            self.assertEqual(projects, {"p"})
            self.assertTrue(all(c.ok for c in check_configs(PoolConfig(), [job])))
            self.assertEqual(len(check_disk([tmp, tmp + "/sub/dir"])), 2)

    def test_missing_question_file(self):
        job = JobConfig(name="j", kind="tracker_qa", tracker_url="http://x", questions="/nonexistent/q.jsonl")
        checks, _ = check_questions_files([job])
        self.assertFalse(checks[0].ok)


class OnlineChecksTest(unittest.IsolatedAsyncioTestCase):
    async def test_tracker(self):
        def handler(target, headers, n):
            if target == "/-/status":
                return Reply.json({"inflight": {"inflight": 0}})
            if headers.get("x-project") == "locked":
                return Reply.json({"error": "forbidden"}, status=403)
            return Reply.json({"runs": []})

        async with ScriptedServer(handler) as srv:
            pool = PoolConfig(http=HttpConfig(token="t"))
            checks = await check_tracker(pool, srv.base_url + "/tracker", {"a", "locked"})
        self.assertEqual([c.ok for c in checks], [True, True, False])
        self.assertEqual(checks[2].detail, "token rejected")
        self.assertEqual(srv.requests[1][1], "/tracker/v2/runs?limit=1")


if __name__ == "__main__":
    unittest.main()
