"""Which collected sessions become training examples."""
from __future__ import annotations

from typing import Any

from .tokens import estimate_example

# student context 1536 tokens, less 128 for the chat template and the estimate's error (see tokens.py)
MAX_TOKENS = 1408


def tool_errors(messages: list[dict[str, Any]]) -> list[str]:
    errs = []
    for m in messages:
        content = m.get("content")
        if m.get("role") == "tool" and isinstance(content, dict) and content.get("error") in ("tracker_error", "bad_arguments"):
            errs.append(m.get("tool_call_id", "?"))
    return errs


def keep(record: dict[str, Any], max_tool_calls: int, tools: list[dict[str, Any]] | None = None) -> tuple[bool, str]:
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
    if estimate_example(msgs, tools) > MAX_TOKENS:
        return False, "too_long"
    return True, "ok"
