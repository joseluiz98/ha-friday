"""Speaker-embedding gate, server backend (spec 2026-11-26-two-beam-listening D7; TV-proof spec; ECAPA since v0.5.0).

Enrolls each person from the satellite's own XVF recordings (`<root>/<sat>/vozes/<person>/atual/*.wav`, never the
mic folders, `reprovado`, `novo_*` or the Jabra ones) and scores a 1-3 s utterance by cosine similarity against the
person's profile. A profile is normalise(N0 * e + sum of w_i * x_i): e is the unit enrolment mean (the anchor, N0 =
200 windows), x_i the windows `refine` accepted with weight w_i (profile growth, owner 15/12). The model is SpeechBrain ECAPA (ONNX, `ecapa.py`) once `migrate_from_campp` has run and
written `model.json`; until then (or if the migration aborted) the old CAM++ model and constants stay in use. The model
and `onnxruntime`/`sherpa_onnx`/`numpy` are loaded lazily, so a missing model just means `available: False`.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import concurrent.futures
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import struct
import sys
import threading
import time
import wave
from typing import Callable

from aiohttp import web

from friday_agent_core.notices import Outbox

from . import satellite_names
from . import voice_decisions

LOG = logging.getLogger("friday_server_agent.speaker_gate")
BASE = os.environ.get("FRIDAY_SPEAKER_GATE_DIR", "/srv/friday/state/speaker-gate")
MODEL = os.path.join(BASE, "ecapa_voxceleb.onnx")       # vault: server/models/ecapa_voxceleb.onnx
MODEL_SHA256 = "941dfb10eceec74f5b6d031b914ba43653ac29e4596598700b29f921c7664208"
CAMPP_MODEL = os.path.join(BASE, "campplus_16k.onnx")  # only until the migration has run (or after it aborted)
MARKER = os.path.join(BASE, "model.json")
ENROLL_DIR = os.path.join(BASE, "enroll")
THRESH_DIR = os.path.join(BASE, "thresholds")
CAL_DIR = os.path.join(BASE, "calibration")  # 15/12: the TV windows' vectors of each calibration (no audio)
CAL_KEEP = 10                               # calibrations kept per satellite; the oldest go first
STAMP_FILE = os.path.join(BASE, "enroll_state.json")
WIN_S = 3.0
HOP_S = 1.5
RATE = 16000
MIN_S, MAX_S = 0.5, 3.0
COLLECT_MAX_S = 15.0     # one turn of the learned-voices collection: at most 15 s (the gateway trims it)
MAX_REFERENCE_DIM = 1024  # a reference longer than any speaker vector is malformed
# ECAPA, fitted on the 04/12 guided set (Task 11, 15/12): the 95th percentile of the best score over the 123 TV-only
# windows was 0.2465 (0.25 shipped, owner); the clamps are an estimate around it (per-session 0.23-0.27).
DEFAULT_THRESHOLD = 0.25
THRESHOLD_LO, THRESHOLD_HI = 0.15, 0.60  # M10: a hand-edited or corrupt file cannot drop every follow-up
CAMPP_DEFAULT_THRESHOLD = 0.47           # CAM++ values, used only while CAM++ is still the model
CAMPP_THRESHOLD_LO, CAMPP_THRESHOLD_HI = 0.30, 0.80
REFINE_MARGIN = 0.05
# Profile growth (owner, 15/12; docs/how-it-works/voice-turns-and-identity.md 4.1). The old running mean (cap 200)
# moved the profile to the room sound and the TV matched more; the anchor of 200 windows keeps it near the enrolment.
ANCHOR_N0 = 200.0
GROWTH_SPAN = 0.10              # weight = clip((score - threshold - REFINE_MARGIN) / GROWTH_SPAN, GROWTH_W_MIN, 1)
GROWTH_W_MIN = 0.1
ANCHOR_MIN_COS = 0.95           # an update that would take the profile under this cosine to e is skipped
ENROLL_MIN_SPEECH = 0.5         # with a VAD: an enrolment window needs >= 50 % speech (136 of 213 had less, 15/12)
_LOG_EVERY_S = 60.0
_PERSON = re.compile(r"^(?![._])[^/\\\x00]{1,64}$")  # no path pieces, no dotfiles, no "_" program folders
VOICES_ROOT = os.environ.get("FRIDAY_WAKEWORD_INCOMING", "/srv/wakeword-data/incoming")
REFERENCE_PERSON = "conversation"  # `person` of a window accepted by the conversation reference (Task 12)
SPEECH_DBFS = -50.0             # a calibration window counts as speech at RMS >= -50 dBFS
ENROLL_NATURAL_PREFIXES = ("sessao", "fala_livre")  # lowercase; enrollment prefers these files
ENROLL_MIN_DBFS = -45.0         # enrollment keeps only windows at RMS >= -45 dBFS (silence and breath are not voice)
CAL_MIN_SPEECH = 20             # fewer speech windows than this: no calibration
CAL_PERCENTILE = 0.95
CAL_LOW, CAL_HIGH = 0.15, 0.60  # a 95th percentile outside this band is refused (out_of_range); ECAPA scale
CAMPP_CAL_LOW, CAMPP_CAL_HIGH = 0.30, 0.80
CAL_MAX_S = 120.0               # calibration wav: at most two minutes
DRIFT_LOG_KEY = "speaker_gate_drift"

Extractor = Callable[[list], list]


def _default_factory(model: str) -> Extractor:
    """ECAPA: numpy filterbanks + the ONNX network, 192-d vectors."""
    from . import ecapa  # noqa: PLC0415

    return ecapa.extractor(model)


def _campp_factory(model: str) -> Extractor:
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


SAME_RECORDING_COS = 0.9999  # an enrolment vector at this cosine or more of the stored one is the same recording
SAME_PERSON_COS = 0.70   # two guided enrolments of one satellite at or over this are one person (owner, 22/12)


def _exact_cos(a, b) -> float:
    """Cosine without _cos's 1e-9 (that makes an exact 0.70 read 0.6999999986). A zero or invalid vector gives 0.0,
    the answer _cos gives for a zero vector; it never raises."""
    try:
        if len(a) != len(b):
            return 0.0
        dot = float(sum(float(x) * float(y) for x, y in zip(a, b)))
        na = math.sqrt(sum(float(x) * float(x) for x in a))
        nb = math.sqrt(sum(float(y) * float(y) for y in b))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not (na > 0.0 and nb > 0.0):  # also false for NaN
        return 0.0
    return dot / (na * nb)


def identities(profiles: dict[str, dict]) -> dict[str, str]:
    """Profile name -> identity. Profiles whose enrolment vectors are at SAME_PERSON_COS or more are one person; groups
    join through a common member. The identity is the first name of the group in alphabetical order. Compares `vector`
    only (the enrolment), never the growth."""
    names = sorted(profiles)
    vecs = {n: (profiles[n].get("vector") if isinstance(profiles[n], dict) else None) for n in names}
    parent = {n: n for n in names}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if _exact_cos(vecs[a], vecs[b]) >= SAME_PERSON_COS:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)  # the root stays the alphabetically first name
    return {n: find(n) for n in names}


def active_model() -> str:
    """"ecapa" once the migration wrote the marker, else "campp"."""
    try:
        with open(MARKER) as f:
            return "ecapa" if json.load(f).get("model") == "ecapa" else "campp"
    except (OSError, ValueError, AttributeError):
        return "campp"


def _windows(samples: list) -> list:
    w, h = int(WIN_S * RATE), int(HOP_S * RATE)
    if len(samples) <= w:
        return [samples] if samples else []
    return [samples[i:i + w] for i in range(0, len(samples) - w + 1, h)]


def _pcm_to_floats(pcm: bytes) -> list:
    n = len(pcm) // 2
    return [s / 32768.0 for s in struct.unpack("<%dh" % n, pcm[:n * 2])]


def _wav_floats(fileobj) -> list:
    with wave.open(fileobj, "rb") as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("not 16 kHz mono int16")
        return _pcm_to_floats(w.readframes(w.getnframes()))


def _read_wav(path: str) -> list:
    with open(path, "rb") as f:
        return _wav_floats(f)


def _is_speech(window: list, floor_dbfs: float = SPEECH_DBFS) -> bool:
    """RMS of the window at or above `floor_dbfs` (the one RMS helper: calibration and enrollment both use it)."""
    if not window:
        return False
    mean_square = sum(x * x for x in window) / len(window)
    return mean_square > 0 and 10 * math.log10(mean_square) >= floor_dbfs  # 10*log10(ms) == 20*log10(rms)


def _nearest_rank(values: list, p: float) -> float:
    s = sorted(values)
    return s[max(1, math.ceil(round(p * len(s), 9))) - 1]


def _read_profile(path: str) -> dict | None:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def growth_weight(score: float, threshold: float) -> float:
    """w = clip((score - threshold - 0.05) / 0.10, 0.1, 1): a window with a larger margin teaches more."""
    return min(1.0, max(GROWTH_W_MIN, (score - threshold - REFINE_MARGIN) / GROWTH_SPAN))


def _growth(profile: dict) -> tuple[list | None, float, int]:
    """(weighted sum, weight total, window count) of the profile growth. Any other online state counts as empty: the
    `{"mean": None, "n": 0}` that enrolment and the ECAPA migration write, and a running mean of the old rule (it was
    the drift this rule replaces, so it is dropped, not converted)."""
    online = profile.get("online")
    if not isinstance(online, dict) or not online.get("sum"):
        return None, 0.0, 0
    return online["sum"], float(online.get("w") or 0.0), int(online.get("n") or 0)


def _with_growth(anchor: list, total: list | None) -> list:
    e = _norm(anchor)
    if not total:
        return e
    return _norm([ANCHOR_N0 * a + b for a, b in zip(e, total)])


def _effective(profile: dict) -> list:
    """normalise(200 * e + sum of w_i * x_i), e = the unit enrolment mean. The one formula of score, calibrate, refine."""
    return _with_growth(profile["vector"], _growth(profile)[0])


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class SpeakerGate:
    def __init__(self, extractor_factory: Callable[[str], Extractor] | None = None, model: str | None = None,
                 speech_fraction: Callable[[list], float] | None = None):
        self._factory = extractor_factory
        # 15/12: an enrolment window needs >= 50 % speech by VAD. None (today: the server has no VAD) keeps the RMS rule.
        self._speech_fraction = speech_fraction
        self._model = model  # None: follow the marker; "ecapa" forces it (the migration's own re-enrolment)
        self._extractor: Extractor | None = None
        self._loaded: str | None = None
        self._lock = threading.Lock()  # enroll and refine rewrite the same profile files
        self._ext_lock = threading.Lock()  # M2: one load of the model, even with concurrent first scores

    def _kind(self) -> str:
        return self._model or active_model()

    def _path(self) -> str:
        return MODEL if self._kind() == "ecapa" else CAMPP_MODEL

    @property
    def available(self) -> bool:
        return os.path.isfile(self._path())

    def _ext(self) -> Extractor:
        with self._ext_lock:
            path = self._path()
            if self._extractor is None or self._loaded != path:
                factory = self._factory or (_default_factory if self._kind() == "ecapa" else _campp_factory)
                self._extractor, self._loaded = factory(path), path
            return self._extractor

    def warm(self) -> None:
        """M2: carrega o modelo na partida, para a primeira pontuação não pagar a carga (e não estourar o prazo)."""
        if not self.available:
            return
        try:
            self._ext()
        except Exception as err:  # noqa: BLE001 - a carga volta a tentar na primeira pontuação
            LOG.warning("speaker gate warm-up failed (%s)", type(err).__name__)

    def _embed(self, samples: list) -> list:
        ext = self._ext()
        return _mean([_norm(list(ext(w))) for w in _windows(samples)])

    def _limits(self) -> tuple[float, float, float, float, float]:
        """(default, clamp low, clamp high, calibration low, calibration high) of the model in use."""
        if self._kind() == "ecapa":
            return DEFAULT_THRESHOLD, THRESHOLD_LO, THRESHOLD_HI, CAL_LOW, CAL_HIGH
        return CAMPP_DEFAULT_THRESHOLD, CAMPP_THRESHOLD_LO, CAMPP_THRESHOLD_HI, CAMPP_CAL_LOW, CAMPP_CAL_HIGH

    def threshold(self, sat_id: str) -> float:
        default, lo, hi, _, _ = self._limits()
        try:
            with open(os.path.join(THRESH_DIR, sat_id + ".json")) as f:
                valor = float(json.load(f)["threshold"])
        except (OSError, ValueError, KeyError, TypeError):
            return default
        if not math.isfinite(valor):  # M10: NaN e inf valem como o limiar inicial
            return default
        return min(hi, max(lo, valor))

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
                vad = self._speech_fraction
                embs, mtime = _colher_embeddings(pdir, _enroll_names(pdir), ext, vad)
                if not embs:  # 05/12: natural files unreadable or all silence: the tentativas still enroll the person
                    embs, mtime = _colher_embeddings(pdir, _todos_os_wavs(pdir), ext, vad)  # same speech rule
                if not embs:
                    continue
                vec = _mean(embs)
                path = os.path.join(dest, person + ".json")
                # the enrolment is rewritten for everyone when one person records: growth belongs to the recording
                old = _read_profile(path) or {}
                same = _exact_cos(old.get("vector") or [], vec) >= SAME_RECORDING_COS
                _write_json(path, {
                    "dim": len(vec), "vector": vec,
                    "online": (same and old.get("online")) or {"mean": None, "n": 0}, "source_mtime": mtime,
                })
                out[person] = len(embs)
            present = set(out)
            if os.path.isdir(dest):
                for fn in os.listdir(dest):
                    if fn.endswith(".json") and fn[:-5] not in present:
                        os.remove(os.path.join(dest, fn))
        return out

    def calibrate(self, sat_id: str, samples: list) -> dict:
        """Per-satellite threshold from ~60 s of the TV-on, nobody-talking channel: the 95th percentile of the best
        score of every speech window. Refused (nothing written) when there is no model or profile, fewer than
        CAL_MIN_SPEECH speech windows, or a percentile outside CAL_LOW..CAL_HIGH."""
        old = self.threshold(sat_id)

        def refused(reason: str, windows: int) -> dict:
            return {"result": "refused", "reason": reason, "old": old, "new": None, "windows": windows}

        if not self.available:
            return refused("no_model", 0)
        profiles = self._profiles(sat_id)
        if not profiles:
            return refused("no_profiles", 0)
        speech = [w for w in _windows(samples) if _is_speech(w)]
        if len(speech) < CAL_MIN_SPEECH:
            return refused("too_few_speech_windows", len(speech))
        ext = self._ext()
        effective = [_effective(p) for p in profiles.values()]
        vecs = [_norm(list(ext(w))) for w in speech]
        effective = [e for e in effective if len(e) == len(vecs[0])]  # a profile of another model is never compared
        if not effective:
            return refused("no_profiles", 0)
        best = [max(_cos(v, e) for e in effective) for v in vecs]
        new = _nearest_rank(best, CAL_PERCENTILE)
        _, _, _, cal_low, cal_high = self._limits()
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        ok = cal_low <= new <= cal_high
        try:  # 15/12: a later threshold recompute scores these TV windows against the profiles of that day
            self._keep_tv_vectors(sat_id, vecs, stamp, new if ok else None, "stored" if ok else "out_of_range")
        except OSError as err:
            LOG.warning("speaker gate: calibration vectors not kept (%s)", type(err).__name__)
        self._decide(sat_id, old, new, len(speech), len(effective), ok)
        if not ok:
            return refused("out_of_range", len(speech))
        with self._lock:
            _write_json(os.path.join(THRESH_DIR, sat_id + ".json"),
                        {"threshold": new, "calibrated_at": stamp, "windows": len(speech)})
        return {"result": "stored", "reason": None, "old": old, "new": new, "windows": len(speech)}

    @staticmethod
    def _decide(sat_id, old, new, windows, profiles, ok) -> None:
        try:
            voice_decisions.record("gate_threshold", sat_id, old, new,
                                   {"windows": windows, "percentile": CAL_PERCENTILE, "profiles": profiles},
                                   ok, "calibration" if ok else "out_of_range")
        except (OSError, ValueError) as err:
            LOG.warning("speaker gate: decision not logged (%s)", type(err).__name__)

    def _keep_tv_vectors(self, sat_id: str, vecs: list, stamp: str, threshold, result: str) -> None:
        """One file per calibration, `calibration/<sat>/<YYYYMMDD-HHMMSS>.json`: the unit vectors of its speech windows
        (the TV, nobody talking). Vectors only; the audio is never written. The last CAL_KEEP files stay."""
        d = os.path.join(CAL_DIR, sat_id)
        with self._lock:
            _write_json(os.path.join(d, time.strftime("%Y%m%d-%H%M%S") + ".json"), {
                "created": stamp, "model": self._kind(), "dim": len(vecs[0]),
                "vectors": [[float(x) for x in v] for v in vecs],  # float(): numpy float32 breaks json
                "threshold": threshold, "result": result})
            old = sorted(n for n in os.listdir(d) if n.endswith(".json"))
            for n in old[:max(0, len(old) - CAL_KEEP)]:
                os.remove(os.path.join(d, n))

    def drift(self, sat_id: str) -> list[dict]:
        """Per person: cosine of the enrollment anchor against the effective profile, and the online window count."""
        thr = self.threshold(sat_id)
        out = []
        for person, prof in sorted(self._profiles(sat_id).items()):
            out.append({"sat": sat_id, "person": person,
                        "cos": round(_cos(prof["vector"], _effective(prof)), 4),
                        "online_n": _growth(prof)[2], "threshold": thr})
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

    def score(self, sat_id: str, pcm16: bytes, reference: list | None = None,
              reference_threshold: float | None = None) -> dict:
        """Best profile score of one window, plus the window's unit vector (the gateway builds the conversation
        reference from the vectors of the first turn). With `reference` (the mean vector of the conversation's first
        turn) a window the profiles turn away is also accepted when it matches the reference: `person` is then
        "conversation". The reference is judged at max(reference_threshold, the satellite's gate threshold), so it is
        never looser than the profiles; a reference of another dimension, or with no profile to compare, is ignored.
        Nothing here is written to disk."""
        from . import learned_voices  # noqa: PLC0415

        if not self.available:
            return {"available": False}
        thr = self.threshold(sat_id)
        profiles = self._profiles(sat_id)
        learned = learned_voices.profiles(sat_id)
        scores: dict[str, float] = {}
        vector = None
        if profiles or learned:
            emb = _norm(self._embed(_pcm_to_floats(pcm16)))
            vector = [float(x) for x in emb]  # float(): numpy float32 breaks json
            scores = {p: _cos(emb, _effective(prof)) for p, prof in profiles.items() if len(prof["vector"]) == len(emb)}
            # 17/12 (owner): a learned voice counts only at LEARNED_THRESHOLD (0.40) or more; under it, it is not a score
            # at all, so the gateway (which accepts at the gate threshold) never lets it through on 0.25
            bar = max(learned_voices.LEARNED_THRESHOLD, thr)
            for name, prof in learned.items():
                if len(prof["vector"]) == len(emb):
                    s = _cos(emb, prof["vector"])
                    if s >= bar:
                        scores[name] = s
        best = max(scores, key=scores.get) if scores else None
        if best is not None and best in learned:
            learned_voices.touch(sat_id, best)
        out = {"available": True, "scores": scores, "best": best,
               "score": scores[best] if best else None, "threshold": thr, "vector": vector, "person": best}
        if best is not None and reference is not None and reference_threshold is not None \
                and vector is not None and len(reference) == len(vector):
            ref_score = float(_cos(vector, reference))
            out["reference_score"] = ref_score
            if scores[best] < thr and ref_score >= max(float(reference_threshold), thr):
                out["person"] = REFERENCE_PERSON
        # the identity of the enrolment that won (its group, see identities); a learned voice or the reference has none
        out["identity"] = None
        if best is not None and best in profiles and best not in learned and out["person"] != REFERENCE_PERSON:
            out["identity"] = identities(profiles)[best]
        return out

    def window_vectors(self, pcm16: bytes) -> list:
        """Unit vector of every 3 s window (1.5 s hop) at RMS >= -45 dBFS: the learned-voices collection."""
        ext = self._ext()
        return [[float(x) for x in _norm(list(ext(w)))] for w in _windows(_pcm_to_floats(pcm16))
                if _is_speech(w, ENROLL_MIN_DBFS)]

    def refine(self, sat_id: str, person: str, pcm16: bytes) -> bool:
        """Profile growth: add one window, weighted by its margin, only if it scores >= threshold + 0.05 and the new
        profile keeps cosine >= 0.95 to the anchor. An update that would break the 0.95 is skipped, not shrunk: a
        window nearer to the anchor still passes, so the profile never freezes. Only enrolled people (ENROLL_DIR)."""
        if not self.available or not _PERSON.match(person):
            return False
        path = os.path.join(ENROLL_DIR, sat_id, person + ".json")
        with self._lock:
            prof = _read_profile(path)
            if prof is None or "vector" not in prof:
                return False
            emb = _norm(self._embed(_pcm_to_floats(pcm16)))
            if len(prof["vector"]) != len(emb):
                return False
            thr = self.threshold(sat_id)
            sc = _cos(emb, _effective(prof))
            if sc < thr + REFINE_MARGIN:
                return False
            total, w_total, n = _growth(prof)
            w = growth_weight(sc, thr)
            total = [t + w * x for t, x in zip(total or [0.0] * len(emb), emb)]
            if _cos(prof["vector"], _with_growth(prof["vector"], total)) < ANCHOR_MIN_COS:
                return False
            prof["online"] = {"sum": total, "w": w_total + w, "n": n + 1}
            _write_json(path, prof)
        return True


_last_log = [0.0]
_migrating = threading.Event()  # the enrollment loop waits while the migration rewrites the profiles
_migration_gen = [0]            # bumped by a migration: the loop forgets its stamps and enrols every satellite again


def _log_error(err: Exception) -> None:
    now = time.monotonic()
    if now - _last_log[0] >= _LOG_EVERY_S:
        _last_log[0] = now
        LOG.warning("speaker gate: %s", type(err).__name__)


def sats_with_voices(voices_root: str = VOICES_ROOT) -> list[str]:
    """Satellite ids that have a vozes/ folder under the voices root (the enrollment loop's satellites)."""
    from .negatives import SAT_ID  # noqa: PLC0415

    try:
        names = sorted(os.listdir(voices_root))
    except OSError:
        return []
    return [n for n in names if SAT_ID.match(n) and os.path.isdir(os.path.join(voices_root, n, "vozes"))]


def _colher_embeddings(pdir: str, nomes: list[str], ext, speech_fraction=None) -> tuple[list, float]:
    """Embeddings of the voiced windows of `nomes` (files of `pdir`), and the newest mtime of the files it could read.
    With `speech_fraction` (a VAD), a window also needs ENROLL_MIN_SPEECH of speech."""
    embs: list = []
    mtime = 0.0
    for n in nomes:
        path = os.path.join(pdir, n)
        try:
            samples = _read_wav(path)
        except (OSError, ValueError, EOFError, wave.Error, struct.error) as err:
            LOG.warning("speaker gate enroll: skipped a file (%s)", type(err).__name__)
            continue
        mtime = max(mtime, os.path.getmtime(path))
        embs.extend(_norm(list(ext(w))) for w in _windows(samples) if _is_speech(w, ENROLL_MIN_DBFS)
                    and (speech_fraction is None or speech_fraction(w) >= ENROLL_MIN_SPEECH))
    return embs, mtime


def _todos_os_wavs(pdir: str) -> list[str]:
    return sorted(n for n in os.listdir(pdir) if n.lower().endswith(".wav"))


def _enroll_names(pdir: str) -> list[str]:
    """Which atual/ files enroll a person: the natural speech (sessao*, fala_livre*) when the folder has any.

    The short repeated attempts (tentativa_*, <palavra>__tentativa_*) pulled the profile away from the owner's real
    voice on the 05/12 replay, so they are used only as a fallback for an older folder that has no natural speech.
    """
    wavs = _todos_os_wavs(pdir)
    natural = [n for n in wavs if n.lower().startswith(ENROLL_NATURAL_PREFIXES)]
    return natural or wavs


def _voices_stamp(voices_root: str, sat_id: str):
    """What the enrollment depends on: each person's atual/ file count and newest mtime. None when no vozes/ folder."""
    root = os.path.join(voices_root, sat_id, "vozes")
    if not os.path.isdir(root):
        return None
    out = []
    for person in sorted(os.listdir(root)):
        pdir = os.path.join(root, person, "atual")
        if person.startswith("_") or not _PERSON.match(person) or not os.path.isdir(pdir):
            continue
        count, newest = 0, 0.0
        for n in os.listdir(pdir):
            if n.lower().endswith(".wav"):
                count += 1
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(pdir, n)))
                except OSError:
                    pass
        out.append((person, count, newest))
    return tuple(out)


