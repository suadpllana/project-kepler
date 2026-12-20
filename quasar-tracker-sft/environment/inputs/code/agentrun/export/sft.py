"""Turn collected sessions into SFT examples (one JSON file per example)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from ..tools import TOOLSET_VERSION, TRACKER_TOOLS
from .dedup import Deduper
from .filters import keep
from .manifest import Manifest
from .split import split_of
from .tokens import estimate_example


def _render_tool_content(content: Any) -> str:
    return json.dumps(content, separators=(", ", ": "))


def example_id(record: dict[str, Any], salt: str) -> str:
    return hashlib.sha256(f"{salt}:{record['job']}:{record['session']}".encode()).hexdigest()[:12]


def to_example(record: dict[str, Any], salt: str = "") -> dict[str, Any]:
    messages = []
    for m in record["messages"]:
        m = dict(m)
        if m["role"] == "tool":
            m["content"] = _render_tool_content(m["content"])
        messages.append(m)
    return {
        "id": example_id(record, salt),
        "source": {
            "job": record["job"],
            "session": record["session"],
            "project": record["project"],
            "template": record["template"],
            "teacher": record["teacher"],
        },
        "toolset": TOOLSET_VERSION,
        "tools": TRACKER_TOOLS,
        "messages": messages,
    }


def iter_records(paths: Iterable[Path]) -> Iterable[dict[str, Any]]:
    for p in paths:
        with open(p) as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def export(session_files: Iterable[Path], out_dir: Path, max_tool_calls: int, salt: str = "",
           val_fraction: float = 0.0, job: str = "") -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(job=job, toolset=TOOLSET_VERSION)
    dedup = Deduper()
    for rec in iter_records(session_files):
        ok, why = keep(rec, max_tool_calls, TRACKER_TOOLS)
        if ok and not dedup.first_time(rec):
            ok, why = False, "duplicate"
        manifest.reasons[why] += 1
        if not ok:
            continue
        ex = to_example(rec, salt)
        split = split_of(rec["project"], val_fraction) if val_fraction else "train"
        manifest.add(ex, split, estimate_example(ex["messages"], ex["tools"]))
        target = out_dir if split == "train" else out_dir / "val"
        target.mkdir(parents=True, exist_ok=True)
        with open(target / f"{ex['id']}.json", "w") as fh:
            json.dump(ex, fh, indent=1)
    manifest.write(out_dir)
    return dict(manifest.reasons)
