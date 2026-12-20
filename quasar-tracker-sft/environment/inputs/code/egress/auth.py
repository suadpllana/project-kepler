"""Upstream credentials.

Workers authenticate to the proxy with the collection token; the proxy swaps
it for the upstream service's own credential so no worker ever holds one.
"""
from __future__ import annotations

import os


class CredentialStore:
    def __init__(self, mapping: dict[str, str]) -> None:
        # upstream name -> name of the environment variable holding its token
        self._env = dict(mapping)

    def header_for(self, upstream: str) -> dict[str, str]:
        var = self._env.get(upstream)
        if not var:
            return {}
        token = os.environ.get(var, "")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def rewrite(self, upstream: str, headers: dict[str, str]) -> dict[str, str]:
        out = {k: v for k, v in headers.items() if k.lower() != "authorization"}
        out.update(self.header_for(upstream))
        return out
