"""LiveKit turn detector v1-mini, behind one small adapter (spec 2026-12-14 Part 2, "Code isolation").

Every LiveKit import lives in this module, inside `load()`, so the rest of the gateway and the test suites run without
the package. The model ships inside the `livekit-local-inference` wheel (a native library with the weights; pinned in
requirements.lock): the image build downloads it, the repo never holds it. It is used inside Pipecat under a written
permission from LiveKit (see THIRD_PARTY_NOTICES.md); nothing here trains on its outputs.

The adapter calls the package's public `EOT.predict` with the same windowing LiveKit Agents' local transport uses (the
last 2 s of the turn, plus the full turn length as a feature), because that transport turns every model failure into
probability 1.0, and the arbiter needs a failure to be a failure (`fail_open`). The golden test (a fixed clip gives the
recorded probability within 1e-3) fails on an upgrade that changes the model, the windowing or the threshold.
"""
import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor

MODE_FILE = "/srv/friday/state/turn-model-mode"
SAMPLE_RATE = 16000
MAX_SAMPLES = 32000  # EOT_MAX_SAMPLES of livekit-local-inference 0.3.2 (2.0 s at 16 kHz); load() checks it
THRESHOLD_LANGUAGE = "pt"


def model_mode(path=MODE_FILE):
    """True unless the state file holds `off` (missing, empty or unreadable = on). Read at the start of every conversation."""
    try:
        with open(path) as f:
            return f.read().strip().lower() != "off"
    except OSError:
        return True


class TurnModel:
    """One model instance, at most `max_concurrent` predictions at once, one CPU thread each."""

    def __init__(self, max_concurrent=2, *, backend=None, threshold=None):
        self._max_concurrent = max_concurrent
        self._backend = backend  # callable(pcm16 bytes, turn_samples) -> probability; tests pass a fake
        self._threshold = threshold
        self._pool = ThreadPoolExecutor(max_workers=max_concurrent, thread_name_prefix="turn-model")

    @property
    def threshold(self):
        if self._threshold is None:
            raise RuntimeError("TurnModel.load() has not run: no threshold yet")
        return self._threshold

    def load(self):
        """Loads the model once, one intra-op thread per call, and warms it with one dummy call."""
        if self._backend is not None:
            return
        # The native library reads this when its model singleton starts: "none" is one thread per call (measured: the
        # default and "full"/"basic" run two threads, ~1.9 cores per call; numbers like "1" are ignored).
        os.environ["EOT_PARALLELISM"] = "none"
        import numpy as np
        from livekit.local_inference import EOT, EOT_MAX_SAMPLES, EOT_THRESHOLDS, init_eot

        if EOT_MAX_SAMPLES != MAX_SAMPLES:
            raise RuntimeError(f"livekit-local-inference window is {EOT_MAX_SAMPLES} samples, the adapter expects {MAX_SAMPLES}")
        init_eot()
        eot = EOT()

        def backend(pcm16, turn_samples):
            return float(eot.predict(np.frombuffer(pcm16, dtype=np.int16).copy(), turn_samples=turn_samples))

        self._threshold = float(EOT_THRESHOLDS[THRESHOLD_LANGUAGE])
        backend(b"\x00\x00" * SAMPLE_RATE, SAMPLE_RATE)  # warm-up
        self._backend = backend

    def _call(self, pcm16, turn_samples):
        t0 = time.monotonic()
        prob = self._backend(pcm16, turn_samples)
        return prob, (time.monotonic() - t0) * 1000.0

    async def predict(self, pcm16, rate=SAMPLE_RATE):
        """(probability that the turn ended, call ms) for the turn audio so far (mono int16 LE). Raises on any failure."""
        if rate != SAMPLE_RATE:
            raise ValueError(f"the turn model takes {SAMPLE_RATE} Hz audio, got {rate}")
        if len(pcm16) % 2:
            raise ValueError("pcm16 must hold whole 16-bit samples")
        if self._backend is None:
            raise RuntimeError("TurnModel.load() has not run")
        turn_samples = len(pcm16) // 2
        window = pcm16[-MAX_SAMPLES * 2:]
        return await asyncio.get_running_loop().run_in_executor(self._pool, self._call, window, turn_samples)

    def close(self):
        self._pool.shutdown(wait=False)
