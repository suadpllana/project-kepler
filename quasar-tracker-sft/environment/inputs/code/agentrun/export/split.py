"""Deterministic train/validation split.

The split is by project, not by example, so validation measures transfer to
projects the student has not seen; a project's bucket comes from a hash of
its name so re-exports keep the same split.
"""
from __future__ import annotations

import hashlib


def bucket(project: str, salt: str = "tracker-qa") -> float:
    digest = hashlib.sha1(f"{salt}:{project}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def split_of(project: str, val_fraction: float = 0.1, salt: str = "tracker-qa") -> str:
    return "val" if bucket(project, salt) < val_fraction else "train"
