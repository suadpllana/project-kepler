from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class EventLog:
    """Line-buffered JSONL event log, one file per worker process."""

    def __init__(self, path: str | Path, **static: Any) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._fh: TextIO = open(path, "a", buffering=1)
        self._static = static

    def emit(self, ev: str, **fields: Any) -> None:
        rec = {"ts": utc_now(), "ev": ev, **self._static, **fields}
        self._fh.write(json.dumps(rec, separators=(",", ":"), default=str) + "\n")

    def close(self) -> None:
        self._fh.close()


class Stopwatch:
    def __init__(self) -> None:
        self.t0 = time.perf_counter()

    def ms(self) -> float:
        return round((time.perf_counter() - self.t0) * 1000.0, 2)
