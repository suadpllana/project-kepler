from __future__ import annotations


class TrackerError(Exception):
    """The tracker answered with an error status (after any retries)."""

    def __init__(self, status: int, message: str, retry_after: float | None = None) -> None:
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


class RunNotFound(TrackerError):
    """404: no such run (or metric) in the request's project."""


class TrackerUnavailable(TrackerError):
    """Retries exhausted on 429/5xx or on transport errors."""


class MalformedResponse(TrackerError):
    """A 200 whose body is not what the endpoint returns."""

    def __init__(self, message: str) -> None:
        super().__init__(502, message)
