"""Ganho e nível do PCM (python3 -m unittest -q test_pcm_math). Os testes com numpy são pulados onde ele não existe (o
host de teste não tem; o Pi tem). Rode-os no Pi com `python3 -m unittest -q test_pcm_math`."""
import array
import random
import unittest

import pcm_math
from pcm_math import HAS_NUMPY, gain, mean_square


def _pcm(valores):
    return array.array("h", valores).tobytes()


class TestGanho(unittest.TestCase):
    def test_gain_limits(self):
        pcm = _pcm([-32768, -20000, -1, 0, 1, 20000, 32767])
        self.assertEqual(array.array("h", gain(pcm, 11.0)).tolist(), [-32768, -32768, -3, 0, 3, 32767, 32767])

    def test_gain_of_zero_db_is_the_same_audio(self):
        pcm = _pcm([-32768, -5, 0, 7, 32767])
        self.assertEqual(gain(pcm, 0.0), pcm)

    def test_gain_accepts_bytearray_and_memoryview(self):
        pcm = _pcm([1000, -1000, 300])
        esperado = gain(pcm, 6.0)
        self.assertEqual(gain(bytearray(pcm), 6.0), esperado)
        self.assertEqual(gain(memoryview(pcm), 6.0), esperado)

    def test_gain_of_empty_input(self):
        self.assertEqual(gain(b"", 6.0), b"")


class TestNivel(unittest.TestCase):
    def test_mean_square(self):
        self.assertEqual(mean_square(_pcm([3, 4])), 12.5)

    def test_mean_square_of_empty_input(self):
        self.assertEqual(mean_square(b""), 0.0)

    def test_mean_square_accepts_memoryview(self):
        self.assertEqual(mean_square(memoryview(_pcm([3, 4]))), 12.5)


@unittest.skipUnless(HAS_NUMPY, "needs numpy (the Pi has it)")
class TestVersaoNumpy(unittest.TestCase):
    def test_both_versions_are_equal(self):
        rng = random.Random(26)
        for _ in range(200):
            pcm = _pcm([rng.randint(-32768, 32767) for _ in range(1280)])
            for db in (-6.0, 3.5, 11.0):
                self.assertEqual(pcm_math._gain_numpy(pcm, db), pcm_math._gain_python(pcm, db), db)
            self.assertEqual(pcm_math._mean_square_numpy(pcm), pcm_math._mean_square_python(pcm))

    def test_empty_input(self):
        self.assertEqual(pcm_math._gain_numpy(b"", 6.0), b"")
        self.assertEqual(pcm_math._mean_square_numpy(b""), 0.0)


if __name__ == "__main__":
    unittest.main()
