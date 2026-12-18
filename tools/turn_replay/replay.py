"""Turn replay: recorded audio through the real turn code (turn arbiter plan 2026-12-14, Task 10; spec "Acceptance 1").

Runs inside the friday image on the VM (`/opt/pc/bin/python`: numpy, onnxruntime and livekit-local-inference), with the
household data mounted read-only. Nothing of the house is written into the repo: the outputs (`--out`) and any cut
clips go to a scratch folder the operator deletes afterwards.

    python3 tools/turn_replay/replay.py --set dialogues --data /d --silero <silero_vad_v6.2.onnx> --out /o/dialogues.json
    python3 tools/turn_replay/replay.py --set guided_tv --data /g --silero ... --today-vad <openWakeWord silero onnx> --out ...

What runs, frame by frame (80 ms, the Pi's capture chunk):
- the Pi: the shipped end-of-speech VAD (`satellite/program/end_vad.py`, Silero 6.2, loaded with its hash check, never
  the silent fallback), the quiet-room gain in front of it when the case's room was quiet, `DetectorFala` in protocol mode
  (proposal at 0.5 s, every 3 frames, absolute stop at 2.0 s) and `ProtocoloTurnos` (turn ids, pause numbers,
  `spoke_after_wake`, decisions applied before the next frame), driven on a virtual clock the way `_turnos_antes` /
  `_turnos_depois` drive them;
- the VM: `TurnArbiter` itself, and the real `TurnModel` (v1-mini, the library's two threads per call) on the turn audio
  from 0.5 s before the turn start up to the candidate. The model's answer is delivered `call_ms` after the candidate,
  in virtual time, so the delay counts the call.
- `--mode today`: the detector of the release before this one (openWakeWord's VAD, `end_of_speech_pause_s` 0.8 s, no
  proposals, no arbiter), for the "no more splits than today" comparisons.

Not simulated: the voice gate (its trims/drops end turns on top of this, `gate_*`), the two-beam caller/TV classification
(the recordings are one channel), network latency. A turn the TV keeps "talking" ends here only at the Pi's limits.

Sets (`--data` layout):
- `dialogues`: the 40 dialogues of the 11/12 measurement: `sim.json` (cases, wake end `s0`, real end `tend`, usable
  length `lim`), `meta.json` (turn number), `asr_c.ndjson` (word times), `stc/%04d.wav`. Same exclusions as that
  measurement: cases 17 and 234, pauses glued to the wake word, pauses over 2.5 s, pauses before the request's first word.
- `friday_pause`, `short_commands`: `cases.json` written by `label` (see below) and the cut clips beside it.
- `guided_tv`: the 04/12 guided sessions: `guided_*_segments_cap.json` and the ambient files they name (each padded or
  cut to 300 s and concatenated, as the 04/12 analysis did).

Helper steps for the ambient cases (Living-room satellite, 08:00-22:00 only):
- `cut`: one clip per activation of `eventos_palavra.ndjson` in a time range, from the ambient recordings
  (`ambiente_YYYYMMDD_HHMMSS.wav`, 16 kHz mono, ~300 s), 3 s before to 12 s after the activation second;
- `label`: with word times of those clips (an ndjson of `{"arq", "palavras": [{"w","i","f"}]}`, e.g. faster-whisper),
  keeps the "wake word + pause >= 0.8 s + speech back within 2.5 s" clips (`friday_pause`) and the "wake word + one word
  + nothing for 2 s" clips (`short_commands`); the wake end comes from the words, not from the whole-second log.
"""
import argparse
import array
import bisect
import collections
import glob
import json
import os
import re
import statistics
import sys
import wave
from datetime import datetime, timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _d in ("voice_gateway", os.path.join("satellite", "program")):
    _p = os.path.join(_ROOT, _d)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from detectores import DetectorFala  # noqa: E402
from turn_arbiter import TurnArbiter  # noqa: E402
import turno_protocolo  # noqa: E402
from turno_protocolo import ANCORA_FALA_S, PARA_APOS, PARA_APOS_CARENCIA, PROPOSTA_APOS, PROPOSTA_CADA, ProtocoloTurnos  # noqa: E402

SR = 16000
FRAME_S = 0.08
CHUNK = 1280                 # samples per 80 ms frame
TODAY_PARA_APOS = 10         # end_of_speech_pause_s 0.8 s, the release before this one
PRE_TURN_S = 0.5             # TurnAudio keeps 0.5 s before the turn start
QUIET_FLOOR_DBFS, QUIET_GAIN_DB = -50.0, 12.0   # configuracao.py defaults
WAKE = re.compile(r"^(friday|fraide|freddy|fride|fraid|sexta|feira|sextafeira)$")
EXC_K = {17, 234}            # the two doubtful cases of the 11/12 measurement


