from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_job, load_pool
from .export import export
from .pool import run_pool


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="agentrun")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="run one or more jobs on the worker pool")
    c.add_argument("--pool", required=True)
    c.add_argument("--job", action="append", required=True)
    c.add_argument("--seed", type=int, default=0)

    e = sub.add_parser("export", help="build SFT examples from a job's session records")
    e.add_argument("--job", required=True)
    e.add_argument("--out", required=True)

    args = ap.parse_args(argv)
    if args.cmd == "collect":
        run_pool(load_pool(args.pool), [load_job(p) for p in args.job], seed=args.seed)
    elif args.cmd == "export":
        job = load_job(args.job)
        files = sorted((Path(job.out_dir) / job.name).glob("sessions-w*.jsonl"))
        counts = export(files, Path(args.out), job.max_tool_calls)
        print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
