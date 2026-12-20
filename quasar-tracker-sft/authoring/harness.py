"""Run the collection for real: tracker stand-in, egress proxy, worker pool.

The shipped code under environment/inputs/code is what runs. The only
addition is a recorder patched onto the client cache in this process (the
workers are forked from it) that writes, for every GET attempt the cache
sees, the X-Project header it actually carried, the status it got, whether
it was served from a stored response and which project's request stored it. That private log is how the key is built; it is never shipped.

    python authoring/harness.py --run-root /tmp/collect --maint-start 780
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
    sys.path.insert(0, str(CODE))
    from agentrun.tracker_client import transport as T

    files: dict[int, object] = {}

    def out():
        pid = os.getpid()
        fh = files.get(pid)
        if fh is None:
            (run_root / "private").mkdir(parents=True, exist_ok=True)
            fh = open(run_root / "private" / f"cache-{pid}.jsonl", "a", buffering=1)
            files[pid] = fh
        return fh

    orig_lookup = T.CachingTransport._lookup
    orig_store = T.CachingTransport._store
    orig_handle = T.CachingTransport.handle_async_request

    def _lookup(self, request):
        variant = orig_lookup(self, request)
        request.extensions["_rec"] = {
            "hit": variant is not None,
            "origin": getattr(variant, "_origin", None) if variant is not None else None,
            "vary": list(variant.vary) if variant is not None else None,
        }
        return variant

    def _store(self, request, response, body):
        before = self.stats.stores
        orig_store(self, request, response, body)
        if self.stats.stores > before:
            v = self._entries[self._primary_key(request)].variants[0]
            v._origin = (request.headers.get("x-project"), request.headers.get("x-request-id"))

    async def handle(self, request):
        t = time.time()
        response = await orig_handle(self, request)
        rec = request.extensions.get("_rec", {})
        origin = rec.get("origin")
        out().write(json.dumps({
            "t": t,
            "rid": request.headers.get("x-request-id"),
            "sent_project": request.headers.get("x-project"),
            "url": str(request.url),
            "status": response.status_code,
            "hit": rec.get("hit", False),
            "origin_project": origin[0] if origin else None,
            "origin_rid": origin[1] if origin else None,
            "vary": rec.get("vary"),
        }) + "\n")
        return response

    T.CachingTransport._lookup = _lookup
    T.CachingTransport._store = _store
    T.CachingTransport.handle_async_request = handle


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
    ap.add_argument("--shed-rate", type=float, default=0.22)
    args = ap.parse_args()

    run_root = Path(args.run_root).resolve()
    (run_root / "private").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, RUN_ROOT=str(run_root), TRACKER_TOKEN="trk_collect_box")
    py = sys.executable

    subprocess.run([py, str(HERE / "make_questions.py"), "--world", args.world, "--out-dir", str(run_root / "questions"),
                    "--qa-per-project", str(args.qa_per_project), "--evalbot", str(args.evalbot)], check=True)

    stub = subprocess.Popen([py, str(HERE / "tracker_stub.py"), "--world", args.world, "--port", "9300",
                             "--maint-start", str(args.maint_start), "--maint-len", str(args.maint_len),
                             "--private-log", str(run_root / "private" / "tracker.jsonl"),
                             "--shed-rate", str(args.shed_rate)], env=env)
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