def _norm(w):
    return re.sub(r"[^a-zà-ú]", "", w.lower())


def is_wake(w):
    return bool(WAKE.match(_norm(w)))


def amplify(chunk: bytes, gain_db: float) -> bytes:
    f = 10.0 ** (gain_db / 20.0)
    return array.array("h", [max(-32768, min(32767, int(v * f))) for v in array.array("h", chunk)]).tobytes()


# ---------------------------------------------------------------------------------------------------------------- core
def replay_clip(pcm: bytes, *, vad, model=None, mode="arbiter", open_s=0.0, opened_by="follow", grace_s=3.0,
                gain_db=None, threshold=None, guardrail_s=1.2, exact_guardrail=False, anchor_offset_s=ANCORA_FALA_S, grace_frames=None):
    """One clip through the Pi detector and the arbiter. `vad.predict(chunk_bytes) -> prob` per 80 ms frame (it must
    keep its own state across calls); `model(pcm16) -> (prob, call_ms)`. The conversation opens at `open_s` (the wake
    word's detection time for `opened_by="wake"`; any time for a follow-up turn). Returns the ends and the frame probs."""
    # grace-exit variants (Pi side, replay only): speech counts as "after the wake word" from the wake-word end
    # (detection + 0.1 s) + `anchor_offset_s` (shipped: 0.3 s), and the grace is left after `grace_frames` such frames
    turno_protocolo.ANCORA_FALA_S = anchor_offset_s
    turno_protocolo.QUADROS_APOS_PALAVRA = 2 if grace_frames is None else grace_frames
    vad.reset_states()
    thr = threshold if threshold is not None else getattr(model, "threshold", 0.3074)
    arb = TurnArbiter(model_on=True, threshold=thr, grace_s=grace_s, guardrail_s=guardrail_s)
    # exact_guardrail: a Pi variant that also sends a candidate the moment the silence reaches `guardrail_s` (between
    # two 80 ms frames), so the guardrail is not rounded up to the next proposal of the 0.48 + k*0.24 s grid
    prev_sil = 0.0
    proto = ProtocoloTurnos()
    df = DetectorFala(para_apos=TODAY_PARA_APOS)
    probs, ends, pending = [], [], []   # pending: (due_s, turn_id, pause_seq, prob, call_ms)
    opened, turn_id, turn_start, pause_start, info = False, None, 0.0, {}, {}

    def end(t, a):
        ends.append({"t": round(t, 3), "source": a.source, "turn_id": a.turn_id,
                     "pause_start_s": round(pause_start.get((a.turn_id, a.pause_seq), t), 3),
                     "prob": info.get((a.turn_id, a.pause_seq), (None, None))[0],
                     "call_ms": info.get((a.turn_id, a.pause_seq), (None, None))[1]})
        proto.decisao(a.turn_id, a.source)

    def run(t, actions):
        for a in actions:
            if a.kind == "end":
                end(t, a)
            elif a.kind == "ask_model":
                lo = max(0, int((turn_start - PRE_TURN_S) * SR)) * 2
                p, ms = model(pcm[lo:int(t * SR) * 2])
                info[(a.turn_id, a.pause_seq)] = (round(p, 4), round(ms, 1))
                pending.append((t + ms / 1000.0, a.turn_id, a.pause_seq, p))

    def start_turn(t):
        nonlocal turn_id, turn_start
        d = proto.inicio(t)
        turn_id, turn_start = d["turn_id"], t
        if mode == "arbiter":
            arb.open_turn(turn_id, d["opened_by"])

    n = len(pcm) // (CHUNK * 2)
    for i in range(n):
        t = (i + 1) * FRAME_S
        chunk = pcm[i * CHUNK * 2:(i + 1) * CHUNK * 2]
        prob = float(vad.predict(amplify(chunk, gain_db) if gain_db else chunk))
        probs.append(prob)
        if not opened and t >= open_s:
            opened = True
            proto.oferecer()
            proto.conectou(t)
            proto.aceitar()
            if opened_by in ("wake", "green"):
                proto.marcar_abertura(opened_by, open_s)
            if mode == "arbiter":
                df.para_apos, df.proposta_apos, df.proposta_cada = PARA_APOS, PROPOSTA_APOS, PROPOSTA_CADA
            if df.falando:
                start_turn(open_s)
        if not opened:
            df.alimentar(prob)
            continue
        pending.sort()
        while pending and pending[0][0] <= t:
            due, tid, seq, p = pending.pop(0)
            run(due, arb.on_model_result(tid, seq, p))
        if mode == "arbiter":  # as _turnos_antes: up to 3 s of silence while the turn is in the grace
            df.para_apos = PARA_APOS_CARENCIA if proto.em_carencia() else PARA_APOS
        proto.quadro(t, prob >= df.limiar, None, None, False)
        if mode == "arbiter" and proto.aplicar_decisao(df.falando):
            df.encerrar()
        ev = df.alimentar(prob)
        sil = df.silencio_s if df.falando else 0.0
        if (mode == "arbiter" and exact_guardrail and prev_sil < guardrail_s <= sil and ev != "fala_pausa"
                and proto.aberto):
            te = t - (sil - guardrail_s)
            d = proto.proposta(te, guardrail_s)
            if d is not None:
                pause_start.setdefault((d["turn_id"], d["pause_seq"]), te - guardrail_s)
                run(te, arb.on_candidate(d["turn_id"], d["pause_seq"], guardrail_s, d["since_open_s"],
                                         d["spoke_after_wake"], d["forced"]))
        prev_sil = sil
        if ev == "fala_comecou":
            start_turn(t)
        elif ev == "fala_pausa":
            d = proto.proposta(t, df.silencio_s)
            if d is not None:
                pause_start.setdefault((d["turn_id"], d["pause_seq"]), t - d["silence_s"])
                run(t, arb.on_candidate(d["turn_id"], d["pause_seq"], d["silence_s"], d["since_open_s"],
                                        d["spoke_after_wake"], d["forced"]))
        elif ev == "fala_parou":
            d = proto.parada()
            if d is not None:
                silence = df.para_apos * FRAME_S
                if mode == "arbiter":
                    for a in arb.on_hard_end(d["turn_id"], "pi_fallback"):
                        ends.append({"t": round(t, 3), "source": a.source, "turn_id": a.turn_id,
                                     "pause_start_s": round(t - silence, 3), "prob": None, "call_ms": None})
                else:
                    ends.append({"t": round(t, 3), "source": "pause", "turn_id": d["turn_id"],
                                 "pause_start_s": round(t - silence, 3), "prob": None, "call_ms": None})
        if df.retomou and proto.retomada() is not None and mode == "arbiter":
            arb.on_speech_resumed(turn_id)
    ends.sort(key=lambda e: e["t"])
    return {"ends": ends, "probs": probs}


