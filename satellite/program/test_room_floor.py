"""Quiet room (spec 2026-12-08 §6). Standard library only, so nothing here is skipped on HAOS.
cd satellite/program && python3 -m unittest -v test_room_floor"""
import array
import math
import random
import unittest

from room_floor import RoomFloor, amplify, is_quiet


def chunk(amplitude, samples=1280):
    return array.array("h", [amplitude] * samples).tobytes()


class TestRoomFloor(unittest.TestCase):
    def test_no_floor_under_eight_seconds_of_history(self):
        room = RoomFloor()
        self.assertIsNone(room.floor_dbfs())
        for _ in range(99):
            room.feed(chunk(100))
        self.assertIsNone(room.floor_dbfs())
        room.feed(chunk(100))
        self.assertAlmostEqual(room.floor_dbfs(), -50.3, delta=0.5)

    def test_floor_is_the_20th_percentile(self):
        room = RoomFloor()
        for amplitude in [10000] * 79 + [10] * 21:
            room.feed(chunk(amplitude))
        self.assertAlmostEqual(room.floor_dbfs(), -70.3, delta=0.5)
        room = RoomFloor()
        for amplitude in [10000] * 81 + [10] * 19:
            room.feed(chunk(amplitude))
        self.assertAlmostEqual(room.floor_dbfs(), -10.3, delta=0.5)

    def test_window_drops_chunks_older_than_375(self):
        room = RoomFloor()
        for _ in range(375):
            room.feed(chunk(100))
        for _ in range(300):  # 75 quiet chunks are left: exactly 20% of the window
            room.feed(chunk(10000))
        self.assertAlmostEqual(room.floor_dbfs(), -10.3, delta=0.5)
        room = RoomFloor()
        for _ in range(375):
            room.feed(chunk(100))
        for _ in range(299):
            room.feed(chunk(10000))
        self.assertAlmostEqual(room.floor_dbfs(), -50.3, delta=0.5)

    def test_digital_silence_is_ignored(self):
        room = RoomFloor()
        for _ in range(500):
            room.feed(chunk(0))
        self.assertIsNone(room.floor_dbfs())
        for _ in range(100):
            room.feed(chunk(100))
            room.feed(chunk(0))
        self.assertAlmostEqual(room.floor_dbfs(), -50.3, delta=0.5)

    def test_a_mute_takes_its_time_in_the_window(self):
        room = RoomFloor()
        for _ in range(400):
            room.feed(chunk(33))  # -60 dBFS
        for _ in range(375):
            room.feed(chunk(0))  # muted for 30 s
        self.assertIsNone(room.floor_dbfs())
        for _ in range(100):
            room.feed(chunk(207))  # the TV that started during the mute
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)

    def test_the_floor_is_a_plain_float(self):
        room = RoomFloor(minimum=1)
        room.feed(chunk(100))
        self.assertIs(type(room.floor_dbfs()), float)


TV = chunk(207)      # -44 dBFS: the TV room on channel 1
TV_FIXED = chunk(65)  # -54 dBFS: the same room while channel 1 is on the fixed beam


def feed(room, pcm, n, locked=False):
    for _ in range(n):
        room.feed(pcm, locked=locked)


