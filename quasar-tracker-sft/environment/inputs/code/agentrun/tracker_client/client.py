"""Tracker API client used by every job on a worker.

One ``TrackerClient`` per tracker base URL per worker process: one
connection pool to the egress proxy, one response cache, one request
budget.  Sessions get a ``ScopedTracker`` bound to their project; runs are
addressed by name and names are only unique inside a project, so every
request carries the project in ``X-Project``.
"""
from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import HttpConfig
from ..net.connpool import ConnectError, ConnectionPool, PoolLimits, PoolTimeout, ReadTimeout
from ..net.http11 import Headers, ProtocolError, Request, Response
from ..net.url import build_url, parse_base
from .cache import ResponseCache
from .errors import RunNotFound, TrackerError, TrackerUnavailable
from .ratelimit import TokenBucket
from .retry import RetryPolicy, parse_retry_after

USER_AGENT = "agentrun/0.11.0"

EventFn = Callable[..., None]


class TrackerClient:
    def __init__(self, base_url: str, cfg: HttpConfig, worker_id: int, emit: EventFn | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.base = parse_base(self.base_url)
        self.cfg = cfg
        self.worker_id = worker_id
        self.emit = emit or (lambda *a, **k: None)
        self.bucket = TokenBucket(cfg.rate_limit_per_s, cfg.rate_limit_burst)
        self.pool = ConnectionPool(
            self.base,
            PoolLimits(
                max_connections=cfg.max_connections,
                connect_timeout_s=cfg.connect_timeout_s,
                read_timeout_s=cfg.read_timeout_s,
                pool_timeout_s=cfg.pool_timeout_s,
                keepalive_expiry_s=cfg.keepalive_expiry_s,
                max_conn_age_s=cfg.max_conn_age_s,
            ),
        )
        self.cache = ResponseCache(cfg.cache.max_entries) if cfg.cache.enabled else None
        self.retry = RetryPolicy(cfg.max_retries, cfg.backoff_base_s, cfg.backoff_max_s)
        self.headers = Headers({
            "User-Agent": f"{USER_AGENT} worker/{worker_id}",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "Authorization": f"Bearer {cfg.token}",
            # lets the proxy give up on the upstream call when we do
            "X-Request-Deadline-Ms": str(int(cfg.read_timeout_s * 1000)),
        })

    def scoped(self, project: str, session_id: str) -> "ScopedTracker":
        return ScopedTracker(self, project, session_id)

    async def fetch(self, path: str, params: dict[str, Any] | None, headers: dict[str, str]) -> Response:
        """One attempt: answered from the cache, or one request through the pool."""
        url = build_url(self.base, path, params)
        req = Request("GET", url.target, url.authority, self.headers.merged(headers))
        if self.cache is not None:
            variant = self.cache.lookup(req)
            if variant is not None:
                return self.cache.replay(variant)
        await self.bucket.acquire()
        resp = await self.pool.request(req)
        if self.cache is not None:
            self.cache.store(req, resp)
        return resp

    def stats(self) -> dict[str, Any]:
        out: dict[str, Any] = {"base_url": self.base_url, "throttle_wait_s": round(self.bucket.waited_s, 3)}
        out["pool"] = self.pool.snapshot()
        if self.cache is not None:
            out["cache"] = self.cache.stats.as_dict() | {"entries": len(self.cache)}
        return out

    async def aclose(self) -> None:
        if self.cache is not None:
            self.cache.clear()
        await self.pool.aclose()


@dataclass
class CallInfo:
    """What the last ``get_json`` did, for the session log."""

    rid: str = ""
    attempts: int = 0
    retries: list[str] = field(default_factory=list)


@dataclass
class ScopedTracker:
    client: TrackerClient
    project: str
    session_id: str
    _seq: int = 0
    last: CallInfo = field(default_factory=CallInfo)

    def _next_rid(self) -> str:
        self._seq += 1
        return f"{self.session_id}.{self._seq}"

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        policy = self.client.retry
        info = CallInfo()
        self.last = info
        rng = random.Random(f"{self.session_id}:{self._seq}")
        attempt = 0
        while True:
            attempt += 1
            rid = self._next_rid()
            info.rid, info.attempts = rid, attempt
            try:
                resp = await self.client.fetch(path, params, {"X-Project": self.project, "X-Request-Id": rid})
            except (ReadTimeout, ConnectError, PoolTimeout, ConnectionError, ProtocolError, asyncio.IncompleteReadError) as exc:
                if not policy.should_retry_error(attempt):
                    raise TrackerUnavailable(599, f"transport error: {exc!r}") from exc
                wait = policy.backoff(attempt, rng)
                reason = "timeout" if isinstance(exc, ReadTimeout) else type(exc).__name__
                self._note_retry(info, rid, path, attempt, reason, wait)
                await asyncio.sleep(wait)
                continue
            if policy.should_retry_status(resp.status, attempt):
                wait = policy.backoff(attempt, rng, parse_retry_after(resp.headers.get("retry-after")))
                self._note_retry(info, rid, path, attempt, f"status {resp.status}", wait)
                await asyncio.sleep(wait)
                continue
            return _decode(resp)

    def _note_retry(self, info: CallInfo, rid: str, path: str, attempt: int, reason: str, wait: float) -> None:
        info.retries.append(reason)
        self.client.emit(
            "http_retry",
            session=self.session_id,
            project=self.project,
            rid=rid,
            path=path,
            attempt=attempt,
            reason=reason,
            wait_s=round(wait, 3),
        )


def _decode(resp: Response) -> Any:
    if resp.status == 404:
        raise RunNotFound(404, _message(resp))
    if resp.status in (429, 502, 503, 504):
        raise TrackerUnavailable(resp.status, _message(resp), parse_retry_after(resp.headers.get("retry-after")))
    if resp.status >= 400:
        raise TrackerError(resp.status, _message(resp))
    try:
        return resp.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ProtocolError) as exc:
        raise TrackerError(502, f"undecodable body: {exc}") from exc


def _message(resp: Response) -> str:
    try:
        body = resp.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ProtocolError):
        return resp.text[:200]
    if isinstance(body, dict):
        return str(body.get("error") or body.get("detail") or body)[:200]
    return str(body)[:200]


class ClientRegistry:
    """Clients live for the whole worker process; jobs that point at the same base URL share one."""

    def __init__(self, worker_id: int, emit: EventFn | None = None) -> None:
        self.worker_id = worker_id
        self.emit = emit
        self._clients: dict[str, TrackerClient] = {}

    def get(self, base_url: str, cfg: HttpConfig) -> TrackerClient:
        key = base_url.rstrip("/")
        client = self._clients.get(key)
        if client is None:
            client = TrackerClient(key, cfg, self.worker_id, self.emit)
            self._clients[key] = client
        return client

    def stats(self) -> list[dict[str, Any]]:
        return [c.stats() for c in self._clients.values()]

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
