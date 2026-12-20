import asyncio
import json
import unittest

from agentrun.net.connpool import ConnectionPool, PoolLimits, PoolTimeout, ReadTimeout
from agentrun.net.http11 import Headers, Request
from agentrun.net.url import parse_base

from .helpers import Reply, ScriptedServer


def _req(target: str, rid: str = "") -> Request:
    return Request("GET", target, "127.0.0.1", Headers({"X-Request-Id": rid} if rid else {}))


def _echo(target, headers, n):
    return Reply.json({"target": target, "rid": headers.get("x-request-id", "")})


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class ConnectionPoolTest(unittest.IsolatedAsyncioTestCase):
    async def test_keepalive_reuse(self):
        async with ScriptedServer(_echo) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_connections=2))
            for i in range(5):
                resp = await pool.request(_req(f"/r/{i}"))
                self.assertEqual(resp.json()["target"], f"/r/{i}")
            await pool.aclose()
        self.assertEqual(srv.connections, 1)
        self.assertEqual(pool.stats.reused, 4)

    async def test_idle_connections_used_oldest_first(self):
        async with ScriptedServer(_echo) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_connections=3))
            await asyncio.gather(*(pool.request(_req(f"/warm/{i}")) for i in range(3)))
            self.assertEqual(srv.connections, 3)
            order = [(await pool.request(_req(f"/n/{i}"))).extensions["conn"] for i in range(6)]
            await pool.aclose()
        # every connection gets a turn before any is used twice
        self.assertEqual(len(set(order[:3])), 3)
        self.assertEqual(order[:3], order[3:])

    async def test_concurrency_capped(self):
        async with ScriptedServer(lambda t, h, n: Reply.json({"t": t}, delay_s=0.05)) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_connections=2, pool_timeout_s=5))
            out = await asyncio.gather(*(pool.request(_req(f"/c/{i}")) for i in range(6)))
            await pool.aclose()
        self.assertEqual([r.json()["t"] for r in out], [f"/c/{i}" for i in range(6)])
        self.assertLessEqual(srv.connections, 2)
        self.assertGreater(pool.stats.pool_waits, 0)

    async def test_pool_timeout(self):
        async with ScriptedServer(lambda t, h, n: Reply.json({}, delay_s=0.5)) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_connections=1, pool_timeout_s=0.05,
                                                                        read_timeout_s=2))
            slow = asyncio.create_task(pool.request(_req("/slow")))
            await asyncio.sleep(0.01)
            with self.assertRaises(PoolTimeout):
                await pool.request(_req("/blocked"))
            await slow
            await pool.aclose()

    async def test_retired_after_max_age(self):
        clock = FakeClock()
        async with ScriptedServer(_echo) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_conn_age_s=30, keepalive_expiry_s=1e6), clock=clock)
            await pool.request(_req("/a"))
            clock.t += 31
            await pool.request(_req("/b"))     # checked in past max age -> closed
            await pool.request(_req("/c"))
            await pool.aclose()
        self.assertEqual(srv.connections, 2)
        self.assertEqual(pool.stats.retired_age, 1)

    async def test_idle_expiry(self):
        clock = FakeClock()
        async with ScriptedServer(_echo) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(keepalive_expiry_s=5), clock=clock)
            await pool.request(_req("/a"))
            clock.t += 6
            await pool.request(_req("/b"))
            await pool.aclose()
        self.assertEqual(srv.connections, 2)
        self.assertEqual(pool.stats.retired_idle, 1)

    async def test_read_timeout_then_late_answer_discarded(self):
        def handler(target, headers, n):
            return Reply.json({"target": target}, delay_s=0.2 if target == "/slow" else 0.0)

        async with ScriptedServer(handler) as srv:
            pool = ConnectionPool(parse_base(srv.base_url), PoolLimits(max_connections=1, read_timeout_s=0.05))
            with self.assertRaises(ReadTimeout):
                await pool.request(_req("/slow"))
            await asyncio.sleep(0.3)           # the late answer has arrived by now
            resp = await pool.request(_req("/next"))
            await pool.aclose()
        self.assertEqual(resp.json(), {"target": "/next"})
        self.assertEqual(pool.stats.discarded_late, 1)
        self.assertEqual(srv.connections, 1)

    async def test_server_close_is_not_reused(self):
        def handler(target, headers, n):
            r = Reply.json({"n": n})
            r.headers["Connection"] = "close"
            return r

        async with ScriptedServer(handler) as srv:
            pool = ConnectionPool(parse_base(srv.base_url))
            a = await pool.request(_req("/a"))
            b = await pool.request(_req("/b"))
            await pool.aclose()
        self.assertEqual((a.json()["n"], b.json()["n"]), (1, 2))
        self.assertEqual(srv.connections, 2)

    async def test_snapshot(self):
        async with ScriptedServer(_echo) as srv:
            pool = ConnectionPool(parse_base(srv.base_url))
            await pool.request(_req("/a"))
            snap = pool.snapshot()
            await pool.aclose()
        self.assertEqual(snap["open"], 1)
        self.assertEqual(snap["conns"][0]["state"], "idle")
        self.assertEqual(snap["requests"], 1)
        json.dumps(snap)


if __name__ == "__main__":
    unittest.main()
