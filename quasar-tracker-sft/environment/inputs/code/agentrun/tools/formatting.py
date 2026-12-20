"""Shape tracker responses into the tool results the student sees.

The tracker's v2 bodies carry fields the student never needs (echoed names,
timestamps, request parameters).  Each view keeps what the teacher answers
from and nothing else, so tool messages stay short.  A body that lacks a
field its view needs is rejected as malformed rather than passed on half
empty: a trajectory with a guessed or missing value is worse than none.
"""
from __future__ import annotations

from typing import Any

from ..tracker_client import MalformedResponse

RUN_FIELDS = ("state", "step", "total_steps", "tags", "config", "updated_at")
LIST_ROW_FIELDS = ("name", "state", "tags", "updated_at")
MAX_POINTS = 400


def _need(body: Any, keys: tuple[str, ...], what: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise MalformedResponse(f"{what}: expected an object, got {type(body).__name__}")
    missing = [k for k in keys if k not in body]
    if missing:
        raise MalformedResponse(f"{what}: missing {', '.join(missing)}")
    return body


def run_view(body: Any) -> dict[str, Any]:
    body = _need(body, ("state", "step", "total_steps", "config"), "run")
    if not isinstance(body["config"], dict):
        raise MalformedResponse("run: config is not an object")
    return {k: body.get(k) for k in RUN_FIELDS}


def list_view(body: Any, limit: int) -> dict[str, Any]:
    body = _need(body, ("runs",), "run list")
    rows = body["runs"]
    if not isinstance(rows, list):
        raise MalformedResponse("run list: runs is not a list")
    out = []
    for row in rows[:limit]:
        row = _need(row, ("name", "state"), "run list row")
        out.append({k: row.get(k) for k in LIST_ROW_FIELDS})
    return {"runs": out}


def metric_view(body: Any, agg: str | None) -> dict[str, Any]:
    body = _need(body, ("step", "value"), "metric")
    value = body["value"]
    if value is not None and not isinstance(value, (int, float)):
        raise MalformedResponse("metric: value is not a number")
    if agg is None:
        # value at (or just before) the step the caller asked for
        return {"value": value}
    return {"agg": agg, "step": body["step"], "value": value}


def history_view(body: Any, every: int) -> dict[str, Any]:
    body = _need(body, ("points",), "history")
    points = body["points"]
    if not isinstance(points, list):
        raise MalformedResponse("history: points is not a list")
    clean = []
    for p in points:
        if not (isinstance(p, (list, tuple)) and len(p) == 2):
            raise MalformedResponse("history: point is not a [step, value] pair")
        step, value = p
        # the tracker can return a finer series than asked for (it serves
        # from its own downsampled tiers); keep the grid the caller asked for
        if every > 1 and step % every:
            continue
        clean.append([step, value])
    if len(clean) > MAX_POINTS:
        stride = -(-len(clean) // MAX_POINTS)
        clean = clean[::stride] + ([clean[-1]] if (len(clean) - 1) % stride else [])
    return {"every": every, "points": clean}
