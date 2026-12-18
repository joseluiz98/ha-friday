"""Silero 6.2 as the end-of-speech detector (turn arbiter plan Task 9, step 2a). The framing and the fallback run on any
host (standard library only). The tests that run the real model need numpy, onnxruntime and the model file, and skip
cleanly without them (the HAOS host has no onnxruntime wheel; the file comes from the vault, never from git).
cd satellite/program && python3 -m unittest -v test_end_vad
Real model: FRIDAY_SILERO_ONNX=/path/silero_vad_v6.2.onnx python3 -m unittest -v test_end_vad (a Python with onnxruntime)"""
import array
import math
import os
import shutil
import tempfile
import unittest

import end_vad

try:
    import numpy as np
    import onnxruntime  # noqa: F401
except ImportError:
    np = None
MODEL = os.environ.get("FRIDAY_SILERO_ONNX") or end_vad.MODEL_PATH


class FakeModel:
    """Stands in for OnnxSilero: counts the runs and keeps every frame it was given."""

    def __init__(self, probs=None):
        self.frames, self.resets, self._probs = [], 0, list(probs or [])

    def reset(self):
        self.resets += 1

    def run(self, frame):
        self.frames.append(list(frame))
        return self._probs[len(self.frames) - 1] if len(self._probs) >= len(self.frames) else 0.25


def chunk(start=0, n=1280):
    """n int16 samples that count up from `start`, so a lost or repeated sample shows."""
    return array.array("h", range(start, start + n))


class TestFraming(unittest.TestCase):
    def test_vad_frame_interface_unchanged(self):
        """What the program calls on openWakeWord's VAD, `reset_states()` and `predict(x, frame_size=640)` on an 80 ms
        chunk (1280 int16 samples), answers the same way: one float, in [0, 1], for any chunk, and `frame_size` is not
        an error."""
        vad = end_vad.SileroEndVad(FakeModel([0.1, 0.9, 0.5]))
        vad.reset_states()
        value = vad.predict(chunk(), frame_size=640)
        self.assertIsInstance(value, float)
        self.assertAlmostEqual(value, 0.5)  # mean of 0.1 and 0.9: the two frames this chunk completed
        self.assertTrue(0.0 <= vad.predict(chunk(1280), frame_size=640) <= 1.0)
        self.assertIsInstance(vad.predict(chunk(0, 10)), float)  # a short chunk is fine too

    def test_the_capture_chunk_runs_two_then_three_frames_and_loses_no_sample(self):
        model = FakeModel()
        vad = end_vad.SileroEndVad(model)
        vad.predict(chunk(0), frame_size=640)
        self.assertEqual(len(model.frames), 2)  # 1280 = 2 x 512 + 256 carried
        vad.predict(chunk(1280), frame_size=640)
        self.assertEqual(len(model.frames), 5)  # 256 + 1280 = 3 x 512
        self.assertTrue(all(len(f) == end_vad.FRAME for f in model.frames))
        self.assertEqual([s for f in model.frames for s in f], list(range(2560)))  # in order, nothing dropped or repeated

    def test_the_return_is_the_mean_of_the_frames_run_and_the_last_value_when_none_ran(self):
        vad = end_vad.SileroEndVad(FakeModel([0.2, 0.4, 0.9, 0.9, 0.9]))
        self.assertAlmostEqual(vad.predict(chunk(0)), 0.3)
        self.assertAlmostEqual(vad.predict(chunk(1280)), 0.9)
        self.assertAlmostEqual(vad.predict(chunk(0, 100)), 0.9)  # the 2560 samples made exactly 5 frames; 100 pending is not a frame

    def test_reset_drops_the_carried_samples_and_resets_the_model(self):
        model = FakeModel()
        vad = end_vad.SileroEndVad(model)
        self.assertEqual(model.resets, 1)  # built clean
        vad.predict(chunk(0))
        vad.reset_states()
        self.assertEqual(model.resets, 2)
        model.frames.clear()
        vad.predict(chunk(5000))
        self.assertEqual(model.frames[0][0], 5000)  # the first frame after a reset starts at the first new sample
        self.assertEqual(vad.predict(chunk(0, 1)), 0.25)

    def test_numpy_style_input_is_accepted(self):
        """The program passes `np.frombuffer(...)`; anything with `tobytes()` of int16 works."""
        class Fake:
            def __init__(self, a):
                self._a = a

            def tobytes(self):
                return self._a.tobytes()
        vad = end_vad.SileroEndVad(FakeModel([0.6, 0.6]))
        self.assertAlmostEqual(vad.predict(Fake(chunk())), 0.6)

    def test_the_flag_the_program_reads(self):
        self.assertTrue(end_vad.SileroEndVad(FakeModel()).drives_turns)


