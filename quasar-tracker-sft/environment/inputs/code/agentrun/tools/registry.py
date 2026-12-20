"""Tool registry: name -> coroutine, plus argument checking against the schemas."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from .schemas import TRACKER_TOOLS

ToolFn = Callable[..., Awaitable[Any]]

_SCHEMAS = {t["name"]: t["parameters"] for t in TRACKER_TOOLS}
_PY_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


class ToolArgumentError(ValueError):
    pass


def check_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalise arguments the way the student will see them."""
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ToolArgumentError(f"unknown tool {name!r}")
    props = schema.get("properties", {})
    out: dict[str, Any] = {}
    for req in schema.get("required", []):
        if args.get(req) is None:
            raise ToolArgumentError(f"{name}: missing required argument {req!r}")
    for key, value in args.items():
        if key not in props:
            raise ToolArgumentError(f"{name}: unexpected argument {key!r}")
        if value is None:
            continue
        spec = props[key]
        want = _PY_TYPES.get(spec.get("type", "string"), object)
        if spec.get("type") == "integer" and isinstance(value, bool):
            raise ToolArgumentError(f"{name}: {key} must be an integer")
        if not isinstance(value, want):
            raise ToolArgumentError(f"{name}: {key} must be {spec.get('type')}")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolArgumentError(f"{name}: {key} must be one of {spec['enum']}")
        out[key] = value
    return out


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolFn] = {}

    def register(self, name: str) -> Callable[[ToolFn], ToolFn]:
        if name not in _SCHEMAS:
            raise KeyError(f"no schema for tool {name!r}")

        def deco(fn: ToolFn) -> ToolFn:
            self._tools[name] = fn
            return fn

        return deco

    def get(self, name: str) -> ToolFn:
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools
