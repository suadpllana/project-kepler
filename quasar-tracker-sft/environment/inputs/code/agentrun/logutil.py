"""Structured event logs.

Each worker process writes one JSON object per line to its own file.  Every
event has ``ts`` (UTC, millisecond precision), ``ev`` (event name) and the
fields bound when the log was opened (the worker id).  Events below the
configured level are dropped; files are rotated by size so a long collection
cannot fill the disk.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

LEVELS = {"debug": 10, "info": 20, "warn": 30}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_ts(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


class EventLog:
    def __init__(self, path: str | Path, level: str = "info", rotate_mb: float = 512.0, **static: Any) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.min_level = LEVELS[level]
        self.rotate_bytes = int(rotate_mb * 1024 * 1024)
        self._static = static
        self._fh: TextIO = open(self.path, "a", buffering=1)
        self._written = self.path.stat().st_size
        self.counts: dict[str, int] = {}

    def emit(self, ev: str, level: str = "info", **fields: Any) -> None:
        if LEVELS.get(level, 20) < self.min_level:
            return
        rec = {"ts": utc_now(), "ev": ev, **self._static, **fields}
        if level != "info":
            rec["level"] = level
        line = json.dumps(rec, separators=(",", ":"), default=str) + "\n"
        self._fh.write(line)
        self._written += len(line)
        self.counts[ev] = self.counts.get(ev, 0) + 1
        if self._written >= self.rotate_bytes:
            self._rotate()

    def _rotate(self) -> None:
        self._fh.close()
        n = 1
        while self.path.with_suffix(f".{n}.jsonl").exists():
            n += 1
        os.rename(self.path, self.path.with_suffix(f".{n}.jsonl"))
        self._fh = open(self.path, "a", buffering=1)
        self._written = 0

    def close(self) -> None:
        self._fh.close()


class Stopwatch:
    def __init__(self) -> None:
        self.t0 = time.perf_counter()

    def ms(self) -> float:
        return round((time.perf_counter() - self.t0) * 1000.0, 2)

    def s(self) -> float:
        return time.perf_counter() - self.t0


def read_events(path: str | Path, ev: str | set[str] | None = None):
    """Iterate over the events in a log file (optionally only some event names)."""
    wanted = {ev} if isinstance(ev, str) else ev
    with open(path) as fh:
        for line in fh:
            if not line.strip():
                continue
            rec = json.loads(line)
            if wanted is None or rec.get("ev") in wanted:
                yield rec
