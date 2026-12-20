from __future__ import annotations

from typing import Any, Awaitable, Callable, Protocol

CallFn = Callable[[str, dict[str, Any]], Awaitable[tuple[Any, int]]]


class Plan(Protocol):
    version: str

    async def run(self) -> Any: ...


class JobKind:
    """Hooks a job kind provides to the session runner."""

    name = "base"

    def make_plan(self, spec: dict[str, Any], call: CallFn, job: Any) -> Plan:
        raise NotImplementedError

    def system_prompt(self, project: str) -> str:
        return ""

    def summarize(self, spec: dict[str, Any], plan: Plan, transcript: Any) -> dict[str, Any] | None:
        return None

    def validate_spec(self, spec: dict[str, Any]) -> list[str]:
        problems = []
        for key in ("qid", "project", "template", "slots"):
            if key not in spec:
                problems.append(f"missing {key}")
        return problems
