"""openWakeWord patches: tail-only melspectrogram cut (spec 2026-12-01-satellite-capture-realtime, Task 1) and a
reset that computes its starting features only once (v0.4.15).
cd satellite/program && python3 -m unittest -q test_oww_patch"""
import collections
import importlib.util
import random
import sys
import types
import unittest
from unittest import mock

import oww_patch
import pcm_math  # noqa: F401 - the real module, bound before setUp puts a fake numpy in sys.modules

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

        def reset(self):
            self.raw_data_buffer.clear()

        def _get_melspectrogram(self, x):
            self.chamadas.append(list(x))
            return np.full((8, 32), float(sum(x)))

        def _get_embeddings(self, x, window_size=76, step_size=8, **kwargs):  # upstream: um lote só
            spec = self._get_melspectrogram(x, **kwargs)
            windows = [spec[i:i + window_size] for i in range(0, spec.shape[0], step_size)
                       if len(spec[i:i + window_size]) == window_size]
            batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
            return self.embedding_model_predict(batch)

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


def fake_numpy():
    """Just what the replaced reset uses, so these tests run without numpy."""
    return types.SimpleNamespace(
        ones=lambda shape: ("ones", shape),
        empty=lambda n: ("empty", n),
        int16="int16",
        random=types.SimpleNamespace(
            randint=lambda low, high, size: types.SimpleNamespace(astype=lambda dtype: (low, high, size, dtype))),
    )


def features_class():
    """Shape of openwakeword 0.6.0 AudioFeatures `__init__`/`reset` (utils.py:162-178); lists stand for arrays."""

    class FakeAudioFeatures:
        def __init__(self, sr=16000):
            self.embedding_inputs = []
            self.inits = getattr(self, "inits", 0) + 1
            self.raw_data_buffer = collections.deque(maxlen=sr * 10)
            self.melspectrogram_buffer = "initial"
            self.accumulated_samples = 0
            self.raw_data_remainder = "initial"
            self.feature_buffer = self._get_embeddings("init noise")

        def _get_embeddings(self, x):
            self.embedding_inputs.append(x)
            return [len(self.embedding_inputs), 2, 3]

        def reset(self):
            raise AssertionError("upstream reset: recomputes the embeddings every time")

        def _streaming_melspectrogram(self, n_samples):
            pass

    return FakeAudioFeatures


def aplicar_sem_trocar_embeddings(cls, avisar=print):
    """Aplica os patches e devolve o `_get_embeddings` do fake: estes testes contam as chamadas dele. O patch de
    embeddings tem os seus próprios testes (TestEmbeddings)."""
    guardado = cls._get_embeddings
    r = oww_patch.aplicar(cls, "0.6.0", avisar=avisar)
    cls._get_embeddings = guardado
    return r


def locked_class(*names):
    """A class that refuses to have `names` replaced."""

    class Locked(type):
        def __setattr__(cls, name, value):
            if name in names:
                raise TypeError(f"cannot set {name}")
            super().__setattr__(name, value)

    base = features_class()
    return Locked("LockedFeatures", (), {k: v for k, v in vars(base).items() if k not in ("__dict__", "__weakref__")})


