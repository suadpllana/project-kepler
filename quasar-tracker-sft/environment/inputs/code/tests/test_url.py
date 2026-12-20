import unittest

from agentrun.net.url import build_url, encode_query, parse_base


class URLTest(unittest.TestCase):
    def test_parse_base_keeps_prefix(self):
        u = parse_base("http://127.0.0.1:8080/tracker/")
        self.assertEqual((u.host, u.port, u.path), ("127.0.0.1", 8080, "/tracker"))
        self.assertEqual(u.authority, "127.0.0.1:8080")

    def test_default_port(self):
        self.assertEqual(parse_base("http://proxy/x").authority, "proxy")

    def test_rejects_https_and_relative(self):
        with self.assertRaises(ValueError):
            parse_base("https://tracker.internal")
        with self.assertRaises(ValueError):
            parse_base("/tracker")

    def test_query_is_sorted_and_drops_none(self):
        self.assertEqual(encode_query({"tag": None, "limit": 5, "state": "finished"}), "limit=5&state=finished")
        self.assertEqual(encode_query({"b": True, "a": "x y/z"}), "a=x%20y%2Fz&b=true")
        self.assertEqual(encode_query(None), "")

    def test_same_logical_request_same_target(self):
        base = parse_base("http://127.0.0.1:8080/tracker")
        a = build_url(base, "/v2/runs", {"limit": 50, "tag": "repro"})
        b = build_url(base, "v2/runs", {"tag": "repro", "limit": 50, "state": None})
        self.assertEqual(a.target, b.target)
        self.assertEqual(a.target, "/tracker/v2/runs?limit=50&tag=repro")


if __name__ == "__main__":
    unittest.main()
