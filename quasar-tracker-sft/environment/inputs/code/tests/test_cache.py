import unittest

from agentrun.net.http11 import Headers, Request, Response
from agentrun.tracker_client.cache import ResponseCache, max_age, parse_cache_control, vary_names


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def req(target="/v2/runs/a", project="p1", method="GET") -> Request:
    return Request(method, target, "proxy", Headers({"X-Project": project, "Accept-Encoding": "gzip"}))


def resp(body=b'{"x": 1}', status=200, cc="private, max-age=300", vary="X-Project") -> Response:
    h = Headers({"Content-Type": "application/json"})
    if cc:
        h.set("Cache-Control", cc)
    if vary:
        h.set("Vary", vary)
    return Response(status, "OK", h, body)


class DirectivesTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_cache_control('private, max-age="60", no-transform'),
                         {"private": None, "max-age": "60", "no-transform": None})

    def test_max_age(self):
        self.assertEqual(max_age(Headers({"Cache-Control": "max-age=120"})), 120.0)
        self.assertIsNone(max_age(Headers({"Cache-Control": "no-store, max-age=120"})))
        self.assertIsNone(max_age(Headers({"Cache-Control": "max-age=0"})))
        self.assertIsNone(max_age(Headers({})))

    def test_vary_names(self):
        self.assertEqual(vary_names(Headers({"Vary": "X-Project, accept-encoding"})), ("accept-encoding", "x-project"))
        self.assertIsNone(vary_names(Headers({"Vary": "*"})))
        self.assertEqual(vary_names(Headers({})), ())


class ResponseCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.cache = ResponseCache(max_entries=3, clock=self.clock)

    def test_hit_same_project(self):
        self.assertTrue(self.cache.store(req(), resp()))
        v = self.cache.lookup(req())
        self.assertIsNotNone(v)
        self.assertEqual(self.cache.replay(v).body, b'{"x": 1}')

    def test_vary_separates_projects(self):
        self.cache.store(req(project="p1"), resp(b"one"))
        self.cache.store(req(project="p2"), resp(b"two"))
        self.assertEqual(self.cache.lookup(req(project="p1")).body, b"one")
        self.assertEqual(self.cache.lookup(req(project="p2")).body, b"two")
        self.assertIsNone(self.cache.lookup(req(project="p3")))

    def test_expiry(self):
        self.cache.store(req(), resp(cc="max-age=30"))
        self.clock.t = 29
        self.assertIsNotNone(self.cache.lookup(req()))
        self.clock.t = 31
        self.assertIsNone(self.cache.lookup(req()))
        self.assertEqual(self.cache.stats.expired, 1)

    def test_not_stored(self):
        self.assertFalse(self.cache.store(req(), resp(cc="no-store")))
        self.assertFalse(self.cache.store(req(), resp(status=503)))
        self.assertFalse(self.cache.store(req(), resp(vary="*")))
        self.assertFalse(self.cache.store(req(method="POST"), resp()))

    def test_404_cached(self):
        self.assertTrue(self.cache.store(req(), resp(b'{"error": "not_found"}', status=404, cc="private, max-age=30")))
        self.assertEqual(self.cache.lookup(req()).status, 404)

    def test_lru_eviction(self):
        for i in range(3):
            self.cache.store(req(f"/r/{i}"), resp())
        self.cache.lookup(req("/r/0"))
        self.cache.store(req("/r/3"), resp())
        self.assertIsNone(self.cache.lookup(req("/r/1")))
        self.assertIsNotNone(self.cache.lookup(req("/r/0")))
        self.assertEqual(self.cache.stats.evictions, 1)

    def test_replay_sets_age(self):
        self.cache.store(req(), resp())
        self.clock.t = 12.5
        out = self.cache.replay(self.cache.lookup(req()))
        self.assertEqual(out.headers.get("Age"), "12")
        self.assertTrue(out.extensions["from_cache"])

    def test_restore_replaces_variant(self):
        self.cache.store(req(), resp(b"old"))
        self.cache.store(req(), resp(b"new"))
        self.assertEqual(self.cache.lookup(req()).body, b"new")


if __name__ == "__main__":
    unittest.main()
