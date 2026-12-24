"""Learned voices (AutoVoice Learning, spec 2026-12-14 Part 6; docs/how-it-works/voice-turns-and-identity.md 4.2).

The gateway posts, after a conversation, the turns that may teach a new voice (opened by the wake word or the green
button, not cancelled, answer not cut within 2 s, quiet room report, no window taken by an enrolled person). The
server turns each turn into window vectors, keeps a turn only when it holds one voice (every pair of its windows at or
above the gate threshold) and no window matches an enrolled profile at ENROLLED_BLOCK or more, and stores the vectors.
The audio is never written.

Each night the vectors of the last 30 days are grouped (average linkage, cosine, cut at the gate threshold). A group
with MIN_WINDOWS windows, MIN_CONVERSATIONS conversations and MIN_DAYS days becomes `voz_N`, unless its centre matches
an enrolled profile at ENROLLED_BLOCK or more (that voice is a known person: it grows that person, 4.1). A learned voice
is rebuilt each night from its group (no growth: docs/evolution/learned-voice-growth.md) and is judged by the gate at
LEARNED_THRESHOLD, stricter than the enrolled profiles (owner, 17/12).

Files, per satellite, under `<speaker gate BASE>/learned/<sat>/`: `collected.ndjson` (one line per window:
`{"conv", "day", "vector"}`), `voz_<n>.json` (a profile, the shape of an enrolled one plus counts and dates),
`state.json` (next number, room, pending groups). Vectors are biometric data: they stay on the VM.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time

from . import speaker_gate as sg

LEARNED_THRESHOLD = 0.40   # owner, 17/12: a learned voice admits 11 % of strangers here, 83 % at 0.25 (Task 13 re-run)
ENROLLED_BLOCK = 0.35      # owner, 17/12: a window or group this near an enrolled person is that person, never voz_N
MERGE_MARGIN = 0.10        # a guided enrolment takes a learned voice at gate threshold + 0.1 (spec Part 6), 0.35 at most
MIN_WINDOWS, MIN_CONVERSATIONS, MIN_DAYS = 6, 3, 2
EXPIRY_DAYS = 30
PENDING_WINDOWS, PENDING_CONVERSATIONS = 4, 2   # "almost learned": 4 of 6 windows or 2 of 3 conversations
PENDING_STALL_DAYS = 7
MAX_TURNS = 6
NAME = re.compile(r"^voz_(\d{1,4})$")
_lock = threading.Lock()


def _dir(sat: str) -> str:
    return os.path.join(sg.BASE, "learned", sat)


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n > 1e-9 else None


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _day_index(day: str) -> int:
    return int(time.mktime(time.strptime(day, "%Y-%m-%d")) // 86400)


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _dm(day: str) -> str:
    return day[8:10] + "/" + day[5:7]


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _state(sat: str) -> dict:
    return _read_json(os.path.join(_dir(sat), "state.json"), {})


def _save_state(sat: str, state: dict) -> None:
    sg._write_json(os.path.join(_dir(sat), "state.json"), state)


def device(sat: str) -> str:
    """How a notice names this satellite: the room the gateway last sent, else the owner's name, else the id."""
    from . import satellite_names  # noqa: PLC0415

    return satellite_names.naming(sat, _state(sat).get("room"))


# ---- collection -------------------------------------------------------------------------------------------------

def _windows_file(sat: str) -> str:
    return os.path.join(_dir(sat), "collected.ndjson")


def collected(sat: str) -> list[dict]:
    out = []
    try:
        with open(_windows_file(sat), encoding="utf-8") as f:
            for raw in f:
                try:
                    row = json.loads(raw)
                    v = row["vector"]
                    if isinstance(row["conv"], str) and isinstance(row["day"], str) and isinstance(v, list) and v:
                        _day_index(row["day"])
                        out.append(row)
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return out


def _rewrite(sat: str, rows: list[dict]) -> None:
    os.makedirs(_dir(sat), exist_ok=True)
    tmp = _windows_file(sat) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    os.replace(tmp, _windows_file(sat))


