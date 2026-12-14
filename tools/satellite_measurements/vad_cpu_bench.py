"""Bench: what does Silero 6.2 cost on the Pi 3 next to today's end-of-speech VAD? (turn arbiter plan, Task 9.)

Runs ON THE PI, with the satellite's own venv (`/opt/friday/current/venv/bin/python`: onnxruntime 1.30.0, numpy 2.5.3,
openwakeword 0.6.0 from `satellite/program/requirements.lock`). The only inputs are a 16 kHz WAV and the Silero 6.2 onnx.
The WAV is read; nothing is written, uploaded or kept. The satellite program is NOT stopped: the question is the extra
cost while it runs (plan Step 1: MK2, listening-beam worker up, nothing else heavy on that Pi).

    /opt/friday/current/venv/bin/python vad_cpu_bench.py --wav /tmp/vad_bench/ambient60.wav \\
        --silero /tmp/vad_bench/silero_vad_v6.2.onnx
    /opt/friday/current/venv/bin/python vad_cpu_bench.py --howto      # how to fetch the onnx (public model, no household data)

What is measured, for each VAD over the same first 60 s of the WAV, paced in real time (the way the program feeds it):
CPU % of one core = process CPU time (user + system, every thread of this process) / wall time. At real-time pace, wall
time = audio time, so this equals the share of one core the VAD would take in the program. Single thread: the onnxruntime
sessions use intra and inter op threads = 1, as openWakeWord's VAD does.

- "today": `openwakeword.vad.VAD()` (default model), called the way `friday_satelite.py:2057` and `_end_speech_prob` call
  it: an 80 ms chunk (1280 samples) per call, `frame_size=640` (two model runs per call, 25 runs/s).
- "silero62": Silero VAD 6.2, one model run per 32 ms frame (512 samples at 16 kHz, plus the 64-sample context the
  official wrapper prepends, 31.25 runs/s), state carried between frames.

Pass rule of the plan: silero62 costs <= 5 points of one core more than today (`delta_points`). The program runs the
wake VAD all the time and a second one (the end-of-speech VAD) only while a quiet-room gain is active, so "today" here is
ONE VAD instance; swapping each instance for Silero 6.2 costs `delta_points` each.
"""
import argparse
import array
import hashlib
import json
import os
import statistics
import sys
import time
import wave

SAMPLE_RATE = 16000
TODAY_CHUNK = 1280            # 80 ms: the capture chunk the program feeds the VAD
TODAY_FRAME = 640             # frame_size the program passes to `vad.predict`
SILERO_FRAME = 512            # 32 ms at 16 kHz: the only frame size Silero 6.x takes at 16 kHz
SILERO_CONTEXT = 64
SILERO_STATE_SHAPE = (2, 1, 128)
WARMUP_S = 2.0
MEASURE_S = 60.0
PASS_POINTS = 5.0

SILERO_VERSION = "v6.2"
SILERO_URL = "https://github.com/snakers4/silero-vad/raw/v6.2/src/silero_vad/data/silero_vad.onnx"
SILERO_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
SILERO_BYTES = 2327524

HOWTO = f"""Silero VAD {SILERO_VERSION} (MIT licence, public model: no household data involved).

Fetch on any machine with internet (not on the Pi if it has none; copy the file over with scp):

    mkdir -p /tmp/vad_bench && cd /tmp/vad_bench
    curl -fL -o silero_vad_v6.2.onnx {SILERO_URL}
    echo "{SILERO_SHA256}  silero_vad_v6.2.onnx" | sha256sum -c -

Expected: {SILERO_BYTES} bytes, sha256 {SILERO_SHA256}.
Source: github.com/snakers4/silero-vad, tag v6.2, file src/silero_vad/data/silero_vad.onnx. The tags v6.2.1, v6.2.2 and
v6.2.3 carry the same file (same sha256); v6.3 is a different model (do not use it for this bench).
The bench refuses a file with another sha256 unless you pass --skip-sha.
"""


class BenchError(Exception):
    """Something the operator must fix (wrong WAV, wrong model file); the message says what."""


# ---- audio (stdlib only, so the logic runs without numpy)

def read_wav(path: str, channel: int = 0, seconds: float = MEASURE_S) -> array.array:
    """The first `seconds` of one channel of a 16 kHz 16-bit WAV, as int16 samples."""
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise BenchError(f"{path}: needs 16-bit samples, got {8 * w.getsampwidth()}-bit")
        if w.getframerate() != SAMPLE_RATE:
            raise BenchError(f"{path}: needs {SAMPLE_RATE} Hz, got {w.getframerate()} Hz")
        n_ch = w.getnchannels()
        if not 0 <= channel < n_ch:
            raise BenchError(f"{path}: has {n_ch} channel(s), --channel {channel} does not exist")
        raw = w.readframes(int(seconds * SAMPLE_RATE))
    data = array.array("h")
    data.frombytes(raw[: len(raw) - len(raw) % (2 * n_ch)])
    if sys.byteorder == "big":
        data.byteswap()
    return data[channel::n_ch] if n_ch > 1 else data


