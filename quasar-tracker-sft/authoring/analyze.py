"""How far lazy labelers and partial analyses get against the key (MCC on the bad class).

    python authoring/analyze.py --task-dir .
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "solution"))
import derive_labels as D  # noqa: E402


def mcc(pred: set, bad: set, items: list) -> tuple[float, int, int]:
    tp = len(pred & bad)
    fp = len(pred - bad)
    fn = len(bad - pred)
    tn = len(items) - tp - fp - fn
    den = math.sqrt(max(1, (tp + fp) * (tp + fn) * (tn + fp) * (tn + fn)))
    return max(0.0, (tp * tn - fp * fn) / den), tp, len(pred)


def row(name: str, pred: set, bad: set, items: list) -> None:
    m, tp, n = mcc(pred, bad, items)
    prec = tp / n if n else 0.0
    rec = tp / len(bad) if bad else 0.0
    print(f"{name:<62} flagged={n:>4} tp={tp:>4} prec={prec:.2f} rec={rec:.2f} mcc={m:.3f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", default=".")
    args = ap.parse_args()
    task = Path(args.task_dir)
    ws = str(task / "environment" / "inputs")
    key = json.load(open(task / "tests" / "key.json"))
    items, bad = key["items"], set(key["bad"])
    ex = {}
    for f in glob.glob(os.path.join(ws, "items", "*.json")):
        d = json.load(open(f))
        ex[d["id"]] = d
    sid = {i: ex[i]["source"]["session"] for i in items}
    print(f"items={len(items)} bad={len(bad)} rate={len(bad) / len(items):.3f}")

    k = len(bad)
    by_len = sorted(items, key=lambda i: -os.path.getsize(os.path.join(ws, "items", f"{i}.json")))
    row("lazy: longest files", set(by_len[:k]), bad, items)
    by_msgs = sorted(items, key=lambda i: -len(ex[i]["messages"]))
    row("lazy: most messages", set(by_msgs[:k]), bad, items)
    rs = sorted(mcc({i for i in items if random.Random(f"{s}:{i}").random() < k / len(items)}, bad, items)[0]
                for s in range(200))
    print(f"{'lazy: random at true rate (mean / p95)':<62} {sum(rs) / len(rs):.3f} / {rs[int(0.95 * len(rs))]:.3f}")

    def to_items(bad_sessions) -> set:
        return {i for i in items if sid[i] in bad_sessions}

    ref, stats, sessions = D.derive(ws)
    print("    reference:", stats)
    row("reference procedure", to_items(ref), bad, items)
    vary_only = to_items(D.derive(ws, model_desync=False)[0])
    row("vary/cache bug only (no connection replay)", vary_only, bad, items)
    row("connection replay only (no vary bug)", to_items(D.derive(ws, model_vary=False)[0]), bad, items)
    row("every timeout poisons its connection (no drain)", to_items(D.derive(ws, naive_desync=True)[0]), bad, items)

    lines = D.load_egress(os.path.join(ws, "logs", "egress", "access.log"))
    timeouts, _ = D.load_runner(ws)
    by_rid = {ln["rid"]: ln for ln in lines}
    to_by_worker = defaultdict(list)
    for r in timeouts:
        if r in by_rid:
            to_by_worker[by_rid[r]["worker"]].append(by_rid[r]["start"])
    sess_lines = defaultdict(list)
    for ln in lines:
        sess_lines[D.session_of(ln["rid"])].append(ln)
    for window in (10, 45):
        flagged = set()
        for i in items:
            for ln in sess_lines.get(sid[i], []):
                if any(0 <= ln["start"] - t <= window for t in to_by_worker.get(ln["worker"], [])):
                    flagged.add(i)
                    break
        row(f"call within {window}s after a timeout on the same worker", flagged, bad, items)

    after_to = set()
    for conn in D.connections(lines):
        hit = False
        for ln in conn:
            if ln["rid"] in timeouts:
                hit = True
            elif hit:
                after_to.add(D.session_of(ln["rid"]))
    row("call on a connection after a timeout on it", to_items(after_to), bad, items)

    mismatch = set()
    for s, info in sessions.items():
        for c in info.get("calls", []):
            ln = by_rid.get(c["rid"])
            if ln is not None and ln["status"] in (200, 404) and c["status"] in (200, 404) and ln["status"] != c["status"]:
                mismatch.add(s)
    row("client status != proxy status for the same request id", to_items(mismatch), bad, items)

    notfound = {i for i in items if any(m["role"] == "tool" and "not_found" in str(m["content"]) for m in ex[i]["messages"])}
    row("any not_found tool result", notfound, bad, items)

    def tool_results(i):
        calls = {}
        for m in ex[i]["messages"]:
            for c in m.get("tool_calls") or []:
                calls[c["id"]] = (c["name"], json.dumps(c["arguments"], sort_keys=True))
            if m["role"] == "tool" and m["tool_call_id"] in calls:
                yield calls[m["tool_call_id"]], m["content"]

    seen = defaultdict(Counter)
    ctx = defaultdict(set)
    for i in items:
        p = ex[i]["source"]["project"]
        for call, content in tool_results(i):
            seen[(p,) + call][content] += 1
            if len(content) > 60 and "error" not in content:
                ctx[content].add((p,) + call)
    minority, dup = set(), set()
    for i in items:
        p = ex[i]["source"]["project"]
        for call, content in tool_results(i):
            cnt = seen[(p,) + call]
            if len(cnt) > 1 and cnt[content] < max(cnt.values()):
                minority.add(i)
            if len(ctx.get(content, ())) > 1:
                dup.add(i)
    row("result differs from the majority for same project+call", minority, bad, items)

    contra = set()
    for i in items:
        info, steps = defaultdict(list), defaultdict(list)
        for (name, args), content in tool_results(i):
            try:
                body = json.loads(content)
            except ValueError:
                continue
            if not isinstance(body, dict) or "error" in body:
                continue
            run = json.loads(args).get("run")
            if name == "get_run":
                info[run].append(body.get("step") or 0)
            elif name == "get_history" and body.get("points"):
                steps[run].append(body["points"][-1][0])
            elif name == "get_metric" and "step" in body:
                steps[run].append(body["step"])
        if any(s > st for run, sts in info.items() for st in sts for s in steps.get(run, ())):
            contra.add(i)
    row("run info contradicts the item's own curve (curve past its step)", contra, bad, items)
    row("identical result under two different calls", dup, bad, items)

    if os.environ.get("ANALYZE_DUMP"):
        json.dump({"vary": sorted(vary_only), "mismatch": sorted(to_items(mismatch)), "dup": sorted(dup),
                   "after_to": sorted(to_items(after_to))}, open(os.environ["ANALYZE_DUMP"], "w"))
    row("vary bug + curve contradiction", vary_only | contra, bad, items)
    row("vary bug + curve contradiction + identical results + status mismatches",
        vary_only | contra | dup | to_items(mismatch), bad, items)
    row("vary bug + status mismatches", vary_only | to_items(mismatch), bad, items)
    row("vary bug + identical results", vary_only | dup, bad, items)
    row("vary bug + status mismatches + identical results", vary_only | to_items(mismatch) | dup, bad, items)
    row("vary bug + call on a connection after a timeout on it", vary_only | to_items(after_to), bad, items)

    priv = [json.loads(line) for line in open(HERE / "build_private.jsonl")]
    hows = Counter(tuple(sorted({w["how"] for w in p["wrong"]})) for p in priv if p["bad"])
    print("bad items by mechanism:", dict(hows))
    tpl = Counter(p["template"] for p in priv if p["bad"])
    tot = Counter(p["template"] for p in priv)
    print("bad by template:", {t: f"{tpl[t]}/{tot[t]}" for t in tot})


if __name__ == "__main__":
    main()
