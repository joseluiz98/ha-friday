"""cd satellite/program && python3 -m unittest test_feature_engine -v"""
import types
import unittest
from unittest import mock

import feature_engine as fe


class Arr:
    """Stands in for a numpy array: a shape and one number. squeeze() drops the 1-dimensions."""
    def __init__(self, shape, valor=0.0):
        self.shape, self.valor = tuple(shape), valor

    def squeeze(self):
        return Arr([d for d in self.shape if d != 1], self.valor)


class Original:
    """The onnx function of openWakeWord: records the shapes it gets and answers one number. The mel function
    answers a list with one array, as openWakeWord 0.6.0 does (`run(None, ...)`); the embedding answers an array."""
    def __init__(self, valor, lista=False):
        self.valor, self.chamadas, self.lista = valor, [], lista

    def __call__(self, x):
        self.chamadas.append(x.shape)
        saida = Arr((1,), self.valor)
        return [saida] if self.lista else saida


class Runner:
    """A LiteRT runner: the same number as the original, or a delta; raises on the call `falha_na`."""
    def __init__(self, valor, falha_na=None):
        self.valor, self.falha_na, self.chamadas = valor, falha_na, []

    def __call__(self, x):
        self.chamadas.append(x.shape)
        if len(self.chamadas) == self.falha_na:
            raise RuntimeError("runner quebrou")
        return Arr(x.shape, self.valor)


class Preprocessor:
    def __init__(self, valor):
        self.melspec_model_predict = Original(valor, lista=True)
        self.embedding_model_predict = Original(valor)


class Modelo:
    def __init__(self, valor=0.5):
        self.preprocessor = Preprocessor(valor)


def carregador(delta=0.0, falha=None):
    """load(nome, shape) de teste: cada runner responde o valor do original mais `delta`."""
    runners = {}

    def load(nome, shape):
        runners[nome] = Runner(0.5 + delta, (falha or {}).get(nome))
        return runners[nome]
    return load, runners


def diferenca_falsa(a, b):
    """Reads what openWakeWord reads (the first item of a list), as the real _difference does with numpy."""
    a, b = (a[0] if isinstance(a, list) else a), (b[0] if isinstance(b, list) else b)
    return abs(a.valor - b.valor)


def erro_ao_carregar(nome, shape):
    raise ImportError("ai_edge_litert")


class Base(unittest.TestCase):
    def setUp(self):
        for alvo, novo in (("_fixed_inputs", lambda: (Arr(fe.MEL_SHAPE), Arr(fe.EMBEDDING_SHAPE))),
                           ("_difference", diferenca_falsa)):
            p = mock.patch.object(fe, alvo, side_effect=novo)
            p.start()
            self.addCleanup(p.stop)
        self.avisos = []

    def warn(self, texto):
        self.avisos.append(texto)


