from __future__ import annotations

import random
from typing import Any


def _f(x: float | None) -> str:
    if x is None:
        return "n/a"
    if abs(x) >= 100:
        return f"{x:,.1f}"
    if abs(x) >= 1:
        return f"{x:.3f}"
    return f"{x:.4f}"


def _steps(n: int | None) -> str:
    return "n/a" if n is None else f"{int(n):,}"


def _pick(rng: random.Random, options: list[str]) -> str:
    return options[rng.randrange(len(options))]


def lookup_line(rng, run):
    return _pick(rng, [f"Let me pull up `{run}`.", f"I'll look up the run `{run}`.", ""])


def check_first_line(rng, run):
    return _pick(rng, [
        f"First I'll check that `{run}` exists and how far it got.",
        f"Let me check the state of `{run}` before reading its metrics.",
        f"Checking `{run}` first.",
        "",
    ])


def verify_line(rng, run):
    return _pick(rng, [
        f"Before answering, let me re-check the state of `{run}`.",
        f"Quick re-check of `{run}` so the state I report is current.",
        f"Confirming `{run}`'s status again.",
    ])


def history_line(rng, key):
    return _pick(rng, [f"Now the {key} curve.", f"Fetching the logged {key} series.", f"Let me get the {key} history.", ""])


def finer_line(rng):
    return _pick(rng, ["The plateau is between two samples; fetching a finer series.", "Let me look at a finer sampling around there."])


def point_line(rng, key, step):
    return _pick(rng, [f"Reading {key} at step {_steps(step)}.", f"Now the {key} value at step {_steps(step)}.", ""])


def list_line(rng, tag):
    return _pick(rng, [f"Listing runs tagged `{tag}`.", f"Let me find the runs with tag `{tag}`.", ""])


def fanout_line(rng, key, n):
    return _pick(rng, [f"Getting the final {key} for each of the {n} runs.", f"Fetching last {key} for all {n}.", ""])


def pair_line(rng, a, b):
    return _pick(rng, [f"Let me look at both runs, `{a}` and `{b}`.", f"Pulling `{a}` and `{b}`.", ""])


def best_pair_line(rng, key):
    return _pick(rng, [f"Now the best {key} each run reached.", f"And their best {key}.", ""])


def missing_run(rng, run):
    return _pick(rng, [
        f"I couldn't find a run named `{run}` in this project. Could you double-check the name?",
        f"There's no run called `{run}` here, so I can't answer that. Maybe it was renamed or lives in another project?",
    ])


def no_runs(rng, tag):
    return f"No usable runs carry the tag `{tag}` in this project (crashed runs excluded)."


def no_values(rng, key):
    return f"The tracker returned no logged values for {key}, so I can't answer from the data."


def step_not_reached(rng, run, step, progress, state):
    st = f"It is {state}" if state else "It"
    return f"`{run}` hasn't logged step {_steps(step)}: the latest step is {_steps(progress)}. {st} so there's no value there yet."


def best_of_tag(rng, tag, key, best, ranked):
    value, name, state = best
    others = ", ".join(f"`{n}` {_f(v)}" for v, n, _ in ranked[1:4])
    note = " (still running, so this may change)" if state == "running" else ""
    tail = f" Next: {others}." if others else ""
    return _pick(rng, [
        f"Among runs tagged `{tag}`, `{name}` has the best final {key}: {_f(value)}{note}.{tail}",
        f"`{name}` comes out on top for final {key} among the `{tag}` runs, at {_f(value)}{note}.{tail}",
    ])


def _cfg(info: dict[str, Any], *keys: str) -> Any:
    cfg = info.get("config") or {}
    for k in keys:
        if k in cfg:
            return cfg[k]
    return None


