"""Drop exact-duplicate trajectories.

Two sessions that asked the same question of the same project and got the
same tool results produce the same example; keeping both only reweights the
data.  The fingerprint covers the project, the user turn and every tool
call and result (assistant prose is excluded: phrasing is sampled).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def fingerprint(record: dict[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(record.get("project", "").encode())
    for m in record.get("messages", []):
        role = m.get("role")
        if role == "user":
            h.update(b"U" + str(m.get("content")).encode())
        elif role == "assistant":
            for c in m.get("tool_calls") or []:
                h.update(b"C" + json.dumps([c.get("name"), c.get("arguments")], sort_keys=True).encode())
        elif role == "tool":
            h.update(b"R" + json.dumps(m.get("content"), sort_keys=True).encode())
    return h.hexdigest()


class Deduper:
    def __init__(self) -> None:
        self.seen: dict[str, str] = {}
        self.dropped = 0

    def first_time(self, record: dict[str, Any]) -> bool:
        fp = fingerprint(record)
        if fp in self.seen:
            self.dropped += 1
            return False
        self.seen[fp] = record.get("session", "?")
        return True
