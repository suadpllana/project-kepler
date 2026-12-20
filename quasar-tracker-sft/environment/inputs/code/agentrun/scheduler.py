"""When each question is released to the pool.

Every job releases its questions at its own pace (``dispatch_per_min``, with
jitter so jobs do not lock step), and the pool sees one merged stream.  With
project routing, each question goes to its project's lane.
"""
from __future__ import annotations

import random
import zlib
from dataclasses import dataclass
from typing import Any

from .config import JobConfig
from .questions import load_questions


@dataclass(order=True)
class Release:
    at_s: float
    job: str
    spec: dict[str, Any]


def lane_of(project: str, workers: int) -> int:
    return zlib.crc32(project.encode()) % workers


def job_schedule(job: JobConfig, rng: random.Random, specs: list[dict[str, Any]] | None = None) -> list[Release]:
    gap = 60.0 / job.dispatch_per_min
    t = rng.random() * gap
    out = []
    for spec in specs if specs is not None else load_questions(job.questions):
        out.append(Release(t, job.name, spec))
        t += gap * rng.uniform(0.5, 1.5)
    return out


def release_schedule(jobs: list[JobConfig], seed: int = 0) -> list[Release]:
    rng = random.Random(seed)
    merged: list[Release] = []
    for job in jobs:
        merged.extend(job_schedule(job, rng))
    merged.sort(key=lambda r: r.at_s)
    return merged


def summarize(schedule: list[Release]) -> dict[str, Any]:
    if not schedule:
        return {"releases": 0}
    per_job: dict[str, int] = {}
    for r in schedule:
        per_job[r.job] = per_job.get(r.job, 0) + 1
    return {"releases": len(schedule), "span_s": round(schedule[-1].at_s, 1), "per_job": per_job}