def pause_length(probs, start_s, limit=0.5):
    """Seconds from `start_s` until the detector's probability is speech again (inf if never)."""
    i = int(round(start_s / FRAME_S))
    for j in range(max(0, i), len(probs)):
        if probs[j] >= limit:
            return j * FRAME_S - start_s
    return float("inf")


def score(res, *, request_start_s, request_end_s, pause_ok=None):
    """Splits = ends whose pause began inside the request (from 0.05 s before its first word to 0.3 s before its end;
    `pause_ok(start_s)` may exclude more); delay = first end whose pause began at the request end, minus that end."""
    cut = request_end_s - 0.3
    splits = [e for e in res["ends"] if request_start_s - 0.05 <= e["pause_start_s"] < cut
              and (pause_ok is None or pause_ok(e["pause_start_s"]))]
    final = next((e for e in res["ends"] if e["pause_start_s"] >= cut), None)
    return {"splits": len(splits), "delay_s": None if final is None else round(final["t"] - request_end_s, 3),
            "final_source": None if final is None else final["source"],
            "grace_empty": sum(e["source"] == "grace_empty" for e in res["ends"]),
            "sources": [e["source"] for e in res["ends"]], "ends": res["ends"]}


def _p90(v):
    v = sorted(v)
    return v[int(len(v) * 0.9)] if v else None


def summarize(rows):
    d = [r["delay_s"] for r in rows if r.get("delay_s") is not None]
    return {"n": len(rows), "split": sum(r["splits"] > 0 for r in rows), "cuts": sum(r["splits"] for r in rows),
            "grace_empty": sum(r["grace_empty"] > 0 for r in rows), "no_end": sum(r.get("delay_s") is None for r in rows),
            "median_delay_s": round(statistics.median(d), 3) if d else None,
            "p90_delay_s": None if not d else round(_p90(d), 3),
            "sources": dict(collections.Counter(s for r in rows for s in r["sources"]))}


