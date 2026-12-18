"""Tests for the LiveKit v1-mini adapter: the state file, the call limits and (inside the friday image) the golden clip.

The fake backend sleeps with time.sleep on purpose: a predict that blocked the event loop would serialise two calls and
fail the concurrency tests, which asyncio.sleep would hide.
"""
import asyncio
import json
import os
import tempfile
import time
import unittest

import turn_model
from turn_model import TurnModel, model_mode

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN_WAV = os.path.join(HERE, "fixtures", "turn_model_golden.wav")
GOLDEN_JSON = os.path.join(HERE, "fixtures", "turn_model_golden.json")


def have_livekit():
    try:
        import livekit.local_inference  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


class SlowBackend:
    """Stands in for the native model: blocks the calling thread for `delay` seconds, like the real predict."""

    def __init__(self, delay=0.2, prob=0.5, fail=False):
        self.delay, self.prob, self.fail, self.calls = delay, prob, fail, []

    def __call__(self, pcm16, turn_samples):
        self.calls.append((len(pcm16), turn_samples))
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("native model failed")
        return self.prob


def pcm(seconds, rate=16000):
    return b"\x01\x00" * int(seconds * rate)


class ModeFileTest(unittest.TestCase):
    def write(self, text):
        d = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "turn-model-mode")
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_mode_file_missing_is_on(self):
        self.assertTrue(model_mode(os.path.join(tempfile.gettempdir(), "no-such-turn-model-mode")))

    def test_mode_file_off_is_off(self):
        self.assertFalse(model_mode(self.write("off\n")))

    def test_mode_file_on_or_junk_is_on(self):
        self.assertTrue(model_mode(self.write("on\n")))
        self.assertTrue(model_mode(self.write("")))
        self.assertTrue(model_mode(self.write("maybe")))

    def test_default_path_is_the_state_file(self):
        self.assertEqual(turn_model.MODE_FILE, "/srv/friday/state/turn-model-mode")


class LimitsTest(unittest.IsolatedAsyncioTestCase):
    def model(self, backend, max_concurrent=2):
        return TurnModel(max_concurrent=max_concurrent, backend=backend, threshold=0.3074)

    async def test_two_predictions_run_concurrently(self):
        m = self.model(SlowBackend(0.2))
        t0 = time.monotonic()
        await asyncio.gather(m.predict(pcm(1)), m.predict(pcm(1)))
        self.assertLess(time.monotonic() - t0, 0.35)

    async def test_third_prediction_waits(self):
        m = self.model(SlowBackend(0.2))
        t0 = time.monotonic()
        await asyncio.gather(m.predict(pcm(1)), m.predict(pcm(1)), m.predict(pcm(1)))
        self.assertGreaterEqual(time.monotonic() - t0, 0.4)

    async def test_returns_probability_and_call_ms(self):
        m = self.model(SlowBackend(0.1, prob=0.42))
        prob, ms = await m.predict(pcm(1))
        self.assertEqual(prob, 0.42)
        self.assertGreaterEqual(ms, 95)
        self.assertLess(ms, 250)

    async def test_event_loop_stays_free_during_a_call(self):
        m = self.model(SlowBackend(0.3))
        ticks = []

        async def ticker():
            for _ in range(5):
                await asyncio.sleep(0.05)
                ticks.append(time.monotonic())

        await asyncio.gather(m.predict(pcm(1)), ticker())
        self.assertEqual(len(ticks), 5)

    async def test_backend_failure_raises(self):
        m = self.model(SlowBackend(0.0, fail=True))
        with self.assertRaises(RuntimeError):
            await m.predict(pcm(1))
        # the slot is released: the next call still runs
        m._backend = SlowBackend(0.0, prob=0.9)
        self.assertEqual((await m.predict(pcm(1)))[0], 0.9)

    async def test_long_turn_sends_the_last_two_seconds_and_the_full_length(self):
        backend = SlowBackend(0.0)
        m = self.model(backend)
        await m.predict(pcm(6))
        self.assertEqual(backend.calls, [(32000 * 2, 6 * 16000)])

    async def test_short_turn_sends_everything(self):
        backend = SlowBackend(0.0)
        m = self.model(backend)
        await m.predict(pcm(0.5))
        self.assertEqual(backend.calls, [(8000 * 2, 8000)])

    async def test_other_rates_are_refused(self):
        m = self.model(SlowBackend(0.0))
        with self.assertRaises(ValueError):
            await m.predict(pcm(1, 8000), rate=8000)

    async def test_odd_length_is_refused(self):
        m = self.model(SlowBackend(0.0))
        with self.assertRaises(ValueError):
            await m.predict(b"\x00\x00\x00")

    async def test_predict_before_load_raises(self):
        with self.assertRaises(RuntimeError):
            await TurnModel().predict(pcm(1))

    def test_threshold_needs_load_or_an_explicit_value(self):
        self.assertEqual(self.model(SlowBackend()).threshold, 0.3074)
        with self.assertRaises(RuntimeError):
            TurnModel().threshold


@unittest.skipUnless(have_livekit(), "needs livekit-local-inference (friday image only)")
class GoldenTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = TurnModel()
        cls.model.load()
        with open(GOLDEN_JSON) as f:
            cls.golden = json.load(f)

    def clip(self):
        import wave
        with wave.open(GOLDEN_WAV) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (16000, 1, 2))
            return w.readframes(w.getnframes())

    async def test_golden_probability(self):
        prob, _ = await self.model.predict(self.clip())
        self.assertAlmostEqual(prob, self.golden["prob"], delta=1e-3)

    async def test_golden_is_not_saturated(self):
        self.assertTrue(0.02 < self.golden["prob"] < 0.98)

    async def test_package_version_matches_the_golden(self):
        from importlib.metadata import version
        self.assertEqual(version("livekit-local-inference"), self.golden["package"])

    def test_threshold_is_the_portuguese_value_of_the_package(self):
        from livekit.local_inference import EOT_THRESHOLDS
        self.assertEqual(self.model.threshold, EOT_THRESHOLDS["pt"])
        self.assertEqual(self.model.threshold, self.golden["threshold"])

    def test_default_threading_is_kept(self):
        # The owner chose the library's two threads (~240 ms a call) over EOT_PARALLELISM=none (one thread, ~358 ms).
        from livekit.local_inference import _native
        self.assertNotEqual(os.environ.get("EOT_PARALLELISM"), "none")
        self.assertGreater(_native._parallelism(), 0)

    async def test_two_real_predictions_do_not_serialise(self):
        clip = self.clip()
        t0 = time.monotonic()
        await self.model.predict(clip)
        one = time.monotonic() - t0
        t0 = time.monotonic()
        await asyncio.gather(self.model.predict(clip), self.model.predict(clip))
        two = time.monotonic() - t0
        print(f"\n  real model: one call {one * 1000:.0f} ms, two at once {two * 1000:.0f} ms")
        self.assertLess(two, one * 1.8)


if __name__ == "__main__":
    unittest.main()
