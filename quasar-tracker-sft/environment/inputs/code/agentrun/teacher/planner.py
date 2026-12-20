"""Programmatic teacher for tracker QA.

Each question template has a fixed plan: which tools to call, in what order,
and how to turn the results into an answer.  The plans are written to look
like what we want the student to learn (check the run before reading its
curves, compare like with like, say when a run is still going).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import phrasing

CallFn = Callable[[str, dict[str, Any]], Awaitable[tuple[Any, int]]]


@dataclass
class Transcript:
    messages: list[dict[str, Any]] = field(default_factory=list)
    n_calls: int = 0

    def say(self, text: str, calls: list[tuple[str, dict[str, Any]]] | None = None) -> list[str]:
        msg: dict[str, Any] = {"role": "assistant", "content": text}
        ids: list[str] = []
        if calls:
            msg["tool_calls"] = []
            for name, args in calls:
                self.n_calls += 1
                cid = f"call_{self.n_calls}"
                ids.append(cid)
                msg["tool_calls"].append({"id": cid, "name": name, "arguments": args})
        self.messages.append(msg)
        return ids

    def result(self, call_id: str, name: str, content: Any) -> None:
        self.messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": content})


class Planner:
    version = "planner-v3"

    def __init__(self, spec: dict[str, Any], call: CallFn, verify_rate: float = 0.35) -> None:
        self.spec = spec
        self.slots = spec["slots"]
        self._call = call
        self.rng = random.Random(spec["qid"])
        self.verify_rate = verify_rate
        self.t = Transcript()

    async def tool(self, name: str, args: dict[str, Any], text: str = "") -> tuple[Any, int]:
        (cid,) = self.t.say(text, [(name, args)])
        result, status = await self._call(name, args)
        self.t.result(cid, name, result)
        return result, status

    async def tools(self, calls: list[tuple[str, dict[str, Any]]], text: str = "") -> list[tuple[Any, int]]:
        ids = self.t.say(text, calls)
        out = []
        for cid, (name, args) in zip(ids, calls):
            result, status = await self._call(name, args)
            self.t.result(cid, name, result)
            out.append((result, status))
        return out

    def answer(self, text: str) -> None:
        self.t.say(text)

    async def maybe_verify(self, run: str, info: dict[str, Any] | None) -> dict[str, Any] | None:
        if self.rng.random() >= self.verify_rate:
            return info
        res, status = await self.tool("get_run", {"run": run}, phrasing.verify_line(self.rng, run))
        return res if status == 200 else info

    # -- plans ---------------------------------------------------------------

    async def run(self) -> Transcript:
        plan = getattr(self, f"plan_{self.spec['template']}")
        await plan()
        return self.t

    async def plan_best_of_tag(self) -> None:
        tag, key = self.slots["tag"], self.slots["key"]
        listing, status = await self.tool("list_runs", {"tag": tag, "limit": 50}, phrasing.list_line(self.rng, tag))
        runs = [r for r in (listing.get("runs", []) if status == 200 else []) if r.get("state") != "crashed"]
        if not runs:
            self.answer(phrasing.no_runs(self.rng, tag))
            return
        runs = runs[:6]
        results = await self.tools(
            [("get_metric", {"run": r["name"], "key": key, "agg": "last"}) for r in runs],
            phrasing.fanout_line(self.rng, key, len(runs)),
        )
        ranked = []
        for r, (res, st) in zip(runs, results):
            if st == 200 and res.get("value") is not None:
                ranked.append((res["value"], r["name"], r.get("state")))
        if not ranked:
            self.answer(phrasing.no_values(self.rng, key))
            return
        ranked.sort()
        best = ranked[0]
        self.answer(phrasing.best_of_tag(self.rng, tag, key, best, ranked))

    async def plan_run_config(self) -> None:
        run = self.slots["run"]
        info, status = await self.tool("get_run", {"run": run}, phrasing.lookup_line(self.rng, run))
        if status != 200:
            self.answer(phrasing.missing_run(self.rng, run))
            return
        info = await self.maybe_verify(run, info)
        self.answer(phrasing.run_config(self.rng, run, info))

    async def plan_curve_summary(self) -> None:
        run, key = self.slots["run"], self.slots["key"]
        info, status = await self.tool("get_run", {"run": run}, phrasing.check_first_line(self.rng, run))
        if status != 200:
            self.answer(phrasing.missing_run(self.rng, run))
            return
        every = _every_for(info.get("total_steps") or 0)
        hist, hs = await self.tool("get_history", {"run": run, "key": key, "every": every}, phrasing.history_line(self.rng, key))
        if hs != 200 or not hist.get("points"):
            self.answer(phrasing.no_values(self.rng, key))
            return
        info = await self.maybe_verify(run, info)
        self.answer(phrasing.curve_summary(self.rng, run, key, info, hist["points"]))

    async def plan_metric_at_step(self) -> None:
        run, key, step = self.slots["run"], self.slots["key"], int(self.slots["step"])
        info, status = await self.tool("get_run", {"run": run}, phrasing.check_first_line(self.rng, run))
        if status != 200:
            self.answer(phrasing.missing_run(self.rng, run))
            return
        progress = info.get("step") or 0
        if step > progress:
            self.answer(phrasing.step_not_reached(self.rng, run, step, progress, info.get("state")))
            return
        res, st = await self.tool("get_metric", {"run": run, "key": key, "step": step}, phrasing.point_line(self.rng, key, step))
        if st != 200 or res.get("value") is None:
            self.answer(phrasing.no_values(self.rng, key))
            return
        info = await self.maybe_verify(run, info)
        self.answer(phrasing.metric_at_step(self.rng, run, key, res))

    async def plan_compare_two(self) -> None:
        a, b, key = self.slots["a"], self.slots["b"], self.slots["key"]
        (ia, sa), (ib, sb) = await self.tools([("get_run", {"run": a}), ("get_run", {"run": b})], phrasing.pair_line(self.rng, a, b))
        if sa != 200 or sb != 200:
            self.answer(phrasing.missing_run(self.rng, a if sa != 200 else b))
            return
        agg = "max" if key.endswith("acc") else "min"
        (ma, xa), (mb, xb) = await self.tools(
            [("get_metric", {"run": a, "key": key, "agg": agg}), ("get_metric", {"run": b, "key": key, "agg": agg})],
            phrasing.best_pair_line(self.rng, key),
        )
        if xa != 200 or xb != 200:
            self.answer(phrasing.no_values(self.rng, key))
            return
        self.answer(phrasing.compare_two(self.rng, a, b, key, agg, ia, ib, ma, mb))

    async def plan_plateau(self) -> None:
        run, key = self.slots["run"], self.slots["key"]
        info, status = await self.tool("get_run", {"run": run}, phrasing.check_first_line(self.rng, run))
        if status != 200:
            self.answer(phrasing.missing_run(self.rng, run))
            return
        every = 250 if (info.get("total_steps") or 0) <= 20000 else 500
        hist, hs = await self.tool("get_history", {"run": run, "key": key, "every": every}, phrasing.history_line(self.rng, key))
        if hs != 200 or not hist.get("points"):
            self.answer(phrasing.no_values(self.rng, key))
            return
        points = hist["points"]
        if self.rng.random() < 0.3 and len(points) < 40 and every > 250:
            finer, fs = await self.tool("get_history", {"run": run, "key": key, "every": every // 2}, phrasing.finer_line(self.rng))
            if fs == 200 and finer.get("points"):
                points = finer["points"]
        self.answer(phrasing.plateau(self.rng, run, key, points))

    async def plan_config_diff(self) -> None:
        a, b = self.slots["a"], self.slots["b"]
        (ia, sa), (ib, sb) = await self.tools([("get_run", {"run": a}), ("get_run", {"run": b})], phrasing.pair_line(self.rng, a, b))
        if sa != 200 or sb != 200:
            self.answer(phrasing.missing_run(self.rng, a if sa != 200 else b))
            return
        ia = await self.maybe_verify(a, ia)
        self.answer(phrasing.config_diff(self.rng, a, b, ia, ib))


def _every_for(total_steps: int) -> int:
    if total_steps <= 10000:
        return 250
    if total_steps <= 30000:
        return 500
    return 1000


class RegressionChecker:
    """Plan used by the nightly eval bot: pull the curves it compares against the release gate."""

    version = "regress-v1"

    def __init__(self, spec: dict[str, Any], call: CallFn) -> None:
        self.spec = spec
        self._call = call
        self.t = Transcript()

    async def run(self) -> Transcript:
        run = self.spec["slots"]["run"]
        info, status = await self._call("get_run", {"run": run})
        if status != 200:
            return self.t
        for key in self.spec["slots"].get("keys", ["val_loss"]):
            await self._call("get_history", {"run": run, "key": key, "every": 500})
        await self._call("get_metric", {"run": run, "key": "val_loss", "agg": "min"})
        return self.t


PLANS = {"tracker_qa": Planner, "regression": RegressionChecker}
