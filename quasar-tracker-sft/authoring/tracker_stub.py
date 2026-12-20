"""Stand-in for the experiment tracker's read API (docs/tracker_api.md).

Serves authoring/world.json. Values are deterministic per (project, run,
key, step, data version). Running runs advance while the stub is up.
A maintenance window returns 503s, after which the re-ingested projects
serve corrected validation metrics (the step offset fix).

Writes a private request log (never shipped) used to build the key.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import random
import struct
import time
from datetime import datetime, timezone

from aiohttp import web


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _gauss(*parts) -> float:
    h = hashlib.blake2b("|".join(map(str, parts)).encode(), digest_size=16).digest()
    u1, u2 = struct.unpack("<QQ", h)
    u1 = (u1 + 1) / 2**64
    u2 = u2 / 2**64
    return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)


class World:
    compact_start = 1e9
    compact_len = 0.0
    compact_every = 1e9

    def __init__(self, path: str, maint_start: float, maint_len: float) -> None:
        with open(path) as fh:
            self.w = json.load(fh)
        self.t0 = time.monotonic()
        self.maint_start = maint_start
        self.maint_end = maint_start + maint_len
        self.reingest = set(self.w["reingest_projects"])

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def in_compaction(self) -> bool:
        t = self.elapsed() - self.compact_start
        return t >= 0 and (t % self.compact_every) < self.compact_len

    def in_maintenance(self) -> bool:
        return self.maint_start <= self.elapsed() < self.maint_end

    def version(self, project: str) -> int:
        if project in self.reingest and self.elapsed() < self.maint_end:
            return 1
        return 2

    def run(self, project: str, name: str) -> dict | None:
        p = self.w["projects"].get(project)
        if p is None:
            return None
        return p["runs"].get(name)

    def progress(self, r: dict) -> int:
        if r["state"] != "running":
            return r["step"]
        step = r["step"] + int(self.elapsed() * r["running_rate"])
        return min(r["total_steps"] - 50, step // 50 * 50)

    def logged_steps(self, project: str, r: dict, key: str) -> list[int]:
        every = 50 if key in ("train_loss", "grad_norm") else self.w["projects"][project]["eval_every"]
        last = self.progress(r)
        return list(range(0, last + 1, every))

    def value(self, project: str, name: str, r: dict, key: str, step: int, version: int) -> float:
        c = r["curve"]
        s = step
        if version == 1 and key in ("val_loss", "val_acc"):
            s = max(0, step - self.w["projects"][project]["eval_every"])
        z = _gauss(project, name, key, s)
        base = (1 + s / c["s0"]) ** (-c["alpha"])
        frac = s / r["total_steps"]
        if key == "train_loss":
            v = c["l_inf"] + c["amp"] * base + c["noise"] * z
        elif key == "val_loss":
            v = c["l_inf"] + c["gap"] + c["amp"] * base + c["overfit"] * frac * frac + 0.6 * c["noise"] * z
        elif key == "val_acc":
            v = c["acc_max"] - c["acc_amp"] * (1 + s / c["s0"]) ** (-0.8 * c["alpha"]) - 0.5 * c["overfit"] * frac * frac + 0.5 * c["noise"] * z
        else:
            v = c["g0"] * (1 + s / c["s0"]) ** (-0.3) + abs(c["noise"] * 12 * z)
        return round(v, 5)


POLICY = {"run": 300, "metric": 300, "history": 120, "not_found": 30}


class Stub:
    def __init__(self, world: World, private_log: str, seed: int, shed_rate: float = 0.0,
                 tail_p: float = 0.012, compact_mult: float = 5.0) -> None:
        self.world = world
        self.shed_rate = shed_rate
        self.tail_p = tail_p
        self.compact_mult = compact_mult
        self.rng = random.Random(seed)
        self.log = open(private_log, "a", buffering=1)

    async def _latency(self, base_ms: float, extra_ms: float = 0.0, heavy: bool = False) -> float:
        ms = (base_ms + extra_ms) * math.exp(self.rng.gauss(0, 0.45))
        if self.rng.random() < self.tail_p:
            ms *= self.rng.uniform(4, 12)
        if heavy and self.world.in_compaction():
            # background compaction: reads that touch series storage slow down
            ms *= self.compact_mult * math.exp(self.rng.gauss(0, 0.5))
        await asyncio.sleep(ms / 1000)
        return ms

    def _respond(self, request: web.Request, status: int, body: dict, cache: str, kind: str, project: str) -> web.Response:
        text = json.dumps(body)
        rid = request.headers.get("X-Request-Id", "")
        headers = {"Cache-Control": cache, "Vary": "X-Project", "X-Request-Id": rid}
        self.log.write(json.dumps({
            "ts": _ts(), "t": round(self.world.elapsed(), 3), "rid": rid,
            "project": project, "path": request.path_qs, "status": status, "kind": kind, "bytes": len(text),
            "cache": cache, "version": self.world.version(project) if project else None,
            "h": hashlib.sha1(text.encode()).hexdigest()[:16],
        }) + "\n")
        return web.Response(status=status, text=text, content_type="application/json", headers=headers)

    def _cache(self, r: dict, kind: str) -> str:
        if r["state"] == "running":
            return "no-store"
        return f"private, max-age={POLICY[kind]}"

    async def handle(self, request: web.Request) -> web.Response:
        project = request.headers.get("X-Project", "")
        parts = [p for p in request.path.split("/") if p]
        if self.world.in_maintenance():
            await self._latency(5)
            resp = self._respond(request, 503, {"error": "maintenance", "detail": "tracker is re-ingesting metrics"}, "no-store", "maint", project)
            resp.headers["Retry-After"] = "3"
            return resp
        if self.shed_rate and self.rng.random() < self.shed_rate:
            await self._latency(4)
            return self._respond(request, 429, {"error": "rate_limited"}, "no-store", "shed", project)
        if not project:
            return self._respond(request, 400, {"error": "missing X-Project"}, "no-store", "bad", project)
        if project not in self.world.w["projects"]:
            return self._respond(request, 404, {"error": "not_found", "detail": f"project {project}"}, "no-store", "not_found", project)
        if parts[:2] != ["v2", "runs"]:
            return self._respond(request, 404, {"error": "not_found"}, "no-store", "not_found", project)
        from urllib.parse import unquote
        if len(parts) == 2:
            return await self.list_runs(request, project)
        name = unquote(parts[2])
        r = self.world.run(project, name)
        if r is None:
            await self._latency(15)
            return self._respond(request, 404, {"error": "not_found", "detail": f"no run named {name}"}, f"private, max-age={POLICY['not_found']}", "not_found", project)
        if len(parts) == 3:
            return await self.get_run(request, project, name, r)
        if len(parts) == 5 and parts[3] == "metrics":
            return await self.get_metric(request, project, name, r, unquote(parts[4]))
        if len(parts) == 5 and parts[3] == "history":
            return await self.get_history(request, project, name, r, unquote(parts[4]))
        return self._respond(request, 404, {"error": "not_found"}, "no-store", "not_found", project)

    async def list_runs(self, request, project):
        p = self.world.w["projects"][project]
        tag = request.query.get("tag")
        state = request.query.get("state")
        limit = int(request.query.get("limit", 50))
        rows = []
        for name, r in sorted(p["runs"].items(), key=lambda kv: kv[1]["created_at"], reverse=True):
            if tag and tag not in r["tags"]:
                continue
            if state and r["state"] != state:
                continue
            rows.append({"name": name, "state": r["state"], "tags": r["tags"], "updated_at": self._updated(r)})
        await self._latency(35, len(rows) * 0.3)
        return self._respond(request, 200, {"runs": rows[:limit]}, "no-store", "list", project)

    def _updated(self, r):
        if r["state"] == "running":
            return _ts()[:19] + "Z"
        return r["created_at"]

    async def get_run(self, request, project, name, r):
        body = {
            "name": name, "state": r["state"], "step": self.world.progress(r), "total_steps": r["total_steps"],
            "tags": r["tags"], "config": r["config"], "created_at": r["created_at"], "updated_at": self._updated(r),
        }
        await self._latency(22)
        return self._respond(request, 200, body, self._cache(r, "run"), "run", project)

    async def get_metric(self, request, project, name, r, key):
        if key not in self.world.w["keys"]:
            return self._respond(request, 404, {"error": "not_found", "detail": f"no metric {key}"}, "no-store", "not_found", project)
        ver = self.world.version(project)
        steps = self.world.logged_steps(project, r, key)
        if "step" in request.query:
            want = int(request.query["step"])
            cand = [s for s in steps if s <= want]
            step = cand[-1] if cand else steps[0]
            body = {"key": key, "step": step, "value": self.world.value(project, name, r, key, step, ver)}
            await self._latency(25, heavy=True)
        else:
            agg = request.query.get("agg", "last")
            vals = [(self.world.value(project, name, r, key, s, ver), s) for s in steps]
            if agg == "min":
                v, s = min(vals)
            elif agg == "max":
                v, s = max(vals)
            else:
                v, s = vals[-1]
            body = {"key": key, "agg": agg, "step": s, "value": v}
            await self._latency(28, len(steps) * 0.01, heavy=True)
        return self._respond(request, 200, body, self._cache(r, "metric"), "metric", project)

    async def get_history(self, request, project, name, r, key):
        if key not in self.world.w["keys"]:
            return self._respond(request, 404, {"error": "not_found", "detail": f"no metric {key}"}, "no-store", "not_found", project)
        every = max(1, int(request.query.get("every", 500)))
        ver = self.world.version(project)
        steps = [s for s in self.world.logged_steps(project, r, key) if s % every == 0]
        points = [[s, self.world.value(project, name, r, key, s, ver)] for s in steps]
        await self._latency(40, len(points) * 0.35, heavy=True)
        return self._respond(request, 200, {"key": key, "every": every, "points": points}, self._cache(r, "history"), "history", project)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", default="authoring/world.json")
    ap.add_argument("--port", type=int, default=9300)
    ap.add_argument("--maint-start", type=float, default=900.0)
    ap.add_argument("--maint-len", type=float, default=100.0)
    ap.add_argument("--private-log", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--shed-rate", type=float, default=0.0, help="fraction of requests answered 429 (load shedding)")
    ap.add_argument("--tail-p", type=float, default=0.012)
    ap.add_argument("--compact-start", type=float, default=1e9)
    ap.add_argument("--compact-len", type=float, default=0.0)
    ap.add_argument("--compact-mult", type=float, default=5.0)
    ap.add_argument("--compact-every", type=float, default=1e9)
    args = ap.parse_args()
    world = World(args.world, args.maint_start, args.maint_len)
    world.compact_start, world.compact_len, world.compact_every = args.compact_start, args.compact_len, args.compact_every
    stub = Stub(world, args.private_log, args.seed, args.shed_rate, args.tail_p, args.compact_mult)
    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", stub.handle)
    web.run_app(app, host="127.0.0.1", port=args.port, access_log=None, print=None)


if __name__ == "__main__":
    main()
