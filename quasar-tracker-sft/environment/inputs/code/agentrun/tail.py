"""Follow the runner logs while a collection is going.

    python -m agentrun.tail logs/runner --ev tool_error --ev session_crash
    python -m agentrun.tail logs/runner --session qa-00412 --from-start

Interleaves the workers' files by time as lines arrive and prints one
compact line per event.  Filters are ANDed across kinds and ORed within one
kind (two ``--ev`` means either event).
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, TextIO

SKIP_FIELDS = ("ts", "ev", "worker", "level")


@dataclass
class Filter:
    events: set[str] = field(default_factory=set)
    jobs: set[str] = field(default_factory=set)
    sessions: set[str] = field(default_factory=set)
    min_level: str = "debug"

    def match(self, rec: dict[str, Any]) -> bool:
        if self.events and rec.get("ev") not in self.events:
            return False
        if self.jobs and rec.get("job") not in self.jobs:
            return False
        if self.sessions and rec.get("session") not in self.sessions:
            return False
        order = {"debug": 0, "info": 1, "warn": 2}
        return order.get(rec.get("level", "info"), 1) >= order[self.min_level]


def fmt(rec: dict[str, Any], width: int = 220) -> str:
    rest = {k: v for k, v in rec.items() if k not in SKIP_FIELDS}
    body = json.dumps(rest, separators=(",", ":"), default=str)
    if len(body) > width:
        body = body[: width - 3] + "..."
    lvl = rec.get("level", "info")
    return f"{rec.get('ts', '?')} w{rec.get('worker', '?')} {lvl[0].upper()} {rec.get('ev', '?'):<14} {body}"


class Follower:
    """Tails every ``worker-*.jsonl`` in a directory, picking up files created later."""

    def __init__(self, log_dir: str | Path, from_start: bool = False) -> None:
        self.dir = Path(log_dir)
        self.from_start = from_start
        self.files: dict[Path, TextIO] = {}
        self.partial: dict[Path, str] = {}

    def _discover(self) -> None:
        for path in sorted(self.dir.glob("worker-*.jsonl")):
            if path in self.files:
                continue
            fh = open(path)
            if not self.from_start:
                fh.seek(0, 2)
            self.files[path] = fh

    def poll(self) -> list[dict[str, Any]]:
        self._discover()
        out = []
        for path, fh in self.files.items():
            chunk = fh.read()
            if not chunk:
                continue
            text = self.partial.pop(path, "") + chunk
            lines = text.split("\n")
            if lines[-1]:
                self.partial[path] = lines[-1]
            for line in lines[:-1]:
                if line.strip():
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        out.sort(key=lambda r: r.get("ts", ""))
        return out

    def follow(self, interval_s: float = 0.5, once: bool = False) -> Iterator[dict[str, Any]]:
        while True:
            yield from self.poll()
            if once:
                return
            time.sleep(interval_s)

    def close(self) -> None:
        for fh in self.files.values():
            fh.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="agentrun.tail")
    ap.add_argument("log_dir", nargs="?", default="logs/runner")
    ap.add_argument("--ev", action="append", default=[])
    ap.add_argument("--job", action="append", default=[])
    ap.add_argument("--session", action="append", default=[])
    ap.add_argument("--level", default="debug", choices=["debug", "info", "warn"])
    ap.add_argument("--from-start", action="store_true")
    ap.add_argument("--once", action="store_true", help="print what is there and exit")
    args = ap.parse_args()
    flt = Filter(set(args.ev), set(args.job), set(args.session), args.level)
    follower = Follower(args.log_dir, from_start=args.from_start or args.once)
    try:
        for rec in follower.follow(once=args.once):
            if flt.match(rec):
                print(fmt(rec), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        follower.close()


if __name__ == "__main__":
    main()
