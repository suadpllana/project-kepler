from __future__ import annotations

from typing import Any, Awaitable, Callable
from urllib.parse import quote

from ..tracker_client import RunNotFound, ScopedTracker, TrackerError

ToolFn = Callable[[ScopedTracker, dict[str, Any]], Awaitable[Any]]


def _run_path(run: str) -> str:
    return f"/v2/runs/{quote(run, safe='')}"


async def list_runs(t: ScopedTracker, args: dict[str, Any]) -> Any:
    params = {"tag": args.get("tag"), "state": args.get("state"), "limit": int(args.get("limit", 50))}
    return await t.get_json("/v2/runs", params)


async def get_run(t: ScopedTracker, args: dict[str, Any]) -> Any:
    return await t.get_json(_run_path(args["run"]))


async def get_metric(t: ScopedTracker, args: dict[str, Any]) -> Any:
    path = f"{_run_path(args['run'])}/metrics/{quote(args['key'], safe='')}"
    if args.get("step") is not None:
        params = {"step": int(args["step"])}
    else:
        params = {"agg": args.get("agg", "last")}
    return await t.get_json(path, params)


async def get_history(t: ScopedTracker, args: dict[str, Any]) -> Any:
    path = f"{_run_path(args['run'])}/history/{quote(args['key'], safe='')}"
    return await t.get_json(path, {"every": int(args.get("every", 500))})


TOOLS: dict[str, ToolFn] = {
    "list_runs": list_runs,
    "get_run": get_run,
    "get_metric": get_metric,
    "get_history": get_history,
}


async def call_tool(t: ScopedTracker, name: str, args: dict[str, Any]) -> tuple[Any, int]:
    """Returns (result, status). Tracker errors become a structured result the teacher can read."""
    fn = TOOLS[name]
    try:
        return await fn(t, args), 200
    except RunNotFound as exc:
        return {"error": "not_found", "detail": exc.message}, 404
    except TrackerError as exc:
        return {"error": "tracker_error", "status": exc.status, "detail": exc.message}, exc.status
