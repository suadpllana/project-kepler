"""Calibration only: replay a run's request timeline through the cache rules
with response sizes computed from a (possibly different) world file, to see
roughly how many tracker-qa sessions would be answered from another
project's response. Used to pick world/config parameters before the real run.

    python authoring/sim.py --run-root <run> --world authoring/world.json
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from tracker_stub import World  # noqa: E402

MAX_AGE = {"get_run": 300, "get_metric": 300, "get_history": 120}


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def body_size(world: World, project: str, tool: str, args: dict) -> tuple[int, bool, bool]:
    """(bytes, cacheable, exists)"""
    r = world.run(project, args.get("run", ""))
    if tool == "list_runs":
        return 0, False, True
    if r is None:
        return 60, True, False
    cacheable = r["state"] != "running"
    if tool == "get_run":
        body = {"name": args["run"], "state": r["state"], "step": world.progress(r), "total_steps": r["total_steps"],
                "tags": r["tags"], "config": r["config"], "created_at": r["created_at"], "updated_at": r["created_at"]}
        return len(json.dumps(body)), cacheable, True
    if tool == "get_metric":
        return 70, cacheable, True
    every = int(args.get("every", 500))
    steps = [s for s in world.logged_steps(project, r, args["key"]) if s % every == 0]
    n = len(steps)
    return 40 + n * 17, cacheable, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root", required=True)
    ap.add_argument("--world", required=True)
    ap.add_argument("--threshold", type=int, default=1024)
    args = ap.parse_args()
    world = World(args.world, 1e9, 0)
    calls = []
    for f in glob.glob(str(Path(args.run_root) / "logs" / "runner" / "worker-*.jsonl")):
        for line in open(f):
            e = json.loads(line)
            if e.get("ev") == "tool_call" and e["tool"] != "list_runs":
                calls.append(e)
    calls.sort(key=lambda e: e["started"])
    cache = defaultdict(list)  # (worker,url) -> variants [(stored_t, expires, vary_proj or None, origin_proj, origin_job)]
    sess_bad = defaultdict(list)
    sess_hit = Counter()
    kinds = Counter()
    for e in calls:
        w, proj, tool = e["worker"], e["project"], e["tool"]
        url = (tool, json.dumps(e["args"], sort_keys=True))
        t = ts(e["started"])
        key = (w, url)
        live = [v for v in cache[key] if v[1] > t]
        cache[key] = live
        hit = None
        for v in live:
            if v[2] is None or v[2] == proj:
                hit = v
                break
        if hit:
            sess_hit[e["session"]] += 1
            if hit[3] != proj:
                sess_bad[e["session"]].append((tool, hit[3], hit[4]))
                kinds[(e["job"], hit[4], tool)] += 1
            continue
        size, cacheable, exists = body_size(world, proj, tool, e["args"])
        if not cacheable:
            continue
        gz = size >= args.threshold
        st = ts(e["ts"])
        v = (st, st + (30 if not exists else MAX_AGE[tool]), None if gz else proj, proj, e["job"])
        cache[key] = [x for x in cache[key] if x[2] != v[2]]
        cache[key].insert(0, v)
    qa_sessions = {e["session"] for e in calls if e["job"] == "tracker-qa"}
    bad = [s for s in qa_sessions if s in sess_bad]
    hit = [s for s in qa_sessions if sess_hit[s]]
    print(f"qa sessions={len(qa_sessions)} bad={len(bad)} ({len(bad) / len(qa_sessions):.1%}) with-any-hit={len(hit)} ({len(hit) / len(qa_sessions):.1%})")
    print("cross hits by (job, origin job, tool):", dict(kinds))
    sizes = Counter()
    for p, d in world.w["projects"].items():
        for rn in d["runs"]:
            s, _, _ = body_size(world, p, "get_run", {"run": rn})
            sizes[(d["group"], s >= args.threshold)] += 1
    print("get_run compressed by group:", dict(sizes))


if __name__ == "__main__":
    main()
