"""The inventory of third-party items (third_party.json, spec 2026-12-23 §10), read by the VM and the satellite.

The inventory and base-packages.txt (the packages of the public base image) live next to this module: the folder
reaches the VM agent and the satellites by every path (OTA package, install.sh, image). CI checks the inventory with
scripts/check_third_party.py; this module only reads. It is standard library only, so the satellite's root helper can
import it with the system Python.
"""

from __future__ import annotations

import json
from pathlib import Path

SCHEMA = 1
HERE = Path(__file__).resolve().parent


def load(path: str | Path | None = None) -> list[dict]:
    """The items of an inventory file (by default the one next to this module). Refuses another schema."""
    doc = json.loads(Path(path or HERE / "third_party.json").read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA:
        raise ValueError(f"third_party.json schema {doc.get('schema')!r}, expected {SCHEMA}")
    return list(doc["items"])


def base_packages() -> set[str]:
    """The package names of the public base image: what a satellite has before we install anything."""
    return set((HERE / "base-packages.txt").read_text(encoding="utf-8").split())


def required_packages(items: list[dict], board: str | None) -> list[str]:
    """The apt packages a satellite must have: the common ones and those of its audio board, sorted, no repeats.
    Stage 3 items (kernel, firmware) are not part of it: the System OTA does not handle them yet."""
    return sorted({it["name"] for it in items
                   if it["kind"] == "apt" and it["target"] == "satellite" and it["board"] in (None, board)
                   and it["stage"] != 3})


def declared_files(items: list[dict]) -> list[str]:
    """The absolute paths that the file items put on a satellite, sorted, no repeats."""
    return sorted({path for it in items if it["kind"] == "file" and it["target"] == "satellite"
                   for path in it["installs"]})
