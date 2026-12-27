"""Processo de inferência da palavra (spec 2026-12-04-tv-proof-listening, Tarefa 11). python3 -m unittest -q test_ouvinte

Os testes rodam sem numpy/openwakeword: os modelos e o VAD são falsos e vêm deste módulo (o processo `spawn` precisa
importá-los pelo nome, por isso são funções e classes de topo, não lambdas)."""
import array
import os
import queue
import sys
import threading
import time
import types
import unittest
from unittest import mock

import ouvinte
import oww_light


class _ModeloFalso:
    def __init__(self):
        self.models = {"friday": None}
        self.custom_verifier_models = {}
        self.resets = 0

    def predict(self, x):
        return {"friday": 0.25, "sexta_feira": 0.5}

    def reset(self):
        self.resets += 1


class _Fabrica:
    """Conta as construções e guarda o último modelo (usado só em threads: o processo tem a própria cópia)."""
    def __init__(self, falha=False):
        self.n, self.ultimo, self.falha = 0, None, falha

    def __call__(self, **kw):
        if self.falha:
            raise RuntimeError("modelo indisponível")
        self.n += 1
        self.ultimo = _ModeloFalso()
        return self.ultimo


class _VadFalso:
    def predict(self, x, frame_size=640):
        return 0.5


def _fabrica_falsa(**kw):
    """Fábrica de topo para o processo `spawn` (importada pelo nome dentro do filho)."""
    return _ModeloFalso()


def _fabrica_quebrada(**kw):
    raise RuntimeError("sem modelo")


def _fabrica_travada(**kw):
    """Worker que nunca lê a fila: a fila enche e fica parada, do jeito que os testes de fila precisam."""
    time.sleep(30)
    return _ModeloFalso()


def _drenar(fila, n, prazo=2.0):
    """Lê n mensagens de uma fila do multiprocessing (espera a thread de envio escrever no pipe)."""
    out, t0 = [], time.monotonic()
    while len(out) < n and time.monotonic() - t0 < prazo:
        try:
            out.append(fila.get(timeout=0.05))
        except queue.Empty:
            pass
    return out


def _quadro(valor=0, n=1280):
    return array.array("h", [valor] * n).tobytes()


def _esperar(obter, n, prazo=10.0):
    out, t0 = [], time.monotonic()
    while len(out) < n and time.monotonic() - t0 < prazo:
        out += obter()
        time.sleep(0.02)
    return out


def _esperar_pronto(o, prazo=20.0):
    """I4: espera o worker dizer que está pronto (o modelo carregou); lê as saídas para o Ouvinte ver o aviso."""
    t0 = time.monotonic()
    while not o.pronto() and time.monotonic() - t0 < prazo:
        o.resultados()
        time.sleep(0.02)
    return o.pronto()


class TestGanho(unittest.TestCase):
    def test_gain_clips(self):
        cheio = array.array("h", [32767, -32768]).tobytes()
        saida = array.array("h", ouvinte.aplicar_ganho(cheio, 12.0))
        self.assertEqual(list(saida), [32767, -32768])

    def test_gain_zero_is_identity(self):
        pcm = _quadro(1234, 64)
        self.assertEqual(ouvinte.aplicar_ganho(pcm, 0.0), pcm)

    def test_gain_scales_samples(self):
        # 6,0206 dB ≈ x2
        saida = array.array("h", ouvinte.aplicar_ganho(array.array("h", [1000, -1000]).tobytes(), 6.0206))
        self.assertAlmostEqual(saida[0], 2000, delta=2)
        self.assertAlmostEqual(saida[1], -2000, delta=2)


