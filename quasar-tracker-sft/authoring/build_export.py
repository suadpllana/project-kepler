"""Build the task material from one collection run.

* items: the tracker-qa sessions the shipped exporter keeps (its own filter and
  dedup, its own example format), ids from a fixed salt;
* the runner logs and the egress access log, as written;
* tests/key.json: which items are bad, from the private recorder.

An item is bad when the result of at least one of its tool calls was built
from a response to a different request: a response read off a pooled
connection that answered an earlier request (``src`` != ``rid``), or a cached
response stored from one.  It is not bad when the other request was the same
request (same project, same path and query), or when both requests got a 404
(the tool shows ``not_found`` either way).

    python authoring/build_export.py --run-root /tmp/collect --task-dir . --world authoring/world.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

HERE = Path(__file__).resolve().parent
CODE = HERE.parent / "environment" / "inputs" / "code"
sys.path.insert(0, str(CODE))

from agentrun.export.dedup import Deduper  # noqa: E402
from agentrun.export.filters import keep  # noqa: E402
from agentrun.export.sft import to_example  # noqa: E402
from agentrun.tools import TRACKER_TOOLS  # noqa: E402

SALT = "collect-0919"
PREFIX = "/tracker"


def norm(target: str) -> tuple[str, tuple]:
    parts = urlsplit(target)
    path = unquote(parts.path)
    if path.startswith(PREFIX + "/"):
        path = path[len(PREFIX):]
    return path, tuple(sorted(parse_qsl(parts.query)))


def load_jsonl(pattern: str):
    for f in sorted(glob.glob(pattern)):
        with open(f) as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def load_truth(run_root: Path):
    attempts = {a["rid"]: a for a in load_jsonl(str(run_root / "private" / "attempts-*.jsonl"))
                if a.get("kind") == "hit" or "src" in a}
    served = {r["rid"]: r for r in load_jsonl(str(run_root / "private" / "tracker.jsonl")) if r.get("rid")}
    calls: dict[str, list] = {}
    workers: dict[str, int] = {}
    for f in sorted(glob.glob(str(run_root / "logs" / "runner" / "worker-*.jsonl"))):
        for e in load_jsonl(f):
            if e["ev"] == "session_end" and e["job"] == "tracker-qa":
                calls[e["session"]] = e["calls"]
                workers[e["session"]] = e["worker"]
    return attempts, served, calls, workers


def run_exists(world: dict, project: str, path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    if len(parts) < 3 or parts[:2] != ["v2", "runs"]:
        return True
    runs = world["projects"].get(project, {}).get("runs", {})
    if parts[2] not in runs:
        return False
    if len(parts) == 5 and parts[4] not in world["keys"]:
        return False
    return True


def judge(session: str, project: str, sess_calls: list, attempts: dict, served: dict, world: dict) -> list[dict]:
    wrong = []
    for c in sess_calls:
        rid = c["rid"]
        a = attempts.get(rid)
        if a is None:
            continue  # the call never got a response (exhausted retries): a tool error, not an item
        src = a.get("src")
        if not src or src == rid:
            continue
        own_target = norm(a["target"])
        s = served.get(src)
        if s is None:
            continue
        src_target = norm(s["path"])
        if s["project"] == project and src_target == own_target:
            continue  # same request answered twice: the data is right
        own = served.get(rid)
        if s["status"] == 404:
            own_404 = (own["status"] == 404) if own is not None else not run_exists(world, project, own_target[0])
            if own_404:
                continue  # not_found either way
        if own is not None and own.get("h") == s.get("h"):
            continue
        how = "shifted_read" if a["kind"] == "net" else ("cache_vary" if src_target == own_target else "cache_poisoned")
        wrong.append({"rid": rid, "tool": c["tool"], "args": c["args"], "src": src, "src_project": s["project"],
                      "src_path": s["path"], "src_status": s["status"], "how": how})
    return wrong


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root", required=True)
    ap.add_argument("--task-dir", default=".")
    ap.add_argument("--world", default=str(HERE / "world.json"))
    ap.add_argument("--max-tool-calls", type=int, default=12)
    args = ap.parse_args()
    run_root = Path(args.run_root)
    task = Path(args.task_dir)
    world = json.load(open(args.world))

    attempts, served, calls, workers = load_truth(run_root)
    items_dir = task / "environment" / "inputs" / "items"
    if items_dir.exists():
        shutil.rmtree(items_dir)
    items_dir.mkdir(parents=True)

    dedup = Deduper()
    reasons: Counter[str] = Counter()
    ids, bad, private = [], [], []
    records = list(load_jsonl(str(run_root / "sessions" / "tracker-qa" / "sessions-w*.jsonl")))
    records.sort(key=lambda r: r["session"])
    for rec in records:
        ok, why = keep(rec, args.max_tool_calls, TRACKER_TOOLS)
        if ok and not dedup.first_time(rec):
            ok, why = False, "duplicate"
        reasons[why] += 1
        if not ok:
            continue
        ex = to_example(rec, SALT)
        wrong = judge(rec["session"], rec["project"], calls.get(rec["session"], []), attempts, served, world)
        with open(items_dir / f"{ex['id']}.json", "w") as fh:
            json.dump(ex, fh, indent=1)
        ids.append(ex["id"])
        if wrong:
            bad.append(ex["id"])
        private.append({"id": ex["id"], "session": rec["session"], "project": rec["project"], "template": rec["template"],
                        "worker": workers.get(rec["session"]), "bad": bool(wrong), "wrong": wrong})

    rng = random.Random(4111)
    ids_sorted = sorted(ids)
    rng.shuffle(ids_sorted)
    (task / "tests").mkdir(exist_ok=True)
    with open(task / "tests" / "key.json", "w") as fh:
        json.dump({"items": sorted(ids), "bad": sorted(bad)}, fh, indent=1)
    with open(HERE / "build_private.jsonl", "w") as fh:
        for p in private:
            fh.write(json.dumps(p) + "\n")

    logs = task / "environment" / "inputs" / "logs"
    if logs.exists():
        shutil.rmtree(logs)
    (logs / "runner").mkdir(parents=True)
    (logs / "egress").mkdir(parents=True)
    for f in sorted(glob.glob(str(run_root / "logs" / "runner" / "*.jsonl"))):
        shutil.copy(f, logs / "runner" / os.path.basename(f))
    shutil.copy(run_root / "logs" / "egress" / "access.log", logs / "egress" / "access.log")

    hows = Counter(w["how"] for p in private for w in p["wrong"])
    print(f"export reasons: {dict(reasons)}")
    print(f"items={len(ids)} bad={len(bad)} ({len(bad) / max(1, len(ids)):.1%}) wrong calls by mechanism: {dict(hows)}")


if __name__ == "__main__":
    main()