def chunks(samples, size: int) -> list:
    """Whole chunks of `size` samples; the incomplete tail is dropped."""
    return [samples[i:i + size] for i in range(0, len(samples) - size + 1, size)]


# ---- the two VADs (heavy imports stay inside, so the tests run on a host without numpy or onnxruntime)

class TodayVad:
    """The satellite's VAD today: openWakeWord's Silero (v3 style), one thread, default model."""
    name = "today"
    chunk = TODAY_CHUNK

    def __init__(self):
        import numpy as np
        from openwakeword.vad import VAD
        self._np = np
        self._vad = VAD()
        self.detail = "openwakeword.vad.VAD() default model, 640-sample frames, 1 thread"

    def reset(self):
        self._vad.reset_states()

    def process(self, chunk) -> float:
        return float(self._vad.predict(self._np.frombuffer(chunk, dtype=self._np.int16), frame_size=TODAY_FRAME))


class Silero62:
    """Silero VAD 6.2 through onnxruntime, 1 intra and 1 inter op thread, the official wrapper's context and state."""
    name = "silero62"
    chunk = SILERO_FRAME

    def __init__(self, onnx_path: str):
        import numpy as np
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self._np = np
        self._sess = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])
        names = {i.name for i in self._sess.get_inputs()}
        if names != {"input", "state", "sr"}:
            raise BenchError(f"{onnx_path}: inputs are {sorted(names)}, expected input/state/sr: not Silero 6.x")
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.detail = f"{os.path.basename(onnx_path)}, 512-sample frames, 1 intra + 1 inter op thread, onnxruntime {ort.__version__}"
        self.reset()

    def reset(self):
        np = self._np
        self._state = np.zeros(SILERO_STATE_SHAPE, dtype=np.float32)
        self._context = np.zeros((1, SILERO_CONTEXT), dtype=np.float32)

    def process(self, chunk) -> float:
        np = self._np
        x = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
        x = np.concatenate([self._context, x[None, :]], axis=1)
        out, self._state = self._sess.run(None, {"input": x, "state": self._state, "sr": self._sr})
        self._context = x[:, -SILERO_CONTEXT:]
        return float(out[0][0])


# ---- the measurement

def run_pass(vad, frames: list, pace: bool, clock=time.perf_counter, cpu_clock=time.process_time, sleep=time.sleep) -> dict:
    """Feed every frame once. With `pace`, each frame waits for its real-time slot (frame i is due at i * frame_s).
    Returns CPU and wall seconds, CPU % of one core, the audio seconds fed, how many frames were late and the worst lag."""
    frame_s = vad.chunk / SAMPLE_RATE
    probs_sum, late, worst_lag = 0.0, 0, 0.0
    cpu0, t0 = cpu_clock(), clock()
    for i, f in enumerate(frames):
        if pace:
            due = t0 + i * frame_s
            now = clock()
            if now < due:
                sleep(due - now)
        probs_sum += vad.process(f)
        lag = clock() - (t0 + (i + 1) * frame_s) if pace else 0.0
        if lag > frame_s:
            late += 1
        worst_lag = max(worst_lag, lag)
    if pace:  # the last slot too: wall time = audio time, so CPU / wall is the share of a core at real-time pace
        end = t0 + len(frames) * frame_s
        if clock() < end:
            sleep(end - clock())
    cpu, wall = cpu_clock() - cpu0, clock() - t0
    audio = len(frames) * frame_s
    return {"cpu_s": cpu, "wall_s": wall, "audio_s": audio,
            "cpu_pct": 100.0 * cpu / wall if wall > 0 else 0.0,
            "cpu_pct_of_audio": 100.0 * cpu / audio if audio > 0 else 0.0,
            "late_frames": late, "worst_lag_ms": 1000.0 * max(worst_lag, 0.0), "mean_prob": probs_sum / max(len(frames), 1)}


def measure(vad, samples, pace: bool, repeats: int = 1, warmup_s: float = WARMUP_S, measure_s: float = MEASURE_S, **clocks) -> dict:
    """Warm up on the first `warmup_s` of the audio (not counted; onnxruntime's first runs allocate), reset, then `repeats` timed
    passes over the first `measure_s`. The reported CPU % is the median of the passes."""
    frames = chunks(samples, vad.chunk)
    per_s = SAMPLE_RATE / vad.chunk
    n_warm, n_meas = int(warmup_s * per_s), int(measure_s * per_s)
    if len(frames) < n_warm + 1:
        raise BenchError(f"{vad.name}: the audio is too short ({len(frames) / per_s:.1f} s) for a {warmup_s:.0f} s warm-up")
    for f in frames[:n_warm]:
        vad.process(f)
    timed = frames[:n_meas]
    passes = []
    for _ in range(repeats):
        vad.reset()
        passes.append(run_pass(vad, timed, pace, **clocks))
    cpu = [p["cpu_pct"] for p in passes]
    return {"name": vad.name, "detail": getattr(vad, "detail", ""), "frames": len(timed), "audio_s": passes[0]["audio_s"],
            "model_runs_per_s": per_s * (2 if vad.name == "today" else 1),
            "cpu_pct_median": statistics.median(cpu), "cpu_pct_all": cpu,
            "late_frames": sum(p["late_frames"] for p in passes), "worst_lag_ms": max(p["worst_lag_ms"] for p in passes),
            "passes": passes}