# ----------------------------------------------------------------------------------------------- real VAD and model
class SileroVad:
    """The shipped end-of-speech VAD (end_vad.SileroEndVad over OnnxSilero, hash-checked: no silent fallback)."""
    def __init__(self, path):
        import numpy as np
        import end_vad
        self._np = np
        self._v = end_vad.SileroEndVad(end_vad.OnnxSilero(path, end_vad.MODEL_SHA256))

    def reset_states(self):
        self._v.reset_states()

    def predict(self, chunk):
        return self._v.predict(self._np.frombuffer(chunk, dtype=self._np.int16), frame_size=640)


class TodayVad:
    """openWakeWord's VAD (the old Silero onnx with h/c state): an 80 ms chunk = the mean of two 640-sample runs."""
    def __init__(self, path):
        import numpy as np
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = o.inter_op_num_threads = 1
        self._np, self._m = np, ort.InferenceSession(path, o, providers=["CPUExecutionProvider"])
        self.reset_states()

    def reset_states(self):
        np = self._np
        self._h = np.zeros((2, 1, 64), np.float32)
        self._c = np.zeros((2, 1, 64), np.float32)

    def predict(self, chunk):
        np = self._np
        x = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32767
        ps = []
        for j in (0, 640):
            o, self._h, self._c = self._m.run(None, {"input": x[j:j + 640][None], "h": self._h, "c": self._c,
                                                      "sr": np.array(SR, np.int64)})
            ps.append(float(o[0][0]))
        return sum(ps) / 2


class LiveModel:
    """The real TurnModel (v1-mini, default two threads), called synchronously: (prob, call_ms)."""
    def __init__(self):
        import asyncio
        from turn_model import TurnModel
        self._tm = TurnModel(max_concurrent=1)
        self._tm.load()
        self.threshold = self._tm.threshold
        self._loop = asyncio.new_event_loop()
        self.ms = []

    def __call__(self, pcm16):
        p, ms = self._loop.run_until_complete(self._tm.predict(pcm16))
        self.ms.append(ms)
        return p, ms


# ------------------------------------------------------------------------------------------------------------ audio io
def read_wav(path):
    with wave.open(path) as w:
        if w.getframerate() != SR or w.getsampwidth() != 2:
            raise ValueError(f"{path}: need 16 kHz 16-bit")
        raw = w.readframes(w.getnframes())
        ch = w.getnchannels()
    if ch == 1:
        return raw
    a = array.array("h")
    a.frombytes(raw)
    return a[0::ch].tobytes()


def zeros(s):
    return b"\x00\x00" * int(s * SR)


# ---------------------------------------------------------------------------------------------------------------- sets
def set_dialogues(data, vad, model, mode, grace_s, **kw):
    sim = json.load(open(os.path.join(data, "sim.json")))
    meta = json.load(open(os.path.join(data, "meta.json")))
    asr = {}
    for line in open(os.path.join(data, "asr_c.ndjson")):
        o = json.loads(line)
        asr[o["arq"]] = o["palavras"]
    rows = []
    for s in sim:
        if s["vad"] != "v6" or s["k"] in EXC_K or not s["end"]:
            continue
        k = s["k"]
        words = asr["%04d.wav" % k]
        pcm = read_wav(os.path.join(data, "stc", "%04d.wav" % k))
        lim = int(s["lim"] * SR) * 2
        pcm = pcm[:lim] + zeros(len(pcm[lim:]) / 2 / SR) + zeros(4.0)
        after = [w for w in words if w["i"] >= s["s0"] - 0.01 and not is_wake(w["w"])]
        req_start = after[0]["i"] if after else s["s0"]
        first = int(meta[str(k)]["turn"]) == 1
        res = replay_clip(pcm, vad=vad, model=model, mode=mode, grace_s=grace_s,
                          open_s=max(0.0, s["s0"] - 0.1) if first else 0.0, opened_by="wake" if first else "follow", **kw)

        def ok(ps, words=words, probs=res["probs"]):
            left = [w for w in words if w["f"] <= ps + 0.1]
            right = [w for w in words if w["i"] >= ps]
            glued = (left and is_wake(left[-1]["w"])) or (right and is_wake(right[0]["w"]))
            return not glued and pause_length(probs, ps) <= 2.5

        sc = score(res, request_start_s=req_start, request_end_s=s["tend"], pause_ok=ok)
        sc.update(case=k, turn=int(meta[str(k)]["turn"]))
        rows.append(sc)
    return rows


