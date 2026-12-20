"""Question files: one JSON object per line, checked before a collection starts."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .jobs import get_job_kind


class QuestionFileError(ValueError):
    pass


def load_questions(path: str | Path) -> list[dict[str, Any]]:
    out = []
    with open(path) as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise QuestionFileError(f"{path}:{n}: {exc}") from exc
    return out


def check_questions(specs: Iterable[dict[str, Any]], kind: str) -> list[str]:
    """Problems found in a job's questions (empty list: good to go)."""
    job_kind = get_job_kind(kind)
    problems: list[str] = []
    seen: Counter[str] = Counter()
    for spec in specs:
        qid = spec.get("qid", "?")
        seen[qid] += 1
        for p in job_kind.validate_spec(spec):
            problems.append(f"{qid}: {p}")
    problems.extend(f"{qid}: duplicate id ({n}x)" for qid, n in seen.items() if n > 1)
    return problems


def describe(specs: list[dict[str, Any]]) -> dict[str, Any]:
    by_template = Counter(s.get("template") for s in specs)
    by_project = Counter(s.get("project") for s in specs)
    return {"questions": len(specs), "templates": dict(by_template.most_common()),
            "projects": len(by_project), "max_per_project": max(by_project.values()) if by_project else 0}