def compare(today: dict, silero: dict, limit_points: float = PASS_POINTS) -> dict:
    """The plan's rule: Silero 6.2 may cost at most `limit_points` of one core more than today. A run that fell behind
    real time (late frames) cannot pass: its CPU % is a floor, not the cost."""
    delta = silero["cpu_pct_median"] - today["cpu_pct_median"]
    behind = (silero["late_frames"] or today["late_frames"]) > 0
    return {"delta_points": delta, "limit_points": limit_points, "fell_behind": behind,
            "pass": bool(delta <= limit_points and not behind)}


# ---- support

def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def environment() -> dict:
    """Where this ran: enough to tell a throttled or busy Pi from a clean one. Best effort, never raises."""
    env = {"python": sys.executable, "version": sys.version.split()[0]}
    for mod in ("numpy", "onnxruntime", "openwakeword"):
        try:
            env[mod] = getattr(__import__(mod), "__version__", "?")
        except Exception as e:  # noqa: BLE001
            env[mod] = f"missing ({type(e).__name__})"
    try:
        env["loadavg"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        pass
    try:
        with open("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") as f:
            env["cpu0_mhz"] = int(f.read()) // 1000
    except OSError:
        pass
    return env


def render(env: dict, today: dict, silero: dict, verdict: dict) -> str:
    lines = [f"environment: {json.dumps(env)}",
             f"audio: {today['audio_s']:.1f} s measured per pass, {len(today['cpu_pct_all'])} pass(es), single thread",
             ""]
    for r in (today, silero):
        lines.append(f"{r['name']:9s} CPU {r['cpu_pct_median']:6.2f} % of one core   passes {[round(x, 2) for x in r['cpu_pct_all']]}"
                     f"   runs/s {r['model_runs_per_s']:.2f}   late frames {r['late_frames']}   worst lag {r['worst_lag_ms']:.0f} ms")
        lines.append(f"          {r['detail']}")
    lines += ["", f"delta (silero62 - today): {verdict['delta_points']:+.2f} points of one core (limit +{verdict['limit_points']:.0f})",
              "RESULT: " + ("PASS" if verdict["pass"] else "FAIL" + (" (fell behind real time: CPU % is a floor)" if verdict["fell_behind"] else ""))]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--howto", action="store_true", help="print how to fetch the Silero 6.2 onnx and exit")
    ap.add_argument("--wav", help="16 kHz 16-bit WAV, at least 60 s (the first 2 s are also played once beforehand as warm-up)")
    ap.add_argument("--silero", help="path to silero_vad v6.2 onnx")
    ap.add_argument("--channel", type=int, default=0, help="channel of a multi-channel WAV (default 0)")
    ap.add_argument("--repeats", type=int, default=2, help="timed passes per VAD, order today, silero, today, silero... (default 2)")
    ap.add_argument("--no-pace", action="store_true", help="run flat out instead of real time (CPU %% then only reads as cpu_s / audio_s)")
    ap.add_argument("--skip-sha", action="store_true", help="accept an onnx with another sha256")
    a = ap.parse_args(argv)
    if a.howto:
        print(HOWTO)
        return 0
    if not a.wav or not a.silero:
        ap.error("--wav and --silero are required (see --howto)")
    try:
        if not a.skip_sha and sha256_of(a.silero) != SILERO_SHA256:
            raise BenchError(f"{a.silero}: sha256 differs from Silero {SILERO_VERSION} ({SILERO_SHA256}); see --howto")
        samples = read_wav(a.wav, a.channel)
        today_vad, silero_vad = TodayVad(), Silero62(a.silero)
        pace = not a.no_pace
        # alternate the order so a thermal or background drift does not favour one of them
        runs = {"today": [], "silero62": []}
        today = silero = None
        for i in range(max(a.repeats, 1)):
            for vad in ((today_vad, silero_vad) if i % 2 == 0 else (silero_vad, today_vad)):
                r = measure(vad, samples, pace, repeats=1)
                runs[vad.name].append(r)
        def merge(rs):
            m = dict(rs[0])
            m["cpu_pct_all"] = [r["cpu_pct_median"] for r in rs]
            m["cpu_pct_median"] = statistics.median(m["cpu_pct_all"])
            m["late_frames"] = sum(r["late_frames"] for r in rs)
            m["worst_lag_ms"] = max(r["worst_lag_ms"] for r in rs)
            return m
        today, silero = merge(runs["today"]), merge(runs["silero62"])
    except BenchError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    verdict = compare(today, silero)
    print(render(environment(), today, silero, verdict))
    print(json.dumps({"today_cpu_pct": round(today["cpu_pct_median"], 2), "silero62_cpu_pct": round(silero["cpu_pct_median"], 2),
                      "delta_points": round(verdict["delta_points"], 2), "pass": verdict["pass"]}))
    return 0 if verdict["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