def load_stamps(path: str) -> dict:
    """Stamps of the last enrollment per satellite, kept across restarts so an unchanged satellite keeps its online mean."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def _enroll_and_compare(gate: SpeakerGate, sat_id: str, voices_root: str) -> tuple[set, dict]:
    before = set(gate._profiles(sat_id))
    return before, gate.enroll(sat_id, voices_root)


def drift_lines(gate: SpeakerGate, sat_id: str, state: dict, today: str) -> list[dict]:
    """Drift records not yet logged today for this satellite. `state` maps (sat, person) to the last day logged."""
    out = []
    for d in gate.drift(sat_id):
        key = (sat_id, d["person"])
        if state.get(key) != today:
            state[key] = today
            out.append(d)
    return out


async def enroll_pass(gate: SpeakerGate, outbox: Outbox, sats: list, voices_root: str, state: dict,
                      today: str | None = None, stamp_file: str | None = None) -> None:
    """One pass: re-enroll the satellites whose voices changed, notice a changed set of people, log drift once a day.
    `state["stamps"]` holds the stamp of each satellite's last enrollment (JSON text); `stamp_file` keeps it on disk."""
    if not gate.available or _migrating.is_set():
        return
    today = today or time.strftime("%Y-%m-%d")
    stamps = state.setdefault("stamps", {})
    if state.get("gen", 0) != _migration_gen[0]:
        state["gen"] = _migration_gen[0]
        stamps.clear()
    drift = state.setdefault("drift", {})
    for sat in sats:
        try:
            stamp = await asyncio.to_thread(_voices_stamp, voices_root, sat)
            if stamp is None:
                continue  # no vozes/ folder (an unmounted disk looks the same): nothing to do, nothing wiped
            key = json.dumps(stamp)
            if stamps.get(sat) != key:
                before, people = await asyncio.to_thread(_enroll_and_compare, gate, sat, voices_root)
                stamps[sat] = key
                if stamp_file:
                    _write_json(stamp_file, stamps)
                _log_decision("enrolment", sat, len(before), len(people),
                              {"profiles": len(people), "windows": sum(people.values())}, "voices changed")
                if set(people) != before:
                    from . import learned_voices  # noqa: PLC0415

                    outbox.add("profiles_changed", {"people": sorted(people), "device": learned_voices.device(sat)})
                await asyncio.to_thread(_merge_learned, gate, outbox, sat)
            lines = await asyncio.to_thread(drift_lines, gate, sat, drift, today)
            for line in lines:
                LOG.info(json.dumps({DRIFT_LOG_KEY: line}))
            if lines:  # once a day per satellite: the nightly run record of profile growth (watched below)
                _log_decision("profile_growth", sat, None, sum(d["online_n"] for d in lines),
                              {"profiles": len(lines), "min_cos_to_enrolment": min(d["cos"] for d in lines)}, "daily")
        except Exception as err:  # noqa: BLE001 - one satellite must not stop the others
            LOG.warning("speaker gate enroll pass failed for a satellite: %s", type(err).__name__)
    if state.get("watchdog_day") != today:
        state["watchdog_day"] = today
        try:
            await asyncio.to_thread(voice_decisions.watchdog, outbox)
        except Exception as err:  # noqa: BLE001 - the watchdog never stops the enrollment loop
            LOG.warning("voice decisions watchdog failed: %s", type(err).__name__)


