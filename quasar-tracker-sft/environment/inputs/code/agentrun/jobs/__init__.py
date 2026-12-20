"""Job kinds that can run on the collection pool.

A job kind decides how a question becomes a session: which plan runs it,
what system prompt an exported example gets, and what summary (if any) is
kept in the session record.  ``tracker_qa`` produces SFT data;
``regression`` is the nightly eval bot, which shares the pool but is never
exported.
"""
from __future__ import annotations

from .base import JobKind
from .evalbot import RegressionKind
from .tracker_qa import TrackerQAKind

_KINDS: dict[str, JobKind] = {
    "tracker_qa": TrackerQAKind(),
    "regression": RegressionKind(),
}


def get_job_kind(name: str) -> JobKind:
    try:
        return _KINDS[name]
    except KeyError:
        raise KeyError(f"unknown job kind {name!r}; known: {sorted(_KINDS)}") from None


__all__ = ["JobKind", "get_job_kind"]