def run_config(rng, run, info):
    lr = _cfg(info, "lr", "learning_rate", "optimizer.lr")
    bs = _cfg(info, "batch_size", "global_batch_size", "train.batch_size")
    state = info.get("state")
    step, total = info.get("step"), info.get("total_steps")
    if state == "running":
        prog = f"It's still running, at step {_steps(step)} of {_steps(total)}."
    elif state == "crashed":
        prog = f"It crashed at step {_steps(step)} of {_steps(total)}."
    else:
        prog = f"It finished all {_steps(total)} steps."
    return _pick(rng, [
        f"`{run}` used a learning rate of {lr} with batch size {bs}. {prog}",
        f"Learning rate {lr}, batch size {bs}. {prog}",
    ])


def curve_summary(rng, run, key, info, points):
    first = points[0]
    last = points[-1]
    lower_better = not key.endswith("acc")
    best = min(points, key=lambda p: p[1]) if lower_better else max(points, key=lambda p: p[1])
    span = abs(first[1] - best[1]) or 1e-9
    reach = next((p for p in points if abs(p[1] - best[1]) <= 0.1 * span), best)
    word = "minimum" if lower_better else "maximum"
    state = info.get("state")
    tail = " The run is still going, so the end of the curve isn't final." if state == "running" else ""
    return (
        f"{key} for `{run}` starts at {_f(first[1])} (step {_steps(first[0])}) and reaches its {word} of "
        f"{_f(best[1])} at step {_steps(best[0])}; the last logged value is {_f(last[1])} at step {_steps(last[0])}. "
        f"Most of the change happens by step {_steps(reach[0])}.{tail}"
    )


def metric_at_step(rng, run, key, res):
    return _pick(rng, [
        f"At step {_steps(res.get('step'))}, `{run}` logged {key} = {_f(res.get('value'))}.",
        f"{key} for `{run}` at step {_steps(res.get('step'))} was {_f(res.get('value'))}.",
    ])


def compare_two(rng, a, b, key, agg, ia, ib, ma, mb):
    va, vb = ma.get("value"), mb.get("value")
    if va is None or vb is None:
        return no_values(rng, key)
    better_a = va > vb if agg == "max" else va < vb
    win, lose = (a, b) if better_a else (b, a)
    diffs = []
    for k in ("lr", "batch_size", "weight_decay", "warmup_steps", "seed"):
        x, y = _cfg(ia, k), _cfg(ib, k)
        if x != y:
            diffs.append(f"{k} {x} vs {y}")
    d = "; ".join(diffs) if diffs else "no difference in lr, batch size, weight decay, warmup or seed"
    return (
        f"`{win}` reached the better {key} ({_f(va if better_a else vb)} vs {_f(vb if better_a else va)} for `{lose}`). "
        f"Config differences (`{a}` vs `{b}`): {d}."
    )


def plateau(rng, run, key, points):
    lower_better = not key.endswith("acc")
    vals = [v for _, v in points]
    best = min(vals) if lower_better else max(vals)
    start = vals[0]
    total = abs(start - best) or 1e-9
    plateau_step = points[-1][0]
    for i, (step, v) in enumerate(points):
        rest_best = min(vals[i:]) if lower_better else max(vals[i:])
        if abs(v - rest_best) <= 0.02 * total:
            plateau_step = step
            break
    return _pick(rng, [
        f"{key} for `{run}` stops improving meaningfully around step {_steps(plateau_step)}: after that it stays within 2% of the total improvement of its best value ({_f(best)}).",
        f"The {key} curve for `{run}` flattens out at about step {_steps(plateau_step)} (best {_f(best)}).",
    ])


def config_diff(rng, a, b, ia, ib):
    ca, cb = ia.get("config") or {}, ib.get("config") or {}
    keys = sorted(set(ca) | set(cb))
    diffs = [f"`{k}`: {ca.get(k)} -> {cb.get(k)}" for k in keys if ca.get(k) != cb.get(k)]
    if not diffs:
        return f"`{a}` and `{b}` have identical configs."
    shown = diffs[:8]
    more = f" (and {len(diffs) - 8} more)" if len(diffs) > 8 else ""
    return f"Going from `{a}` to `{b}`, {len(diffs)} config values change: " + "; ".join(shown) + more + "."
