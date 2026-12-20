from __future__ import annotations

from typing import Any


def tool_errors(messages: list[dict[str, Any]]) -> list[str]:
    errs = []
    for m in messages:
        if m.get("role") == "tool" and isinstance(m.get("content"), dict) and m["content"].get("error") == "tracker_error":
            errs.append(m.get("tool_call_id", "?"))
    return errs


def keep(record: dict[str, Any], max_tool_calls: int) -> tuple[bool, str]:
    if record.get("status") != "ok":
        return False, "session_failed"
    msgs = record.get("messages") or []
    if len(msgs) < 3:
        return False, "empty"
    if record.get("n_tool_calls", 0) == 0:
        return False, "no_tool_use"
    if record["n_tool_calls"] > max_tool_calls:
        return False, "too_many_calls"
    last = msgs[-1]
    if last.get("role") != "assistant" or last.get("tool_calls") or not last.get("content"):
        return False, "no_final_answer"
    if tool_errors(msgs):
        return False, "tracker_error_in_trajectory"
    return True, "ok"
