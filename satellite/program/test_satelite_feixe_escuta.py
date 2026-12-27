"""Fiação do feixe de escuta no programa (spec tv-proof, Tarefa 12), com o worker, o USB e a DoA simulados.
Reusa o `Base` do test_satelite_ligacao (o programa com a placa jabra); o XVF é ligado à mão nos testes.
cd /homeassistant/dev/ha-friday-wt-tvproof/satellite/program && python3 -m unittest -q test_satelite_feixe_escuta
"""
import asyncio, contextlib, inspect, io, json, math, os, shutil, tempfile, time, unittest
from unittest import mock

import fusao
import registro_palavra
from test_satelite_ligacao import Base, F, fs


class Worker:
    """Substituto do Ouvinte: nada de processo, nada de fila."""
    instancias = []

    def __init__(self, cfg=None, ganho_db=0.0, *a, **k):
        self.vivo_ = True
        self.parado, self.reiniciado, self.enviados, self.cfgs = 0, 0, [], []
        self.resultados_ = []
        Worker.instancias.append(self)

    def vivo(self): return self.vivo_
    def enviar(self, seq, pcm): self.enviados.append(seq); return True
    def resultados(self):
        out, self.resultados_ = self.resultados_, []
        return out
    def atraso_s(self): return 0.0
    def pronto(self): return True
    def atualizar_cfg(self, cfg): self.cfgs.append(cfg); return True
    def reiniciar(self): self.reiniciado += 1; return True
    def parar(self): self.parado += 1
    def cpu_pct(self): return 0.0
    def rss_mb(self): return 0.0


class Link:
    """Placa de mentira: aceita tudo e confirma o OP_L pedido."""
    def __init__(self): self.escritas = []; self.ultimo_op_l = None
    def write(self, nome, valores):
        self.escritas.append((nome, list(valores)))
        if nome == "AUDIO_MGR_OP_L": self.ultimo_op_l = list(valores)
        return True
    def read(self, nome):
        return self.ultimo_op_l if nome == "AUDIO_MGR_OP_L" else None


class DoaLivre:
    def __init__(self, graus): self.graus = graus
    def decidir(self, agora, janela_s=None, excluir=None):
        return None if self.graus is None else math.radians(self.graus)


class EmissorFalso:
    def __init__(self): self.eventos = []
    def emitir(self, tipo, dados): self.eventos.append((tipo, dados))


class Base2(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        Worker.instancias = []
        self.arquivo = os.path.join(tempfile.mkdtemp(), "escuta.ndjson")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.arquivo), True)
        self.p_arq = mock.patch.object(fs.escuta, "ARQUIVO", self.arquivo)
        self.p_arq.start()
        self.p_ouv = mock.patch.object(fs.ouvinte_mod, "Ouvinte", Worker)
        self.p_ouv.start()
        self.roteios = []
        self.p_rot = mock.patch.object(fs.xvf_link, "rotear_ocioso",
                                       side_effect=lambda link, theta: self.roteios.append(theta) or True)
        self.p_rot.start()
        self.s.emissor = EmissorFalso()
        self.addCleanup(mock.patch.stopall)

    def ligar_escuta(self, theta=178.0, livre=None):
        """O programa como se fosse o XVF3800 com o feixe de escuta aprendido."""
        self.s.placa = "xvf3800"
        self.s.xvf = Link()
        self.s.feixe = fs.feixe_escuta.FeixeEscuta(relogio=time.time)
        self.s.feixe.aprendeu({"theta_deg": theta, "samples": 20}, time.time())
        self.s.fusao = fusao.Fusao()
        self.s.doa_livre = DoaLivre(livre)
        self.s.cfg["listen_beam"] = True
        self.s._ultimo_aprender = time.monotonic()
        self.s.emissor.eventos.clear()


class TestNewVerifierReachesTheListeningBeam(Base2):
    """A verifier file can change with the same config (a second voice learning, a verifier from the server): the
    capture thread sees it by the file's modification time, and the second listening process must hear of it too."""

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.pkl = os.path.join(folder, "verifier.pkl")
        with open(self.pkl, "wb") as f:
            f.write(b"one")

    def learned_again(self):
        os.utime(self.pkl, ns=(os.stat(self.pkl).st_mtime_ns + 10**9,) * 2)

    def start(self):
        self.s.cfg["verificador"] = self.pkl
        return fs.palavra_modelo.chave(self.s.cfg)

    async def test_the_worker_gets_the_config_once(self):
        key = self.start()
        self.s.ouvinte = Worker()
        self.assertEqual(self.s._model_key(key), key)
        self.assertEqual(self.s.ouvinte.cfgs, [])
        self.learned_again()
        new = self.s._model_key(key)
        self.assertNotEqual(new, key)
        self.assertEqual(self.s._model_key(new), new)
        self.assertEqual(self.s.ouvinte.cfgs, [self.s.cfg])

    async def test_no_worker(self):
        key = self.start()
        self.s.ouvinte = None
        self.learned_again()
        self.assertNotEqual(self.s._model_key(key), key)

    async def test_the_capture_thread_asks_before_it_builds_its_own_model(self):
        body = inspect.getsource(fs.Satelite.captura)
        loop = body[body.index("while True:"):]
        self.assertLess(loop.index("self._model_key(chave_modelo)"), loop.index("palavra_modelo.criar("))


