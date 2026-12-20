"""Worker process: runs sessions from its queue on one asyncio loop.

Each worker has ``sessions_per_worker`` slots.  Session records are written
to ``<out_dir>/<job>/sessions-w<N>.jsonl`` in batches (one write and one
``session_end`` event per finished session every ``FLUSH_EVERY_S``), which
keeps the hot loop free of file I/O when many short sessions finish at once.
"""
from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
from pathlib import Path
from typing import Any, TextIO

from .config import JobConfig, PoolConfig
from .logutil import EventLog, Stopwatch
from .session import SessionResult, run_session
from .stats import Stats
from .tracker_client import ClientRegistry

FLUSH_EVERY_S = 5.0


def worker_main(worker_id: int, pool: PoolConfig, jobs: dict[str, JobConfig], queue: "mp.Queue") -> None:
    asyncio.run(Worker(worker_id, pool, jobs, queue).main())


class RecordBatcher:
    def __init__(self, log: EventLog, writers: dict[str, TextIO]) -> None:
        self.log = log
        self.writers = writers
        self.pending: list[tuple[str, SessionResult]] = []

    def add(self, job: str, result: SessionResult) -> None:
        self.pending.append((job, result))

    def flush(self) -> int:
        batch, self.pending = self.pending, []
        for job, result in batch:
            rec = result.record
            self.writers[job].write(json.dumps(rec, separators=(",", ":")) + "\n")
            fields: dict[str, Any] = {
                "job": job,
                "session": rec["session"],
                "project": rec["project"],
                "status": rec["status"],
                "n_tool_calls": rec["n_tool_calls"],
                "calls": [c.as_dict() for c in result.calls],
            }
            if rec.get("error"):
                fields["error"] = rec["error"]
            if rec.get("summary"):
                fields["summary"] = rec["summary"]
            self.log.emit("session_end", **fields)
        for fh in self.writers.values():
            fh.flush()
        return len(batch)


class Worker:
    def __init__(self, worker_id: int, pool: PoolConfig, jobs: dict[str, JobConfig], queue: "mp.Queue") -> None:
        self.id = worker_id
        self.pool = pool
        self.jobs = jobs
        self.queue = queue
        self.log = EventLog(Path(pool.log_dir) / f"worker-{worker_id}.jsonl", level=pool.log_level, worker=worker_id)
        self.registry = ClientRegistry(worker_id, emit=lambda ev, **f: self.log.emit(ev, level="debug", **f))
        self.stats = Stats()
        self.running: set[asyncio.Task] = set()

    async def _every(self, period: float, fn) -> None:
        while True:
            await asyncio.sleep(period)
            fn()

    def _report(self) -> None:
        self.log.emit("worker_stats", running=len(self.running), **self.stats.snapshot(reset=True),
                      clients=[{k: v for k, v in c.items() if k != "pool"} for c in self.registry.stats()])

    def _report_pools(self) -> None:
        for c in self.registry.stats():
            self.log.emit("pool_stats", level="debug", base_url=c["base_url"], **c["pool"])

    async def main(self) -> None:
        writers: dict[str, TextIO] = {}
        for name, job in self.jobs.items():
            out = Path(job.out_dir) / name
            out.mkdir(parents=True, exist_ok=True)
            writers[name] = open(out / f"sessions-w{self.id}.jsonl", "a")
        batcher = RecordBatcher(self.log, writers)
        sem = asyncio.Semaphore(self.pool.sessions_per_worker)
        loop = asyncio.get_running_loop()
        background = [
            asyncio.create_task(self._every(self.pool.stats_every_s, self._report)),
            asyncio.create_task(self._every(self.pool.pool_stats_every_s, self._report_pools)),
            asyncio.create_task(self._every(FLUSH_EVERY_S, batcher.flush)),
        ]
        self.log.emit("worker_start", slots=self.pool.sessions_per_worker, jobs=sorted(self.jobs),
                      http={k: v for k, v in self.pool.http.__dict__.items() if k not in ("token", "cache")})

        async def one(job: JobConfig, spec: dict[str, Any]) -> None:
            sw = Stopwatch()
            try:
                result = await run_session(spec, job, self.pool, self.registry, self.log, self.id)
                batcher.add(job.name, result)
                self.stats.incr(f"sessions.{job.name}.{result.record['status']}")
                self.stats.observe(f"session.{job.name}", sw.ms())
            except Exception as exc:  # noqa: BLE001 - one bad session must not take the worker down
                self.stats.incr(f"sessions.{job.name}.crashed")
                self.log.emit("session_crash", level="warn", job=job.name, session=spec.get("qid"), error=repr(exc)[:300])
            finally:
                sem.release()

        while True:
            await sem.acquire()
            item = await loop.run_in_executor(None, self.queue.get)
            if item is None:
                sem.release()
                break
            job_name, spec = item
            task = asyncio.create_task(one(self.jobs[job_name], spec))
            self.running.add(task)
            task.add_done_callback(self.running.discard)

        if self.running:
            await asyncio.gather(*self.running, return_exceptions=True)
        for t in background:
            t.cancel()
        batcher.flush()
        self._report()
        self._report_pools()
        self.log.emit("worker_stop", events=self.log.counts)
        await self.registry.aclose()
        for fh in writers.values():
            fh.close()
        self.log.close()
