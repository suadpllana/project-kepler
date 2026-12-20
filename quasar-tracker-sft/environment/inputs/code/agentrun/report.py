"""Collection report: what a run did, from the runner logs alone.

``agentrun summarize`` prints this after every collection; the numbers go
into the collection's ticket so we can compare runs (sessions per job and
status, tool errors by tool and status, retries by reason, pool and cache
counters, latency).  Everything here is read from ``logs/runner``; the
session record files are not needed.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .logutil import parse_ts, read_events

# counters that pool_stats reports as running totals per client
POOL_TOTALS = ("opened", "closed", "reused", "requests", "read_timeouts", "protocol_errors", "retired_age",
               "retired_idle", "discarded_late", "pool_waits")


@dataclass
class WorkerReport:
    worker: int
    first_ts: float | None = None
    last_ts: float | None = None
    sessions: Counter = field(default_factory=Counter)
    pool: dict[str, int] = field(default_factory=dict)
    cache: dict[str, int] = field(default_factory=dict)
    max_open: int = 0
    crashes: int = 0

    @property
    def span_s(self) -> float:
        if self.first_ts is None or self.last_ts is None:
            return 0.0
        return self.last_ts - self.first_ts


@dataclass
class Report:
    workers: dict[int, WorkerReport] = field(default_factory=dict)
    events: Counter = field(default_factory=Counter)
    sessions: Counter = field(default_factory=Counter)          # (job, status)
    tool_calls: Counter = field(default_factory=Counter)        # (job, tool)
    tool_errors: Counter = field(default_factory=Counter)       # (job, tool, status)
    retries: Counter = field(default_factory=Counter)           # reason
    retries_by_path: Counter = field(default_factory=Counter)   # endpoint family
    attempts_hist: Counter = field(default_factory=Counter)     # attempts per call
    errors: Counter = field(default_factory=Counter)            # session error text (truncated)
    files: list[str] = field(default_factory=list)

    def worker(self, wid: int) -> WorkerReport:
        w = self.workers.get(wid)
        if w is None:
            w = self.workers[wid] = WorkerReport(wid)
        return w

    def as_dict(self) -> dict[str, Any]:
        pool_total: Counter = Counter()
        cache_total: Counter = Counter()
        for w in self.workers.values():
            pool_total.update(w.pool)
            cache_total.update(w.cache)
        calls = sum(self.tool_calls.values())
        errs = sum(self.tool_errors.values())
        span = max((w.span_s for w in self.workers.values()), default=0.0)
        return {
            "files": len(self.files),
            "span_min": round(span / 60.0, 1),
            "events": dict(self.events.most_common()),
            "sessions": {f"{j}/{s}": n for (j, s), n in sorted(self.sessions.items())},
            "tool_calls": calls,
            "tool_error_rate": round(errs / calls, 4) if calls else 0.0,
            "tool_errors": {f"{j}/{t}/{s}": n for (j, t, s), n in self.tool_errors.most_common()},
            "attempts_per_call": {str(k): v for k, v in sorted(self.attempts_hist.items())},
            "retries": dict(self.retries.most_common()),
            "retries_by_endpoint": dict(self.retries_by_path.most_common()),
            "pool": dict(pool_total),
            "cache": dict(cache_total),
            "session_errors": dict(self.errors.most_common(10)),
            "workers": {
                w.worker: {"span_min": round(w.span_s / 60.0, 1), "sessions": sum(w.sessions.values()),
                           "crashes": w.crashes, "max_open_conns": w.max_open}
                for w in sorted(self.workers.values(), key=lambda x: x.worker)
            },
        }


def endpoint_family(path: str) -> str:
    """``/v2/runs/foo/metrics/val_loss`` -> ``runs/*/metrics``."""
    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == "v2":
        parts = parts[1:]
    if not parts:
        return "/"
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]}/*"
    return f"{parts[0]}/*/{parts[2]}"


def _merge_totals(dst: dict[str, int], src: dict[str, Any], keys: Iterable[str]) -> None:
    # pool_stats and worker_stats carry running totals; keep the largest seen
    for k in keys:
        v = src.get(k)
        if isinstance(v, (int, float)) and v > dst.get(k, 0):
            dst[k] = int(v)


def _session_end(rep: Report, w: WorkerReport, rec: dict[str, Any]) -> None:
    job, status = rec.get("job", "?"), rec.get("status", "?")
    rep.sessions[(job, status)] += 1
    w.sessions[(job, status)] += 1
    if rec.get("error"):
        rep.errors[str(rec["error"])[:80]] += 1
    for call in rec.get("calls") or ():
        tool = call.get("tool", "?")
        rep.tool_calls[(job, tool)] += 1
        rep.attempts_hist[int(call.get("attempts") or 1)] += 1
        st = int(call.get("status") or 200)
        if st != 200:
            rep.tool_errors[(job, tool, st)] += 1


def build_report(log_dir: str | Path) -> Report:
    rep = Report()
    for path in sorted(Path(log_dir).glob("worker-*.jsonl")):
        rep.files.append(path.name)
        for rec in read_events(path):
            ev = rec.get("ev", "?")
            rep.events[ev] += 1
            w = rep.worker(int(rec.get("worker", -1)))
            ts = parse_ts(rec["ts"]) if "ts" in rec else None
            if ts is not None:
                w.first_ts = ts if w.first_ts is None else min(w.first_ts, ts)
                w.last_ts = ts if w.last_ts is None else max(w.last_ts, ts)
            if ev == "session_end":
                _session_end(rep, w, rec)
            elif ev == "session_crash":
                w.crashes += 1
            elif ev == "http_retry":
                rep.retries[rec.get("reason", "?")] += 1
                rep.retries_by_path[endpoint_family(rec.get("path", ""))] += 1
            elif ev == "pool_stats":
                _merge_totals(w.pool, rec, POOL_TOTALS)
                w.max_open = max(w.max_open, int(rec.get("open") or 0))
            elif ev == "worker_stats":
                for client in rec.get("clients") or ():
                    _merge_totals(w.cache, client.get("cache") or {}, ("lookups", "hits", "stores", "evictions", "expired"))
    return rep


def per_minute(log_dir: str | Path, ev: str = "session_end") -> list[tuple[int, int]]:
    """Events per minute since the first one, all workers together (for spotting stalls)."""
    buckets: dict[int, int] = defaultdict(int)
    t0: float | None = None
    stamps: list[float] = []
    for path in sorted(Path(log_dir).glob("worker-*.jsonl")):
        for rec in read_events(path, ev):
            stamps.append(parse_ts(rec["ts"]))
    if not stamps:
        return []
    t0 = min(stamps)
    for ts in stamps:
        buckets[int((ts - t0) // 60)] += 1
    return sorted(buckets.items())
