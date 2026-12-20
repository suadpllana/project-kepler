"""Re-run a recorded session's tool calls and compare the results.

    agentrun replay --job configs/tracker_qa.yaml --pool configs/pool.yaml --session qa-00412

Looks the session up in the job's session records, issues every tool call
of its transcript again against the tracker (fresh client, no cache) and
prints the calls whose result differs from what was recorded.  Useful when
a reviewer flags an example: if a finished run's data now differs from the
transcript, the tracker changed (re-ingest) or the session read something
it should not have.

Results for runs that were still ``running`` at collection time are
expected to differ and are reported separately.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .config import CacheConfig, JobConfig, PoolConfig
from .tools import call_tool
from .tracker_client import ClientRegistry


@dataclass
class CallDiff:
    call_id: str
    tool: str
    args: dict[str, Any]
    recorded: Any
    now: Any
    status: int

    def as_dict(self) -> dict[str, Any]:
        return {"call": self.call_id, "tool": self.tool, "args": self.args, "status": self.status,
                "recorded": self.recorded, "now": self.now}


@dataclass
class ReplayResult:
    session: str
    project: str
    calls: int = 0
    same: int = 0
    differ: list[CallDiff] = field(default_factory=list)
    running: list[CallDiff] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"session": self.session, "project": self.project, "calls": self.calls, "same": self.same,
                "differ": [d.as_dict() for d in self.differ], "differ_running": [d.as_dict() for d in self.running]}


def find_record(files: Iterable[Path], session: str) -> dict[str, Any] | None:
    needle = f'"session":"{session}"'
    for path in files:
        with open(path) as fh:
            for line in fh:
                if needle in line:
                    rec = json.loads(line)
                    if rec.get("session") == session:
                        return rec
    return None


def tool_calls(record: dict[str, Any]) -> list[tuple[str, str, dict[str, Any], Any]]:
    """(call id, tool, arguments, recorded result) in transcript order."""
    results = {m.get("tool_call_id"): m.get("content") for m in record.get("messages") or () if m.get("role") == "tool"}
    out = []
    for m in record.get("messages") or ():
        for c in m.get("tool_calls") or ():
            out.append((c["id"], c["name"], c.get("arguments") or {}, results.get(c["id"])))
    return out


def _running_runs(record: dict[str, Any]) -> set[str]:
    """Runs the transcript saw in state ``running``."""
    names: set[str] = set()
    calls = {c["id"]: c for m in record.get("messages") or () for c in m.get("tool_calls") or ()}
    for m in record.get("messages") or ():
        if m.get("role") != "tool" or not isinstance(m.get("content"), dict):
            continue
        content = m["content"]
        call = calls.get(m.get("tool_call_id")) or {}
        if content.get("state") == "running":
            names.add((call.get("arguments") or {}).get("run", ""))
        for row in content.get("runs") or ():
            if isinstance(row, dict) and row.get("state") == "running":
                names.add(row.get("name", ""))
    names.discard("")
    return names


async def replay_record(record: dict[str, Any], job: JobConfig, pool: PoolConfig) -> ReplayResult:
    http = pool.http
    http.cache = CacheConfig(enabled=False)
    registry = ClientRegistry(worker_id=-1)
    tracker = registry.get(job.tracker_url, http).scoped(record["project"], f"replay-{record['session']}")
    res = ReplayResult(record["session"], record["project"])
    running = _running_runs(record)
    try:
        for cid, tool, args, recorded in tool_calls(record):
            now, status = await call_tool(tracker, tool, args)
            res.calls += 1
            if now == recorded:
                res.same += 1
                continue
            diff = CallDiff(cid, tool, args, recorded, now, status)
            (res.running if args.get("run") in running or tool == "list_runs" else res.differ).append(diff)
    finally:
        await registry.aclose()
    return res


def replay(job: JobConfig, pool: PoolConfig, session: str) -> ReplayResult | None:
    files = sorted((Path(job.out_dir) / job.name).glob("sessions-w*.jsonl"))
    record = find_record(files, session)
    if record is None:
        return None
    if not record.get("messages"):
        raise ValueError(f"{session}: the record has no transcript (job {job.name} does not keep messages)")
    return asyncio.run(replay_record(record, job, pool))
