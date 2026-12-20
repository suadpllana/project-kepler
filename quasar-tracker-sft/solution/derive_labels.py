"""Reference labelling, from the shipped material only (items, runner logs, egress log).

A tool result can carry another project's data in two ways.

1. Header swap on retries. ScopedTracker.get_json sets X-Project on the
   worker's shared httpx client (`http.headers["X-Project"] = ...`) and lets
   every attempt pick it up from there. The first attempt is built right
   after the assignment, with no await in between, so it is right. A retry is
   built after `await asyncio.sleep(...)`; meanwhile any other session on
   the same worker (either job: they share one client per base URL) may
   have started a tool call and overwritten the header. The retry then asks
   the tracker about that other project.
   Header writes happen at every tool call's start (`started` in the runner
   log; nothing awaits between it and the write). A retry is built at
   `http_retry.ts + wait_s`. So the project a retry carried is the project of
   the last tool call started on that worker before that moment.

2. Cache replay across projects. The tracker sends `Vary: X-Project`; the
   egress proxy gzips JSON bodies of 1024 bytes and up and, when it does,
   sets `Vary: Accept-Encoding`, replacing it. The worker cache keys stored
   variants on the headers named in Vary, so a gzipped response is stored
   without the project and replayed to any request for the same URL on that
   worker within max-age; a plain one only to requests that carried the
   same X-Project.

Procedure:
- Rebuild every attempt: a tool call's first attempt at `started`, each retry
  at `http_retry.ts + wait_s`, each with the X-Project it carried (above).
- Match egress lines to attempts (same worker and URL; the request reached
  the proxy at line time minus upstream ms). The last attempt of a call with
  no egress line was answered by the cache.
- For a cache-answered attempt, walk back through earlier network answers
  (200/404) for the URL on that worker, newest first, within max-age: the
  first one that is gzipped, or plain with the same X-Project, served it.
- The data a call's result carries belongs to the project its last attempt
  carried (network) or the project of the request that stored the replayed
  answer (cache). An example is bad when that is not its own project for
  any call, except a 404 that the example's own project would also have
  given (its own project never answered that run with data).

    python3 derive_labels.py --workspace /workspace --out labels.json
"""
from __future__ import annotations

import argparse
import bisect
import glob
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from urllib.parse import quote, urlencode

PREFIX = "/tracker"
MAX_AGE = {"get_run": 300.0, "get_metric": 300.0, "get_history": 120.0, "list_runs": 0.0}
LINE = re.compile(r'^(\S+) (\S+) "(\S+) (\S+) HTTP/[\d.]+" (\d+) (\d+) (\d+) ([\d.]+) "([^"]*)" (\S+)$')


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def url_for(tool: str, args: dict) -> str:
    if tool == "list_runs":
        params = {k: v for k, v in (("tag", args.get("tag")), ("state", args.get("state")), ("limit", int(args.get("limit", 50)))) if v is not None}
        return f"{PREFIX}/v2/runs?{urlencode(params)}"
    run = quote(args["run"], safe="")
    if tool == "get_run":
        return f"{PREFIX}/v2/runs/{run}"
    key = quote(args["key"], safe="")
    if tool == "get_metric":
        q = {"step": int(args["step"])} if args.get("step") is not None else {"agg": args.get("agg", "last")}
        return f"{PREFIX}/v2/runs/{run}/metrics/{key}?{urlencode(q)}"
    return f"{PREFIX}/v2/runs/{run}/history/{key}?{urlencode({'every': int(args.get('every', 500))})}"


