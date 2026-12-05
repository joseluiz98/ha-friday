"""Speaker-embedding gate, server backend (spec 2026-11-26-two-beam-listening D7; TV-proof spec, CAM++).

Enrolls each person from the satellite's own XVF recordings (`<root>/<sat>/vozes/<person>/atual/*.wav`, never the
mic folders, `reprovado`, `novo_*` or the Jabra ones) and scores a 1-3 s utterance by cosine similarity against the
person's profile. A profile is the enrollment mean plus an online mean that `refine` keeps updating from windows that
already match the person well. Still shadow: nothing here decides anything yet. The model and `sherpa_onnx`/`numpy`
are loaded lazily, so a missing model just means `available: False`.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import json
import logging
import math
import os
import re
import struct
import sys
import threading
import time
import wave
from typing import Callable

from aiohttp import web

LOG = logging.getLogger("friday_server_agent.speaker_gate")
BASE = os.environ.get("FRIDAY_SPEAKER_GATE_DIR", "/srv/friday/state/speaker-gate")
MODEL = os.path.join(BASE, "campplus_16k.onnx")
ENROLL_DIR = os.path.join(BASE, "enroll")
THRESH_DIR = os.path.join(BASE, "thresholds")
WIN_S = 3.0
HOP_S = 1.5
RATE = 16000
MIN_S, MAX_S = 0.5, 3.0
DEFAULT_THRESHOLD = 0.47
REFINE_MARGIN = 0.05
ONLINE_CAP = 200
ALPHA = 1.0 / ONLINE_CAP
_LOG_EVERY_S = 60.0
_PERSON = re.compile(r"^(?![._])[^/\\\x00]{1,64}$")  # no path pieces, no dotfiles, no "_" program folders

Extractor = Callable[[list], list]


def _default_factory(model: str) -> Extractor:
    import numpy as np  # noqa: PLC0415  (never at module top: CI has no sherpa-onnx)
    import sherpa_onnx  # noqa: PLC0415

    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=model, num_threads=1)
    ext = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)

    def run(samples: list) -> list:
        st = ext.create_stream()
        st.accept_waveform(RATE, np.asarray(samples, dtype=np.float32))
        st.input_finished()
        return [float(x) for x in ext.compute(st)]

    return run


def _norm(v: list) -> list:
    n = math.sqrt(sum(x * x for x in v)) + 1e-9
    return [x / n for x in v]


def _mean(vs: list) -> list:
    return [sum(c) / len(vs) for c in zip(*vs)]


def _cos(a: list, b: list) -> float:
    return sum(x * y for x, y in zip(_norm(a), _norm(b)))


def _windows(samples: list) -> list:
    w, h = int(WIN_S * RATE), int(HOP_S * RATE)
    if len(samples) <= w:
        return [samples] if samples else []
    return [samples[i:i + w] for i in range(0, len(samples) - w + 1, h)]


def _pcm_to_floats(pcm: bytes) -> list:
    n = len(pcm) // 2
    return [s / 32768.0 for s in struct.unpack("<%dh" % n, pcm[:n * 2])]


def _read_wav(path: str) -> list:
    with wave.open(path, "rb") as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("not 16 kHz mono int16")
        return _pcm_to_floats(w.readframes(w.getnframes()))


def _read_profile(path: str) -> dict | None:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _effective(profile: dict) -> list:
    """Enrollment anchor plus the online mean once it has at least one window."""
    online = profile.get("online") or {}
    mean = online.get("mean")
    if int(online.get("n") or 0) >= 1 and mean:
        return _norm([a + b for a, b in zip(profile["vector"], mean)])
    return profile["vector"]


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class SpeakerGate:
    def __init__(self, extractor_factory: Callable[[str], Extractor] | None = None):
        self._factory = extractor_factory or _default_factory
        self._extractor: Extractor | None = None
        self._lock = threading.Lock()  # enroll and refine rewrite the same profile files

    @property
    def available(self) -> bool:
        return os.path.isfile(MODEL)

    def _ext(self) -> Extractor:
        if self._extractor is None:
            self._extractor = self._factory(MODEL)
        return self._extractor

    def _embed(self, samples: list) -> list:
        ext = self._ext()
        return _mean([_norm(list(ext(w))) for w in _windows(samples)])

    def threshold(self, sat_id: str) -> float:
        try:
            with open(os.path.join(THRESH_DIR, sat_id + ".json")) as f:
                return float(json.load(f)["threshold"])
        except (OSError, ValueError, KeyError, TypeError):
            return DEFAULT_THRESHOLD

    def enroll(self, sat_id: str, voices_root: str) -> dict[str, int]:
        root = os.path.join(voices_root, sat_id, "vozes")
        out: dict[str, int] = {}
        if not self.available or not os.path.isdir(root):
            return out  # a missing root never wipes profiles (an unmounted disk looks like "everyone left")
        ext = self._ext()
        dest = os.path.join(ENROLL_DIR, sat_id)
        with self._lock:
            for person in sorted(os.listdir(root)):
                pdir = os.path.join(root, person, "atual")
                # `_negativos`, `_cache`: the voice-learning program's own folders, not people
                if person.startswith("_") or not _PERSON.match(person) or not os.path.isdir(pdir):
                    continue
                embs: list = []
                mtime = 0.0
                for n in sorted(os.listdir(pdir)):
                    if not n.lower().endswith(".wav"):
                        continue
                    path = os.path.join(pdir, n)
                    try:
                        samples = _read_wav(path)
                    except (OSError, ValueError, EOFError, wave.Error, struct.error) as err:
                        LOG.warning("speaker gate enroll: skipped a file (%s)", type(err).__name__)
                        continue
                    mtime = max(mtime, os.path.getmtime(path))
                    embs.extend(_norm(list(ext(w))) for w in _windows(samples))
                if not embs:
                    continue
                vec = _mean(embs)
                _write_json(os.path.join(dest, person + ".json"), {
                    "dim": len(vec), "vector": vec,
                    "online": {"mean": None, "n": 0}, "source_mtime": mtime,
                })
                out[person] = len(embs)
            present = set(out)
            if os.path.isdir(dest):
                for fn in os.listdir(dest):
                    if fn.endswith(".json") and fn[:-5] not in present:
                        os.remove(os.path.join(dest, fn))
        return out

    def _profiles(self, sat_id: str) -> dict[str, dict]:
        d = os.path.join(ENROLL_DIR, sat_id)
        res: dict[str, dict] = {}
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return res
        for n in names:
            if n.endswith(".json"):
                prof = _read_profile(os.path.join(d, n))
                if prof and "vector" in prof:
                    res[n[:-5]] = prof
        return res

    def score(self, sat_id: str, pcm16: bytes) -> dict:
        if not self.available:
            return {"available": False}
        thr = self.threshold(sat_id)
        profiles = self._profiles(sat_id)
        scores: dict[str, float] = {}
        if profiles:
            emb = self._embed(_pcm_to_floats(pcm16))
            scores = {p: _cos(emb, _effective(prof)) for p, prof in profiles.items()}
        best = max(scores, key=scores.get) if scores else None
        return {"available": True, "scores": scores, "best": best,
                "score": scores[best] if best else None, "threshold": thr}

    def refine(self, sat_id: str, person: str, pcm16: bytes) -> bool:
        """Fold one window into the person's online mean, only if it already matches them well."""
        if not self.available or not _PERSON.match(person):
            return False
        path = os.path.join(ENROLL_DIR, sat_id, person + ".json")
        with self._lock:
            prof = _read_profile(path)
            if prof is None or "vector" not in prof:
                return False
            emb = _norm(self._embed(_pcm_to_floats(pcm16)))
            if _cos(emb, _effective(prof)) < self.threshold(sat_id) + REFINE_MARGIN:
                return False
            online = prof.get("online") or {}
            n, mean = int(online.get("n") or 0), online.get("mean")
            if n == 0 or not mean:
                mean, n = emb, 1
            elif n < ONLINE_CAP:
                mean = [(m * n + e) / (n + 1) for m, e in zip(mean, emb)]
                n += 1
            else:
                mean = [m * (1 - ALPHA) + e * ALPHA for m, e in zip(mean, emb)]
            prof["online"] = {"mean": mean, "n": n}
            _write_json(path, prof)
        return True


