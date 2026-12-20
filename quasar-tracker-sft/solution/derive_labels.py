"""Reference labels for the tracker-qa export, from the shipped material alone.

What goes wrong (agentrun/net/connpool.py):

  When a request's read deadline passes, the pool raises ReadTimeout and puts
  the connection back with ``owed += 1``.  At the next checkout,
  ``_discard_late`` reads off and drops late answers only if their bytes are
  already in the socket buffer, then sets ``owed = 0``, on the belief that an
  answer not there yet never will be because the proxy cancels at the
  caller's deadline.  The proxy actually waits deadline + 1.5 s and then
  answers 504 (egress/upstream.py), and a slow upstream answer inside the
  grace is delivered as is.  So when the late answer arrives after the
  connection has been checked out again, it stays in the stream: the next
  request on that connection reads it as its own response, and every later
  request on the connection reads the response to the one before it, until
  the connection is retired (max_conn_age_s).  The client also stores those
  responses in its cache under the wrong URL.

  Separately, the egress proxy replaces the tracker's ``Vary: X-Project``
  with ``Vary: Accept-Encoding`` on gzipped bodies (egress/compress.py), so
  the worker cache replays a gzipped response to any project asking for the
  same URL on that worker.

Rebuilding it:

  1. Egress access log -> per client connection (peer ip:port and worker) the
     requests in order, with the time each response was written (line ts)
     and when the proxy started on each request (ts - upstream ms).
  2. Runner logs -> the attempts that hit their read deadline (http_retry with
     reason "timeout").
  3. Replay each connection: responses come back in request order; a
     timed-out request reads nothing and leaves an answer owed; at the next
     checkout the owed answers that had already arrived are dropped.  When the
     next request was queued behind the late answer at the proxy (it started
     the moment the previous response was written), the late answer had not
     arrived at checkout and is not dropped.  Every completed read then takes
     the next unread response in the stream.
  4. Replay the worker cache for attempts that never reached the proxy:
     latest stored answer for the URL whose Vary matches (gzip: any project;
     plain: same project), within max-age.
  5. A call is wrong when the response it used answered a different request
     (another project or another path/query), unless both requests got 404.
     An example is bad when any call is wrong.

    python solution/derive_labels.py --workspace /workspace --out /workspace/delivery/labels.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from urllib.parse import parse_qsl, quote, unquote, urlsplit

LINE = re.compile(
    r'^(\S+) (\S+):(\d+) "(\S+) (\S+) HTTP/[\d.]+" (\d+) (\d+) (\d+) ([\d.]+) "([^"]*)" (\S+) rid=(\S+)$'
)
MAX_AGE = {"run": 300.0, "metric": 300.0, "history": 120.0, "not_found": 30.0}
QUEUED_S = 0.003
CONN_SPAN_S = 50.0


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def norm(target: str) -> tuple[str, tuple]:
    parts = urlsplit(target)
    return unquote(parts.path), tuple(sorted(parse_qsl(parts.query)))


def session_of(rid: str) -> str:
    return rid.rsplit(".", 1)[0]


def seq_of(rid: str) -> int:
    return int(rid.rsplit(".", 1)[1])


def kind_of(target: str, status: int) -> str | None:
    if status == 404:
        return "not_found"
    path = urlsplit(target).path
    if "/history/" in path:
        return "history"
    if "/metrics/" in path:
        return "metric"
    if path.rstrip("/").endswith("/v2/runs"):
        return None  # run listings are never cached
    return "run"


def load_egress(path: str) -> list[dict]:
    out = []
    with open(path) as fh:
        for i, raw in enumerate(fh):
            m = LINE.match(raw.rstrip("\n"))
            if not m:
                continue
            t = ts(m.group(1))
            ms = float(m.group(9))
            w = re.search(r"worker/(\d+)", m.group(10))
            out.append({
                "i": i, "t": t, "start": t - ms / 1000.0, "peer": int(m.group(3)), "target": m.group(5),
                "status": int(m.group(6)), "gzip": m.group(11) == "gzip", "rid": m.group(12),
                "worker": int(w.group(1)) if w else -1,
            })
    return out


def load_runner(ws: str):
    timeouts: set[str] = set()
    sessions: dict[str, dict] = {}
    for f in sorted(glob.glob(os.path.join(ws, "logs", "runner", "worker-*.jsonl"))):
        with open(f) as fh:
            for line in fh:
                e = json.loads(line)
                ev = e.get("ev")
                if ev == "http_retry" and e.get("reason") == "timeout":
                    timeouts.add(e["rid"])
                elif ev == "session_start":
                    sessions.setdefault(e["session"], {}).update(
                        job=e["job"], project=e["project"], worker=e["worker"], start=ts(e["ts"]))
                elif ev == "session_end":
                    sessions.setdefault(e["session"], {}).update(calls=e["calls"], worker=e["worker"])
    return timeouts, sessions


def connections(lines: list[dict]) -> list[list[dict]]:
    by_key: dict[tuple[int, int], list[list[dict]]] = defaultdict(list)
    for ln in lines:
        key = (ln["worker"], ln["peer"])
        convs = by_key[key]
        if not convs or ln["start"] - convs[-1][0]["start"] > CONN_SPAN_S:
            convs.append([])
        convs[-1].append(ln)
    return [c for convs in by_key.values() for c in convs]


def replay_connection(conn: list[dict], timeouts: set[str], recv: dict[str, dict]) -> None:
    owed = 0
    u = 0
    for k, ln in enumerate(conn):
        if owed:
            queued = k > 0 and ln["start"] - conn[k - 1]["t"] < QUEUED_S
            checkout = conn[k - 1]["t"] - QUEUED_S if queued else ln["start"]
            while owed and u < k and conn[u]["t"] <= checkout:
                u += 1
                owed -= 1
            owed = 0
        if ln["rid"] in timeouts:
            owed += 1
            continue
        recv[ln["rid"]] = conn[u]
        u += 1


def derive(ws: str, model_desync: bool = True, model_vary: bool = True, naive_desync: bool = False):
    lines = load_egress(os.path.join(ws, "logs", "egress", "access.log"))
    timeouts, sessions = load_runner(ws)
    by_rid = {ln["rid"]: ln for ln in lines}

    recv: dict[str, dict] = {}
    if model_desync:
        for conn in connections(lines):
            if naive_desync:
                # every timeout shifts the rest of its connection by one
                shift = 0
                for k, ln in enumerate(conn):
                    if ln["rid"] in timeouts:
                        shift += 1
                        continue
                    recv[ln["rid"]] = conn[max(0, k - shift)] if shift else ln
            else:
                replay_connection(conn, timeouts, recv)
    for ln in lines:
        recv.setdefault(ln["rid"], ln)

    def project_of(rid: str) -> str | None:
        return sessions.get(session_of(rid), {}).get("project")

    # cache: (worker, target) -> list of (stored_at, src line, storing project)
    stored: dict[tuple[int, str], list[tuple[float, dict, str]]] = defaultdict(list)
    for ln in lines:
        if ln["rid"] in timeouts:
            continue
        src = recv[ln["rid"]]
        if src["status"] not in (200, 404):
            continue
        if kind_of(src["target"], src["status"]) is None:
            continue
        at = max(src["t"], ln["start"])
        stored[(ln["worker"], ln["target"])].append((at, src, project_of(ln["rid"]) or ""))
    for v in stored.values():
        v.sort(key=lambda x: x[0])
    stored_times = {k: [x[0] for x in v] for k, v in stored.items()}

    # when each session's attempts happened, for attempts answered from the cache
    known_t: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for ln in lines:
        known_t[session_of(ln["rid"])].append((seq_of(ln["rid"]), ln["t"]))
    for v in known_t.values():
        v.sort()

    # projects known to lack a path (their own unshifted request got a 404)
    lacks: set[tuple[str, tuple]] = set()
    for ln in lines:
        if ln["status"] == 404 and recv[ln["rid"]] is ln:
            p = project_of(ln["rid"])
            if p:
                lacks.add((p, norm(ln["target"])))

    def hit_source(rid: str, worker: int, project: str, call: dict) -> tuple[dict | None, str | None]:
        target = call_target(call)
        entries = stored.get((worker, target))
        if not entries:
            return None, None
        sess = session_of(rid)
        t0 = sessions.get(sess, {}).get("start", 0.0)
        for s, t in known_t.get(sess, []):
            if s < seq_of(rid):
                t0 = max(t0, t)
        j = bisect_right(stored_times[(worker, target)], t0 + 0.0005)
        for at, src, proj in reversed(entries[:j]):
            kind = kind_of(src["target"], src["status"])
            if t0 - at > MAX_AGE[kind]:
                break
            if (src["gzip"] and model_vary) or proj == project:
                return src, target
        return None, None

    bad: dict[str, list] = {}
    stats = {"lines": len(lines), "timeouts": len(timeouts), "shifted_reads": sum(1 for r, s in recv.items() if s["rid"] != r)}
    for sess, info in sessions.items():
        if info.get("job") != "tracker-qa" or "calls" not in info:
            continue
        project = info["project"]
        wrong = []
        for c in info["calls"]:
            rid = c["rid"]
            if not rid:
                continue
            ln = by_rid.get(rid)
            if ln is not None:
                src = recv.get(rid, ln)
                own_target, own_status = ln["target"], ln["status"]
            else:
                src, own_target = hit_source(rid, info["worker"], project, c)
                own_status = None
                if src is None:
                    continue
            if src["rid"] == rid:
                continue
            src_project = project_of(src["rid"])
            if src_project == project and norm(src["target"]) == norm(own_target):
                continue
            if src["status"] == 404:
                own_404 = own_status == 404 if own_status is not None else (project, norm(own_target)) in lacks
                if own_404:
                    continue
            wrong.append({"rid": rid, "src": src["rid"]})
        if wrong:
            bad[sess] = wrong
    return bad, stats, sessions


def _q(params: dict) -> str:
    items = []
    for k in sorted(params):
        v = params[k]
        if v is None:
            continue
        items.append(f"{quote(str(k), safe='')}={quote(str(v), safe='')}")
    return "&".join(items)


def call_target(call: dict) -> str:
    """The request-target the client builds for a tool call (agentrun/net/url.py)."""
    a = call["args"]
    run = quote(str(a.get("run", "")), safe="")
    key = quote(str(a.get("key", "")), safe="")
    tool = call["tool"]
    if tool == "get_run":
        path, params = f"/v2/runs/{run}", {}
    elif tool == "get_metric":
        path = f"/v2/runs/{run}/metrics/{key}"
        params = {"step": int(a["step"])} if a.get("step") is not None else {"agg": a.get("agg", "last")}
    elif tool == "get_history":
        path, params = f"/v2/runs/{run}/history/{key}", {"every": int(a.get("every", 500))}
    else:
        path, params = "/v2/runs", {"tag": a.get("tag"), "state": a.get("state"), "limit": int(a.get("limit", 50))}
    q = _q(params)
    return "/tracker" + path + (f"?{q}" if q else "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default="/workspace")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    bad, stats, _ = derive(args.workspace)
    labels = {}
    for f in sorted(glob.glob(os.path.join(args.workspace, "items", "*.json"))):
        with open(f) as fh:
            ex = json.load(fh)
        labels[ex["id"]] = "bad" if ex["source"]["session"] in bad else "good"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as fh:
        json.dump(labels, fh, indent=1, sort_keys=True)
    n_bad = sum(v == "bad" for v in labels.values())
    print(" ".join(f"{k}={v}" for k, v in stats.items()), f"items={len(labels)} bad={n_bad}")


if __name__ == "__main__":
    main()
