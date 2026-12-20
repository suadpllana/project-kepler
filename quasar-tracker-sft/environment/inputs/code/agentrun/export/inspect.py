"""Look at an export before it goes to training.

``agentrun inspect-export exports/tracker-qa`` prints the counts the data
review asks for (examples per split, template and project; tool calls per
example; estimated tokens), checks every file against the export format,
and can print a few examples as plain text for reading.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from ..tools import TOOLSET_VERSION
from .tokens import estimate_example

REQUIRED_KEYS = ("id", "source", "toolset", "tools", "messages")
ROLES = ("system", "user", "assistant", "tool")


@dataclass
class ExportSummary:
    examples: int = 0
    splits: Counter = field(default_factory=Counter)
    templates: Counter = field(default_factory=Counter)
    projects: Counter = field(default_factory=Counter)
    tool_calls: Counter = field(default_factory=Counter)
    tools_used: Counter = field(default_factory=Counter)
    tokens: list[int] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        toks = sorted(self.tokens)

        def q(p: float) -> int:
            return toks[min(len(toks) - 1, int(p * len(toks)))] if toks else 0

        return {
            "examples": self.examples,
            "splits": dict(self.splits),
            "templates": dict(self.templates.most_common()),
            "projects": len(self.projects),
            "max_per_project": max(self.projects.values()) if self.projects else 0,
            "tool_calls_per_example": {str(k): v for k, v in sorted(self.tool_calls.items())},
            "tools_used": dict(self.tools_used.most_common()),
            "tokens": {"p50": q(0.5), "p90": q(0.9), "max": toks[-1] if toks else 0, "total": sum(toks)},
            "problems": len(self.problems),
        }


def iter_examples(export_dir: str | Path) -> Iterator[tuple[str, Path, dict[str, Any]]]:
    root = Path(export_dir)
    for split, folder in (("train", root), ("val", root / "val")):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            if path.name == "manifest.json":
                continue
            with open(path) as fh:
                yield split, path, json.load(fh)


def check_example(ex: dict[str, Any]) -> list[str]:
    """Format problems in one example (empty list: fine)."""
    out = [f"missing {k}" for k in REQUIRED_KEYS if k not in ex]
    if out:
        return out
    if ex["toolset"] != TOOLSET_VERSION:
        out.append(f"toolset {ex['toolset']} != {TOOLSET_VERSION}")
    msgs = ex["messages"]
    if not msgs or msgs[0].get("role") != "system":
        out.append("does not start with a system message")
    pending: set[str] = set()
    for i, m in enumerate(msgs):
        role = m.get("role")
        if role not in ROLES:
            out.append(f"message {i}: unknown role {role!r}")
            continue
        if role == "assistant":
            for call in m.get("tool_calls") or ():
                if "id" not in call or "name" not in call:
                    out.append(f"message {i}: tool call without id or name")
                    continue
                pending.add(call["id"])
        elif role == "tool":
            cid = m.get("tool_call_id")
            if cid not in pending:
                out.append(f"message {i}: tool result for unknown call {cid!r}")
            pending.discard(cid)
            if not isinstance(m.get("content"), str):
                out.append(f"message {i}: tool content is not rendered text")
    if pending:
        out.append(f"{len(pending)} tool calls without a result")
    last = msgs[-1] if msgs else {}
    if last.get("role") != "assistant" or last.get("tool_calls"):
        out.append("does not end with a final assistant answer")
    return out


def summarize_export(export_dir: str | Path) -> ExportSummary:
    s = ExportSummary()
    for split, path, ex in iter_examples(export_dir):
        s.examples += 1
        s.splits[split] += 1
        src = ex.get("source") or {}
        s.templates[src.get("template")] += 1
        s.projects[src.get("project")] += 1
        n_calls = 0
        for m in ex.get("messages") or ():
            for call in m.get("tool_calls") or ():
                n_calls += 1
                s.tools_used[call.get("name")] += 1
        s.tool_calls[n_calls] += 1
        s.tokens.append(estimate_example(ex.get("messages") or [], ex.get("tools")))
        s.problems.extend(f"{path.name}: {p}" for p in check_example(ex))
    return s


def render(ex: dict[str, Any], width: int = 160) -> str:
    """Plain-text rendering of one example for reading in a terminal."""
    lines = [f"== {ex.get('id')}  {json.dumps(ex.get('source'))}"]
    for m in ex.get("messages") or ():
        role = m.get("role")
        if role == "system":
            lines.append("[system] " + str(m.get("content"))[:width] + " ...")
            continue
        if role == "tool":
            lines.append(f"  <- {m.get('tool_call_id')}: {str(m.get('content'))[:width]}")
            continue
        if m.get("content"):
            lines.append(f"[{role}] {m['content']}")
        for call in m.get("tool_calls") or ():
            lines.append(f"  -> {call.get('id')} {call.get('name')}({json.dumps(call.get('arguments'))})")
    return "\n".join(lines)


def sample(export_dir: str | Path, n: int, seed: int = 0, template: str | None = None) -> list[dict[str, Any]]:
    pool = [ex for _, _, ex in iter_examples(export_dir)
            if template is None or (ex.get("source") or {}).get("template") == template]
    rng = random.Random(seed)
    return rng.sample(pool, min(n, len(pool)))
