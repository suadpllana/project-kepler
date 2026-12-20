"""Caps on concurrent upstream calls, with per-client accounting."""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import AsyncIterator


class InflightLimiter:
    def __init__(self, max_inflight: int) -> None:
        self._sem = asyncio.Semaphore(max_inflight)
        self.max_inflight = max_inflight
        self.inflight = 0
        self.peak = 0
        self.waited_s = 0.0
        self.per_client: dict[str, int] = defaultdict(int)

    @asynccontextmanager
    async def slot(self, client: str) -> AsyncIterator[None]:
        t0 = time.perf_counter()
        await self._sem.acquire()
        self.waited_s += time.perf_counter() - t0
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        self.per_client[client] += 1
        try:
            yield
        finally:
            self.inflight -= 1
            self._sem.release()

    def snapshot(self) -> dict:
        return {"inflight": self.inflight, "peak": self.peak, "waited_s": round(self.waited_s, 3),
                "clients": dict(self.per_client)}