class TestCorrer(unittest.TestCase):
    """O corpo do processo, em thread, com filas de `queue` (mesma interface que as do multiprocessing)."""

    def _rodar(self, mensagens, fab=None, cfg=None):
        ent, sai = queue.Queue(), queue.Queue()
        for m in mensagens:
            ent.put(m)
        fab = fab or _Fabrica()
        t = threading.Thread(target=ouvinte.correr, args=(ent, sai, cfg or {}, 0.0, fab, _VadFalso()), daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive())
        out = []
        while True:
            try:
                out.append(sai.get_nowait())
            except queue.Empty:
                break
        return [m for m in out if m != ("pronto",)], fab

    def test_worker_returns_scores_per_seq(self):
        out, _ = self._rodar([("quadro", 1, _quadro()), ("quadro", 2, _quadro()), ("fim",)])
        self.assertEqual(out, [(1, {"friday": 0.25, "sexta_feira": 0.5}, 0.5),
                               (2, {"friday": 0.25, "sexta_feira": 0.5}, 0.5)])

    def test_cfg_change_rebuilds_model(self):
        fab = _Fabrica()
        out, fab = self._rodar([("cfg", {"limiar_verificador": 0.5}), ("cfg", {"limiar_verificador": 0.5, "modo_friday": "sombra"}),
                                ("quadro", 1, _quadro()), ("fim",)], fab=fab, cfg={})
        self.assertEqual(fab.n, 2)  # a 1ª troca muda a chave; a 2ª (só o modo) não recarrega
        self.assertEqual([r[0] for r in out], [1])

    def test_reiniciar_resets_and_scores_later_frames(self):
        # o worker só zera o estado; quem descarta os quadros velhos é quem pede o reinício (Ouvinte.reiniciar)
        fab = _Fabrica()
        out, fab = self._rodar([("quadro", 1, _quadro()), ("reiniciar",), ("quadro", 2, _quadro()),
                                ("quadro", 3, _quadro()), ("fim",)], fab=fab)
        self.assertEqual([r[0] for r in out], [1, 2, 3])
        self.assertEqual(fab.ultimo.resets, 1)

    def test_worker_says_pronto_once_the_model_is_built(self):
        ent, sai = queue.Queue(), queue.Queue()
        ent.put(("fim",))
        t = threading.Thread(target=ouvinte.correr, args=(ent, sai, {}, 0.0, _Fabrica(), _VadFalso()), daemon=True)
        t.start()
        t.join(5)
        self.assertEqual(sai.get_nowait(), ("pronto",))

    def test_model_build_error_is_reported_once_and_exits(self):
        out, _ = self._rodar([("quadro", 1, _quadro()), ("fim",)], fab=_Fabrica(falha=True))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], "erro")
        self.assertIn("modelo indisponível", out[0][1])


