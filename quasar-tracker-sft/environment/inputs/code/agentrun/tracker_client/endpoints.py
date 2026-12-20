"""Tracker v2 endpoints the tools use, with their query parameters.

Paths are built here and nowhere else so that one logical request always
maps to one URL (the response cache is keyed on it) and so a typo in a
parameter name fails loudly instead of being silently ignored by the
tracker.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

API_PREFIX = "/v2"
METRIC_AGGS = ("last", "min", "max")
RUN_STATES = ("running", "finished", "crashed")
MAX_LIST_LIMIT = 200


class EndpointError(ValueError):
    """A request the tracker would reject (or misread) was about to be built."""


def _seg(value: str, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise EndpointError(f"{what} must be a non-empty string")
    return quote(value, safe="")


@dataclass(frozen=True)
class Call:
    """A ready-to-send tracker request: path below the base URL, plus query parameters."""

    endpoint: str
    path: str
    params: dict[str, Any]


def list_runs(tag: str | None = None, state: str | None = None, limit: int = 50) -> Call:
    if state is not None and state not in RUN_STATES:
        raise EndpointError(f"state must be one of {RUN_STATES}")
    if not 1 <= int(limit) <= MAX_LIST_LIMIT:
        raise EndpointError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
    return Call("runs", f"{API_PREFIX}/runs", {"tag": tag, "state": state, "limit": int(limit)})


def run_info(run: str) -> Call:
    return Call("run", f"{API_PREFIX}/runs/{_seg(run, 'run')}", {})


def metric(run: str, key: str, agg: str | None = None, step: int | None = None) -> Call:
    """A metric value: an aggregate over the run (``agg``) or the value at a step, never both."""
    if (agg is None) == (step is None):
        raise EndpointError("give exactly one of agg and step")
    path = f"{API_PREFIX}/runs/{_seg(run, 'run')}/metrics/{_seg(key, 'key')}"
    if step is not None:
        if int(step) < 0:
            raise EndpointError("step must be non-negative")
        return Call("metric_step", path, {"step": int(step)})
    if agg not in METRIC_AGGS:
        raise EndpointError(f"agg must be one of {METRIC_AGGS}")
    return Call("metric_agg", path, {"agg": agg})


def history(run: str, key: str, every: int) -> Call:
    if int(every) < 1:
        raise EndpointError("every must be at least 1")
    path = f"{API_PREFIX}/runs/{_seg(run, 'run')}/history/{_seg(key, 'key')}"
    return Call("history", path, {"every": int(every)})


def family(path: str) -> str:
    """Endpoint name for a request path (for logs and per-endpoint counters)."""
    rest = path.split("?", 1)[0]
    if API_PREFIX in rest:
        rest = rest[rest.index(API_PREFIX) + len(API_PREFIX):]
    parts = [p for p in rest.split("/") if p]
    if parts == ["runs"]:
        return "runs"
    if len(parts) == 2 and parts[0] == "runs":
        return "run"
    if len(parts) == 4 and parts[2] == "metrics":
        return "metric"
    if len(parts) == 4 and parts[2] == "history":
        return "history"
    return "other"
