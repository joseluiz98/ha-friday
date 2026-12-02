"""Corte só da cauda no melspectrograma do openWakeWord (spec 2026-12-01-satellite-capture-realtime, Task 1).
cd satellite/program && python3 -m unittest -q test_oww_patch"""
import collections
import importlib.util
import random
import sys
import unittest
from unittest import mock

import oww_patch

HAS_NUMPY = importlib.util.find_spec("numpy") is not None
if HAS_NUMPY:
    import numpy as np


def classe_upstream():
    """Cópia do corpo de openwakeword 0.6.0 (AudioFeatures._streaming_melspectrogram, utils.py:385-404)."""

    class AudioFeaturesFalso:
        def __init__(self, buf):
            self.raw_data_buffer = collections.deque(buf, maxlen=160000)
            self.melspectrogram_buffer = np.ones((76, 32)) if HAS_NUMPY else None
            self.melspectrogram_max_len = 10 * 97
            self.chamadas = []

        def _get_melspectrogram(self, x):
            self.chamadas.append(list(x))
            return np.full((8, 32), float(sum(x)))

        def _streaming_melspectrogram(self, n_samples):
            if len(self.raw_data_buffer) < 400:
                raise ValueError("The number of input frames must be at least 400 samples @ 16khz (25 ms)!")

            self.melspectrogram_buffer = np.vstack(
                (self.melspectrogram_buffer, self._get_melspectrogram(list(self.raw_data_buffer)[-n_samples-160*3:]))
            )

            if self.melspectrogram_buffer.shape[0] > self.melspectrogram_max_len:
                self.melspectrogram_buffer = self.melspectrogram_buffer[-self.melspectrogram_max_len:, :]

    return AudioFeaturesFalso


class TestTail(unittest.TestCase):
    def test_tail_igual_ao_corte_da_lista(self):
        rnd = random.Random(7)
        for k in (1, 480, 1280 + 480):
            for tamanho in (0, 5, k, k + 1, 160000):
                buf = collections.deque((rnd.randint(-32768, 32767) for _ in range(tamanho)), maxlen=160000)
                with self.subTest(k=k, tamanho=tamanho):
                    self.assertEqual(oww_patch.tail(buf, k), list(buf)[-k:])

    def test_tail_devolve_lista(self):
        self.assertIsInstance(oww_patch.tail(collections.deque([1, 2, 3]), 2), list)


class TestAplicar(unittest.TestCase):
    @unittest.skipUnless(HAS_NUMPY, "sem numpy (o Pi e a VM têm)")
    def test_aplicar_troca_o_metodo_na_versao_certa(self):
        buf = [((i * 37) % 2001) - 1000 for i in range(20000)]
        C = classe_upstream()
        original = C(buf)
        original._streaming_melspectrogram(1280)

        self.assertTrue(oww_patch.aplicar(C, "0.6.0", avisar=lambda t: self.fail(t)))
        patched = C(buf)
        patched._streaming_melspectrogram(1280)

        np.testing.assert_array_equal(patched.melspectrogram_buffer, original.melspectrogram_buffer)
        self.assertEqual(patched.chamadas, original.chamadas)
        self.assertEqual(patched.chamadas[0], buf[-1280 - 480:])

    @unittest.skipUnless(HAS_NUMPY, "sem numpy (o Pi e a VM têm)")
    def test_aplicar_corta_buffer_maximo_igual_ao_original(self):
        buf = [i % 301 for i in range(3000)]
        C = classe_upstream()
        oww_patch.aplicar(C, "0.6.0", avisar=lambda t: self.fail(t))
        c = C(buf)
        c.melspectrogram_buffer = np.ones((c.melspectrogram_max_len, 32))
        c._streaming_melspectrogram(1280)
        self.assertEqual(c.melspectrogram_buffer.shape[0], c.melspectrogram_max_len)

    @unittest.skipUnless(HAS_NUMPY, "sem numpy (o Pi e a VM têm)")
    def test_buffer_menor_que_a_janela_igual_ao_original(self):
        # n_samples + 480 (1760) > len(buf) (1000): a cauda é a deque inteira, como list(buf)[-1760:]
        buf = [((i * 91) % 4001) - 2000 for i in range(1000)]
        C = classe_upstream()
        original = C(buf)
        original._streaming_melspectrogram(1280)
        oww_patch.aplicar(C, "0.6.0", avisar=lambda t: self.fail(t))
        patched = C(buf)
        patched._streaming_melspectrogram(1280)
        np.testing.assert_array_equal(patched.melspectrogram_buffer, original.melspectrogram_buffer)
        self.assertEqual(patched.chamadas[0], list(buf)[-1280 - 480:])
        self.assertEqual(len(patched.chamadas[0]), 1000)

    def test_streaming_levanta_com_menos_de_400_amostras(self):
        C = classe_upstream()
        oww_patch.aplicar(C, "0.6.0", avisar=lambda t: self.fail(t))
        c = C([1] * 399)
        with self.assertRaises(ValueError):
            c._streaming_melspectrogram(1280)

    def test_aplicar_ignora_outra_versao(self):
        C = classe_upstream()
        antes = C._streaming_melspectrogram
        avisos = []
        self.assertFalse(oww_patch.aplicar(C, "0.6.1", avisar=avisos.append))
        self.assertIs(C._streaming_melspectrogram, antes)
        self.assertEqual(len(avisos), 1)

    def test_aplicar_nao_levanta_sem_a_biblioteca(self):
        # sys.modules[...] = None faz o import falhar mesmo se openwakeword estiver instalado (Pi, VM)
        avisos = []
        with mock.patch.dict(sys.modules, {"openwakeword": None, "openwakeword.utils": None}):
            self.assertFalse(oww_patch.aplicar(None, "0.6.0", avisar=avisos.append))
        self.assertEqual(len(avisos), 1)

    def test_aplicar_nao_levanta_sem_versao_instalada(self):
        avisos = []
        self.assertFalse(oww_patch.aplicar(classe_upstream(), "0.0.0-nao", avisar=avisos.append))
        self.assertEqual(len(avisos), 1)


if __name__ == "__main__":
    unittest.main()
