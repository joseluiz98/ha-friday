"""Debian version comparison, as dpkg does it."""
from __future__ import annotations

import subprocess
from functools import lru_cache


@lru_cache(maxsize=65536)
def compare(a: str, op: str, b: str) -> bool:
    """`dpkg --compare-versions a op b` (lt, le, eq, ge, gt). Raises when dpkg cannot say; that is not remembered."""
    result = subprocess.run(["dpkg", "--compare-versions", a, op, b], capture_output=True, timeout=30)
    if result.returncode not in (0, 1):
        raise OSError(f"dpkg --compare-versions ended with {result.returncode}")
    return result.returncode == 0


def newer(a: str, b: str) -> bool:
    return a != b and compare(a, "gt", b)
