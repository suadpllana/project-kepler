"""Egress proxy in front of internal APIs used by the collection workers.

Workers never talk to upstream services directly: every request goes out
through this proxy so we have one access log, one place to hold upstream
credentials, and response compression on the way back to the workers
(tracker history payloads are large and the collection box sits on a
metered link).
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
import yaml
from aiohttp import web

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "host", "content-length",
}


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class AccessLog:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(path, "a", buffering=1)

    def write(self, request: web.Request, status: int, sent: int, upstream_bytes: int, upstream_ms: float, encoding: str) -> None:
        peer = request.transport.get_extra_info("peername") if request.transport else None
        client = f"{peer[0]}:{peer[1]}" if peer else "-"
        ua = request.headers.get("User-Agent", "-")
        line = (
            f'{_ts()} {client} "{request.method} {request.path_qs} HTTP/{request.version.major}.{request.version.minor}" '
            f'{status} {sent} {upstream_bytes} {upstream_ms:.1f} "{ua}" {encoding or "-"}'
        )
        self._fh.write(line + "\n")


class Compressor:
    def __init__(self, cfg: dict) -> None:
        self.enabled = bool(cfg.get("enabled", False))
        self.min_length = int(cfg.get("min_length", 1024))
        self.level = int(cfg.get("level", 5))
        self.types = tuple(cfg.get("types", ["application/json"]))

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


class EgressProxy:
    def __init__(self, cfg: dict) -> None:
        self.upstreams: dict[str, str] = {k.strip("/"): v.rstrip("/") for k, v in cfg["upstreams"].items()}
        self.compressor = Compressor(cfg.get("compression", {}))
        self.log = AccessLog(cfg.get("access_log", "logs/egress/access.log"))
        self.timeout = aiohttp.ClientTimeout(total=float(cfg.get("upstream_timeout_s", 30)))
        self.session: aiohttp.ClientSession | None = None

    async def start(self, app: web.Application) -> None:
        self.session = aiohttp.ClientSession(
            timeout=self.timeout,
            auto_decompress=False,
            connector=aiohttp.TCPConnector(limit=64),
        )

    async def stop(self, app: web.Application) -> None:
        if self.session:
            await self.session.close()

    def _route(self, path: str) -> tuple[str, str] | None:
        parts = path.lstrip("/").split("/", 1)
        base = self.upstreams.get(parts[0])
        if base is None:
            return None
        return base, "/" + (parts[1] if len(parts) > 1 else "")

    async def handle(self, request: web.Request) -> web.StreamResponse:
        routed = self._route(request.path)
        if routed is None:
            self.log.write(request, 404, 0, 0, 0.0, "")
            return web.json_response({"error": "no such upstream"}, status=404)
        base, rest = routed
        fwd = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP and k.lower() != "accept-encoding"}
        fwd["X-Forwarded-For"] = request.remote or ""
        body = await request.read() if request.can_read_body else None
        t0 = time.perf_counter()
        assert self.session is not None
        try:
            async with self.session.request(request.method, base + rest, params=request.query, headers=fwd, data=body) as up:
                payload = await up.read()
                status = up.status
                headers = {k: v for k, v in up.headers.items() if k.lower() not in HOP_BY_HOP}
        except (aiohttp.ClientError, asyncio.TimeoutError):
            ms = (time.perf_counter() - t0) * 1000
            self.log.write(request, 502, 0, 0, ms, "")
            return web.json_response({"error": "upstream unavailable"}, status=502)
        upstream_ms = (time.perf_counter() - t0) * 1000
        upstream_bytes = len(payload)
        encoding = ""
        if self.compressor.applies(request, headers, payload):
            payload = self.compressor.apply(headers, payload)
            encoding = "gzip"
        resp = web.Response(status=status, body=payload, headers=headers)
        self.log.write(request, status, len(payload), upstream_bytes, upstream_ms, encoding)
        return resp


def build_app(cfg: dict) -> web.Application:
    proxy = EgressProxy(cfg)
    app = web.Application()
    app.on_startup.append(proxy.start)
    app.on_cleanup.append(proxy.stop)
    app.router.add_route("*", "/{tail:.*}", proxy.handle)
    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="egress/proxy.yaml")
    args = ap.parse_args()
    with open(args.config) as fh:
        cfg = yaml.safe_load(os.path.expandvars(fh.read()))
    host, port = cfg.get("listen", "127.0.0.1:8080").rsplit(":", 1)
    web.run_app(build_app(cfg), host=host, port=int(port), access_log=None, print=None)


if __name__ == "__main__":
    main()
