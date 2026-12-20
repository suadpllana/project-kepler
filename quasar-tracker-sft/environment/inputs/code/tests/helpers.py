"""Small in-process HTTP/1.1 servers for the client tests.

``ScriptedServer`` answers each request on a connection with the next item
of a script (status, headers, body, delay), so tests can make a response
arrive late, out of order or not at all without a real tracker.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Callable

from agentrun.net.http11 import read_headers, _readline


@dataclass
class Reply:
    status: int = 200
    body: bytes = b"{}"
    headers: dict[str, str] = field(default_factory=lambda: {"Content-Type": "application/json"})
    delay_s: float = 0.0
    chunked: bool = False

    @classmethod
    def json(cls, obj, status: int = 200, delay_s: float = 0.0, **headers: str) -> "Reply":
        h = {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}}
        return cls(status, json.dumps(obj).encode(), h, delay_s)

    def encode(self) -> bytes:
        lines = [f"HTTP/1.1 {self.status} X"]
        lines += [f"{k}: {v}" for k, v in self.headers.items()]
        if self.chunked:
            lines.append("Transfer-Encoding: chunked")
            half = len(self.body) // 2
            parts = [p for p in (self.body[:half], self.body[half:]) if p]
            body = b"".join(f"{len(p):x}\r\n".encode() + p + b"\r\n" for p in parts) + b"0\r\n\r\n"
        else:
            lines.append(f"Content-Length: {len(self.body)}")
            body = self.body
        return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


Handler = Callable[[str, dict[str, str], int], Reply]


class ScriptedServer:
    """Answers requests with ``handler(target, headers, n)``; ``n`` counts requests on the server.

    Responses on one connection are written in request order (HTTP/1.1 has
    no other way), each after its own delay.
    """

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[tuple[int, str, dict[str, str]]] = []
        self.connections = 0
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    async def __aenter__(self) -> "ScriptedServer":
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        assert self.server is not None
        self.server.close()
        await self.server.wait_closed()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        conn_id = self.connections
        try:
            while True:
                try:
                    line = await _readline(reader)
                except (ConnectionError, Exception):
                    return
                _, target, _ = line.decode().split(" ", 2)
                hdrs = await read_headers(reader)
                headers = {k.lower(): v for k, v in hdrs}
                self.requests.append((conn_id, target, headers))
                reply = self.handler(target, headers, len(self.requests))
                if reply.delay_s:
                    await asyncio.sleep(reply.delay_s)
                writer.write(reply.encode())
                await writer.drain()
        finally:
            writer.close()
