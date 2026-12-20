"""Preflight checks before a collection starts.

``agentrun preflight --pool ... --job ...`` runs these and exits non-zero if
any check fails.  They catch the mistakes that otherwise surface an hour
into a run: a proxy that is not up, a token the tracker rejects, a question
file pointing at projects the tracker does not have, a full disk.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ConfigError, JobConfig, PoolConfig
from .net.connpool import ConnectError, ConnectionPool, PoolLimits, ReadTimeout
from .net.http11 import Headers, Request
from .net.url import URL, build_url, parse_base
from .questions import check_questions, load_questions

MIN_FREE_GB = 5.0


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        return f"[{'ok' if self.ok else 'FAIL'}] {self.name}{': ' + self.detail if self.detail else ''}"


def check_configs(pool: PoolConfig, jobs: list[JobConfig]) -> list[Check]:
    out = []
    try:
        pool.validate()
        out.append(Check("pool config", True))
    except ConfigError as exc:
        out.append(Check("pool config", False, str(exc)))
    for job in jobs:
        try:
            job.validate()
            out.append(Check(f"job {job.name}", True))
        except ConfigError as exc:
            out.append(Check(f"job {job.name}", False, str(exc)))
    rate = sum(j.dispatch_per_min for j in jobs)
    slots = pool.workers * pool.sessions_per_worker
    out.append(Check("dispatch vs slots", True, f"{rate:g} sessions/min over {slots} slots"))
    return out


def check_questions_files(jobs: list[JobConfig]) -> tuple[list[Check], set[str]]:
    out, projects = [], set()
    for job in jobs:
        path = Path(job.questions)
        if not path.exists():
            out.append(Check(f"questions {job.name}", False, f"{path} does not exist"))
            continue
        specs = load_questions(path)
        problems = check_questions(specs, job.kind)
        projects.update(s["project"] for s in specs if "project" in s)
        detail = f"{len(specs)} questions" + (f", {len(problems)} problems, first: {problems[0]}" if problems else "")
        out.append(Check(f"questions {job.name}", not problems, detail))
    return out, projects


def check_disk(paths: list[str]) -> list[Check]:
    out = []
    for p in sorted(set(paths)):
        target = Path(p)
        while not target.exists() and target != target.parent:
            target = target.parent
        free_gb = shutil.disk_usage(target).free / 1e9
        out.append(Check(f"disk {p}", free_gb >= MIN_FREE_GB, f"{free_gb:.1f} GB free"))
    return out


async def _get(pool: ConnectionPool, base: URL, path: str, headers: dict[str, str], params=None) -> tuple[int, Any]:
    url = build_url(base, path, params)
    resp = await pool.request(Request("GET", url.target, url.authority, Headers(headers)))
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - only used for the detail text
        body = resp.text[:120]
    return resp.status, body


async def check_tracker(pool_cfg: PoolConfig, base_url: str, projects: set[str], sample: int = 5) -> list[Check]:
    """Proxy status page, then one cheap listing per sampled project through the proxy."""
    http = pool_cfg.http
    base = parse_base(base_url)
    pool = ConnectionPool(base, PoolLimits(max_connections=2, connect_timeout_s=http.connect_timeout_s,
                                           read_timeout_s=max(http.read_timeout_s, 10.0)))
    out: list[Check] = []
    headers = {"Authorization": f"Bearer {http.token}", "Accept": "application/json", "User-Agent": "agentrun-preflight"}
    try:
        try:
            root = URL(base.scheme, base.host, base.port, "")
            st, body = await _get(pool, root, "/-/status", headers)
            out.append(Check("egress proxy", st == 200, json.dumps(body)[:120] if st == 200 else f"status {st}"))
        except (ConnectError, ReadTimeout, OSError) as exc:
            out.append(Check("egress proxy", False, repr(exc)))
            return out
        for project in sorted(projects)[:sample]:
            try:
                st, body = await _get(pool, base, "/v2/runs", {**headers, "X-Project": project}, {"limit": 1})
            except (ConnectError, ReadTimeout, OSError) as exc:
                out.append(Check(f"tracker {project}", False, repr(exc)))
                continue
            if st == 200:
                out.append(Check(f"tracker {project}", True))
            elif st in (401, 403):
                out.append(Check(f"tracker {project}", False, "token rejected"))
                break
            else:
                out.append(Check(f"tracker {project}", st == 429, f"status {st}"))
    finally:
        await pool.aclose()
    return out


def preflight(pool: PoolConfig, jobs: list[JobConfig], online: bool = True) -> list[Check]:
    checks = check_configs(pool, jobs)
    q_checks, projects = check_questions_files(jobs)
    checks += q_checks
    checks += check_disk([pool.log_dir] + [j.out_dir for j in jobs])
    if online:
        bases = sorted({j.tracker_url for j in jobs})
        for base in bases:
            checks += asyncio.run(check_tracker(pool, base, projects))
    return checks
