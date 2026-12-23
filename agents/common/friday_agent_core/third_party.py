"""The inventory of third-party items (third_party.json, spec 2026-12-23 §10), read by the VM and the satellite.

The file is checked in CI by scripts/check_third_party.py; this module only reads it. It is standard library only,
so the satellite's root helper can import it with the system Python.
"""

from __future__ import annotations

import json
from pathlib import Path

SCHEMA = 1


def load(path: str | Path) -> list[dict]:
    """The items of an inventory file. Refuses another schema."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA:
        raise ValueError(f"third_party.json schema {doc.get('schema')!r}, expected {SCHEMA}")
    return list(doc["items"])


def required_packages(items: list[dict], board: str | None) -> list[str]:
    """The apt packages a satellite must have: the common ones and those of its audio board, sorted, no repeats."""
    return sorted({it["name"] for it in items
                   if it["kind"] == "apt" and it["target"] == "satellite" and it["board"] in (None, board)})


def declared_files(items: list[dict]) -> list[str]:
    """The paths that the file items put on a satellite, sorted, no repeats."""
    return sorted({it["name"] for it in items if it["kind"] == "file" and it["target"] == "satellite"})
