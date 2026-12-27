"""verifier_math: o verificador da palavra sem scikit-learn (Tarefa 3 do plano 2026-12-26).
Os testes com `numpy` rodam no Pi (ou onde houver numpy e scikit-learn); o resto roda sem eles.
Rodar pelo unittest (`python3 -m unittest test_verifier_math`): a conversão carrega este módulo pelo nome."""
import hashlib
import importlib.util
import math
import os
import tempfile
import unittest
from unittest import mock

import verifier_math as vm

HAS_NUMPY = importlib.util.find_spec("numpy") is not None
HAS_SKLEARN = HAS_NUMPY and importlib.util.find_spec("sklearn") is not None


def flatten_features(x):
    """Igual ao passo do openwakeword: uma lista de arrays, que o scikit-learn converte em float64 (o pickle guarda
    esta função, por isso a conta do pipeline de teste tem de ser a mesma)."""
    return [i.flatten() for i in x]


def _pkl(pasta, nome, conteudo):
    caminho = os.path.join(pasta, nome)
    with open(caminho, "wb") as f:
        f.write(conteudo)
    return caminho


def _ler_falso(caminho):
    """Lê como o `_ler` de verdade, sem numpy: só o conteúdo `bom` vale; o resto é cópia estragada."""
    with open(caminho, "rb") as f:
        if f.read() != b"bom":
            raise ValueError("cópia estragada")
    return vm.LinearVerifier([0.0], [1.0], [0.0], 0.0)


class _Converte:
    """Conversão falsa: grava `bom` no npz e guarda o caminho de cada .pkl convertido."""
    def __init__(self):
        self.pkls = []

    def __call__(self, pkl, npz):
        self.pkls.append(pkl)
        with open(npz, "wb") as f:
            f.write(b"bom")


class TestCaminho(unittest.TestCase):
    def test_caminho_e_o_hash_do_conteudo_na_mesma_pasta(self):
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"abc")
            esperado = hashlib.sha256(b"abc").hexdigest()[:16]
            self.assertEqual(vm.converted_path(p), os.path.join(d, f".verifier-{esperado}.npz"))

    def test_mesmo_conteudo_em_outro_nome_tem_a_mesma_copia(self):
        with tempfile.TemporaryDirectory() as d:
            a = _pkl(d, "tmp.pkl", b"abc")
            b = _pkl(d, "friday_verificador.pkl", b"abc")
            self.assertEqual(vm.converted_path(a), vm.converted_path(b))


class TestLoadControle(unittest.TestCase):
    """O fluxo de `load` sem numpy: a leitura e a conversão são substituídas."""
    def setUp(self):
        patch = mock.patch.object(vm, "_ler", side_effect=_ler_falso)
        patch.start()
        self.addCleanup(patch.stop)

    def test_converts_once(self):
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            conv = _Converte()
            vm.load(p, convert=conv)
            vm.load(p, convert=conv)
            self.assertEqual(conv.pkls, [p])

    def test_a_new_pkl_converts_again(self):
        """Mesmo mtime, outro conteúdo: a cópia nova tem outro nome, então converte de novo."""
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            conv = _Converte()
            vm.load(p, convert=conv)
            antes = os.stat(p).st_mtime_ns
            _pkl(d, "friday_verificador.pkl", b"v2")
            os.utime(p, ns=(antes, antes))
            vm.load(p, convert=conv)
            self.assertEqual(len(conv.pkls), 2)

    def test_load_removes_copies_with_no_pkl(self):
        """Um aprendizado não aprovado deixa cópia sem .pkl: o load a apaga."""
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            orfa = os.path.join(d, ".verifier-0123456789abcdef.npz")
            _pkl(d, os.path.basename(orfa), b"bom")
            vm.load(p, convert=_Converte())
            self.assertFalse(os.path.exists(orfa))
            self.assertTrue(os.path.exists(vm.converted_path(p)))

    def test_hidden_pkl_keeps_its_copy(self):
        """Um .verificador-<palavra>-*.pkl de aprendizado em andamento é um .pkl como outro qualquer."""
        with tempfile.TemporaryDirectory() as d:
            oculto = _pkl(d, ".verificador-friday-x.pkl", b"em andamento")
            copia = vm.converted_path(oculto)
            _pkl(d, os.path.basename(copia), b"bom")
            vm.load(_pkl(d, "sexta_feira_verificador.pkl", b"outro"), convert=_Converte())
            self.assertTrue(os.path.exists(copia))

    def test_a_damaged_npz_converts_again(self):
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            _pkl(d, os.path.basename(vm.converted_path(p)), b"quebrado")
            conv = _Converte()
            vm.load(p, convert=conv)
            self.assertEqual(conv.pkls, [p])

    def test_cleanup_error_never_fails_the_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            with mock.patch.object(vm.os, "listdir", side_effect=OSError("disco")):
                v = vm.load(p, convert=_Converte())  # a cópia já existe depois do primeiro passo; a limpeza falha
            self.assertIsInstance(v, vm.LinearVerifier)

    def test_a_copy_that_still_fails_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"v1")
            with self.assertRaises(ValueError):
                vm.load(p, convert=lambda pkl, npz: _pkl(d, os.path.basename(npz), b"quebrado"))


