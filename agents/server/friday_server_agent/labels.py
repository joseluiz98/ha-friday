"""Clips and labels for the labelling page (spec 2026-12-14 Part 8; plan Task 16a).

The panel of the integration (admin only, behind the Home Assistant login) lists short clips around events, plays them
and stores four answers per clip. This module is the server side:

    GET  /v1/labels/clips?kind=<kind>&since=<iso>&limit=<n>
                                                    -> [{id, kind, sat, at, seconds, labelled, has_context}], newest first;
                                                       `labelled` is true when labels.ndjson has a line for the clip;
                                                       `limit` defaults to 200 and is capped at 1000 (the newest are kept);
                                                       `sample=N` (1-50) instead gives N clips drawn at random among the
                                                       ones with no label yet (fewer if fewer exist; `limit` is ignored)
    GET  /v1/labels/clips/<id>/audio                -> the WAV as it is on disk (audio/wav)
    GET  /v1/labels/clips/<id>/context[?seconds=N]  -> the ~30 s `contexto_<clip>.wav` kept next to the clip (satellite
                                                       uploads only); with `seconds` (1-30), its LAST N seconds, in the
                                                       file's own format. 404 when the clip has no context file.
    POST /v1/labels {clip, who, for_her, wake_said, whole, by}
                                                    -> appends one line to <labels>/labels.ndjson

Sources (read only; the audio is streamed from where it is and never copied):

* `activation`, `near_miss`, `barred`: the satellites' nightly uploads,
  `<incoming>/<sat>/gravacoes/ativacoes/*.wav` (the 30 s `contexto_*` files next to them are not clips: skipped; they
  are reachable only through the context route of their own clip, and `has_context` says whether one exists).
  `barred` holds the wake words the verifier, the voice check, the patience rule or the shadow mode refused.
* `gate`: the audio the voice gate dropped or cut, `<gate>/<YYYY-MM-DD>/*.wav` (the gateway keeps 7 days).
* `session`: guided and Echo comparison sessions, `<sessions>/*.wav` and `<sessions>/<folder>/*.wav`.

A clip id is `sha256(source, path under the source)[:24]` in hex. It is opaque: the routes never turn an id into a path.
They list the sources again, and serve the file the listing itself found. Symbolic links are never followed or listed.

Every route needs the integration's own bearer token (the agent token), checked in constant time.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import os
import random
import re
import stat
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterator

from aiohttp import web

from .negatives import INCOMING, SAT_ID

KINDS = ("activation", "near_miss", "barred", "gate", "session")
ANSWERS = {
    "who": ("owner", "resident2", "visitor", "tv", "nobody", "unknown"),
    "for_her": ("yes", "no", "unknown"),
    "wake_said": ("yes", "no", "unknown"),
    "whole": ("whole", "cut_start", "cut_end", "tv_attached", "unknown"),
}
ID = re.compile(r"^[0-9a-f]{24}$")
_WAV_NAME = re.compile(r"^[A-Za-z0-9_-]+\.wav$")
_STAMP = re.compile(r"(\d{8})_(\d{6})\.wav$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BY_MAX = 64
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
MAX_SAMPLE = 50
CONTEXT_PREFIX = "contexto_"  # satellite/program/contexto.py: the ~30 s next to a clip
MAX_CONTEXT_S = 30
_lock = threading.Lock()


@dataclass(frozen=True)
class Roots:
    incoming: str
    gate: str
    sessions: str
    labels: str

    @classmethod
    def default(cls) -> "Roots":
        """Read at call time, so a test (or the install) can move every folder with the environment."""
        return cls(
            incoming=os.environ.get("FRIDAY_WAKEWORD_INCOMING", INCOMING),
            gate=os.environ.get("FRIDAY_VOICE_GATE_AUDIO", "/srv/friday/state/voice-gate/audio"),
            sessions=os.environ.get("FRIDAY_LABEL_SESSIONS", "/srv/wakeword-data/labels/sessions"),
            labels=os.environ.get("FRIDAY_LABELS_DIR", "/srv/friday/state/labels"))


def ensure_folders(roots: Roots) -> None:
    """The sessions folder is created empty (best effort: a read-only mount only means no sessions to list)."""
    try:
        os.makedirs(roots.sessions, exist_ok=True)
    except OSError:
        pass


def _entries(folder: str) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_dir(e: os.DirEntry) -> bool:
    try:
        return e.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _is_file(e: os.DirEntry) -> bool:
    try:
        return e.is_file(follow_symlinks=False)
    except OSError:
        return False


def _kind_of_activation_file(name: str) -> str | None:
    """The kind markers of the satellite's clip names (satellite/program/contexto.py and recordings.title_for)."""
    if name.startswith("contexto_"):
        return None
    if name.startswith("quase_") or "_quase_" in name:
        return "near_miss"
    if name.startswith(("sombra_", "barrada_", "sem_voz_")) or "_paciencia_" in name or "_sem_voz_" in name:
        return "barred"
    return "activation"


