from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from ..config import HttpConfig
from .errors import RunNotFound, TrackerError, TrackerUnavailable
from .ratelimit import TokenBucket
from .transport import CachingTransport

USER_AGENT = "agentrun/0.9.2"
_RETRY_STATUS = {429, 502, 503, 504}


class TrackerClient:
    """One connection pool (and one response cache) per tracker base URL per worker."""

    def __init__(self, base_url: str, cfg: HttpConfig, worker_id: int) -> None:
        self.base_url = base_url.rstrip("/")
        self.cfg = cfg
        self.worker_id = worker_id
        self.bucket = TokenBucket(cfg.rate_limit_per_s, cfg.rate_limit_burst)
        inner = httpx.AsyncHTTPTransport(
            limits=httpx.Limits(max_connections=cfg.max_connections, max_keepalive_connections=cfg.max_connections),
            retries=0,
        )
        self.transport: httpx.AsyncBaseTransport
        if cfg.cache.enabled:
            self.transport = CachingTransport(inner, max_entries=cfg.cache.max_entries)
        else:
            self.transport = inner
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            transport=self.transport,
            timeout=httpx.Timeout(cfg.timeout_s, connect=cfg.connect_timeout_s),
            headers={
                "User-Agent": f"{USER_AGENT} worker/{worker_id}",
                "Accept": "application/json",
                "Authorization": f"Bearer {cfg.token}",
            },
            event_hooks={"request": [self._throttle]},
        )

    async def _throttle(self, request: httpx.Request) -> None:
        await self.bucket.acquire()

    def scoped(self, project: str, session_id: str) -> "ScopedTracker":
        return ScopedTracker(self, project, session_id)

    def stats(self) -> dict[str, Any]:
        out: dict[str, Any] = {"base_url": self.base_url, "throttle_wait_s": round(self.bucket.waited_s, 3)}
        if isinstance(self.transport, CachingTransport):
            out["cache"] = self.transport.stats.as_dict() | {"entries": len(self.transport)}
        return out

    async def aclose(self) -> None:
        await self._http.aclose()


@dataclass
class ScopedTracker:
    """A tracker handle bound to one project and one session.

    Runs are addressed by name, and names are only unique inside a project,
    so every request carries the project in the X-Project header.
    """

    client: TrackerClient
    project: str
    session_id: str
    on_retry: Callable[..., None] | None = None
    _seq: int = 0

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        cfg = self.client.cfg
        http = self.client._http
        # httpx merges the client's headers into every request it builds
        http.headers["X-Project"] = self.project
        attempt = 0
        while True:
            attempt += 1
            self._seq += 1
            try:
                resp = await http.get(path, params=_clean(params), headers={"X-Request-Id": f"{self.session_id}.{self._seq}"})
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                if attempt > cfg.max_retries:
                    raise TrackerUnavailable(599, f"transport error: {exc!r}") from exc
                wait = _backoff(attempt, cfg)
                self._retrying(attempt, 599, wait)
                await asyncio.sleep(wait)
                continue
            if resp.status_code in _RETRY_STATUS and attempt <= cfg.max_retries:
                retry_after = _retry_after(resp)
                wait = max(retry_after or 0.0, _backoff(attempt, cfg))
                self._retrying(attempt, resp.status_code, wait)
                await asyncio.sleep(wait)
                continue
            return _decode(resp)

    def _retrying(self, attempt: int, status: int, wait: float) -> None:
        if self.on_retry is not None:
            self.on_retry(attempt=attempt, status=status, wait_s=round(wait, 3))


def _clean(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _backoff(attempt: int, cfg: HttpConfig) -> float:
    base = cfg.backoff_base_s * (2 ** (attempt - 1))
    return min(cfg.backoff_max_s, base) * (0.5 + random.random())


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _decode(resp: httpx.Response) -> Any:
    if resp.status_code == 404:
        raise RunNotFound(404, _message(resp))
    if resp.status_code in _RETRY_STATUS:
        raise TrackerUnavailable(resp.status_code, _message(resp), _retry_after(resp))
    if resp.status_code >= 400:
        raise TrackerError(resp.status_code, _message(resp))
    return resp.json()


def _message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return resp.text[:200]
    if isinstance(body, dict):
        return str(body.get("error") or body.get("detail") or body)[:200]
    return str(body)[:200]


class ClientRegistry:
    """Clients live for the whole worker process; jobs that point at the same base URL share one."""

    def __init__(self, worker_id: int) -> None:
        self.worker_id = worker_id
        self._clients: dict[str, TrackerClient] = {}

    def get(self, base_url: str, cfg: HttpConfig) -> TrackerClient:
        key = base_url.rstrip("/")
        client = self._clients.get(key)
        if client is None:
            client = TrackerClient(key, cfg, self.worker_id)
            self._clients[key] = client
        return client

    def stats(self) -> list[dict[str, Any]]:
        return [c.stats() for c in self._clients.values()]

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