class TestFallback(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lines = []

    def _create(self, **kw):
        return end_vad.create(lambda: "today's VAD", self.lines.append, **kw)

    def test_a_missing_model_file_falls_back_to_todays_vad_and_logs_it_once(self):
        got = self._create(path=os.path.join(self.d, "nope.onnx"))
        self.assertEqual(got, "today's VAD")
        self.assertEqual(self.lines, [{"end_vad": "fallback", "reason": "asset_missing", "file": end_vad.MODEL_FILE}])

    def test_a_file_that_is_not_the_pinned_model_falls_back(self):
        path = os.path.join(self.d, "other.onnx")
        with open(path, "wb") as f:
            f.write(b"not silero")
        self.assertEqual(self._create(path=path), "today's VAD")
        self.assertEqual(self.lines[0]["reason"], "asset_corrupt")

    def test_a_model_that_will_not_load_falls_back_and_never_raises(self):
        def boom(path, sha):
            raise ImportError("no onnxruntime")
        self.assertEqual(self._create(model_factory=boom), "today's VAD")
        self.assertEqual(self.lines, [{"end_vad": "fallback", "reason": "load_failed", "error": "ImportError"}])

    def test_a_loaded_model_gives_silero_and_the_fallback_is_not_built(self):
        built = []
        got = end_vad.create(lambda: built.append(1), self.lines.append, model_factory=lambda p, s: FakeModel())
        self.assertIsInstance(got, end_vad.SileroEndVad)
        self.assertEqual(built, [])
        self.assertEqual(self.lines, [{"end_vad": "silero_6.2"}])

    def test_the_pinned_hash_is_the_one_in_the_vault_manifest(self):
        import json
        here = os.path.dirname(os.path.abspath(__file__))
        manifest = os.path.join(here, "..", "..", "vault", "manifest.json")
        if not os.path.exists(manifest):
            self.skipTest("no vault manifest next to this program (installed layout)")
        with open(manifest, encoding="utf-8") as f:
            entry = json.load(f)["files"].get("satellite/program/vendor/" + end_vad.MODEL_FILE)
        self.assertIsNotNone(entry, "the model must be in the vault manifest so the image and the OTA package ship it")
        self.assertEqual(entry["sha256"], end_vad.MODEL_SHA256)


@unittest.skipUnless(np is not None and os.path.isfile(MODEL), "needs numpy, onnxruntime and the Silero 6.2 model file")
class TestRealModel(unittest.TestCase):
    def test_the_model_file_is_the_pinned_one(self):
        self.assertEqual(end_vad.sha256_of(MODEL), end_vad.MODEL_SHA256)

    def _vad(self):
        return end_vad.SileroEndVad(end_vad.OnnxSilero(MODEL))

    def _pcm(self, f, n=1280, start=0):
        return np.array([int(8000 * math.sin(2 * math.pi * f * (start + i) / 16000)) for i in range(n)], dtype=np.int16)

    def test_silence_is_not_speech_and_every_value_is_a_probability(self):
        vad = self._vad()
        values = [vad.predict(np.zeros(1280, dtype=np.int16), frame_size=640) for _ in range(25)]
        self.assertTrue(all(0.0 <= v <= 1.0 for v in values))
        self.assertLess(max(values), 0.2)

    def test_the_same_audio_after_a_reset_gives_the_same_values(self):
        vad = self._vad()
        audio = [self._pcm(200 + 50 * k, start=1280 * k) for k in range(6)]
        first = [vad.predict(a, frame_size=640) for a in audio]
        vad.reset_states()
        second = [vad.predict(a, frame_size=640) for a in audio]
        self.assertEqual(first, second)

    def test_state_is_carried_between_chunks(self):
        vad = self._vad()
        audio = [self._pcm(300, start=1280 * k) for k in range(6)]
        carried = [vad.predict(a, frame_size=640) for a in audio]
        alone = []
        for a in audio:  # a fresh model each time: no state, no context
            vad.reset_states()
            alone.append(vad.predict(a, frame_size=640))
        self.assertNotEqual(carried[1:], alone[1:])

    def test_create_with_the_real_file_gives_silero(self):
        lines = []
        got = end_vad.create(lambda: None, lines.append, path=MODEL)
        self.assertIsInstance(got, end_vad.SileroEndVad)
        self.assertEqual(lines, [{"end_vad": "silero_6.2"}])


if __name__ == "__main__":
    unittest.main()