def _seconds(path: str) -> float | None:
    try:
        with wave.open(path, "rb") as w:
            rate, frames = w.getframerate(), w.getnframes()
    except (wave.Error, EOFError, OSError):
        return None
    return round(frames / rate, 1) if rate > 0 and frames > 0 else None


def _when(name: str, path: str) -> float | None:
    m = _STAMP.search(name)
    if m:
        try:
            return datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S").timestamp()  # the satellite's clock, read as local
        except ValueError:
            pass
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def _candidates(roots: Roots) -> Iterator[tuple[str, str, str | None, str, str]]:
    """(kind, source key, sat, relative path, absolute path) of every candidate .wav; links are never followed."""
    for sat in _entries(roots.incoming):
        if not (SAT_ID.match(sat.name) and _is_dir(sat)):
            continue
        folder = os.path.join(sat.path, "gravacoes", "ativacoes")
        for f in _entries(folder):
            kind = _kind_of_activation_file(f.name)
            if kind and _WAV_NAME.match(f.name) and _is_file(f):
                yield kind, "incoming", sat.name, f"{sat.name}/{f.name}", f.path
    for day in _entries(roots.gate):
        if not (_DAY.match(day.name) and _is_dir(day)):
            continue
        for f in _entries(day.path):
            if _WAV_NAME.match(f.name) and _is_file(f):
                yield "gate", "gate", None, f"{day.name}/{f.name}", f.path
    stack = [(roots.sessions, "", 0)]
    while stack:
        folder, rel, depth = stack.pop()
        for e in _entries(folder):
            if _is_file(e) and _WAV_NAME.match(e.name):
                yield "session", "sessions", None, f"{rel}{e.name}", e.path
            elif _is_dir(e) and depth < 1 and re.fullmatch(r"[A-Za-z0-9_.-]+", e.name):
                stack.append((e.path, f"{rel}{e.name}/", depth + 1))


def _clip_id(source: str, rel: str) -> str:
    return hashlib.sha256(f"{source}\0{rel}".encode()).hexdigest()[:24]


def _scan(roots: Roots) -> list[tuple[dict, float, str]]:
    """[(clip, epoch, absolute path)] newest first; files that are not readable WAVs are left out."""
    out = []
    for kind, source, sat, rel, path in _candidates(roots):
        seconds = _seconds(path)
        at = _when(os.path.basename(path), path)
        if seconds is None or at is None:
            continue
        iso = datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")
        out.append(({"id": _clip_id(source, rel), "kind": kind, "sat": sat, "at": iso, "seconds": seconds}, at, path))
    out.sort(key=lambda t: (t[1], t[0]["id"]), reverse=True)
    return out


