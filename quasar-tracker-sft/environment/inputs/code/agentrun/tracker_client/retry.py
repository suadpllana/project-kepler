"""Retry policy for tracker requests.

Retried: read deadlines, connection failures, malformed framing, and the
statuses the tracker (or the proxy) uses for "try again": 429, 502, 503, 504.
The wait is exponential with full jitter, but never shorter than a
Retry-After the server sent.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

RETRY_STATUS = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 4
    backoff_base_s: float = 0.5
    backoff_max_s: float = 8.0

    def should_retry_status(self, status: int, attempt: int) -> bool:
        return status in RETRY_STATUS and attempt <= self.max_retries

    def should_retry_error(self, attempt: int) -> bool:
        return attempt <= self.max_retries

    def backoff(self, attempt: int, rng: random.Random | None = None, retry_after: float | None = None) -> float:
        r = (rng or random).random()
        base = min(self.backoff_max_s, self.backoff_base_s * (2 ** (attempt - 1)))
        wait = base * (0.5 + r)
        if retry_after is not None:
            wait = max(wait, retry_after)
        return wait


def parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        secs = float(value.strip())
    except ValueError:
        return None  # HTTP-dates are not used by the tracker
    return secs if secs >= 0 else None
