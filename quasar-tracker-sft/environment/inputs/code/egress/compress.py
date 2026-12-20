"""Response compression on the way back to the workers.

Tracker history payloads are large and the collection box sits on a metered
link, so JSON bodies above ``min_length`` are gzipped for clients that
accept it.
"""
from __future__ import annotations

import gzip

from aiohttp import web

from .config import CompressionConfig


class Compressor:
    def __init__(self, cfg: CompressionConfig) -> None:
        self.enabled = cfg.enabled
        self.min_length = cfg.min_length
        self.level = cfg.level
        self.types = tuple(cfg.types)

    def applies(self, request: web.Request, headers: dict[str, str], body: bytes) -> bool:
        if not self.enabled or len(body) < self.min_length:
            return False
        if "gzip" not in request.headers.get("Accept-Encoding", ""):
            return False
        if headers.get("Content-Encoding"):
            return False
        ctype = headers.get("Content-Type", "").split(";")[0].strip()
        return ctype in self.types

    def apply(self, headers: dict[str, str], body: bytes) -> bytes:
        out = gzip.compress(body, compresslevel=self.level, mtime=0)
        headers["Content-Encoding"] = "gzip"
        headers["Vary"] = "Accept-Encoding"
        return out