def labelled_ids(roots: Roots) -> set[str]:
    """Ids of the clips that have at least one line in labels.ndjson (damaged or foreign lines are skipped)."""
    out: set[str] = set()
    try:
        with open(os.path.join(roots.labels, "labels.ndjson"), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    clip = json.loads(line).get("clip")
                except (ValueError, AttributeError):
                    continue
                if isinstance(clip, str) and ID.match(clip):
                    out.add(clip)
    except OSError:
        pass
    return out


def _context_of(path: str, sat: str | None) -> str | None:
    """The context file next to an uploaded clip (a regular file, never a link), or None. Only satellite uploads have one."""
    if sat is None:
        return None
    ctx = os.path.join(os.path.dirname(path), CONTEXT_PREFIX + os.path.basename(path))
    try:
        return ctx if stat.S_ISREG(os.lstat(ctx).st_mode) else None
    except OSError:
        return None


def list_clips(roots: Roots, kind: str | None = None, since: float | None = None,
               limit: int = DEFAULT_LIMIT, sample: int | None = None) -> list[dict]:
    """Newest first, after the kind and since filters; at most `limit` (never more than MAX_LIMIT).

    With `sample`: that many clips (at most MAX_SAMPLE) drawn at random, without repeats, among the clips with no label
    yet; the order of the answer is the draw's, not the time's. The draw is uniform: a clip's length never weights it."""
    picked = [(c, path) for c, at, path in _scan(roots)
              if (kind is None or c["kind"] == kind) and (since is None or at >= since)]
    done = labelled_ids(roots)
    if sample is not None:
        open_ = [t for t in picked if t[0]["id"] not in done]
        picked = random.sample(open_, min(max(1, sample), MAX_SAMPLE, len(open_)))
    else:
        picked = picked[:max(1, min(limit, MAX_LIMIT))]
    return [{**c, "labelled": c["id"] in done, "has_context": _context_of(path, c["sat"]) is not None}
            for c, path in picked]


def find_clip(roots: Roots, clip_id: str) -> str | None:
    """The path of the clip with this id, or None. The id is only compared with the ids of the listing."""
    if not isinstance(clip_id, str) or not ID.match(clip_id):
        return None
    for c, _, path in _scan(roots):
        if c["id"] == clip_id:
            return path
    return None


def find_context(roots: Roots, clip_id: str) -> str | None:
    """The context file of the clip with this id (found through the listing, like the clip itself), or None."""
    if not isinstance(clip_id, str) or not ID.match(clip_id):
        return None
    for c, _, path in _scan(roots):
        if c["id"] == clip_id:
            return _context_of(path, c["sat"])
    return None


def tail_of(path: str, seconds: int) -> bytes:
    """The last `seconds` of a WAV, in the file's own format. A file shorter than that, or one the wave module cannot
    read, comes back as it is on disk."""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            keep = int(w.getframerate() * seconds)
            total = w.getnframes()
            if total <= keep or keep <= 0:
                return raw
            w.setpos(total - keep)
            frames = w.readframes(keep)
            params = w.getparams()
    except (wave.Error, EOFError):
        return raw
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


def validate_label(body) -> tuple[dict | None, str]:
    """(label without the time, "") or (None, reason). Every answer is required, and only the listed ones are allowed."""
    if not isinstance(body, dict):
        return None, "body"
    if set(body) != {"clip", "by", *ANSWERS}:
        return None, "fields"
    if not isinstance(body["clip"], str) or not ID.match(body["clip"]):
        return None, "clip"
    for key, allowed in ANSWERS.items():
        if not isinstance(body[key], str) or body[key] not in allowed:
            return None, key
    by = body["by"]
    if not isinstance(by, str) or not by.strip() or len(by) > BY_MAX:
        return None, "by"
    return {"clip": body["clip"], **{k: body[k] for k in ANSWERS}, "by": by}, ""


def append_label(roots: Roots, label: dict, now: float | None = None) -> dict:
    """Appends one line to labels.ndjson (never rewritten; a later line for the same clip supersedes the earlier)."""
    row = {**label, "at": datetime.fromtimestamp(time.time() if now is None else now).astimezone()
           .isoformat(timespec="seconds")}
    line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    os.makedirs(roots.labels, mode=0o700, exist_ok=True)
    with _lock:
        fd = os.open(os.path.join(roots.labels, "labels.ndjson"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)
    return row


def add_routes(app: web.Application, token: Callable[[], str], roots: Roots | None = None) -> None:
    """`token()` is the integration's bearer token (the agent token). `roots` default to the VM's folders."""
    def roots_now() -> Roots:
        return roots or Roots.default()

    def authorized(request: web.Request) -> bool:
        want = token() or ""
        header = request.headers.get("Authorization", "")
        got = header[7:] if header.startswith("Bearer ") else ""
        return bool(want) and bool(got) and hmac.compare_digest(got.encode(), want.encode())

    async def clips(request: web.Request) -> web.Response:
        if not authorized(request):
            return web.Response(status=401)
        kind = request.query.get("kind") or None
        if kind is not None and kind not in KINDS:
            return web.json_response({"ok": False, "error": "kind"}, status=400)
        since = None
        if request.query.get("since"):
            try:
                since = datetime.fromisoformat(request.query["since"]).astimezone().timestamp()
            except ValueError:
                return web.json_response({"ok": False, "error": "since"}, status=400)
        sample = None
        if "sample" in request.query:
            try:
                sample = int(request.query["sample"])
            except ValueError:
                sample = 0
            if not 1 <= sample <= MAX_SAMPLE:
                return web.json_response({"ok": False, "error": "sample"}, status=400)
        limit = DEFAULT_LIMIT
        if "limit" in request.query:
            try:
                limit = int(request.query["limit"])
            except ValueError:
                limit = 0
            if limit < 1:
                return web.json_response({"ok": False, "error": "limit"}, status=400)
        return web.json_response(await asyncio.to_thread(list_clips, roots_now(), kind, since, limit, sample))

    async def audio(request: web.Request) -> web.StreamResponse:
        if not authorized(request):
            return web.Response(status=401)
        path = await asyncio.to_thread(find_clip, roots_now(), request.match_info["id"])
        if path is None:
            return web.Response(status=404)
        return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "private, no-store"})

    async def context(request: web.Request) -> web.StreamResponse:
        if not authorized(request):
            return web.Response(status=401)
        seconds = None
        if "seconds" in request.query:
            try:
                seconds = int(request.query["seconds"])
            except ValueError:
                seconds = 0
            if not 1 <= seconds <= MAX_CONTEXT_S:
                return web.json_response({"ok": False, "error": "seconds"}, status=400)
        path = await asyncio.to_thread(find_context, roots_now(), request.match_info["id"])
        if path is None:
            return web.Response(status=404)
        headers = {"Content-Type": "audio/wav", "Cache-Control": "private, no-store"}
        if seconds is None:
            return web.FileResponse(path, headers=headers)
        try:
            body = await asyncio.to_thread(tail_of, path, seconds)
        except OSError:
            return web.Response(status=404)
        return web.Response(body=body, headers=headers)

    async def label(request: web.Request) -> web.Response:
        if not authorized(request):
            return web.Response(status=401)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "json"}, status=400)
        row, reason = validate_label(body)
        if row is None:
            return web.json_response({"ok": False, "error": reason}, status=400)
        if await asyncio.to_thread(find_clip, roots_now(), row["clip"]) is None:
            return web.json_response({"ok": False, "error": "unknown_clip"}, status=404)
        saved = await asyncio.to_thread(append_label, roots_now(), row)
        return web.json_response({"ok": True, "at": saved["at"]})

    app.router.add_get("/v1/labels/clips", clips)
    app.router.add_get("/v1/labels/clips/{id}/audio", audio)
    app.router.add_get("/v1/labels/clips/{id}/context", context)
    app.router.add_post("/v1/labels", label)
