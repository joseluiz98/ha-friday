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
import io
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

from friday_agent_core.notices import Outbox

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
THRESHOLD_LO, THRESHOLD_HI = 0.30, 0.80  # M10: a hand-edited or corrupt file cannot drop every follow-up
REFINE_MARGIN = 0.05
ONLINE_CAP = 200
ALPHA = 1.0 / ONLINE_CAP
_LOG_EVERY_S = 60.0
_PERSON = re.compile(r"^(?![._])[^/\\\x00]{1,64}$")  # no path pieces, no dotfiles, no "_" program folders
VOICES_ROOT = os.environ.get("FRIDAY_WAKEWORD_INCOMING", "/srv/wakeword-data/incoming")
SPEECH_DBFS = -50.0             # a calibration window counts as speech at RMS >= -50 dBFS
ENROLL_NATURAL_PREFIXES = ("sessao", "fala_livre")  # lowercase; enrollment prefers these files
ENROLL_MIN_DBFS = -45.0         # enrollment keeps only windows at RMS >= -45 dBFS (silence and breath are not voice)
CAL_MIN_SPEECH = 20             # fewer speech windows than this: no calibration
CAL_PERCENTILE = 0.95
CAL_LOW, CAL_HIGH = 0.30, 0.80  # a 95th percentile outside this band is refused (out_of_range)
CAL_MAX_S = 120.0               # calibration wav: at most two minutes
DRIFT_LOG_KEY = "speaker_gate_drift"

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
        self._ext_lock = threading.Lock()  # M2: one load of the model, even with concurrent first scores

    @property
    def available(self) -> bool:
        return os.path.isfile(MODEL)

    def _ext(self) -> Extractor:
        with self._ext_lock:
            if self._extractor is None:
                self._extractor = self._factory(MODEL)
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

    def threshold(self, sat_id: str) -> float:
        try:
            with open(os.path.join(THRESH_DIR, sat_id + ".json")) as f:
                valor = float(json.load(f)["threshold"])
        except (OSError, ValueError, KeyError, TypeError):
            return DEFAULT_THRESHOLD
        if not math.isfinite(valor):  # M10: NaN e inf valem como o limiar inicial
            return DEFAULT_THRESHOLD
        return min(THRESHOLD_HI, max(THRESHOLD_LO, valor))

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
                embs, mtime = _colher_embeddings(pdir, _enroll_names(pdir), ext)
                if not embs:  # 05/12: natural files unreadable or all silence: the tentativas still enroll the person
                    embs, mtime = _colher_embeddings(pdir, _todos_os_wavs(pdir), ext)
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
        best = [max(_cos(_norm(list(ext(w))), e) for e in effective) for w in speech]
        new = _nearest_rank(best, CAL_PERCENTILE)
        if not CAL_LOW <= new <= CAL_HIGH:
            return refused("out_of_range", len(speech))
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with self._lock:
            _write_json(os.path.join(THRESH_DIR, sat_id + ".json"),
                        {"threshold": new, "calibrated_at": stamp, "windows": len(speech)})
        return {"result": "stored", "reason": None, "old": old, "new": new, "windows": len(speech)}

    def drift(self, sat_id: str) -> list[dict]:
        """Per person: cosine of the enrollment anchor against the effective profile, and the online window count."""
        thr = self.threshold(sat_id)
        out = []
        for person, prof in sorted(self._profiles(sat_id).items()):
            online = prof.get("online") or {}
            out.append({"sat": sat_id, "person": person,
                        "cos": round(_cos(prof["vector"], _effective(prof)), 4),
                        "online_n": int(online.get("n") or 0), "threshold": thr})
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


def sats_with_voices(voices_root: str = VOICES_ROOT) -> list[str]:
    """Satellite ids that have a vozes/ folder under the voices root (the enrollment loop's satellites)."""
    from .negatives import SAT_ID  # noqa: PLC0415

    try:
        names = sorted(os.listdir(voices_root))
    except OSError:
        return []
    return [n for n in names if SAT_ID.match(n) and os.path.isdir(os.path.join(voices_root, n, "vozes"))]


def _colher_embeddings(pdir: str, nomes: list[str], ext) -> tuple[list, float]:
    """Embeddings of the voiced windows of `nomes` (files of `pdir`), and the newest mtime of the files it could read."""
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
        embs.extend(_norm(list(ext(w))) for w in _windows(samples) if _is_speech(w, ENROLL_MIN_DBFS))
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
    if not gate.available:
        return
    today = today or time.strftime("%Y-%m-%d")
    stamps = state.setdefault("stamps", {})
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
                if set(people) != before:
                    outbox.add("profiles_changed", {"people": sorted(people)})
            for line in await asyncio.to_thread(drift_lines, gate, sat, drift, today):
                LOG.info(json.dumps({DRIFT_LOG_KEY: line}))
        except Exception as err:  # noqa: BLE001 - one satellite must not stop the others
            LOG.warning("speaker gate enroll pass failed for a satellite: %s", type(err).__name__)


async def enroll_loop(gate: SpeakerGate, outbox: Outbox, sats_fn: Callable[[], list], every_s: float = 3600,
                      voices_root: str = VOICES_ROOT, stamp_file: str | None = None) -> None:
    stamp_file = stamp_file or os.path.join(BASE, "enroll_state.json")
    state: dict = {"stamps": load_stamps(stamp_file)}
    while True:
        try:
            sats = list(sats_fn())
        except OSError:
            sats = []
        await enroll_pass(gate, outbox, sats, voices_root, state, stamp_file=stamp_file)
        await asyncio.sleep(every_s)


def add_routes(app: web.Application, gate: SpeakerGate | None = None, outbox: Outbox | None = None,
               check: Callable[[str, str], bool] | None = None) -> None:
    """`check(sat_id, bearer)` is the OTA token check (`orch.tokens.check`), used by the calibration route only.
    Notices are written to `outbox`; without one the routes still answer but add no notice."""
    from .negatives import SAT_ID  # same pattern as the OTA routes

    gate = gate or SpeakerGate()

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
            _notice("threshold_calibrated", {"old": res["old"], "new": res["new"], "windows": res["windows"]})
        else:
            _notice("calibration_refused", {"reason": res["reason"], "windows": res["windows"]})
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
        _notice("voice_gate_fail_open", data)
        return web.json_response({"ok": True})

    app.router.add_post("/v1/speaker_gate/score", score)
    app.router.add_post("/v1/speaker_gate/refine", refine)
    app.router.add_post("/v1/speaker_gate/calibrate", calibrate)
    app.router.add_post("/v1/speaker_gate/fail_open", fail_open)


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