class TestAttach(Base):
    def test_a_model_without_preprocessor_stays_onnx(self):
        self.assertEqual(fe.attach(object(), self.warn, load=erro_ao_carregar), "onnx")
        self.assertEqual(self.avisos, [])

    def test_a_preprocessor_without_the_functions_stays_onnx(self):
        m = types.SimpleNamespace(preprocessor=object())  # a later openWakeWord without these two functions
        self.assertEqual(fe.attach(m, self.warn, load=erro_ao_carregar), "onnx")
        self.assertEqual(len(self.avisos), 1)

    def test_missing_library_stays_onnx(self):
        m = Modelo()
        originais = (m.preprocessor.melspec_model_predict, m.preprocessor.embedding_model_predict)
        self.assertEqual(fe.attach(m, self.warn, load=erro_ao_carregar), "onnx")
        self.assertIs(m.preprocessor.melspec_model_predict, originais[0])
        self.assertIs(m.preprocessor.embedding_model_predict, originais[1])
        self.assertEqual(len(self.avisos), 1)

    def test_different_numbers_stay_onnx(self):
        m = Modelo()
        original = m.preprocessor.melspec_model_predict
        load, _ = carregador(delta=0.01)
        self.assertEqual(fe.attach(m, self.warn, load=load), "onnx")
        self.assertIs(m.preprocessor.melspec_model_predict, original)
        self.assertEqual(len(self.avisos), 1)
        self.assertIn("difference", self.avisos[0])

    def test_nan_counts_as_different(self):
        m = Modelo()
        load, _ = carregador(delta=float("nan"))
        self.assertEqual(fe.attach(m, self.warn, load=load), "onnx")
        self.assertEqual(len(self.avisos), 1)

    def test_equal_numbers_use_litert(self):
        m = Modelo()
        load, runners = carregador()
        self.assertEqual(fe.attach(m, self.warn, load=load), "litert")
        self.assertEqual(self.avisos, [])
        self.assertIn(fe.MEL_SHAPE, runners["melspectrogram.tflite"].chamadas)
        self.assertIn(fe.EMBEDDING_SHAPE, runners["embedding_model.tflite"].chamadas)

    def test_streaming_shapes_go_to_litert(self):
        m = Modelo()
        antigo_mel, antigo_emb = m.preprocessor.melspec_model_predict, m.preprocessor.embedding_model_predict
        load, runners = carregador()
        fe.attach(m, self.warn, load=load)
        saida = m.preprocessor.embedding_model_predict(Arr(fe.EMBEDDING_SHAPE))
        self.assertEqual(saida.shape, (76, 32))  # squeezed, as openWakeWord does
        m.preprocessor.melspec_model_predict(Arr(fe.MEL_SHAPE))
        self.assertEqual(runners["melspectrogram.tflite"].chamadas.count(fe.MEL_SHAPE), 2)  # check + the call
        self.assertEqual(antigo_mel.chamadas, [fe.MEL_SHAPE])  # only the check used the onnx function
        self.assertEqual(antigo_emb.chamadas, [fe.EMBEDDING_SHAPE])

    def test_mel_routed_function_keeps_the_list_of_onnx(self):
        m = Modelo()
        load, runners = carregador()
        fe.attach(m, self.warn, load=load)
        saida = m.preprocessor.melspec_model_predict(Arr(fe.MEL_SHAPE))
        self.assertIsInstance(saida, list)
        self.assertEqual(saida[0].shape, fe.MEL_SHAPE)  # the item is the runner's output
        self.assertEqual(saida[0].valor, 0.5)

    def test_other_shapes_use_onnx(self):
        m = Modelo()
        antigo_mel, antigo_emb = m.preprocessor.melspec_model_predict, m.preprocessor.embedding_model_predict
        load, runners = carregador()
        fe.attach(m, self.warn, load=load)
        m.preprocessor.melspec_model_predict(Arr((1, 64000)))
        m.preprocessor.embedding_model_predict(Arr((41, 76, 32, 1)))
        self.assertEqual(antigo_mel.chamadas, [fe.MEL_SHAPE, (1, 64000)])
        self.assertEqual(antigo_emb.chamadas, [fe.EMBEDDING_SHAPE, (41, 76, 32, 1)])
        self.assertNotIn((1, 64000), runners["melspectrogram.tflite"].chamadas)
        self.assertNotIn((41, 76, 32, 1), runners["embedding_model.tflite"].chamadas)

    def test_failure_in_use_goes_back_for_good(self):
        m = Modelo()
        originais = (m.preprocessor.melspec_model_predict, m.preprocessor.embedding_model_predict)
        load, runners = carregador(falha={"melspectrogram.tflite": 3})  # call 1 is the check, 2 a good call
        fe.attach(m, self.warn, load=load)
        m.preprocessor.melspec_model_predict(Arr(fe.MEL_SHAPE))
        resultado = m.preprocessor.melspec_model_predict(Arr(fe.MEL_SHAPE))  # the 3rd call raises
        self.assertIsInstance(resultado, list)
        self.assertEqual(resultado[0].valor, 0.5)  # the original answer, for this call
        self.assertEqual(len(originais[0].chamadas), 2)  # the check, and the call that failed
        self.assertIs(m.preprocessor.melspec_model_predict, originais[0])
        self.assertIs(m.preprocessor.embedding_model_predict, originais[1])
        m.preprocessor.melspec_model_predict(Arr(fe.MEL_SHAPE))
        self.assertEqual(len(runners["melspectrogram.tflite"].chamadas), 3)  # never called again
        self.assertEqual(len(self.avisos), 1)
        self.assertIn("RuntimeError", self.avisos[0])


try:
    import numpy  # noqa: F401
    TEM_NUMPY = True
except ImportError:
    TEM_NUMPY = False


@unittest.skipUnless(TEM_NUMPY, "needs numpy (the Pi and the image have it)")
class TestNumeros(unittest.TestCase):
    """The real _fixed_inputs and _difference."""
    def test_fixed_inputs_have_the_streaming_shapes(self):
        mel, emb = fe._fixed_inputs()
        self.assertEqual(mel.shape, fe.MEL_SHAPE)
        self.assertEqual(emb.shape, fe.EMBEDDING_SHAPE)
        self.assertEqual(str(mel.dtype), "float32")
        self.assertEqual(str(emb.dtype), "float32")

    def test_extra_axes_of_size_1_do_not_count(self):
        import numpy as np
        self.assertEqual(fe._difference(np.zeros((1, 1, 8, 32)), np.zeros((1, 8, 32))), 0.0)

    def test_first_item_of_a_list_is_compared(self):
        import numpy as np
        self.assertEqual(fe._difference([np.zeros((1, 1, 4))], np.ones((1, 4))), 1.0)

    def test_difference_is_the_largest_absolute_gap(self):
        import numpy as np
        self.assertEqual(fe._difference(np.zeros(3), np.array([0.0, 0.5, -0.25])), 0.5)

    def test_different_shapes_are_infinitely_different(self):
        import numpy as np
        self.assertEqual(fe._difference(np.zeros((1, 2)), np.zeros(3)), float("inf"))


if __name__ == "__main__":
    unittest.main()