class TestRodada1(Base2):
    async def test_taxa_baixa_na_conversa_nao_derruba_o_feixe(self):
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()
        with mock.patch.object(self.s.taxa_captura, "atual", return_value=0.5):
            self.s._agir("conectar", None)  # conversa aberta
            self.s._escuta_saude_em = -math.inf
            self.s.tique()
            self.assertIsNone(self.s.feixe.retentar_em)
            self.s.maestro.estado = "parada"
            self.s._escuta_depois_do_evento()
            self.s._escuta_saude_em = -math.inf
            self.s.tique()  # dentro da carência de 12 s
            self.assertIsNone(self.s.feixe.retentar_em)
            self.assertTrue(self.s.feixe.quer_ligado(time.time()))
            self.assertFalse([d for t, d in self.s.emissor.eventos if d.get("aviso") == "listen_beam_guard"])
            self.s._parada_em = time.monotonic() - 15  # depois da carência: a taxa baixa passa a contar
            seen = []
            self.s.feixe.saude = lambda *a: seen.append(a) or []
            self.s._escuta_saude_em = -math.inf
            self.s.tique()
            self.assertEqual(seen[0][0], 0.5)
            self.assertEqual([d for t, d in self.s.emissor.eventos if t == "aviso"], [])

    async def test_historico_pendente_nao_sobra_para_a_proxima_conversa(self):
        self.ligar_escuta()
        self.s._ativacao_pendente = {"activation_id": "0a1b2c3d4e5f", "free_deg": 120.0, "beam": "listen"}
        self.s._agir("conectar", {"wake_word": "friday"})  # palavra sem speech_started
        self.s.maestro.estado = "parada"
        self.s._escuta_depois_do_evento()
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self.s._agir("conectar", None)  # conversa sem palavra
            self.s._agir("avisar_bot", "speech_started")
        reg.assert_not_called()

    async def test_historico_pendente_zera_em_todo_conectar(self):
        self.ligar_escuta()
        self.s._historico_pendente = {"free_deg": 90.0, "beam": "auto"}
        self.s._agir("conectar", None)
        self.assertIsNone(self.s._historico_pendente)

    async def test_clipe_e_rotulo_so_com_o_feixe_realmente_ligado(self):
        self.ligar_escuta()
        for _ in range(30):
            self.s.recentes0.append(b"\x01" * 4)
            self.s.recentes.append(b"\x02" * 4)
        self.s.fusao.ouvir([(3, {"friday": 0.9}, 0.1)])
        self.s.fusao.fundir(3, {"friday": 0.2}, 0.1)  # o feixe de escuta lidera nesse quadro
        gravando, outro = self.s._clipe("/x/ativacoes/a.wav", "listen")
        self.assertFalse(gravando[3])
        self.assertIsNone(outro)
        self.assertEqual(gravando[0][0], b"\x02" * 4)
        self.assertEqual(self.s._campos_feixe("friday", 0.5)["beam"], "auto")
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()
        gravando, outro = self.s._clipe("/x/ativacoes/a.wav", "listen")
        self.assertTrue(gravando[3])
        self.assertIsNotNone(outro)
        self.assertEqual(self.s._campos_feixe("friday", 0.5)["beam"], "listen")


class TestJabraNuncaLiga(Base2):
    async def test_jabra_never_starts_worker(self):
        self.assertIsNone(self.s.feixe)
        self.assertIsNone(self.s.fusao)
        self.assertIsNone(self.s._fusao_ativa())
        self.assertIsNone(self.s._campos_feixe("friday", 0.5))
        for _ in range(3):
            self.s.tique()
        self.assertEqual(Worker.instancias, [])
        self.assertIsNone(self.s.ouvinte)
        self.assertNotIn("listen_direction", self.s.estado_publico())

    async def test_estado_publico_so_com_o_feixe(self):
        self.ligar_escuta()
        pub = self.s.estado_publico()
        self.assertEqual(set(pub["listen_direction"]),
                         {"deg", "samples", "by_beam", "second_cluster_deg", "on", "off_reason"})
        self.assertEqual(pub["listen_direction"]["deg"], 178.0)


