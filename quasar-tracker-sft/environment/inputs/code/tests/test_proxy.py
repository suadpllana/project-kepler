import gzip
import json
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from egress.config import CompressionConfig, ProxyConfig
from egress.logtool import parse_line, read_log, summarize
from egress.proxy import build_app

from .helpers import Reply, ScriptedServer


def upstream(target, headers, n):
    if target.startswith("/v2/runs/big"):
        body = {"points": [[i, 1.0 / (i + 1)] for i in range(200)], "auth": headers.get("authorization")}
        return Reply.json(body, cache_control="private, max-age=120", vary="X-Project")
    return Reply.json({"target": target, "auth": headers.get("authorization"), "xff": headers.get("x-forwarded-for")},
                      vary="X-Project")


class ProxyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "access.log"

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def proxy_client(self, up_url):
        import os
        os.environ["TEST_UPSTREAM_TOKEN"] = "svc-token"
        cfg = ProxyConfig(access_log=str(self.log_path), upstreams={"tracker": up_url},
                          credentials={"tracker": "TEST_UPSTREAM_TOKEN"},
                          compression=CompressionConfig(enabled=True, min_length=1024))
        client = TestClient(TestServer(build_app(cfg)))
        await client.start_server()
        return client

    async def test_forwards_and_swaps_credentials(self):
        async with ScriptedServer(upstream) as up:
            client = await self.proxy_client(up.base_url)
            try:
                r = await client.get("/tracker/v2/runs/a?x=1", headers={"Authorization": "Bearer worker",
                                                                         "X-Request-Id": "s.1", "X-Project": "p"})
                body = await r.json()
                missing = await client.get("/nowhere/x")
                status = await (await client.get("/-/status")).json()
            finally:
                await client.close()
        self.assertEqual(body["target"], "/v2/runs/a?x=1")
        self.assertEqual(body["auth"], "Bearer svc-token")
        self.assertTrue(body["xff"])
        self.assertEqual(r.headers["Vary"], "X-Project")
        self.assertEqual(missing.status, 404)
        self.assertEqual(status["upstreams"]["tracker"]["requests"], 1)
        self.assertEqual(status["unrouted"], 1)
        lines = list(read_log(str(self.log_path)))
        self.assertEqual([e.rid for e in lines], ["s.1", ""])

    async def test_large_bodies_gzipped(self):
        async with ScriptedServer(upstream) as up:
            client = await self.proxy_client(up.base_url)
            try:
                r = await client.get("/tracker/v2/runs/big/history/val_loss", headers={"Accept-Encoding": "gzip"},
                                     auto_decompress=False)
                raw = await r.read()
            finally:
                await client.close()
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertEqual(len(json.loads(gzip.decompress(raw))["points"]), 200)
        (entry,) = list(read_log(str(self.log_path)))
        self.assertEqual(entry.encoding, "gzip")
        self.assertLess(entry.sent, entry.upstream_bytes)


class LogToolTest(unittest.TestCase):
    LINE = ('2024-05-01T10:00:01.250Z 127.0.0.1:50412 "GET /tracker/v2/runs/a/metrics/val_loss?agg=last HTTP/1.1" '
            '200 61 61 12.5 "agentrun/0.11.0 worker/3" - rid=qa-00001.2')

    def test_parse(self):
        e = parse_line(self.LINE)
        self.assertEqual((e.status, e.ms, e.rid, e.encoding), (200, 12.5, "qa-00001.2", ""))
        self.assertAlmostEqual(e.ts - e.start, 0.0125)
        self.assertIsNone(parse_line("garbage"))

    def test_summary(self):
        s = summarize([parse_line(self.LINE)] * 3)
        self.assertEqual(s["status"], {200: 3})
        self.assertIn("tracker runs/*/metrics", s["upstream_ms"])


if __name__ == "__main__":
    unittest.main()
