"""URL handling for the tracker client.

Only absolute ``http://host:port/prefix`` base URLs are supported (the egress
proxy).  Query strings are built deterministically (sorted keys, ``None``
dropped) so the same logical request always produces the same URL, which the
response cache relies on.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import quote, urlsplit


@dataclass(frozen=True)
class URL:
    scheme: str
    host: str
    port: int
    path: str
    query: str = ""

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port

    @property
    def target(self) -> str:
        """The request-target of an origin-form request line."""
        return self.path + (f"?{self.query}" if self.query else "")

    @property
    def authority(self) -> str:
        default = 80 if self.scheme == "http" else 443
        return self.host if self.port == default else f"{self.host}:{self.port}"

    def __str__(self) -> str:
        return f"{self.scheme}://{self.authority}{self.target}"


def parse_base(base_url: str) -> URL:
    parts = urlsplit(base_url)
    if parts.scheme != "http":
        raise ValueError(f"only plain http base URLs are supported (the egress proxy): {base_url!r}")
    if not parts.hostname:
        raise ValueError(f"base URL has no host: {base_url!r}")
    port = parts.port or 80
    return URL("http", parts.hostname, port, parts.path.rstrip("/"))


def encode_query(params: Mapping[str, Any] | None) -> str:
    if not params:
        return ""
    items = []
    for key in sorted(params):
        value = params[key]
        if value is None:
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        items.append(f"{quote(str(key), safe='')}={quote(str(value), safe='')}")
    return "&".join(items)


def build_url(base: URL, path: str, params: Mapping[str, Any] | None = None) -> URL:
    if not path.startswith("/"):
        path = "/" + path
    return URL(base.scheme, base.host, base.port, base.path + path, encode_query(params))