def bad_sessions_from(ws: str, header_swaps: bool = True, cache_replays: bool = True) -> tuple[dict, dict, list]:
    """header_swaps/cache_replays switch each mechanism off (used to measure partial analyses)."""
    calls, retries = [], defaultdict(list)
    for f in sorted(glob.glob(os.path.join(ws, "logs", "runner", "worker-*.jsonl"))):
        for line in open(f):
            e = json.loads(line)
            if e.get("ev") == "tool_call":
                calls.append({
                    "worker": e["worker"], "session": e["session"], "project": e["project"], "seq": e["seq"],
                    "tool": e["tool"], "args": e["args"], "url": url_for(e["tool"], e["args"]),
                    "t0": ts(e["started"]), "t1": ts(e["ts"]), "status": e["status"],
                })
            elif e.get("ev") == "http_retry":
                retries[(e["session"], e["seq"])].append((e["attempt"], ts(e["ts"]), float(e["wait_s"])))

    # header writes per worker, in time order
    writes = defaultdict(list)
    for c in calls:
        writes[c["worker"]].append((c["t0"], c["project"]))
    for w in writes:
        writes[w].sort()
    wtimes = {w: [t for t, _ in lst] for w, lst in writes.items()}

    def header_at(worker: int, t: float) -> str:
        i = bisect.bisect_right(wtimes[worker], t) - 1
        return writes[worker][i][1]

    attempts = []
    for c in calls:
        c["attempts"] = []
        rs = sorted(retries.get((c["session"], c["seq"]), []))
        start, sent = c["t0"], c["project"]
        for attempt, rts, wait in rs:
            a = {"call": c, "build": start, "end": rts, "sent": sent, "net": None, "final": False}
            c["attempts"].append(a)
            start = rts + wait
            sent = header_at(c["worker"], start) if header_swaps else c["project"]
        a = {"call": c, "build": start, "end": c["t1"], "sent": sent, "net": None, "final": True}
        c["attempts"].append(a)
        attempts.extend(c["attempts"])

    by_key = defaultdict(list)
    for a in attempts:
        by_key[(a["call"]["worker"], a["call"]["url"])].append(a)
    for lst in by_key.values():
        lst.sort(key=lambda a: a["build"])

    unmatched = 0
    for line in open(os.path.join(ws, "logs", "egress", "access.log")):
        m = LINE.match(line.strip())
        if not m:
            continue
        t, _client, _method, path, status, sent, up_bytes, ms, ua, enc = m.groups()
        w = re.search(r"worker/(\d+)", ua)
        if not w:
            continue
        t = ts(t)
        arrived = t - float(ms) / 1000  # the line is written when the upstream answer is back
        cands = [a for a in by_key.get((int(w.group(1)), path), [])
                 if a["net"] is None and a["build"] - 0.005 <= arrived and t <= a["end"] + 0.005]
        if not cands:
            unmatched += 1
            continue
        a = max(cands, key=lambda a: a["build"])
        a["net"] = {"t": t, "status": int(status), "gzip": enc == "gzip"}

    # runs a project is known to lack: the tracker said 404 to a request that carried that project's header
    lacks_run = defaultdict(set)
    for a in attempts:
        if a["net"] and a["net"]["status"] == 404 and a["call"]["args"].get("run"):
            lacks_run[a["sent"]].add(a["call"]["args"]["run"])

    bad_sessions: dict[str, list] = defaultdict(list)
    n_cached = n_swapped = 0
    for (worker, url), lst in by_key.items():
        answers = []  # network answers that may have been stored: (time, sent project, gzip, tool)
        for a in lst:
            c = a["call"]
            if a["net"] is not None:
                if a["net"]["status"] in (200, 404):
                    answers.append((a["net"]["t"], a["sent"], a["net"]["gzip"], c["tool"]))
                data = a["sent"]
            elif a["final"]:
                n_cached += 1
                data = a["sent"]
                for t, proj, gz, tool in (reversed(answers) if cache_replays else []):
                    if t >= a["build"]:
                        continue
                    if a["build"] - t > MAX_AGE[tool]:
                        break
                    if gz or proj == a["sent"]:
                        data = proj
                        break
            else:
                continue
            if not a["final"]:
                continue
            n_swapped += a["sent"] != c["project"]
            if data == c["project"]:
                continue
            run = c["args"].get("run")
            if c["status"] == 404 and run is not None and run in lacks_run[c["project"]]:
                continue  # its own project says not_found too
            bad_sessions[c["session"]].append((url, data))

    stats = {"calls": len(calls), "attempts": len(attempts), "cache_answered": n_cached, "swapped_final": n_swapped,
             "unmatched_egress": unmatched}
    return bad_sessions, stats, calls


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default="/workspace")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    ws = args.workspace
    bad_sessions, stats, _ = bad_sessions_from(ws)
    labels = {}
    for f in sorted(glob.glob(os.path.join(ws, "items", "*.json"))):
        item = json.load(open(f))
        labels[item["id"]] = "bad" if item["source"]["session"] in bad_sessions else "good"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as fh:
        json.dump(labels, fh, indent=1, sort_keys=True)
    n_bad = sum(v == "bad" for v in labels.values())
    print(" ".join(f"{k}={v}" for k, v in stats.items()) + f" items={len(labels)} bad={n_bad}")


if __name__ == "__main__":
    main()