def _merge_learned(gate: SpeakerGate, outbox: Outbox, sat: str) -> None:
    """After an enrolment: a learned voice that is one of the enrolled people joins that person (spec Part 6)."""
    from . import learned_voices  # noqa: PLC0415

    thr = gate.threshold(sat)
    for person, prof in sorted(gate._profiles(sat).items()):
        for name in learned_voices.merge_on_enrolment(sat, person, prof["vector"], thr):
            outbox.add("voice_merged", {"device": learned_voices.device(sat), "name": name, "person": person})
            _log_decision("learned_voice", sat, name, person, {"threshold": thr}, "merged at enrolment")


def _log_decision(process, sat, old, new, measures, reason) -> None:
    try:
        voice_decisions.record(process, sat, old, new, measures, True, reason)
    except (OSError, ValueError) as err:
        LOG.warning("speaker gate: decision not logged (%s)", type(err).__name__)


async def enroll_loop(gate: SpeakerGate, outbox: Outbox, sats_fn: Callable[[], list], every_s: float = 3600,
                      voices_root: str = VOICES_ROOT, stamp_file: str | None = None) -> None:
    stamp_file = stamp_file or STAMP_FILE
    state: dict = {"stamps": load_stamps(stamp_file)}
    while True:
        try:
            sats = list(sats_fn())
        except OSError:
            sats = []
        await enroll_pass(gate, outbox, sats, voices_root, state, stamp_file=stamp_file)
        await asyncio.sleep(every_s)


