"""Client-side response cache for the tracker API.

The tracker marks responses for finished runs as cacheable, and the QA and
eval jobs ask for the same runs over and over, so each worker keeps a small
private cache in front of its connection pool.  Only GETs are cached, only
when the response carries a positive max-age, and stored variants are keyed
on the request headers named in the response's Vary header.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

import httpx

_UNCACHEABLE_DIRECTIVES = {"no-store", "no-cache"}
_CACHEABLE_STATUS = {200, 203, 404, 410}


@dataclass
class _Variant:
    vary: tuple[tuple[str, str], ...]
    status: int
    headers: list[tuple[bytes, bytes]]
    body: bytes
    stored_at: float
    expires_at: float


@dataclass
class _Entry:
    variants: list[_Variant] = field(default_factory=list)


@dataclass
class CacheStats:
    lookups: int = 0
    hits: int = 0
    stores: int = 0
    evictions: int = 0
    expired: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def parse_cache_control(value: str | None) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    if not value:
        return out
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip().strip('"')
        else:
            out[part.lower()] = None
    return out


def _max_age(headers: httpx.Headers) -> float | None:
    cc = parse_cache_control(headers.get("cache-control"))
    if _UNCACHEABLE_DIRECTIVES & cc.keys():
        return None
    raw = cc.get("max-age")
    if raw is None:
        return None
    try:
        age = float(raw)
    except ValueError:
        return None
    return age if age > 0 else None


def _vary_names(headers: httpx.Headers) -> tuple[str, ...] | None:
    raw = headers.get("vary")
    if raw is None:
        return ()
    names = sorted({h.strip().lower() for h in raw.split(",") if h.strip()})
    if "*" in names:
        return None
    return tuple(names)


class CachingTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._inner = inner
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self.stats = CacheStats()

    @staticmethod
    def _primary_key(request: httpx.Request) -> tuple[str, str]:
        return request.method, str(request.url)

    @staticmethod
    def _request_values(request: httpx.Request, names: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        return tuple((n, request.headers.get(n, "")) for n in names)

    def _lookup(self, request: httpx.Request) -> _Variant | None:
        key = self._primary_key(request)
        entry = self._entries.get(key)
        if entry is None:
            return None
        now = self._clock()
        live = [v for v in entry.variants if v.expires_at > now]
        self.stats.expired += len(entry.variants) - len(live)
        entry.variants = live
        if not live:
            del self._entries[key]
            return None
        for variant in live:
            names = tuple(n for n, _ in variant.vary)
            if self._request_values(request, names) == variant.vary:
                self._entries.move_to_end(key)
                return variant
        return None

    def _store(self, request: httpx.Request, response: httpx.Response, body: bytes) -> None:
        if response.status_code not in _CACHEABLE_STATUS:
            return
        age = _max_age(response.headers)
        if age is None:
            return
        names = _vary_names(response.headers)
        if names is None:
            return
        now = self._clock()
        variant = _Variant(
            vary=self._request_values(request, names),
            status=response.status_code,
            headers=list(response.headers.raw),
            body=body,
            stored_at=now,
            expires_at=now + age,
        )
        key = self._primary_key(request)
        entry = self._entries.get(key)
        if entry is None:
            entry = _Entry()
            self._entries[key] = entry
        entry.variants = [v for v in entry.variants if v.vary != variant.vary]
        entry.variants.insert(0, variant)
        self._entries.move_to_end(key)
        self.stats.stores += 1
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self.stats.evictions += 1

    def _replay(self, request: httpx.Request, variant: _Variant) -> httpx.Response:
        return httpx.Response(
            status_code=variant.status,
            headers=variant.headers,
            stream=httpx.ByteStream(variant.body),
            request=request,
            extensions={"from_cache": True},
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return await self._inner.handle_async_request(request)
        self.stats.lookups += 1
        variant = self._lookup(request)
        if variant is not None:
            self.stats.hits += 1
            return self._replay(request, variant)
        response = await self._inner.handle_async_request(request)
        body = b"".join([chunk async for chunk in response.aiter_raw()])
        await response.aclose()
        self._store(request, response, body)
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers.raw,
            stream=httpx.ByteStream(body),
            request=request,
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        self._entries.clear()
        await self._inner.aclose()

    def __len__(self) -> int:
        return len(self._entries)
