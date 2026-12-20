"""Per-upstream counters for the proxy's status page.

``GET /-/status`` returns these next to the in-flight numbers, so the
collection dashboard can show request rate, error mix and upstream latency
per upstream without parsing the access log.
"""
from __future__ import annotations

import bisect
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

LATENCY_BOUNDS_MS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)


@dataclass
class UpstreamCounters:
    requests: int = 0
    by_class: Counter = field(default_factory=Counter)      # "2xx", "4xx", ...
    by_status: Counter = field(default_factory=Counter)
    timeouts: int = 0
    gzipped: int = 0
    bytes_in: int = 0
    bytes_out: int = 0
    latency: list[int] = field(default_factory=lambda: [0] * (len(LATENCY_BOUNDS_MS) + 1))
    latency_total_ms: float = 0.0
    latency_max_ms: float = 0.0

    def observe(self, status: int, upstream_bytes: int, sent_bytes: int, ms: float, gzipped: bool, timed_out: bool) -> None:
        self.requests += 1
        self.by_class[f"{status // 100}xx"] += 1
        self.by_status[status] += 1
        self.bytes_in += upstream_bytes
        self.bytes_out += sent_bytes
        self.gzipped += int(gzipped)
        self.timeouts += int(timed_out)
        self.latency[bisect.bisect_left(LATENCY_BOUNDS_MS, ms)] += 1
        self.latency_total_ms += ms
        self.latency_max_ms = max(self.latency_max_ms, ms)

    def quantile(self, q: float) -> float | None:
        if not self.requests:
            return None
        target, seen = q * self.requests, 0
        for i, n in enumerate(self.latency):
            seen += n
            if seen >= target:
                return float(LATENCY_BOUNDS_MS[i]) if i < len(LATENCY_BOUNDS_MS) else self.latency_max_ms
        return self.latency_max_ms

    def as_dict(self) -> dict[str, Any]:
        mean = self.latency_total_ms / self.requests if self.requests else None
        return {
            "requests": self.requests,
            "status_classes": dict(self.by_class),
            "top_status": dict(self.by_status.most_common(6)),
            "timeouts": self.timeouts,
            "gzipped": self.gzipped,
            "compression_ratio": round(self.bytes_out / self.bytes_in, 3) if self.bytes_in else None,
            "latency_ms": {"mean": round(mean, 1) if mean is not None else None, "p50": self.quantile(0.5),
                           "p90": self.quantile(0.9), "p99": self.quantile(0.99), "max": round(self.latency_max_ms, 1)},
        }


class ProxyMetrics:
    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.started = clock()
        self.upstreams: dict[str, UpstreamCounters] = {}
        self.unrouted = 0

    def observe(self, upstream: str, status: int, upstream_bytes: int, sent_bytes: int, ms: float,
                gzipped: bool = False, timed_out: bool = False) -> None:
        c = self.upstreams.get(upstream)
        if c is None:
            c = self.upstreams[upstream] = UpstreamCounters()
        c.observe(status, upstream_bytes, sent_bytes, ms, gzipped, timed_out)

    def snapshot(self) -> dict[str, Any]:
        up = self.clock() - self.started
        return {
            "uptime_s": round(up, 1),
            "unrouted": self.unrouted,
            "upstreams": {name: c.as_dict() | {"rate_per_s": round(c.requests / up, 2) if up > 0 else None}
                          for name, c in sorted(self.upstreams.items())},
        }