def _sha_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _backup_base(today: str) -> str:
    """Copy the whole BASE folder next to it and check every file (size + SHA-256). Raises OSError on any failure."""
    root = os.path.join(os.path.dirname(BASE.rstrip("/")), "speaker-gate-backup-campp-" + today)
    dest, n = root, 1
    while os.path.exists(dest):  # a re-run after an abort never writes into (or deletes) an earlier backup
        n += 1
        dest = "%s-%d" % (root, n)
    shutil.copytree(BASE, dest, symlinks=True)
    for here, _dirs, files in os.walk(BASE):
        for name in files:
            src = os.path.join(here, name)
            copy = os.path.join(dest, os.path.relpath(src, BASE))
            if os.path.islink(src):
                continue
            if os.path.getsize(copy) != os.path.getsize(src) or _sha_file(copy) != _sha_file(src):
                raise OSError("backup differs: " + os.path.relpath(src, BASE))
    return dest


def migrate_from_campp(sat_ids: list[str], voices_root: str = VOICES_ROOT, today: str | None = None,
                       gate: SpeakerGate | None = None) -> str:
    """Move the gate from CAM++ to ECAPA once (spec 2026-12-14 Part 5). Order: check the ECAPA model, back up and verify
    the whole BASE folder, move `thresholds/*.json` to `.campp`, remove the CAM++ profiles and the enrollment stamps,
    re-enrol every satellite with ECAPA, write the marker last. Any failure before the profiles change keeps CAM++.
    Returns "done" (already migrated), "no_model", "backup_failed" or "migrated"."""
    if active_model() == "ecapa":
        return "done"
    _migrating.set()
    try:
        return _migrate(sat_ids, voices_root, today, gate)
    finally:
        _migrating.clear()