def set_ambient_cases(data, vad, model, mode, grace_s, kind, **kw):
    rows = []
    for c in json.load(open(os.path.join(data, "cases.json"))):
        if c["kind"] != kind:
            continue
        pcm = read_wav(os.path.join(data, c["wav"])) + zeros(3.0)
        res = replay_clip(pcm, vad=vad, model=model, mode=mode, grace_s=grace_s, open_s=c["det_s"], opened_by="wake",
                          gain_db=QUIET_GAIN_DB if (c.get("floor_dbfs") is not None
                                                    and c["floor_dbfs"] < QUIET_FLOOR_DBFS) else None, **kw)
        sc = score(res, request_start_s=c["request_start_s"], request_end_s=c["request_end_s"])
        # one turn = nothing ended between the wake word and the request's end
        sc["one_turn"] = not any(e["t"] < c["request_end_s"] - 0.3 for e in res["ends"])
        sc.update(case=c["wav"])
        rows.append(sc)
    return rows


def set_guided_tv(data, vad, model, mode, grace_s):
    rows = []
    for f in sorted(glob.glob(os.path.join(data, "guided_*_segments_cap.json"))):
        s = json.load(open(f))
        parts = []
        for name in s["files"]:
            a = read_wav(os.path.join(data, name))[:300 * SR * 2]
            parts.append(a + zeros((300 * SR * 2 - len(a)) / 2 / SR))
        whole = b"".join(parts)
        for r in s["req"]:
            a0 = max(0.0, r["wake_end"] - 3.0)
            pcm = whole[int(a0 * SR) * 2:int((r["end"] + 8.0) * SR) * 2]
            det = r["wake_end"] - a0 - 0.1
            res = replay_clip(pcm, vad=vad, model=model, mode=mode, grace_s=grace_s, open_s=det, opened_by="wake")
            sc = score(res, request_start_s=det + 0.1, request_end_s=r["end"] - a0)
            sc.update(case=f"{os.path.basename(f)[7:10]}:{r['n']}")
            rows.append(sc)
    return rows


# -------------------------------------------------------------------------------------------------- ambient helpers
def _ambient_index(ambient):
    idx = {}
    for p in glob.glob(os.path.join(ambient, "ambiente_*.wav")):
        try:
            idx[datetime.strptime(os.path.basename(p)[9:24], "%Y%m%d_%H%M%S")] = p
        except ValueError:
            pass
    return idx


