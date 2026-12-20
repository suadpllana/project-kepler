"""Export manifest: what went in, what was dropped and why."""
from __future__ import annotations

import json
import platform
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..logutil import utc_now


@dataclass
class Manifest:
    job: str
    toolset: str
    created_at: str = field(default_factory=utc_now)
    reasons: Counter = field(default_factory=Counter)
    splits: Counter = field(default_factory=Counter)
    templates: Counter = field(default_factory=Counter)
    tokens_total: int = 0
    examples: int = 0

    def add(self, example: dict[str, Any], split: str, tokens: int) -> None:
        self.examples += 1
        self.splits[split] += 1
        self.templates[example["source"].get("template")] += 1
        self.tokens_total += tokens

    def as_dict(self) -> dict[str, Any]:
        return {
            "job": self.job,
            "toolset": self.toolset,
            "created_at": self.created_at,
            "python": platform.python_version(),
            "examples": self.examples,
            "tokens_total": self.tokens_total,
            "reasons": dict(self.reasons),
            "splits": dict(self.splits),
            "templates": dict(self.templates),
        }

    def write(self, out_dir: Path) -> None:
        with open(out_dir / "manifest.json", "w") as fh:
            json.dump(self.as_dict(), fh, indent=1)
