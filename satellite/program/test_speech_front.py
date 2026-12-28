import types
import unittest

import speech_front as sf


class FakeVad:
    """Its answer needs context: `need` frames heard since the last reset."""

    def __init__(self, need=0, values=None):
        self.need, self.values = need, list(values or [])
        self.heard, self.resets = [], 0

    def reset_states(self):
        self.resets += 1
        self.heard = []

    def predict(self, x, frame_size=640):
        self.heard.append(x)
        if self.values:
            return self.values.pop(0)
        return 1.0 if len(self.heard) > self.need else 0.0


class FakeSuppressor:
    def __init__(self, fail_at=None):
        self.n, self.fail_at = 0, fail_at

    def clean(self, pcm):
        self.n += 1
        if self.n == self.fail_at:
            raise RuntimeError("boom")
        return b"c" + pcm


def same(pcm):
    return pcm


def frame(i):
    return b"%d" % i


def fed(front, n, first=0):
    for i in range(first, first + n):
        front.feed(frame(i))


class TestStart(unittest.TestCase):
    def test_a_conversation_starts_with_the_sound_before_it(self):
        front, vad = sf.SpeechFront(), FakeVad(need=5)
        fed(front, 40)
        front.open(-55.0)
        front.start(vad, same)
        self.assertEqual(vad.heard, [frame(i) for i in range(39 - sf.WARM_FRAMES, 39)])
        self.assertEqual(front.probability(vad, same), 1.0)  # cold, this answer would be 0
        self.assertEqual(vad.heard[-1], frame(39))           # and the frame of now is heard once

    def test_right_after_the_program_starts_there_is_less_sound(self):
        front, vad = sf.SpeechFront(), FakeVad()
        fed(front, 2)
        front.start(vad, same)
        self.assertEqual(vad.heard, [frame(0)])

    def test_the_first_frame_of_all(self):
        front, vad = sf.SpeechFront(), FakeVad()
        fed(front, 1)
        front.start(vad, same)
        self.assertEqual(vad.heard, [])
        self.assertEqual(front.probability(vad, same), 1.0)

    def test_the_input_is_prepared_also_in_the_sound_before(self):
        front, vad = sf.SpeechFront(), FakeVad()
        fed(front, 3)
        front.start(vad, lambda pcm: b"g" + pcm)
        self.assertEqual(vad.heard, [b"g0", b"g1"])


class TestRenew(unittest.TestCase):
    def run_values(self, values, before=30):
        front, vad = sf.SpeechFront(), FakeVad(values=[0.0] * sf.WARM_FRAMES + values)
        fed(front, before)
        front.start(vad, same)
        return front, vad

    def test_without_an_answer_of_hers_the_state_stays(self):
        front, vad = self.run_values([0.01] * 500)
        for i in range(100):
            front.feed(frame(100 + i))
            front.probability(vad, same)
        self.assertEqual(vad.resets, 1)

    def test_after_her_answer_the_state_is_new_at_the_next_frame_only(self):
        front, vad = self.run_values([0.9] * 500)
        front.renew_soon()
        for i in range(3):
            front.feed(frame(100 + i))
            front.probability(vad, same)
        self.assertEqual(vad.resets, 2)
        # the frames before the first one, that one, and the two after it: each frame once
        self.assertEqual(vad.heard, [frame(i) for i in range(30 - sf.RENEW_FRAMES, 30)] + [frame(i) for i in (100, 101, 102)])


class TestRenewDuringTheReplay(unittest.TestCase):
    def test_an_answer_that_ends_in_the_middle_asks_for_one_more(self):
        front, vad = sf.SpeechFront(), FakeVad()
        for i in range(20):
            front.feed(frame(i))
        front.start(vad, same)
        front.renew_soon()
        ended = []

        def prepare(pcm):
            if not ended:
                ended.append(1), front.renew_soon()
            return pcm
        front.probability(vad, prepare)
        front.probability(vad, same)
        self.assertEqual(vad.resets, 3)


class TestFilter(unittest.TestCase):
    def test_a_noisy_room_hears_the_filtered_sound(self):
        front, vad = sf.SpeechFront(FakeSuppressor()), FakeVad()
        fed(front, 20)
        front.open(sf.NOISY_FLOOR_DBFS)
        front.start(vad, same)
        front.probability(vad, same)
        self.assertTrue(front.filtered)
        self.assertTrue(all(x.startswith(b"c") for x in vad.heard))
        self.assertEqual(len(vad.heard), sf.WARM_FRAMES + 1)

    def test_a_quiet_room_or_an_unknown_floor_hears_the_raw_sound(self):
        for floor in (sf.NOISY_FLOOR_DBFS - 0.1, None):
            front, vad = sf.SpeechFront(FakeSuppressor()), FakeVad()
            fed(front, 20)
            front.open(floor)
            front.start(vad, same)
            self.assertFalse(front.filtered)
            self.assertFalse(any(x.startswith(b"c") for x in vad.heard))

    def test_the_next_conversation_decides_again(self):
        front = sf.SpeechFront(FakeSuppressor())
        front.open(-30.0)
        front.open(-60.0)
        self.assertFalse(front.filtered)

    def test_without_the_detector_that_uses_it_nothing_is_filtered(self):
        front = sf.SpeechFront(FakeSuppressor())
        front.feed(frame(1)), front.open(-30.0)
        self.assertTrue(front.filtered)
        front.use(None)
        self.assertFalse(front.filtered)
        front.feed(frame(2)), front.open(-30.0)
        self.assertFalse(front.filtered)

    def test_a_filter_that_breaks_leaves_the_raw_sound(self):
        lines = []
        front, vad = sf.SpeechFront(FakeSuppressor(fail_at=15), lines.append), FakeVad()
        fed(front, 10)
        front.open(-30.0)
        front.start(vad, same)
        fed(front, 10, first=10)
        front.probability(vad, same)
        self.assertEqual(vad.heard[-1], frame(19))
        self.assertEqual(lines, [{"noise_filter": "failed", "error": "RuntimeError"}])
        front.open(-30.0)
        self.assertFalse(front.filtered)


class TestSuppressor(unittest.TestCase):
    def test_eighty_ms_go_in_steps_of_ten(self):
        sizes = []

        class Processor:
            def Process10ms(self, pcm):
                sizes.append(len(pcm))
                return types.SimpleNamespace(audio=pcm)
        pcm = bytes(range(256)) * 10
        self.assertEqual(sf.WebrtcSuppressor(Processor()).clean(pcm), pcm)
        self.assertEqual(sizes, [320] * 8)

    def test_no_library_no_filter_and_one_line(self):
        def missing():
            raise ImportError("no module")
        lines = []
        self.assertIsNone(sf.create_suppressor(lines.append, missing))
        self.assertEqual(lines, [{"noise_filter": "unavailable", "error": "ImportError"}])

    def test_the_line_of_a_filter_that_loaded(self):
        lines = []
        self.assertIsNotNone(sf.create_suppressor(lines.append, FakeSuppressor))
        self.assertEqual(lines, [{"noise_filter": "webrtc", "level": sf.SUPPRESSION_LEVEL}])


if __name__ == "__main__":
    unittest.main()