class TestConverte(unittest.TestCase):
    def test_comando_com_nice_e_o_mesmo_python(self):
        with mock.patch.object(vm.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stderr="")
            vm.convert("/a.pkl", "/b.npz")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:3], ["nice", "-n", "10"])
        self.assertEqual(cmd[3], vm.sys.executable)
        self.assertEqual(cmd[4], os.path.abspath(vm.__file__))  # o próprio arquivo, sem o scikit-learn do programa
        self.assertEqual(cmd[5:], ["convert", "/a.pkl", "/b.npz"])
        self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def test_falha_levanta_com_a_ultima_linha_do_erro(self):
        with mock.patch.object(vm.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=1, stderr="Traceback\nFile x\nValueError: pipeline com outro passo\n")
            with self.assertRaises(RuntimeError) as ctx:
                vm.convert("/a.pkl", "/b.npz")
        self.assertIn("pipeline com outro passo", str(ctx.exception))


class TestMainConvert(unittest.TestCase):
    """O `convert` é filho da voz (herda -500): ele põe a própria prioridade de memória antes de converter."""
    def test_convert_yields_memory_before_saving(self):
        ordem = []
        with tempfile.TemporaryDirectory() as d:
            pkl = os.path.join(d, "a.pkl")
            with open(pkl, "wb") as f:
                import pickle
                pickle.dump(("x",), f)
            with mock.patch.object(vm.process_priority, "yield_memory", side_effect=lambda *a: ordem.append("yield")), \
                    mock.patch.object(vm, "save", side_effect=lambda m, out: ordem.append("save")):
                vm.main(["verifier_math.py", "convert", pkl, os.path.join(d, "b.npz")])
        self.assertEqual(ordem, ["yield", "save"])


class TestLinearVerifierSemNumpy(unittest.TestCase):
    def test_guarda_os_valores(self):
        v = vm.LinearVerifier([1, 2], [2, 4], [0.5, -1], 0.25)
        self.assertEqual(v.classes_, [0, 1])
        self.assertEqual(v.intercept, 0.25)


@unittest.skipUnless(HAS_NUMPY, "sem numpy (o Pi tem)")
class TestNumeros(unittest.TestCase):
    def test_probability(self):
        v = vm.LinearVerifier([1, 2], [2, 4], [0.5, -1], 0.25)
        p = v.predict_proba([[[3, 10]]])
        esperado = 1 / (1 + math.exp(1.25))
        self.assertAlmostEqual(float(p[0][1]), esperado, delta=1e-9)
        self.assertAlmostEqual(float(p[0][0]), 1 - esperado, delta=1e-9)

    def test_huge_scores_do_not_warn(self):
        import warnings
        v = vm.LinearVerifier([0], [1], [1000.0], 0.0)
        with warnings.catch_warnings(record=True) as avisos:
            warnings.simplefilter("always")
            p = v.predict_proba([[[1e6] * 1]])
        self.assertEqual(avisos, [])
        self.assertTrue(0.0 <= float(p[0][1]) <= 1.0)

    def test_npz_with_nan_is_refused(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "x.npz")
            np.savez(caminho, mean=np.zeros(3), scale=np.ones(3), coef=np.array([np.nan, 0, 0]),
                     intercept=np.zeros(1))
            with self.assertRaises(ValueError):
                vm._ler(caminho)

    def test_save_refuses_another_step(self):
        # `save` confere pelo nome da classe, então objetos com o mesmo nome bastam (não precisa do scikit-learn)
        pipe = _pipeline_falso(scaler="MinMaxScaler")
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                vm.save(pipe, os.path.join(d, "x.npz"))

    def test_save_writes_what_the_probability_needs(self):
        pipe = _pipeline_falso()
        with tempfile.TemporaryDirectory() as d:
            npz = os.path.join(d, ".verifier-0123456789abcdef.npz")
            vm.save(pipe, npz)
            self.assertEqual(sorted(os.listdir(d)), [os.path.basename(npz)])  # sem temporário sobrando
            p = vm._ler(npz).predict_proba([[[3, 10]]])
            self.assertAlmostEqual(float(p[0][1]), 1 / (1 + math.exp(1.25)), delta=1e-9)
            self.assertEqual(oct(os.stat(npz).st_mode & 0o777), "0o600")


