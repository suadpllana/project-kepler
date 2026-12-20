import asyncio
import gzip
import unittest

from agentrun.net.http11 import Headers, ProtocolError, Request, read_response


def _reader(data: bytes) -> asyncio.StreamReader:
    r = asyncio.StreamReader()
    r.feed_data(data)
    r.feed_eof()
    return r


class HeadersTest(unittest.TestCase):
    def test_case_insensitive_and_repeated(self):
        h = Headers([("Vary", "X-Project"), ("vary", "Accept-Encoding")])
        self.assertEqual(h.get("VARY"), "X-Project, Accept-Encoding")
        self.assertEqual(h.get_all("vary"), ["X-Project", "Accept-Encoding"])
        h.set("Vary", "*")
        self.assertEqual(h.get_all("vary"), ["*"])

    def test_merged_overrides(self):
        base = Headers({"Accept": "application/json", "X-Project": "a"})
        out = base.merged({"x-project": "b"})
        self.assertEqual(out.get("X-Project"), "b")
        self.assertEqual(base.get("X-Project"), "a")

    def test_request_encode_rejects_line_breaks(self):
        req = Request("GET", "/v2/runs", "proxy", Headers({"X-Project": "a\r\nX-Evil: 1"}))
        with self.assertRaises(ValueError):
            req.encode()

    def test_request_encode(self):
        req = Request("GET", "/v2/runs?limit=1", "proxy:8080", Headers({"Accept": "application/json"}))
        self.assertEqual(req.encode(), b"GET /v2/runs?limit=1 HTTP/1.1\r\nHost: proxy:8080\r\nAccept: application/json\r\n\r\n")


class ReadResponseTest(unittest.IsolatedAsyncioTestCase):
    async def test_content_length(self):
        r = _reader(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        a = await read_response(r)
        b = await read_response(r)
        self.assertEqual((a.status, a.body), (200, b"{}"))
        self.assertEqual((b.status, b.body), (404, b""))

    async def test_chunked_with_trailer(self):
        r = _reader(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2;x=y\r\nde\r\n0\r\nX-T: 1\r\n\r\n")
        resp = await read_response(r)
        self.assertEqual(resp.body, b"abcde")

    async def test_interim_responses_skipped(self):
        r = _reader(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204 No Content\r\n\r\n")
        self.assertEqual((await read_response(r)).status, 204)

    async def test_gzip_body_decoded_on_demand(self):
        body = gzip.compress(b'{"value": 1}')
        r = _reader(b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        resp = await read_response(r)
        self.assertEqual(resp.body, body)
        self.assertEqual(resp.json(), {"value": 1})

    async def test_unframed_body_reads_to_eof_and_closes(self):
        resp = await read_response(_reader(b"HTTP/1.0 200 OK\r\n\r\nhello"))
        self.assertEqual(resp.body, b"hello")
        self.assertFalse(resp.keep_alive)

    async def test_truncated_body(self):
        with self.assertRaises(ProtocolError):
            await read_response(_reader(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc"))

    async def test_bad_status_line(self):
        with self.assertRaises(ProtocolError):
            await read_response(_reader(b"SSH-2.0-OpenSSH\r\n\r\n"))

    async def test_closed_before_status_line(self):
        with self.assertRaises(ConnectionError):
            await read_response(_reader(b""))


if __name__ == "__main__":
    unittest.main()
