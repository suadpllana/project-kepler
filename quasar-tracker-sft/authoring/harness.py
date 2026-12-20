"""Run the collection for real: tracker stand-in, egress proxy, worker pool.

The shipped code under environment/inputs/code is what runs. The only
addition is a recorder patched onto the connection pool and the client
cache in this process (the workers are forked from it). The stand-in tracker
echoes X-Request-Id on every response, so for every attempt the recorder
writes the request id that was sent next to the request id of the response
the client actually read (or, for a cache hit, of the response that had been
stored). That private log (<run>/private/attempts-*.jsonl) is how the key is
built; it is never shipped.

    python authoring/harness.py --run-root /tmp/collect --maint-start 1500 --compact-start 90 ...
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent / "environment" / "inputs" / "code"


def install_recorder(run_root: Path) -> None:
    """Record, for every attempt, which request's response the client actually used.

    The tracker echoes X-Request-Id on every response.  For a response read
    off a pooled connection we note the id it carries next to the id that was
    sent; when the cache stores a response we remember that id on the stored
    variant, and a cache hit reports it.  Nothing in the shipped code changes
    behaviour: the wrappers only observe.
    """
    sys.path.insert(0, str(CODE))
    from agentrun.net import connpool as CP
    from agentrun.tracker_client import cache as C

    files: dict[int, object] = {}

    def out():
        pid = os.getpid()
        fh = files.get(pid)
        if fh is None:
            (run_root / "private").mkdir(parents=True, exist_ok=True)
            fh = open(run_root / "private" / f"attempts-{pid}.jsonl", "a", buffering=1)
            files[pid] = fh
        return fh

    def write(**rec):
        out().write(json.dumps(rec, separators=(",", ":")) + "\n")

    orig_request = CP.ConnectionPool.request
    orig_store = C.ResponseCache.store
    orig_lookup = C.ResponseCache.lookup

    async def request(self, req):
        t = time.time()
        rid = req.header("X-Request-Id")
        try:
            resp = await orig_request(self, req)
        except Exception as exc:
            write(t=t, end=time.time(), kind="net", rid=rid, project=req.header("X-Project"), target=req.target,
                  error=type(exc).__name__)
            raise
        src = resp.headers.get("X-Request-Id")
        resp.extensions["_src"] = src
        write(t=t, end=time.time(), kind="net", rid=rid, project=req.header("X-Project"), target=req.target,
              src=src, status=resp.status, conn=resp.extensions.get("conn"), enc=resp.headers.get("Content-Encoding"))
        return resp

    def store(self, request, response):
        ok = orig_store(self, request, response)
        if ok:
            entry = self._entries[self.primary_key(request)]
            entry.variants[0]._src = response.extensions.get("_src")
        return ok

    def lookup(self, request):
        variant = orig_lookup(self, request)
        if variant is not None:
            write(t=time.time(), kind="hit", rid=request.header("X-Request-Id"), project=request.header("X-Project"),
                  target=request.target, src=getattr(variant, "_src", None), status=variant.status)
        return variant

    CP.ConnectionPool.request = request
    C.ResponseCache.store = store
    C.ResponseCache.lookup = lookup


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root", required=True)
    ap.add_argument("--world", default=str(HERE / "world.json"))
    ap.add_argument("--maint-start", type=float, default=900)
    ap.add_argument("--maint-len", type=float, default=100)
    ap.add_argument("--qa-per-project", type=int, default=32)
    ap.add_argument("--evalbot", type=int, default=2400)
    ap.add_argument("--qa-rate", type=float, default=None)
    ap.add_argument("--evalbot-rate", type=float, default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--shed-rate", type=float, default=0.06)
    ap.add_argument("--tail-p", type=float, default=0.012)
    ap.add_argument("--compact-start", type=float, default=1e9)
    ap.add_argument("--compact-len", type=float, default=0.0)
    ap.add_argument("--compact-mult", type=float, default=5.0)
    ap.add_argument("--compact-every", type=float, default=1e9)
    ap.add_argument("--evalbot-ref", type=float, default=0.5)
    args = ap.parse_args()

    run_root = Path(args.run_root).resolve()
    (run_root / "private").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, RUN_ROOT=str(run_root), TRACKER_TOKEN="trk_collect_box", TRACKER_UPSTREAM_TOKEN="trk_upstream_svc")
    py = sys.executable

    subprocess.run([py, str(HERE / "make_questions.py"), "--world", args.world, "--out-dir", str(run_root / "questions"),
                    "--qa-per-project", str(args.qa_per_project), "--evalbot", str(args.evalbot),
                    "--evalbot-ref", str(args.evalbot_ref)], check=True)

    stub = subprocess.Popen([py, str(HERE / "tracker_stub.py"), "--world", args.world, "--port", "9300",
                             "--maint-start", str(args.maint_start), "--maint-len", str(args.maint_len),
                             "--private-log", str(run_root / "private" / "tracker.jsonl"),
                             "--shed-rate", str(args.shed_rate), "--tail-p", str(args.tail_p),
                             "--compact-start", str(args.compact_start), "--compact-len", str(args.compact_len),
                             "--compact-mult", str(args.compact_mult), "--compact-every", str(args.compact_every)], env=env)
    proxy = subprocess.Popen([py, "-m", "egress.proxy", "--config", "egress/proxy.yaml"], cwd=str(CODE), env=env)
    time.sleep(2.0)
    try:
        os.environ.update(env)
        install_recorder(run_root)
        from agentrun.config import load_job, load_pool
        from agentrun.pool import run_pool

        pool = load_pool(CODE / "configs" / "pool.yaml")
        jobs = [load_job(CODE / "configs" / "tracker_qa.yaml"), load_job(CODE / "configs" / "evalbot_regression.yaml")]
        if args.qa_rate:
            jobs[0].dispatch_per_min = args.qa_rate
        if args.evalbot_rate:
            jobs[1].dispatch_per_min = args.evalbot_rate
        if args.workers:
            pool.workers = args.workers
        t0 = time.time()
        run_pool(pool, jobs, seed=args.seed)
        print(f"collection took {time.time() - t0:.0f}s")
    finally:
        for p in (proxy, stub):
            p.send_signal(signal.SIGINT)
        for p in (proxy, stub):
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
