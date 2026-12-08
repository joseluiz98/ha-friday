"""Quiet room (spec 2026-12-08 §6). Standard library only, so nothing here is skipped on HAOS.
cd satellite/program && python3 -m unittest -v test_room_floor"""
import array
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

    def test_the_floor_is_a_plain_float(self):
        room = RoomFloor(minimum=1)
        room.feed(chunk(100))
        self.assertIs(type(room.floor_dbfs()), float)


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
