"""State of the System OTA on the VM (spec 2026-12-23 §13.3).

`root` is inside the backup: the state, one record for ever for each set (`sets/<number>.json`), the events and the
package list of each satellite. `files` is outside it: the frozen sets and the package files, which can be had again.
Each part has its own state, in `lanes/<part>` of both; `packages` came first and has the folders themselves.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time

from friday_agent_core.system_ota import PARTS, number_key

from ..ota.store import _write_json

ROOT = "/srv/friday/state/system-ota"
FILES = "/var/lib/friday-system-ota"
EVENTS_SHOWN = 200
EVENTS_READ = 256 * 1024            # the end of the file, enough for that many lines
LOG = logging.getLogger("friday_server_agent.system_ota")


class Unreadable(OSError):
    """The folder of the sets of one part is damaged. The text names it: the other parts read it too, for their numbers."""


def _empty() -> dict:
    return {"devices": {}, "proofs": {}, "held_sets": [], "held": {}, "cannot_repack": {}, "search": None,
            "source_errors": {}, "debian": None, "debian_at": 0, "told": [], "pushes": []}


class SystemStore:
    def __init__(self, root: str = ROOT, files: str = FILES, clock=time.time, part: str = PARTS[0]):
        if part != PARTS[0]:
            root, files = (os.path.join(folder, "lanes", part) for folder in (root, files))
        self.root, self.files, self.part, self._clock = root, files, part, clock
        self.pool = os.path.join(files, "pool")
        self.lock = threading.RLock()
        self._numbers: list[str] | None = None
        self._records: dict[str, dict] = {}   # a record never changes; do not change what record() gives
        self.damaged = False   # the history was lost: the status sensor says so until the agent starts again
        self.data = self._load()

    def _load(self) -> dict:
        path = os.path.join(self.root, "state.json")
        data = _empty()
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            for key, empty in _empty().items():
                value = raw.get(key, empty)
                if value is not None and not isinstance(value, dict if empty is None else type(empty)) \
                        and key != "debian_at":
                    raise ValueError(key)
                data[key] = value if value is not None else empty
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):   # keep the bad file for a person; start clean
            data = _empty()
            self.damaged = True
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
        """The numbers of all sets, oldest first. Only this class adds one, so the folder is read once."""
        if self._numbers is None:
            try:
                names = os.listdir(os.path.join(self.root, "sets"))
            except FileNotFoundError:
                names = []
            except OSError as err:
                raise self._unreadable(err) from err
            try:
                self._numbers = sorted((n[:-5] for n in names if n.endswith(".json")), key=number_key)
            except ValueError as err:       # a file that is no set
                raise self._unreadable(err) from err
        return list(self._numbers)

    def _unreadable(self, err: Exception) -> Unreadable:
        folder = "sets" if self.part == PARTS[0] else f"lanes/{self.part}/sets"
        return Unreadable(f"{folder} cannot be read: {type(err).__name__}")

    def record(self, number: str) -> dict:
        if number not in self._records:
            with open(os.path.join(self.root, "sets", f"{number}.json"), encoding="utf-8") as f:
                self._records[number] = json.load(f)
        return self._records[number]

    def write_record(self, record: dict) -> None:
        _write_json(os.path.join(self.root, "sets", f"{record['number']}.json"), record)
        self._numbers = None

    # - events -

    def event(self, **line) -> None:
        line = {"at": self._clock(), "part": self.part, "stage": "", "error": "", **line}
        try:
            os.makedirs(self.root, exist_ok=True)
            with open(os.path.join(self.root, "events.ndjson"), "a", encoding="utf-8") as f:
                f.write(json.dumps(line, sort_keys=True) + "\n")
        except OSError as err:
            LOG.warning("System OTA event log failed: %s", type(err).__name__)

    def events(self) -> list[dict]:
        """The newest events, oldest first. The file grows for ever: only its end is read."""
        try:
            with open(os.path.join(self.root, "events.ndjson"), "rb") as f:
                start = max(0, f.seek(0, os.SEEK_END) - EVENTS_READ)
                f.seek(start)
                lines = f.read().decode("utf-8", "replace").split("\n")
            lines = [line for line in lines[1 if start else 0:] if line][-EVENTS_SHOWN:]   # the first one is cut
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
