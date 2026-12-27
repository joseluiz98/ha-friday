"""O treino por palavra (spec 2026-11-23-voice-learning-extra-words) sem openWakeWord: os módulos pesados são
substituídos por dublês e o extrator por um falso. cd satellite/program && python3 -m unittest test_treino_palavras -v"""
import io, json, os, sys, tempfile, unittest
from unittest import mock

import pcm_math  # noqa: F401 - the real module, bound before setUpModule puts fakes in sys.modules

PESADOS = ("numpy", "scipy", "scipy.io", "scipy.io.wavfile", "threadpoolctl", "openwakeword", "openwakeword.model",
           "openwakeword.vad", "openwakeword.custom_verifier_model")
tv = None


def setUpModule():
    """Os dublês valem só neste módulo de teste: a suíte do satélite roda tudo num processo e outros testes
    importam o numpy de verdade (ou esperam que ele não exista)."""
    global tv, _dubles
    _dubles = mock.patch.dict(sys.modules, {n: mock.MagicMock() for n in PESADOS})
    _dubles.start()
    sys.modules.pop("treino_verificador", None)
    import treino_verificador
    tv = treino_verificador


class TestBaixaPrioridade(unittest.TestCase):
    """O aprendizado põe a memória atrás da voz (herdou -500), e a thread em nice 19."""
    def test_baixa_prioridade_yields_memory(self):
        with mock.patch.object(tv.process_priority, "yield_memory") as cede, mock.patch.object(tv.os, "setpriority"):
            tv._baixa_prioridade()
        cede.assert_called_once_with()


def tearDownModule():
    sys.modules.pop("treino_verificador", None)
    _dubles.stop()


def falso(pedacos=40):
    """Extrator falso: cada arquivo tem `pedacos` pedaços; a nota base é 0,9 no meio e 0 nas pontas."""
    def extrair(_caminho):
        base = [0.0] * pedacos
        base[pedacos // 2] = 0.9
        return {"base": base, "vad": [0.9] * pedacos, "feats": [[0.0]] * pedacos}
    return extrair


class TestClipesPorPalavra(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.raiz = self._t.name
        self._patch = mock.patch.object(tv, "RAIZ", self.raiz); self._patch.start(); self.addCleanup(self._patch.stop)
        nova = os.path.join(self.raiz, "bia", "novo_x"); os.makedirs(nova)
        open(os.path.join(nova, "sessao.wav"), "wb").close()
        marcas = [{"nome": "tentativa_01", "ini": 0, "fim": 10}, {"nome": "tentativa_02", "ini": 10, "fim": 20},
                  {"nome": "sexta_feira__tentativa_01", "ini": 20, "fim": 30, "palavra": "sexta_feira"},
                  {"nome": "fala_livre", "ini": 30, "fim": 40}]
        with open(os.path.join(nova, "marcas.json"), "w") as f:
            json.dump(marcas, f)
        self.nova = nova

    def clipes(self, palavra):
        return tv.clipes("bia", self.nova, falso(), {}, (), palavra)

    def test_friday_usa_as_marcas_da_friday_como_positivos(self):
        cl = self.clipes("friday")
        self.assertEqual(sorted(c["grupo"] for c in cl if c["cat"] == "nova"), ["bia:tentativa_01", "bia:tentativa_02"])

    def test_a_outra_palavra_vira_negativo(self):
        cl = self.clipes("friday")
        outra = [c for c in cl if c["grupo"] == "bia:sexta_feira__tentativa_01"]
        self.assertEqual([(c["cat"], c["rotulo"]) for c in outra], [("falsas", 0)])

    def test_sexta_feira_usa_as_dela_e_a_friday_vira_negativo(self):
        cl = self.clipes("sexta_feira")
        self.assertEqual([c["grupo"] for c in cl if c["cat"] == "nova"], ["bia:sexta_feira__tentativa_01"])
        self.assertEqual(sorted(c["grupo"] for c in cl if c["cat"] == "falsas"), ["bia:tentativa_01", "bia:tentativa_02"])

    def test_fala_livre_e_negativo_para_as_duas(self):
        for p in ("friday", "sexta_feira"):
            self.assertEqual(len([c for c in self.clipes(p) if c["cat"] == "fala_livre"]), 1)

    def test_acervo_do_jose_so_vale_para_a_friday(self):
        jose = os.path.join(self.raiz, "jose", "historico", "ativacoes"); os.makedirs(jose)
        open(os.path.join(jose, "a.wav"), "wb").close()
        self.assertEqual(len([c for c in self.clipes("friday") if c["cat"] == "verdadeiras"]), 1)
        self.assertEqual(len([c for c in self.clipes("sexta_feira") if c["cat"] == "verdadeiras"]), 0)

    def test_marcas_antigas_sem_palavra_sao_da_friday(self):
        with open(os.path.join(self.nova, "marcas.json"), "w") as f:
            json.dump([{"nome": "tentativa_01", "ini": 0, "fim": 10}], f)
        self.assertEqual(len([c for c in self.clipes("friday") if c["cat"] == "nova"]), 1)
        self.assertEqual(len([c for c in self.clipes("sexta_feira") if c["cat"] == "nova"]), 0)


class TestCopiaDoVerificador(unittest.TestCase):
    """Tarefa 3: o treino grava a cópia sem scikit-learn do modelo final, para o processo que escuta não converter.
    Uma falha dessa cópia vai ao stderr e não tira o aprendizado (a saída padrão é lida pelo programa)."""
    def _executar(self, d, save):
        vazio = {"origem": "x", "proprio_s": 0, "baseline_s": 0, "acervo_s": 0, "total_s": 0, "clipes": []}
        with mock.patch.object(tv.ng, "carregar_rotulos", return_value={}), \
                mock.patch.object(tv.ng, "escolher", return_value=vazio), \
                mock.patch.object(tv.ng, "veredito", return_value=None), \
                mock.patch.object(tv, "clipes", return_value=[{"cat": "nova", "base": [0.9]}]), \
                mock.patch.object(tv, "Extrator"), \
                mock.patch.object(tv.vf, "ouviu_mal", return_value=0), \
                mock.patch.object(tv.vf, "avaliar", return_value={}), \
                mock.patch.object(tv.vf, "tabela_para_json", return_value={}), \
                mock.patch.object(tv, "treinar", return_value={"modelo": "final"}), \
                mock.patch.object(tv.vm, "save", side_effect=save):
            return tv.executar("ident", "nome", None, 0.5, [], saida_dir=d)

    def test_grava_a_copia_do_pkl_final_depois_de_fechar_o_arquivo(self):
        import verifier_math
        gravados = []
        with tempfile.TemporaryDirectory() as d:
            def save(pipeline, npz):  # o .pkl já está no disco quando a cópia é pedida
                gravados.append((pipeline, os.path.basename(npz), [n for n in os.listdir(d) if n.endswith(".pkl")]))
            r = self._executar(d, save)
            tmp = r["modelo_tmp"]
            self.assertEqual(gravados, [({"modelo": "final"}, os.path.basename(verifier_math.converted_path(tmp)),
                                         [os.path.basename(tmp)])])

    def test_falha_da_copia_nao_tira_o_aprendizado(self):
        import contextlib
        erro = io.StringIO()

        def save(pipeline, npz):
            raise ValueError("pipeline com outro passo")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(erro):
            r = self._executar(d, save)
            self.assertTrue(os.path.exists(r["modelo_tmp"]))
        self.assertIn("pipeline com outro passo", erro.getvalue())
        self.assertNotIn("aprovado", r)


if __name__ == "__main__":
    unittest.main()
