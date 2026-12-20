"""agentrun command line.

    agentrun collect --pool configs/pool.yaml --job configs/tracker_qa.yaml --job configs/evalbot_regression.yaml
    agentrun export --job configs/tracker_qa.yaml --out exports/tracker-qa
    agentrun check-questions --job configs/tracker_qa.yaml
    agentrun preflight --pool configs/pool.yaml --job configs/tracker_qa.yaml
    agentrun summarize --log-dir logs/runner
    agentrun inspect-export exports/tracker-qa --show 3
    agentrun replay --pool configs/pool.yaml --job configs/tracker_qa.yaml --session qa-00412
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_job, load_pool
from .export import export
from .export.inspect import render, sample, summarize_export
from .health import preflight
from .pool import run_pool
from .questions import check_questions, describe, load_questions
from .replay import replay
from .report import build_report, per_minute


def _collect(args: argparse.Namespace) -> int:
    pool = load_pool(args.pool)
    jobs = [load_job(p) for p in args.job]
    for job in jobs:
        problems = check_questions(load_questions(job.questions), job.kind)
        if problems:
            print(f"{job.name}: {len(problems)} problems in {job.questions}, first: {problems[0]}", file=sys.stderr)
            return 2
    result = run_pool(pool, jobs, seed=args.seed)
    print(json.dumps(result))
    return 0


def _export(args: argparse.Namespace) -> int:
    job = load_job(args.job)
    if not job.export:
        print(f"{job.name} is not an export job", file=sys.stderr)
        return 2
    files = sorted((Path(job.out_dir) / job.name).glob("sessions-w*.jsonl"))
    counts = export(files, Path(args.out), job.max_tool_calls, salt=args.salt, val_fraction=args.val_fraction, job=job.name)
    print(json.dumps(counts, indent=1))
    return 0


def _check(args: argparse.Namespace) -> int:
    job = load_job(args.job)
    specs = load_questions(job.questions)
    problems = check_questions(specs, job.kind)
    print(json.dumps(describe(specs), indent=1))
    for p in problems[:50]:
        print(p)
    return 1 if problems else 0


def _summarize(args: argparse.Namespace) -> int:
    rep = build_report(args.log_dir).as_dict()
    if args.per_minute:
        rep["sessions_per_minute"] = per_minute(args.log_dir)
    print(json.dumps(rep, indent=1))
    return 0


def _preflight(args: argparse.Namespace) -> int:
    pool = load_pool(args.pool)
    jobs = [load_job(p) for p in args.job]
    checks = preflight(pool, jobs, online=not args.offline)
    for c in checks:
        print(c.line())
    return 0 if all(c.ok for c in checks) else 1


def _inspect(args: argparse.Namespace) -> int:
    summary = summarize_export(args.export_dir)
    print(json.dumps(summary.as_dict(), indent=1))
    for p in summary.problems[:20]:
        print("problem:", p)
    for ex in sample(args.export_dir, args.show, seed=args.seed, template=args.template):
        print()
        print(render(ex))
    return 1 if summary.problems else 0


def _replay(args: argparse.Namespace) -> int:
    res = replay(load_job(args.job), load_pool(args.pool), args.session)
    if res is None:
        print(f"no record for session {args.session}", file=sys.stderr)
        return 2
    print(json.dumps(res.as_dict(), indent=1))
    return 1 if res.differ else 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="agentrun")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="run one or more jobs on the worker pool")
    c.add_argument("--pool", required=True)
    c.add_argument("--job", action="append", required=True)
    c.add_argument("--seed", type=int, default=0)
    c.set_defaults(fn=_collect)

    e = sub.add_parser("export", help="build SFT examples from a job's session records")
    e.add_argument("--job", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--salt", default="")
    e.add_argument("--val-fraction", type=float, default=0.0)
    e.set_defaults(fn=_export)

    q = sub.add_parser("check-questions", help="validate a job's question file")
    q.add_argument("--job", required=True)
    q.set_defaults(fn=_check)

    s = sub.add_parser("summarize", help="collection report from the runner logs")
    s.add_argument("--log-dir", default="logs/runner")
    s.add_argument("--per-minute", action="store_true", help="also print finished sessions per minute")
    s.set_defaults(fn=_summarize)

    p = sub.add_parser("preflight", help="check configs, questions, disk, proxy and tracker before a collection")
    p.add_argument("--pool", required=True)
    p.add_argument("--job", action="append", required=True)
    p.add_argument("--offline", action="store_true", help="skip the proxy and tracker checks")
    p.set_defaults(fn=_preflight)

    i = sub.add_parser("inspect-export", help="counts, format check and sample examples for an export")
    i.add_argument("export_dir")
    i.add_argument("--show", type=int, default=0)
    i.add_argument("--template")
    i.add_argument("--seed", type=int, default=0)
    i.set_defaults(fn=_inspect)

    r = sub.add_parser("replay", help="re-issue a recorded session's tool calls and diff the results")
    r.add_argument("--pool", required=True)
    r.add_argument("--job", required=True)
    r.add_argument("--session", required=True)
    r.set_defaults(fn=_replay)

    args = ap.parse_args(argv)
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
