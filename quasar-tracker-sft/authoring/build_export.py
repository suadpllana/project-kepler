"""Build the task material from one collection run.

- SFT examples: the shipped exporter's filter and format, applied to the
  tracker-qa session records; ids are random hex from a seeded generator.
- Key: an example is bad when a tool result in it carried another
  project's data: a cache hit on a response stored by a request for another
  project, or a network fetch whose X-Project header named another project
  (the same 404 from both projects excepted).
- Logs: the runner logs and the egress access log, as written.

    python authoring/build_export.py --run-root <run> --task-dir . [--balance]
"""
from __future__ import annotations

import argparse
import glob
import json
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "environment" / "inputs" / "code"))

from agentrun.export.filters import keep  # noqa: E402
from agentrun.export.sft import to_example  # noqa: E402


RETRY_STATUS = {429, 502, 503, 504}


def run_of(url: str) -> str | None:
    path = urlsplit(url).path
    parts = [p for p in path.split("/") if p]
    if "runs" in parts and len(parts) > parts.index("runs") + 1:
        return unquote(parts[parts.index("runs") + 1])
    return None


def load_truth(run_root: Path, world: dict) -> dict[str, dict]:
    """Per session: every attempt whose answer reached the teacher (not a retried
    429/5xx), with the project whose data it carried: the storing request's
    project for a cache hit, the X-Project the request actually carried for a
    network fetch. A result is wrong when that project is not the session's,
    unless both projects would have answered the same 404 (run in neither)."""
    attempts: dict[str, list[dict]] = defaultdict(list)
    for f in glob.glob(str(run_root / "private" / "cache-*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            sess, n = r["rid"].rsplit(".", 1)
            r["n"] = int(n)
            attempts[sess].append(r)
    out: dict[str, dict] = {}
    for sess, lst in attempts.items():
        lst.sort(key=lambda r: r["n"])
        out[sess] = {"attempts": lst}
    return out


def judge(sess_truth: dict | None, project: str, world: dict) -> tuple[list[dict], dict]:
    wrong: list[dict] = []
    counts = {"hits": 0, "retried": 0, "results": 0}
    if not sess_truth:
        return wrong, counts
    runs_p = world["projects"][project]["runs"]
    for r in sess_truth["attempts"]:
        if r["status"] in RETRY_STATUS:
            counts["retried"] += 1
            continue
        counts["results"] += 1
        counts["hits"] += int(r["hit"])
        data_project = r["origin_project"] if r["hit"] else r["sent_project"]
        if data_project == project:
            continue
        run = run_of(r["url"])
        q_runs = world["projects"].get(data_project, {}).get("runs", {})
        if r["status"] == 404 and run is not None and run not in runs_p and run not in q_runs:
            continue  # the same 404 either way
        if not r["hit"]:
            how = "header"  # fetched over the network with another project's header
        elif r["sent_project"] == project:
            how = "cache"  # replayed from a response stored for another project
        else:
            how = "header+cache"
        wrong.append({"rid": r["rid"], "url": r["url"], "status": r["status"], "data_project": data_project,
                      "sent_project": r["sent_project"], "hit": r["hit"], "origin_rid": r["origin_rid"], "how": how})
    return wrong, counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root", required=True)
    ap.add_argument("--task-dir", default=str(HERE.parent))
    ap.add_argument("--seed", type=int, default=4111)
    ap.add_argument("--max-tool-calls", type=int, default=12)
    ap.add_argument("--world", default=str(HERE / "world.json"))
    ap.add_argument("--keep-sessions", default=None, help="optional file of session ids to export (after balancing)")
    args = ap.parse_args()
    run_root = Path(args.run_root)
    task = Path(args.task_dir)
    rng = random.Random(args.seed)
    world = json.load(open(args.world))
    truth = load_truth(run_root, world)

    records = []
    for f in sorted(glob.glob(str(run_root / "sessions" / "tracker-qa" / "sessions-w*.jsonl"))):
        for line in open(f):
            rec = json.loads(line)
            ok, _ = keep(rec, args.max_tool_calls)
            if ok:
                records.append(rec)
    if args.keep_sessions:
        wanted = set(open(args.keep_sessions).read().split())
        records = [r for r in records if r["session"] in wanted]
    records.sort(key=lambda r: r["session"])

    items_dir = task / "environment" / "inputs" / "items"
    if items_dir.exists():
        shutil.rmtree(items_dir)
    items_dir.mkdir(parents=True)
    used: set[str] = set()
    ids, bad, private = [], [], []
    for rec in records:
        ex = to_example(rec)
        while True:
            eid = "%012x" % rng.getrandbits(48)
            if eid not in used:
                used.add(eid)
                break
        ex["id"] = eid
        with open(items_dir / f"{eid}.json", "w") as fh:
            json.dump(ex, fh, indent=1)
        wrong, counts = judge(truth.get(rec["session"]), rec["project"], world)
        ids.append(eid)
        if wrong:
            bad.append(eid)
        private.append({"id": eid, "session": rec["session"], "project": rec["project"], "template": rec["template"],
                        **counts, "wrong": wrong})
    shuffled = ids[:]
    rng.shuffle(shuffled)
    key = {"items": sorted(ids), "bad": sorted(bad)}
    (task / "tests").mkdir(exist_ok=True)
    with open(task / "tests" / "key.json", "w") as fh:
        json.dump(key, fh, indent=1)
    with open(HERE / "build_private.jsonl", "w") as fh:
        for p in private:
            fh.write(json.dumps(p) + "\n")

    logs = task / "environment" / "inputs" / "logs"
    if logs.exists():
        shutil.rmtree(logs)
    (logs / "runner").mkdir(parents=True)
    (logs / "egress").mkdir(parents=True)
    for f in sorted(glob.glob(str(run_root / "logs" / "runner" / "worker-*.jsonl"))):
        shutil.copy(f, logs / "runner" / Path(f).name)
    shutil.copy(run_root / "logs" / "egress" / "access.log", logs / "egress" / "access.log")
    print(f"items={len(ids)} bad={len(bad)} ({len(bad) / max(1, len(ids)):.1%})")


if __name__ == "__main__":
    main()
