"""Proxy configuration (egress/proxy.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import yaml


@dataclass
class CompressionConfig:
    enabled: bool = False
    min_length: int = 1024
    level: int = 5
    types: list[str] = field(default_factory=lambda: ["application/json"])


@dataclass
class ProxyConfig:
    listen: str = "127.0.0.1:8080"
    access_log: str = "logs/egress/access.log"
    upstreams: dict[str, str] = field(default_factory=dict)
    upstream_timeout_s: float = 30.0
    # extra time given past the caller's own deadline before the upstream call
    # is abandoned, so a response that is nearly done is still delivered
    deadline_grace_s: float = 1.5
    max_inflight: int = 64
    keepalive_timeout_s: float = 30.0
    credentials: dict[str, str] = field(default_factory=dict)
    compression: CompressionConfig = field(default_factory=CompressionConfig)

    @property
    def host_port(self) -> tuple[str, int]:
        host, port = self.listen.rsplit(":", 1)
        return host, int(port)


def load(path: str) -> ProxyConfig:
    with open(path) as fh:
        raw: dict[str, Any] = yaml.safe_load(os.path.expandvars(fh.read())) or {}
    comp = CompressionConfig(**raw.pop("compression", {}))
    return ProxyConfig(compression=comp, **raw)
