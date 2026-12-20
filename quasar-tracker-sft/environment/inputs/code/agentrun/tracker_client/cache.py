"""Client-side response cache for the tracker API.

The tracker marks responses for finished runs as cacheable, and the QA and
eval jobs ask for the same runs over and over, so each worker keeps a small
private cache in front of its connection pool.  Only GETs are cached, only
when the response carries a positive max-age, and stored variants are keyed
on the request headers named in the response's Vary header (RFC 9110
§12.5.5, RFC 9111 §4.1).

Entries are evicted least-recently-used once ``max_entries`` URLs are held.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from ..net.http11 import Headers, Request, Response

_UNCACHEABLE_DIRECTIVES = {"no-store", "no-cache"}
CACHEABLE_STATUS = {200, 203, 404, 410}


@dataclass
class Variant:
    vary: tuple[tuple[str, str], ...]
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes
    stored_at: float
    expires_at: float


@dataclass
class Entry:
    variants: list[Variant] = field(default_factory=list)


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


def max_age(headers: Headers) -> float | None:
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


def vary_names(headers: Headers) -> tuple[str, ...] | None:
    """Header names a stored response varies on; None for ``Vary: *`` (never reusable)."""
    raw = headers.get("vary")
    if raw is None:
        return ()
    names = sorted({h.strip().lower() for h in raw.split(",") if h.strip()})
    if "*" in names:
        return None
    return tuple(names)


class ResponseCache:
    def __init__(self, max_entries: int = 512, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_entries = max_entries
        self.clock = clock
        self._entries: OrderedDict[tuple[str, str], Entry] = OrderedDict()
        self.stats = CacheStats()

    @staticmethod
    def primary_key(request: Request) -> tuple[str, str]:
        return request.method, request.target

    @staticmethod
    def request_values(request: Request, names: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        return tuple((n, request.header(n)) for n in names)

    def lookup(self, request: Request) -> Variant | None:
        if request.method != "GET":
            return None
        self.stats.lookups += 1
        key = self.primary_key(request)
        entry = self._entries.get(key)
        if entry is None:
            return None
        now = self.clock()
        live = [v for v in entry.variants if v.expires_at > now]
        self.stats.expired += len(entry.variants) - len(live)
        entry.variants = live
        if not live:
            del self._entries[key]
            return None
        for variant in live:
            names = tuple(n for n, _ in variant.vary)
            if self.request_values(request, names) == variant.vary:
                self._entries.move_to_end(key)
                self.stats.hits += 1
                return variant
        return None

    def store(self, request: Request, response: Response) -> bool:
        if request.method != "GET" or response.status not in CACHEABLE_STATUS:
            return False
        age = max_age(response.headers)
        if age is None:
            return False
        names = vary_names(response.headers)
        if names is None:
            return False
        now = self.clock()
        variant = Variant(
            vary=self.request_values(request, names),
            status=response.status,
            reason=response.reason,
            headers=response.headers.as_list(),
            body=response.body,
            stored_at=now,
            expires_at=now + age,
        )
        key = self.primary_key(request)
        entry = self._entries.get(key)
        if entry is None:
            entry = Entry()
            self._entries[key] = entry
        entry.variants = [v for v in entry.variants if v.vary != variant.vary]
        entry.variants.insert(0, variant)
        self._entries.move_to_end(key)
        self.stats.stores += 1
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
            self.stats.evictions += 1
        return True

    def replay(self, variant: Variant) -> Response:
        headers = Headers(variant.headers)
        age = int(self.clock() - variant.stored_at)
        headers.set("Age", str(age))
        return Response(
            status=variant.status,
            reason=variant.reason,
            headers=headers,
            body=variant.body,
            extensions={"from_cache": True},
        )

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