class TestRoomFloorUnderALock(unittest.TestCase):
    """A locked beam lowers channel 1 by about 10 dB: the floor must not take that for a quiet room."""

    def _tv_room(self):
        room = RoomFloor()
        feed(room, TV, 400)
        return room

    def test_a_tv_room_never_looks_quiet_during_the_lock_and_30_s_after(self):
        room = self._tv_room()
        for pcm, locked, n in ((TV_FIXED, True, 750), (TV, False, 375)):
            for _ in range(n):
                room.feed(pcm, locked=locked)
                self.assertGreaterEqual(room.floor_dbfs(), -44.5)

    def test_after_the_hold_it_is_the_real_floor_again(self):
        room = self._tv_room()
        feed(room, TV_FIXED, 100, locked=True)
        feed(room, chunk(33), 374)  # -60 dBFS: the TV went off
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)
        feed(room, chunk(33), 1)
        self.assertAlmostEqual(room.floor_dbfs(), -59.9, delta=0.5)

    def test_chunks_of_digital_silence_do_not_end_the_hold(self):
        room = self._tv_room()
        feed(room, TV_FIXED, 400, locked=True)
        feed(room, chunk(0), 1000)
        self.assertIsNone(room.floor_dbfs())  # nothing heard in the window: not quiet
        feed(room, chunk(33), 100)  # the hold has not run: the floor before the lock still counts
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)

    def test_a_tv_that_starts_during_the_lock_raises_the_floor(self):
        room = RoomFloor()
        feed(room, chunk(33), 400)  # -60 dBFS
        feed(room, chunk(328), 375, locked=True)  # -40 dBFS
        self.assertAlmostEqual(room.floor_dbfs(), -40.0, delta=0.5)

    def test_a_lock_with_no_floor_before_it_gives_none_until_the_hold_ends(self):
        room = RoomFloor()
        feed(room, TV, 50)
        for pcm, locked, n in ((TV_FIXED, True, 200), (TV, False, 374)):
            for _ in range(n):
                room.feed(pcm, locked=locked)
                self.assertIsNone(room.floor_dbfs())
        feed(room, TV, 1)
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)

    def test_a_second_lock_in_the_hold_keeps_the_first_floor(self):
        room = self._tv_room()
        feed(room, TV_FIXED, 375, locked=True)
        feed(room, TV_FIXED, 50)
        feed(room, TV_FIXED, 375, locked=True)
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)

    def test_a_second_lock_reads_the_floor_of_the_time_without_a_lock(self):
        room = RoomFloor()
        feed(room, chunk(33), 500)  # -60 dBFS
        feed(room, TV, 125)  # the TV starts, not yet in the floor
        feed(room, TV_FIXED, 150, locked=True)
        feed(room, TV, 262)
        feed(room, TV_FIXED, 125, locked=True)
        self.assertAlmostEqual(room.floor_dbfs(), -44.0, delta=0.5)

    def test_with_no_lock_the_values_are_the_plain_20th_percentile(self):
        rnd = random.Random(1)
        plain, flagged, levels = RoomFloor(), RoomFloor(), []
        for _ in range(1500):
            amplitude = rnd.choice((0, rnd.randint(1, 30000)))
            plain.feed(chunk(amplitude, 16))
            flagged.feed(chunk(amplitude, 16), locked=False)
            levels.append(10 * math.log10(amplitude ** 2 / 32768.0 ** 2) if amplitude else None)
            last = sorted(v for v in levels[-375:] if v is not None)
            expected = last[len(last) // 5] if len(last) >= 100 else None
            self.assertEqual(plain.floor_dbfs(), flagged.floor_dbfs())
            if expected is None:
                self.assertIsNone(plain.floor_dbfs())
            else:
                self.assertAlmostEqual(plain.floor_dbfs(), expected, places=9)


class TestIsQuiet(unittest.TestCase):
    def test_quiet_means_below_the_threshold(self):
        self.assertTrue(is_quiet(-55, -50))
        self.assertFalse(is_quiet(-48, -50))
        self.assertFalse(is_quiet(-50, -50))

    def test_no_history_is_not_quiet(self):
        self.assertFalse(is_quiet(None, -50))

    def test_no_threshold_turns_the_rule_off(self):
        self.assertTrue(is_quiet(-20, None))
        self.assertTrue(is_quiet(None, None))


class TestAmplify(unittest.TestCase):
    def test_gain_with_clipping(self):
        out = array.array("h", amplify(array.array("h", [1000, 30000]).tobytes(), 12))
        self.assertEqual(list(out), [3981, 32767])
        out = array.array("h", amplify(array.array("h", [-1000, -30000]).tobytes(), 12))
        self.assertEqual(list(out), [-3981, -32768])


if __name__ == "__main__":
    unittest.main()
