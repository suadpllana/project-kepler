from __future__ import annotations


class TrackerError(Exception):
    def __init__(self, status: int, message: str, retry_after: float | None = None) -> None:
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


class RunNotFound(TrackerError):
    pass


class TrackerUnavailable(TrackerError):
    pass
