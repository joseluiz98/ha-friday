"""State of the System OTA on the VM (spec 2026-12-23 §13.3).

`root` is inside the backup: the state, one record for ever for each set (`sets/<number>.json`), the events and the
package list of each satellite. `files` is outside it: the frozen sets and the package files, which can be had again.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time

from friday_agent_core.system_ota import number_key

from ..ota.store import _write_json

ROOT = "/srv/friday/state/system-ota"
FILES = "/var/lib/friday-system-ota"
EVENTS_SHOWN = 200
LOG = logging.getLogger("friday_server_agent.system_ota")


def _empty() -> dict:
    return {"devices": {}, "proofs": {}, "held_sets": [], "held": {}, "search": None, "source_errors": {},
            "debian": None, "debian_at": 0, "told": [], "pushes": []}


class SystemStore:
    def __init__(self, root: str = ROOT, files: str = FILES, clock=time.time):
        self.root, self.files, self._clock = root, files, clock
        self.pool = os.path.join(files, "pool")
        self.lock = threading.RLock()
        self.data = self._load()

    def _load(self) -> dict:
        path = os.path.join(self.root, "state.json")
        data = _empty()
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            data.update({k: v for k, v in raw.items() if k in data})
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):   # keep the bad file for a person; start clean
            backup = f"{path}.corrupt-{int(self._clock())}"
            try:
                os.replace(path, backup)
            except OSError:
                pass
            LOG.error("System OTA state unreadable; moved aside as %s", os.path.basename(backup))
        return data

    def save(self) -> None:
        with self.lock:
            _write_json(os.path.join(self.root, "state.json"), self.data)

    # - set records -

    def numbers(self) -> list[str]:
        """The numbers of all sets, oldest first."""
        try:
            names = os.listdir(os.path.join(self.root, "sets"))
        except FileNotFoundError:
            return []
        return sorted((n[:-5] for n in names if n.endswith(".json")), key=number_key)

    def record(self, number: str) -> dict:
        with open(os.path.join(self.root, "sets", f"{number}.json"), encoding="utf-8") as f:
            return json.load(f)

    def write_record(self, record: dict) -> None:
        _write_json(os.path.join(self.root, "sets", f"{record['number']}.json"), record)

    # - events -

    def event(self, **line) -> None:
        line = {"at": self._clock(), "part": "packages", "stage": "", "error": "", **line}
        try:
            os.makedirs(self.root, exist_ok=True)
            with open(os.path.join(self.root, "events.ndjson"), "a", encoding="utf-8") as f:
                f.write(json.dumps(line, sort_keys=True) + "\n")
        except OSError as err:
            LOG.warning("System OTA event log failed: %s", type(err).__name__)

    def events(self) -> list[dict]:
        """The newest events, oldest first."""
        try:
            with open(os.path.join(self.root, "events.ndjson"), encoding="utf-8") as f:
                lines = f.readlines()[-EVENTS_SHOWN:]
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # - package lists of the satellites -

    def _snapshot_path(self, sat_id: str) -> str:
        return os.path.join(self.root, "snapshots", f"{sat_id}.gz")

    def write_snapshot(self, sat_id: str, raw: bytes) -> None:
        path = self._snapshot_path(sat_id)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "wb") as f:
            f.write(raw)
        os.replace(path + ".tmp", path)

    def read_snapshot(self, sat_id: str) -> bytes:
        with open(self._snapshot_path(sat_id), "rb") as f:
            return f.read()

    # - frozen sets and package files -

    def set_dir(self, number: str) -> str:
        return os.path.join(self.files, "sets", number)

    def clean(self, keep: set[str]) -> None:
        """Removes the frozen sets that are not in `keep`, then the package files that no frozen set uses. The set
        records stay."""
        sets = os.path.join(self.files, "sets")
        used: set[str] = set()
        for number in os.listdir(sets) if os.path.isdir(sets) else []:
            if number not in keep:
                shutil.rmtree(os.path.join(sets, number), ignore_errors=True)
            else:
                pool = os.path.join(sets, number, "pool")
                used.update(os.listdir(pool) if os.path.isdir(pool) else [])
        for name in os.listdir(self.pool) if os.path.isdir(self.pool) else []:
            if name not in used:
                os.remove(os.path.join(self.pool, name))