def cut(events, ambient, out, since, until, before=3.0, after=12.0, hours=(8, 22)):
    """One clip per activation (`tipo` "ativou") in [since, until), 08:00-22:00, cut from the ambient recordings."""
    os.makedirs(out, exist_ok=True)
    idx = _ambient_index(ambient)
    starts = sorted(idx)
    made = []
    for line in open(events):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("tipo") != "ativou":
            continue
        ts = datetime.fromisoformat(e["ts"])
        if not (since <= ts < until) or not (hours[0] <= ts.hour < hours[1]):
            continue
        a, b = ts - timedelta(seconds=before), ts + timedelta(seconds=after)
        i = bisect.bisect_right(starts, a) - 1
        if i < 0:
            continue
        buf = b""
        for st in starts[i:i + 2]:
            if st >= b:
                break
            x = read_wav(idx[st])
            lo = max(0.0, (a - st).total_seconds())
            hi = min(len(x) / 2 / SR, (b - st).total_seconds())
            if hi > lo:
                buf += x[int(lo * SR) * 2:int(hi * SR) * 2]
        if len(buf) < (before + after) * SR * 2 * 0.98:
            continue  # not fully covered by the recordings (or a gap between files)
        name = ts.strftime("%Y%m%d_%H%M%S") + ".wav"
        with wave.open(os.path.join(out, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(buf)
        made.append({"wav": name, "ts": e["ts"], "floor_dbfs": e.get("floor_dbfs"), "before_s": before})
    json.dump(made, open(os.path.join(out, "clips.json"), "w"), indent=1)
    return made


def label(clips_dir, asr_path, *, max_wake_gap=2.0):
    """Classifies cut clips by their words. friday_pause: the wake word, a gap >= 0.8 s, more words within 2.5 s.
    short_commands: the wake word, then exactly one word, then nothing for >= 2 s. det_s = wake word end - 0.1."""
    clips = {c["wav"]: c for c in json.load(open(os.path.join(clips_dir, "clips.json")))}
    asr = {}
    for line in open(asr_path):
        o = json.loads(line)
        asr[o["arq"]] = o["palavras"]
    cases = []
    for name, c in sorted(clips.items()):
        ws = asr.get(name) or []
        wake = [i for i, w in enumerate(ws) if is_wake(w["w"]) and abs(w["f"] - c["before_s"]) <= max_wake_gap]
        if not wake:
            continue
        i = wake[-1]
        # "sexta feira" is two tokens: the wake word ends at its last token
        rest = ws[i + 1:]
        if not rest:
            continue
        wake_end = ws[i]["f"]
        gap = rest[0]["i"] - wake_end
        tail = [w for w in rest if w["i"] - rest[0]["i"] <= 15]
        # request = words up to the first gap of >= 2.5 s
        req = [rest[0]]
        for w in rest[1:]:
            if w["i"] - req[-1]["f"] >= 2.5:
                break
            req.append(w)
        base = {"wav": name, "det_s": round(wake_end - 0.1, 2), "floor_dbfs": c.get("floor_dbfs"),
                "request_start_s": round(req[0]["i"], 2), "request_end_s": round(req[-1]["f"], 2),
                "gap_s": round(gap, 2), "n_words": len(req)}
        if 0.8 <= gap <= 2.5:
            cases.append(dict(base, kind="friday_pause"))
        if gap < 2.5 and len(req) == 1 and len(tail) >= 1:
            cases.append(dict(base, kind="short_commands"))
    json.dump(cases, open(os.path.join(clips_dir, "cases.json"), "w"), indent=1)
    return cases


# ------------------------------------------------------------------------------------------------------------------ cli
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--set", choices=["dialogues", "friday_pause", "guided_tv", "short_commands", "cut", "label"],
                    required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["arbiter", "today"], default="arbiter")
    ap.add_argument("--silero", default=os.path.join(_ROOT, "satellite", "program", "vendor", "silero_vad_v6.2.onnx"))
    ap.add_argument("--today-vad", help="openWakeWord's Silero onnx (for --mode today)")
    ap.add_argument("--grace", type=float, default=3.0)
    ap.add_argument("--guardrail", type=float, default=1.2, help="arbiter guardrail_s (a variant to measure)")
    ap.add_argument("--exact-guardrail", action="store_true",
                    help="Pi variant: an extra candidate exactly when the silence reaches the guardrail")
    ap.add_argument("--anchor-offset", type=float, default=ANCORA_FALA_S,
                    help="grace variant: speech counts from the wake-word end + this many seconds")
    ap.add_argument("--grace-frames", type=int, default=2, help="grace variant: speech frames to leave the grace")
    ap.add_argument("--events")
    ap.add_argument("--asr")
    ap.add_argument("--since")
    ap.add_argument("--until")
    a = ap.parse_args(argv)
    if a.set == "cut":
        made = cut(a.events, a.data, a.out, datetime.fromisoformat(a.since), datetime.fromisoformat(a.until))
        print(json.dumps({"clips": len(made)}))
        return 0
    if a.set == "label":
        cases = label(a.data, a.asr)
        print(json.dumps(dict(collections.Counter(c["kind"] for c in cases))))
        return 0
    vad = TodayVad(a.today_vad) if a.mode == "today" else SileroVad(a.silero)
    model = LiveModel() if a.mode == "arbiter" else None
    kw = dict(guardrail_s=a.guardrail, exact_guardrail=a.exact_guardrail, anchor_offset_s=a.anchor_offset,
              grace_frames=a.grace_frames)
    if a.set == "dialogues":
        rows = set_dialogues(a.data, vad, model, a.mode, a.grace, **kw)
    elif a.set == "guided_tv":
        rows = set_guided_tv(a.data, vad, model, a.mode, a.grace)
    else:
        rows = set_ambient_cases(a.data, vad, model, a.mode, a.grace, a.set, **kw)
    summary = summarize(rows)
    if a.set in ("friday_pause", "short_commands"):
        summary["one_turn"] = sum(r["one_turn"] for r in rows)
    if model is not None and model.ms:
        summary["call_ms_median"] = round(statistics.median(model.ms), 1)
    summary.update(set=a.set, mode=a.mode, grace_s=a.grace, guardrail_s=a.guardrail, exact_guardrail=a.exact_guardrail,
                   anchor_offset_s=a.anchor_offset, grace_frames=a.grace_frames)
    json.dump({"summary": summary, "rows": rows}, open(a.out, "w"), indent=1)
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