_last_log = [0.0]


def _log_error(err: Exception) -> None:
    now = time.monotonic()
    if now - _last_log[0] >= _LOG_EVERY_S:
        _last_log[0] = now
        LOG.warning("speaker gate: %s", type(err).__name__)


def add_routes(app: web.Application, gate: SpeakerGate | None = None) -> None:
    from .negatives import SAT_ID  # same pattern as the OTA routes

    gate = gate or SpeakerGate()

    async def _body_pcm(request: web.Request, need_person: bool = False):
        body = await request.json()
        sat = body["sat_id"]
        person = body["person"] if need_person else None
        pcm = base64.b64decode(body["pcm16_b64"], validate=True)
        if not isinstance(sat, str) or not SAT_ID.match(sat):
            raise ValueError("sat_id")
        if need_person and (not isinstance(person, str) or not _PERSON.match(person)):
            raise ValueError("person")
        if not MIN_S * RATE * 2 <= len(pcm) <= MAX_S * RATE * 2:
            raise ValueError("length")
        return sat, person, pcm

    async def score(request: web.Request) -> web.Response:
        if request.remote != "127.0.0.1":
            return web.Response(status=403)
        try:
            sat, _, pcm = await _body_pcm(request)
        except (ValueError, KeyError, TypeError, binascii.Error) as err:
            return web.json_response({"ok": False, "error": str(err) if isinstance(err, ValueError) else "bad body"}, status=400)
        try:
            return web.json_response(await asyncio.to_thread(gate.score, sat, pcm))
        except Exception as err:  # noqa: BLE001
            _log_error(err)
            return web.json_response({"ok": False, "error": "internal"}, status=500)

    async def refine(request: web.Request) -> web.Response:
        if request.remote != "127.0.0.1":
            return web.Response(status=403)
        try:
            sat, person, pcm = await _body_pcm(request, need_person=True)
        except (ValueError, KeyError, TypeError, binascii.Error) as err:
            return web.json_response({"ok": False, "error": str(err) if isinstance(err, ValueError) else "bad body"}, status=400)
        try:
            updated = await asyncio.to_thread(gate.refine, sat, person, pcm)
            return web.json_response({"ok": True, "updated": updated})
        except Exception as err:  # noqa: BLE001
            _log_error(err)
            return web.json_response({"ok": False, "error": "internal"}, status=500)

    app.router.add_post("/v1/speaker_gate/score", score)
    app.router.add_post("/v1/speaker_gate/refine", refine)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="speaker_gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    en = sub.add_parser("enroll")
    en.add_argument("--sat", required=True)
    en.add_argument("--voices-root", default=os.environ.get("FRIDAY_WAKEWORD_INCOMING", "/srv/wakeword-data/incoming"))
    args = ap.parse_args(argv)
    gate = SpeakerGate()
    if not gate.available:
        print("speaker gate: model missing, run tools/speaker_gate/fetch_model.sh", file=sys.stderr)
        return 1
    res = gate.enroll(args.sat, args.voices_root)
    print("enrolled %s: %s" % (args.sat, ", ".join("%s=%d windows" % kv for kv in res.items()) or "nobody"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
