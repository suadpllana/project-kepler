from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
from pathlib import Path
from typing import Any

from .config import JobConfig, PoolConfig
from .logutil import EventLog
from .session import run_session
from .tracker_client import ClientRegistry


def worker_main(worker_id: int, pool: PoolConfig, jobs: dict[str, JobConfig], queue: "mp.Queue") -> None:
    asyncio.run(_amain(worker_id, pool, jobs, queue))


async def _stats_loop(log: EventLog, registry: ClientRegistry, every_s: float) -> None:
    while True:
        await asyncio.sleep(every_s)
        log.emit("client_stats", clients=registry.stats())


async def _amain(worker_id: int, pool: PoolConfig, jobs: dict[str, JobConfig], queue: "mp.Queue") -> None:
    log = EventLog(Path(pool.log_dir) / f"worker-{worker_id}.jsonl", worker=worker_id)
    registry = ClientRegistry(worker_id)
    writers: dict[str, Any] = {}
    for name, job in jobs.items():
        out = Path(job.out_dir) / name
        out.mkdir(parents=True, exist_ok=True)
        writers[name] = open(out / f"sessions-w{worker_id}.jsonl", "a", buffering=1)

    sem = asyncio.Semaphore(pool.sessions_per_worker)
    loop = asyncio.get_running_loop()
    running: set[asyncio.Task] = set()
    stats = asyncio.create_task(_stats_loop(log, registry, pool.stats_every_s))
    log.emit("worker_start", slots=pool.sessions_per_worker, jobs=sorted(jobs))

    async def one(job: JobConfig, spec: dict[str, Any]) -> None:
        try:
            record = await run_session(spec, job, pool, registry, log, worker_id)
            writers[job.name].write(json.dumps(record, separators=(",", ":")) + "\n")
        finally:
            sem.release()

    while True:
        await sem.acquire()
        item = await loop.run_in_executor(None, queue.get)
        if item is None:
            sem.release()
            break
        job_name, spec = item
        task = asyncio.create_task(one(jobs[job_name], spec))
        running.add(task)
        task.add_done_callback(running.discard)

    if running:
        await asyncio.gather(*running, return_exceptions=True)
    stats.cancel()
    log.emit("client_stats", clients=registry.stats())
    log.emit("worker_stop")
    await registry.aclose()
    for fh in writers.values():
        fh.close()
    log.close()
