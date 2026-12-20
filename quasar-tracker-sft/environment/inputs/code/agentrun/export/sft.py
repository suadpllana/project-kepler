"""Turn collected sessions into SFT examples (one JSON file per example)."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Iterable

from ..tools import TOOLSET_VERSION, TRACKER_TOOLS
from .filters import keep


def _render_tool_content(content: Any) -> str:
    return json.dumps(content, separators=(", ", ": "))


def to_example(record: dict[str, Any]) -> dict[str, Any]:
    messages = []
    for m in record["messages"]:
        m = dict(m)
        if m["role"] == "tool":
            m["content"] = _render_tool_content(m["content"])
        messages.append(m)
    return {
        "id": uuid.uuid4().hex[:12],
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


def export(session_files: Iterable[Path], out_dir: Path, max_tool_calls: int) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for rec in iter_records(session_files):
        ok, why = keep(rec, max_tool_calls)
        counts[why] = counts.get(why, 0) + 1
        if not ok:
            continue
        ex = to_example(rec)
        with open(out_dir / f"{ex['id']}.json", "w") as fh:
            json.dump(ex, fh, indent=1)
    return counts
