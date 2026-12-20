import gzip
import unittest

from egress.config import CompressionConfig
from egress.compress import Compressor
from egress.headers import downstream_response_headers, upstream_request_headers
from egress.metrics import ProxyMetrics
from egress.upstream import deadline_from


class FakeRequest:
    def __init__(self, headers):
        self.headers = headers


class CompressTest(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Compressor(CompressionConfig(enabled=True, min_length=100))

    def test_applies(self):
        req = FakeRequest({"Accept-Encoding": "gzip, deflate"})
        hdrs = {"Content-Type": "application/json; charset=utf-8"}
        self.assertTrue(self.c.applies(req, hdrs, b"x" * 200))
        self.assertFalse(self.c.applies(req, hdrs, b"x" * 50))
        self.assertFalse(self.c.applies(FakeRequest({}), hdrs, b"x" * 200))
        self.assertFalse(self.c.applies(req, {"Content-Type": "text/html"}, b"x" * 200))
        self.assertFalse(self.c.applies(req, {**hdrs, "Content-Encoding": "br"}, b"x" * 200))

    def test_apply(self):
        hdrs = {"Content-Type": "application/json"}
        body = b'{"points": [' + b"[1, 2.0], " * 50 + b"[2, 1.0]]}"
        out = self.c.apply(hdrs, body)
        self.assertEqual(gzip.decompress(out), body)
        self.assertEqual(hdrs["Content-Encoding"], "gzip")
        self.assertIn("Accept-Encoding", hdrs["Vary"])


class HeadersTest(unittest.TestCase):
    def test_upstream(self):
        out = upstream_request_headers({"Host": "x", "Connection": "keep-alive, X-Trace", "X-Trace": "1",
                                        "Accept-Encoding": "gzip", "X-Project": "p", "Authorization": "Bearer a"},
                                       "10.0.0.2")
        self.assertEqual(out, {"X-Project": "p", "Authorization": "Bearer a", "X-Forwarded-For": "10.0.0.2"})

    def test_forwarded_for_chain(self):
        out = upstream_request_headers({"X-Forwarded-For": "10.0.0.1"}, "10.0.0.2")
        self.assertEqual(out["X-Forwarded-For"], "10.0.0.1, 10.0.0.2")

    def test_downstream(self):
        out = downstream_response_headers({"Content-Type": "application/json", "Transfer-Encoding": "chunked",
                                           "Vary": "X-Project", "Cache-Control": "no-store", "Date": "d"})
        self.assertEqual(out, {"Content-Type": "application/json", "Vary": "X-Project", "Cache-Control": "no-store"})


class DeadlineTest(unittest.TestCase):
    def test_deadline(self):
        self.assertEqual(deadline_from({}, 30.0, 1.5), 30.0)
        self.assertEqual(deadline_from({"X-Request-Deadline-Ms": "3000"}, 30.0, 1.5), 4.5)
        self.assertEqual(deadline_from({"X-Request-Deadline-Ms": "60000"}, 30.0, 1.5), 30.0)
        self.assertEqual(deadline_from({"X-Request-Deadline-Ms": "soon"}, 30.0, 1.5), 30.0)
        self.assertEqual(deadline_from({"X-Request-Deadline-Ms": "-1"}, 30.0, 1.5), 30.0)


class MetricsTest(unittest.TestCase):
    def test_snapshot(self):
        t = [0.0]
        m = ProxyMetrics(clock=lambda: t[0])
        for status, ms in ((200, 12.0), (200, 40.0), (429, 3.0), (504, 4500.0)):
            m.observe("tracker", status, 1000, 400, ms, gzipped=status == 200, timed_out=status == 504)
        t[0] = 2.0
        snap = m.snapshot()["upstreams"]["tracker"]
        self.assertEqual(snap["requests"], 4)
        self.assertEqual(snap["status_classes"], {"2xx": 2, "4xx": 1, "5xx": 1})
        self.assertEqual(snap["timeouts"], 1)
        self.assertEqual(snap["rate_per_s"], 2.0)
        self.assertEqual(snap["latency_ms"]["max"], 4500.0)


if __name__ == "__main__":
    unittest.main()