def _migrate(sat_ids, voices_root, today, gate) -> str:
    try:
        ok = os.path.isfile(MODEL) and _sha_file(MODEL) == MODEL_SHA256
    except OSError:
        ok = False
    if not ok:
        LOG.warning("speaker gate: ECAPA model missing or wrong hash; CAM++ stays")
        return "no_model"
    if os.path.isdir(BASE):
        try:
            dest = _backup_base(today or time.strftime("%Y%m%d"))
        except (OSError, shutil.Error) as err:
            LOG.error("speaker gate: CAM++ backup failed (%s); migration aborted, CAM++ stays", type(err).__name__)
            return "backup_failed"
        LOG.info("speaker gate: CAM++ state backed up to %s", dest)
    if os.path.isdir(THRESH_DIR):
        for fn in os.listdir(THRESH_DIR):
            if fn.endswith(".json"):
                os.replace(os.path.join(THRESH_DIR, fn), os.path.join(THRESH_DIR, fn[:-5] + ".campp"))
    if os.path.isdir(ENROLL_DIR):
        for sat in os.listdir(ENROLL_DIR):
            d = os.path.join(ENROLL_DIR, sat)
            for fn in os.listdir(d) if os.path.isdir(d) else []:
                if fn.endswith(".json"):
                    os.remove(os.path.join(d, fn))
    if os.path.exists(STAMP_FILE):
        os.remove(STAMP_FILE)  # every satellite enrols again in the loop, even one whose re-enrolment fails here
    g = gate or SpeakerGate(model="ecapa")
    for sat in sat_ids:
        try:
            g.enroll(sat, voices_root)
        except Exception as err:  # noqa: BLE001 - no profile = fail open; the enrollment loop retries
            LOG.warning("speaker gate: ECAPA re-enrolment failed for a satellite (%s)", type(err).__name__)
    _write_json(MARKER, {"model": "ecapa"})
    _migration_gen[0] += 1
    return "migrated"