class TestOuvinteProcesso(unittest.TestCase):
    def setUp(self):
        self.o = None

    def tearDown(self):
        if self.o is not None:
            self.o.parar()

    def _travado(self):
        """Worker vivo mas parado (não lê a fila): a fila fica exatamente como o caller a deixou. Marcado como pronto
        (I4): sem isso o Ouvinte recusa quadros antes do aviso do worker."""
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_travada, vad=_VadFalso())
        self.o._pronto = True
        return self.o

    def test_frames_wait_for_the_worker_to_be_pronto(self):
        # I4: enquanto o modelo carrega, nada entra na fila nem conta como atraso
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_travada, vad=_VadFalso())
        self.assertFalse(self.o.pronto())
        self.assertFalse(self.o.enviar(1, _quadro()))
        self.assertEqual(self.o._entrada.qsize(), 0)
        self.assertEqual(self.o.atraso_s(), 0.0)

    def test_startup_timeout_counts_as_dead(self):
        # I4: um worker que não fica pronto dentro do prazo de partida conta como morto (worker_dead)
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_travada, vad=_VadFalso())
        self.assertTrue(self.o.vivo())
        self.o._nascido -= ouvinte.ARRANQUE_S + 1.0
        self.assertFalse(self.o.vivo())

    def test_pronto_from_the_worker_opens_the_queue(self):
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_falsa, vad=_VadFalso())
        self.assertTrue(_esperar_pronto(self.o))
        self.assertTrue(self.o.enviar(3, _quadro()))
        self.assertEqual(_esperar(self.o.resultados, 1), [(3, {"friday": 0.25, "sexta_feira": 0.5}, 0.5)])

    def test_enviar_never_blocks_when_full(self):
        o = self._travado()
        t0 = time.monotonic()
        aceitos = [o.enviar(i, _quadro()) for i in range(26)]
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(aceitos, [True] * 25 + [False])

    def test_reiniciar_drops_stale_frames_and_keeps_fresh_ones(self):
        o = self._travado()
        for i in range(3):
            o.enviar(i, _quadro())
        self.assertTrue(o.reiniciar())
        self.assertTrue(o.enviar(4, _quadro()))
        fila = _drenar(o._entrada, 2)
        self.assertEqual([m[0] for m in fila], ["reiniciar", "quadro"])
        self.assertEqual(fila[1][1], 4)

    def test_reiniciar_keeps_pending_cfg_and_drops_stale_frames_on_full_queue(self):
        o = self._travado()
        for i in range(24):
            o.enviar(i, _quadro())
        cfg = {"limiar_verificador": 0.5}
        self.assertTrue(o.atualizar_cfg(cfg))  # fila cheia: 24 quadros + cfg
        self.assertTrue(o.reiniciar())
        self.assertEqual(_drenar(o._entrada, 2), [("cfg", cfg), ("reiniciar",)])

    def test_parar_on_full_queue_returns_and_closes(self):
        o = self._travado()
        for i in range(25):
            o.enviar(i, _quadro())
        t0 = time.monotonic()
        o.parar()
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertFalse(o.vivo())
        self.assertFalse(o.enviar(99, _quadro()))  # depois de parar: recusa sem levantar
        self.assertEqual(o.resultados(), [])

    def test_process_spawn_round_trip(self):
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_falsa, vad=_VadFalso())
        self.assertTrue(self.o.vivo())
        self.assertTrue(_esperar_pronto(self.o))
        self.assertTrue(self.o.enviar(7, _quadro()))
        res = _esperar(self.o.resultados, 1)
        self.assertEqual(res, [(7, {"friday": 0.25, "sexta_feira": 0.5}, 0.5)])
        self.o.parar()
        self.assertFalse(self.o.vivo())

    def test_build_error_in_process_reports_erro_and_is_not_alive(self):
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_quebrada, vad=_VadFalso())
        res = _esperar(self.o.resultados, 1)
        self.assertEqual(res[0][0], "erro")
        t0 = time.monotonic()
        while self.o.vivo() and time.monotonic() - t0 < 10:
            time.sleep(0.02)
        self.assertFalse(self.o.vivo())

    def test_atraso_and_metrics_are_numbers(self):
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_falsa, vad=_VadFalso())
        self.assertIsInstance(self.o.atraso_s(), float)
        self.assertIsInstance(self.o.cpu_pct(), float)
        self.assertIsInstance(self.o.rss_mb(), float)
        if sys.platform.startswith("linux"):
            self.assertGreater(self.o.rss_mb(), 0.0)


class TestPrioridadeDoWorker(unittest.TestCase):
    """O worker se põe atrás da voz: oom_score_adj 300 (o pai tem -500) e nice +5. Subir não exige privilégio."""

    def setUp(self):
        self.o = None

    def tearDown(self):
        if self.o is not None:
            self.o.parar()

    @unittest.skipUnless(sys.platform.startswith("linux"), "precisa de /proc")
    def test_the_worker_has_lower_priority(self):
        # o pai pode estar em -500 (a voz), 0 (teste) ou 500 (runner de CI); o worker nunca fica abaixo do pai nem
        # abaixo de 300. A nice do filho clampa em 19, então o teste espera min(19, pai + 5) (teste rodando com nice 19)
        pai_oom = int(open("/proc/self/oom_score_adj").read())
        pai_nice = os.getpriority(os.PRIO_PROCESS, 0)
        self.o = ouvinte.Ouvinte({}, 0.0, fabrica=_fabrica_falsa, vad=_VadFalso())
        self.assertTrue(_esperar_pronto(self.o))  # o worker põe a prioridade antes de carregar o modelo
        pid = self.o._p.pid
        with open(f"/proc/{pid}/oom_score_adj") as f:
            self.assertEqual(int(f.read()), max(pai_oom, 300))
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, pid), min(19, pai_nice + 5))


