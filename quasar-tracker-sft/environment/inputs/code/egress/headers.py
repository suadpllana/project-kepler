"""Which headers cross the proxy, in each direction.

Hop-by-hop fields (RFC 9110 §7.6.1) describe one connection and are never
forwarded, nor are the fields named in a ``Connection`` header.  On the
way up the proxy also drops what it sets itself (``Host``, framing) and the
client's ``Accept-Encoding``: the proxy asks the upstream for identity
bodies and does its own compression on the way back.
"""
from __future__ import annotations

from typing import Iterable, Mapping

HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
    "te", "trailer", "trailers", "transfer-encoding", "upgrade",
})

# set by the proxy (or by aiohttp) for the upstream request
SET_BY_PROXY_UP = frozenset({"host", "content-length", "accept-encoding"})

# recomputed for the response the proxy sends back
SET_BY_PROXY_DOWN = frozenset({"content-length", "date", "server"})


def connection_tokens(headers: Mapping[str, str]) -> set[str]:
    """Header names listed in ``Connection`` (they are hop-by-hop for this message)."""
    out: set[str] = set()
    for k, v in headers.items():
        if k.lower() == "connection":
            out.update(t.strip().lower() for t in v.split(",") if t.strip())
    return out


def _filter(items: Iterable[tuple[str, str]], drop: frozenset[str] | set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in items:
        if k.lower() in drop:
            continue
        out[k] = v
    return out


def upstream_request_headers(client_headers: Mapping[str, str], peer: str | None) -> dict[str, str]:
    drop = set(HOP_BY_HOP) | SET_BY_PROXY_UP | connection_tokens(client_headers)
    out = _filter(client_headers.items(), drop)
    prior = client_headers.get("X-Forwarded-For")
    out["X-Forwarded-For"] = f"{prior}, {peer}" if prior and peer else (peer or prior or "")
    return out


def downstream_response_headers(upstream_headers: Mapping[str, str]) -> dict[str, str]:
    drop = set(HOP_BY_HOP) | SET_BY_PROXY_DOWN | connection_tokens(upstream_headers)
    return _filter(upstream_headers.items(), drop)
