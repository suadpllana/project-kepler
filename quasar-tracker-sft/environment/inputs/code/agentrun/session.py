"""One collection session: a question, the teacher's plan, the tool calls it makes."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import JobConfig, PoolConfig
from .jobs import get_job_kind
from .logutil import EventLog, utc_now
from .tools import call_tool
from .tracker_client import ClientRegistry, TrackerUnavailable


@dataclass
class CallRecord:
    tool: str
    args: dict[str, Any]
    status: int
    rid: str
    attempts: int

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": self.args, "status": self.status, "rid": self.rid, "attempts": self.attempts}


@dataclass
class SessionResult:
    record: dict[str, Any]
    calls: list[CallRecord] = field(default_factory=list)


class ToolBudgetExceeded(RuntimeError):
    pass


async def run_session(
    spec: dict[str, Any],
    job: JobConfig,
    pool: PoolConfig,
    registry: ClientRegistry,
    log: EventLog,
    worker_id: int,
) -> SessionResult:
    session_id = spec["qid"]
    project = spec["project"]
    kind = get_job_kind(job.kind)
    tracker = registry.get(job.tracker_url, pool.http).scoped(project, session_id)
    calls: list[CallRecord] = []

    async def call(name: str, args: dict[str, Any]) -> tuple[Any, int]:
        if len(calls) >= job.max_tool_calls * 2:
            raise ToolBudgetExceeded(f"{len(calls)} tool calls")
        try:
            result, status = await call_tool(tracker, name, args)
        except TrackerUnavailable as exc:
            result, status = {"error": "tracker_error", "status": exc.status, "detail": exc.message}, exc.status
        info = tracker.last
        calls.append(CallRecord(name, args, status, info.rid, info.attempts))
        if status >= 500 or status == 400:
            log.emit("tool_error", job=job.name, session=session_id, project=project, tool=name, args=args,
                     status=status, detail=str(result.get("detail", ""))[:200], level="warn")
        return result, status

    started = utc_now()
    log.emit("session_start", job=job.name, session=session_id, project=project, template=spec.get("template"))
    status = "ok"
    error = None
    transcript = None
    plan = kind.make_plan(spec, call, job)
    try:
        transcript = await plan.run()
    except Exception as exc:  # a crashed plan is logged and dropped from the export
        status = "failed"
        error = repr(exc)[:300]
    record = {
        "session": session_id,
        "job": job.name,
        "project": project,
        "template": spec.get("template"),
        "teacher": getattr(plan, "version", job.teacher),
        "worker": worker_id,
        "started_at": started,
        "ended_at": utc_now(),
        "status": status,
        "error": error,
        "n_tool_calls": len(calls),
        "messages": [],
    }
    if transcript is not None and job.export:
        record["messages"] = [
            {"role": "system", "content": kind.system_prompt(project)},
            {"role": "user", "content": spec["question"]},
            *transcript.messages,
        ]
    summary = kind.summarize(spec, plan, transcript)
    if summary:
        record["summary"] = summary
    return SessionResult(record=record, calls=calls)
