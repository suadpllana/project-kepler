from __future__ import annotations

import json
import multiprocessing as mp
import random
import time
import zlib
from pathlib import Path
from typing import Any

from .config import JobConfig, PoolConfig
from .worker import worker_main


def load_questions(path: str | Path) -> list[dict[str, Any]]:
    with open(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def release_schedule(jobs: list[JobConfig], seed: int = 0) -> list[tuple[float, str, dict[str, Any]]]:
    """Each job releases its questions at its own pace; the pool sees one merged stream."""
    rng = random.Random(seed)
    out = []
    for job in jobs:
        gap = 60.0 / job.dispatch_per_min
        t = rng.random() * gap
        for spec in load_questions(job.questions):
            out.append((t, job.name, spec))
            t += gap * rng.uniform(0.5, 1.5)
    out.sort(key=lambda x: x[0])
    return out


def lane_of(project: str, workers: int) -> int:
    return zlib.crc32(project.encode()) % workers


def run_pool(pool: PoolConfig, jobs: list[JobConfig], seed: int = 0) -> None:
    ctx = mp.get_context("fork")
    if pool.routing == "project":
        queues = [ctx.Queue(maxsize=pool.lane_depth) for _ in range(pool.workers)]
    else:
        shared = ctx.Queue(maxsize=pool.workers * pool.sessions_per_worker)
        queues = [shared] * pool.workers
    by_name = {j.name: j for j in jobs}
    procs = [ctx.Process(target=worker_main, args=(i, pool, by_name, queues[i]), daemon=False) for i in range(pool.workers)]
    for p in procs:
        p.start()
    schedule = release_schedule(jobs, seed)
    t0 = time.monotonic()
    for at, job_name, spec in schedule:
        delay = at - (time.monotonic() - t0)
        if delay > 0:
            time.sleep(delay)
        lane = lane_of(spec["project"], pool.workers) if pool.routing == "project" else 0
        queues[lane].put((job_name, spec))
    for q in queues:
        q.put(None)
    for p in procs:
        p.join()