class TestCampos(Base2):
    async def test_wake_line_carries_beam_fields(self):
        self.ligar_escuta(livre=45.0)
        self.s.feixe.quer_ligado(time.time())  # o rótulo "listen" só vale com o feixe de fato ligado
        self.s.ouvinte = Worker()
        self.s.fusao.ouvir([(3, {"friday": 0.9}, 0.1)])
        self.s.fusao.fundir(3, {"friday": 0.2}, 0.1)
        campos = self.s._campos_feixe("friday", 0.5, act="0a1b2c3d4e5f")
        self.assertEqual(campos["beam"], "listen")
        self.assertEqual(campos["peak_listen"], 0.9)
        self.assertEqual(campos["peak_auto"], 0.2)
        self.assertEqual(campos["free_deg"], 45.0)
        self.assertEqual(campos["theta_l_deg"], 178.0)
        self.assertEqual(campos["gain_db"], self.s.cfg["listen_gain_db"])
        self.assertEqual(campos["activation_id"], "0a1b2c3d4e5f")
        linha = registro_palavra.linha("ativou", 0.9, 0.5, extra=campos)
        self.assertIn('"beam": "listen"', linha)

    async def test_activation_id_so_quando_pedido(self):
        self.ligar_escuta()
        self.assertNotIn("activation_id", self.s._campos_feixe("friday", 0.5))

    async def test_sem_direcao_livre_o_campo_e_nulo(self):
        self.ligar_escuta(livre=None)
        self.assertIsNone(self.s._campos_feixe("friday", 0.5)["free_deg"])

    async def test_same_rules_for_every_word(self):
        self.ligar_escuta(livre=10.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()
        self.s.fusao.ouvir([(3, {"friday": 0.1, "sexta_feira": 0.8, "bia": 0.4}, 0.1)])
        self.s.fusao.fundir(3, {"friday": 0.6, "sexta_feira": 0.3, "bia": 0.4}, 0.1)
        chaves = set()
        for w in ("friday", "sexta_feira", "bia"):
            c = self.s._campos_feixe(w, 0.5)
            chaves.add(frozenset(c))
        self.assertEqual(len(chaves), 1)
        self.assertEqual(self.s._campos_feixe("sexta_feira", 0.5)["beam"], "listen")
        self.assertEqual(self.s._campos_feixe("friday", 0.5)["beam"], "auto")
        for nome in ("_campos_feixe", "_clipe", "_escuta_avaliar", "_rotear_escuta"):
            fonte = inspect.getsource(getattr(fs.Satelite, nome))
            self.assertNotIn('== "friday"', fonte)
            self.assertNotIn('== "sexta_feira"', fonte)

    async def test_clipe_do_canal_0_e_o_outro_junto(self):
        self.ligar_escuta()
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()  # feixe de escuta realmente ligado: worker vivo e feixe ligado
        for _ in range(30):
            self.s.recentes0.append(b"\x01" * 4)
            self.s.recentes.append(b"\x02" * 4)
        gravando, outro = self.s._clipe("/x/ativacoes/a.wav", "listen")
        self.assertEqual(gravando[0][0], b"\x01" * 4)
        self.assertEqual(gravando[2], "/x/ativacoes/a.wav")
        self.assertEqual(outro[2], os.path.join("/x/ativacoes", "outro_feixe", "a.wav"))
        self.assertEqual(outro[0][0], b"\x02" * 4)

    async def test_clipe_sem_feixe_e_o_de_sempre(self):
        for _ in range(30):
            self.s.recentes.append(b"\x02" * 4)
        gravando, outro = self.s._clipe("/x/ativacoes/a.wav", "listen")
        self.assertIsNone(outro)
        self.assertEqual(gravando[0][0], b"\x02" * 4)
        self.assertFalse(gravando[3])


class TestHistorico(Base2):
    async def test_history_commit_on_first_speech_started_only(self):
        self.ligar_escuta()
        self.s._ativacao_pendente = {"activation_id": "0a1b2c3d4e5f", "free_deg": 120.0, "beam": "listen"}
        chamadas = []
        with mock.patch.object(fs.escuta, "registrar", side_effect=lambda *a: chamadas.append(a)):
            self.s._agir("conectar", {"wake_word": "friday"})
            self.s._agir("avisar_bot", "speech_stopped")
            self.assertEqual(chamadas, [])
            self.s._agir("avisar_bot", "speech_started")
            self.s._agir("avisar_bot", "speech_started")
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(chamadas[0][0], self.arquivo)
        self.assertEqual(chamadas[0][1:3], (120.0, "listen"))

    async def test_sem_free_deg_nao_grava_historico(self):
        self.ligar_escuta()
        self.s._ativacao_pendente = {"activation_id": None, "free_deg": None, "beam": "auto"}
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self.s._agir("conectar", {"wake_word": "friday"})
            self.s._agir("avisar_bot", "speech_started")
        reg.assert_not_called()

    def _conversa_no_modo_antigo(self):
        """Conversa aberta pela palavra sem turnos da Pi (modo v046), pelo caminho real do programa e do maestro."""
        self.ligar_escuta()
        self.s.maestro.mudo = False
        self.s.cfg["only_wake_word_interrupts"] = False  # como no MK2 em 05/12: dois feixes não permitidos
        self.s._ativacao_pendente = {"activation_id": None, "free_deg": 120.0, "beam": "auto"}
        self.s._despachar("palavra", {"wake_word": "friday"})
        self.assertFalse(self.s.maestro.pi_turns)
        self.assertIsNotNone(self.s._historico_pendente)

    async def test_old_mode_keeps_sound_from_before_a_close_out_of_the_history(self):
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self.s._despachar("fala_comecou")  # TV with no pause
            self.s.maestro._zerar()  # a conversation closed while it went on
            self._conversa_no_modo_antigo()
            self.s._despachar("conectou")
        reg.assert_not_called()

    async def test_modo_antigo_grava_a_direcao_na_primeira_fala(self):
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self._conversa_no_modo_antigo()
            reg.assert_not_called()
            self.s._despachar("fala_comecou")
            self.s._despachar("fala_parou")
            self.s._despachar("fala_comecou")
        reg.assert_called_once()
        self.assertEqual(reg.call_args[0][1:3], (120.0, "auto"))

    async def test_modo_antigo_fala_em_andamento_ao_conectar_grava(self):
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self.s.maestro._detector_falando = True  # "Friday, <pedido>" num fôlego só
            self._conversa_no_modo_antigo()
            self.s._despachar("conectou")
        reg.assert_called_once()

    async def test_modo_antigo_sem_fala_ou_so_a_voz_dela_nao_grava(self):
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self._conversa_no_modo_antigo()
            self.s._despachar("conectou")
            self.s.maestro._ela_falando = True
            self.s._despachar("fala_comecou")
        reg.assert_not_called()

    def _sem_direcao_com_amostras(self, n):
        """Feixe ligado na config, nada aprendido ainda, `n` amostras já no arquivo (o MK2 em 06/12)."""
        self.ligar_escuta()
        self.s.feixe = fs.feixe_escuta.FeixeEscuta(relogio=time.time)
        for _ in range(n):
            fs.escuta.registrar(self.arquivo, 170.0, "auto", time.time())
        self.s._escuta_aprender(time.time(), time.monotonic())
        self.s.emissor.eventos.clear()

    async def test_each_saved_sample_updates_the_published_direction(self):
        self._sem_direcao_com_amostras(0)
        self.s._registrar_historico_escuta({"free_deg": 170.0, "beam": "auto"})
        self.assertEqual(self.s._com_escuta({})["listen_direction"]["samples"], 1)
        self.assertIsNone(self.s.feixe.theta_deg)

    async def test_tenth_sample_learns_at_once_without_moving_the_beam_mid_conversation(self):
        self._sem_direcao_com_amostras(9)
        self.s._agir("conectar", {"wake_word": "friday"})
        self.roteios.clear()
        self.s._registrar_historico_escuta({"free_deg": 170.0, "beam": "auto"})
        self.s._escuta_tique()
        pub = self.s._com_escuta({})["listen_direction"]
        self.assertEqual(pub["samples"], 10)
        self.assertIsNotNone(pub["deg"])
        self.assertEqual([d["aviso"] for t, d in self.s.emissor.eventos if t == "aviso"], ["listen_beam_learned"])
        self.assertEqual([r for r in self.roteios if r is not None], [])

    async def test_offer_carries_activation_id_and_voice_gate(self):
        self.ligar_escuta()
        self.s.cfg["voice_gate"] = False
        self.s._ativacao_pendente = {"activation_id": "0a1b2c3d4e5f", "free_deg": None, "beam": "auto"}
        self.s._agir("conectar", {"wake_word": "friday"})
        dados = F.conexoes[-1].dados
        self.assertEqual(dados["activation_id"], "0a1b2c3d4e5f")
        self.assertIs(dados["voice_gate"], False)

    async def test_sombra_grava_historico_ja(self):
        self.ligar_escuta()
        with mock.patch.object(fs.escuta, "registrar") as reg:
            self.s._registrar_historico_escuta({"free_deg": 30.0, "beam": "auto"})
        reg.assert_called_once()
        self.assertEqual(reg.call_args[0][1:3], (30.0, "auto"))


class TestAnnouncedDirection(Base2):
    """The last announced direction survives a program restart (file next to the direction history)."""

    def announced_file(self):
        return os.path.join(os.path.dirname(self.arquivo), "listen_beam_announced.json")

    def start_program_listening(self, deg):
        """What the program does at start on an XVF3800: build the beam and learn from the history."""
        with open(self.arquivo, "w") as f:
            f.write("".join(json.dumps({"t": time.time(), "deg": deg, "beam": "auto"}) + "\n" for _ in range(12)))
        self.s.xvf = Link()
        self.s.cfg["listen_beam"] = True
        self.s.emissor.eventos.clear()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.s._escuta_init()
        return [d["aviso"] for t, d in self.s.emissor.eventos if t == "aviso"], out.getvalue()

    async def test_learned_only_once_across_restarts(self):
        avisos, _ = self.start_program_listening(175.0)
        self.assertEqual(avisos, ["listen_beam_learned"])
        with open(self.announced_file()) as f:
            self.assertEqual(json.load(f), {"deg": 175.0})
        avisos, _ = self.start_program_listening(175.0)
        self.assertEqual(avisos, [])
        self.assertFalse(os.path.exists(self.announced_file() + ".tmp"))

    async def test_restart_with_far_direction_is_moved_and_saved(self):
        self.start_program_listening(175.0)
        avisos, _ = self.start_program_listening(255.0)
        self.assertEqual(avisos, ["listen_beam_moved"])
        with open(self.announced_file()) as f:
            self.assertEqual(json.load(f), {"deg": 255.0})

    async def test_unchanged_direction_does_not_rewrite_the_file(self):
        self.start_program_listening(175.0)
        with mock.patch.object(fs.os, "replace", side_effect=AssertionError("rewritten")):
            self.s._escuta_aprender(time.time(), time.monotonic())

    async def test_unreadable_file_counts_as_nothing_announced_and_prints_one_line(self):
        for content in ("{not json", "[1]", '{"deg": "x"}', '{"deg": true}', '{"deg": NaN}', "{}"):
            with open(self.announced_file(), "w") as f:
                f.write(content)
            avisos, out = self.start_program_listening(175.0)
            self.assertEqual(avisos, ["listen_beam_learned"], content)
            self.assertEqual(out.count("listen_beam_announced_error"), 1, content)

    async def test_missing_file_prints_nothing(self):
        _, out = self.start_program_listening(175.0)
        self.assertNotIn("listen_beam_announced_error", out)

    async def test_unwritable_file_prints_one_line_and_never_raises(self):
        os.mkdir(self.announced_file() + ".tmp")  # the temporary file cannot be opened
        avisos, out = self.start_program_listening(175.0)
        self.assertEqual(avisos, ["listen_beam_learned"])
        self.assertEqual(out.count("listen_beam_announced_error"), 1)


class TestCiclo(Base2):
    async def test_parada_resumes_and_routes_idle(self):
        self.ligar_escuta(theta=178.0)
        self.s.ouvinte = Worker()
        self.s._conversa_escuta = True
        self.s.feixe.conversa(True)
        self.s.maestro.estado = "ouvindo"
        self.s._escuta_depois_do_evento()  # ainda em conversa: nada muda
        self.assertTrue(self.s._conversa_escuta)
        self.assertEqual(self.roteios, [])
        self.s.maestro.estado = "parada"
        self.s._escuta_depois_do_evento()
        self.assertFalse(self.s._conversa_escuta)
        self.assertTrue(self.s.feixe.ligado)
        self.assertEqual(self.roteios, [178.0])
        self.assertEqual(self.s.ouvinte.reiniciado, 1)

    async def test_conectar_roteia_fabrica_sem_trava(self):
        self.ligar_escuta()
        self.s.feixe.quer_ligado(time.time())
        self.s._roteado = 178.0
        self.s._agir("conectar", {"wake_word": "friday"})
        self.assertEqual(self.roteios, [None])
        self.assertFalse(self.s.feixe.ligado)

    async def test_conectar_com_trava_nao_mexe_no_roteamento(self):
        self.ligar_escuta()
        self.s.doa_trava = mock.Mock(travado=True)
        self.s._roteado = 178.0
        self.s._agir("conectar", {"wake_word": "friday"})
        self.assertEqual(self.roteios, [])

    async def test_morte_do_worker_dispara_guarda_e_volta_idle(self):
        self.ligar_escuta()
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()
        morto = self.s.ouvinte
        morto.vivo_ = False
        self.s._roteado = 178.0
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.s.tique()
        self.assertIn('{"listen_beam_pause": "worker_dead", "retry_at": ', out.getvalue())
        self.assertEqual(morto.parado, 1)
        self.assertIsNone(self.s.ouvinte)
        self.assertEqual(self.s.feixe.motivo_desligado, "worker_dead")
        self.assertIn(None, self.roteios)
        self.assertEqual([d for t, d in self.s.emissor.eventos if t == "aviso"], [])
        # a guarda passa: o próximo tique cria um worker novo
        self.s.feixe.retentar_em = time.time() - 1
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.s.tique()
        self.assertIn('{"listen_beam_resume": "worker_dead"}', out.getvalue())
        self.assertEqual([d for t, d in self.s.emissor.eventos if t == "aviso"], [])
        self.assertIsNotNone(self.s.ouvinte)
        self.assertIsNot(self.s.ouvinte, morto)
        self.assertTrue(self.s.feixe.ligado)

    async def test_saude_so_com_worker(self):
        self.ligar_escuta()
        chamadas = []
        self.s.feixe.saude = lambda *a: chamadas.append(a) or []
        self.s.tique()
        self.assertEqual(chamadas, [])
        self.s.ouvinte = Worker()
        self.s._escuta_saude_em = 0.0
        self.s.tique()
        self.assertEqual(len(chamadas), 1)

    async def test_erro_do_worker_e_logado_uma_vez(self):
        self.ligar_escuta()
        self.s.ouvinte = Worker()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.s._escuta_erro(["boom", "outro"])
            self.s._escuta_erro(["de novo"])
        self.assertEqual(buf.getvalue().count("listen_worker_erro"), 1)
        self.assertEqual(self.s._ouvinte_erro, "boom")

    async def test_relearn_depois_de_um_dia(self):
        self.ligar_escuta()
        self.s._ultimo_aprender = time.monotonic() - 86401
        with mock.patch.object(fs.escuta, "aprender", return_value={"theta_deg": 90.0, "samples": 12}) as ap:
            self.s.tique()
        ap.assert_called()
        self.assertEqual(self.s.feixe.theta_deg, 90.0)

    async def test_notice_leva_device_so_com_comodo(self):
        self.ligar_escuta()
        self.s.feixe.aprendeu({"theta_deg": None}, time.time())  # sem direção: nenhum aviso, nada a emitir
        self.s._emitir_avisos([{"aviso": "listen_beam_moved", "from_deg": 1.0, "to_deg": 50.0, "t": 1.0}])
        self.assertNotIn("device", self.s.emissor.eventos[-1][1])
        self.s.cfg["comodo"] = "Sala"
        self.s._emitir_avisos([{"aviso": "listen_beam_moved", "from_deg": 1.0, "to_deg": 50.0, "t": 1.0}])
        self.assertEqual(self.s.emissor.eventos[-1][1]["device"], "Sala")


class TestAprendizadoDoTvNoCanal0(Base2):
    """I5: o aprendizado da TV usa o canal 0 (registradores da placa). Ao terminar, o roteamento do feixe de escuta
    volta e o cache do programa acompanha a placa."""

    async def test_aprender_tv_recebe_ocioso_que_reaplica_o_feixe_de_escuta(self):
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.maestro.estado = "parada"
        self.s.doa_regra = mock.Mock(ocupada=False)
        resposta = {"result": "refused", "reason": "aborted", "azimuth_deg": None, "elevation_deg": None,
                    "spread_deg": None, "frames": 0, "energy_by_elevation": []}
        with mock.patch.object(fs.doa, "aprender_tv", return_value=resposta) as aprender:
            self.s._comecar_aprender_tv()
            for _ in range(100):
                if aprender.called:
                    break
                await asyncio.sleep(0.01)
            ocioso = aprender.call_args.kwargs.get("ocioso")
            self.assertTrue(callable(ocioso))
            ocioso()  # o fim do aprendizado, como a rotina o chama no finally
        self.assertEqual(self.roteios[-1], 178.0)

    async def test_fim_do_aprendizado_zera_o_cache_e_o_feixe_volta(self):
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.maestro.estado = "parada"
        self.s._roteado, self.s._roteio_ok = 178.0, True
        self.s._ocioso_ok = True
        self.s._fim_aprender_tv({"result": "refused", "reason": "aborted"})
        self.assertIsNone(self.s._roteado)
        self.s._escuta_avaliar(time.time())
        self.assertEqual(self.roteios[-1], 178.0)

    async def test_nao_entra_quadro_no_worker_enquanto_o_tv_aprende(self):
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.maestro.estado = "parada"
        self.s._roteado, self.s._roteio_ok = 178.0, True
        self.s.doa_regra = mock.Mock(ocupada=False)
        self.assertTrue(self.s._escuta_pronta())
        self.s.doa_regra.ocupada = True
        self.assertFalse(self.s._escuta_pronta())


class TestWorkerEmAquecimento(Base2):
    async def test_worker_que_ainda_carrega_o_modelo_nao_aciona_a_guarda(self):
        # I4: a carga do modelo no Pi não pode parecer taxa baixa nem fila cheia
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.maestro.estado = "parada"
        w = Worker()
        w.pronto = lambda: False
        self.s.ouvinte = w
        with mock.patch.object(self.s.taxa_captura, "atual", return_value=0.5):
            self.s._escuta_saude_em = -math.inf
            self.s.tique()
        self.assertIsNone(self.s.feixe.retentar_em)


class TestQueueDelayAfterConversation(Base2):
    async def judged_delay(self, since_parada_s):
        """The delay handed to the health check `since_parada_s` after a conversation closed."""
        self.ligar_escuta()
        w = Worker()
        w.atraso_s = lambda: 3.0
        self.s.ouvinte = w
        seen = []
        self.s.feixe.saude = lambda taxa, atraso_s, vivo, agora: seen.append(atraso_s) or []
        self.s._parada_em = time.monotonic() - since_parada_s
        self.s._escuta_saude_em = -math.inf
        with mock.patch.object(self.s.resumo, "amostra") as summary:
            self.s.tique()
        return seen, summary

    async def test_not_judged_during_the_grace_but_the_summary_keeps_the_raw_value(self):
        seen, summary = await self.judged_delay(1.0)
        self.assertEqual(seen, [0.0])
        self.assertEqual(summary.call_args[0][1], 3.0)

    async def test_judged_after_the_grace(self):
        seen, _ = await self.judged_delay(fs.TAXA_GRACA_S + 1)
        self.assertEqual(seen, [3.0])


class TestTravaNaConversa(Base2):
    async def test_trava_zera_o_roteamento_e_o_ocioso_reaplica(self):
        """A trava da conversa escreve os registradores do canal 0: o feixe de escuta tem de voltar no ocioso, mesmo
        que o alvo seja o mesmo de antes da trava."""
        self.ligar_escuta(theta=178.0)
        self.s._roteado = 178.0
        self.s.doa_trava = mock.Mock(travado=True)
        self.s._rotear_escuta(178.0)
        self.assertEqual(self.roteios, [])
        self.assertIsNone(self.s._roteado)
        self.s.doa_trava = mock.Mock(travado=False)
        self.s.feixe.quer_ligado(time.time())
        self.s.maestro.estado = "parada"
        self.s._escuta_avaliar(time.time())
        self.assertEqual(self.roteios, [178.0])


class TestConversationChannelWiring(Base2):
    """26/12: the opening of a conversation and music use channel 1 (conversation_channel.py)."""
    async def _abre(self, tocando, placa="xvf3800"):
        if placa == "xvf3800":
            self.ligar_escuta()

        self.perguntas = 0

        async def musica():
            self.perguntas += 1
            return tocando
        self.s._musica_agora = musica
        self.s._agir("conectar", {"wake_word": "friday"})
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    async def test_the_opening_bridges_and_then_channel_0(self):
        await self._abre(False)
        agora = time.monotonic()
        self.assertEqual(self.s.canal.pick(b"1", b"0", agora), b"1")
        self.assertEqual(self.s.canal.pick(b"1", b"0", agora + 5), b"0")

    async def test_music_at_the_opening_keeps_channel_1(self):
        await self._abre(True)
        self.assertEqual(self.s.canal.pick(b"1", b"0", time.monotonic() + 5), b"1")

    async def test_the_close_writes_one_journal_line_and_ends_the_choice(self):
        await self._abre(True)
        self.s.canal.pick(b"1", b"0", time.monotonic())
        with mock.patch("builtins.print") as saida:
            self.s._agir("desconectar", None)
        linhas = [c.args[0] for c in saida.call_args_list if "conversation_channel" in str(c.args[0])]
        self.assertEqual(linhas, ['{"conversation_channel": {"asr_s": 0.08, "conference_s": 0.0, "music": true}}'])

    async def test_the_jabra_asks_nothing_and_sends_its_only_channel(self):
        await self._abre(True, placa="jabra")
        self.assertEqual((self.perguntas, self.s.canal.conversation), (0, 0))

    async def test_the_end_of_the_lock_after_the_answer_and_the_90_s_ceiling_bridge(self):
        await self._abre(False)
        for acao in (lambda: self.s._agir("fim_da_resposta", None),):
            self.s.canal._bridge_until = 0.0
            self.s.doa_trava = mock.Mock(travado=True)
            self.s.doa_regra = mock.Mock()
            self.s.doa_regra.resposta_acabou.side_effect = lambda: setattr(self.s.doa_trava, "travado", False)
            acao()
            self.assertEqual(self.s.canal.pick(b"1", b"0", time.monotonic()), b"1")

    async def test_music_that_starts_during_her_answer(self):
        await self._abre(False)
        self.s.cfg["no_follow_up_while_music"] = False
        self.s._musica_agora = mock.AsyncMock(return_value=True)
        self.s.evento("ela_parou")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(self.s.canal.pick(b"1", b"0", time.monotonic() + 5), b"1")


class TestCapturaFiacao(Base2):
    def fonte(self):
        return inspect.getsource(fs.Satelite.captura)

    async def test_loop_so_envia_recolhe_e_funde(self):
        f = self.fonte()
        corpo = f.split("while True:", 1)[1]
        self.assertIn("ov.enviar(seq_q, conversa)", corpo)
        self.assertIn("fus.ouvir(ov.resultados())", corpo)
        self.assertIn("fus.fundir(seq_q, pred, voz)", corpo)
        self.assertLess(corpo.index("pred = notas_simples(palavra.predict(x))"), corpo.index("fus.fundir(seq_q, pred, voz)"))
        self.assertNotIn("ouvinte.enviar", corpo.replace("ov.enviar", ""))

    async def test_leitor_fila_intocado(self):
        self.assertIn("leitor = LeitorFila(ler, ao_ler, avisar=aviso)", self.fonte())
        self.assertIn("pcm, conversa, descartou = leitor.get()", self.fonte())

    async def test_loop_sem_registro_nem_payload_diretos(self):
        corpo = self.fonte().split("while True:", 1)[1]
        self.assertNotIn("registro_palavra.linha(", corpo)
        self.assertNotIn("payload_ativacao(", corpo)

    async def test_jabra_nao_entra_na_fusao(self):
        # fus é None sem o XVF: a chamada de fusão só roda com ela
        self.assertIn("if usa_escuta:", self.fonte())
        self.assertIsNone(self.s._fusao_ativa())


if __name__ == "__main__":
    unittest.main()


class TestTarefa13(Base2):
    """Tarefa 13: aviso de troca do portão de voz, captura de calibração, resumo da hora e linha diária do θL."""

    def avisos_gate(self):
        return [d for t, d in self.s.emissor.eventos if t == "aviso" and d.get("aviso") == "voice_gate_switched"]

    async def test_gate_aviso_so_quando_o_valor_muda(self):
        self.s.cfg["voice_gate"] = True
        self.s.ao_mudar_config(dict(self.s.cfg, voice_gate=False))
        self.assertEqual(self.avisos_gate(), [{"aviso": "voice_gate_switched", "on": False, "origin": "porta"}])
        self.s.emissor.eventos.clear()
        self.s.ao_mudar_config(dict(self.s.cfg, voice_gate=False, volume_pct=40))  # outra chave, mesmo valor
        self.assertEqual(self.avisos_gate(), [])

    async def test_gate_origem_vem_do_rotulo_da_mudanca(self):
        self.s.cfg["voice_gate"] = False
        self.s.ao_mudar_config(dict(self.s.cfg, voice_gate=True), origem="config")
        self.assertEqual(self.avisos_gate(), [{"aviso": "voice_gate_switched", "on": True, "origin": "config"}])

    async def test_calibracao_so_no_xvf(self):
        self.s.feixe = None  # MK1: sem canal 0
        resposta = self.s._efeitos_provisionamento([("calibracao_voz", None)], {"id": "c1", "ok": True})
        self.assertEqual((resposta["ok"], resposta["erro"]), (False, "sem a placa XVF3800"))
        self.assertIsNone(self.s._calibracao)

    async def test_calibracao_com_outra_em_curso_recusa(self):
        self.ligar_escuta()
        self.s._calibracao = []
        resposta = self.s._efeitos_provisionamento([("calibracao_voz", None)], {"id": "c1", "ok": True})
        self.assertEqual((resposta["ok"], resposta["erro"]), (False, "busy"))

    async def test_calibracao_junta_750_quadros_e_grava_uma_vez(self):
        self.ligar_escuta()
        self.s._efeitos_provisionamento([("calibracao_voz", None)], {"id": "c1", "ok": True})
        self.assertEqual(self.s._calibracao, [])
        with mock.patch.object(fs.threading, "Thread") as th:
            for i in range(749):
                self.s._calibracao_quadro(b"\x01\x00")
            self.assertEqual(th.call_count, 0)
            self.s._calibracao_quadro(b"\x02\x00")
        self.assertEqual(th.call_count, 1)
        self.assertEqual(th.call_args.kwargs["target"], self.s._gravar_calibracao)
        quadros = th.call_args.kwargs["args"][0]
        self.assertEqual(len(quadros), 750)
        self.assertEqual(quadros[-1], b"\x02\x00")
        self.assertIsNone(self.s._calibracao)  # a captura fecha: um arquivo por pedido

    async def test_gravar_calibracao_escreve_wav_e_emite(self):
        import wave
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        caminho = os.path.join(tmp, "calibracao.wav")
        with mock.patch.object(fs, "CALIBRACAO", caminho):
            self.s._gravar_calibracao([b"\x01\x00" * 640] * 3)
        with wave.open(caminho, "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 16000))
            self.assertEqual(w.getnframes(), 640 * 3)
        self.assertIn(("calibracao", {"arquivo": caminho, "segundos": 60}), self.s.emissor.eventos)

    async def test_gravar_calibracao_leva_o_comodo_so_quando_conhecido(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        caminho = os.path.join(tmp, "calibracao.wav")
        self.s.cfg["comodo"] = "Sala de teste"
        with mock.patch.object(fs, "CALIBRACAO", caminho):
            self.s._gravar_calibracao([b"\x01\x00" * 640])
        self.assertIn(("calibracao", {"arquivo": caminho, "segundos": 60, "device": "Sala de teste"}),
                      self.s.emissor.eventos)

    async def test_a_calibration_cancelled_by_a_conversation_gives_a_notice_with_the_reason(self):
        self.ligar_escuta()
        self.s.cfg["comodo"] = "Sala de teste"
        self.s._calibracao = [b"\x01\x00"] * 10
        self.s._agir("conectar", None)
        self.s._agir("conectar", None)  # nothing left to cancel
        self.assertEqual([d for t, d in self.s.emissor.eventos if d.get("aviso") == "calibration_refused"],
                         [{"aviso": "calibration_refused", "reason": "conversation", "device": "Sala de teste"}])

    async def test_conversa_aborta_a_captura_com_uma_linha(self):
        self.ligar_escuta()
        self.s._calibracao = [b"\x01\x00"] * 10
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.s._agir("conectar", None)
        self.assertIsNone(self.s._calibracao)
        self.assertEqual(buf.getvalue().count("calibracao"), 1)
        self.assertNotIn(("calibracao", None), self.s.emissor.eventos)

    async def test_virada_da_hora_imprime_um_resumo(self):
        self.ligar_escuta()
        self.s._hora_chave = (2026, 339, 9)
        with mock.patch.object(fs.threading, "Thread") as th:
            self.s._checar_hora(time.struct_time((2026, 12, 5, 10, 0, 0, 5, 339, -1)))
            self.s._checar_hora(time.struct_time((2026, 12, 5, 10, 30, 0, 5, 339, -1)))
        self.assertEqual(th.call_count, 1)  # uma vez por hora, não a cada tique
        self.assertEqual(th.call_args.kwargs["args"][0]["listen_hour"]["listen_on_min"], 0.0)

    async def test_imprimir_resumo_traz_throttled(self):
        self.ligar_escuta()
        buf = io.StringIO()
        snap = self.s.resumo.fechar(None)
        with mock.patch.object(fs.resumo_hora, "ler_throttled", return_value="0x50005"), \
                contextlib.redirect_stdout(buf):
            self.s._imprimir_resumo_hora(snap)
        linha = buf.getvalue().strip()
        self.assertIn('"listen_hour"', linha)
        self.assertIn('"throttled": "0x50005"', linha)

    async def test_linha_diaria_do_theta(self):
        self.ligar_escuta()
        buf = io.StringIO()
        with mock.patch.object(fs.escuta, "aprender", return_value={"theta_deg": 178.0, "samples": 20}), \
                contextlib.redirect_stdout(buf):
            self.s._escuta_aprender(time.time(), time.monotonic())
        self.assertIn('"listen_direction": {"theta_deg": 178.0', buf.getvalue())


class TestTarefa13b(Base2):
    """Tarefa 13b: a conversa de palavra no XVF que não trava o feixe continua dirigida pela Pi (turn_mode
    "pi_unlocked"); com a trava, "pi"; com a chave desligada, a v0.4.6 de sempre."""

    def conectar_palavra(self, travou):
        self.ligar_escuta()
        self.s.feixe.quer_ligado(time.time())
        with mock.patch.object(self.s, "_travar_na_palavra", return_value=travou):
            self.s._agir("conectar", {"wake_word": "friday"})
        return F.conexoes[-1].dados

    def modos(self, buf):
        return [json.loads(l)["two_beam_mode"] for l in buf.getvalue().splitlines() if '"two_beam_mode"' in l]

    async def test_lock_failed_still_drives_turns_unlocked(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dados = self.conectar_palavra(travou=False)
        self.assertIs(dados["pi_turns"], True)
        self.assertEqual(dados["turn_mode"], "pi_unlocked")
        self.assertIs(self.s.maestro.pi_turns, True)
        self.assertTrue(self.s.dois_feixes)  # _comecar_dois_feixes
        modo = self.modos(buf)[-1]
        self.assertEqual((modo["mode"], modo["reason"]), ("pi_unlocked", "lock_failed"))

    async def test_lock_failed_with_setting_off_is_v046(self):
        self.s.cfg["pi_turns_without_lock"] = False
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dados = self.conectar_palavra(travou=False)
        self.assertNotIn("pi_turns", dados)
        self.assertNotIn("turn_mode", dados)
        self.assertIs(self.s.maestro.pi_turns, False)
        self.assertFalse(self.s.dois_feixes)
        self.assertEqual(self.modos(buf)[-1]["mode"], "v046")

    async def test_locked_conversation_sends_turn_mode_pi(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dados = self.conectar_palavra(travou=True)
        self.assertEqual(dados["turn_mode"], "pi")
        self.assertEqual(self.modos(buf)[-1]["mode"], "pi")

    async def test_whisper_and_no_word_unchanged(self):
        self.ligar_escuta()
        with mock.patch.object(self.s, "_travar_na_palavra", return_value=False) as trava:
            self.s._agir("conectar", {"whisper": True})
            dados_w = F.conexoes[-1].dados
            self.s._agir("conectar", None)
            dados_n = F.conexoes[-1].dados
        trava.assert_not_called()  # o sussurro e a conversa sem palavra nem tentam o feixe
        for d in (dados_w, dados_n):
            self.assertNotIn("turn_mode", d)
            self.assertNotIn("pi_turns", d)
        self.assertIs(self.s.maestro.pi_turns, False)

    async def test_jabra_unchanged(self):
        self.s.placa = "jabra"
        self.s.cfg["pi_turns_without_lock"] = True
        self.s._agir("conectar", {"wake_word": "friday"})
        dados = F.conexoes[-1].dados
        self.assertNotIn("turn_mode", dados)
        self.assertNotIn("pi_turns", dados)


class TestRodada2Notas(Base2):
    """Tarefa 13 (rev. 1): o máximo por feixe usa a nota crua; a razão da falha da trava vem da regra."""

    def modos(self, buf):
        return [json.loads(l)["two_beam_mode"] for l in buf.getvalue().splitlines() if '"two_beam_mode"' in l]

    def fundir_quadro(self, escuta_pred, auto_pred):
        fus = fusao.Fusao()
        fus.ouvir([(5, escuta_pred, 0.9)])
        pred, _, _ = fus.fundir(5, auto_pred, 0.2)
        return fus, pred

    async def test_feixe_de_escuta_lider_ainda_registra_o_cru_do_automatico(self):
        self.ligar_escuta(theta=178.0)
        self.s.feixe.quer_ligado(time.time())
        self.s.ouvinte = Worker()
        fus, pred = self.fundir_quadro({"friday": 0.8}, {"friday": 0.3})
        self.assertEqual(pred["friday"], 0.8)  # a fusão leva o do feixe de escuta
        self.s._registrar_notas(fus, pred)
        maximos = self.s.resumo.fechar(None)["listen_hour"]["max_score"]
        self.assertEqual(maximos["auto"]["friday"], 0.3)  # o cru do automático, não o 0.8 fundido
        self.assertEqual(maximos["listen"]["friday"], 0.8)

    async def test_feixe_de_escuta_desligado_so_registra_o_automatico(self):
        self.ligar_escuta(theta=178.0)  # sem quer_ligado: o feixe não está de fato ligado
        self.s.ouvinte = Worker()
        fus, pred = self.fundir_quadro({"friday": 0.8}, {"friday": 0.3})
        self.s._registrar_notas(fus, pred)
        maximos = self.s.resumo.fechar(None)["listen_hour"]["max_score"]
        self.assertEqual(maximos, {"auto": {"friday": 0.3}})

    async def test_sem_fusao_registra_o_automatico_do_quadro(self):
        self.ligar_escuta(theta=178.0)
        self.s._registrar_notas(None, {"friday": 0.4})
        self.assertEqual(self.s.resumo.fechar(None)["listen_hour"]["max_score"], {"auto": {"friday": 0.4}})

    async def test_razao_da_falha_da_trava_vem_da_regra(self):
        buf = io.StringIO()
        self.ligar_escuta()
        self.s.doa_regra = mock.Mock(ultima_decisao="board_busy")
        with mock.patch.object(self.s, "_travar_na_palavra", return_value=False), \
                contextlib.redirect_stdout(buf):
            self.s._agir("conectar", {"wake_word": "friday"})
        dados = F.conexoes[-1].dados
        self.assertEqual(dados["turn_mode"], "pi_unlocked")  # a oferta não muda
        modo = self.modos(buf)[-1]
        self.assertEqual((modo["mode"], modo["reason"]), ("pi_unlocked", "board_busy"))
