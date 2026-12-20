"""The collection pool: one process per worker, fed from the release schedule."""
from __future__ import annotations

import multiprocessing as mp
import queue as queue_mod
import time
from typing import Any

from .config import JobConfig, PoolConfig
from .logutil import EventLog
from .scheduler import lane_of, release_schedule, summarize
from .worker import worker_main


class PoolRunner:
    def __init__(self, pool: PoolConfig, jobs: list[JobConfig], seed: int = 0) -> None:
        self.pool = pool
        self.jobs = jobs
        self.seed = seed
        self.ctx = mp.get_context("fork")
        self.log = EventLog(f"{pool.log_dir}/pool.jsonl", level="info", role="pool")

    def _queues(self) -> list[Any]:
        if self.pool.routing == "project":
            return [self.ctx.Queue(maxsize=self.pool.lane_depth) for _ in range(self.pool.workers)]
        shared = self.ctx.Queue(maxsize=self.pool.workers * self.pool.sessions_per_worker)
        return [shared] * self.pool.workers

    def _lane(self, job: str, spec: dict[str, Any], queues: list[Any], by_name: dict[str, JobConfig]) -> int:
        if self.pool.routing != "project":
            return 0
        if by_name[job].routing == "any":
            sizes = [q.qsize() for q in queues]
            low = min(sizes)
            self._rr = (getattr(self, "_rr", -1) + 1) % len(queues)
            for i in range(len(queues)):
                lane = (self._rr + i) % len(queues)
                if sizes[lane] == low:
                    return lane
        return lane_of(spec["project"], self.pool.workers)

    def run(self) -> dict[str, Any]:
        queues = self._queues()
        by_name = {j.name: j for j in self.jobs}
        procs = [
            self.ctx.Process(target=worker_main, args=(i, self.pool, by_name, queues[i]), daemon=False, name=f"worker-{i}")
            for i in range(self.pool.workers)
        ]
        for p in procs:
            p.start()
        schedule = release_schedule(self.jobs, self.seed)
        self.log.emit("pool_start", workers=self.pool.workers, routing=self.pool.routing, **summarize(schedule))
        t0 = time.monotonic()
        blocked_s = 0.0
        for rel in schedule:
            delay = rel.at_s - (time.monotonic() - t0)
            if delay > 0:
                time.sleep(delay)
            q = queues[self._lane(rel.job, rel.spec, queues, by_name)]
            try:
                q.put_nowait((rel.job, rel.spec))
            except queue_mod.Full:
                tb = time.monotonic()
                q.put((rel.job, rel.spec))
                blocked_s += time.monotonic() - tb
            dead = [p.name for p in procs if not p.is_alive()]
            if dead:
                self.log.emit("worker_died", level="warn", workers=dead)
        for q in {id(q): q for q in queues}.values():
            for _ in range(self.pool.workers if self.pool.routing != "project" else 1):
                q.put(None)
        for p in procs:
            p.join()
        result = {"elapsed_s": round(time.monotonic() - t0, 1), "blocked_s": round(blocked_s, 1),
                  "exit_codes": [p.exitcode for p in procs]}
        self.log.emit("pool_stop", **result)
        self.log.close()
        return result


def run_pool(pool: PoolConfig, jobs: list[JobConfig], seed: int = 0) -> dict[str, Any]:
    return PoolRunner(pool, jobs, seed).run()
