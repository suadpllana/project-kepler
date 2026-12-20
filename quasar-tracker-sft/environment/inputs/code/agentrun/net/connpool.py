"""Keep-alive connection pool for one origin (the egress proxy).

Why not httpx: with ~20 sessions per worker all doing short GETs against
one local proxy, httpx's pool (anyio-based) spent more time in lock
contention than on the wire, and a cancelled read could wedge a connection
until the pool timeout.  This pool is deliberately simple:

* one origin, plain HTTP/1.1, no pipelining from our side;
* idle connections are handed out oldest-first (FIFO) so every connection
  gets traffic and none sits idle long enough to hit the proxy's keep-alive
  timeout;
* connections are retired after ``max_conn_age_s`` so the proxy's per-client
  accounting stays fresh, or after ``keepalive_expiry_s`` idle;
* a read deadline (``read_timeout_s``) per request.

A request whose read deadline passes is reported to the caller as
``ReadTimeout`` (the tracker client retries it); the connection stays in
the pool and the late answer is discarded on the next checkout.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .http11 import ProtocolError, Request, Response, read_response
from .url import URL

_conn_ids = itertools.count(1)


class PoolTimeout(Exception):
    """No connection became available in time."""


class ConnectError(Exception):
    """Could not open a connection to the origin."""


class ReadTimeout(Exception):
    """The response did not arrive within the read deadline."""


@dataclass
class PoolLimits:
    max_connections: int = 8
    connect_timeout_s: float = 2.0
    read_timeout_s: float = 10.0
    pool_timeout_s: float = 30.0
    keepalive_expiry_s: float = 5.0
    max_conn_age_s: float = 60.0
    max_requests_per_conn: int = 1000


@dataclass
class PoolStats:
    opened: int = 0
    closed: int = 0
    reused: int = 0
    requests: int = 0
    read_timeouts: int = 0
    protocol_errors: int = 0
    retired_age: int = 0
    retired_idle: int = 0
    discarded_late: int = 0
    pool_waits: int = 0
    pool_wait_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["pool_wait_s"] = round(self.pool_wait_s, 3)
        return out


@dataclass(eq=False)
class Connection:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    created: float
    id: int = field(default_factory=lambda: next(_conn_ids))
    last_used: float = 0.0
    n_requests: int = 0
    # answers still on their way for requests whose read deadline passed
    owed: int = 0
    closed: bool = False

    def age(self, now: float) -> float:
        return now - self.created

    def idle_for(self, now: float) -> float:
        return now - (self.last_used or self.created)

    def buffered(self) -> int:
        buf = getattr(self.reader, "_buffer", b"")
        return len(buf)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.close()
        except Exception:  # noqa: BLE001 - closing a dead socket is fine
            pass


class ConnectionPool:
    def __init__(self, origin: URL, limits: PoolLimits | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.origin = origin
        self.limits = limits or PoolLimits()
        self.clock = clock
        self.stats = PoolStats()
        self._idle: deque[Connection] = deque()
        self._active: set[Connection] = set()
        self._cond = asyncio.Condition()
        self._closing = False

    # -- public -------------------------------------------------------------

    async def request(self, req: Request) -> Response:
        conn = await self._checkout()
        self.stats.requests += 1
        try:
            conn.writer.write(req.encode())
            await conn.writer.drain()
            conn.n_requests += 1
            resp = await asyncio.wait_for(read_response(conn.reader, req.method), self.limits.read_timeout_s)
        except asyncio.TimeoutError:
            # The proxy will still answer; the answer is owed on this
            # connection and is discarded before the next request goes out.
            conn.owed += 1
            self.stats.read_timeouts += 1
            raise ReadTimeout(f"no response within {self.limits.read_timeout_s:.1f}s") from None
        except (ConnectionError, ProtocolError, asyncio.IncompleteReadError):
            self.stats.protocol_errors += 1
            conn.close()
            raise
        finally:
            await self._checkin(conn)
        resp.extensions["conn"] = conn.id
        if not resp.keep_alive:
            conn.close()
        return resp

    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        rows = []
        for state, conns in (("busy", list(self._active)), ("idle", list(self._idle))):
            for c in conns:
                rows.append({"id": c.id, "state": state, "age_s": round(c.age(now), 1), "reqs": c.n_requests})
        rows.sort(key=lambda r: r["id"])
        return {"open": len(rows), "conns": rows, **self.stats.as_dict()}

    async def aclose(self) -> None:
        self._closing = True
        async with self._cond:
            for conn in list(self._idle) + list(self._active):
                self._close(conn)
            self._idle.clear()
            self._active.clear()
            self._cond.notify_all()

    # -- checkout / checkin -------------------------------------------------

    async def _checkout(self) -> Connection:
        t0 = self.clock()
        waited = False
        async with self._cond:
            while True:
                if self._closing:
                    raise PoolTimeout("pool is closed")
                conn = self._take_idle()
                if conn is not None:
                    self._active.add(conn)
                    self.stats.reused += 1
                    break
                if len(self._active) < self.limits.max_connections:
                    conn = None
                    self._active.add(_placeholder := _Reservation())  # type: ignore[arg-type]
                    break
                waited = True
                remaining = self.limits.pool_timeout_s - (self.clock() - t0)
                if remaining <= 0:
                    raise PoolTimeout("no connection available")
                try:
                    await asyncio.wait_for(self._cond.wait(), remaining)
                except asyncio.TimeoutError:
                    raise PoolTimeout("no connection available") from None
        if waited:
            self.stats.pool_waits += 1
            self.stats.pool_wait_s += self.clock() - t0
        if conn is None:
            try:
                conn = await self._open()
            finally:
                async with self._cond:
                    self._active.discard(_placeholder)  # type: ignore[arg-type]
                    self._cond.notify()
            async with self._cond:
                self._active.add(conn)
            return conn
        await self._discard_late(conn)
        return conn

    def _take_idle(self) -> Connection | None:
        now = self.clock()
        while self._idle:
            conn = self._idle.popleft()
            if conn.closed or conn.reader.at_eof():
                self._close(conn)
                continue
            if conn.idle_for(now) > self.limits.keepalive_expiry_s:
                self.stats.retired_idle += 1
                self._close(conn)
                continue
            return conn
        return None

    async def _discard_late(self, conn: Connection) -> None:
        """Drop answers to requests that timed out on this connection.

        A late answer that has already reached us is read off the socket and
        thrown away.  One that has not arrived by now never will: the egress
        proxy cancels the upstream call when the caller's deadline passes
        (it gets the deadline from the request), so there is nothing to wait
        for, and blocking the checkout here would stall every session on the
        worker behind one slow tracker call.
        """
        while conn.owed and conn.buffered():
            try:
                await read_response(conn.reader)
            except (ConnectionError, ProtocolError, asyncio.IncompleteReadError):
                self._close(conn)
                return
            conn.owed -= 1
            self.stats.discarded_late += 1
        conn.owed = 0

    async def _checkin(self, conn: Connection) -> None:
        now = self.clock()
        conn.last_used = now
        async with self._cond:
            self._active.discard(conn)
            if conn.closed or self._closing:
                self._close(conn)
            elif conn.age(now) > self.limits.max_conn_age_s:
                self.stats.retired_age += 1
                self._close(conn)
            elif conn.n_requests >= self.limits.max_requests_per_conn:
                self.stats.retired_age += 1
                self._close(conn)
            else:
                self._idle.append(conn)
            self._cond.notify()

    async def _open(self) -> Connection:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.origin.host, self.origin.port, limit=1 << 20),
                self.limits.connect_timeout_s,
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise ConnectError(f"cannot connect to {self.origin.host}:{self.origin.port}: {exc!r}") from exc
        self.stats.opened += 1
        return Connection(reader=reader, writer=writer, created=self.clock())

    def _close(self, conn: Connection) -> None:
        if not conn.closed:
            self.stats.closed += 1
        conn.close()


class _Reservation:
    """Stands in for a connection that is being opened, so it counts against the limit."""

    __slots__ = ()
