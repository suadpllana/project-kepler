"""The tracker tools the teacher calls, and how their results are recorded."""
from __future__ import annotations

from typing import Any

from ..tracker_client import MalformedResponse, RunNotFound, ScopedTracker, TrackerError
from ..tracker_client import endpoints as ep
from . import formatting
from .registry import ToolArgumentError, ToolRegistry, check_args

TOOLS = ToolRegistry()


async def _get(t: ScopedTracker, call: ep.Call) -> Any:
    return await t.get_json(call.path, call.params or None)


@TOOLS.register("list_runs")
async def list_runs(t: ScopedTracker, args: dict[str, Any]) -> Any:
    call = ep.list_runs(args.get("tag"), args.get("state"), int(args.get("limit", 50)))
    return formatting.list_view(await _get(t, call), call.params["limit"])


@TOOLS.register("get_run")
async def get_run(t: ScopedTracker, args: dict[str, Any]) -> Any:
    return formatting.run_view(await _get(t, ep.run_info(args["run"])))


@TOOLS.register("get_metric")
async def get_metric(t: ScopedTracker, args: dict[str, Any]) -> Any:
    if args.get("step") is not None:
        call = ep.metric(args["run"], args["key"], step=int(args["step"]))
        return formatting.metric_view(await _get(t, call), None)
    agg = args.get("agg", "last")
    return formatting.metric_view(await _get(t, ep.metric(args["run"], args["key"], agg=agg)), agg)


@TOOLS.register("get_history")
async def get_history(t: ScopedTracker, args: dict[str, Any]) -> Any:
    call = ep.history(args["run"], args["key"], int(args.get("every", 500)))
    return formatting.history_view(await _get(t, call), call.params["every"])


async def call_tool(t: ScopedTracker, name: str, args: dict[str, Any]) -> tuple[Any, int]:
    """Returns (result, status). Tracker errors become a structured result the teacher can read."""
    try:
        args = check_args(name, args)
    except ToolArgumentError as exc:
        return {"error": "bad_arguments", "detail": str(exc)}, 400
    fn = TOOLS.get(name)
    try:
        return await fn(t, args), 200
    except ep.EndpointError as exc:
        return {"error": "bad_arguments", "detail": str(exc)}, 400
    except RunNotFound as exc:
        return {"error": "not_found", "detail": exc.message}, 404
    except MalformedResponse as exc:
        return {"error": "tracker_error", "status": exc.status, "detail": exc.message}, exc.status
    except TrackerError as exc:
        return {"error": "tracker_error", "status": exc.status, "detail": exc.message}, exc.status