def _passo(nome, **atributos):
    return type(nome, (), atributos)()


def _pipeline_falso(scaler="StandardScaler"):
    """Pipeline com os nomes de classe do treino: flatten, escalador e regressão com mean [1, 2], scale [2, 4]."""
    class Pipeline:
        def __init__(self, steps):
            self.steps = steps
    flatten = _passo("FunctionTransformer", func=flatten_features)
    esc = _passo(scaler, mean_=[1.0, 2.0], scale_=[2.0, 4.0])
    lr = _passo("LogisticRegression", coef_=[[0.5, -1.0]], intercept_=[0.25], classes_=[0, 1])
    return Pipeline([("flatten", flatten), ("scaler", esc), ("lr", lr)])


@unittest.skipUnless(HAS_SKLEARN, "sem numpy e scikit-learn (o Pi tem)")
class TestPipelineReal(unittest.TestCase):
    """O mesmo pipeline do treino (flatten, StandardScaler, LogisticRegression) convertido pela linha de comando
    real: as notas têm de bater com as do scikit-learn até 1e-9."""
    def test_convertido_bate_com_o_pipeline(self):
        import numpy as np
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import FunctionTransformer, StandardScaler
        rng = np.random.default_rng(3)
        X = rng.normal(size=(300, 16, 96)).astype(np.float32)
        y = (X[:, 0, 0] + 0.5 * X[:, 3, 7] > 0).astype(int)
        pipe = Pipeline([("flatten", FunctionTransformer(flatten_features)), ("scaler", StandardScaler()),
                         ("lr", LogisticRegression(max_iter=500))]).fit(X, y)
        with tempfile.TemporaryDirectory() as d:
            p = _pkl(d, "friday_verificador.pkl", b"")
            import pickle
            with open(p, "wb") as f:
                pickle.dump(pipe, f)
            v = vm.load(p)
            diff = np.max(np.abs(v.predict_proba(X[:200])[:, 1] - pipe.predict_proba(X[:200])[:, 1]))
            self.assertLessEqual(diff, 1e-9)
            self.assertEqual(v.predict_proba(X[:1]).shape, (1, 2))
            self.assertEqual([n for n in os.listdir(d) if n.startswith(".verifier-")], [os.path.basename(vm.converted_path(p))])


class TestPrepare(unittest.TestCase):
    """`prepare IN FOLDER` (Tarefa 3, correção): a cópia certa já na pasta do satélite, antes do .pkl chegar lá."""
    def test_converted_path_numa_outra_pasta(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as pasta:
            p = _pkl(d, "friday_verificador.pkl", b"abc")
            esperado = os.path.join(pasta, os.path.basename(vm.converted_path(p)))
            self.assertEqual(vm.converted_path(p, pasta), esperado)

    def test_com_copia_boa_nao_faz_nada(self):
        """Com uma cópia boa na pasta, `prepare` não lê o pickle (que exigiria o scikit-learn)."""
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as pasta:
            p = _pkl(d, "friday_verificador.pkl", b"abc")
            _pkl(pasta, os.path.basename(vm.converted_path(p, pasta)), b"bom")
            with mock.patch.object(vm, "_ler", return_value=object()), \
                    mock.patch.object(vm.pickle, "load", side_effect=AssertionError("não devia ler o pickle")):
                vm.prepare(p, pasta)

    def test_sem_copia_converte_na_pasta_e_confere(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as pasta:
            p = _pkl(d, "friday_verificador.pkl", b"abc")
            gravados = []
            with mock.patch.object(vm.pickle, "load", return_value="pipeline"), \
                    mock.patch.object(vm, "save", side_effect=lambda pipe, npz: gravados.append((pipe, npz))), \
                    mock.patch.object(vm, "_ler", side_effect=[ValueError("sem cópia"), object()]):
                vm.prepare(p, pasta)
            self.assertEqual(gravados, [("pipeline", vm.converted_path(p, pasta))])

    def test_cli_prepare_chama_prepare(self):
        """A linha de comando: `prepare IN FOLDER` (o agente a roda, ver provision.py)."""
        with mock.patch.object(vm, "prepare") as prep:
            vm.main(["verifier_math.py", "prepare", "/a.pkl", "/pasta"])
        prep.assert_called_once_with("/a.pkl", "/pasta")


if __name__ == "__main__":
    unittest.main()
