from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class CacheConfig:
    enabled: bool = True
    max_entries: int = 512


@dataclass
class HttpConfig:
    timeout_s: float = 10.0
    connect_timeout_s: float = 2.0
    max_connections: int = 8
    max_retries: int = 4
    backoff_base_s: float = 0.5
    backoff_max_s: float = 8.0
    rate_limit_per_s: float = 10.0
    rate_limit_burst: int = 20
    token: str = ""
    cache: CacheConfig = field(default_factory=CacheConfig)


@dataclass
class JobConfig:
    name: str
    kind: str
    tracker_url: str
    questions: str
    teacher: str = "planner-v3"
    dispatch_per_min: float = 30.0
    max_tool_calls: int = 12
    export: bool = False
    out_dir: str = "out"


@dataclass
class PoolConfig:
    workers: int = 4
    sessions_per_worker: int = 3
    log_dir: str = "logs/runner"
    stats_every_s: float = 30.0
    # "project": each project gets a fixed lane (worker), so follow-up
    # questions about a project land where its runs are already cached.
    # "shared": every worker pulls from one queue.
    routing: str = "shared"
    lane_depth: int = 12
    http: HttpConfig = field(default_factory=HttpConfig)


def _merge(dc_type, raw: dict[str, Any]):
    kwargs = {}
    for name, f in dc_type.__dataclass_fields__.items():
        if name not in raw:
            continue
        value = raw[name]
        if name == "cache" and isinstance(value, dict):
            value = _merge(CacheConfig, value)
        elif name == "http" and isinstance(value, dict):
            value = _merge(HttpConfig, value)
        kwargs[name] = value
    return dc_type(**kwargs)


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def load_yaml(path: str | Path) -> dict[str, Any]:
    with open(path) as fh:
        return _expand(yaml.safe_load(fh) or {})


def load_pool(path: str | Path) -> PoolConfig:
    return _merge(PoolConfig, load_yaml(path))


def load_job(path: str | Path) -> JobConfig:
    return _merge(JobConfig, load_yaml(path))