def enrolled_vectors(gate, sat: str) -> list[list]:
    """The effective (grown) vectors of the enrolled people of this satellite, unit length."""
    return [sg._effective(p) for p in gate._profiles(sat).values()]


def collect_turn(sat: str, conversation: str, day: str, vectors: list, threshold: float, enrolled: list,
                 room: str | None = None) -> str:
    """Keep one turn's window vectors. Returns "stored", "empty", "two_voices" or "enrolled"."""
    vs = [u for u in (_unit([float(x) for x in v]) for v in vectors) if u is not None]
    if not vs:
        return "empty"
    if any(_dot(vs[i], vs[j]) < threshold for i in range(len(vs)) for j in range(i + 1, len(vs))):
        return "two_voices"
    if any(len(e) == len(v) and _dot(v, e) >= ENROLLED_BLOCK for v in vs for e in enrolled):
        return "enrolled"   # a known person: the gateway's refine path grows that profile (4.1), never a voz_N
    with _lock:
        os.makedirs(_dir(sat), exist_ok=True)
        with open(_windows_file(sat), "a", encoding="utf-8") as f:
            for v in vs:
                f.write(json.dumps({"conv": conversation, "day": day, "vector": v}) + "\n")
        if room:
            st = _state(sat)
            st["room"] = room
            _save_state(sat, st)
    return "stored"


# ---- profiles ---------------------------------------------------------------------------------------------------

