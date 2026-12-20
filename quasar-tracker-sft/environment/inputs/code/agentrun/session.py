from __future__ import annotations

from typing import Any

from .config import JobConfig, PoolConfig
from .logutil import EventLog, Stopwatch, utc_now
from .teacher import PLANS
from .tools import call_tool
from .tracker_client import ClientRegistry

SYSTEM_PROMPT = (
    "You help ML researchers answer questions about their experiments using the experiment tracker. "
    "The current project is `{project}`; run names refer to runs in that project. "
    "Look values up with the tools instead of guessing, and say so when a run is still in progress."
)


async def run_session(
    spec: dict[str, Any],
    job: JobConfig,
    pool: PoolConfig,
    registry: ClientRegistry,
    log: EventLog,
    worker_id: int,
) -> dict[str, Any]:
    session_id = spec["qid"]
    project = spec["project"]
    tracker = registry.get(job.tracker_url, pool.http).scoped(project, session_id)
    seq = 0

    def on_retry(**info: Any) -> None:
        log.emit("http_retry", job=job.name, session=session_id, project=project, seq=seq, **info)

    tracker.on_retry = on_retry

    async def call(name: str, args: dict[str, Any]) -> tuple[Any, int]:
        nonlocal seq
        seq += 1
        sw = Stopwatch()
        started = utc_now()
        result, status = await call_tool(tracker, name, args)
        log.emit(
            "tool_call",
            job=job.name,
            session=session_id,
            project=project,
            seq=seq,
            tool=name,
            args=args,
            status=status,
            started=started,
            elapsed_ms=sw.ms(),
        )
        return result, status

    plan_cls = PLANS[job.kind]
    started = utc_now()
    log.emit("session_start", job=job.name, session=session_id, project=project, template=spec.get("template"))
    status = "ok"
    error = None
    transcript = None
    try:
        transcript = await plan_cls(spec, call).run()
    except Exception as exc:  # a crashed plan is logged and dropped from the export
        status = "failed"
        error = repr(exc)
    record = {
        "session": session_id,
        "job": job.name,
        "project": project,
        "template": spec.get("template"),
        "teacher": getattr(plan_cls, "version", job.teacher),
        "worker": worker_id,
        "started_at": started,
        "ended_at": utc_now(),
        "status": status,
        "error": error,
        "n_tool_calls": seq,
        "messages": [],
    }
    if transcript is not None and job.export:
        record["messages"] = [
            {"role": "system", "content": SYSTEM_PROMPT.format(project=project)},
            {"role": "user", "content": spec["question"]},
            *transcript.messages,
        ]
    log.emit("session_end", job=job.name, session=session_id, project=project, status=status, n_tool_calls=seq, error=error)
    return record
