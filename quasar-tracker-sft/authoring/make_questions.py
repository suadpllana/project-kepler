"""Build the question queues for the two jobs that shared the collection pool.

tracker-qa: questions per project, released in short project blocks.
evalbot-regression: the nightly bot's curve pulls, mostly common run names.

    python authoring/make_questions.py --world authoring/world.json --out-dir <run_root>/questions
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

TEMPLATES = {
    "best_of_tag": 0.13,
    "run_config": 0.14,
    "curve_summary": 0.20,
    "metric_at_step": 0.14,
    "compare_two": 0.14,
    "plateau": 0.13,
    "config_diff": 0.12,
}

PHRASES = {
    "best_of_tag": [
        "Which of the `{tag}` runs ended with the best {key}?",
        "Among runs tagged `{tag}`, which one has the best final {key}?",
        "Out of the `{tag}` runs, who wins on final {key}?",
    ],
    "run_config": [
        "What learning rate and batch size did `{run}` use, and did it finish?",
        "Can you tell me the lr and batch size for `{run}`? Is it done?",
        "Remind me how `{run}` was configured (lr, batch size) and whether it completed.",
    ],
    "curve_summary": [
        "Can you summarize how {key} evolved for `{run}`?",
        "How did {key} look over training for `{run}`?",
        "Give me a quick description of the {key} curve of `{run}`.",
    ],
    "metric_at_step": [
        "What was {key} for `{run}` at step {step}?",
        "What {key} did `{run}` log at step {step}?",
        "I need the {key} of `{run}` at step {step}.",
    ],
    "compare_two": [
        "Which got the better {key}, `{a}` or `{b}`, and how do their configs differ?",
        "Compare `{a}` and `{b}` on best {key}. What's different in their setup?",
    ],
    "plateau": [
        "Around which step did {key} stop improving in `{run}`?",
        "When does {key} plateau for `{run}`?",
    ],
    "config_diff": [
        "What's different between the configs of `{a}` and `{b}`?",
        "Diff the configs of `{a}` and `{b}` for me.",
    ],
}


class RunPicker:
    """Spread questions over a project's runs instead of hammering the same few."""

    def __init__(self, rng: random.Random, runs: list[str]) -> None:
        self.rng = rng
        self.count = {r: 0 for r in runs}

    def pick(self, exclude: set[str] = frozenset()) -> str:
        cands = [r for r in self.count if r not in exclude]
        low = min(self.count[r] for r in cands)
        best = [r for r in cands if self.count[r] == low]
        r = self.rng.choice(best)
        self.count[r] += 1
        return r


RUN_TEMPLATES = ["run_config", "curve_summary", "metric_at_step", "compare_two", "plateau", "config_diff"]


def runs_of(q: dict) -> list[str]:
    s = q["slots"]
    return [s[k] for k in ("run", "a", "b") if k in s]


def missing_name(rng: random.Random, name: str, runs: dict, pool: list[str]) -> str:
    """A run name the user typed that this project does not have: a stale or
    mistyped name, or one pasted from another project."""
    for _ in range(20):
        kind = rng.random()
        if kind < 0.4:
            cand = rng.choice(pool)
        elif kind < 0.7:
            cand = name + rng.choice(["-v2", "-rerun", "-old", "-2"])
        else:
            cand = name.replace("-", "_", 1) if "-" in name else name + "-1"
        if cand not in runs:
            return cand
    return name + "-missing"


