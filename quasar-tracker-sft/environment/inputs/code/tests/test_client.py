import asyncio
import unittest

from agentrun.config import HttpConfig
from agentrun.tracker_client import RunNotFound, TrackerClient, TrackerUnavailable

from .helpers import Reply, ScriptedServer


def cfg(**kw) -> HttpConfig:
    base = dict(read_timeout_s=1.0, max_retries=3, backoff_base_s=0.01, backoff_max_s=0.02,
                rate_limit_per_s=1000, rate_limit_burst=1000, token="t")
    base.update(kw)
    return HttpConfig(**base)


class TrackerClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_headers_and_decode(self):
        async with ScriptedServer(lambda t, h, n: Reply.json({"h": h, "t": t})) as srv:
            client = TrackerClient(srv.base_url + "/tracker", cfg(), worker_id=3)
            body = await client.scoped("proj-a", "qa-1").get_json("/v2/runs/a", {"limit": 2})
            await client.aclose()
        self.assertEqual(body["t"], "/tracker/v2/runs/a?limit=2")
        self.assertEqual(body["h"]["x-project"], "proj-a")
        self.assertEqual(body["h"]["x-request-id"], "qa-1.1")
        self.assertEqual(body["h"]["authorization"], "Bearer t")
        self.assertEqual(body["h"]["x-request-deadline-ms"], "1000")

    async def test_retries_429_with_new_request_id(self):
        def handler(t, h, n):
            return Reply.json({"error": "rate_limited"}, status=429) if n < 3 else Reply.json({"ok": h["x-request-id"]})

        events = []
        async with ScriptedServer(handler) as srv:
            client = TrackerClient(srv.base_url, cfg(), 0, emit=lambda ev, **f: events.append((ev, f)))
            t = client.scoped("p", "s")
            body = await t.get_json("/v2/runs")
            await client.aclose()
        self.assertEqual(body, {"ok": "s.3"})
        self.assertEqual(t.last.attempts, 3)
        self.assertEqual([f["reason"] for _, f in events], ["status 429", "status 429"])

    async def test_404_raises_not_found(self):
        async with ScriptedServer(lambda t, h, n: Reply.json({"error": "not_found"}, status=404)) as srv:
            client = TrackerClient(srv.base_url, cfg(), 0)
            with self.assertRaises(RunNotFound):
                await client.scoped("p", "s").get_json("/v2/runs/x")
            await client.aclose()

    async def test_gives_up_after_max_retries(self):
        async with ScriptedServer(lambda t, h, n: Reply.json({"error": "maintenance"}, status=503, retry_after="0")) as srv:
            client = TrackerClient(srv.base_url, cfg(max_retries=2), 0)
            with self.assertRaises(TrackerUnavailable) as ctx:
                await client.scoped("p", "s").get_json("/v2/runs")
            await client.aclose()
        self.assertEqual(ctx.exception.status, 503)

    async def test_cache_respects_project(self):
        def handler(t, h, n):
            return Reply.json({"project": h["x-project"], "n": n}, cache_control="private, max-age=300", vary="X-Project")

        async with ScriptedServer(handler) as srv:
            client = TrackerClient(srv.base_url, cfg(), 0)
            a1 = await client.scoped("a", "s1").get_json("/v2/runs/baseline")
            b1 = await client.scoped("b", "s2").get_json("/v2/runs/baseline")
            a2 = await client.scoped("a", "s3").get_json("/v2/runs/baseline")
            await client.aclose()
        self.assertEqual((a1["project"], b1["project"], a2["project"]), ("a", "b", "a"))
        self.assertEqual(a2["n"], a1["n"])           # served from the cache
        self.assertEqual(len(srv.requests), 2)

    async def test_timeout_is_retried(self):
        def handler(t, h, n):
            return Reply.json({"runs": []}, delay_s=0.3 if n == 1 else 0.0)

        events = []
        async with ScriptedServer(handler) as srv:
            client = TrackerClient(srv.base_url, cfg(read_timeout_s=0.1), 0, emit=lambda ev, **f: events.append(f))
            t = client.scoped("p", "s")
            body = await t.get_json("/v2/runs")
            await client.aclose()
        self.assertEqual(body, {"runs": []})
        self.assertGreaterEqual(t.last.attempts, 2)
        self.assertEqual(events[0]["reason"], "timeout")


if __name__ == "__main__":
    unittest.main()
