"""Question templates the tracker-qa teacher knows how to answer.

Each template names the slots its questions fill and the tools its plan may
call.  Question files are checked against this table before a collection
starts (``agentrun check-questions``), so a typo in a slot name fails early
instead of crashing sessions halfway through the night.
"""
from __future__ import annotations

from dataclasses import dataclass, field

METRIC_KEYS = ("train_loss", "val_loss", "val_acc", "grad_norm", "lr")


@dataclass(frozen=True)
class Template:
    name: str
    slots: tuple[str, ...]
    tools: tuple[str, ...]
    description: str
    optional: tuple[str, ...] = field(default=())

    def check_slots(self, slots: dict) -> list[str]:
        problems = []
        for s in self.slots:
            if s not in slots:
                problems.append(f"{self.name}: missing slot {s}")
        extra = set(slots) - set(self.slots) - set(self.optional)
        if extra:
            problems.append(f"{self.name}: unexpected slots {sorted(extra)}")
        if "key" in slots and slots["key"] not in METRIC_KEYS:
            problems.append(f"{self.name}: unknown metric {slots['key']!r}")
        if "step" in slots:
            try:
                if int(slots["step"]) < 0:
                    problems.append(f"{self.name}: negative step")
            except (TypeError, ValueError):
                problems.append(f"{self.name}: step is not an integer")
        return problems


TEMPLATES: dict[str, Template] = {
    t.name: t
    for t in [
        Template("best_of_tag", ("tag", "key"), ("list_runs", "get_metric"),
                 "rank the runs carrying a tag by the final value of a metric"),
        Template("run_config", ("run",), ("get_run",),
                 "learning rate, batch size and completion state of one run"),
        Template("curve_summary", ("run", "key"), ("get_run", "get_history"),
                 "describe how a metric evolved over a run"),
        Template("metric_at_step", ("run", "key", "step"), ("get_run", "get_metric"),
                 "the value of a metric at a given step"),
        Template("compare_two", ("a", "b", "key"), ("get_run", "get_metric"),
                 "which of two runs reached the better best value, and how their configs differ"),
        Template("plateau", ("run", "key"), ("get_run", "get_history"),
                 "the step where a metric stopped improving"),
        Template("config_diff", ("a", "b"), ("get_run",),
                 "the config keys on which two runs differ"),
    ]
}
