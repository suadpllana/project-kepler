"""Rough token counts for exported examples.

The student is trained at a 1536-token context and the trainer drops
longer examples; the exporter estimates lengths up front so the drop is
visible in the export counts rather than silent at train time.  The
estimate (about 3.6 characters per token for this JSON-heavy text, plus
per-message overhead) was fitted on a previous export against the real
tokenizer and is within ~6%; the exporter's cap (filters.MAX_TOKENS)
keeps 128 tokens of the context back for the chat template and that error.
"""
from __future__ import annotations

import json
from typing import Any

CHARS_PER_TOKEN = 3.6
PER_MESSAGE = 4
PER_TOOL_CALL = 12


def estimate_text(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def estimate_message(msg: dict[str, Any]) -> int:
    n = PER_MESSAGE
    content = msg.get("content")
    if isinstance(content, str):
        n += estimate_text(content)
    elif content is not None:
        n += estimate_text(json.dumps(content, separators=(",", ":")))
    for call in msg.get("tool_calls") or []:
        n += PER_TOOL_CALL + estimate_text(json.dumps(call.get("arguments", {}), separators=(",", ":")))
    return n


def estimate_example(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    n = sum(estimate_message(m) for m in messages)
    if tools:
        n += estimate_text(json.dumps(tools, separators=(",", ":")))
    return n
