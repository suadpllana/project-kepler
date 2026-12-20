"""Forwarding to upstream services.

Callers may send ``X-Request-Deadline-Ms`` (how long they will wait for the
answer).  The upstream call is then given that long plus
``deadline_grace_s`` before it is abandoned with a 504; without the header
the proxy-wide ``upstream_timeout_s`` applies.  The grace keeps an upstream
call that is about to finish from being abandoned just short of the line.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import aiohttp

from .headers import downstream_response_headers


@dataclass
class UpstreamResult:
    status: int
    headers: dict[str, str]
    body: bytes
    ms: float
    timed_out: bool = False


def deadline_from(headers, default_s: float, grace_s: float) -> float:
    raw = headers.get("X-Request-Deadline-Ms")
    if raw is None:
        return default_s
    try:
        ms = float(raw)
    except ValueError:
        return default_s
    if ms <= 0:
        return default_s
    return min(default_s, ms / 1000.0 + grace_s)


class Upstream:
    def __init__(self, timeout_s: float, grace_s: float, connector_limit: int = 64) -> None:
        self.timeout_s = timeout_s
        self.grace_s = grace_s
        self.connector_limit = connector_limit
        self.session: aiohttp.ClientSession | None = None
        self.timeouts = 0
        self.errors = 0

    async def start(self) -> None:
        self.session = aiohttp.ClientSession(
            auto_decompress=False,
            connector=aiohttp.TCPConnector(limit=self.connector_limit),
        )

    async def stop(self) -> None:
        if self.session is not None:
            await self.session.close()

    async def forward(self, method: str, url: str, params, headers: dict[str, str], body: bytes | None,
                      deadline_s: float) -> UpstreamResult:
        assert self.session is not None, "upstream not started"
        t0 = time.perf_counter()
        try:
            async with self.session.request(method, url, params=params, headers=headers, data=body,
                                            timeout=aiohttp.ClientTimeout(total=deadline_s)) as up:
                payload = await up.read()
                out_headers = downstream_response_headers(up.headers)
                return UpstreamResult(up.status, out_headers, payload, (time.perf_counter() - t0) * 1000)
        except asyncio.TimeoutError:
            self.timeouts += 1
            ms = (time.perf_counter() - t0) * 1000
            return UpstreamResult(504, {"Content-Type": "application/json"}, b'{"error": "upstream timeout"}', ms, True)
        except aiohttp.ClientError:
            self.errors += 1
            ms = (time.perf_counter() - t0) * 1000
            return UpstreamResult(502, {"Content-Type": "application/json"}, b'{"error": "upstream unavailable"}', ms)
