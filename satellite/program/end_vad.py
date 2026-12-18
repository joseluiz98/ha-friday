"""Silero VAD 6.2 as the end-of-speech detector (turn arbiter plan 2026-12-14, Task 9, spec Part 3).

`friday_satelite.py` keeps openWakeWord's VAD for the wake word. Only the end-of-speech probability (`_end_speech_prob`)
may come from this module, and only when the model file shipped with the program loads; otherwise `create` hands back
today's VAD and says so in one log line.

`SileroEndVad` has the same two methods as `openwakeword.vad.VAD` that the program calls (`reset_states()` and
`predict(x, frame_size)`), so the call site does not change: `predict` takes the 80 ms capture chunk (1280 int16
samples) and returns one float, the mean of the model runs the chunk completed (openWakeWord's VAD also averages).
Silero 6.x takes exactly 512 samples per run at 16 kHz, so the remainder (1280 = 2 x 512 + 256) carries to the next call.

The framing is plain Python (`array`), so it runs and is tested on hosts without numpy; numpy and onnxruntime are
imported only when the model is built, on the Pi. The model file is public (MIT, `vendor/SOURCE.md`) and comes from the
vault like the rest of `vendor/`; nothing of the house is involved.
"""
import array
import hashlib
import os

SAMPLE_RATE = 16000
FRAME = 512  # the only frame size Silero 6.x takes at 16 kHz (32 ms)
CONTEXT = 64  # samples of the previous frame the official wrapper prepends to every run
STATE_SHAPE = (2, 1, 128)
MODEL_FILE = "silero_vad_v6.2.onnx"
MODEL_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", MODEL_FILE)


class AssetMissing(Exception):
    """The model file is not where the program expects it (a Pi that updated without the vault file)."""


class AssetCorrupt(Exception):
    """The file is there but is not the pinned Silero 6.2 model."""


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class OnnxSilero:
    """One Silero 6.2 session: 1 intra + 1 inter op thread (the bench's setting), the official wrapper's context and state."""

    def __init__(self, path: str = MODEL_PATH, sha256: str = MODEL_SHA256):
        if not os.path.isfile(path):
            raise AssetMissing(path)
        if sha256 and sha256_of(path) != sha256:
            raise AssetCorrupt(path)
        import numpy as np
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self._np = np
        self._sess = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
        if {i.name for i in self._sess.get_inputs()} != {"input", "state", "sr"}:
            raise AssetCorrupt(path)  # not a Silero 6.x graph
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        np = self._np
        self._state = np.zeros(STATE_SHAPE, dtype=np.float32)
        self._context = np.zeros((1, CONTEXT), dtype=np.float32)

    def run(self, frame) -> float:
        """`frame`: an `array('h')` of exactly FRAME samples. Returns the speech probability of that frame."""
        np = self._np
        x = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        x = np.concatenate([self._context, x[None, :]], axis=1)
        out, self._state = self._sess.run(None, {"input": x, "state": self._state, "sr": self._sr})
        self._context = x[:, -CONTEXT:]
        return float(out[0][0])


class SileroEndVad:
    """The same interface as `openwakeword.vad.VAD` for what the program calls, over any `model` with `run(frame)` and `reset()`."""

    # read by `friday_satelite._end_speech_prob`: unlike today's second VAD (which only runs with the quiet-room gain),
    # this one is the end-of-speech source for every conversation the Pi's speech drives
    drives_turns = True

    def __init__(self, model):
        self._model = model
        self.reset_states()

    def reset_states(self, batch_size: int = 1) -> None:
        """New conversation (or new gain): drops the carried samples and the model's context and state."""
        self._pending = array.array("h")
        self._last = 0.0
        self._model.reset()

    def predict(self, x, frame_size: int = 640) -> float:
        """`x`: int16 samples (a numpy array or an `array('h')`), any length. `frame_size` is accepted and ignored: the
        model's frame is fixed. Returns the mean probability of the frames this call completed (the previous value if
        it completed none)."""
        self._pending.frombytes(x.tobytes())
        probs = []
        while len(self._pending) >= FRAME:
            frame = self._pending[:FRAME]
            del self._pending[:FRAME]
            probs.append(self._model.run(frame))
        if probs:
            self._last = sum(probs) / len(probs)
        return self._last


def create(fallback, log, path: str = MODEL_PATH, sha256: str = MODEL_SHA256, model_factory=OnnxSilero):
    """Silero 6.2 if the model file loads; otherwise `fallback()` (today's VAD) and one log line saying why.
    `log(dict)` is called once. Never raises: the program must start without the asset."""
    try:
        model = model_factory(path, sha256)
    except AssetMissing:
        log({"end_vad": "fallback", "reason": "asset_missing", "file": MODEL_FILE})
    except AssetCorrupt:
        log({"end_vad": "fallback", "reason": "asset_corrupt", "file": MODEL_FILE})
    except Exception as err:  # noqa: BLE001 - onnxruntime or numpy missing, an unreadable file, a failed session
        log({"end_vad": "fallback", "reason": "load_failed", "error": type(err).__name__})
    else:
        log({"end_vad": "silero_6.2"})
        return SileroEndVad(model)
    return fallback()
