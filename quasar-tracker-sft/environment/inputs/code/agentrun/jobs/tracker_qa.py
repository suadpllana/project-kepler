"""tracker-qa: questions researchers ask about their runs, answered by the planner teacher."""
from __future__ import annotations

from typing import Any

from ..teacher import Planner
from ..teacher.templates import TEMPLATES
from .base import CallFn, JobKind

SYSTEM_PROMPT = (
    "You help ML researchers answer questions about their experiments using the experiment tracker. "
    "The current project is `{project}`; run names refer to runs in that project. "
    "Look values up with the tools instead of guessing, and say so when a run is still in progress."
)


class TrackerQAKind(JobKind):
    name = "tracker_qa"

    def make_plan(self, spec: dict[str, Any], call: CallFn, job: Any) -> Planner:
        return Planner(spec, call)

    def system_prompt(self, project: str) -> str:
        return SYSTEM_PROMPT.format(project=project)

    def validate_spec(self, spec: dict[str, Any]) -> list[str]:
        problems = super().validate_spec(spec)
        if "question" not in spec:
            problems.append("missing question")
        tpl = TEMPLATES.get(spec.get("template", ""))
        if tpl is None:
            problems.append(f"unknown template {spec.get('template')!r}")
        else:
            problems.extend(tpl.check_slots(spec.get("slots", {})))
        return problems
