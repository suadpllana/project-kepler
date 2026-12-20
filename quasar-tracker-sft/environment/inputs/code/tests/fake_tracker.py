"""An in-memory stand-in for the tracker tools, for teacher and job tests.

Runs are described by their info dict and a metric function; tool calls are
answered the way ``agentrun.tools`` would shape the real responses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class FakeRun:
    name: str
    state: str = "finished"
    total_steps: int = 10000
    step: int | None = None
    tags: list[str] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=lambda: {"lr": 3e-4, "batch_size": 256})
    curve: Callable[[str, int], float] = lambda key, s: 2.0 / (1 + s / 1000.0)

    def info(self) -> dict[str, Any]:
        return {"state": self.state, "step": self.step if self.step is not None else self.total_steps,
                "total_steps": self.total_steps, "tags": self.tags, "config": self.config, "updated_at": "2024-01-01T00:00:00Z"}

    def last_step(self) -> int:
        return self.step if self.step is not None else self.total_steps


class FakeTools:
    def __init__(self, runs: list[FakeRun]) -> None:
        self.runs = {r.name: r for r in runs}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, args: dict[str, Any]) -> tuple[Any, int]:
        self.calls.append((name, args))
        if name == "list_runs":
            rows = [{"name": r.name, "state": r.state, "tags": r.tags, "updated_at": "t"}
                    for r in self.runs.values() if args.get("tag") in (None, *r.tags)]
            return {"runs": rows[: args.get("limit", 50)]}, 200
        run = self.runs.get(args.get("run", ""))
        if run is None:
            return {"error": "not_found", "detail": f"no run {args.get('run')!r}"}, 404
        if name == "get_run":
            return run.info(), 200
        key = args["key"]
        if name == "get_metric":
            if args.get("step") is not None:
                s = min(int(args["step"]), run.last_step())
                return {"value": run.curve(key, s)}, 200
            steps = range(0, run.last_step() + 1, 50)
            vals = [(run.curve(key, s), s) for s in steps]
            agg = args.get("agg", "last")
            v, s = vals[-1] if agg == "last" else (min(vals) if agg == "min" else max(vals))
            return {"agg": agg, "step": s, "value": v}, 200
        if name == "get_history":
            every = args.get("every", 500)
            return {"every": every, "points": [[s, run.curve(key, s)] for s in range(0, run.last_step() + 1, every)]}, 200
        return {"error": "bad_arguments"}, 400
