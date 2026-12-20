"""Configuration for the collection pool and its jobs.

Every file under ``configs/`` maps onto one of the dataclasses below.
``${VAR}`` references are expanded from the environment when a file is
loaded, and unknown keys are rejected so a typo does not silently fall back
to a default.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


@dataclass
class CacheConfig:
    enabled: bool = True
    max_entries: int = 512


@dataclass
class HttpConfig:
    connect_timeout_s: float = 2.0
    # deadline for the response to a request once it is written
    read_timeout_s: float = 10.0
    pool_timeout_s: float = 30.0
    max_connections: int = 8
    keepalive_expiry_s: float = 5.0
    max_conn_age_s: float = 60.0
    max_retries: int = 4
    backoff_base_s: float = 0.5
    backoff_max_s: float = 8.0
    rate_limit_per_s: float = 10.0
    rate_limit_burst: int = 20
    token: str = ""
    cache: CacheConfig = field(default_factory=CacheConfig)

    def validate(self) -> None:
        if self.read_timeout_s <= 0 or self.connect_timeout_s <= 0:
            raise ConfigError("http timeouts must be positive")
        if self.max_connections < 1:
            raise ConfigError("http.max_connections must be at least 1")
        if self.keepalive_expiry_s <= 0 or self.max_conn_age_s <= 0:
            raise ConfigError("connection lifetimes must be positive")
        if self.rate_limit_per_s <= 0 or self.rate_limit_burst < 1:
            raise ConfigError("rate limit must allow at least one request")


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
    # "pool": follow the pool's routing; "any": send each question to the
    # least-loaded worker (for jobs that do not benefit from a warm cache)
    routing: str = "pool"
    # regression jobs only
    gate: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if self.kind not in ("tracker_qa", "regression"):
            raise ConfigError(f"job {self.name}: unknown kind {self.kind!r}")
        if self.dispatch_per_min <= 0:
            raise ConfigError(f"job {self.name}: dispatch_per_min must be positive")
        if self.max_tool_calls < 1:
            raise ConfigError(f"job {self.name}: max_tool_calls must be at least 1")
        if self.routing not in ("pool", "any"):
            raise ConfigError(f"job {self.name}: unknown routing {self.routing!r}")


@dataclass
class PoolConfig:
    workers: int = 4
    sessions_per_worker: int = 3
    log_dir: str = "logs/runner"
    log_level: str = "info"
    stats_every_s: float = 30.0
    pool_stats_every_s: float = 5.0
    # "project": each project gets a fixed lane (worker), so follow-up
    # questions about a project land where its runs are already cached.
    # "shared": every worker pulls from one queue.
    routing: str = "shared"
    lane_depth: int = 12
    http: HttpConfig = field(default_factory=HttpConfig)

    def validate(self) -> None:
        if self.workers < 1 or self.sessions_per_worker < 1:
            raise ConfigError("pool needs at least one worker and one slot")
        if self.routing not in ("shared", "project"):
            raise ConfigError(f"unknown routing {self.routing!r}")
        if self.log_level not in ("debug", "info", "warn"):
            raise ConfigError(f"unknown log_level {self.log_level!r}")
        self.http.validate()


def _build(dc_type: type, raw: dict[str, Any], where: str) -> Any:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping")
    known = {f.name: f for f in fields(dc_type)}
    unknown = set(raw) - set(known)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    kwargs = {}
    for name, value in raw.items():
        default = known[name].default_factory() if callable(known[name].default_factory) else None  # type: ignore[misc]
        if is_dataclass(default) and isinstance(value, dict):
            value = _build(type(default), value, f"{where}.{name}")
        kwargs[name] = value
    try:
        return dc_type(**kwargs)
    except TypeError as exc:
        raise ConfigError(f"{where}: {exc}") from exc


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
    cfg = _build(PoolConfig, load_yaml(path), str(path))
    cfg.validate()
    return cfg


def load_job(path: str | Path) -> JobConfig:
    cfg = _build(JobConfig, load_yaml(path), str(path))
    cfg.validate()
    return cfg
