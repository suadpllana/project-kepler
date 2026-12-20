"""In-process counters and latency summaries, reported periodically to the event log."""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Histogram:
    """Fixed-bucket histogram (milliseconds by default) with exact count/sum/max."""

    bounds: tuple[float, ...] = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)
    counts: list[int] = field(default_factory=list)
    n: int = 0
    total: float = 0.0
    max: float = 0.0

    def __post_init__(self) -> None:
        if not self.counts:
            self.counts = [0] * (len(self.bounds) + 1)

    def observe(self, value: float) -> None:
        self.counts[bisect.bisect_left(self.bounds, value)] += 1
        self.n += 1
        self.total += value
        self.max = max(self.max, value)

    def quantile(self, q: float) -> float:
        if not self.n:
            return math.nan
        target = q * self.n
        seen = 0
        for i, c in enumerate(self.counts):
            seen += c
            if seen >= target:
                return self.bounds[i] if i < len(self.bounds) else self.max
        return self.max

    def summary(self) -> dict[str, Any]:
        if not self.n:
            return {"n": 0}
        return {"n": self.n, "mean": round(self.total / self.n, 2), "p50": self.quantile(0.5),
                "p90": self.quantile(0.9), "p99": self.quantile(0.99), "max": round(self.max, 1)}


class Stats:
    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.hists: dict[str, Histogram] = {}

    def incr(self, name: str, by: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + by

    def observe(self, name: str, value: float) -> None:
        h = self.hists.get(name)
        if h is None:
            h = self.hists[name] = Histogram()
        h.observe(value)

    def snapshot(self, reset: bool = False) -> dict[str, Any]:
        out = {"counters": dict(self.counters), "latency_ms": {k: h.summary() for k, h in self.hists.items()}}
        if reset:
            self.counters.clear()
            self.hists.clear()
        return out
