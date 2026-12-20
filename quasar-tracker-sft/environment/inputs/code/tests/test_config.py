import os
import tempfile
import textwrap
import unittest
from pathlib import Path

from agentrun.config import ConfigError, load_job, load_pool

ROOT = Path(__file__).resolve().parent.parent


def _write(text: str) -> str:
    fh = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    fh.write(textwrap.dedent(text))
    fh.close()
    return fh.name


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.setdefault("RUN_ROOT", "/tmp/run")
        os.environ.setdefault("TRACKER_TOKEN", "x")

    def test_shipped_configs_load(self):
        pool = load_pool(ROOT / "configs/pool.yaml")
        self.assertEqual(pool.routing, "project")
        self.assertTrue(pool.log_dir.endswith("logs/runner"))
        for name in ("tracker_qa.yaml", "evalbot_regression.yaml"):
            job = load_job(ROOT / "configs" / name)
            self.assertTrue(job.questions.endswith(".jsonl"))

    def test_env_expansion(self):
        os.environ["AGENTRUN_TEST_DIR"] = "/data/x"
        pool = load_pool(_write("log_dir: ${AGENTRUN_TEST_DIR}/logs\n"))
        self.assertEqual(pool.log_dir, "/data/x/logs")

    def test_unknown_key_rejected(self):
        with self.assertRaises(ConfigError):
            load_pool(_write("workers: 2\nworker_count: 3\n"))
        with self.assertRaises(ConfigError):
            load_pool(_write("http:\n  read_timeout: 3\n"))

    def test_nested_http(self):
        pool = load_pool(_write("http:\n  read_timeout_s: 4\n  cache:\n    max_entries: 16\n"))
        self.assertEqual(pool.http.read_timeout_s, 4)
        self.assertEqual(pool.http.cache.max_entries, 16)
        self.assertTrue(pool.http.cache.enabled)

    def test_validation(self):
        with self.assertRaises(ConfigError):
            load_pool(_write("routing: random\n"))
        with self.assertRaises(ConfigError):
            load_pool(_write("http:\n  max_connections: 0\n"))
        with self.assertRaises(ConfigError):
            load_job(_write("name: j\nkind: summarise\ntracker_url: http://x\nquestions: q.jsonl\n"))


if __name__ == "__main__":
    unittest.main()