class TestReset(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(sys.modules, {"numpy": fake_numpy()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def apply(self, cls):
        self.assertTrue(aplicar_sem_trocar_embeddings(cls, avisar=lambda t: self.fail(t)))
        return cls

    def test_reset_never_recomputes_what_init_computed(self):
        features = self.apply(features_class())()
        for _ in range(3):
            features.reset()
        self.assertEqual(features.embedding_inputs, ["init noise"])
        self.assertEqual(features.feature_buffer, [1, 2, 3])

    def test_reset_leaves_the_other_buffers_as_upstream(self):
        features = self.apply(features_class())()
        buffer = features.raw_data_buffer
        buffer.extend([1, 2, 3])
        features.melspectrogram_buffer = features.raw_data_remainder = "used"
        features.accumulated_samples = 640
        features.reset()
        self.assertIs(features.raw_data_buffer, buffer)
        self.assertEqual(len(buffer), 0)
        self.assertEqual(features.melspectrogram_buffer, ("ones", (76, 32)))
        self.assertEqual(features.accumulated_samples, 0)
        self.assertEqual(features.raw_data_remainder, ("empty", 0))

    def test_saved_features_are_never_mutated_by_streaming(self):
        features = self.apply(features_class())()
        features.feature_buffer.append("streamed before the first reset")
        features.reset()
        first = features.feature_buffer
        self.assertEqual(first, [1, 2, 3])
        first.append("streamed after a reset")
        features.reset()
        self.assertEqual(features.feature_buffer, [1, 2, 3])
        self.assertIsNot(features.feature_buffer, first)

    def test_applying_twice_wraps_init_once(self):
        cls = self.apply(features_class())
        wrapped = cls.__init__
        self.apply(cls)
        self.assertIs(cls.__init__, wrapped)
        features = cls(sr=8000)
        self.assertEqual((features.inits, features.raw_data_buffer.maxlen), (1, 80000))
        features.reset()
        self.assertEqual(features.embedding_inputs, ["init noise"])

    def test_instance_built_before_the_patch_computes_once_on_the_first_reset(self):
        cls = features_class()
        features = cls()
        self.apply(cls)
        features.reset()
        features.reset()
        self.assertEqual(features.embedding_inputs, ["init noise", (-1000, 1000, 64000, "int16")])
        self.assertEqual(features.feature_buffer, [2, 2, 3])

    def test_a_failed_save_does_not_break_the_model_construction(self):
        class NoCopy:
            def copy(self):
                raise MemoryError()

        cls = features_class()
        cls._get_embeddings = lambda self, x: NoCopy()
        self.assertIsInstance(self.apply(cls)().feature_buffer, NoCopy)

    def test_reset_failure_does_not_block_the_melspectrogram_patch(self):
        cls = locked_class("reset")
        original_reset = cls.reset
        warnings = []
        self.assertFalse(aplicar_sem_trocar_embeddings(cls, avisar=warnings.append))
        self.assertIs(cls._streaming_melspectrogram, oww_patch._streaming_melspectrogram_cauda)
        self.assertIs(cls.reset, original_reset)
        self.assertEqual(len(warnings), 1)
        self.assertIn("reset", warnings[0])
        self.assertNotIn("_streaming_melspectrogram", warnings[0])

    def test_melspectrogram_failure_does_not_block_the_reset_patch(self):
        cls = locked_class("_streaming_melspectrogram")
        warnings = []
        self.assertFalse(aplicar_sem_trocar_embeddings(cls, avisar=warnings.append))
        self.assertEqual(len(warnings), 1)
        self.assertIn("_streaming_melspectrogram", warnings[0])
        self.assertNotIn("reset", warnings[0])
        features = cls()
        features.reset()
        self.assertEqual(features.embedding_inputs, ["init noise"])

    def test_init_that_cannot_be_wrapped_still_leaves_a_lazy_reset(self):
        cls = locked_class("__init__")
        warnings = []
        self.assertFalse(aplicar_sem_trocar_embeddings(cls, avisar=warnings.append))
        self.assertEqual(len(warnings), 1)
        self.assertIn("__init__", warnings[0])
        features = cls()
        features.reset()
        features.reset()
        self.assertEqual(len(features.embedding_inputs), 2)  # one from __init__, one from the first reset

    def test_other_version_keeps_the_original_reset_and_init(self):
        cls = features_class()
        before = (cls.__init__, cls.reset)
        self.assertFalse(oww_patch.aplicar(cls, "0.6.1", avisar=lambda t: None))
        self.assertEqual((cls.__init__, cls.reset), before)


def classe_embeddings_upstream():
    """AudioFeatures de openwakeword 0.6.0 com um modelo falso: a saída de cada janela depende só dela, e o squeeze
    é o do upstream (uma janela sai (96,), várias (n, 96))."""
    class Falso:
        def __init__(self):
            self.chamadas = []

        def _get_melspectrogram(self, x, **kwargs):
            return np.arange(400 * 32, dtype=np.float32).reshape(400, 32) / 1000.0  # 4 s = 400 quadros

        def embedding_model_predict(self, batch):
            self.chamadas.append(batch.shape)
            media = batch.reshape(len(batch), -1).mean(axis=1)
            return np.repeat(media[:, None], 96, axis=1).squeeze()

        def _get_embeddings(self, x, window_size=76, step_size=8, **kwargs):
            spec = self._get_melspectrogram(x, **kwargs)
            windows = [spec[i:i + window_size] for i in range(0, spec.shape[0], step_size)
                       if len(spec[i:i + window_size]) == window_size]
            batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
            return self.embedding_model_predict(batch)
    return Falso


@unittest.skipUnless(HAS_NUMPY, "sem numpy (o Pi e a VM têm)")
class TestEmbeddings(unittest.TestCase):
    """Tarefa 3: 41 janelas de 4 s vão ao modelo uma de cada vez (o lote fazia o onnxruntime guardar ~26 MB)."""
    def test_embeddings_one_window_at_a_time(self):
        C = classe_embeddings_upstream()
        dict(oww_patch.PATCHES)["_get_embeddings"](C)  # o patch, como aplicar() o põe na tabela
        c = C()
        c.chamadas.clear()
        resultado = c._get_embeddings(np.zeros(64000, dtype=np.int16))
        self.assertEqual(c.chamadas, [(1, 76, 32, 1)] * 41)
        self.assertEqual(resultado.shape, (41, 96))

    def test_same_result_as_the_batch(self):
        upstream, patched = classe_embeddings_upstream(), classe_embeddings_upstream()
        dict(oww_patch.PATCHES)["_get_embeddings"](patched)
        x = np.zeros(64000, dtype=np.int16)
        np.testing.assert_array_equal(patched()._get_embeddings(x), upstream()._get_embeddings(x))

    def test_one_window_keeps_the_upstream_shape(self):
        C = classe_embeddings_upstream()
        dict(oww_patch.PATCHES)["_get_embeddings"](C)
        c = C()
        c._get_melspectrogram = lambda x, **kw: np.zeros((76, 32), dtype=np.float32)
        self.assertEqual(c._get_embeddings(np.zeros(1280, dtype=np.int16)).shape, (96,))


if __name__ == "__main__":
    unittest.main()
