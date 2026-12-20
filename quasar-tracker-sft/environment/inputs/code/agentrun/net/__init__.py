"""Small HTTP/1.1 client used by the tracker client.

The workers only ever talk to one host, the egress proxy on the collection box,
with keep-alive GETs.  This package does that and nothing else: request
serialisation and response parsing (``http11``), URL building (``url``) and a
per-origin keep-alive connection pool (``connpool``).
"""
from .connpool import ConnectionPool, PoolStats
from .http11 import Headers, ProtocolError, Request, Response
from .url import URL, build_url

__all__ = ["ConnectionPool", "PoolStats", "Headers", "ProtocolError", "Request", "Response", "URL", "build_url"]
