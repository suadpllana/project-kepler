"""How far simple labelling rules get against the key (Matthews correlation on the bad class).

    python authoring/analyze.py --task-dir . --run-root <run>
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


def mcc(pred: set[str], bad: set[str], items: list[str]) -> float:
    tp = len(pred & bad)
    fp = len(pred - bad)
    fn = len(bad - pred)
    tn = len(items) - tp - fp - fn
    den = math.sqrt(max(1, (tp + fp) * (tp + fn) * (tn + fp) * (tn + fn)))
    return max(0.0, (tp * tn - fp * fn) / den)


def report(name: str, pred: set[str], bad: set[str], items: list[str]) -> None:
    tp = len(pred & bad)
    print(f"{name:58s} flagged={len(pred):4d} tp={tp:3d} prec={tp / max(1, len(pred)):.2f} rec={tp / max(1, len(bad)):.2f} mcc={mcc(pred, bad, items):.3f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", default=str(HERE.parent))
    ap.add_argument("--run-root", required=True)
    args = ap.parse_args()
    task = Path(args.task_dir)
    ws = str(task / "environment" / "inputs")
    key = json.load(open(task / "tests" / "key.json"))
    items, bad = key["items"], set(key["bad"])
    print(f"items={len(items)} bad={len(bad)} rate={len(bad) / len(items):.3f}")

    docs = {}
    sizes = {}
    for f in glob.glob(os.path.join(ws, "items", "*.json")):
        d = json.load(open(f))
        docs[d["id"]] = d
        sizes[d["id"]] = os.path.getsize(f)
    sess2id = {d["source"]["session"]: i for i, d in docs.items()}

    # lazy controls
    rng = random.Random(0)
    k = len(bad)
    report("lazy: longest files", set(sorted(items, key=lambda i: -sizes[i])[:k]), bad, items)
    report("lazy: most messages", set(sorted(items, key=lambda i: -len(docs[i]["messages"]))[:k]), bad, items)
    rs = [mcc(set(rng.sample(items, k)), bad, items) for _ in range(200)]
    print(f"{'lazy: random at true rate (mean / p95)':58s} {sum(rs) / len(rs):.3f} / {sorted(rs)[190]:.3f}")

    def as_items(sessions) -> set[str]:
        return {sess2id[x] for x in sessions if x in sess2id}

    full, stats, calls = D.bad_sessions_from(ws)
    print("    reference:", stats)
    report("reference procedure (both mechanisms)", as_items(full), bad, items)
    cache_only, _, _ = D.bad_sessions_from(ws, header_swaps=False)
    report("cache replays only (header never swapped)", as_items(cache_only), bad, items)
    header_only, _, _ = D.bad_sessions_from(ws, cache_replays=False)
    report("header swaps only (no cache replays)", as_items(header_only), bad, items)

    retries = defaultdict(list)
    for f in sorted(glob.glob(os.path.join(ws, "logs", "runner", "worker-*.jsonl"))):
        for line in open(f):
            e = json.loads(line)
            if e.get("ev") == "http_retry":
                retries[(e["session"], e["seq"])].append((D.ts(e["ts"]), float(e["wait_s"]), e["worker"]))
    starts = defaultdict(list)
    for c in calls:
        starts[c["worker"]].append((c["t0"], c["project"], c["session"]))
    any_retry, other_call, other_proj = set(), set(), set()
    for c in calls:
        for rts, wait, w in retries.get((c["session"], c["seq"]), []):
            any_retry.add(c["session"])
            during = [(t, p, x) for t, p, x in starts[w] if rts <= t <= rts + wait and x != c["session"]]
            if during:
                other_call.add(c["session"])
            if any(p != c["project"] for _, p, _ in during):
                other_proj.add(c["session"])
    report("any retried call in session", as_items(any_retry), bad, items)
    report("retry with another session's call started during backoff", as_items(other_call), bad, items)
    report("retry with another project's call started during backoff", as_items(other_proj), bad, items)
    report("retry-with-other-project OR cache replay", as_items(other_proj | set(cache_only)), bad, items)
    notfound = {i for i, d in docs.items() if any(m["role"] == "tool" and "not_found" in str(m["content"]) for m in d["messages"])}
    report("any not_found tool result", notfound, bad, items)

    # consistency across items: same project + same call -> different results
    groups = defaultdict(list)
    for i, d in docs.items():
        proj = d["source"]["project"]
        calls_by_id = {}
        for m in d["messages"]:
            for tc in m.get("tool_calls") or []:
                calls_by_id[tc["id"]] = tc
            if m["role"] == "tool":
                tc = calls_by_id[m["tool_call_id"]]
                if tc["name"] == "list_runs":
                    continue
                groups[(proj, tc["name"], json.dumps(tc["arguments"], sort_keys=True))].append((i, m["content"]))
    flagged = set()
    for g, lst in groups.items():
        vals = Counter(c for _, c in lst)
        if len(vals) < 2:
            continue
        top, n = vals.most_common(1)[0]
        tie = sum(1 for v in vals.values() if v == n) > 1
        for i, c in lst:
            if tie or c != top:
                flagged.add(i)
    report("same project+call, result differs from majority", flagged, bad, items)
    multi = sum(1 for lst in groups.values() if len(lst) > 1)
    print(f"    groups={len(groups)} with>1 item={multi}")

    # identical large payloads seen under different projects
    by_payload = defaultdict(set)
    for (proj, tool, a), lst in groups.items():
        for i, c in lst:
            if len(c) >= 300:
                by_payload[c].add((proj, i))
    dup = set()
    for c, s in by_payload.items():
        if len({p for p, _ in s}) > 1:
            dup |= {i for _, i in s}
    report("identical large payload under two projects", dup, bad, items)

    # internal: run listed as running/finished but get_run says otherwise
    internal = set()
    for i, d in docs.items():
        states = {}
        seen = {}
        for m in d["messages"]:
            for tc in m.get("tool_calls") or []:
                seen[tc["id"]] = tc
            if m["role"] == "tool":
                tc = seen[m["tool_call_id"]]
                try:
                    content = json.loads(m["content"])
                except Exception:
                    continue
                if tc["name"] == "get_run" and isinstance(content, dict) and "state" in content:
                    r = tc["arguments"]["run"]
                    if r in states and states[r] != content["state"]:
                        internal.add(i)
                    states[r] = content["state"]
        _ = states
    report("same run, two different states inside one item", internal, bad, items)

    # mechanisms, from the private build record
    priv = HERE / "build_private.jsonl"
    if priv.exists():
        how = Counter()
        for line in open(priv):
            r = json.loads(line)
            if r["id"] in bad:
                how[tuple(sorted({w["how"] for w in r["wrong"]}))] += 1
        print("bad items by mechanism:", dict(how))

    # templates
    tb = Counter(docs[i]["source"]["template"] for i in bad)
    tt = Counter(d["source"]["template"] for d in docs.values())
    print("bad by template:", {t: f"{tb[t]}/{tt[t]}" for t in tt})


if __name__ == "__main__":
    main()