def profiles(sat: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        names = sorted(os.listdir(_dir(sat)))
    except OSError:
        return out
    for n in names:
        if n.endswith(".json") and NAME.match(n[:-5]):
            p = sg._read_profile(os.path.join(_dir(sat), n))
            if p and isinstance(p.get("vector"), list):
                out[n[:-5]] = p
    return out


def touch(sat: str, name: str, now: float | None = None) -> None:
    """The gate accepted a window as this learned voice: note the day (one write per day at most). Best effort: it runs
    inside `score`, which must answer within the gateway's 1 s deadline, so when the night pass holds the lock (the
    whole grouping) the note is skipped; a later window of the day writes it."""
    if not NAME.match(name):
        return
    now = time.time() if now is None else now
    path = os.path.join(_dir(sat), name + ".json")
    if not _lock.acquire(blocking=False):
        return
    try:
        p = sg._read_profile(path)
        if p is None or p.get("last_match") == _today(now):
            return
        p["last_match"] = _today(now)
        sg._write_json(path, p)
    finally:
        _lock.release()


def forget(sat: str, name: str, threshold: float) -> bool:
    """Delete a learned voice and its windows, or the next night pass learns it again from them. The windows are the
    groups that would make this voice (grouped as `group` does, at the gate `threshold`) and any window at
    ENROLLED_BLOCK or more of it. New conversations can teach the voice again."""
    if not NAME.match(name):
        return False
    path = os.path.join(_dir(sat), name + ".json")
    with _lock:
        p = sg._read_profile(path)
        voice = _unit(p["vector"]) if p and isinstance(p.get("vector"), list) else None
        try:
            os.remove(path)
        except OSError:
            return False
        if voice is None:
            return True
        rows = collected(sat)
        same = [r for r in rows if len(r["vector"]) == len(voice)]
        vectors = [_unit(r["vector"]) or r["vector"] for r in same]
        drop = {i for i, v in enumerate(vectors) if _dot(v, voice) >= ENROLLED_BLOCK}
        for g in _clusters(vectors, threshold) if vectors else []:
            centre = _centre([same[i] for i in g])
            if centre is not None and _dot(centre, voice) >= LEARNED_THRESHOLD:
                drop.update(g)
        if drop:
            gone = {id(same[i]) for i in drop}
            _rewrite(sat, [r for r in rows if id(r) not in gone])
        return True


def listing(sat: str) -> list[dict]:
    return [{"name": n, "windows": p.get("windows"), "conversations": p.get("conversations"), "days": p.get("days"),
             "first": p.get("first"), "last": p.get("last"), "created": p.get("created"),
             "last_match": p.get("last_match")} for n, p in profiles(sat).items()]


def merge_on_enrolment(sat: str, person: str, vector: list, threshold: float) -> list[str]:
    """A guided enrolment of `person` takes every learned voice at cosine >= threshold + 0.1, or at ENROLLED_BLOCK when
    that is lower (at that cosine its windows are dropped as the person's): the learned profile is
    deleted (the person's own profile grows from now on) and the collected windows that match the person at
    ENROLLED_BLOCK or more are dropped. Returns the merged names."""
    e = _unit([float(x) for x in vector])
    if e is None:
        return []
    merged = []
    bar = min(threshold + MERGE_MARGIN, ENROLLED_BLOCK)
    with _lock:
        for name, p in profiles(sat).items():
            v = _unit(p["vector"])
            if v is not None and len(v) == len(e) and _dot(v, e) >= bar:
                os.remove(os.path.join(_dir(sat), name + ".json"))
                merged.append(name)
        rows = collected(sat)
        keep = [r for r in rows if not (len(r["vector"]) == len(e) and _dot(_unit(r["vector"]) or e, e) >= ENROLLED_BLOCK)]
        if len(keep) != len(rows):
            _rewrite(sat, keep)
    return merged


# ---- nightly grouping -------------------------------------------------------------------------------------------

def _clusters(vectors: list, cut: float) -> list[list[int]]:
    """Average linkage on cosine; two groups join while the mean cosine between them is at or above `cut`."""
    groups = [[i] for i in range(len(vectors))]
    sim = [[_dot(a, b) for b in vectors] for a in vectors]
    while len(groups) > 1:
        best, bi, bj = -2.0, -1, -1
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                m = sum(sim[a][b] for a in groups[i] for b in groups[j]) / (len(groups[i]) * len(groups[j]))
                if m > best:
                    best, bi, bj = m, i, j
        if best < cut:
            break
        groups[bi] += groups.pop(bj)
    return groups


def _centre(rows: list[dict]) -> list:
    return _unit([sum(c) / len(rows) for c in zip(*(r["vector"] for r in rows))])


def group(sat: str, now: float, threshold: float, enrolled: list) -> dict:
    """The nightly pass of one satellite. Returns {"notices": [(kind, data)], "measures": {...}, "old", "new"}."""
    today = _day_index(_today(now))
    with _lock:
        rows = [r for r in collected(sat) if today - _day_index(r["day"]) < EXPIRY_DAYS]
        if os.path.exists(_windows_file(sat)):
            _rewrite(sat, rows)  # windows older than 30 days are deleted
        dims = {len(r["vector"]) for r in rows}
        if len(dims) > 1:  # a model change: keep the newest dimension only
            dim = len(rows[-1]["vector"])
            rows = [r for r in rows if len(r["vector"]) == dim]
        vectors = [_unit(r["vector"]) for r in rows]
        state = _state(sat)
        old_profiles = profiles(sat)
        notices: list[tuple[str, dict]] = []
        onde = device(sat)
        used: set[str] = set()
        made = 0
        pending_now = []
        blocked = 0
        for g in _clusters(vectors, threshold) if vectors else []:
            members = [rows[i] for i in g]
            centre = _centre(members)
            n_conv = len({r["conv"] for r in members})
            days = sorted({r["day"] for r in members})
            if centre is None:
                continue
            if any(len(e) == len(centre) and _dot(centre, e) >= ENROLLED_BLOCK for e in enrolled):
                blocked += 1
                continue
            if len(members) >= MIN_WINDOWS and n_conv >= MIN_CONVERSATIONS and len(days) >= MIN_DAYS:
                best, best_cos = None, LEARNED_THRESHOLD
                for name, p in old_profiles.items():
                    v = _unit(p["vector"])
                    if name not in used and v is not None and len(v) == len(centre) and _dot(v, centre) >= best_cos:
                        best, best_cos = name, _dot(v, centre)
                info = {"windows": len(members), "conversations": n_conv, "days": len(days),
                        "first": days[0], "last": days[-1]}
                if best is None:
                    number = int(state.get("next", 1))
                    state["next"] = number + 1
                    best = "voz_%d" % number
                    prof = {"dim": len(centre), "created": _today(now), "last_match": None}
                    made += 1
                    notices.append(("voice_learned", {"device": onde, "name": best, "windows": len(members),
                                                      "conversations": n_conv, "from": _dm(days[0]),
                                                      "to": _dm(days[-1])}))
                else:
                    prof = dict(old_profiles[best])
                prof.update(info, vector=centre, dim=len(centre))
                prof["online"] = {"mean": None, "n": 0}  # a learned voice does not grow (deferred, owner 17/12)
                sg._write_json(os.path.join(_dir(sat), best + ".json"), prof)
                used.add(best)
            elif len(members) >= PENDING_WINDOWS or n_conv >= PENDING_CONVERSATIONS:
                pending_now.append({"vector": centre, "windows": len(members), "conversations": n_conv})
        removed = []
        for name, p in old_profiles.items():
            if name in used:
                continue
            last = p.get("last_match") or p.get("created") or _today(now)
            try:
                stale = today - _day_index(last) >= EXPIRY_DAYS
            except (ValueError, TypeError):
                stale = True
            if stale:
                os.remove(os.path.join(_dir(sat), name + ".json"))
                removed.append(name)
        # a group that a learned voice already covers (its older windows expired, say) is not a new voice
        learned = [v for v in (_unit(p["vector"]) for p in profiles(sat).values()) if v is not None]
        pending_now = [g for g in pending_now if not any(
            len(v) == len(g["vector"]) and _dot(v, g["vector"]) >= LEARNED_THRESHOLD for v in learned)]
        state["pending"] = _pending(state.get("pending"), pending_now, now, onde, notices)
        _save_state(sat, state)
    new_profiles = len(profiles(sat))
    return {"notices": notices, "old": len(old_profiles), "new": new_profiles,
            "measures": {"windows": len(rows), "learned": made, "removed": len(removed), "blocked_enrolled": blocked,
                         "pending": len(pending_now), "threshold": float(threshold)}}


def _pending(before, now_groups: list, now: float, onde: str, notices: list) -> list:
    """`voice_pending`: a group that has almost enough and has not grown for PENDING_STALL_DAYS. One notice per stall;
    the group growing again arms it again. Groups are followed night to night by their centre."""
    before = before if isinstance(before, list) else []
    out = []
    for g in now_groups:
        prev = None
        for p in before:
            v = p.get("vector")
            if isinstance(v, list) and len(v) == len(g["vector"]) and _dot(v, g["vector"]) >= LEARNED_THRESHOLD:
                if prev is None or _dot(v, g["vector"]) > _dot(prev["vector"], g["vector"]):
                    prev = p
        if prev is None or g["windows"] > int(prev.get("windows", 0)) or g["conversations"] > int(prev.get("conversations", 0)):
            entry = dict(g, grown=_today(now), notified=False)
        else:
            entry = dict(g, grown=prev.get("grown") or _today(now), notified=bool(prev.get("notified")))
        try:
            stalled = _day_index(_today(now)) - _day_index(entry["grown"]) >= PENDING_STALL_DAYS
        except (ValueError, TypeError):
            stalled = False
        if stalled and not entry["notified"]:
            notices.append(("voice_pending", {"device": onde, "windows": g["windows"],
                                              "conversations": g["conversations"], "since": _dm(entry["grown"]),
                                              "group": len(out) + 1}))
            entry["notified"] = True
        out.append(entry)
    return out


def sats() -> list[str]:
    from .negatives import SAT_ID  # noqa: PLC0415

    try:
        return sorted(n for n in os.listdir(os.path.join(sg.BASE, "learned")) if SAT_ID.match(n))
    except OSError:
        return []


def night_pass(gate, outbox, now: float | None = None) -> list[str]:
    """Group every satellite with collected windows; notices to `outbox`; one `learned_voice` decision line each."""
    from . import voice_decisions  # noqa: PLC0415

    now = time.time() if now is None else now
    done = []
    for sat in sats():
        res = group(sat, now, gate.threshold(sat), enrolled_vectors(gate, sat))
        for kind, data in res["notices"]:
            if outbox is not None:
                outbox.add(kind, data)
        try:
            voice_decisions.record("learned_voice", sat, res["old"], res["new"], res["measures"], True, "nightly")
        except (OSError, ValueError):
            pass
        done.append(sat)
    return done