class TestSemScikitLearn(unittest.TestCase):
    """Tarefa 3: o processo que escuta põe o substituto do verificador ANTES de importar o openwakeword."""
    def test_correr_instala_o_substituto_antes_do_openwakeword(self):
        ordem = []
        modelo = types.ModuleType("openwakeword.model")
        vad = types.ModuleType("openwakeword.vad")

        class Model:
            def __init__(self, **kw):
                ordem.append("modelo")
                self.custom_verifier_models = {}

            def predict(self, x):
                return {}

        class VAD:
            def predict(self, x, frame_size):
                return 0.0
        modelo.Model, vad.VAD = Model, VAD
        entrada, saida = queue.Queue(), queue.Queue()
        entrada.put(("fim",))
        with mock.patch.dict(sys.modules, {"openwakeword.model": modelo, "openwakeword.vad": vad}), \
                mock.patch.object(oww_light, "install", side_effect=lambda: ordem.append("install")), \
                mock.patch.object(ouvinte.oww_patch, "aplicar", side_effect=lambda **kw: ordem.append("patch")):
            ouvinte.correr(entrada, saida, {}, 0.0)
        # aplicar() já importa o pacote openwakeword: o install vem antes dele, e o modelo é construído por último
        self.assertEqual(ordem[0], "install")
        self.assertEqual(ordem[-1], "modelo")
        self.assertEqual(saida.get(), ("pronto",))


class _FabricaQueMudaOArquivo:
    """Fábrica falsa: na primeira construção o verificador do `cfg` muda no disco (como um aprendizado que termina
    durante a carga). Cada construção fica registrada."""
    def __init__(self, arquivo):
        self.arquivo, self.construcoes = arquivo, 0

    def __call__(self, **kw):
        self.construcoes += 1
        if self.construcoes == 1:
            import os
            with open(self.arquivo, "wb") as f:
                f.write(b"v2")
            os.utime(self.arquivo, ns=(os.stat(self.arquivo).st_mtime_ns + 10**9,) * 2)
        m = type("M", (), {})()
        m.models = {"friday": object()}
        m.custom_verifier_models = {}
        return m


class _VadFalso2:
    def predict(self, x, frame_size):
        return 0.0

    def reset(self):
        pass


class TestChaveAntesDoCriar(unittest.TestCase):
    """Correção da Tarefa 3: a chave é lida ANTES de cada construção, como no friday_satelite. Uma troca do
    .pkl durante a construção aparece na próxima mensagem `cfg`, e não se perde."""
    def test_a_pkl_que_muda_durante_a_construcao_reconstroi_na_proxima_cfg(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            pkl = os.path.join(d, "friday_verificador.pkl")
            with open(pkl, "wb") as f:
                f.write(b"v1")
            cfg = {"verificador": pkl, "limiar_verificador": 0.3}
            fab = _FabricaQueMudaOArquivo(pkl)
            entrada, saida = queue.Queue(), queue.Queue()
            entrada.put(("cfg", cfg))
            entrada.put(("fim",))
            t = threading.Thread(target=ouvinte.correr, args=(entrada, saida, cfg, 0.0, fab, _VadFalso2()), daemon=True)
            t.start()
            t.join(timeout=20)
            self.assertFalse(t.is_alive())
        self.assertEqual(fab.construcoes, 2)  # a da partida e a da cfg, que vê o arquivo novo


class TestCarregarPklOrdem(unittest.TestCase):
    def test_restore_roda_antes_do_pickle(self):
        import pickle, tempfile
        from unittest import mock
        import palavra_modelo as pm
        ordem = []
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.pkl")
            with open(p, "wb") as f:
                pickle.dump(("pelo_pickle",), f)
            with mock.patch.object(pm.verifier_math, "load", side_effect=ValueError("x")), \
                    mock.patch.object(pm.oww_light, "restore", side_effect=lambda: ordem.append("restore")), \
                    mock.patch.object(pm.pickle, "load", side_effect=lambda f: ordem.append("pickle") or ("ok",)):
                pm._carregar_pkl(p, lambda t: None)
        self.assertEqual(ordem, ["restore", "pickle"])


if __name__ == "__main__":
    unittest.main()