def _reference_of(body: dict) -> tuple[list | None, float | None]:
    """The optional conversation reference of a score request: (vector, threshold) or (None, None). Both or neither;
    anything malformed is a ValueError("reference") so the caller answers 400."""
    ref, thr = body.get("reference"), body.get("reference_threshold")
    if ref is None and thr is None:
        return None, None
    ok = (isinstance(ref, list) and 0 < len(ref) <= MAX_REFERENCE_DIM
          and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in ref)
          and isinstance(thr, (int, float)) and not isinstance(thr, bool) and math.isfinite(thr) and 0.0 < thr <= 1.0
          and any(ref))
    if not ok:
        raise ValueError("reference")
    return [float(x) for x in ref], float(thr)


def add_routes(app: web.Application, gate: SpeakerGate | None = None, outbox: Outbox | None = None,
               check: Callable[[str, str], bool] | None = None) -> None:
    """`check(sat_id, bearer)` is the OTA token check (`orch.tokens.check`), used by the calibration route only.
    Notices are written to `outbox`; without one the routes still answer but add no notice."""
    from .negatives import SAT_ID  # same pattern as the OTA routes

    gate = gate or SpeakerGate()
    # `refine` and `collect` are best effort and slow (an ECAPA embedding each, `refine` behind the profile lock): each has
    # its own single thread, so a burst of them (the gateway sends one refine per accepted window when a turn ends) never
    # takes the threads of the default pool that `score` needs to answer within the gateway's 1 s deadline (17/12).
    refine_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gate-refine")
    collect_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gate-collect")

    async def _close_pools(_app: web.Application) -> None:
        refine_pool.shutdown(wait=False, cancel_futures=True)
        collect_pool.shutdown(wait=False, cancel_futures=True)

    app.on_cleanup.append(_close_pools)

    def _notice(kind: str, data: dict) -> None:
        if outbox is not None:
            outbox.add(kind, data)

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
            reference, reference_threshold = _reference_of(await request.json())
        except (ValueError, KeyError, TypeError, binascii.Error) as err:
            return web.json_response({"ok": False, "error": str(err) if isinstance(err, ValueError) else "bad body"}, status=400)
        try:
            return web.json_response(await asyncio.to_thread(gate.score, sat, pcm, reference, reference_threshold))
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
            updated = await asyncio.get_running_loop().run_in_executor(refine_pool, gate.refine, sat, person, pcm)
            return web.json_response({"ok": True, "updated": updated})
        except Exception as err:  # noqa: BLE001
            _log_error(err)
            return web.json_response({"ok": False, "error": "internal"}, status=500)

    async def calibrate(request: web.Request) -> web.Response:
        sat = request.query.get("sat_id", "")
        if not SAT_ID.match(sat):
            return web.json_response({"ok": False, "error": "sat_id"}, status=400)
        header = request.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not token:
            return web.Response(status=401)
        if check is None or not check(sat, token):  # the bearer belongs to another satellite (or none is known)
            return web.Response(status=403)
        device = satellite_names.naming(sat, request.query.get("device"))  # room, else the owner's name, else the id
        limit = int(CAL_MAX_S * RATE * 2) + 1024
        body = bytearray()
        async for chunk in request.content.iter_chunked(65536):  # not request.read(): its 1 MB cap is too small
            body += chunk
            if len(body) > limit:
                return web.json_response({"ok": False, "error": "too_long"}, status=413)
        try:  # decoding ~1M samples is CPU work: off the event loop
            samples = await asyncio.to_thread(_wav_floats, io.BytesIO(bytes(body)))
        except (ValueError, EOFError, wave.Error, struct.error):
            return web.json_response({"ok": False, "error": "wav"}, status=400)
        if len(samples) > CAL_MAX_S * RATE:
            return web.json_response({"ok": False, "error": "too_long"}, status=413)
        try:
            res = await asyncio.to_thread(gate.calibrate, sat, samples)
        except Exception as err:  # noqa: BLE001
            _log_error(err)
            return web.json_response({"ok": False, "error": "internal"}, status=500)
        if res["result"] == "stored":
            _notice("threshold_calibrated", {"device": device, "old": res["old"], "new": res["new"], "windows": res["windows"]})
        else:
            _notice("calibration_refused", {"device": device, "reason": res["reason"], "windows": res["windows"]})
        return web.json_response(res)

    async def fail_open(request: web.Request) -> web.Response:
        if request.remote != "127.0.0.1":
            return web.Response(status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "bad body"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "bad body"}, status=400)
        sat, state = body.get("sat_id"), body.get("state")
        if not isinstance(sat, str) or not SAT_ID.match(sat) or state not in ("start", "end"):
            return web.json_response({"ok": False, "error": "bad body"}, status=400)
        data: dict = {"state": state}
        if isinstance(body.get("since"), str):
            data["since"] = body["since"][:40]
        if isinstance(body.get("reason"), str):
            data["reason"] = body["reason"][:200]
        data["device"] = satellite_names.naming(sat)
        _notice("voice_gate_fail_open", data)
        return web.json_response({"ok": True})

    async def collect(request: web.Request) -> web.Response:
        """Learned voices (Task 13): the turns of one conversation that the gateway found eligible. The audio is turned
        into window vectors here and dropped; only the vectors of one-voice turns of nobody enrolled are kept."""
        from . import learned_voices  # noqa: PLC0415

        if request.remote != "127.0.0.1":
            return web.Response(status=403)
        try:
            body = await request.json()
            sat, conv, day, turns = body["sat_id"], body["conversation"], body["day"], body["turns"]
            room = body.get("room")
            if not isinstance(sat, str) or not SAT_ID.match(sat):
                raise ValueError("sat_id")
            if not isinstance(conv, str) or not re.fullmatch(r"[\w.:-]{1,80}", conv):
                raise ValueError("conversation")
            if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError("day")
            time.strptime(day, "%Y-%m-%d")
            if not isinstance(turns, list) or not 1 <= len(turns) <= learned_voices.MAX_TURNS:
                raise ValueError("turns")
            pcms = [base64.b64decode(t["pcm16_b64"], validate=True) for t in turns]
            if any(not MIN_S * RATE * 2 <= len(p) <= COLLECT_MAX_S * RATE * 2 for p in pcms):
                raise ValueError("length")
            room = room.strip()[:40] if isinstance(room, str) and room.strip() else None
        except (ValueError, KeyError, TypeError, binascii.Error) as err:
            return web.json_response({"ok": False, "error": str(err) if isinstance(err, ValueError) else "bad body"}, status=400)
        if not gate.available:
            return web.json_response({"ok": True, "available": False})

        def run() -> dict:
            thr = gate.threshold(sat)
            enrolled = learned_voices.enrolled_vectors(gate, sat)
            out: dict[str, int] = {}
            for pcm in pcms:
                res = learned_voices.collect_turn(sat, conv, day, gate.window_vectors(pcm), thr, enrolled, room)
                out[res] = out.get(res, 0) + 1
            return out

        try:
            return web.json_response({"ok": True, "turns": await asyncio.get_running_loop().run_in_executor(collect_pool, run)})
        except Exception as err:  # noqa: BLE001
            _log_error(err)
            return web.json_response({"ok": False, "error": "internal"}, status=500)

    app.router.add_post("/v1/speaker_gate/score", score)
    app.router.add_post("/v1/speaker_gate/collect", collect)
    app.router.add_post("/v1/speaker_gate/refine", refine)
    app.router.add_post("/v1/speaker_gate/calibrate", calibrate)
    app.router.add_post("/v1/speaker_gate/fail_open", fail_open)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="speaker_gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    en = sub.add_parser("enroll")
    en.add_argument("--sat", required=True)
    en.add_argument("--voices-root", default=os.environ.get("FRIDAY_WAKEWORD_INCOMING", "/srv/wakeword-data/incoming"))
    lv = sub.add_parser("learned-voices")
    lv.add_argument("action", choices=("list", "forget"))
    lv.add_argument("sat")
    lv.add_argument("name", nargs="?")
    args = ap.parse_args(argv)
    if args.cmd == "learned-voices":
        from . import learned_voices  # noqa: PLC0415

        if args.action == "list":
            for row in learned_voices.listing(args.sat):
                print(json.dumps(row, ensure_ascii=False))
            return 0
        if not args.name or not learned_voices.forget(args.sat, args.name, SpeakerGate().threshold(args.sat)):
            print("learned voice not found", file=sys.stderr)
            return 1
        print("forgot %s on %s" % (args.name, args.sat))
        return 0
    gate = SpeakerGate()
    if not gate.available:
        print("speaker gate: model missing, run tools/speaker_gate/fetch_model.sh", file=sys.stderr)
        return 1
    res = gate.enroll(args.sat, args.voices_root)
    print("enrolled %s: %s" % (args.sat, ", ".join("%s=%d windows" % kv for kv in res.items()) or "nobody"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