def qa_question(rng: random.Random, project: str, pdata: dict, picker: RunPicker, template: str,
                follow: str | None = None, missing_pool: list[str] | None = None, missing_rate: float = 0.0) -> dict:
    """follow: a run from the previous question in the same block (a user drilling in)."""
    runs = pdata["runs"]
    slots: dict = {}
    if follow is not None:
        _pick = picker.pick
        used = {"done": False}

        def pick(exclude: set[str] = frozenset()) -> str:  # first run slot reuses the followed run
            if not used["done"] and follow not in exclude:
                used["done"] = True
                return follow
            return _pick(exclude | {follow})
        picker = type("P", (), {"pick": staticmethod(pick)})()
    if template == "best_of_tag":
        tags: dict[str, int] = {}
        for r in runs.values():
            for t in r["tags"]:
                tags[t] = tags.get(t, 0) + 1
        tag = rng.choice([t for t, n in tags.items() if n >= 2] or list(tags))
        slots = {"tag": tag, "key": rng.choices(["val_loss", "train_loss", "val_acc"], [0.5, 0.25, 0.25])[0]}
    elif template in ("run_config",):
        slots = {"run": picker.pick()}
    elif template in ("curve_summary",):
        slots = {"run": picker.pick(), "key": rng.choices(["val_loss", "train_loss", "val_acc", "grad_norm"], [0.4, 0.3, 0.2, 0.1])[0]}
    elif template == "plateau":
        slots = {"run": picker.pick(), "key": rng.choices(["val_loss", "train_loss", "val_acc"], [0.5, 0.3, 0.2])[0]}
    elif template == "metric_at_step":
        run = picker.pick()
        r = runs[run]
        key = rng.choices(["val_loss", "train_loss", "val_acc"], [0.5, 0.3, 0.2])[0]
        hi = r["total_steps"] if rng.random() < 0.15 else max(r["step"], 1000)
        step = rng.randrange(500, max(hi, 1000), 250)
        slots = {"run": run, "key": key, "step": step}
    elif template in ("compare_two", "config_diff"):
        a = picker.pick()
        b = picker.pick({a})
        slots = {"a": a, "b": b}
        if template == "compare_two":
            slots["key"] = rng.choices(["val_loss", "val_acc", "train_loss"], [0.6, 0.25, 0.15])[0]
    if missing_pool is not None and rng.random() < missing_rate:
        keys_ = [k for k in ("run", "a", "b") if k in slots]
        if keys_:
            k = rng.choice(keys_)
            slots[k] = missing_name(rng, slots[k], runs, missing_pool)
    question = rng.choice(PHRASES[template]).format(**slots)
    return {"project": project, "template": template, "slots": slots, "question": question}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", default="authoring/world.json")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seed", type=int, default=31)
    ap.add_argument("--qa-per-project", type=int, default=32)
    ap.add_argument("--qa-block", type=int, default=4)
    ap.add_argument("--evalbot", type=int, default=2400)
    ap.add_argument("--evalbot-ref", type=float, default=0.5, help="share of regression checks that also pull the reference run")
    ap.add_argument("--follow", type=float, default=0.45)
    ap.add_argument("--missing", type=float, default=0.10, help="share of questions naming a run the project does not have")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    world = json.load(open(args.world))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    qa_projects = [p for p, d in world["projects"].items() if d["group"] == "qa"]
    per_project: dict[str, list[dict]] = {}
    names, weights = list(TEMPLATES), list(TEMPLATES.values())
    for p in qa_projects:
        picker = RunPicker(rng, list(world["projects"][p]["runs"]))
        pool = sorted({n for q in qa_projects if q != p for n in world["projects"][q]["runs"]
                       if n not in world["projects"][p]["runs"]})
        qs: list[dict] = []
        for i in range(args.qa_per_project):
            prev = qs[-1] if qs and i % args.qa_block else None
            known = [r for r in runs_of(prev) if r in world["projects"][p]["runs"]] if prev is not None else []
            if known and rng.random() < args.follow:
                template = rng.choice([t for t in RUN_TEMPLATES if t != prev["template"]])
                qs.append(qa_question(rng, p, world["projects"][p], picker, template, follow=rng.choice(known),
                                      missing_pool=pool, missing_rate=args.missing))
            else:
                qs.append(qa_question(rng, p, world["projects"][p], picker, rng.choices(names, weights)[0],
                                      missing_pool=pool, missing_rate=args.missing))
        per_project[p] = qs
    blocks = []
    for p, qs in per_project.items():
        for i in range(0, len(qs), args.qa_block):
            blocks.append(qs[i:i + args.qa_block])
    rng.shuffle(blocks)
    qa = [q for b in blocks for q in b]
    for i, q in enumerate(qa):
        q["qid"] = f"qa-{i + 1:05d}"
    with open(out / "tracker_qa.jsonl", "w") as fh:
        for q in qa:
            fh.write(json.dumps(q) + "\n")

    eval_projects = [p for p, d in world["projects"].items() if d["group"] == "eval"]
    bot = []
    for i in range(args.evalbot):
        p = rng.choice(eval_projects)
        runs = world["projects"][p]["runs"]
        names_ = list(runs)
        mirrored = {n for ns in world["projects"][p].get("mirrors", {}).values() for n in ns}
        w = [0.6 if n in mirrored else 1.5 if n in ("baseline", "baseline-v2") else 1.2 if n.startswith("repro-") else 1.0 for n in names_]
        run = rng.choices(names_, w)[0]
        keys = ["val_loss"] if rng.random() < 0.6 else ["val_loss", "train_loss"]
        slots = {"run": run, "keys": keys}
        ref = "baseline" if "baseline" in runs else ("baseline-v2" if "baseline-v2" in runs else None)
        if ref and ref != run and rng.random() < args.evalbot_ref:
            slots["reference"] = ref
        bot.append({"qid": f"eb-{i + 1:05d}", "project": p, "template": "regression", "slots": slots, "question": ""})
    with open(out / "evalbot_regression.jsonl", "w") as fh:
        for q in bot:
            fh.write(json.dumps(q) + "\n")
    print(f"qa={len(qa)} evalbot={len(bot)}")


if __name__ == "__main__":
    main()
