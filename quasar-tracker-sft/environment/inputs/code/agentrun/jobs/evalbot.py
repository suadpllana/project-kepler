"""evalbot-regression: the nightly release-gate bot.

For each candidate run it pulls the run's state and its validation curves at
fine resolution, pulls the same curves for the project's reference run, and
decides whether the candidate regressed: final value worse than the
reference by more than the gate's tolerance, or a curve that stopped
improving early.  The verdict is kept in the session record and logged;
nothing from this job is exported as training data.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..teacher.numeric import ema, lower_is_better
from .base import CallFn, JobKind

DEFAULT_GATE = {"tolerance": 0.02, "smooth": 5, "min_points": 8, "every": 50, "stall_frac": 0.35}


def final_value(points: list[list[float]], smooth: int) -> float | None:
    vals = [v for _, v in points if v is not None and not math.isnan(v)]
    if not vals:
        return None
    return ema(vals, smooth)[-1]


def stall_step(points: list[list[float]], key: str, smooth: int, frac: float = 0.02) -> int | None:
    """First step after which the smoothed curve never improves by more than ``frac`` of its range."""
    if len(points) < 3:
        return None
    steps = [s for s, _ in points]
    vals = ema([v for _, v in points], smooth)
    sign = 1.0 if lower_is_better(key) else -1.0
    best_after = [0.0] * len(vals)
    best = math.inf
    for i in range(len(vals) - 1, -1, -1):
        best = min(best, sign * vals[i])
        best_after[i] = best
    span = (max(vals) - min(vals)) or 1.0
    for i in range(len(vals)):
        if sign * vals[i] - best_after[i] <= frac * span:
            return int(steps[i])
    return int(steps[-1])


@dataclass
class Verdict:
    run: str
    reference: str | None
    status: str = "pass"
    reasons: list[str] = field(default_factory=list)
    metrics: dict[str, dict[str, Any]] = field(default_factory=dict)

    def fail(self, reason: str) -> None:
        self.status = "fail"
        self.reasons.append(reason)

    def as_dict(self) -> dict[str, Any]:
        return {"run": self.run, "reference": self.reference, "status": self.status,
                "reasons": self.reasons, "metrics": self.metrics}


class RegressionChecker:
    version = "regress-v2"

    def __init__(self, spec: dict[str, Any], call: CallFn, gate: dict[str, Any] | None = None) -> None:
        self.spec = spec
        self.slots = spec["slots"]
        self._call = call
        self.gate = {**DEFAULT_GATE, **(gate or {})}
        self.verdict: Verdict | None = None

    async def _curve(self, run: str, key: str) -> list[list[float]] | None:
        res, status = await self._call("get_history", {"run": run, "key": key, "every": int(self.gate["every"])})
        if status != 200:
            return None
        return res.get("points") or None

    async def run(self) -> None:
        run = self.slots["run"]
        ref = self.slots.get("reference")
        keys = self.slots.get("keys", ["val_loss"])
        v = Verdict(run=run, reference=ref)
        self.verdict = v
        info, status = await self._call("get_run", {"run": run})
        if status != 200:
            v.status = "skipped"
            v.reasons.append(f"run lookup failed ({status})")
            return
        if info.get("state") == "crashed":
            v.fail("run crashed")
            return
        smooth = int(self.gate["smooth"])
        for key in keys:
            cand = await self._curve(run, key)
            if not cand or len(cand) < int(self.gate["min_points"]):
                v.metrics[key] = {"status": "insufficient_data", "points": len(cand or [])}
                continue
            entry: dict[str, Any] = {"points": len(cand), "final": final_value(cand, smooth),
                                     "stall_step": stall_step(cand, key, smooth)}
            total = info.get("total_steps") or cand[-1][0]
            if entry["stall_step"] is not None and info.get("state") == "finished":
                if entry["stall_step"] < float(self.gate["stall_frac"]) * total:
                    v.fail(f"{key} stopped improving at step {entry['stall_step']} of {total}")
            if ref and ref != run:
                base = await self._curve(ref, key)
                if base:
                    entry["reference_final"] = final_value(base, smooth)
                    a, b = entry["final"], entry["reference_final"]
                    if a is not None and b is not None and b != 0:
                        rel = (a - b) / abs(b)
                        if not lower_is_better(key):
                            rel = -rel
                        entry["rel_vs_reference"] = round(rel, 4)
                        if rel > float(self.gate["tolerance"]):
                            v.fail(f"{key} {rel:+.1%} vs {ref}")
            v.metrics[key] = entry
        best, st = await self._call("get_metric", {"run": run, "key": keys[0], "agg": "min" if lower_is_better(keys[0]) else "max"})
        if st == 200:
            v.metrics.setdefault(keys[0], {})["best"] = best.get("value")


class RegressionKind(JobKind):
    name = "regression"

    def make_plan(self, spec: dict[str, Any], call: CallFn, job: Any) -> RegressionChecker:
        return RegressionChecker(spec, call, getattr(job, "gate", None))

    def summarize(self, spec: dict[str, Any], plan: Any, transcript: Any) -> dict[str, Any] | None:
        verdict = getattr(plan, "verdict", None)
        return verdict.as_dict() if verdict is not None else None

    def validate_spec(self, spec: dict[str, Any]) -> list[str]:
        problems = super().validate_spec(spec)
        if "run" not in spec.get("slots", {}):
            problems.append("regression spec without a run")
        return problems
