"""Decision log of the automatic voice processes (owner, 15/12: no automatic process may fall into oblivion).

One append-only NDJSON file on the VM, `/srv/friday/state/voice-decisions/decisions.ndjson`: one line per decision
(or per run of a nightly process) with the time, the process, the satellite, old -> new, the measures used, whether
it was applied or only notified, and the reason. Only scalars: no audio, no transcripts, no voice vectors (a list or
a dict in a value is refused). The essentials backup copies the folder.

`watchdog` sends one `voice_process_stale` notice when a nightly process has written nothing for STALE_DAYS days, and
arms again after that process writes a new line.
"""
from __future__ import annotations

import json
import os
import threading
import time

from friday_agent_core.notices import Outbox

DIR = os.environ.get("FRIDAY_VOICE_DECISIONS_DIR", "/srv/friday/state/voice-decisions")
PROCESSES = ("enrolment", "profile_growth", "gate_threshold", "learned_voice", "wake_threshold")
# Processes that must write at least one line per night. The others run on demand or are not built yet; when the
# gate threshold recompute ships, it joins this tuple. Learned voices (Task 13) write one line per satellite with
# collected windows each night. The wake threshold job (Task 11b) writes one
# line per slot each night once a voice learning has uploaded a verifier; before that it is quiet.
NIGHTLY = ("profile_growth", "wake_threshold", "learned_voice")
STALE_DAYS = 3  # one missed night is noise (VM restart, update); three in a row is a stopped process
MAX_TEXT = 200
_lock = threading.Lock()


def _path() -> str:
    return os.path.join(DIR, "decisions.ndjson")


def _scalar(value, what: str):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)  # numpy float32 and friends break json
    if isinstance(value, str):
        if len(value) > MAX_TEXT:
            raise ValueError(what + ": text too long")
        return value
    raise ValueError(what + ": only scalars (no vectors, no nested data)")


def record(process: str, sat: str | None, old, new, measures: dict, applied: bool, reason: str,
           now: float | None = None) -> dict:
    if process not in PROCESSES:
        raise ValueError("unknown process")
    line = {
        "ts": float(now if now is not None else time.time()),
        "process": process, "sat": _scalar(sat, "sat"),
        "old": _scalar(old, "old"), "new": _scalar(new, "new"),
        "measures": {str(k): _scalar(v, str(k)) for k, v in (measures or {}).items()},
        "applied": bool(applied), "reason": _scalar(reason, "reason"),
    }
    line["time"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(line["ts"]))
    with _lock:
        os.makedirs(DIR, exist_ok=True)
        with open(_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return line


def last_runs() -> dict[str, float]:
    """Newest `ts` per process. A broken line is skipped."""
    out: dict[str, float] = {}
    try:
        with open(_path(), encoding="utf-8") as f:
            for raw in f:
                try:
                    row = json.loads(raw)
                    p, ts = row["process"], float(row["ts"])
                except (ValueError, KeyError, TypeError):
                    continue
                if ts > out.get(p, 0.0):
                    out[p] = ts
    except OSError:
        pass
    return out


def _state_path() -> str:
    return os.path.join(DIR, "watchdog.json")


def watchdog(outbox: Outbox, now: float | None = None) -> list[str]:
    """Notify once per stale episode. Returns the processes notified now. Quiet for a process that never ran."""
    now = time.time() if now is None else now
    runs = last_runs()
    try:
        with open(_state_path(), encoding="utf-8") as f:
            notified = json.load(f)
        if not isinstance(notified, dict):
            notified = {}
    except (OSError, ValueError):
        notified = {}
    out = []
    for p in NIGHTLY:
        last = runs.get(p)
        if last is None or now - last < STALE_DAYS * 86400:
            continue
        if notified.get(p) == last:
            continue  # this episode was already notified; a new line re-arms it
        outbox.add("voice_process_stale", {"process": p, "days": int((now - last) // 86400)})
        notified[p] = last
        out.append(p)
    if out:
        os.makedirs(DIR, exist_ok=True)
        tmp = _state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(notified, f)
        os.replace(tmp, _state_path())
    return out
