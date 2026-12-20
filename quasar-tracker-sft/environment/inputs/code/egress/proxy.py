"""Egress proxy in front of internal APIs used by the collection workers.

Workers never talk to upstream services directly: every request goes out
through this proxy so we have one access log, one place to hold upstream
credentials, and response compression on the way back to the workers
(tracker history payloads are large and the collection box sits on a
metered link).

    python -m egress.proxy --config egress/proxy.yaml
"""
from __future__ import annotations

import argparse

from aiohttp import web

from .accesslog import AccessLog
from .auth import CredentialStore
from .compress import Compressor
from .config import ProxyConfig, load
from .headers import upstream_request_headers
from .limits import InflightLimiter
from .metrics import ProxyMetrics
from .upstream import Upstream, deadline_from


class EgressProxy:
    def __init__(self, cfg: ProxyConfig) -> None:
        self.cfg = cfg
        self.upstreams: dict[str, str] = {k.strip("/"): v.rstrip("/") for k, v in cfg.upstreams.items()}
        self.compressor = Compressor(cfg.compression)
        self.log = AccessLog(cfg.access_log)
        self.creds = CredentialStore(cfg.credentials)
        self.limiter = InflightLimiter(cfg.max_inflight)
        self.upstream = Upstream(cfg.upstream_timeout_s, cfg.deadline_grace_s, cfg.max_inflight)
        self.metrics = ProxyMetrics()

    async def start(self, app: web.Application) -> None:
        await self.upstream.start()

    async def stop(self, app: web.Application) -> None:
        await self.upstream.stop()
        self.log.close()

    def _route(self, path: str) -> tuple[str, str, str] | None:
        parts = path.lstrip("/").split("/", 1)
        base = self.upstreams.get(parts[0])
        if base is None:
            return None
        return parts[0], base, "/" + (parts[1] if len(parts) > 1 else "")

    async def handle(self, request: web.Request) -> web.StreamResponse:
        routed = self._route(request.path)
        if routed is None:
            self.metrics.unrouted += 1
            self.log.write(request, 404, 0, 0, 0.0, "")
            return web.json_response({"error": "no such upstream"}, status=404)
        name, base, rest = routed
        fwd = self.creds.rewrite(name, upstream_request_headers(request.headers, request.remote))
        body = await request.read() if request.can_read_body else None
        deadline = deadline_from(request.headers, self.cfg.upstream_timeout_s, self.cfg.deadline_grace_s)
        async with self.limiter.slot(request.remote or "-"):
            res = await self.upstream.forward(request.method, base + rest, request.query, fwd, body, deadline)
        payload, headers = res.body, res.headers
        encoding = ""
        if self.compressor.applies(request, headers, payload):
            payload = self.compressor.apply(headers, payload)
            encoding = "gzip"
        self.log.write(request, res.status, len(payload), len(res.body), res.ms, encoding)
        self.metrics.observe(name, res.status, len(res.body), len(payload), res.ms, bool(encoding), res.timed_out)
        return web.Response(status=res.status, body=payload, headers=headers)

    async def status(self, request: web.Request) -> web.Response:
        return web.json_response({"inflight": self.limiter.snapshot(), "access_log_lines": self.log.lines,
                                  "upstream_timeouts": self.upstream.timeouts, "upstream_errors": self.upstream.errors,
                                  **self.metrics.snapshot()})


def build_app(cfg: ProxyConfig) -> web.Application:
    proxy = EgressProxy(cfg)
    app = web.Application()
    app.on_startup.append(proxy.start)
    app.on_cleanup.append(proxy.stop)
    app.router.add_get("/-/status", proxy.status)
    app.router.add_route("*", "/{tail:.*}", proxy.handle)
    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="egress/proxy.yaml")
    args = ap.parse_args()
    cfg = load(args.config)
    host, port = cfg.host_port
    web.run_app(build_app(cfg), host=host, port=port, access_log=None, print=None,
                keepalive_timeout=cfg.keepalive_timeout_s)


if __name__ == "__main__":
    main()
