"""Number handling shared by the teacher plans, the phrasing and the eval job.

Metric direction: losses and norms are better when lower; accuracies and
pass rates when higher.  Curves are lists of ``[step, value]`` pairs as the
history tool returns them (sorted by step, values may be ``None`` where the
tracker has a gap).
"""
from __future__ import annotations

import math
from typing import Sequence

Point = Sequence[float]


def lower_is_better(key: str) -> bool:
    return not (key.endswith("acc") or key.endswith("accuracy") or key.startswith("pass@"))


def best_agg(key: str) -> str:
    """The ``agg`` that asks the tracker for a run's best value of ``key``."""
    return "min" if lower_is_better(key) else "max"


def fmt_value(x: float | None) -> str:
    """Metric values: more digits for small numbers, thousands separators for big ones."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    if abs(x) >= 100:
        return f"{x:,.1f}"
    if abs(x) >= 1:
        return f"{x:.3f}"
    return f"{x:.4f}"


def fmt_steps(n: int | float | None) -> str:
    return "n/a" if n is None else f"{int(n):,}"


def clean_points(points: Sequence[Point]) -> list[tuple[int, float]]:
    """Drop gaps (``None`` values) and anything that is not a finite number."""
    out = []
    for p in points:
        step, value = p[0], p[1]
        if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        out.append((int(step), float(value)))
    return out


def best_point(points: Sequence[Point], lower_better: bool) -> tuple[int, float]:
    pts = clean_points(points)
    if not pts:
        raise ValueError("no values")
    return min(pts, key=lambda p: p[1]) if lower_better else max(pts, key=lambda p: p[1])


def first_within(points: Sequence[Point], target: float, tol: float) -> tuple[int, float] | None:
    """First point whose value is within ``tol`` of ``target``."""
    for step, value in clean_points(points):
        if abs(value - target) <= tol:
            return step, value
    return None


def plateau_step(points: Sequence[Point], lower_better: bool, frac: float = 0.02) -> int:
    """First step after which the curve stays within ``frac`` of its total improvement of its best.

    "Total improvement" is the distance from the first value to the best one;
    a flat curve plateaus at its first point.
    """
    pts = clean_points(points)
    if not pts:
        raise ValueError("no values")
    vals = [v for _, v in pts]
    best = min(vals) if lower_better else max(vals)
    total = abs(vals[0] - best) or 1e-9
    for i, (step, v) in enumerate(pts):
        rest_best = min(vals[i:]) if lower_better else max(vals[i:])
        if abs(v - rest_best) <= frac * total:
            return step
    return pts[-1][0]


def ema(values: Sequence[float], span: int) -> list[float]:
    """Exponential moving average with the usual ``alpha = 2 / (span + 1)``."""
    if span <= 1 or not values:
        return list(values)
    alpha = 2.0 / (span + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(alpha * float(v) + (1.0 - alpha) * out[-1])
    return out


def is_better(a: float, b: float, lower_better: bool) -> bool:
    return a < b if lower_better else a > b


def rel_change(new: float, old: float) -> float:
    if old == 0:
        return math.inf if new != 0 else 0.0
    return (new - old) / abs(old)


def history_every(total_steps: int) -> int:
    """Sampling interval the plans ask the history tool for, by run length."""
    if total_steps <= 10000:
        return 250
    if total_steps <= 30000:
        return 500
    return 1000
