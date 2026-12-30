"""Ligação do programa (friday_satelite.py) com hardware e rede simulados — spec 2026-10-12.
cd /homeassistant/tools/satelite/programa && python3 -m unittest test_satelite_ligacao -v"""
import shutil
import array, asyncio, contextlib, io, json, os, sys, tempfile, time, types, unittest
from unittest import mock

import pcm_math  # noqa: F401 - the real pcm_math, bound before the fake numpy below; detectores imports it

# Módulos que só existem na Pi (ou que mexem em hardware) viram simulados SÓ durante o import do programa; depois
# os originais voltam, senão os outros testes da suíte (test_conexao, test_hardware) pegariam os simulados.
_SIMULADOS = ("numpy", "aiohttp", "openwakeword", "openwakeword.model", "openwakeword.vad", "hardware", "conexao",
              "porta_local", "friday_satelite", "whisper", "placa")
_ORIGINAIS = {n: sys.modules.get(n) for n in _SIMULADOS}
for nome in ("numpy", "aiohttp", "openwakeword", "openwakeword.model", "openwakeword.vad"):
    sys.modules.setdefault(nome, types.ModuleType(nome))
sys.modules["openwakeword.model"].Model = object
sys.modules["openwakeword.vad"].VAD = object


class Falsos:
    def __init__(self):
        self.escritas, self.sons, self.limpou, self.mensagens, self.conexoes = [], [], 0, [], []
        self.music, self.primed, self.mudo = [], False, []
        self.parou_ja, self.silenciadas, self.fechadas = 0, 0, 0
        self.luzes, self.cortes, self.falas_pessoa = [], 0, 0


F = Falsos()


class Mixer:
    def ler(self): return 4
    def escrever(self, k): F.escritas.append(k)


class MusicMixer:
    def __init__(self, card="USB", control="Music"): self.card = card
    def write(self, p): F.music.append(p)
    def prime(self): F.primed = True


class FineMixer:
    def __init__(self, card="USB", control="Fine"): self.card = card
    def write(self, db): pass
    def prime(self): pass


class AltoFalante:
    ultimo_envio = ultima_voz = None
    def tocar_wav(self, p): F.sons.append(os.path.basename(p))
    def tocar_pcm48(self, b): pass
    def limpar(self): F.limpou += 1
    def parar_ja(self): F.parou_ja += 1


class ControleMudo:
    def aplicar(self, mudo): F.mudo.append(mudo); return True


class Anel:
    def __init__(self, detector=None): pass
    def mostrar(self, nome, mudo=False): F.luzes.append((nome, mudo))


class Conexao:
    def __init__(self, endereco, dados, ao_evento, ao_audio):
        self.dados, self.enviados = dados, []
        F.conexoes.append(self)
    def enviar(self, pcm): self.enviados.append(pcm)
    def enviar_silencio(self, segundos=1.5): pass
    def enviar_mensagem(self, tipo, dados):
        F.mensagens.append((tipo, dados)); return True
    def silenciar(self): F.silenciadas += 1
    def cortar_fala(self): F.cortes += 1
    def pessoa_falou(self): F.falas_pessoa += 1
    def segurar_audio(self): self.passos = getattr(self, "passos", []) + ["segurar"]
    def soltar_audio(self, enviar): self.passos = getattr(self, "passos", []) + [f"soltar:{enviar}"]
    async def abrir(self): pass
    async def fechar(self): F.fechadas += 1


hw = types.ModuleType("hardware")
hw.AltoFalante, hw.Anel, hw.Mixer, hw.MusicMixer = AltoFalante, Anel, Mixer, MusicMixer
hw.FineMixer = FineMixer
hw.ControleMudo = ControleMudo
hw.Botao = hw.Captura = hw.CapturaDupla = hw.TeclasVolume = object
sys.modules["hardware"] = hw
cx = types.ModuleType("conexao")
cx.ConexaoFriday = Conexao
sys.modules["conexao"] = cx
wh = types.ModuleType("whisper")  # o real exige numpy; aqui só a assinatura (spec 2026-10-20)
wh.whisper_ratio_db = wh.noise_floor_rms = lambda *a, **k: None
sys.modules["whisper"] = wh
pl = types.ModuleType("porta_local")
sys.modules["porta_local"] = pl

sys.modules.pop("placa", None)  # a fresh one binds to the simulated hardware; the original comes back below
import friday_satelite as fs  # noqa: E402

for _n, _m in _ORIGINAIS.items():
    if _m is None:
        sys.modules.pop(_n, None)
    else:
        sys.modules[_n] = _m


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        global F
        F.__init__()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p = mock.patch.multiple(fs, CFG=os.path.join(self.d, "config.json"), ID=os.path.join(self.d, "id"),
                                     TIMERS=os.path.join(self.d, "estado", "timers.json"), SONS=self.d,
                                     ANUNCIOS=os.path.join(self.d, "anuncios"), TIMER_VOZ=os.path.join(self.d, "timer_voz"),
                                     TIMER_GENERICO=os.path.join(self.d, "timer_generico.wav"),
                                     PASTA_PLAYER_ANUNCIOS=os.path.join(self.d, "announce-player"))
        self.p.start()
        self.p_placa = mock.patch.object(fs.placa, "ler_placa", return_value="jabra")  # never the host's audio_board
        self.p_placa.start()
        import sons
        sons.gerar(self.d)
        # 17/11: os tons de fábrica são os da ElevenLabs; os gerados fazem o papel deles aqui
        for novo, gerado in (("inicio_elevenlabs.wav", "inicio_a.wav"), ("fim_elevenlabs_20261020.wav", "fim_a.wav"),
                             ("erro_b.wav", "erro_a.wav"), ("alarme_elevenlabs.wav", "alarme_a.wav"),
                             ("lembrete_elevenlabs.wav", "lembrete_a.wav")):
            if not os.path.exists(os.path.join(self.d, novo)):
                shutil.copy(os.path.join(self.d, gerado), os.path.join(self.d, novo))
        self.p_atraso = mock.patch.object(fs.Satelite, "ATRASO_FINO_S", 0)
        self.p_atraso.start()
        self.s = fs.Satelite(asyncio.get_running_loop())
        import cadastro
        self.s.vozes = cadastro.Vozes(os.path.join(self.d, "vozes"))  # never the Pi's /home/jose/vozes
        self.s.maestro.mudo = False  # a captura decidiria; aqui o microfone está liberado

    async def asyncTearDown(self):
        self.s._parar_alarme()
        self.p_atraso.stop()
        self.p_placa.stop()
        self.p.stop()


class TestDucking(Base):
    async def test_start_primes_and_restores_full_music_volume(self):
        self.assertTrue(F.primed)
        self.assertEqual(F.music[-1], 100)

    async def test_music_ducks_while_conversation_is_open_and_returns_after(self):
        self.s.maestro.estado = "ouvindo"
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 15)
        self.s.maestro.estado = "parada"
        for i in range(10, 60):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 100)

    async def test_the_music_plays_during_a_long_wait_and_is_low_before_her_voice(self):
        m, t = self.s.maestro, time.monotonic()
        self.s.alto.ultimo_envio = None
        now = [t]

        def level(seconds):
            for _ in range(int(seconds / 0.05)):
                now[0] += 0.05
                self.s.duck_tique(now[0])
            return F.music[-1]
        for name, value in (("palavra", None), ("conectou", None), ("fala_comecou", None), ("fala_parou", None),
                            ("cerebro_pendente", 1)):
            m.evento(name, now[0], value)
        self.assertEqual(level(5), 15)
        for sentence in range(2):
            m.evento("wait_sentence", now[0])
            self.assertEqual(level(0.4), 15)
            m.evento("ela_comecou", now[0])
            self.assertEqual(level(2), 15)
            m.evento("ela_parou", now[0])
            self.assertEqual(level(20), 100)
        m.evento("cerebro_pendente", now[0], 0)
        self.assertEqual(level(0.5), 15)  # her voice comes about 1 s after it
        m.evento("ela_comecou", now[0])
        self.assertEqual(level(3), 15)

    async def test_shutdown_restores_music_lowered_by_a_conversation(self):
        self.s.maestro.estado = "ouvindo"
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 15)
        self.s.encerrar()
        self.assertEqual(F.music[-1], 100)

    async def test_shutdown_with_ducking_off_leaves_the_music_alone(self):
        self.s.ao_mudar_config(dict(self.s.cfg, music_duck_percent=0))
        n = len(F.music)
        self.s.maestro.estado = "ouvindo"
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.s.encerrar()
        self.assertEqual(F.music[n:], [])

    async def test_hot_config_changes_duck_level(self):
        self.s.ao_mudar_config(dict(self.s.cfg, music_duck_percent=5))
        self.s.maestro.estado = "ouvindo"
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 5)


class TestSaveFailureKeepsThePreviousFiles(unittest.IsolatedAsyncioTestCase):
    """Desk-check B4: a failure to save leaves the verifier, the recordings and the enrolment as they were."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = t.name
        self.vozes = fs.cadastro.Vozes(os.path.join(self.d, "vozes"))
        pasta = self.vozes.pasta_nova("bia", fs.datetime.datetime(2026, 12, 1))
        self._gravacao(pasta, b"antiga")
        self.vozes.aprovar("bia", "Bia", pasta, {"aceitas": 9}, fs.datetime.datetime(2026, 12, 1),
                           {"friday": {"aceitas": 9}})
        self.ficha = self._ler("vozes", "bia", "cadastro.json")
        self.verificador = os.path.join(self.d, "friday_verificador.pkl")
        self.corpos = []

    def _gravacao(self, pasta, conteudo):
        os.makedirs(pasta)
        for nome, dados in (("sessao.wav", conteudo), ("marcas.json", b"[]")):
            with open(os.path.join(pasta, nome), "wb") as f:
                f.write(dados)

    def _ler(self, *partes):
        with open(os.path.join(self.d, *partes), "rb") as f:
            return f.read()

    async def _fim(self):
        pasta = self.vozes.pasta_nova("bia", fs.datetime.datetime(2026, 12, 2))
        self._gravacao(pasta, b"nova")
        tmp = os.path.join(self.d, ".verificador-friday-x.pkl")
        with open(tmp, "w") as f:
            f.write("novo")

        async def avisar(corpo):
            self.corpos.append(corpo)

        s = types.SimpleNamespace(vozes=self.vozes, cfg={}, _avisar_bot=avisar,
                                  emissor=types.SimpleNamespace(emitir=lambda *a: None),
                                  ao_mudar_config=lambda *a, **k: None)
        resultado = [{"palavra": "friday", "aprovado": True, "modelo_tmp": tmp, "numeros": {}, "limiar_palavra": 0.5}]
        with mock.patch.object(fs.pw, "verificador_de", lambda palavra: self.verificador), \
                mock.patch.object(fs.cfgmod, "validar_mudancas", lambda cfg, mud: {}), \
                mock.patch.object(fs.cfgmod, "gravar", side_effect=OSError(28, "No space left")), \
                mock.patch("builtins.print"):
            fs.Satelite._fim_do_treino(s, "bia", "Bia", pasta, resultado)
            await asyncio.sleep(0)
        self.assertFalse(os.path.exists(tmp))

    async def test_every_file_goes_back(self):
        with open(self.verificador, "w") as f:
            f.write("antigo")
        await self._fim()
        self.assertEqual(self._ler("friday_verificador.pkl"), b"antigo")
        self.assertEqual(self._ler("vozes", "bia", "atual", "sessao.wav"), b"antiga")
        self.assertEqual(self._ler("vozes", "bia", "cadastro.json"), self.ficha)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "vozes", "bia"))), ["atual", "cadastro.json"])
        self.assertFalse(self.corpos[0]["aprovado"])
        self.assertEqual(self.corpos[0]["motivo"], "não consegui guardar o que aprendi; é só pedir de novo")
        self.assertFalse(self.vozes.ocupado)

    async def test_the_word_always_has_a_verifier_on_the_card(self):
        """A power cut in the middle of the change must not leave the word with no verifier."""
        with open(self.verificador, "w") as f:
            f.write("antigo")
        trocar, viu = os.replace, []

        def troca(origem, destino):
            if destino == self.verificador:
                viu.append(os.path.exists(destino))
            trocar(origem, destino)

        with mock.patch.object(fs.os, "replace", troca):
            await self._fim()
        self.assertEqual(viu, [True, True])  # the new one goes in, the previous one comes back
        self.assertEqual(os.listdir(self.d).count("friday_verificador.pkl.anterior"), 0)

    async def test_without_a_previous_verifier_none_stays(self):
        await self._fim()
        self.assertFalse(os.path.exists(self.verificador))


class TestResultadoDizQuemFalta(unittest.IsolatedAsyncioTestCase):
    """Desk-check B8: a word that gets its first voice check can stop hearing a person who did not teach it."""

    async def _itens(self, cfg):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        vozes = fs.cadastro.Vozes(t.name)
        for ident, nome in (("ana", "Ana"), ("bia", "Bia")):
            pasta = vozes.pasta_nova(ident, fs.datetime.datetime(2026, 12, 1))
            os.makedirs(pasta)
            vozes.aprovar(ident, nome, pasta, {"aceitas": 9}, fs.datetime.datetime(2026, 12, 1),
                          {"friday": {"aceitas": 9}})
        corpos = []

        async def avisar(corpo):
            corpos.append(corpo)

        tmp = os.path.join(t.name, "tmp.pkl")
        open(tmp, "w").close()
        pasta = vozes.pasta_nova("bia", fs.datetime.datetime(2026, 12, 2))
        os.makedirs(pasta)
        s = types.SimpleNamespace(vozes=vozes, cfg=cfg, _avisar_bot=avisar, ao_mudar_config=lambda *a, **k: None,
                                  emissor=types.SimpleNamespace(emitir=lambda *a: None))
        resultado = [{"palavra": "sexta_feira", "aprovado": True, "modelo_tmp": tmp, "numeros": {}}]
        with mock.patch.object(fs.pw, "verificador_de", lambda palavra: os.path.join(t.name, "v.pkl")), \
                mock.patch.object(fs.pw, "mudancas_de_config", lambda cfg, a: {}), \
                mock.patch.object(fs.cfgmod, "validar_mudancas", lambda cfg, m: {}), \
                mock.patch.object(fs.cfgmod, "gravar"), mock.patch("builtins.print"):
            fs.Satelite._fim_do_treino(s, "bia", "Bia", pasta, resultado)
            await asyncio.sleep(0)
        return corpos[0]["palavras"]

    async def test_names_the_people_without_the_word_at_the_first_check(self):
        (item,) = await self._itens({"palavras_extras": [{"nome": "sexta_feira"}]})
        self.assertEqual((item["sem"], item["primeira"]), (["Ana"], True))

    async def test_a_word_that_already_had_a_check_still_names_them(self):
        (item,) = await self._itens({"palavras_extras": [{"nome": "sexta_feira", "verificador": "v.pkl"}]})
        self.assertEqual((item["sem"], item["primeira"]), (["Ana"], False))


class TestAprendizagemInterrompida(unittest.IsolatedAsyncioTestCase):
    """Desk-check B9: a restart in the middle of a voice learning deletes the recording and tells the person."""

    async def test_deletes_the_leftovers_and_returns_the_names(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        vozes = fs.cadastro.Vozes(os.path.join(t.name, "vozes"))
        pasta = vozes.pasta_nova("bia", fs.datetime.datetime(2026, 12, 1))
        os.makedirs(pasta)
        orfao, bom = os.path.join(t.name, ".verificador-friday-x.pkl"), os.path.join(t.name, "friday_verificador.pkl")
        troca = bom + ".anterior"  # a change that the restart cut
        for c in (orfao, bom, troca):
            open(c, "w").close()
        with mock.patch.object(fs.pw, "MODELOS", t.name), mock.patch("builtins.print"):
            nomes = fs.Satelite._limpar_aprendizagem_interrompida(types.SimpleNamespace(vozes=vozes))
        self.assertEqual(nomes, ["Bia"])
        self.assertFalse(os.path.exists(pasta) or os.path.exists(orfao) or os.path.exists(troca))
        self.assertTrue(os.path.exists(bom))

    async def test_a_restart_while_the_result_is_saved_puts_the_old_one_back(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        vozes = fs.cadastro.Vozes(os.path.join(t.name, "vozes"))
        dia = fs.datetime.datetime
        for n in (1, 2):
            pasta = vozes.pasta_nova("bia", dia(2026, 12, n))
            os.makedirs(pasta)
            open(os.path.join(pasta, f"{n}.wav"), "w").close()
            if n == 1:
                vozes.aprovar("bia", "Bia", pasta, {"aceitas": 9}, dia(2026, 12, 1))
        verificador = os.path.join(t.name, "friday_verificador.pkl")
        for c, texto in ((verificador, "novo"), (verificador + ".anterior", "antigo")):
            with open(c, "w") as f:
                f.write(texto)
        vozes.guardar_copia("bia")
        fs.shutil.rmtree(os.path.join(vozes.raiz, "bia", "atual"))  # the power goes here, inside `aprovar`
        with mock.patch.object(fs.pw, "MODELOS", t.name), mock.patch("builtins.print"):
            nomes = fs.Satelite._limpar_aprendizagem_interrompida(types.SimpleNamespace(vozes=vozes))
        self.assertEqual(nomes, ["Bia"])
        self.assertEqual(os.listdir(os.path.join(vozes.raiz, "bia", "atual")), ["1.wav"])
        self.assertEqual(sorted(os.listdir(os.path.join(vozes.raiz, "bia"))), ["atual", "cadastro.json"])
        with open(verificador) as f:
            self.assertEqual(f.read(), "antigo")
        self.assertFalse(os.path.exists(verificador + ".anterior"))

    async def test_a_new_person_whose_first_result_was_cut_gets_one_notice(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        for passo in ("before", "after"):  # the recording is still in novo_*, or it already is the current one
            with self.subTest(passo), mock.patch.object(fs.pw, "MODELOS", t.name), mock.patch("builtins.print"):
                vozes = fs.cadastro.Vozes(os.path.join(t.name, passo))
                pasta = vozes.pasta_nova("ines", fs.datetime.datetime(2026, 12, 1))
                os.makedirs(pasta)
                vozes.anotar_nome(pasta, "Inês")
                vozes.guardar_copia("ines")
                if passo == "after":
                    os.rename(pasta, os.path.join(vozes.raiz, "ines", "atual"))
                nomes = fs.Satelite._limpar_aprendizagem_interrompida(types.SimpleNamespace(vozes=vozes))
                self.assertEqual(nomes, ["Inês"])
                self.assertEqual((vozes.listar(), os.listdir(os.path.join(vozes.raiz, "ines"))), ([], []))

    async def _avisar(self, respostas, esperas=(0, 0, 0, 0)):
        corpos = []

        async def avisar_bot(corpo, prazo_s):
            self.assertGreaterEqual(prazo_s, 120)  # a slow answer is not a lost one: no second message
            corpos.append(corpo)
            return respostas.pop(0)

        await fs.Satelite._avisar_interrompidas(types.SimpleNamespace(_avisar_bot=avisar_bot), ["Bia"], esperas)
        return corpos

    async def test_tries_again_until_the_server_takes_it(self):
        corpos = await self._avisar(["ClientConnectorError", 503, 200, 200])
        self.assertEqual(len(corpos), 3)
        self.assertEqual((corpos[0]["tipo"], corpos[0]["nome"], corpos[0]["aprovado"]), ("cadastro_voz", "Bia", False))
        self.assertEqual(corpos[0]["motivo"], "reiniciei antes de terminar de aprender; é só pedir de novo")

    async def test_stops_at_a_refusal_and_after_the_last_wait(self):
        self.assertEqual(len(await self._avisar([401, 200])), 1)
        self.assertEqual(len(await self._avisar(["TimeoutError"] * 4)), 4)


class TestTreinoUsaAPaciencia(unittest.TestCase):
    """Desk-check B5: the test of a word uses the patience that the detector of the house uses."""

    def test_the_training_of_each_word_gets_its_patience(self):
        pedidos, fim = [], []

        def rodar(cmd, **kw):
            pedidos.append(json.loads(cmd[-1]))
            return types.SimpleNamespace(returncode=1, stdout="", stderr="")

        s = types.SimpleNamespace(
            cfg={"limiar_voz_palavra": 0.6, "palavras_extras": [
                {"nome": "sexta_feira", "arquivo": "x.onnx", "limiar": 0.5, "modo": "ativa", "paciencia": 2}]},
            vozes=types.SimpleNamespace(listar=lambda: []), _buscar_baseline=lambda: None,
            _agente=lambda *a: {"ok": False}, _fim_do_treino=None,
            loop=types.SimpleNamespace(call_soon_threadsafe=lambda *a: fim.extend(a[-1])))
        with mock.patch.object(fs.subprocess, "run", rodar), mock.patch.object(fs.shutil, "rmtree"), \
                mock.patch("builtins.print"):
            fs.Satelite._treinar(s, "bia", "Bia", "pasta", ["friday", "sexta_feira"])
        self.assertEqual([(p["palavra"], p["paciencia"]) for p in pedidos], [("friday", 1), ("sexta_feira", 2)])
        self.assertEqual({r["motivo"] for r in fim}, {"algo falhou enquanto eu aprendia; é só pedir de novo"})


class TestSaidaLimpa(unittest.TestCase):
    """18/12: `principal()` needs the whole board to run, so the wiring is checked in its source: SIGTERM stops the
    loop, and the music is restored before anything that can hang (the disputa close)."""

    def test_sigterm_stops_the_loop_and_restores_music_first(self):
        import inspect
        src = inspect.getsource(fs.principal)
        self.assertIn("signal.SIGTERM", src)
        self.assertIn("parar.is_set()", src)
        self.assertLess(src.index("s.encerrar()"), src.index("s.disputa.fechar()"))

    def test_the_announcement_player_starts_after_the_port_and_closes_at_the_exit(self):
        import inspect
        src = inspect.getsource(fs.principal)
        self.assertIn("announce_token_fn=s.player.token", src)
        self.assertIn("anuncio_tem_fn=s.maestro.anuncio_conhecido", src)
        self.assertLess(src.index("porta_local.iniciar"), src.index("s.player.start()"))
        self.assertLess(src.index("s.encerrar()"), src.index("s.player.close()"))


class TestMusicTolerantWake(Base):
    """27/11 (music_wake.py): the poller feeds Playback; the capture loop sets the verifiers aside before predict and
    uses the relaxed voice gate for every word."""
    async def test_poller_feeds_playback_only_when_enabled(self):
        self.s.placa = "jabra"
        async def tocando():
            return True
        self.s._musica_agora = tocando
        with mock.patch.object(fs.music_wake, "POLL_S", 0.01):
            t = asyncio.ensure_future(self.s.laco_musica())
            await asyncio.sleep(0.05)
            self.assertTrue(self.s.reproducao.active(time.monotonic(), 0))
            self.s.reproducao = fs.music_wake.Playback()
            self.s.cfg["music_relaxed_wake"] = False
            await asyncio.sleep(0.05)
            t.cancel()
        self.assertFalse(self.s.reproducao.active(time.monotonic(), 0))

    async def test_capture_loop_wiring(self):
        import inspect
        fonte = inspect.getsource(fs.Satelite.captura)
        self.assertLess(fonte.index("desvio.set(palavra, com_musica)"), fonte.index("pred = notas_simples(palavra.predict(x))"))
        self.assertIn("dp.limiar, dp.limiar_voz = self.cfg[\"limiar_palavra\"], limiar_voz_q", fonte)
        self.assertIn("det.limiar, det.limiar_voz = e[\"limiar\"], voz_da(nome_e)", fonte)
        self.assertLess(fonte.index("desvio.judge(palavra, pred,"), fonte.index("dp.limiar_voz = voz_da(\"friday\")"))
        self.assertIn("desvio.forget()", fonte)
        self.assertNotIn("registro_palavra.linha(", fonte.split("while True:", 1)[1])
        self.assertNotIn("payload_ativacao(", fonte.split("while True:", 1)[1])


class TestMudoESonsTurno(Base):
    async def test_mudo_pela_porta_aplica_so_quando_muda(self):
        self.s.ao_mudar_config(dict(self.s.cfg, mudo=True))
        self.s.ao_mudar_config(dict(self.s.cfg, mudo=True))
        self.s.ao_mudar_config(dict(self.s.cfg, mudo=False))
        self.assertEqual(F.mudo, [True, False])

    async def test_arranque_restaura_o_ultimo_mudo_gravado(self):
        self.s.cfg["mudo"] = True
        self.s._aplicar_mudo(inicial=True)
        self.assertEqual(F.mudo, [True])

    async def test_arranque_sem_mudo_nao_escreve_na_captura(self):
        self.s.cfg["mudo"] = False
        self.s._aplicar_mudo(inicial=True)
        self.assertEqual(F.mudo, [])  # antes da Task 13 nada era escrito no arranque

    async def test_aplicar_mudo_fora_do_arranque_continua_escrevendo(self):
        self.s.cfg["mudo"] = False
        self.s._aplicar_mudo()
        self.assertEqual(F.mudo, [False])

    async def test_sons_turno_falso_pula_inicio_e_fim_mas_nao_o_erro(self):
        self.s.cfg["sons_turno"] = False
        for n in ("inicio", "fim", "erro"):
            self.s._agir("som", n)
        self.assertEqual(F.sons, ["erro_b.wav"])

    async def test_som_de_erro_pisca_o_anel(self):  # spec 2026-11-21
        vistos = []
        self.s.anel = types.SimpleNamespace(flash_error=lambda *a: vistos.append("flash"),
                                            show_maestro=lambda *a, **k: None)
        self.s._agir("som", "erro")
        self.assertEqual(vistos, ["flash"])
        self.assertEqual(F.sons, ["erro_b.wav"])
        self.s._agir("som", "fim")
        self.assertEqual(vistos, ["flash"])

    async def test_som_de_erro_pisca_mesmo_com_sons_de_turno_desligados(self):
        vistos = []
        self.s.cfg["sons_turno"] = False
        self.s.anel = types.SimpleNamespace(flash_error=lambda *a: vistos.append("flash"),
                                            show_maestro=lambda *a, **k: None)
        self.s._agir("som", "erro")
        self.assertEqual(vistos, ["flash"])

    async def test_padrao_toca_os_sons_de_turno(self):
        self.s._agir("som", "inicio"); self.s._agir("som", "fim")
        self.assertEqual(F.sons, ["inicio_elevenlabs.wav", "fim_elevenlabs_20261020.wav"])


class EmissorFalso:
    def __init__(self): self.eventos = []
    def emitir(self, tipo, dados): self.eventos.append((tipo, dados))


class TestComandos(Base):
    async def test_mudanca_de_volume_pela_voz_emite_config_com_origem_voz(self):
        self.s.emissor = EmissorFalso()
        self.s._de_fora("comando", {"evento": "comando", "id": "c9", "acao": "volume", "numero": 7})
        self.assertIn(("config", {"mudancas": {"volume_pct": 64}, "origem": "voz"}), self.s.emissor.eventos)

    async def test_volume_change_shows_the_ring_bar(self):  # spec 2026-11-28
        vistos = []
        self.s.anel = types.SimpleNamespace(mostrar_volume=vistos.append, show_maestro=lambda *a, **k: None)
        self.s.emissor = EmissorFalso()
        self.s._de_fora("comando", {"evento": "comando", "id": "c9", "acao": "volume", "numero": 7})
        self.assertEqual(vistos, [64])

    async def test_volume_pela_conversa_escreve_toca_bip_e_responde_com_o_id(self):
        self.s.maestro.evento("palavra", 0.0)
        self.s._agir("conectar", None)
        self.s._de_fora("comando", {"evento": "comando", "id": "c9", "acao": "volume", "numero": 7})
        self.assertEqual(F.escritas[-1], 7)
        self.assertIn("volume_a.wav", F.sons)
        self.assertEqual(F.mensagens[-1][0], "resposta")
        self.assertEqual((F.mensagens[-1][1]["id"], F.mensagens[-1][1]["posicao"]), ("c9", 7))

    async def test_update_pending_pela_porta_liga_o_anel_e_aparece_no_estado(self):
        self.assertFalse(self.s.estado_publico()["update_pendente"])
        r = self.s.comando_porta({"acao": "update_pending", "ligado": True})
        self.assertEqual((r["ok"], r["ligado"]), (True, True))
        self.assertTrue(self.s.anel.pendente)
        self.assertTrue(self.s.estado_publico()["update_pendente"])
        self.s.comando_porta({"acao": "update_pending", "ligado": False})
        self.assertFalse(self.s.estado_publico()["update_pendente"])
        self.assertFalse(self.s.comando_porta({"acao": "update_pending", "ligado": "x"})["ok"])

    async def test_server_down_reaches_the_ring(self):
        import io, contextlib
        vistos = []
        self.s.anel = types.SimpleNamespace(set_server_down=vistos.append)
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            for on in (True, True, False):
                self.s.comando_porta({"acao": "server_down", "on": on})
        self.assertEqual(vistos, [True, True, False])
        linhas = [l for l in saida.getvalue().splitlines() if "server_down" in l]
        self.assertEqual(len(linhas), 2)

    async def test_system_error_reaches_the_ring(self):
        vistos = []
        self.s.anel = types.SimpleNamespace(set_system_error=vistos.append)
        for on in (True, False):
            self.s.comando_porta({"acao": "system_error", "on": on})
        self.assertEqual(vistos, [True, False])

    async def test_ring_redraw_reaches_the_ring(self):
        vistos = []
        self.s.anel = types.SimpleNamespace(redraw=lambda: vistos.append(True))
        self.assertTrue(self.s.comando_porta({"acao": "ring_redraw"})["ok"])
        self.assertEqual(vistos, [True])

    async def test_status_says_whether_the_system_error_light_is_asked(self):
        """friday-error-light leaves the ring alone when the program already shows this error."""
        self.assertFalse(self.s.estado_publico()["system_error"])
        self.s.comando_porta({"acao": "system_error", "on": True})
        self.assertTrue(self.s.estado_publico()["system_error"])

    async def test_updating_from_outside_stops_the_wake_words_and_logs_once(self):
        import io, contextlib
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            for _ in range(2):
                self.s.comando_porta({"acao": "ring", "state": "updating"})
            self.assertTrue(self.s.maestro.updating_block)
            self.s.evento("palavra", {"wake_word": "friday"})
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(F.conexoes, [])
        self.assertEqual(saida.getvalue().count("wake_words_off"), 1)
        self.s.comando_porta({"acao": "ring", "state": "off"})
        self.assertFalse(self.s.maestro.updating_block)

    async def test_a_preview_of_updating_blocks_nothing(self):
        self.s.comando_porta({"acao": "ring", "state": "updating", "preview": True})
        self.assertFalse(self.s.maestro.updating_block)

    async def test_capture_scores_no_word_while_updating(self):
        """Nothing scored: no activation, no missed and no refused word is recorded."""
        import inspect
        fonte = inspect.getsource(fs.Satelite.captura)
        skip = fonte.index("if self.microfone_aberto or cad or self.maestro.updating_block:")
        self.assertLess(skip, fonte.index("pred = notas_simples(palavra.predict(x))"))

    async def test_status_publishes_the_capture_rate(self):
        """Task 5 (xvf3800-support): `captura_taxa` (3 casas) e `captura_idade_s` (monotônico, revisão I5) no /status; None até a 1ª janela."""
        e = self.s.estado_publico()
        self.assertIsNone(e["captura_taxa"])
        self.assertIsNone(e["captura_idade_s"])
        t0 = 100.0
        for i in range(70):  # 11,2 s a tempo real, pedaços de 2560 amostras
            self.s.taxa_captura.alimentar(2560, t0 + i * 0.16)
        e = self.s.estado_publico()
        self.assertEqual(e["captura_taxa"], round(self.s.taxa_captura.atual(), 3))
        self.assertAlmostEqual(e["captura_taxa"], 1.0, delta=0.01)
        self.assertIsInstance(e["captura_idade_s"], float)

    async def test_status_publishes_capture_drops(self):
        """01/12 (satellite-capture-realtime): `captura_descartes` no /status; 0 até a fila da captura descartar algo."""
        self.assertEqual(self.s.estado_publico()["captura_descartes"], 0)
        self.s.descartes_captura = 3
        self.assertEqual(self.s.estado_publico()["captura_descartes"], 3)

    def test_captura_usa_o_canal_0_do_proprio_quadro_e_zera_o_modelo_no_descarte(self):
        """01/12 (review): o canal 0 vai pareado na fila; a inferência não relê `cap.conversa` (corrida com a leitura)."""
        src = open(fs.__file__).read()
        corpo = src.split("    def captura(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("pcm, conversa, descartou = leitor.get()", corpo)
        self.assertIn("saida = self.canal.pick(pcm, conversa, time.monotonic(), self.alto.ultima_voz)", corpo)
        loop = corpo.split("leitor = LeitorFila(", 1)[1]
        self.assertNotIn('getattr(cap, "conversa"', loop)
        ini = corpo.index("if descartou and limita_reset.deve_zerar(time.monotonic()):")
        self.assertIn("palavra.reset()", corpo[ini:ini + 200])  # zera só quando o limitador deixa
        self.assertIn("limita_reset = LimitaReset(5.0)", corpo)

    async def test_estado_publico_lista_as_palavras_carregadas(self):
        # a saúde do OTA (friday-ota-apply) exige palavra carregada: lista vazia até a captura criar o modelo
        self.assertEqual(self.s.estado_publico()["palavras_carregadas"], [])

        class Modelo:
            models = {"sexta_feira": 1, "friday": 1}
        self.s._modelo_palavra = Modelo()
        self.assertEqual(self.s.estado_publico()["palavras_carregadas"], ["friday", "sexta_feira"])

    async def test_timer_criado_vai_para_o_arquivo(self):
        self.s._agir("conectar", None)
        self.s._de_fora("comando", {"id": "c1", "acao": "timer_criar", "duracao_s": 600, "nome": "arroz"})
        with open(fs.TIMERS) as f:
            self.assertEqual(json.load(f)[0]["nome"], "arroz")


class TestTimers(Base):
    async def test_timer_vencido_toca_alarme_no_volume_de_alertas(self):
        self.s.timers.criar(1, "ovo", time.time() - 5)
        self.s.tique()
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.assertEqual(self.s.volume.posicao, 6)  # volume_alertas padrão
        await asyncio.sleep(0.05)
        self.assertIn("alarme_elevenlabs.wav", F.sons)
        self.s.evento("botao")
        self.assertEqual(self.s.volume.atual, self.s.volume.normal)
        self.assertGreaterEqual(F.limpou, 1)

    async def test_conversa_do_timer_vai_sem_pre_gravacao_e_com_o_timer(self):
        self.s.recentes.append(b"\x01" * 2560)
        self.s._agir("conectar", {"timer": {"id": "t1", "nome": "ovo", "duracao_s": 60}})
        c = F.conexoes[-1]
        self.assertEqual(c.dados["timer"]["nome"], "ovo")
        self.assertEqual(c.enviados, [])

    async def test_conversa_pela_palavra_leva_o_nome_e_a_pre_gravacao(self):  # 28/10
        self.s.recentes.append(b"\x01" * 2560)
        self.s._agir("conectar", {"wake_word": "sexta_feira"})
        c = F.conexoes[-1]
        self.assertEqual(c.dados["wake_word"], "sexta_feira")
        self.assertNotEqual(c.enviados, [])

    async def test_timers_da_pi_desligada_voltam(self):
        os.makedirs(os.path.dirname(fs.TIMERS), exist_ok=True)
        agora = time.time()
        with open(fs.TIMERS, "w") as f:
            json.dump([{"id": "a", "nome": "recente", "duracao_s": 60, "termino": agora - 60},
                       {"id": "b", "nome": "velho", "duracao_s": 60, "termino": agora - 3600},
                       {"id": "c", "nome": "ativo", "duracao_s": 60, "termino": agora + 600}], f)
        self.s.carregar_timers()
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.assertEqual([t["nome"] for t in self.s.estado_publico()["timers"]], ["ativo"])

    async def test_nao_atendido_avisa_o_add_on(self):
        avisos = []

        async def falso(t):
            avisos.append(t)
        self.s._avisar_nao_atendido = falso
        self.s._agir("aviso_nao_atendido", {"id": "t1"})
        await asyncio.sleep(0)
        self.assertEqual(avisos, [{"id": "t1"}])


class TestCampainha(Base):
    async def test_campainha_abre_entrega_no_volume_de_alertas(self):
        self.assertEqual(self.s.campainha("abcd1234"), "vou_abrir")
        c = F.conexoes[-1]
        self.assertEqual(c.dados["entrega"], "abcd1234")
        self.assertIn("lembrete_elevenlabs.wav", F.sons)
        self.assertTrue(self.s.volume.em_alerta)

    async def test_campainha_leva_o_tipo_ao_maestro(self):
        # 2026-12-18: o tipo da campainha chega ao maestro (o fechamento em si está em test_maestro)
        self.assertEqual(self.s.campainha("abcd1234", "lembrete"), "vou_abrir")
        self.assertTrue(self.s.maestro._lembrete)

    async def test_campainha_sem_tipo_segue_como_sempre(self):
        self.assertEqual(self.s.campainha("abcd1234"), "vou_abrir")
        self.assertFalse(self.s.maestro._lembrete)

    async def test_botao_na_entrega_avisa_o_bot(self):
        self.s.campainha("abcd1234")
        self.s.evento("conectou")
        self.s.evento("botao")
        self.assertIn(("atendida", {}), F.mensagens)


class TestContextoDaGravacao(Base):
    """Feature activation-context-audio: every kept clip gets a `contexto_` file next to it (contexto.py rules)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()  # the free-space floor reads the real filesystem: pin it
        livre = mock.patch.object(fs.ctxmod.shutil, "disk_usage", return_value=types.SimpleNamespace(free=10 ** 13))
        livre.start()
        self.addCleanup(livre.stop)

    def _grava(self, nome):
        self.s._gravar_com_contexto([b"\x01\x00" * 8], [b"\x02\x00" * 8], nome, [b"\x03\x00" * 16])

    async def test_rejeitada_ganha_contexto_ao_lado(self):
        nome = os.path.join(self.d, "ativacoes", "sem_voz_20261121_101010.wav")
        self._grava(nome)
        self.assertTrue(os.path.exists(nome))
        ctx = os.path.join(self.d, "ativacoes", "contexto_sem_voz_20261121_101010.wav")
        self.assertTrue(os.path.exists(ctx))
        self.assertGreater(os.path.getsize(ctx), 44)

    async def test_falha_ao_gravar_o_contexto_nao_deixa_arquivo_parcial(self):
        pasta = os.path.join(self.d, "ativacoes")
        nome = os.path.join(pasta, "sem_voz_20261121_101010.wav")
        ctx = os.path.join(pasta, "contexto_sem_voz_20261121_101010.wav")
        real = fs.Satelite._gravar_ativacao

        def disco_cheio(s_, antes, depois, caminho):
            if os.path.basename(caminho).startswith("contexto_"):
                os.makedirs(os.path.dirname(caminho), exist_ok=True)
                open(caminho, "wb").write(b"RIFF-partial")
                raise OSError(28, "No space left on device")
            return real(s_, antes, depois, caminho)

        with mock.patch.object(fs.Satelite, "_gravar_ativacao", disco_cheio):
            self._grava(nome)  # must not raise
        self.assertTrue(os.path.exists(nome))  # the clip itself is kept
        self.assertFalse(os.path.exists(ctx))

    async def test_ativada_de_qualquer_palavra_nao_ganha_contexto_no_escritor_central(self):
        """The detection branch writes it; the central writer must not race it, whatever the word."""
        for base in ("20261121_101010.wav", "sexta_feira_20261121_101010.wav", "qualquer_20261121_101010.wav"):
            nome = os.path.join(self.d, "ativacoes", base)
            self._grava(nome)
            self.assertTrue(os.path.exists(nome))
            self.assertFalse(os.path.exists(os.path.join(self.d, "ativacoes", "contexto_" + base)))

    async def test_contexto_na_deteccao_e_igual_para_toda_palavra(self):
        """Same call, same result for the principal word and an extra one: a context of the buffered audio, uncapped."""
        pasta = os.path.join(self.d, "ativacoes")
        self.s.contexto.extend([b"\x01\x00" * 8] * 3)
        for base in ("20261121_101010.wav", "sexta_feira_20261121_101011.wav", "qualquer_20261121_101012.wav"):
            self.s._contexto_da_ativacao(os.path.join(pasta, base)).join()
        got = sorted(os.listdir(pasta))
        self.assertEqual(got, ["contexto_20261121_101010.wav", "contexto_qualquer_20261121_101012.wav",
                               "contexto_sexta_feira_20261121_101011.wav"])
        sizes = {os.path.getsize(os.path.join(pasta, n)) for n in got}
        self.assertEqual(len(sizes), 1)

    async def test_os_dois_ramos_de_ativacao_usam_o_mesmo_ajudante(self):
        src = open(fs.__file__).read()
        self.assertEqual(src.count("self._contexto_da_ativacao("), 2)  # Friday branch + extra-word branch
        self.assertNotIn('"contexto_" + os.path.basename', src)  # no inline copy left

    async def test_erro_antes_da_escrita_nao_apaga_contexto_existente(self):
        pasta = os.path.join(self.d, "ativacoes")
        os.makedirs(pasta)
        ctx = os.path.join(pasta, "contexto_sem_voz_20261121_101010.wav")
        open(ctx, "wb").write(b"orig")
        with mock.patch.object(fs.ctxmod, "pode_gravar", side_effect=RuntimeError("boom")):
            self._grava(os.path.join(pasta, "sem_voz_20261121_101010.wav"))
        self.assertEqual(open(ctx, "rb").read(), b"orig")

    async def test_quase_so_o_clipe(self):
        nome = os.path.join(self.d, "ativacoes", "quase_20261121_101010.wav")
        self._grava(nome)
        self.assertTrue(os.path.exists(nome))
        self.assertFalse(os.path.exists(os.path.join(self.d, "ativacoes", "contexto_quase_20261121_101010.wav")))

    async def test_contexto_existente_da_ativada_nao_e_regravado(self):
        pasta = os.path.join(self.d, "ativacoes")
        os.makedirs(pasta)
        ctx = os.path.join(pasta, "contexto_20261121_101010.wav")
        open(ctx, "wb").write(b"orig")
        self._grava(os.path.join(pasta, "20261121_101010.wav"))
        self.assertEqual(open(ctx, "rb").read(), b"orig")


def _wav(caminho, segundos=0.02):
    import wave
    with wave.open(caminho, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
        w.writeframes(b"\x00\x00\x00\x00" * int(48000 * segundos))


class AnnouncementBase(Base):
    """Spec 2026-11-20: o anúncio da casa (campainha do satélite + fala já gravada em ANUNCIOS/<id>.wav)."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.pasta = fs.ANUNCIOS
        os.makedirs(self.pasta, exist_ok=True)
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 0.02))
        self.curto.start()  # os sons sintéticos duram ~0,3 s: o teste não espera isso

    async def asyncTearDown(self):
        self.curto.stop()
        self.s._parar_tarefa_anuncio()
        await super().asyncTearDown()

    def _fala(self, aid="abcd1234"):
        _wav(os.path.join(self.pasta, aid + ".wav"))
        return os.path.join(self.pasta, aid + ".wav")

    async def _acabar(self):
        t = self.s._anuncio_tarefa
        if t:
            await t

class TestAnuncio(AnnouncementBase):
    """Today's path: the file."""
    async def test_toca_a_campainha_sintetica_se_a_configurada_faltar_e_depois_a_fala(self):
        self._fala()
        self.assertFalse(os.path.exists(os.path.join(self.d, "anuncio_elevenlabs.wav")))
        self.assertEqual(self.s.anuncio("abcd1234"), "vou_tocar")
        self.assertEqual(self.s.maestro.estado, "anuncio")
        self.assertTrue(self.s.volume.em_alerta)
        await self._acabar()
        self.assertEqual(F.sons, ["anuncio_a.wav", "abcd1234.wav"])

    async def test_usa_a_campainha_configurada_quando_existe(self):
        _wav(os.path.join(self.d, "anuncio_elevenlabs.wav"))
        self._fala()
        self.s.anuncio("abcd1234")
        await self._acabar()
        self.assertEqual(F.sons, ["anuncio_elevenlabs.wav", "abcd1234.wav"])

    async def test_o_fim_devolve_o_maestro_a_parada_e_apaga_o_arquivo(self):
        arq = self._fala()
        self.s.anuncio("abcd1234")
        await self._acabar()
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertFalse(self.s.volume.em_alerta)
        self.assertFalse(os.path.exists(arq))

    async def test_fala_ausente_nao_prende_o_maestro(self):
        self.curto.stop()  # duração de verdade: o arquivo que falta é que quebra
        self.assertEqual(self.s.anuncio("abcd1234"), "vou_tocar")  # nenhum arquivo foi gravado
        await self._acabar()
        self.curto.start()
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(F.sons, [])  # nem a campainha toca sozinha

    async def test_wav_invalido_nao_prende_o_maestro(self):
        self.curto.stop()
        with open(os.path.join(self.pasta, "abcd1234.wav"), "wb") as f:
            f.write(b"RIFF quebrado")
        self.s.anuncio("abcd1234")
        await self._acabar()
        self.curto.start()
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(F.sons, [])

    async def test_segundo_anuncio_espera_na_fila_e_toca_depois(self):
        self._fala("abcd1234"); self._fala("efgh5678")
        self.assertEqual(self.s.anuncio("abcd1234"), "vou_tocar")
        self.assertEqual(self.s.anuncio("efgh5678"), "na_fila")
        await self._acabar()
        await self._acabar()  # o fim do primeiro já iniciou a tarefa do segundo
        self.assertEqual([x for x in F.sons if x.endswith("5678.wav") or x.endswith("1234.wav")],
                         ["abcd1234.wav", "efgh5678.wav"])
        self.assertEqual(self.s.maestro.estado, "parada")

    async def test_botao_corta_para_o_som_e_apaga(self):
        self.curto.stop()  # duração real: a tarefa fica dormindo enquanto o botão corta
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        arq = self._fala()
        self.s.anuncio("abcd1234")
        tarefa = self.s._anuncio_tarefa
        await asyncio.sleep(0)
        self.s.evento("botao")
        await asyncio.sleep(0)
        self.assertTrue(tarefa.cancelled())
        self.assertGreaterEqual(F.parou_ja, 1)
        self.assertFalse(os.path.exists(arq))
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertIsNone(self.s._anuncio_tarefa)

    async def test_palavra_ativa_corta_o_anuncio_e_abre_a_conversa(self):
        """A palavra ativa durante a fala: a tarefa cancela, o som para na hora, o arquivo some e a conversa abre."""
        self.curto.stop()
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        arq = self._fala()
        self.s.anuncio("abcd1234")
        tarefa = self.s._anuncio_tarefa
        await asyncio.sleep(0)
        parou = F.parou_ja
        self.s.evento("palavra")
        await asyncio.sleep(0)
        self.assertTrue(tarefa.cancelled())
        self.assertGreater(F.parou_ja, parou)
        self.assertFalse(os.path.exists(arq))
        self.assertIsNone(self.s._anuncio_tarefa)
        self.assertNotEqual(self.s.maestro.estado, "anuncio")
        self.assertTrue(F.conexoes)  # a conversa normal abriu

    async def test_musica_abaixa_no_anuncio_e_volta_no_fim(self):
        self._fala()
        self.s.anuncio("abcd1234")
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 15)
        await self._acabar()
        self.assertEqual(self.s.maestro.estado, "parada")
        for i in range(10, 80):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 100)

    async def test_musica_volta_depois_do_corte(self):
        self.curto.stop()
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        self._fala()
        self.s.anuncio("abcd1234")
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 15)
        self.s.evento("botao")
        for i in range(10, 80):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 100)

    async def test_nao_perturbe_no_recebimento_nao_deixa_o_arquivo(self):
        self._fala()
        self.s.maestro.nao_perturbe = True
        import io, contextlib
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.assertEqual(self.s.anuncio("abcd1234"), "calado")
        self.assertEqual(os.listdir(self.pasta), [])
        self.assertEqual(F.sons, [])
        self.assertIn({"anuncio": {"id": "abcd1234", "resultado": "calado"}},
                      [json.loads(l) for l in saida.getvalue().splitlines()])
        self.assertIsNone(self.s._anuncio_tarefa)

    async def test_chegou_velho_e_descartado_e_o_arquivo_some(self):
        """F6: o bot manda a idade (reenvio tardio); com 5 min ou mais não toca, não enfileira e apaga o WAV."""
        arq = self._fala()
        import io, contextlib
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.assertEqual(self.s.anuncio("abcd1234", idade_s=300), "expirado")
        self.assertFalse(os.path.exists(arq))
        self.assertEqual(F.sons, [])
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertIn({"anuncio": {"id": "abcd1234", "resultado": "expirado"}},
                      [json.loads(l) for l in saida.getvalue().splitlines()])

    async def test_resend_after_the_end_does_nothing(self):
        for dnd, answer in ((False, "na_fila"), (True, "calado")):
            with self.subTest(dnd=dnd):
                aid = "abcd1234" if not dnd else "efgh5678"
                F.sons.clear()
                self._fala(aid)
                self.s.maestro.nao_perturbe = dnd
                self.s.anuncio(aid)
                await self._acabar()
                sounds = list(F.sons)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(self.s.anuncio(aid), answer)
                self.assertIsNone(self.s._anuncio_tarefa)
                self.assertEqual(F.sons, sounds)
                self.assertEqual([line["anuncio"] for line in map(json.loads, out.getvalue().splitlines())], [aid])

    async def test_anuncio_apagar_remove_o_arquivo_e_ignora_ausente(self):
        arq = self._fala()
        self.s._agir("anuncio_apagar", "abcd1234")
        self.assertFalse(os.path.exists(arq))
        self.s._agir("anuncio_apagar", "abcd1234")  # já não existe: sem erro

    async def test_registrar_anuncio_vai_ao_journal(self):
        import io, contextlib
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.s._agir("registrar_anuncio", {"id": "abcd1234", "resultado": "expirado"})
        self.assertIn({"anuncio": {"id": "abcd1234", "resultado": "expirado"}},
                      [json.loads(l) for l in saida.getvalue().splitlines()])

    async def test_partida_apaga_wav_e_tmp_que_sobraram(self):
        for nome in ("velho123.wav", "velho123.tmp", "fica.txt"):
            with open(os.path.join(self.pasta, nome), "wb") as f:
                f.write(b"x")
        fs.Satelite(asyncio.get_running_loop())
        self.assertEqual(os.listdir(self.pasta), ["fica.txt"])

    async def test_partida_cria_a_pasta(self):
        shutil.rmtree(self.pasta)
        fs.Satelite(asyncio.get_running_loop())
        self.assertTrue(os.path.isdir(self.pasta))


class FakePlayer:
    """The announcement player: the test says when the stream starts and ends."""
    def __init__(self, order):
        self.running, self.order = True, order
        self.silenced, self.armed = [], 0
        self.started, self.ended = asyncio.Event(), asyncio.Event()
        self.start_timeouts, self.end_timeouts = [], []
        self.no_start = self.no_end = False  # answer "timed out" at once

    def arm(self):
        self.armed += 1
        self.order.append("arm")
        self.started.clear()
        self.ended.clear()

    async def wait_start(self, timeout):
        self.start_timeouts.append(timeout)
        if self.no_start:
            return False
        await self.started.wait()
        return True

    async def wait_end(self, timeout):
        self.end_timeouts.append(timeout)
        if self.no_end:
            return False
        await self.ended.wait()
        return True

    def silence(self, hold_s):
        self.silenced.append(hold_s)
        self.order.append(("silence", hold_s))


class TestSyncedAnnouncement(AnnouncementBase):
    """Spec 2026-12-23 §7.3: the sound comes from the stream or from the file, never from both."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.order = []
        self.player = self.s.player = FakePlayer(self.order)
        self.speech = self._fala()
        self.order_patch = mock.patch.object(AltoFalante, "tocar_wav",
                                             lambda _, p: (F.sons.append(os.path.basename(p)),
                                                           self.order.append("file")))
        self.order_patch.start()
        self.out = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.out)
        self.redirect.__enter__()

    async def asyncTearDown(self):
        self.redirect.__exit__(None, None, None)
        self.order_patch.stop()
        await super().asyncTearDown()

    def lines(self):
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def audio(self):
        return [(line["anuncio"], line["audio"]) for line in self.lines() if "audio" in line]

    def announce(self, aid="abcd1234"):  # a new id each time: an ended one is not played again
        answer = self.s.anuncio(aid, sync=True)
        self.task = self.s._anuncio_tarefa
        return answer

    async def test_stream_plays_and_the_file_does_not(self):
        self.assertEqual(self.announce(), "pronto")
        self.assertEqual(self.player.armed, 1)  # before the HTTP answer leaves
        self.player.started.set()
        await asyncio.sleep(0.01)
        self.assertEqual(self.s.maestro.estado, "anuncio")
        self.player.ended.set()
        await self._acabar()
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertFalse(os.path.exists(self.speech))
        self.assertEqual((F.sons, self.player.silenced), ([], []))  # an end that arrived leaves it alive
        self.assertEqual(self.player.start_timeouts, [4.0])
        self.assertEqual(self.audio(), [("abcd1234", "stream")])

    async def test_no_start_in_4_s_silences_the_player_then_plays_the_file(self):
        self.player.no_start = True
        self.announce()
        await self._acabar()
        self.assertEqual(self.order, ["arm", ("silence", 0.04 + 1), "file", "file"])
        self.assertEqual(F.sons, ["anuncio_a.wav", "abcd1234.wav"])
        self.assertEqual(self.audio(), [("abcd1234", "file")])
        self.assertEqual(self.s.maestro.estado, "parada")

    async def test_stream_that_arrives_late_is_not_heard_twice(self):
        self.curto.stop()
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        self.player.no_start = True
        self.announce()
        await asyncio.sleep(0.01)
        self.assertEqual(self.player.silenced, [61.0])  # the hold covers the whole file (chime + speech + 1)
        self.player.started.set()  # late
        self.player.ended.set()
        await asyncio.sleep(0.01)
        self.assertFalse(self.task.done())  # the file still decides the end
        self.assertEqual(self.s.maestro.estado, "anuncio")

    async def test_no_end_event_closes_at_chime_plus_speech_plus_5_s(self):
        self.player.no_end = True
        self.announce()
        self.player.started.set()
        await self._acabar()
        self.assertEqual(self.player.end_timeouts, [0.04 + 5])
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(F.sons, [])
        self.assertEqual(self.player.silenced, [5.0])  # it may still sound, and nothing cuts it at rest

    async def test_wake_word_silences_the_player_at_once(self):
        for aid, started in (("abcd1234", False), ("efgh5678", True)):
            with self.subTest(started=started):
                self._fala(aid)
                self.player.silenced.clear()
                self.assertEqual(self.announce(aid), "pronto")
                if started:
                    self.player.started.set()
                await asyncio.sleep(0.01)
                self.s.evento("palavra")
                self.assertEqual(self.player.silenced, [5.0])  # with no await in between
                await asyncio.sleep(0.01)
                self.assertTrue(self.task.cancelled())
                self.assertEqual(F.sons.count(aid + ".wav"), 0)
                self.assertNotEqual(self.s.maestro.estado, "anuncio")
                self.assertEqual(self.audio()[-1], (aid, "stream" if started else "cut"))
                self.s.evento("encerrar")
        self.assertEqual([audio for _, audio in self.audio()], ["cut", "stream"])  # one line each

    async def test_button_silences_the_player_at_once(self):
        self.announce()
        self.s.evento("botao")
        self.assertEqual(self.player.silenced, [5.0])
        await asyncio.sleep(0.01)
        self.assertEqual((F.sons, self.s.maestro.estado), ([], "parada"))
        self.assertEqual(self.audio(), [("abcd1234", "cut")])

    async def test_cut_of_a_file_before_it_starts_is_logged(self):
        self.assertEqual(self.s.anuncio("abcd1234"), "vou_tocar")
        self.s.evento("botao")  # the task of the file did not run yet
        await asyncio.sleep(0.01)
        self.assertEqual((F.sons, self.audio()), ([], [("abcd1234", "cut")]))

    async def test_a_wav_error_silences_the_player_before_the_rest(self):
        self.curto.stop()  # the real duration: the broken file is what fails
        end = self.s.evento

        def event(name, value=None):
            self.order.append(name)
            end(name, value)

        self.s.evento = event
        for aid, sync in (("abcd1234", True), ("efgh5678", False)):
            with self.subTest(sync=sync):
                with open(self._fala(aid), "wb") as f:
                    f.write(b"RIFF broken")
                self.order.clear()
                self.s.anuncio(aid, sync=sync)
                await self._acabar()
                self.assertEqual([x for x in self.order if x != "arm"], [("silence", 5.0), "anuncio_fim"])
                self.assertEqual((F.sons, self.s.maestro.estado), ([], "parada"))
        self.curto.start()
        self.assertEqual(self.audio(), [("abcd1234", "error"), ("efgh5678", "error")])

    async def test_a_failure_while_the_stream_plays_silences_the_player(self):
        async def broken(timeout):
            raise OSError("boom")
        self.player.wait_end = broken
        self.announce()
        self.player.started.set()
        await self._acabar()
        self.assertEqual((self.player.silenced, F.sons, self.s.maestro.estado), ([5.0], [], "parada"))

    async def test_cut_of_a_file_does_not_touch_the_player(self):
        self.curto.stop()
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        self.assertEqual(self.s.anuncio("abcd1234"), "vou_tocar")
        await asyncio.sleep(0.01)
        self.assertEqual(self.order, [("silence", 61.0), "file", "file"])  # never stream and file together
        self.s.evento("botao")
        self.assertEqual(self.player.silenced, [61.0])

    async def test_cut_of_the_fallback_file_keeps_the_hold(self):
        self.curto.stop()
        self.curto = mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 30.0))
        self.curto.start()
        self.player.no_start = True
        self.announce()
        await asyncio.sleep(0.01)
        self.s.evento("botao")
        self.assertEqual(self.player.silenced, [61.0])

    async def test_a_satellite_without_a_running_player_answers_as_today(self):
        self.player.running = False
        self.assertEqual(self.announce(), "vou_tocar")
        await self._acabar()
        self.assertEqual(F.sons, ["anuncio_a.wav", "abcd1234.wav"])
        self.assertEqual((self.player.armed, self.audio()), (0, [("abcd1234", "file")]))

    async def test_a_player_that_fails_leaves_todays_path(self):
        def broken():
            raise OSError("boom")
        self.player.arm = broken
        self.announce()
        await self._acabar()
        self.assertEqual(F.sons, ["anuncio_a.wav", "abcd1234.wav"])
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(sum("announce_player_error" in line for line in self.lines()), 1)

    async def test_a_missing_speech_file_does_not_hold_the_maestro(self):
        self.curto.stop()
        os.unlink(self.speech)
        self.announce()
        await self._acabar()
        self.curto.start()
        self.assertEqual((F.sons, self.s.maestro.estado), ([], "parada"))

    async def test_music_goes_down_while_waiting_and_comes_back(self):
        self.announce()
        t = time.monotonic()
        for i in range(10):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 15)
        self.player.started.set()
        self.player.ended.set()
        await self._acabar()
        for i in range(10, 80):
            self.s.duck_tique(t + i * 0.05)
        self.assertEqual(F.music[-1], 100)


class TestAnnouncePlayerSetup(Base):
    def build(self, address):
        with open(fs.CFG, "w") as f:
            json.dump({"endereco_friday": address} if address else {}, f)
        return fs.Satelite(asyncio.get_running_loop()).player

    async def test_server_is_the_host_of_the_gateway_on_port_8937(self):
        player = self.build("https://192.0.2.7:8765/")
        self.assertEqual(player.server, "192.0.2.7:8937")
        self.assertEqual(player.folder, fs.PASTA_PLAYER_ANUNCIOS)
        self.assertEqual(player.port, 8948)
        self.assertTrue(player.source.endswith(os.path.join("program", "bin", "friday-announce-player")))

    async def test_without_the_address_the_player_stays_off(self):
        player = self.build(None)
        self.assertIsNone(player.server)
        await player.start()
        self.assertFalse(player.running)


class TestVolumeDeFabrica(Base):
    """Primeira partida (sem volume na config) com uma leitura do aparelho fora da tabela de níveis."""
    async def test_out_of_range_mixer_reading_is_clamped(self):
        for lido, esperado in ((99, 100), (-1, 0)):
            if os.path.exists(fs.CFG):
                os.remove(fs.CFG)
            with mock.patch.object(Mixer, "ler", lambda _s, n=lido: n), \
                    mock.patch.object(fs.volume_inicial, "aplicar", return_value={}):
                s = fs.Satelite(asyncio.get_running_loop())
            self.assertEqual((s.volume.atual, s.cfg["volume_pct"]), (esperado, esperado), lido)
            s.volume.iniciar()


class TestVolumeFisico(Base):
    async def test_botao_mais_do_jabra_sincroniza_e_grava(self):
        self.s.volume.iniciar()
        self.s.apertou_volume(+1)
        self.assertEqual(F.escritas[-1], 5)
        self.s.volume.tique(time.monotonic() + 10)
        with open(fs.CFG) as f:
            self.assertEqual(json.load(f)["volume"], 5)

    async def test_put_config_muda_volume_e_alertas(self):
        novo = dict(self.s.cfg, volume=9, volume_pct=82, volume_alertas=8)
        self.s.ao_mudar_config(novo)
        self.assertEqual((F.escritas[-1], self.s.volume.alertas_numero), (9, 8))


class TestAlarmeMusical(Base):
    TM = {"id": "t9", "nome": "acordar", "duracao_s": 60, "termino": 0.0, "music": "Legião Urbana"}

    async def test_request_music_ok_ends_alarm_with_music(self):
        pedidos = []

        async def post(query):
            pedidos.append(query)
            return {"ok": True, "title": "Tempo Perdido"}
        self.s._post_musica = post
        self.s.evento("timer_venceu", self.TM)
        await asyncio.sleep(0.05)
        self.assertEqual(pedidos, ["Legião Urbana"])
        self.assertEqual(self.s.maestro.estado, "parada")

    async def test_request_music_failure_keeps_alarm_and_falls_back(self):
        async def post(query):
            raise OSError("VM fora")
        self.s._post_musica = post
        self.s.evento("timer_venceu", self.TM)
        await asyncio.sleep(0.05)
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.assertFalse(self.s.maestro.musical_alarm)

    async def test_request_music_not_ok_falls_back(self):
        async def post(query):
            return {"ok": False}
        self.s._post_musica = post
        self.s.evento("timer_venceu", self.TM)
        await asyncio.sleep(0.05)
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.assertFalse(self.s.maestro.musical_alarm)

    async def test_alarm_ramp_hot_change(self):
        self.s.cfg = dict(self.s.cfg, alarm_ramp_s=0)
        self.s.evento("timer_venceu", {"id": "a", "nome": None, "duracao_s": 5, "termino": 0.0})
        self.assertEqual(F.escritas[-1], 6)  # sem rampa: direto no volume de alertas
        self.s.evento("botao")
        F.escritas.clear()
        self.s.ao_mudar_config(dict(self.s.cfg, alarm_ramp_s=30))  # PUT /config, sem reinício
        self.s.evento("timer_venceu", {"id": "b", "nome": None, "duracao_s": 5, "termino": 0.0})
        self.assertEqual(F.escritas[-1], 1)  # agora o alarme começa na posição 1

    async def test_music_ramp_starts_only_when_configured(self):
        self.s.cfg = dict(self.s.cfg, alarm_ramp_s=0)
        n = len(F.music)
        self.s._agir("music_ramp", None)
        self.assertEqual(len(F.music), n)
        self.s.cfg = dict(self.s.cfg, alarm_ramp_s=30)
        self.s._agir("music_ramp", None)
        self.assertEqual(F.music[-1], 10)

class TestCancelarConversa(Base):
    async def test_cancelar_conversa_para_audio_avisa_e_fecha(self):
        # spec 2026-11-04: o vermelho para o som na hora, avisa o bot, silencia e fecha a conexão após 0,3 s
        class EmissorFalso:
            def __init__(self): self.eventos = []
            def emitir(self, tipo, dados): self.eventos.append((tipo, dados))
        self.s.emissor = EmissorFalso()
        self.s.evento("palavra")
        conexao = F.conexoes[-1]
        self.s.evento("botao", "vermelho")
        self.assertEqual(F.parou_ja, 1)
        self.assertEqual(F.silenciadas, 1)
        self.assertIn(("cancelar", {}), F.mensagens)
        self.assertIsNone(self.s.conexao)
        self.assertFalse(self.s.microfone_aberto)
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(F.sons[-1], "fim_elevenlabs_20261020.wav")  # os sons pedidos DEPOIS do cancelamento tocam normalmente
        self.assertEqual(F.fechadas, 0)  # ainda não: a mensagem precisa sair
        await asyncio.sleep(0.45)
        self.assertEqual(F.fechadas, 1)
        fechadas = [e for e in self.s.emissor.eventos if e == ("conversa", {"estado": "fechada"})]
        self.assertEqual(len(fechadas), 1)
        self.assertIsNotNone(conexao)

    async def test_vermelho_sem_conexao_aberta_nao_levanta(self):
        self.s.conexao = None
        self.s._agir("cancelar_conversa", None)   # Review Focus 2
        self.s._agir("desconectar", None)
        self.assertEqual(F.parou_ja, 1)


class TestContinuacaoMusicaEPausa(Base):
    async def test_musica_agora_falha_vira_false(self):
        async def falha(*a, **k):
            raise FileNotFoundError("sudo")
        with mock.patch.object(asyncio, "create_subprocess_exec", falha):
            self.assertIs(await self.s._musica_agora(), False)

        async def pendura(*a, **k):
            class P:
                returncode = None
                async def communicate(self_):
                    await asyncio.sleep(30)
                def kill(self_): pass
                async def wait(self_): return 0
            return P()
        self.s.sendspin_timeout_s = 0.1
        t0 = time.monotonic()
        with mock.patch.object(asyncio, "create_subprocess_exec", pendura):
            self.assertIs(await self.s._musica_agora(), False)
        self.assertLess(time.monotonic() - t0, 1.5)

    async def test_musica_agora_true_com_state_playing(self):
        async def toca(*a, **k):
            class P:
                returncode = 0
                async def communicate(self_): return b"state: playing\n", b""
            return P()
        with mock.patch.object(asyncio, "create_subprocess_exec", toca):
            self.assertIs(await self.s._musica_agora(), True)

    async def test_ela_comecou_agenda_consulta_de_musica(self):
        async def sim(): return True
        self.s._musica_agora = sim
        self.s.evento("palavra")
        self.s.evento("conectou")
        self.s.evento("ela_comecou")
        await asyncio.sleep(0.05)
        self.assertIs(self.s.maestro._musica_tocando, True)

    async def test_pausa_de_fim_de_fala_a_quente(self):
        self.assertEqual(fs.para_apos_de({}), 10)
        self.assertEqual(fs.para_apos_de({"end_of_speech_pause_s": 1.2}), 15)
        self.assertEqual(fs.para_apos_de({"end_of_speech_pause_s": 0.5}), 6)


class TestAnel(Base):
    async def test_luz_do_maestro_chega_ao_anel_como_estado(self):
        vistos = []
        self.s.anel = types.SimpleNamespace(show_maestro=lambda estado, direcao=None: vistos.append(estado))
        for nome in ("ouvindo", "cerebro", "nao_perturbe", "alarme", "parada"):
            self.s._agir("luz", nome)
        self.assertEqual(vistos, ["listen", "think", "dnd", "alarm", "off"])

    async def test_sem_xvf_o_anel_e_o_jabra_com_os_nomes_de_hoje(self):
        import ring
        self.assertIsInstance(self.s.anel, ring.JabraRing)

class TestProvisionamento(Base):
    async def test_ring_pela_porta_chega_ao_anel(self):
        vistos = []
        self.s.anel = types.SimpleNamespace(show=lambda estado, direcao=None: vistos.append(estado))
        r = self.s.comando_porta({"acao": "ring", "state": "setup"})
        self.assertTrue(r["ok"])
        self.assertEqual(vistos, ["setup"])

    async def test_play_phrases_toca_os_arquivos_que_existem(self):
        os.makedirs(os.path.join(self.d, "onboarding"))
        with open(os.path.join(self.d, "onboarding", "ready.wav"), "wb") as f:
            f.write(b"x")
        r = self.s.comando_porta({"acao": "play_phrases", "keys": ["ready", "nada"]})
        self.assertEqual(r["played"], 1)
        self.assertIn("ready.wav", F.sons)

    async def test_teste_da_palavra_ponta_a_ponta(self):
        emitidos = []
        self.s.emissor.emitir = lambda tipo, dados: emitidos.append((tipo, dados))
        r = self.s.comando_porta({"acao": "wake_word_test", "timeout_s": 30})
        self.assertTrue(r["ok"])
        self.assertEqual(self.s.maestro.estado, "teste_palavra")
        self.s.evento("palavra", {"wake_word": "friday"})
        self.s.evento("palavra", {"wake_word": "friday"})
        self.assertEqual(emitidos, [("onboarding", {"resultado": "wake_word_ok"})])
        self.assertEqual(self.s.maestro.estado, "parada")

    async def test_apresentacao_abre_conversa_com_presentation(self):
        fatos = {"areas": [{"id": "sala", "name": "Sala"}]}
        r = self.s.comando_porta({"acao": "open_presentation", "facts": fatos})
        self.assertTrue(r["ok"])
        self.assertEqual(F.conexoes[-1].dados["presentation"], fatos)

    async def test_timers_parar_stops_ringing_timers_and_answers_who(self):
        self.s.maestro.mudo = False
        self.s.maestro.evento("timer_venceu", 0.0, {"id": "t1", "nome": "arroz", "duracao_s": 60, "termino": 0.0})
        r = self.s.comando_porta({"acao": "timers_parar", "nome": "arroz"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["parados"], [{"id": "t1", "nome": "arroz"}])
        self.assertFalse(r["tocando"])
        self.assertEqual(self.s.maestro.estado, "parada")
        vazio = self.s.comando_porta({"acao": "timers_parar"})
        self.assertEqual((vazio["parados"], vazio["tocando"]), ([], False))

    async def test_timers_parar_under_the_button_mute_leaves_the_ring_alone(self):  # review I3
        self.s.maestro.mudo = False
        self.s.maestro.evento("timer_venceu", 0.0, {"id": "t1", "nome": "arroz", "duracao_s": 60, "termino": 0.0})
        self.s.arranque_do_anel()
        self.s.evento("mudo", True)  # the button muted the mic: nothing may be written to the Jabra
        n = len(F.luzes)
        r = self.s.comando_porta({"acao": "timers_parar"})
        self.assertTrue(r["ok"])
        self.assertEqual(len(F.luzes), n)

    def _voz(self, tid):
        os.makedirs(fs.TIMER_VOZ, exist_ok=True)
        with open(self.s.timer_voz_path(tid), "wb") as f:
            f.write(b"RIFF")

    async def test_cancel_deletes_the_timer_notice_file(self):
        r = self.s.comando_porta({"acao": "timer_criar", "duracao_s": 600, "nome": "arroz"})
        tid = r["timer"]["id"]
        self._voz(tid)
        self.assertTrue(self.s.timer_ativo(tid))
        self.s.comando_porta({"acao": "timer_cancelar", "timer_id": tid})
        self.assertFalse(os.path.exists(self.s.timer_voz_path(tid)))
        self.assertFalse(self.s.timer_ativo(tid))

    async def test_boot_cleanup_removes_orphan_files_and_keeps_active_ones(self):
        ativo = self.s.comando_porta({"acao": "timer_criar", "duracao_s": 600, "nome": "arroz"})["timer"]["id"]
        self._voz(ativo); self._voz("t999999")
        self.s._limpar_timer_voz()
        self.assertTrue(os.path.exists(self.s.timer_voz_path(ativo)))
        self.assertFalse(os.path.exists(self.s.timer_voz_path("t999999")))

    async def test_notice_file_survives_expiry_and_goes_when_the_alarm_ends(self):
        self.s.maestro.mudo = False
        tid = self.s.comando_porta({"acao": "timer_criar", "duracao_s": 1, "nome": "arroz"})["timer"]["id"]
        self._voz(tid)
        vencido, = self.s.timers.vencidos(time.time() + 10)  # o laço do programa tira do arquivo o que venceu
        self.s.maestro.evento("timer_venceu", 0.0, vencido)
        self.s._limpar_timer_voz()  # vencido e tocando: o arquivo fica para o aviso
        self.assertTrue(os.path.exists(self.s.timer_voz_path(tid)))
        for tipo, arg in self.s.maestro.evento("botao", 1.0):
            self.s._agir(tipo, arg)
        self.assertFalse(os.path.exists(self.s.timer_voz_path(tid)))

    def _wav(self, caminho):
        import wave
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with wave.open(caminho, "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(b"\x00" * 4800)

    def _aviso(self, timer):
        F.sons.clear()
        self.s._agir("aviso_timer", timer)
        return list(F.sons)

    async def test_notice_plays_the_timer_file_when_present(self):
        self._wav(self.s.timer_voz_path("t1ab852")); self._wav(fs.TIMER_GENERICO)
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": "arroz"}), ["t1ab852.wav"])

    async def test_notice_falls_back_to_generic_when_file_missing(self):
        self._wav(fs.TIMER_GENERICO)
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": "arroz"}), ["timer_generico.wav"])

    async def test_notice_falls_back_to_generic_when_file_is_not_a_wav(self):
        self._voz("t1ab852"); self._wav(fs.TIMER_GENERICO)  # _voz grava só "RIFF": cabeçalho incompleto
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": "arroz"}), ["timer_generico.wav"])

    async def test_notice_falls_back_to_generic_when_file_is_in_another_format(self):  # review minor: would play as noise
        import wave
        caminho = self.s.timer_voz_path("t1ab852")
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with wave.open(caminho, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\x00" * 4800)
        self._wav(fs.TIMER_GENERICO)
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": "arroz"}), ["timer_generico.wav"])

    async def test_notice_silent_when_both_missing(self):
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": "arroz"}), [])

    async def test_unnamed_timer_uses_generic_clip(self):
        self._wav(fs.TIMER_GENERICO)
        self.assertEqual(self._aviso({"id": "t1ab852", "nome": None}), ["timer_generico.wav"])

    async def test_status_lists_the_ringing_timers_for_the_bot(self):
        self.s.maestro.mudo = False
        for tid, nome in (("t111111", "arroz"), ("t222222", None)):
            self.s.maestro.evento("timer_venceu", 0.0, {"id": tid, "nome": nome, "duracao_s": 60, "termino": 0.0})
        self.assertEqual(self.s.estado_publico()["alarmes"], [{"id": "t111111", "nome": "arroz"}, {"id": "t222222", "nome": None}])

    async def test_apresentacao_recusada_com_mudo(self):
        self.s.maestro.mudo = True
        r = self.s.comando_porta({"acao": "open_presentation", "facts": {}})
        self.assertFalse(r["ok"])

    async def test_set_area_emite_evento(self):
        emitidos = []
        self.s.emissor.emitir = lambda tipo, dados: emitidos.append((tipo, dados))
        self.s.comando_porta({"acao": "set_area", "area_id": "sala"})
        self.assertEqual(emitidos, [("onboarding", {"resultado": "area_selected", "area_id": "sala"})])



class TestCadastroContaComoConversa(Base):
    """05/11: o HA só diz "pronta" quando a conversa fecha; a gravação de voz que vem logo depois faz parte dela."""
    async def test_gravacao_abre_e_cancelamento_fecha(self):
        self.s.emissor = EmissorFalso()
        self.s._agendado = {"nome": "Ana", "id": "ana"}
        self.s._agir("cadastro", "iniciar")
        self.assertEqual(self.s.emissor.eventos[-1], ("conversa", {"estado": "aberta"}))
        self.s._agir("cadastro", "cancelar")
        self.assertEqual([e for e in self.s.emissor.eventos if e[0] == "conversa"],
                         [("conversa", {"estado": "aberta"}), ("conversa", {"estado": "fechada"})])

    async def test_cancelar_sem_gravacao_nao_emite(self):
        self.s.emissor = EmissorFalso()
        self.s._agir("cadastro", "interromper")
        self.assertEqual([e for e in self.s.emissor.eventos if e[0] == "conversa"], [])


class TestRedeEsgotadaLigacao(unittest.TestCase):
    """Spec 2026-11-08: o netwatch (processo separado) grava o estado; o programa principal só o lê e vira evento.
    Verificações de texto no fonte (o ensaio de verdade é no Pi)."""
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "friday_satelite.py"), encoding="utf-8") as f:
            cls.src = f.read()

    def test_imports_net_recovery_at_top(self):
        self.assertIn("\nimport net_recovery\n", self.src)
        self.assertLess(self.src.index("import net_recovery"), self.src.index("\nclass "))

    def test_tique_polls_the_state_file_at_most_every_5_s(self):
        corpo = self.src.split("    def tique(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("net_recovery.read_net_down(time.time())", corpo)
        self.assertIn("time.monotonic()", corpo)
        self.assertIn(">= 5", corpo)
        self.assertIn('self.evento("rede_esgotada"', corpo)
        self.assertIn('"net_down"', corpo)
        self.assertIn("self.maestro.rede_esgotada", corpo)

    def _bloco_rejeicao_extra(self):
        corpo = self.src.split("    def captura(self):", 1)[1]
        ini = corpo.index('r_ = rej_e.alimentar(')
        return corpo[ini:].split('if r_ and e["modo"] == "ativa":', 1)[0]

    def test_sem_voz_da_extra_grava_como_a_paciencia(self):
        # 21/11: a TV no MK2 rejeitava "sexta_feira" sem voz e nada era gravado
        b = self._bloco_rejeicao_extra()
        self.assertIn('r_["causa"] in ("paciencia", "sem_voz")', b)
        self.assertIn("registro_palavra.prefixo_sem_voz_extra(nome_e)", b)
        self.assertIn("registro_palavra.prefixo_paciencia_extra(nome_e)", b)
        self.assertIn('_linha(r_["causa"]', b)
        self.assertIn("palavra=nome_e", b)
        self.assertIn('quadros=r_["quadros"]', b)  # Tarefa 12: o episódio sai do canal do disparo, em `_clipe`
        import inspect
        clipe = inspect.getsource(fs.Satelite._clipe)
        self.assertIn("trecho_do_episodio(ctx, quadros)", clipe)
        # canal 0 (feixe de escuta) só para o disparo do feixe; qualquer outro caso usa o canal 1 de sempre
        self.assertIn("(self.recentes0, self.contexto0) if listen else (self.recentes, self.contexto)", clipe)

    def test_sem_voz_da_extra_respeita_gravando(self):
        b = self._bloco_rejeicao_extra()
        self.assertIn("gravando is None", b)
        self.assertIn('self.cfg.get("gravar_ativacoes")', b)
        self.assertIn('r_["gravacao"] is None', b)
        self.assertIn('e["modo"] == "ativa"', b)

    def test_agir_handles_desfazer_mudo(self):
        corpo = self.src.split("    def _agir(self, tipo, arg):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn('tipo == "desfazer_mudo"', corpo)
        self.assertIn("ring.ESTADO_DO_MAESTRO[self.maestro._luz_do_estado()]", corpo)
        self.assertIn('"undo_mute"', corpo)
        self.assertIn("\"undo_mute\": \"xvf3800\"", corpo)  # 17/11: o pino do XVF desfaz o mudo



class _F32:
    """Como numpy.float32: não é subclasse de float, `round` devolve o mesmo tipo, compara como número."""

    def __init__(self, v):
        self.v = v

    def __float__(self):
        return float(self.v)

    def __round__(self, n=None):
        return _F32(round(self.v, n))

    def __gt__(self, o):
        return self.v > float(o)

    def __lt__(self, o):
        return self.v < float(o)

    def __ge__(self, o):
        return self.v >= float(o)


class TestNotasDoModeloNoRegistro(unittest.TestCase):
    """07/12: com o feixe de escuta ligado, toda palavra derrubava o programa (float32 no JSON)."""

    def test_a_captura_converte_a_saida_do_modelo(self):
        corpo = open(fs.__file__).read().split("    def captura(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("pred = notas_simples(palavra.predict(x))", corpo)
        self.assertEqual(corpo.count("palavra.predict("), 1)

    def test_nota_do_modelo_ate_a_linha_do_evento(self):
        fus = fs.fusao.Fusao()
        for nome in ("ana", "bia"):
            fus.fundir(0, fs.notas_simples({nome: _F32(0.912)}), 0.9)
            sat = types.SimpleNamespace(
                _fusao_ativa=lambda: fus, _escuta_real=lambda: True, _direcao_livre_graus=lambda agora: None,
                _captured_at=None, feixe=types.SimpleNamespace(theta_deg=185.0), cfg={"listen_gain_db": 11.0})
            campos = fs.Satelite._campos_feixe(sat, nome, 0.5, "abc")
            self.assertIs(type(campos["peak_auto"]), float)
            linha = fs.registro_palavra.linha("ativou", 0.9, 0.9, extra=campos)
            self.assertEqual(json.loads(linha)["peak_auto"], 0.91)

if __name__ == "__main__":
    unittest.main()


class TestAnelComMudo(Base):
    """v0.3.7 (16/11): mudo + não perturbe gravados; depois do restart a luz era só a do não perturbe."""
    async def test_restart_with_mute_and_dnd_saved_draws_mute_first(self):
        self.s.cfg["mudo"], self.s.cfg["nao_perturbe"] = True, True
        F.luzes.clear()
        self.s.arranque_do_anel()
        self.s.evento("nao_perturbe_inicial", True)
        self.assertTrue(F.luzes and all(m for _, m in F.luzes), F.luzes)
        self.assertEqual(F.luzes[-1], ("nao_perturbe", True))

    async def test_unmute_from_ha_clears_indicator(self):
        self.s.cfg["mudo"] = True
        self.s.arranque_do_anel()
        novo = dict(self.s.cfg, mudo=False)
        self.s.ao_mudar_config(novo)
        self.assertEqual(F.luzes[-1][1], False)

    async def test_button_mute_leaves_the_jabra_alone(self):
        # o mudo do botão é do próprio Jabra (vermelho dele); escrever uma luz sem o bit o desfaria (06/10)
        self.s.cfg["mudo"] = False
        self.s.arranque_do_anel()
        n = len(F.luzes)
        self.s.evento("mudo", True)
        self.assertTrue(all(not m for _, m in F.luzes[n:]))
        self.assertEqual(F.luzes[n:], [])

    async def test_agent_commands_do_not_write_while_button_muted(self):
        self.s.cfg["mudo"] = False
        self.s.arranque_do_anel()
        self.s.evento("mudo", True)
        n = len(F.luzes)
        self.s.comando_porta({"acao": "ring", "state": "setup"})
        self.s.comando_porta({"acao": "update_pending", "ligado": True})
        self.assertEqual(F.luzes[n:], [])
        self.s.evento("mudo", False)
        self.assertIn(False, [m for _, m in F.luzes[n:]])

    def _boot_with_unknown_mute(self):
        self.s.cfg["mudo"] = False
        self.s.maestro.mudo = None  # as at boot: the capture has not decided yet
        F.luzes.clear()
        self.s.arranque_do_anel()
        self.s.evento("nao_perturbe_inicial", True)

    async def test_boot_writes_nothing_while_the_mute_is_unknown(self):  # C1 (08/10): the button may be muted
        self._boot_with_unknown_mute()
        self.s.comando_porta({"acao": "update_pending", "ligado": True})
        self.assertEqual(F.luzes, [])

    async def test_first_mute_report_open_writes_the_composed_light(self):
        self._boot_with_unknown_mute()
        self.s.evento("mudo", False)
        self.assertTrue(F.luzes)
        self.assertEqual(set(F.luzes), {("nao_perturbe", False)})

    async def test_first_mute_report_open_writes_the_off_light_of_an_idle_boot(self):
        self.s.cfg["mudo"] = False
        self.s.maestro.mudo = None
        F.luzes.clear()
        self.s.arranque_do_anel()
        self.assertEqual(F.luzes, [])
        self.s.evento("mudo", False)
        self.assertEqual(set(F.luzes), {("parada", False)})

    async def test_first_mute_report_muted_writes_nothing(self):
        self._boot_with_unknown_mute()
        self.s.maestro.rede_esgotada = True  # adds the error beep, whose light must be held too
        self.s.evento("mudo", True)
        self.assertEqual(F.luzes, [])

    async def test_boot_with_saved_software_mute_writes_with_the_bit_while_unknown(self):
        self.s.cfg["mudo"] = True
        self.s.maestro.mudo = None
        F.luzes.clear()
        self.s.arranque_do_anel()
        self.assertEqual(F.luzes, [("parada", True)])

    async def test_software_mute_from_ha_while_button_muted_never_writes_without_the_bit(self):
        self.s.cfg["mudo"] = False
        self.s.arranque_do_anel()
        self.s.evento("mudo", True)
        n = len(F.luzes)
        self.s.ao_mudar_config(dict(self.s.cfg, mudo=True))
        self.assertTrue(F.luzes[n:] and all(m for _, m in F.luzes[n:]), F.luzes[n:])

    async def test_unmute_from_ha_after_the_zeros_set_maestro_mudo(self):  # C1
        self.s.cfg["mudo"] = True
        self.s.arranque_do_anel()
        self.s.evento("mudo", True)  # o bit cortou o microfone: a captura vê zeros
        self.s.ao_mudar_config(dict(self.s.cfg, mudo=False))
        self.assertEqual(F.luzes[-1][1], False)  # a luz sem o bit sai: o Jabra libera o microfone

    async def test_desfazer_mudo_writes_without_the_bit(self):  # I1
        self.s.cfg["mudo"] = False
        self.s.arranque_do_anel()
        self.s.maestro.mudo = True
        self.s._agir("desfazer_mudo", None)
        self.assertEqual(F.luzes[-1][1], False)

    async def test_preview_command_is_unitary(self):
        self.s.cfg["mudo"] = True
        self.s.arranque_do_anel()
        self.s.comando_porta({"acao": "ring", "state": "alarm", "preview": True})
        self.assertEqual(F.luzes[-1], ("alarme", True))  # um estado por vez, mas no Jabra o mudo não se perde
        self.s.comando_porta({"acao": "ring", "state": None, "preview": True})
        self.assertEqual(F.luzes[-1][1], True)


class DisputaFalsa:
    """ClienteDisputa de mentira (spec 2026-11-16): `liberar` segura o veredito até o teste soltar."""
    def __init__(self, outros=0, veredito="go"):
        self.outros, self.veredito = outros, veredito
        self.claims, self.registros, self.antes = [], [], None
        self.liberar = asyncio.Event()
    def precisa_disputar(self): return self.outros > 0
    async def disputar(self, claim):
        self.claims.append(claim)
        if self.antes:
            self.antes()
        await self.liberar.wait()
        return {"verdict": self.veredito, "reason": "teste", **getattr(self, "extra", {})}
    async def registrar(self, claim): self.registros.append(claim)
    async def fechar(self): pass


class TestDisputa(Base):
    PALAVRA = {"whisper": False, "wake_word": "friday", "score": 0.83, "voice_dbfs": -31.5}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.luzes = []
        self.s.anel.show_maestro = lambda estado, direcao=None: self.luzes.append(estado)

    def disputa(self, **k):
        self.s.disputa = DisputaFalsa(**k)
        return self.s.disputa

    async def solta(self, d):
        await asyncio.sleep(0)
        d.liberar.set()
        await asyncio.sleep(0.01)

    async def test_alone_acts_now_and_records(self):
        d = self.disputa(outros=0)
        self.s.evento("palavra", self.PALAVRA)
        self.assertEqual(F.sons, ["inicio_elevenlabs.wav"])  # na hora, sem esperar ninguém
        await asyncio.sleep(0.01)
        self.assertEqual(d.claims, [])
        self.assertEqual(len(d.registros), 1)
        c = d.registros[0]
        self.assertEqual((c["wake_word"], c["score"], c["voice_dbfs"], c["busy"]), ("friday", 0.83, -31.5, False))
        self.assertIsInstance(c["claim_id"], str)
        self.assertEqual(F.conexoes[-1].dados["claim_id"], c["claim_id"])

    async def test_claim_go_then_acts(self):
        d = self.disputa(outros=1)
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.assertEqual(self.luzes, ["listen"])  # a luz de escuta acende já
        self.assertEqual((F.sons, F.conexoes), ([], []))  # som e conversa só depois do veredito
        self.assertEqual(self.s.maestro.estado, "parada")
        await self.solta(d)
        self.assertEqual(F.sons, ["inicio_elevenlabs.wav"])
        self.assertEqual(self.s.maestro.estado, "conectando")
        self.assertEqual(F.conexoes[-1].dados["claim_id"], d.claims[0]["claim_id"])
        self.assertEqual(d.claims[0]["wake_word"], "friday")
        self.assertFalse(d.claims[0]["busy"])
        self.assertEqual(d.registros, [])

    async def test_claim_lost_in_parada_restores_light(self):
        d = self.disputa(outros=1, veredito="lost")
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        self.assertEqual((F.sons, F.conexoes), ([], []))
        self.assertEqual(self.s.maestro.estado, "parada")
        self.assertEqual(self.luzes, ["listen", "off"])  # volta à luz do estado (parada)

    async def test_claim_lost_while_busy_keeps_conversation(self):
        d = self.disputa(outros=1, veredito="lost")
        m = self.s.maestro
        m.estado, m._abertura = "aguardando", {"inicio": 0.0, "como_abriu": "palavra"}
        vistos = []
        original = m.evento
        m.evento = lambda nome, agora, valor=None: (vistos.append(nome), original(nome, agora, valor))[1]
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        self.assertTrue(d.claims[0]["busy"])
        self.assertNotIn("palavra", vistos)
        self.assertEqual(m.estado, "aguardando")
        self.assertEqual((F.sons, F.conexoes, self.luzes), ([], [], []))  # a luz do ocupado não muda

    async def test_claim_go_while_busy_acts_as_today(self):
        d = self.disputa(outros=1, veredito="go")
        m = self.s.maestro
        m.estado, m._abertura = "aguardando", {"inicio": 0.0, "como_abriu": "palavra"}
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        self.assertEqual(m.estado, "ouvindo")  # reabre como hoje
        self.assertEqual(F.sons, ["inicio_elevenlabs.wav"])

    async def test_claim_during_a_pending_delivery_like_any_busy_state(self):
        d = self.disputa(outros=1, veredito="go")
        m = self.s.maestro
        m.estado, m._abertura, m._recado = "ouvindo", {"inicio": 0.0, "como_abriu": "entrega"}, True
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        self.assertTrue(d.claims[0]["busy"])
        self.assertEqual(F.parou_ja, 1)  # b287504: só a palavra ativa corta o recado

    async def test_no_claim_when_maestro_would_ignore(self):
        d = self.disputa(outros=1)
        casos = [("muda", lambda m: setattr(m, "mudo", True)),
                 ("conversa aberta sem recado", lambda m: (setattr(m, "estado", "ouvindo"),
                                                          setattr(m, "_abertura", {"inicio": 0.0, "como_abriu": "palavra"}))),
                 ("teste da palavra", lambda m: (setattr(m, "estado", "teste_palavra"), setattr(m, "_teste", {"contagem": 0}))),
                 ("cadastro", lambda m: (setattr(m, "estado", "cadastro"), setattr(m, "_cadastro", {"nome": "x"})))]
        for nome, prepara in casos:
            with self.subTest(nome):
                self.s.maestro.mudo = False
                self.s.maestro.estado, self.s.maestro._abertura, self.s.maestro._cadastro = "parada", None, None
                prepara(self.s.maestro)
                self.s.evento("palavra", self.PALAVRA)
                await asyncio.sleep(0.01)
                self.assertEqual((d.claims, d.registros, self.luzes), ([], [], []))
                self.assertFalse(self.s._claim_pendente)

    async def test_alone_and_muted_does_not_record_either(self):
        d = self.disputa(outros=0)
        self.s.maestro.mudo = True
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0.01)
        self.assertEqual((d.claims, d.registros), ([], []))

    async def test_button_and_timer_never_claim(self):
        d = self.disputa(outros=1)
        self.s.evento("botao", None)
        self.assertEqual(self.s.maestro.estado, "conectando")
        self.s.evento("botao", "vermelho")
        self.s.evento("timer_venceu", TestAlarmeMusical.TM)
        self.s.campainha("abcd1234")
        await asyncio.sleep(0.01)
        self.assertEqual((d.claims, d.registros), ([], []))

    async def test_second_word_while_pending_is_ignored(self):
        d = self.disputa(outros=1)
        self.s.evento("palavra", self.PALAVRA)
        self.s.evento("palavra", dict(self.PALAVRA, score=0.9))
        await self.solta(d)
        self.assertEqual(len(d.claims), 1)
        self.assertEqual(len(F.conexoes), 1)
        self.assertFalse(self.s._claim_pendente)

    async def test_word_without_measurements_acts_as_today(self):
        d = self.disputa(outros=1)
        self.s.evento("palavra", {"whisper": False, "wake_word": "friday"})
        self.assertEqual(F.sons, ["inicio_elevenlabs.wav"])
        self.assertEqual((d.claims, d.registros), ([], []))

    async def test_preroll_covers_wait(self):
        self.s.recentes.extend(bytes([i]) * 2 for i in range(29))
        self.s._espera_disputa_s = 0.3  # a espera medida do veredito (injetada, sem relógio)
        self.s._agir("conectar", {"wake_word": "friday"})
        enviados = [b[0] for b in F.conexoes[-1].enviados]
        self.assertEqual(len(enviados), int(0.4 / 0.08) + 4 + 4)
        self.assertEqual(enviados, list(range(29 - 13, 29)))  # os mais novos, contíguos até o microfone ao vivo
        self.assertEqual(self.s._espera_disputa_s, 0.3)  # quem zera é `_disputar_e_agir`

    async def test_preroll_with_wait_measured_by_the_claim_resets(self):
        d = self.disputa(outros=1)
        self.s.recentes.extend(bytes([i]) * 2 for i in range(29))
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        self.assertGreaterEqual(len(F.conexoes[-1].enviados), int(0.4 / 0.08) + 4)  # pelo menos o de sempre
        self.assertEqual(self.s._espera_disputa_s, 0)

    async def test_preroll_grows_by_how_late_the_takeover_was(self):
        d = self.disputa(outros=1)
        d.extra = {"reason": "takeover", "late_ms": 800}
        self.s.recentes.extend(bytes([i]) * 2 for i in range(29))
        self.s.evento("palavra", self.PALAVRA)
        await self.solta(d)
        sent = len(F.conexoes[-1].enviados)
        self.assertGreaterEqual(sent, int(0.4 / 0.08) + 4 + 10)  # 0.8 s = 10 chunks more
        self.assertLessEqual(sent, int(0.4 / 0.08) + 4 + 12)
        self.assertEqual(self.s._espera_disputa_s, 0)

    async def test_a_bad_late_ms_never_loses_the_wake_word(self):
        for bad in (None, "800", float("nan"), -5000):
            d = self.disputa(outros=1)
            d.extra = {"late_ms": bad}
            before = len(F.conexoes)
            self.s.evento("palavra", self.PALAVRA)
            await self.solta(d)
            self.assertEqual(len(F.conexoes), before + 1, bad)
            self.assertGreaterEqual(len(F.conexoes[-1].enviados), 0)
            self.s.evento("encerrar", "takeover")

    async def test_claim_carries_the_detection_lag(self):
        d = self.disputa(outros=1)
        self.s.evento("palavra", dict(self.PALAVRA, lag_ms=140))
        await self.solta(d)
        self.assertEqual(d.claims[0]["lag_ms"], 140)

    async def test_claim_without_a_valid_lag_omits_it(self):
        for lag in (None, "140", True, 1.5):
            self.assertNotIn("lag_ms", fs.Satelite._claim_de(dict(self.PALAVRA, lag_ms=lag), False), lag)
        self.assertEqual(fs.Satelite._claim_de(dict(self.PALAVRA, lag_ms=0), False)["lag_ms"], 0)

    async def test_word_value_measures_the_lag_from_the_capture(self):
        self.assertNotIn("lag_ms", self.s._valor_palavra(False, "friday", 0.8))
        self.s._captured_at = fs.time.monotonic() - 0.25
        lag = self.s._valor_palavra(False, "friday", 0.8)["lag_ms"]
        self.assertIsInstance(lag, int)
        self.assertTrue(240 <= lag < 1000, lag)

    async def test_capture_time_travels_with_the_frame(self):
        import inspect
        source = inspect.getsource(fs.Satelite.captura)
        self.assertIn('return pcm, (getattr(cap, "conversa", None), time.monotonic())', source)
        self.assertIn("conversa, self._captured_at = conversa", source)

    async def test_preroll_unchanged_when_alone(self):
        self.disputa(outros=0)
        self.s.recentes.extend(bytes([i]) * 2 for i in range(29))
        self.s.evento("palavra", self.PALAVRA)
        self.assertEqual(len(F.conexoes[-1].enviados), int(0.4 / 0.08) + 4)

    async def test_second_word_without_measurements_hits_the_pending_guard(self):
        d = self.disputa(outros=1)
        self.s.evento("palavra", self.PALAVRA)
        self.s.evento("palavra", {"whisper": False, "wake_word": "friday"})
        self.s.evento("palavra")
        self.assertEqual(F.sons, [])  # nada despachado enquanto o veredito não vem
        await self.solta(d)
        self.assertEqual(len(F.conexoes), 1)

    async def test_doorbell_during_the_wait_queues_and_the_word_goes_first(self):
        d = self.disputa(outros=1, veredito="go")
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.assertEqual(self.s.campainha("abcd1234"), "na_fila")
        self.s.tique()  # o tique não abre a fila por cima do aviso
        self.assertEqual(F.conexoes, [])
        await self.solta(d)
        self.assertEqual(F.parou_ja, 0)  # a entrega não foi cortada
        self.assertNotIn("entrega", F.conexoes[-1].dados)
        self.assertEqual(F.conexoes[-1].dados["wake_word"], "friday")
        self.assertEqual(self.s.maestro.publico()["fila_entregas"], 1)

    async def test_timer_during_the_wait_wins_and_the_word_is_stale(self):
        d = self.disputa(outros=1, veredito="go")
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.s.evento("timer_venceu", TestAlarmeMusical.TM)
        self.assertEqual(self.s.maestro.estado, "alarme")
        await self.solta(d)
        self.assertEqual(self.s.maestro.estado, "alarme")  # o alarme não foi encerrado por uma palavra anterior a ele
        self.assertEqual(F.conexoes, [])
        self.assertFalse(self.s._claim_pendente)

    async def test_mute_during_the_wait_drops_the_word_and_never_touches_a_muted_ring(self):
        del self.s.anel.show_maestro  # the real ring: the hold lives in it, so check the HID writes
        d = self.disputa(outros=1, veredito="go")
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.s.evento("mudo", True)
        n = len(F.luzes)
        await self.solta(d)
        self.assertEqual((F.sons, F.conexoes), ([], []))
        self.assertEqual(F.luzes[n:], [])  # mudo do botão: a luz é do Jabra, nada é escrito por cima
        self.s.evento("mudo", False)  # ao desmutar o anel redesenha e o maestro refaz a luz
        self.assertEqual(F.luzes[-1], ("parada", False))

    async def test_software_mute_during_the_wait_restores_the_light(self):
        d = self.disputa(outros=1, veredito="go")
        self.s.maestro.mudo_software = True
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.s.evento("mudo", True)
        await self.solta(d)
        self.assertEqual(self.luzes, ["listen", "off"])

    async def test_conversation_closed_during_the_wait_still_answers_the_word(self):
        """Final review 16/11 (item 3): the conversation closing by itself (AGUARDANDO/CORTADA/open -> PARADA) during the
        <=0.3 s wait must not swallow a won word: it opens a new conversation."""
        for antes in ("aguardando", "cortada", "ouvindo"):
            with self.subTest(antes=antes):
                F.sons.clear(); F.conexoes.clear()
                d = self.disputa(outros=1, veredito="go")
                m = self.s.maestro
                m.estado, m._abertura = antes, {"inicio": 0.0, "como_abriu": "palavra"}
                m._recado = antes == "ouvindo"  # an open conversation only claims over a pending message
                self.s.evento("palavra", self.PALAVRA)
                await asyncio.sleep(0)
                self.assertTrue(self.s._claim_pendente)
                m.estado, m._abertura, m._recado = "parada", None, False
                await self.solta(d)
                self.assertEqual(m.estado, "conectando")
                self.assertEqual(F.conexoes[-1].dados["claim_id"], d.claims[0]["claim_id"])
                m.estado, m._abertura = "parada", None

    async def test_button_closing_the_conversation_during_the_wait_keeps_the_word_stale(self):
        d = self.disputa(outros=1, veredito="go")
        m = self.s.maestro
        m.estado, m._abertura = "aguardando", {"inicio": 0.0, "como_abriu": "palavra"}
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.s.evento("botao", "vermelho")  # the person cancelled: the word from before must not reopen
        self.assertEqual(m.estado, "parada")
        n = len(F.conexoes)
        await self.solta(d)
        self.assertEqual(len(F.conexoes), n)
        self.assertEqual(m.estado, "parada")

    async def test_claim_lost_in_alarm_keeps_the_alarm_ringing(self):
        """Owner decision 16/11: the loser acts as if it never heard the word, in every state: the alarm keeps ringing."""
        d = self.disputa(outros=1, veredito="lost")
        self.s.evento("timer_venceu", {"id": "t1", "nome": "ovo", "duracao_s": 60, "termino": 0.0})
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.assertEqual(self.s.maestro.estado, "alarme")
        self.assertTrue(d.claims[0]["busy"])
        antes = list(F.sons)
        await self.solta(d)
        self.assertEqual(self.s.maestro.estado, "alarme")  # still ringing, nothing ended it
        self.assertEqual(F.conexoes, [])
        self.assertEqual(F.sons, antes)
        self.assertFalse(self.s._claim_pendente)

    async def test_claim_lost_after_the_alarm_ended_during_the_wait_only_restores_the_light(self):
        d = self.disputa(outros=1, veredito="lost")
        self.s.evento("timer_venceu", {"id": "t1", "nome": "ovo", "duracao_s": 60, "termino": 0.0})
        self.s.evento("palavra", self.PALAVRA)
        await asyncio.sleep(0)
        self.s.evento("botao")  # the button stopped it during the wait
        self.assertEqual(self.s.maestro.estado, "parada")
        await self.solta(d)
        self.assertEqual((self.s.maestro.estado, F.conexoes), ("parada", []))

    async def test_whisper_and_recordings_use_the_2_s_window_not_the_preroll_buffer(self):
        import inspect, re
        self.s.recentes.extend(bytes([i]) * 2 for i in range(29))
        janela = self.s._janela_palavra()
        self.assertEqual(len(janela), fs.PEDACOS_JANELA_PALAVRA)
        self.assertEqual(fs.PEDACOS_JANELA_PALAVRA, 25)
        self.assertEqual(janela[-1], bytes([28]) * 2)
        fonte = inspect.getsource(fs.Satelite.captura)
        usos = [l.strip() for l in fonte.splitlines() if "self.recentes" in l]
        # Tarefa 12: o canal 0 (feixe de escuta) tem o seu próprio deque; o resto passa por _janela_palavra()
        self.assertEqual(usos, ["self.recentes.append(pcm)", "self.recentes0.append(conversa)"])
        self.assertIn('b"".join(self._janela_palavra(listen=lider_f == "listen"))', fonte)  # sussurro e piso de ruído

    async def test_active_word_value_carries_score_and_voice_level(self):
        import array
        pcm = array.array("h", [1000] * 1280).tobytes()
        self.s.recentes.extend([pcm] * 20)
        v = self.s._valor_palavra(False, "friday", 0.8, 0.55)
        self.assertEqual((v["score"], v["verifier_score"], v["wake_word"], v["whisper"]), (0.8, 0.55, "friday", False))
        self.assertAlmostEqual(v["voice_dbfs"], -30.3, places=1)
        self.assertNotIn("verifier_score", self.s._valor_palavra(False, "friday", 0.8))
        self.s.recentes.clear()
        self.assertEqual(self.s._voz_dbfs(), -120.0)  # sem áudio: silêncio, nunca erro
        self.s.recentes.append(b"")
        self.assertEqual(self.s._voz_dbfs(), -120.0)

    async def test_recentes_keeps_the_wait(self):
        # final review 16/11: sized for the config's maximum pre-roll (2 s) plus the claim wait (0.3 s), with margin
        import math, configuracao, arbitragem
        minimo = int(configuracao.PRE_GRAVACAO_MAX_S / 0.08) + 4 + math.ceil(arbitragem.ESPERA_DISPUTA_S / 0.08)
        self.assertGreaterEqual(minimo, 33)
        self.assertGreaterEqual(self.s.recentes.maxlen, minimo)
        self.assertEqual(configuracao._REGRAS["pre_gravacao_s"][2], configuracao.PRE_GRAVACAO_MAX_S)

    async def test_preroll_at_the_config_maximum_covers_the_wait(self):
        self.s.cfg = dict(self.s.cfg, pre_gravacao_s=2)
        self.s.recentes.extend(bytes([i]) * 2 for i in range(60))
        self.s._espera_disputa_s = 0.3
        self.s._agir("conectar", {"wake_word": "friday"})
        enviados = [b[0] for b in F.conexoes[-1].enviados]
        n = int(2 / 0.08) + 4 + 4
        self.assertEqual(len(enviados), n)  # nothing of the 2 s pre-roll is lost to the wait
        self.assertEqual(enviados, list(range(60 - n, 60)))


class TestPausaGuardada(Base):
    """21/11: the audio of the pause after her answer is held in the connection, and the wake word keeps being heard."""
    def _conversa(self):
        self.s.maestro.evento("palavra", 0.0)
        self.s._agir("conectar", None)
        return F.conexoes[-1]

    async def test_guardar_pausa_holds_without_opening_the_mic(self):
        c = self._conversa()
        self.s._agir("microfone", False)
        self.s._agir("guardar_pausa", True)
        self.assertEqual(c.passos, ["segurar"])
        self.assertTrue(self.s.guardando_pausa)
        self.assertFalse(self.s.microfone_aberto)  # the wake word inference must keep running

    async def test_pause_ends_by_discarding_when_she_goes_on(self):
        c = self._conversa()
        self.s._agir("guardar_pausa", True); self.s._agir("guardar_pausa", False)
        self.assertEqual(c.passos, ["segurar", "soltar:False"])
        self.assertFalse(self.s.guardando_pausa)

    async def test_microfone_true_flushes_the_pause_first(self):
        c = self._conversa()
        self.s._agir("microfone", False); self.s._agir("guardar_pausa", True)
        self.s._agir("microfone", True)
        self.assertEqual(c.passos, ["segurar", "soltar:True"])
        self.assertTrue(self.s.microfone_aberto)
        self.assertFalse(self.s.guardando_pausa)

    async def test_closing_the_conversation_clears_the_pause(self):
        self._conversa()
        self.s._agir("guardar_pausa", True)
        self.s._agir("desconectar", None)
        self.assertFalse(self.s.guardando_pausa)

    async def test_ajustes_carry_the_setting_default_on(self):
        self.assertTrue(self.s._ajustes().only_wake_word_interrupts)
        self.s.cfg["only_wake_word_interrupts"] = False
        self.assertFalse(self.s._ajustes().only_wake_word_interrupts)

    async def test_ajustes_carry_the_alarm_ramp_and_the_loop_length(self):  # 24/11: o aviso do timer segue a rampa
        self.s.cfg["alarm_ramp_s"] = 3.0
        a = self.s._ajustes()
        self.assertEqual(a.rampa_s, 3.0)
        self.assertEqual(a.volta_alarme_s, self.s._duracao_wav(self.s._som("alarme")))
        self.s.cfg["alarm_ramp_s"] = 0
        self.assertEqual(self.s._ajustes().rampa_s, 0.0)


class TestPararFala(Base):
    async def test_parar_fala_cuts_playback_and_the_rest_of_her_speech(self):
        self.s.maestro.evento("palavra", 0.0)
        self.s._agir("conectar", None)
        self.s._agir("parar_fala", None)
        self.assertEqual((F.parou_ja, F.cortes), (1, 1))

    async def test_pi_delivery_connects_with_the_mic_closed(self):  # 19/11
        self.s.maestro.mudo = False
        _, acoes = self.s.maestro.campainha("e1abcdef", 0.0)
        for tipo, arg in acoes:
            if tipo in ("conectar", "microfone"):
                self.s._agir(tipo, arg)
        self.assertFalse(self.s.microfone_aberto)

    async def test_room_speech_during_the_gate_is_not_told_to_the_connection(self):  # 19/11, revisão M2
        self.s.maestro.mudo = False
        _, acoes = self.s.maestro.campainha("e1abcdef", 0.0)
        for tipo, arg in acoes:
            if tipo in ("conectar", "microfone"):
                self.s._agir(tipo, arg)
        self.s.evento("fala_comecou", None)
        self.assertEqual(F.falas_pessoa, 0)

    async def test_word_in_one_breath_lets_her_next_answer_play(self):  # 21/11, final review I1
        # "Friday, <request>" said in one breath during a recado: the speech started inside the recado (not
        # counted), the word cut it, and no new fala_comecou comes before her answer; the end of that speech counts
        self.s.maestro.mudo = False
        _, acoes = self.s.maestro.campainha("e1abcdef", 0.0)
        for tipo, arg in acoes:
            if tipo in ("conectar", "microfone"):
                self.s._agir(tipo, arg)
        self.s.evento("fala_comecou", None)
        self.assertEqual(F.falas_pessoa, 0)
        self.s.evento("palavra", None)
        self.assertFalse(self.s.maestro._recado)
        self.s.evento("fala_parou", None)
        self.assertEqual(F.falas_pessoa, 1)

    async def test_person_speaking_is_told_to_the_connection(self):
        self.s.maestro.evento("palavra", 0.0)
        self.s._agir("conectar", None)
        self.s.evento("fala_comecou", None)
        self.assertEqual(F.falas_pessoa, 1)


class LinkFalso:
    """XvfLink falso (spec 2026-11-17): registra escritas."""
    def __init__(self):
        self.escritas = []

    def write(self, nome, valores):
        self.escritas.append((nome, list(valores)))
        return True

    def read(self, nome):
        return None


class _RelogioDeTeste:
    """O relógio de `friday_satelite` no teste: `monotonic` é o do teste; o resto é o `time` real."""
    def __init__(self, agora):
        self.agora = agora

    def monotonic(self):
        return self.agora

    def __getattr__(self, nome):
        return getattr(time, nome)


class TestXvf3800(Base):
    @staticmethod
    def _linhas(texto):
        out = []
        for ln in texto.splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def _imprimindo(self, fn):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fn()
        return self._linhas(buf.getvalue())

    async def asyncSetUp(self):
        self.link = LinkFalso()
        self.p_link = mock.patch.object(fs.xvf_link, "XvfLink", return_value=self.link)
        self.p_link.start()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.p_link.stop()

    def _novo_satelite_xvf(self):
        self.p_placa.stop()
        self.p_placa = mock.patch.object(fs.placa, "ler_placa", return_value="xvf3800")
        self.p_placa.start()
        self.link.escritas.clear()
        return fs.Satelite(asyncio.get_running_loop())

    async def test_startup_reapplies_the_board_settings_unlocking_first(self):
        s = self._novo_satelite_xvf()
        self.assertEqual(self.link.escritas[0], ("AEC_FIXEDBEAMSONOFF", [0]))
        self.assertIn(("AUDIO_MGR_OP_R", [7, 3]), self.link.escritas)
        self.assertEqual(s.placa, "xvf3800")
        self.assertIsInstance(s.anel, fs.ring.Xvf3800Ring)  # a placa do audio-select decide, não a busca USB do anel

    async def test_button_mute_turns_the_ring_red_on_the_xvf(self):
        s = self._novo_satelite_xvf()
        s.maestro.mudo = True  # o detector viu os zeros do botão
        self.assertTrue(s._mudo_visivel())

    async def test_undo_mute_writes_the_pin_on_the_xvf(self):
        s = self._novo_satelite_xvf()
        self.link.escritas.clear()
        s._agir("desfazer_mudo", None)
        self.assertIn(("GPO_WRITE_VALUE", [30, 0]), self.link.escritas)

    async def test_jabra_ring_ignores_the_button_mute_as_today(self):
        self.s.maestro.mudo = True
        self.assertFalse(self.s._mudo_visivel())


class TestXvf3800Atraso(TestXvf3800):
    async def test_delay_change_from_ha_is_written_live(self):
        s = self._novo_satelite_xvf()
        self.link.escritas.clear()
        s.ao_mudar_config(dict(s.cfg, xvf_sys_delay=3))
        self.assertEqual(self.link.escritas, [("AUDIO_MGR_SYS_DELAY", [3])])


class TestXvf3800Trava(TestXvf3800):
    """DOA v0 (17/11): trava na palavra, solta no fim do primeiro pedido e ao fechar a conversa."""
    def _xvf_com_direcao(self, graus=45):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (0.6, 0.4, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(graus))
        self.link.escritas.clear()
        return s

    async def test_wake_word_locks_and_first_answer_end_releases(self):
        s = self._xvf_com_direcao()
        s._travar_na_palavra()
        self.assertIn(("AEC_FIXEDBEAMSONOFF", [1]), self.link.escritas)
        self.assertAlmostEqual(s.anel._dir_fixa, 45, delta=1)
        s._doa_evento("fala_parou")  # 21/11: the request pauses no longer release it
        s._doa_evento("fala_comecou"); s._doa_evento("fala_parou")
        self.assertTrue(s.doa_trava.travado)
        s._agir("fim_da_resposta", None)  # the first answer ended
        self.assertFalse(s.doa_trava.travado)
        self.assertIn(("AUDIO_MGR_OP_R", [7, 3]), self.link.escritas)
        self.assertIn(("AUDIO_MGR_OP_L", [8, 0]), self.link.escritas)

    async def test_beam_lock_switch_off_never_locks(self):
        s = self._xvf_com_direcao()
        s.cfg["beam_lock"] = False
        s._travar_na_palavra()
        self.assertNotIn(("AEC_FIXEDBEAMSONOFF", [1]), self.link.escritas)

    async def test_conversation_close_releases_and_clears_the_ring(self):
        s = self._xvf_com_direcao()
        s._travar_na_palavra()
        s._doa_evento("parada")
        self.assertFalse(s.doa_trava.travado)
        self.assertIsNone(s.anel._dir_fixa)

    async def test_jabra_has_no_beam_lock(self):
        self.assertIsNone(self.s.doa_regra)
        self.s._travar_na_palavra()  # não faz nada no Jabra

    async def test_wake_word_locks_on_the_free_beam(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (0.6, 0.45, 0.3, 0.15):  # inside the word window (-0.70 s to 0.0 s)
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))   # where the caller is
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        self.assertAlmostEqual(s.anel._dir_fixa, 178, delta=1)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertAlmostEqual(log["free_deg"], 178, delta=1)
        self.assertNotIn("processed_deg", log)
        self.assertAlmostEqual(log["locked_deg"], 178, delta=1)
        self.assertEqual(log["n_free"], 4)
        self.assertIn("n_polls", log)
        self.assertIn("read_failures", log)
        self.assertEqual(log["read_failures"], 0)

    async def test_wake_direction_lists_the_polls_of_the_window_and_the_mean_of_few_readings(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        s.doa_livre.alimentar(agora - 1.0, None, bruto=(fs.math.radians(10), 0.0))     # no energy: not a reading
        s.doa_livre.alimentar(agora - 0.5, fs.math.radians(100), bruto=(fs.math.radians(100), 0.04321))
        s.doa_livre.alimentar(agora - 0.2, fs.math.radians(110), bruto=(fs.math.radians(110), 2.0))
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertEqual(log["n_free"], 2)
        self.assertAlmostEqual(log["free_deg"], 109.8, delta=0.1)  # two readings decide; the 2.0 energy weighs most
        self.assertAlmostEqual(log["free_mean_deg"], 109.8, delta=0.1)
        self.assertEqual([p[1:] for p in log["poll_log"]], [[10.0, 0.0], [100.0, 0.0432], [110.0, 2.0]])
        offsets = [p[0] for p in log["poll_log"]]
        self.assertTrue(all(-1500 <= o <= 0 for o in offsets) and offsets == sorted(offsets))

    async def test_read_failures_count_the_usb_failures_since_the_last_word(self):
        s = self._novo_satelite_xvf()
        self.link.falhas_leitura = getattr(self.link, "falhas_leitura", 0) + 2  # after construction: 2 new failures
        agora = fs.time.monotonic()
        for dt in (0.8, 0.6, 0.4, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertEqual(log["read_failures"], 2)

    async def test_no_free_beam_speech_means_no_lock_and_no_ring_direction(self):
        s = self._novo_satelite_xvf()
        self.link.escritas.clear()
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        self.assertNotIn(("AEC_FIXEDBEAMSONOFF", [1]), self.link.escritas)
        self.assertIsNone(s.anel._dir_fixa)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertEqual((log["n_free"], log["free_deg"], log["locked_deg"]), (0, None, None))


    async def test_the_lock_uses_the_time_of_the_word_not_of_the_connection(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt, graus, energia in ((0.65, 178, 1.0), (0.55, 178, 1.0), (0.15, 100, 9.0), (0.05, 100, 9.0)):
            rad = fs.math.radians(graus)
            s.doa_livre.alimentar(agora - dt, rad, bruto=(rad, energia))
        linhas = self._imprimindo(lambda: s._travar_na_palavra(valor={"captured_at": agora - 0.35}))
        self.assertAlmostEqual(s.anel._dir_fixa, 178, delta=1)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertAlmostEqual(log["word_ms"], -350, delta=5)

    async def test_an_old_word_time_is_not_used(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (0.3, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))
        linhas = self._imprimindo(lambda: s._travar_na_palavra(valor={"captured_at": agora - 5}))
        self.assertAlmostEqual(s.anel._dir_fixa, 178, delta=1)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertAlmostEqual(log["word_ms"], 0, delta=20)

    async def test_the_word_value_keeps_the_capture_time(self):
        s = self._novo_satelite_xvf()
        s._captured_at = 123.0
        for palavra in ("friday", "sexta_feira"):
            with self.subTest(palavra=palavra):
                self.assertEqual(s._valor_palavra(False, palavra, 0.9)["captured_at"], 123.0)

    async def test_the_word_time_must_be_a_finite_number_up_to_3_seconds_old(self):
        agora = 100.0
        self.assertEqual(fs.Satelite._instante_da_palavra({"captured_at": 99.7}, agora), 99.7)
        self.assertEqual(fs.Satelite._instante_da_palavra({"captured_at": 97.0}, agora), 97.0)  # 3.0 s: the edge counts
        for valor in ({"captured_at": 96.9}, {"captured_at": 100.5}, {"captured_at": None},
                      {"captured_at": "99.7"}, {"captured_at": True}, {"captured_at": float("nan")},
                      {"captured_at": float("inf")}, {}, 99.7, None):
            with self.subTest(valor=valor):
                self.assertEqual(fs.Satelite._instante_da_palavra(valor, agora), agora)

    async def test_a_second_word_cannot_change_the_time_of_the_first(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt, graus, energia in ((0.9, 178, 1.0), (0.8, 178, 1.0), (0.3, 100, 9.0), (0.1, 100, 9.0)):
            rad = fs.math.radians(graus)
            s.doa_livre.alimentar(agora - dt, rad, bruto=(rad, energia))
        s._captured_at = agora - 0.35
        primeira = s._valor_palavra(False, "friday", 0.9)
        s._captured_at = agora - 0.02  # a second word, heard later, while the first one is still going
        segunda = s._valor_palavra(False, "friday", 0.8)
        self.assertEqual(primeira["captured_at"], agora - 0.35)
        self.assertEqual(segunda["captured_at"], agora - 0.02)
        s._travar_na_palavra(valor=primeira)
        self.assertAlmostEqual(s.anel._dir_fixa, 178, delta=1)

    async def test_the_listen_direction_uses_the_same_window(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (1.2, 1.1):  # the window of the word, from the capture time
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))
        for dt in (0.3, 0.2):  # the connection's window: another speaker
            s.doa_livre.alimentar(agora - dt, fs.math.radians(40))
        s._captured_at = agora - 1.0
        self.assertAlmostEqual(s._direcao_livre_graus(s._captured_at), 178, delta=1)
        s.doa_livre._amostras.clear()
        s.doa_livre.alimentar(agora - 1.1, fs.math.radians(178))  # one reading only: no direction
        self.assertIsNone(s._direcao_livre_graus(s._captured_at))

    async def test_the_listen_log_of_a_word_uses_its_capture_time(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (1.2, 1.1):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))
        for dt in (0.3, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(40))
        s._captured_at = agora - 1.0
        fake = types.SimpleNamespace(picos=lambda _a: {"auto": {}, "listen": {}}, feixe_do_disparo=lambda _p, _l: "auto")
        with mock.patch.object(s, "_fusao_ativa", return_value=fake), \
                mock.patch.object(s, "_escuta_real", return_value=False), \
                mock.patch.object(s, "feixe", types.SimpleNamespace(theta_deg=None)):
            campos = s._campos_feixe("friday", 0.5)
        self.assertAlmostEqual(campos["free_deg"], 178, delta=1)


    async def test_caller_voice_on_the_jabra_does_nothing(self):
        self.assertIsNone(self.s.doa_trava)
        self.s.evento("caller_voice", {"turn_id": 1, "turn_ended": False})
        self.assertEqual(self.link.escritas, [])


class TestDoisFeixesLigacao(TestXvf3800):
    """Two-beam listening wired into the program (spec 2026-11-26): mode at connect, payloads, re-aim, traceability."""
    PALAVRA = {"whisper": False, "wake_word": "friday"}

    def _satelite(self, graus=45, tv=200):
        s = self._novo_satelite_xvf()
        s.cfg["tv_azimuth_deg"] = tv
        s.maestro.mudo = False
        patch = mock.patch.object(fs, "DIRECOES", os.path.join(self.d, "direcoes.ndjson"))
        patch.start()
        self.addCleanup(patch.stop)
        if graus is not None:
            agora = fs.time.monotonic()
            for dt in (0.6, 0.4, 0.2):
                s.doa_livre.alimentar(agora - dt, fs.math.radians(graus))
        return s

    def _conversa(self, **kw):
        import contextlib, io
        s = self._satelite(**kw)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            s.evento("palavra", dict(self.PALAVRA))
            s.proto._falou = True  # a request in one breath with the word, over before the connection
            s.evento("conectou")
        # 08/12: with no speech running, the connection sends that complete turn; the tests look at what follows it
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        F.mensagens.clear()
        return s, self._linhas(buf.getvalue())

    async def test_two_beam_mode_decided_at_connect(self):
        s, linhas = self._conversa()
        self.assertIs(F.conexoes[-1].dados["pi_turns"], True)
        self.assertTrue(s.maestro.pi_turns and s.dois_feixes)
        modo = next(l["two_beam_mode"] for l in linhas if "two_beam_mode" in l)
        self.assertEqual((modo["mode"], modo["reason"]), ("pi", "locked"))
        self.assertAlmostEqual(modo["beam_a_deg"], 45, delta=1)
        self.assertAlmostEqual(modo["beam_t_deg"], 200, delta=1)
        par = [vs for n, vs in self.link.escritas if n == "AEC_FIXEDBEAMSAZIMUTH_VALUES"][-1]
        self.assertAlmostEqual(par[0], fs.math.radians(45), places=3)
        self.assertAlmostEqual(par[1], fs.math.radians(200), places=3)
        self.assertTrue(os.path.exists(fs.DIRECOES))

    async def test_lock_failure_runs_pi_unlocked_by_default(self):
        # 13b: sem a trava a Pi continua dirigindo os turnos (chave pi_turns_without_lock ligada, o padrão)
        s, linhas = self._conversa(graus=None)  # no direction samples: nothing to lock on
        self.assertIs(F.conexoes[-1].dados.get("pi_turns"), True)
        self.assertEqual(F.conexoes[-1].dados.get("turn_mode"), "pi_unlocked")
        self.assertIs(s.maestro.pi_turns, True)
        modo = next(l["two_beam_mode"] for l in linhas if "two_beam_mode" in l)
        self.assertEqual((modo["mode"], modo["reason"]), ("pi_unlocked", "lock_failed"))

    async def test_not_permitted_conversations_print_why(self):
        s = self._satelite()
        s.cfg["two_beam_listening"] = False
        linhas = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertNotIn("pi_turns", F.conexoes[-1].dados)
        self.assertEqual(next(l["two_beam_mode"]["reason"] for l in linhas if "two_beam_mode" in l), "not_permitted")

    async def test_request_ended_before_connect_sends_the_pair_and_closes_the_window(self):
        import contextlib, io
        for before_opening in (True, False):  # claim delay: the segment ends before the conversation opens
            s = self._satelite()
            F.mensagens.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                s.evento("fala_comecou")
                if before_opening:
                    s.evento("fala_parou")
                s.evento("palavra", dict(self.PALAVRA))
                if not before_opening:
                    s._fim_payload, _ = s.ouvido.fala("fala_parou", fs.time.monotonic(), False, *s._beam_deg())
                    s.evento("fala_parou")
                self.assertEqual(F.mensagens, [])  # not connected yet
                s.proto._falou = True  # the request was said after the word
                s.evento("conectou")
            self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"], before_opening)
            self.assertEqual(F.mensagens[-1][1]["by"], "pause")
            self.assertFalse(s.janela_pi.aberta)
            self.assertIsNone(s._fim_payload)

    async def test_word_over_at_connect_opens_the_turn_and_the_request_still_belongs_to_it(self):
        """26/12: no speech at the connection and nothing was said yet: the turn stays open for the request."""
        import contextlib, io
        s = self._satelite()
        F.mensagens.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            s.evento("palavra", dict(self.PALAVRA))
            self.assertTrue(s.proto.em_carencia())
            s.evento("conectou")
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started"])
        self.assertEqual(F.mensagens[0][1]["opened_by"], "wake")
        self.assertTrue(s.fala_em_andamento)  # the capture thread starts its detector as "speaking"
        self.assertTrue(s.proto.aberto and s.proto.em_carencia())

    async def test_request_said_and_over_at_connect_sends_the_pair(self):
        import contextlib, io
        s = self._satelite()
        F.mensagens.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            s.evento("palavra", dict(self.PALAVRA))
            s.proto._falou = True  # two speech frames after the word: the request was said
            s.evento("conectou")
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        self.assertFalse(s.fala_em_andamento)

    async def test_a_word_that_waited_for_a_go_verdict_locks_with_the_time_of_the_word(self):
        import contextlib, io
        rel = self._relogio(100.0)
        s = self._satelite(graus=None)
        self._leituras(s, 45, 99.4, 99.6)  # before the word: the direction of the word
        self._leituras(s, 250, 99.7, 99.8)  # after the word (the time of the word is 99.65)
        s.disputa = DisputaFalsa(outros=1, veredito="go")
        valor = dict(self.PALAVRA, score=0.83, voice_dbfs=-31.5, captured_at=99.65)
        with mock.patch.object(s.doa_regra, "palavra", wraps=s.doa_regra.palavra) as palavra, \
                contextlib.redirect_stdout(io.StringIO()):
            s.evento("palavra", valor)
            await asyncio.sleep(0)
            s.disputa.liberar.set()
            await asyncio.sleep(0.01)
        self.assertEqual(palavra.call_args.kwargs["em"], 99.65)
        self.assertTrue(s.doa_trava.travado)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 45, delta=1)

    def _history_of(self, steps):
        """Runs `steps(s)` on a two-beam satellite with a wake direction waiting for the history; the commits made."""
        import contextlib, io
        s = self._satelite()
        s._ativacao_pendente = {"activation_id": None, "free_deg": 120.0, "beam": "auto"}
        commits = []
        with mock.patch.object(s, "_registrar_historico_escuta", side_effect=commits.append), \
                contextlib.redirect_stdout(io.StringIO()):
            steps(s, commits)
        return commits

    async def test_replayed_pair_of_ended_speech_does_not_commit_the_direction(self):
        def steps(s, commits):
            s.evento("fala_comecou")
            s.evento("palavra", dict(self.PALAVRA))
            s.evento("fala_parou")  # ended while connecting: a lone, maybe false, wake
            s.evento("conectou")
            self.assertEqual([m[0] for m in F.mensagens], ["speech_started"])  # 26/12: open for the request
            self.assertEqual(commits, [])
            s.evento("fim_decidido", "grace_empty")  # nothing was said
            self.assertEqual(commits, [])
            s.evento("fala_comecou")  # real speech afterwards still records the wake direction, once
            self.assertEqual(len(commits), 1)
            s.evento("fala_parou")
            s.evento("fala_comecou")
        self.assertEqual(len(self._history_of(steps)), 1)

    async def test_request_in_the_turn_of_the_word_commits_the_direction_at_its_end(self):
        def steps(s, commits):
            s.evento("palavra", dict(self.PALAVRA))
            s.evento("conectou")
            self.assertEqual(commits, [])  # the word alone
            s.evento("fim_decidido", "model")  # the server ended a turn with a request in it
        self.assertEqual(len(self._history_of(steps)), 1)

    async def test_request_in_the_turn_of_the_word_commits_the_direction_when_the_pi_ends_it(self):
        """No decision of the server (an old one, or the Pi's own limit): the detector's stop ends the turn."""
        for said in (True, False):
            def steps(s, commits):
                s.evento("palavra", dict(self.PALAVRA))
                s.evento("conectou")
                s.proto._falou = said
                s.evento("fala_parou")
            self.assertEqual(len(self._history_of(steps)), int(said), said)

    async def test_the_word_alone_without_pi_turns_does_not_commit_the_direction(self):
        def steps(s, commits):
            s.cfg["two_beam_listening"] = False
            s.evento("palavra", dict(self.PALAVRA))
            s._de_fora("turn_protocol", 1)  # the answer of the server came before `conectou`
            s.evento("conectou")
            self.assertTrue(s._word_turn)
        self.assertEqual(self._history_of(steps), [])

    async def test_speech_running_at_connect_commits_the_direction(self):
        def steps(s, commits):
            s.evento("fala_comecou")
            s.evento("palavra", dict(self.PALAVRA))
            s.evento("conectou")
        self.assertEqual(len(self._history_of(steps)), 1)

    async def test_sound_carrying_on_from_a_closed_conversation_does_not_commit(self):
        def steps(s, commits):
            s.evento("fala_comecou")  # a TV that keeps going
            s.evento("palavra", dict(self.PALAVRA))
            s.evento("conectou")
            commits.clear()
            s.evento("botao", "vermelho")
            s._ativacao_pendente = {"activation_id": None, "free_deg": 200.0, "beam": "auto"}
            s.evento("palavra", dict(self.PALAVRA))
            F.mensagens.clear()
            s.evento("conectou")
            self.assertEqual([m[0] for m in F.mensagens], ["speech_started"])  # the turn still opens
        self.assertEqual(self._history_of(steps), [])

    async def test_whisper_pair_at_connect_still_commits_the_direction(self):
        def steps(s, commits):
            s.evento("palavra", {"whisper": True, "wake_word": "friday"})
            s.fala_em_andamento = False
            s.evento("fala_parou")
            s.evento("conectou")
            self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        self.assertEqual(len(self._history_of(steps)), 1)

    async def test_speech_stopped_payload_has_stats_and_reason(self):
        s, _ = self._conversa()
        t = fs.time.monotonic()
        for i in range(5):
            s.energia.atualizar(t + i * 0.08, [4.0, 0.0, 1.0, 1.0])
            s.ouvido.alimentar(0.9, t + i * 0.08, True, True, "ouvindo")
        s.evento("fala_comecou")
        tipo, dados = F.mensagens[-1]  # 2026-12-14: a conversation that offered the turn protocol also carries turn ids
        self.assertEqual((tipo, dados["tv_active"]), ("speech_started", False))
        s._fim_payload, _ = s.ouvido.fala("fala_parou", t + 1, False, *s._beam_deg())
        s.evento("fala_parou")
        tipo, dados = F.mensagens[-1]
        self.assertEqual(tipo, "speech_stopped")
        self.assertEqual(dados["frames"]["caller"], 5)
        self.assertEqual(dados["by"], "pause")
        self.assertAlmostEqual(dados["beam_a_deg"], 45, delta=1)
        self.assertAlmostEqual(dados["beam_t_deg"], 200, delta=1)
        self.assertEqual(s.ouvido.det.estatisticas()["frames"]["caller"], 0)  # reset after each stop

    async def test_a_caller_turn_renews_the_ceiling_of_a_locked_conversation(self):
        s, _ = self._conversa()
        relogio = [0.0]
        s.doa_trava._relogio = lambda: relogio[0]
        s.doa_trava.renovar()  # the ceiling starts at 0 s on the fake clock
        relogio[0] = 80.0
        s.evento("fala_comecou")  # a turn of the caller at 80 s renews the 90 s ceiling
        relogio[0] = 150.0  # 70 s after the renewal, 150 s after the start
        s.doa_trava.tique()
        self.assertTrue(s.doa_trava.travado)
        relogio[0] = 171.0  # 91 s after the renewal
        s.doa_trava.tique()
        self.assertFalse(s.doa_trava.travado)

    async def test_the_word_time_reaches_the_connect_action_and_the_lock(self):
        s = self._satelite()
        agora = fs.time.monotonic()
        with mock.patch.object(s, "_travar_na_palavra", wraps=s._travar_na_palavra) as travar:
            s.evento("palavra", dict(self.PALAVRA, captured_at=agora - 0.35))
        self.assertEqual(travar.call_args.kwargs["valor"]["captured_at"], agora - 0.35)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 45, delta=1)

    async def test_the_capture_time_stays_out_of_the_server_offer_and_the_journal(self):
        import contextlib, io
        s = self._satelite()
        agora = fs.time.monotonic()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            s.evento("palavra", dict(self.PALAVRA, captured_at=agora - 0.35))
            s.evento("conectou")
        self.assertIn("pi_turns", F.conexoes[-1].dados)  # the connection went out with the two-beam payload
        self.assertNotIn("captured_at", json.dumps(F.conexoes[-1].dados))
        self.assertNotIn("captured_at", buf.getvalue())

    async def test_the_capture_time_is_dropped_by_the_payload_builder(self):
        import configuracao
        dados = configuracao.dados_conexao("sat", {"comodo": "sala"}, {"wake_word": "friday", "captured_at": 12.5})
        self.assertNotIn("captured_at", dados)
        self.assertEqual(dados["wake_word"], "friday")

    async def test_wake_word_inside_the_conversation_uses_the_time_of_the_word(self):
        s, _ = self._conversa()
        s.evento("ela_comecou")  # her answer: the word said over it
        agora = fs.time.monotonic()
        s.doa_livre._amostras.clear()
        for dt in (0.95, 0.85):  # before the connection's window, inside the word's
            s.doa_livre.alimentar(agora - dt, fs.math.radians(300))
        linhas = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA, captured_at=agora - 0.8)))
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 300, delta=1)
        self.assertEqual(next(l["two_beam_reaim"]["cause"] for l in linhas if "two_beam_reaim" in l), "wake_word")

    async def test_whisper_conversation_still_sends_empty_payloads(self):
        s = self._satelite()
        s.evento("palavra", {"whisper": True, "wake_word": "friday"})
        s.evento("conectou")
        self.assertEqual([m for m in F.mensagens if m[0].startswith("speech")][0], ("speech_started", {}))
        self.assertFalse(s.dois_feixes)

    async def test_mic_closing_for_a_recado_closes_the_open_window_first(self):
        s, _ = self._conversa()
        s.evento("fala_comecou")  # the caller is speaking: window open
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started"])
        s.evento("ela_comecou")  # her answer starts: only the word interrupts, so the mic closes
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        self.assertFalse(s.microfone_aberto)
        s.evento("fala_parou")  # swallowed by the maestro during the recado: no second stop
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])

    async def test_mic_closing_without_an_open_window_sends_nothing(self):
        s, _ = self._conversa()
        s.evento("ela_comecou")
        self.assertEqual(F.mensagens, [])

    async def test_one_summary_line_per_conversation(self):
        s, linhas = self._conversa()
        t = fs.time.monotonic()

        def tres_turnos():
            for n in range(3):
                for i in range(4):
                    s.energia.atualizar(t + n * 3 + i * 0.08, [4.0, 1.0, 1.0, 1.0])
                    s.ouvido.alimentar(0.9, t + n * 3 + i * 0.08, True, True, "ouvindo")
                s.evento("fala_comecou")
                s._fim_payload, _ = s.ouvido.fala("fala_parou", t + n * 3 + 1, False, *s._beam_deg())
                s.evento("fala_parou")
            s.evento("botao", "vermelho")
        linhas += self._imprimindo(tres_turnos)
        resumos = [l["two_beam_summary"] for l in linhas if "two_beam_summary" in l]
        self.assertEqual(len(resumos), 1)
        self.assertEqual((resumos[0]["turns"], resumos[0]["by"]["pause"], resumos[0]["release"]), (4, 4, "closed"))  # +1: the word's
        self.assertEqual(resumos[0]["frames"]["caller"], 12)
        chaves = {k for l in linhas for k in l if k.startswith("two_beam")}
        self.assertEqual(chaves, {"two_beam_mode", "two_beam_summary"})  # never per-frame lines
        self.assertFalse(s.dois_feixes or s.doa_trava.travado)

    async def test_the_beam_stays_after_her_answer(self):
        s, _ = self._conversa()
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")  # the first answer ends
        self.link.escritas.clear()

        class Cinco:  # five polls: the free beam at 120 degrees, with energy
            def read_bounded(self, nome):
                return [0.0, 0.0, 2.0, 0.0] if nome == "AEC_SPENERGY_VALUES" else [0.0, 0.0, fs.math.radians(120), 0.0]

        class Parar:
            def __init__(self): self.n = 5
            def wait(self, _):
                self.n -= 1
                return self.n < 0

        agora = fs.time.monotonic()
        linhas = self._imprimindo(lambda: fs.doa.ler_continuo(Cinco(), s.doa_livre, Parar(), relogio=lambda: agora,
                                                             energia=s.energia, ativo=s._escuta_dois_feixes))
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 45, delta=1)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_t), 200, delta=1)  # the TV beam stays
        self.assertFalse([l for l in linhas if "two_beam_reaim" in l])
        self.assertFalse([e for e in self.link.escritas if e[0] == "AEC_FIXEDBEAMSAZIMUTH_VALUES"])
        import contextlib, io
        s._agir("fim_da_resposta", None)  # the first answer ends: the two-beam lock is kept
        with contextlib.redirect_stdout(io.StringIO()):
            s.tique()  # the program's tick, with the free beam at 120 degrees in its buffer
        self.assertTrue(s.doa_trava.travado)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 45, delta=1)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_t), 200, delta=1)

    async def test_wake_word_inside_the_conversation_reaims_beam_a_without_reconnecting(self):
        s, _ = self._conversa()
        s.evento("ela_comecou")  # her answer: recado, mic closed
        agora = fs.time.monotonic()
        s.doa_livre._amostras.clear()
        for dt in (0.6, 0.4, 0.2):  # the free-running beam follows the second speaker (the fixed beams cannot)
            s.doa_livre.alimentar(agora - dt, fs.math.radians(300))
        n = len(F.conexoes)
        linhas = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertEqual(len(F.conexoes), n)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 300, delta=1)
        self.assertEqual(next(l["two_beam_reaim"]["cause"] for l in linhas if "two_beam_reaim" in l), "wake_word")

    async def test_word_reaim_line_carries_the_free_beam_polls(self):
        s, _ = self._conversa()
        s.evento("ela_comecou")  # her answer: the word said over it
        agora = fs.time.monotonic()
        s.doa_livre._amostras.clear(); s.doa_livre._polls.clear()
        for dt in (0.6, 0.4, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(300), bruto=(fs.math.radians(300), 1.5))
        linhas = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        ev = next(l["two_beam_reaim"] for l in linhas if "two_beam_reaim" in l)
        self.assertEqual(ev["cause"], "wake_word")
        self.assertEqual([p[1:] for p in ev["poll_log"]], [[300.0, 1.5]] * 3)

    async def test_unlocked_conversation_after_a_locked_one_reports_no_lock(self):
        s, _ = self._conversa()
        s.doa_trava.soltar("ceiling90")
        s.doa_trava.soltada_em = s.doa_trava.travada_desde + 5.0  # the first conversation held its lock for 5 s
        primeiro = next(l["two_beam_summary"] for l in self._imprimindo(lambda: s.evento("botao", "vermelho"))
                        if "two_beam_summary" in l)
        self.assertEqual((primeiro["lock_s"], primeiro["release"]), (5.0, "ceiling90"))
        # second conversation: the free beam has no readings, so the word does not lock (`pi_unlocked`)
        s.doa_livre._amostras.clear(); s.doa_livre._polls.clear()
        F.mensagens.clear()
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            s.evento("palavra", dict(self.PALAVRA))
            s.evento("conectou")
        modo = next(l["two_beam_mode"] for l in self._linhas(buf.getvalue()) if "two_beam_mode" in l)
        self.assertEqual(modo["mode"], "pi_unlocked")
        segundo = next(l["two_beam_summary"] for l in self._imprimindo(lambda: s.evento("botao", "vermelho"))
                       if "two_beam_summary" in l)
        self.assertEqual((segundo["lock_s"], segundo["release"]), (0.0, None))

    async def test_wake_word_reaim_ignores_a_direction_near_beam_a(self):
        s, _ = self._conversa()  # beam A at 45
        s.evento("ela_comecou")
        agora = fs.time.monotonic()
        s.doa_livre._amostras.clear()
        for dt in (0.6, 0.4, 0.2):
            s.doa_livre.alimentar(agora - dt, fs.math.radians(60))  # free beam within 30 degrees of beam A
        linhas = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertFalse([l for l in linhas if "two_beam_reaim" in l])  # no log line, no write
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 45, delta=1)

    async def test_green_button_during_the_callers_speech_closes_the_window_once(self):
        s, _ = self._conversa()
        s.evento("fala_comecou")  # the caller is speaking: window open
        s.evento("botao", "verde")
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        self.assertFalse(s.janela_pi.aberta)
        s.evento("fala_parou")  # the detector stop afterwards sends nothing more
        self.assertEqual([m[0] for m in F.mensagens].count("speech_stopped"), 1)

    async def test_caller_resuming_across_a_recado_keeps_a_window(self):
        s, _ = self._conversa()
        s.maestro.a.only_wake_word_interrupts = True
        s.evento("fala_comecou")
        s.evento("ela_comecou")  # she answers over the caller: stop, mic closed
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped"])
        s.evento("resposta_completa"); s.evento("ela_parou")  # the recado ends with the caller still talking
        self.assertEqual([m[0] for m in F.mensagens], ["speech_started", "speech_stopped", "speech_started"])
        self.assertTrue(s.janela_pi.aberta)
        s.evento("fala_parou")
        self.assertEqual([m[0] for m in F.mensagens][-1], "speech_stopped")
        self.assertFalse(s.janela_pi.aberta)

    async def test_poll_stops_reading_energies_once_the_beams_are_released(self):
        s, _ = self._conversa()
        self.assertTrue(s._escuta_dois_feixes())
        s.doa_trava.soltar("ceiling90")  # the 90 s ceiling
        self.assertTrue(s.dois_feixes)
        self.assertFalse(s._escuta_dois_feixes())  # energies go stale: the detector passes through
        s.dois_feixes = False
        self.assertFalse(s._escuta_dois_feixes())

    async def test_caller_events_are_not_journaled(self):
        s, _ = self._conversa()
        s.evento("fala_comecou")
        linhas = self._imprimindo(lambda: [s.evento("fala_quem_chamou") for _ in range(5)])
        self.assertEqual([l for l in linhas if l.get("evento") == "fala_quem_chamou"], [])

    async def test_summary_turns_count_only_stops_sent_to_the_bot(self):
        s, linhas = self._conversa()
        t = fs.time.monotonic()
        s.evento("fala_comecou")
        s.evento("ela_comecou")  # the maestro closes the window: one stop sent
        s._fim_payload, _ = s.ouvido.fala("fala_parou", t + 1, False, *s._beam_deg())
        s.evento("fala_parou")  # the detector's own stop is swallowed by the recado
        resumo = s.ouvido.fechar(t + 2, 1.0, "closed")["two_beam_summary"]
        self.assertEqual(resumo["turns"], 2)  # the word's turn at connect, then this one
        self.assertEqual(sum(resumo["by"].values()), 2)

    async def test_summary_lock_time_ends_at_the_ceiling_release(self):
        s, _ = self._conversa()
        s.doa_trava.soltar("ceiling90")
        s.doa_trava.soltada_em = s.doa_trava.travada_desde + 5.0
        linhas = self._imprimindo(lambda: s.evento("botao", "vermelho"))
        resumo = next(l["two_beam_summary"] for l in linhas if "two_beam_summary" in l)
        self.assertEqual((resumo["lock_s"], resumo["release"]), (5.0, "ceiling90"))


    # ---- soltar quando quem chamou fala de outro lugar (22/12, spec parte 4)
    def _relogio(self, agora):
        rel = _RelogioDeTeste(agora)
        p = mock.patch.object(fs, "time", rel)
        p.start()
        self.addCleanup(p.stop)
        return rel

    def _leituras(self, s, graus, ini, fim, passo=0.1):
        """Leituras do feixe livre a cada `passo` s, de `ini` a `fim` (os dois inclusive), em `graus`."""
        for k in range(round((fim - ini) / passo) + 1):
            s.doa_livre.alimentar(round(ini + k * passo, 6), fs.math.radians(graus))

    def _soltou_pela_voz_dela(self, s, rel):
        """A primeira resposta dela termina; quem chamou fala de novo (turno 2) de 150 graus; o servidor avisa. Devolve as linhas."""
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 150, 102.0, 104.0)
        rel.agora = 104.0
        s.evento("fala_parou")
        return self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))

    async def test_caller_who_moves_releases_the_beam_and_keeps_the_conversation(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        self.link.escritas.clear()
        linhas = self._soltou_pela_voz_dela(s, rel)
        self.assertFalse(s.doa_trava.travado)
        self.assertEqual(s.doa_trava.motivo_soltura, "caller_moved")
        self.assertIn(("AEC_FIXEDBEAMSONOFF", [0]), self.link.escritas)
        self.assertIsNone(s.anel._dir_fixa)  # the ring points nowhere
        self.assertIsNotNone(s.conexao)  # the conversation is still open
        self.assertTrue(s.dois_feixes)
        r = next(l["turn_direction"] for l in linhas if "turn_direction" in l)
        self.assertEqual((r["turn_id"], r["result"]), (2, "moved"))
        self.assertAlmostEqual(r["beam_a_deg"], 45.0, delta=0.5)

    async def test_caller_speaking_from_the_beam_does_not_release(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        self.link.escritas.clear()
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 60, 102.0, 104.0)
        rel.agora = 104.0
        s.evento("fala_parou")
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertTrue(s.doa_trava.travado)
        self.assertFalse([e for e in self.link.escritas if e[0] == "AEC_FIXEDBEAMSONOFF"])
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "near")

    async def test_a_turn_with_few_readings_is_judged_again_when_it_closes(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 150, 102.0, 102.3)  # four readings: too few while the turn is open
        rel.agora = 102.3
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": False}))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "few_readings")
        self.assertTrue(s.doa_trava.travado)
        self._leituras(s, 150, 102.4, 104.0)
        rel.agora = 104.0
        linhas = self._imprimindo(lambda: s.evento("fala_parou"))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "moved")
        self.assertFalse(s.doa_trava.travado)

    async def test_the_answer_closes_the_mic_while_the_caller_speaks_and_the_verdict_is_at_once(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 150, 102.0, 103.0)
        rel.agora = 103.0
        s.evento("ela_comecou")  # over the caller: the mic closes and the window with it
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": False}))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "moved")
        self.assertFalse(s.doa_trava.travado)

    async def test_the_server_ends_the_turn_before_the_pi_and_the_verdict_waits_for_fim_decidido(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 150, 102.0, 104.0)
        rel.agora = 104.0
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertFalse([l for l in linhas if "turn_direction" in l])
        self.assertTrue(s.doa_trava.travado)  # turn still open here: judged when the end arrives
        linhas = self._imprimindo(lambda: s.evento("fim_decidido", "model"))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "moved")
        self.assertFalse(s.doa_trava.travado)

    async def test_sound_at_200_degrees_during_her_answer_is_not_the_callers_turn(self):
        """The TV (20 readings, 200 degrees) is louder in count than the caller (13 readings, 45 degrees, 1.2 s) and
        comes during her answer, before the turn opens. A window that starts at her answer gives a mix, not `near`."""
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        rel.agora = 101.0
        s.evento("ela_comecou")
        self._leituras(s, 200, 100.5, 101.45, passo=0.05)  # 20 readings of the TV during her answer
        s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 45, 102.0, 103.2)  # 13 readings over 1.2 s
        rel.agora = 103.2
        s.evento("fala_parou")
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "near")
        self.assertTrue(s.doa_trava.travado)

    async def test_the_pause_that_ended_the_turn_is_not_part_of_it(self):
        """Wiring (22/12): the turn ends the pause before the decision. 2 s of TV after the caller are not the caller."""
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 45, 102.0, 104.0)  # the caller
        self._leituras(s, 150, 104.1, 106.0)  # 2 s of TV in the pause
        rel.agora = 106.0
        s.evento("caller_voice", {"turn_id": 2, "turn_ended": True})  # the server knows the end: pending
        s._pausa_fim = 2.0  # the capture thread's value for this decision
        linhas = self._imprimindo(lambda: s.evento("fim_decidido", "model"))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "near")
        self.assertTrue(s.doa_trava.travado)

    async def test_a_new_conversation_starts_with_no_turns_of_the_old_one(self):
        """Turn ids start again in each conversation (turn 2 in both). The second turn 2 is judged with its own readings."""
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 102.0
        s.evento("fala_comecou")
        self._leituras(s, 45, 102.0, 104.0)
        rel.agora = 104.0
        s.evento("fala_parou")
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "near")
        s.evento("botao", "vermelho")  # the first conversation ends
        rel.agora = 200.0
        self._leituras(s, 45, 199.4, 199.8)  # the word of the second conversation, at 45 degrees
        s.evento("palavra", dict(self.PALAVRA))
        s.evento("conectou")
        self.assertTrue(s.doa_trava.travado)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        rel.agora = 202.0
        s.evento("fala_comecou")  # turn 2 again
        self._leituras(s, 150, 202.0, 204.0)
        rel.agora = 204.0
        s.evento("fala_parou")
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "moved")
        self.assertFalse(s.doa_trava.travado)

    async def test_a_word_over_her_answer_does_not_lock_a_conversation_that_never_locked(self):
        """pi_unlocked (no lock at connect): the word over her answer goes through `_reapontar` and must not lock."""
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=None)
        self.assertFalse(s.doa_trava.travado)
        rel.agora = 105.0
        s.evento("ela_comecou")
        self._leituras(s, 300, 104.4, 104.8)
        self.link.escritas.clear()
        self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertFalse(s.doa_trava.travado)
        self.assertEqual([e for e in self.link.escritas if e[0] == "AEC_FIXEDBEAMSONOFF"], [])
        self.assertIsNone(s.anel._dir_fixa)

    async def test_a_turn_start_clears_a_stale_pause(self):
        s, _ = self._conversa(graus=45)
        s.evento("ela_comecou"); s.evento("resposta_completa"); s.evento("ela_parou")
        s._pausa_fim = 2.0  # left over from an earlier stop
        self._imprimindo(lambda: s.evento("fala_comecou"))
        self.assertIn("speech_started", [m[0] for m in F.mensagens])
        self.assertEqual(s._pausa_fim, 0.0)

    async def test_a_word_after_the_release_locks_on_the_new_place(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        self._soltou_pela_voz_dela(s, rel)
        self.assertFalse(s.doa_trava.travado)
        rel.agora = 105.0
        s.evento("ela_comecou")  # her answer again: the word said over it
        self._leituras(s, 300, 104.4, 104.8)
        self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertTrue(s.doa_trava.travado)
        self.assertAlmostEqual(fs.math.degrees(s.doa_trava.theta_a), 300, delta=1)
        self.assertAlmostEqual(s.anel._dir_fixa, 300, delta=1)

    async def test_a_conversation_that_never_locked_does_nothing(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=None)  # no direction: the Pi drives the turns, without a lock
        self.assertTrue(s.dois_feixes)
        self.assertFalse(s.doa_trava.travado)
        self.link.escritas.clear()
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 1, "turn_ended": False}))
        self.assertEqual(self.link.escritas, [])
        self.assertFalse([l for l in linhas if "turn_direction" in l])

    async def test_an_unknown_turn_or_a_released_beam_writes_and_prints_nothing(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        self.link.escritas.clear()
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 9, "turn_ended": False}))
        self.assertEqual((self.link.escritas, [l for l in linhas if "turn_direction" in l]), ([], []))
        self._soltou_pela_voz_dela(s, rel)
        self.link.escritas.clear()
        linhas = self._imprimindo(lambda: s.evento("caller_voice", {"turn_id": 2, "turn_ended": True}))
        self.assertEqual((self.link.escritas, [l for l in linhas if "turn_direction" in l]), ([], []))

    async def test_the_summary_says_the_release_was_the_callers(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        self._soltou_pela_voz_dela(s, rel)
        linhas = self._imprimindo(lambda: s.evento("botao", "vermelho"))
        resumo = next(l["two_beam_summary"] for l in linhas if "two_beam_summary" in l)
        self.assertEqual(resumo["release"], "caller_moved")

    async def test_the_maestro_never_gets_caller_voice(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        with mock.patch.object(s.maestro, "evento", wraps=s.maestro.evento) as evento:
            s._de_fora("caller_voice", {"turn_id": 2, "turn_ended": False})
        self.assertNotIn("caller_voice", [c.args[0] for c in evento.call_args_list])


    async def test_caller_voice_moved_with_failing_writes_keeps_the_program_and_the_conversation(self):
        rel = self._relogio(100.0)
        s, _ = self._conversa(graus=45)
        with mock.patch.object(self.link, "write", return_value=False):
            linhas = self._soltou_pela_voz_dela(s, rel)
        self.assertEqual(next(l["turn_direction"]["result"] for l in linhas if "turn_direction" in l), "moved")
        self.assertFalse(s.doa_trava.travado)
        self.assertIsNotNone(s.conexao)
        self.assertTrue(s.dois_feixes)
        self.link.escritas.clear()
        self._imprimindo(lambda: s.evento("botao", "vermelho"))  # the close writes the release again
        self.assertIn(("AEC_FIXEDBEAMSONOFF", [0]), self.link.escritas)
        self.assertIn(("AUDIO_MGR_OP_L", [8, 0]), self.link.escritas)

    async def test_a_one_beam_conversation_writes_a_failed_release_again_when_it_closes(self):
        s = self._satelite()
        s.cfg["two_beam_listening"] = False
        self._imprimindo(lambda: (s.evento("palavra", dict(self.PALAVRA)), s.evento("conectou")))
        self.assertTrue(s.doa_trava.travado)
        with mock.patch.object(self.link, "write", return_value=False):
            self._imprimindo(lambda: s._agir("fim_da_resposta", None))
        self.assertFalse(s.doa_trava.travado)
        self.link.escritas.clear()
        self._imprimindo(lambda: s.evento("tique"))
        self.assertNotIn(("AUDIO_MGR_OP_L", [8, 0]), self.link.escritas)  # not at each event: at the close
        self._imprimindo(lambda: s.evento("botao", "vermelho"))
        self.assertEqual(s.maestro.estado, "parada")
        self.assertEqual(self.link.escritas.count(("AUDIO_MGR_OP_L", [8, 0])), 1)
        self.link.escritas.clear()
        self._imprimindo(lambda: s.evento("tique"))
        self.assertEqual(self.link.escritas, [])


    async def test_a_close_that_fails_again_is_not_retried_at_each_tick(self):
        s = self._satelite()
        s.cfg["two_beam_listening"] = False
        self._imprimindo(lambda: (s.evento("palavra", dict(self.PALAVRA)), s.evento("conectou")))
        self.assertTrue(s.doa_trava.travado)
        escritas = []
        with mock.patch.object(self.link, "write", side_effect=lambda n, v: escritas.append(n) or False):
            self._imprimindo(lambda: s._agir("fim_da_resposta", None))
            self._imprimindo(lambda: s.evento("botao", "vermelho"))  # the close: the retry fails too
            self.assertEqual(s.maestro.estado, "parada")
            self.assertTrue(s.doa_trava.soltura_pendente)
            escritas.clear()
            linhas = []
            with mock.patch.object(s.doa_trava, "_log", linhas.append):
                self._imprimindo(lambda: [s.evento("tique") for _ in range(5)])
        self.assertNotIn("AUDIO_MGR_OP_L", escritas)
        self.assertEqual(linhas, [])

    async def test_the_idle_routing_ends_a_failed_release_so_the_listen_beam_stays(self):
        s = self._satelite()
        placa, falhar = {}, set()  # the fake board keeps OP_L; a register in `falhar` fails one time

        def write(nome, valores):
            self.link.escritas.append((nome, list(valores)))
            if nome in falhar:
                falhar.discard(nome)
                return False
            placa[nome] = list(valores)
            return True

        for patch in (mock.patch.object(self.link, "write", write), mock.patch.object(self.link, "read", placa.get),
                      mock.patch.object(fs.ouvinte_mod, "Ouvinte"),
                      mock.patch.object(fs.placa.MixerXvf, "escrever"),  # no `amixer` of the host
                      mock.patch.object(fs.Satelite, "_duracao_wav", staticmethod(lambda c: 0.02))):
            patch.start()
            self.addCleanup(patch.stop)
        s.feixe.aprendeu({"theta_deg": 120.0, "samples": 20}, time.time())
        s._ultimo_aprender = fs.time.monotonic()
        self._imprimindo(lambda: (s.evento("palavra", dict(self.PALAVRA)), s.evento("conectou")))
        self.assertTrue(s.doa_trava.travado)
        falhar.update({"AEC_FIXEDBEAMSONOFF", "AUDIO_MGR_OP_L"})  # the release at the close
        self._imprimindo(lambda: s.evento("botao", "vermelho"))
        self.assertEqual((s.maestro.estado, falhar, s._roteado), ("parada", set(), 120.0))
        self.assertEqual(placa["AUDIO_MGR_OP_L"], [6, 0])  # the idle routing wrote the board
        self.link.escritas.clear()
        os.makedirs(fs.ANUNCIOS, exist_ok=True)
        _wav(os.path.join(fs.ANUNCIOS, "abcd1234.wav"))
        self._imprimindo(lambda: s.anuncio("abcd1234"))
        self.assertEqual(s.maestro.estado, "anuncio")
        await s._anuncio_tarefa
        self.assertEqual(s.maestro.estado, "parada")
        self.assertEqual([n for n, _ in self.link.escritas if n.startswith(("AEC_FIXEDBEAMS", "AUDIO_MGR_OP"))], [])
        self.assertEqual(placa["AEC_FIXEDBEAMSONOFF"], [1])


class TestQuietRoom(TestXvf3800):
    """spec 2026-12-08 §6: gain for the end-of-speech detector in a quiet room, whisper only there."""
    PALAVRA = TestDoisFeixesLigacao.PALAVRA
    _satelite = TestDoisFeixesLigacao._satelite

    class Vad:
        def __init__(self): self.calls = []
        def reset_states(self): self.calls.append("reset")
        def predict(self, x, frame_size=480):
            self.calls.append((list(x), frame_size))
            return 0.9

    PCM = array.array("h", [1000, -1000]).tobytes()
    NP = types.SimpleNamespace(int16="int16", frombuffer=lambda b, dtype=None: array.array("h", b))

    def _open(self, floor, value=None, **cfg):
        """A wake-word conversation with `floor` stored at the wake; returns (satellite, quiet_room lines)."""
        s = self._satelite()
        s.cfg.update(cfg)
        s._floor_at_wake = floor
        lines = self._imprimindo(lambda: s.evento("palavra", dict(value or self.PALAVRA)))
        return s, [l["quiet_room"] for l in lines if "quiet_room" in l]

    async def test_quiet_wake_with_pi_turns_gets_the_gain(self):
        s, lines = self._open(-58.04)
        self.assertEqual(s._turn_gain_db, 12.0)
        self.assertEqual(lines, [{"floor_dbfs": -58.0, "gain_db": 12.0, "noise_filter": False}])

    async def test_pi_unlocked_conversation_gets_the_gain_too(self):
        s = self._satelite(graus=None)
        s._floor_at_wake = -58.0
        s.evento("palavra", dict(self.PALAVRA))
        self.assertEqual(F.conexoes[-1].dados.get("turn_mode"), "pi_unlocked")
        self.assertEqual(s._turn_gain_db, 12.0)

    async def test_no_gain_when_noisy_unknown_or_switched_off(self):
        for floor, cfg in ((-48.0, {}), (-50.0, {}), (None, {}), (-58.0, {"quiet_floor_dbfs": None}),
                           (None, {"quiet_floor_dbfs": None}), (-58.0, {"quiet_gain_db": 0})):
            s, lines = self._open(floor, **cfg)
            self.assertIsNone(s._turn_gain_db, (floor, cfg))
            self.assertEqual([l["gain_db"] for l in lines], [None], (floor, cfg))

    async def test_no_gain_without_pi_turns(self):
        s, lines = self._open(-58.0, two_beam_listening=False)
        self.assertNotIn("pi_turns", F.conexoes[-1].dados)
        self.assertIsNone(s._turn_gain_db)
        self.assertEqual(lines, [])
        s._turn_gain_db = 12.0  # a leftover never survives into the next connection
        s._agir("conectar", None)
        self.assertIsNone(s._turn_gain_db)

    async def test_closing_or_cancelling_the_conversation_clears_the_gain(self):
        for action in ("desconectar", "cancelar_conversa"):
            s, _ = self._open(-58.0)
            self.assertEqual(s._turn_gain_db, 12.0)
            s._agir(action, None)
            self.assertIsNone(s._turn_gain_db, action)

    async def test_right_after_a_restart_there_is_no_gain_and_no_whisper(self):
        s = self._satelite()
        self.assertIsNone(s._floor_at_wake)
        self.assertIsNone(s.room_floor.floor_dbfs())
        self.assertIsNone(s._whisper_threshold(s.room_floor.floor_dbfs()))
        s.evento("palavra", dict(self.PALAVRA))
        self.assertIsNone(s._turn_gain_db)

    async def test_whisper_threshold_only_in_a_quiet_room(self):
        s = self._satelite()
        self.assertEqual(s._whisper_threshold(-55.0), 5.5)
        self.assertIsNone(s._whisper_threshold(-48.0))
        s.cfg["quiet_floor_dbfs"] = None  # the rule is off: whisper as before
        self.assertEqual(s._whisper_threshold(-48.0), 5.5)
        self.assertEqual(s._whisper_threshold(None), 5.5)
        s.cfg["whisper_min_ratio_db"] = None
        self.assertIsNone(s._whisper_threshold(-55.0))

    async def test_the_wake_stores_the_floor(self):
        s = self._satelite()
        s._valor_palavra(False, "friday", 0.8)
        self.assertIsNone(s._floor_at_wake)
        for _ in range(100):
            s.room_floor.feed(array.array("h", [100] * 1280).tobytes())
        s._valor_palavra(False, "friday", 0.8)
        self.assertAlmostEqual(s._floor_at_wake, -50.3, delta=0.5)

    async def test_without_gain_the_end_of_speech_uses_the_wake_vad(self):
        s, vad = self._satelite(), self.Vad()
        self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.2)
        self.assertEqual(vad.calls, [])

    async def test_gain_uses_the_second_vad_reset_once_per_conversation(self):
        s, _ = self._open(-58.0)
        vad = self.Vad()
        with mock.patch.object(fs, "np", self.NP):
            self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.9)
            s._end_speech_prob(0.2, self.PCM, vad)
            loud = ([3981, -3981], 640)
            self.assertEqual(vad.calls, ["reset", loud, loud])
            # a new conversation resets again, even if the loop saw no frame without gain in between
            s._agir("desconectar", None)
            s._start_quiet_gain()
            vad.calls.clear()
            s._end_speech_prob(0.2, self.PCM, vad)
            self.assertEqual(vad.calls, ["reset", loud])

    class SileroVad(Vad):
        """What `end_vad.SileroEndVad` looks like to the program: the same two methods plus the flag."""
        drives_turns = True

    async def test_silero_is_the_end_of_speech_source_in_a_conversation_the_pi_drives_with_no_gain(self):
        s, vad = self._satelite(), self.SileroVad()
        s._turn_gain_db = None
        s.maestro.pi_turns = False
        self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.2)  # not a driven conversation: the wake VAD's value
        self.assertEqual(vad.calls, [])
        s.maestro.pi_turns = True
        with mock.patch.object(fs, "np", self.NP):
            self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.9)
            self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.9)
        raw = ([1000, -1000], 640)  # no gain: the raw frame
        self.assertEqual(vad.calls, ["reset", raw, raw, raw])  # reset once, when the conversation starts, then the frame before it
        s.maestro.pi_turns = False
        self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.2)  # conversation over
        s.maestro.pi_turns = True
        vad.calls.clear()
        with mock.patch.object(fs, "np", self.NP):
            s._end_speech_prob(0.2, self.PCM, vad)
        # 28/12: the next conversation starts clean, and hears the sound before it first (here 4 frames)
        self.assertEqual(vad.calls, ["reset"] + [raw] * 5)

    class CleanSuppressor:
        def clean(self, pcm):
            return array.array("h", [7, -7]).tobytes()

    async def _hears_in(self, floor, how):
        """What the detector hears in the first frame of a conversation opened with that noise floor."""
        s, vad = self._satelite(), self.SileroVad()
        s.speech_front.use(self.CleanSuppressor())
        with mock.patch.object(s.room_floor, "floor_dbfs", return_value=floor), mock.patch.object(fs, "np", self.NP):
            s._end_speech_prob(0.2, self.PCM, vad)
            lines = self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)) if how == "word"
                                     else s._agir("conectar", None))
            s.maestro.pi_turns = True
            s._end_speech_prob(0.2, self.PCM, vad)
        return vad.calls, [l["quiet_room"]["noise_filter"] for l in lines if "quiet_room" in l]

    async def test_in_a_noisy_room_the_detector_hears_the_filtered_sound(self):
        clean, raw = ([7, -7], 640), ([1000, -1000], 640)
        self.assertEqual(await self._hears_in(-38.0, "button"), (["reset", clean, clean], []))
        self.assertEqual(await self._hears_in(-48.0, "button"), (["reset", raw, raw], []))

    async def test_the_floor_at_the_word_decides_and_the_log_tells_it(self):
        for floor, filtered in ((-38.0, True), (-48.0, False)):
            s = self._satelite()
            s.speech_front.use(self.CleanSuppressor())
            s._floor_at_wake = floor
            lines = self._imprimindo(lambda: s._agir("conectar", dict(self.PALAVRA)))
            self.assertEqual(s.speech_front.filtered, filtered)
            self.assertEqual([l["quiet_room"]["noise_filter"] for l in lines if "quiet_room" in l], [filtered])

    async def test_after_her_answer_the_detector_starts_fresh(self):
        s, _ = self._open(-45.5)
        with mock.patch.object(s.speech_front, "renew_soon") as renew:
            s.evento("ela_comecou")
            renew.assert_not_called()
            s.evento("ela_parou")
        renew.assert_called_once_with()

    async def test_silero_hears_the_quiet_room_gain_in_front(self):
        s, _ = self._open(-58.0)
        vad = self.SileroVad()
        with mock.patch.object(fs, "np", self.NP):
            self.assertEqual(s._end_speech_prob(0.2, self.PCM, vad), 0.9)
        self.assertEqual(vad.calls, ["reset", ([3981, -3981], 640)])

    async def test_a_silero_that_breaks_hands_back_the_wake_vad_value_and_never_raises(self):
        class Broken(self.SileroVad):
            def predict(self, x, frame_size=480):
                raise RuntimeError("model died")
        s, vad = self._satelite(), Broken()
        s.maestro.pi_turns = True
        with mock.patch.object(fs, "np", self.NP):
            lines = self._imprimindo(lambda: s._end_speech_prob(0.2, self.PCM, vad))
            self.assertEqual(s._end_speech_prob(0.3, self.PCM, vad), 0.3)  # and it is not retried
        self.assertEqual([l for l in lines if "end_vad" in l], [{"end_vad": "failed", "error": "RuntimeError"}])
        self.assertEqual(vad.calls, ["reset"])

    def _piso_locked(self, s):
        with mock.patch.object(s.room_floor, "feed") as feed:
            s._alimentar_piso(self.PCM)
        return feed.call_args

    async def test_the_floor_is_told_that_the_beam_is_locked(self):
        s = self._satelite()
        self.assertEqual(self._piso_locked(s), mock.call(self.PCM, locked=False))
        self._imprimindo(lambda: s.evento("palavra", dict(self.PALAVRA)))
        self.assertTrue(s.doa_trava.travado)
        self.assertEqual(self._piso_locked(s), mock.call(self.PCM, locked=True))

    async def test_a_release_that_failed_counts_as_a_lock_for_the_floor(self):
        s = self._satelite()
        s.doa_trava.soltura_pendente = True  # the board is still on the fixed beam
        self.assertEqual(self._piso_locked(s), mock.call(self.PCM, locked=True))

    async def test_the_floor_on_the_jabra_is_never_locked(self):
        self.p_placa.stop()
        self.p_placa = mock.patch.object(fs.placa, "ler_placa", return_value="jabra")
        self.p_placa.start()
        s = fs.Satelite(asyncio.get_running_loop())
        self.assertIsNone(s.doa_trava)
        self.assertEqual(self._piso_locked(s), mock.call(self.PCM, locked=False))

    async def test_capture_loop_wiring(self):
        import inspect
        source = inspect.getsource(fs.Satelite.captura)
        body = source.split("while True:", 1)[1]
        self.assertIn("vad_end = end_vad.create(VAD,", source.split("while True:", 1)[0])  # Silero 6.2 or today's VAD
        self.assertIn("self._alimentar_piso(pcm)", body)
        self.assertLess(body.index("self.recentes.append(pcm)"), body.index("self._alimentar_piso(pcm)"))
        self.assertIn("dp.limiar_sussurro = self._whisper_threshold(self.room_floor.floor_dbfs())", body)
        self.assertIn('and not calculou and self.cfg.get("whisper_min_ratio_db") is not None', body)
        self.assertIn("prob_fala = self._end_speech_prob(voz, pcm, vad_end)", body)
        self.assertIn("self.speech_front.use(speech_front.create_suppressor(", source.split("while True:", 1)[0])
        self.assertIn("voz = float(vad.predict(x, frame_size=640))", body)  # the wake word keeps its level
        self.assertEqual(body.count('"turn_s"'), 1)
        self.assertIn('if self.maestro.estado in ESTADOS_DE_CONVERSA:  # not for every sound heard in the room all day\n'
                      '                    print(json.dumps({"turn_s"', body)
        self.assertIn("df.iniciar_falando()\n                turn_start = seq_q", body)
        self.assertIn("floor_dbfs", source.split("while True:", 1)[0])  # the activation/whisper log line


class TestXvf3800MudoRevisao(TestXvf3800):
    async def test_button_mute_is_saved_so_a_restart_keeps_it(self):
        # review I1: apply_startup writes the pin from cfg["mudo"]; a button mute must be recorded there
        s = self._novo_satelite_xvf()
        s.maestro.mudo = False
        s.evento("mudo", True)
        self.assertTrue(s.cfg["mudo"])
        self.assertTrue(fs.cfgmod.carregar(fs.CFG)["mudo"])

    async def test_undo_mute_never_lifts_a_mute_the_user_made(self):
        # review I2: a mute from HA or the button (cfg) stays when the network comes back
        s = self._novo_satelite_xvf()
        s.cfg["mudo"] = True
        self.link.escritas.clear()
        s._agir("desfazer_mudo", None)
        self.assertNotIn(("GPO_WRITE_VALUE", [30, 0]), self.link.escritas)


class TestLimiarDiario(Base):
    """Passo da manhã do limiar (spec 2026-12-19-wake-threshold-daily-apply): sem áudio, a VM e o disco simulados."""
    SHA = "a" * 64
    MANHA = __import__("datetime").datetime(2026, 12, 20, 7, 0)

    DE_HOJE = __import__("datetime").datetime(2026, 12, 20, 3, 0).timestamp()   # medido na madrugada de MANHA
    DE_ONTEM = __import__("datetime").datetime(2026, 12, 19, 3, 0).timestamp()

    def _resposta(self, limiar=0.3, taxa=0.02, sha=None, computed_at=None, **extra):
        r = {"ok": True, "hours": 40, "proposal": {"threshold": limiar, "rate": taxa},
             "verifier_sha256": sha or self.SHA, "computed_at": computed_at or self.DE_HOJE}
        r.update(extra)
        return r

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.estado = os.path.join(self.d, "estado", "limiar_diario.json")
        for p in (mock.patch.object(fs, "LIMIAR_DIARIO_ESTADO", self.estado),
                  mock.patch.object(fs.ld, "sha256_de", return_value=self.SHA)):
            p.start()
            self.addCleanup(p.stop)
        self.chamadas, self.avisos = [], []
        self.respostas = [self._resposta()]
        self.rotulos = []
        self.s._agente = lambda rota, corpo, timeout=180, rotulo="sala": (
            self.chamadas.append((rota, corpo)), self.rotulos.append(rotulo),
            self.respostas.pop(0) if self.respostas else {"ok": False})[2]
        self.s.emissor.emitir = lambda tipo, dados: self.avisos.append((tipo, dados))
        self.muda = []
        self.s.ao_mudar_config = lambda novo, origem="porta": (self.muda.append((novo, origem)),
                                                              setattr(self.s, "cfg", novo))
        self.s.cfg["comodo"] = "sala"
        self.s.cfg["palavras_extras"] = []  # só a friday; o teste da extra põe a dela
        self.s.cfg["verificador"] = "/home/jose/modelos/friday_verificador.pkl"  # ligado, como depois de um aprendizado
        self.s.maestro.estado = "parada"

    def _estado_gravado(self):
        with open(self.estado) as f:
            return json.load(f)

    async def test_ocupado_nao_faz_nada(self):
        for ocupa in (lambda: setattr(self.s.maestro, "estado", "ouvindo"),
                      lambda: setattr(self.s, "conexao", object()),
                      lambda: setattr(self.s.vozes, "ocupado", True)):
            self.s.maestro.estado, self.s.conexao, self.s.vozes.ocupado = "parada", None, False
            ocupa()
            self.assertEqual(self.s._limiar_diario_passo(self.MANHA), [])
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.avisos, [])
        self.assertFalse(os.path.exists(self.estado))

    async def test_fora_da_janela(self):
        for agora in (self.MANHA.replace(hour=6, minute=14), self.MANHA.replace(hour=9, minute=31)):
            self.assertEqual(self.s._limiar_diario_passo(agora), [])
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.avisos, [])

    async def test_aplica_grava_e_avisa_uma_vez(self):
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)
        self.assertEqual(fs.cfgmod.carregar(fs.CFG)["limiar_palavra"], 0.3)  # gravado em disco
        self.assertEqual(len(self.muda), 1)
        self.assertEqual(self.muda[0][1], "config")
        self.assertEqual(self.avisos, [("aviso", {"aviso": "wake_threshold_changed", "word": "Friday",
                                                   "old": 0.5, "new": 0.3, "rate": 0.02})])
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})
        self.respostas.append(self._resposta(0.2))  # o mesmo dia, 30 min depois: nada de novo
        self.assertEqual(self.s._limiar_diario_passo(self.MANHA.replace(minute=30)), [])
        self.assertEqual(len(self.muda), 1)
        self.assertEqual(len(self.avisos), 1)
        self.assertEqual(len(self.chamadas), 1)

    async def test_reinicio_no_mesmo_dia_nao_repete(self):
        self.s._limiar_diario_passo(self.MANHA)
        self.chamadas.clear()
        self.avisos.clear()
        self.respostas.append(self._resposta(0.2))
        novo = fs.Satelite(asyncio.get_running_loop())  # programa novo: mesmo arquivo de estado, memória zerada
        self.addCleanup(novo._parar_alarme)
        novo.cfg["limiar_palavra"], novo.cfg["palavras_extras"] = 0.5, []
        novo.maestro.estado = "parada"
        novo._agente = self.s._agente
        novo.emissor.emitir = self.s.emissor.emitir
        self.assertEqual(novo._limiar_diario_passo(self.MANHA.replace(minute=45)), [])
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.avisos, [])
        self.assertEqual(novo.cfg["limiar_palavra"], 0.5)

    async def test_dia_seguinte_aplica_de_novo(self):
        self.s._limiar_diario_passo(self.MANHA)
        self.respostas.append(self._resposta(0.25))
        r = self.s._limiar_diario_passo(self.MANHA.replace(day=21))
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.25)

    async def test_vm_fora_tenta_de_novo(self):
        self.respostas[:] = [{"ok": False, "error": "TimeoutError"}, self._resposta()]
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0]["acao"], "nada")
        self.assertTrue(r[0]["motivo"].startswith("vm fora"))
        self.assertFalse(os.path.exists(self.estado))  # não marcou o dia
        self.assertEqual(self.avisos, [])
        r = self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)

    async def test_falha_ao_gravar_sem_aviso(self):
        with mock.patch.object(fs.cfgmod, "gravar", side_effect=OSError("disco cheio")):
            r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0]["acao"], "aplicar")
        self.assertEqual(self.avisos, [])
        self.assertEqual(self.muda, [])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertFalse(os.path.exists(self.estado))  # tenta de novo em 30 min
        self.respostas.append(self._resposta())
        self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)
        self.assertEqual(len(self.avisos), 1)

    async def test_envia_quando_vm_sem_verificador(self):
        self.respostas[:] = [{"ok": False, "error": "none"}, {"ok": True, "queued": True}]
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0]["acao"], "enviar")
        rota, corpo = self.chamadas[-1]
        self.assertEqual(rota, "/v1/local/wake_rates")
        self.assertEqual(corpo, {"word": "friday", "verifier": "/home/jose/modelos/friday_verificador.pkl",
                                 "model": "/home/jose/modelos/friday.onnx",
                                 "voice_threshold": self.s.cfg["limiar_voz_palavra"], "previous": 0.5,
                                 "words": ["friday"], "device": "sala"})
        self.assertEqual(self.chamadas[0][0], "/v1/local/wake_rates/result")
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)  # só enviou, não mudou nada
        self.assertEqual(self.avisos, [])
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})

    async def test_outro_verificador_envia_e_nao_muda(self):
        self.respostas[:] = [self._resposta(sha="b" * 64), {"ok": True}]
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0]["acao"], "enviar")
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)

    async def test_mudanca_dentro_do_ruido_resolve_o_dia_so_com_a_medida_de_hoje(self):
        """26/12: kept value = no change and no notice; like "same value", only tonight's result closes the day."""
        def ruido(**k):
            r = self._resposta(0.3, **k)
            r["proposal"]["support"] = {"0.3": 0.6, "0.5": 0.4}
            return r
        self.respostas[:] = [ruido(computed_at=self.DE_ONTEM)]
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([(d["acao"], d["motivo"]) for d in r], [("nada", fs.vfmod.MOTIVO_RUIDO)])
        self.assertFalse(os.path.exists(self.estado))
        self.respostas[:] = [ruido()]
        self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})
        self.assertEqual((self.s.cfg["limiar_palavra"], self.avisos, self.muda), (0.5, [], []))

    async def test_resultado_de_ontem_com_o_mesmo_valor_nao_resolve_o_dia(self):
        """A VM pode terminar a medida desta madrugada depois das 06:15: até lá ela guarda a de ontem."""
        self.s.cfg["limiar_palavra"] = 0.3
        self.respostas[:] = [self._resposta(0.3, computed_at=self.DE_ONTEM)]
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([(d["acao"], d["motivo"]) for d in r], [("nada", "mesmo valor")])
        self.assertFalse(os.path.exists(self.estado))  # o dia continua aberto
        self.respostas[:] = [self._resposta(0.25)]  # 30 min depois a VM já terminou
        r = self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.25)
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})

    async def test_resultado_de_ontem_com_motivo_da_sala_tambem_espera(self):
        r = self._resposta(computed_at=self.DE_ONTEM)
        r["proposal"] = {"threshold": None, "reason": "room_audio"}
        self.respostas[:] = [r]
        self.s._limiar_diario_passo(self.MANHA)
        self.assertFalse(os.path.exists(self.estado))

    async def test_resultado_de_ontem_com_valor_novo_aplica_e_resolve(self):
        self.respostas[:] = [self._resposta(0.3, computed_at=self.DE_ONTEM)]  # o valor vale: é do mesmo verificador
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})

    async def test_verificador_ilegivel_nao_chama_a_vm(self):
        with mock.patch.object(fs.ld, "sha256_de", return_value=None):
            r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([(d["acao"], d["motivo"]) for d in r], [("nada", "sem verificador")])
        self.assertEqual(self.chamadas, [])

    async def test_verificador_desligado_nao_chama_a_vm_e_nao_muda(self):
        self.s.cfg["verificador"] = None  # o arquivo fica, a configuração o desliga
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0], {"acao": "nada", "motivo": "verificador desligado", "palavra": "friday"})
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])

    async def test_manual_nunca_muda_e_nao_chama_a_vm(self):
        self.s.cfg["limiar_palavra_manual"] = True
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(r[0], {"acao": "nada", "motivo": "manual", "palavra": "friday"})
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])

    async def test_palavra_extra_aplica_so_o_limiar_dela(self):
        self.s.cfg["palavras_extras"] = [{"nome": "sexta_feira", "arquivo": "/home/jose/modelos/sexta_feira.onnx",
                                          "limiar": 0.5, "modo": "ativa", "paciencia": 2,
                                          "verificador": "/home/jose/modelos/sexta_feira_verificador.pkl"}]
        self.s.cfg["limiar_palavra_manual"] = True  # a friday é do dono: só a extra muda
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual([(d["palavra"], d["acao"]) for d in r], [("friday", "nada"), ("sexta_feira", "aplicar")])
        self.assertEqual(self.s.cfg["palavras_extras"][0]["limiar"], 0.3)
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos[0][1]["word"], "Sexta-feira")

    async def test_sem_mudanca_real_nao_grava_nem_avisa(self):
        # a VM propõe 0,301 (aplicar), mas o valor guardado com 2 casas já é 0,3: nada a gravar, o dia fica resolvido
        self.s.cfg["limiar_palavra"] = 0.3
        with mock.patch.object(fs.ld, "decidir", return_value={"acao": "aplicar", "anterior": 0.3, "novo": 0.3,
                                                                 "taxa": 0.02}), \
                mock.patch.object(fs.cfgmod, "gravar") as grava:
            r = self.s._limiar_diario_passo(self.MANHA)
        grava.assert_not_called()
        self.assertEqual(self.avisos, [])
        self.assertEqual(self.muda, [])
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})
        self.assertEqual(r[0]["acao"], "nada")

    async def test_da_thread_a_mudanca_roda_no_laco(self):
        import threading
        quem = []
        original = self.s._aplicar_limiar_diario
        self.s._aplicar_limiar_diario = lambda p, d: (quem.append(threading.current_thread()), original(p, d))[1]
        r = await asyncio.to_thread(self.s._limiar_diario_passo, self.MANHA, self.s._no_loop)
        self.assertEqual([d["acao"] for d in r], ["aplicar"])
        self.assertEqual(quem, [threading.main_thread()])  # a rede na thread, a configuração no laço
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)

    async def test_tique_nao_roda_fora_da_janela_nem_antes_da_hora(self):
        chamadas = []
        self.s._limiar_diario_passo = lambda agora, no_loop=None: chamadas.append(agora)
        with mock.patch.object(fs.ld, "na_janela", return_value=False):
            self.s._limiar_diario_tique(1000.0)
        self.assertEqual(chamadas, [])
        self.s._limiar_diario_em = 0.0
        with mock.patch.object(fs.ld, "na_janela", return_value=True):
            self.s._limiar_diario_tique(1000.0)
            for _ in range(50):
                if chamadas:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(chamadas), 1)
            self.s._limiar_diario_tique(1001.0)  # dentro dos 30 min: não repete
            await asyncio.sleep(0.05)
        self.assertEqual(len(chamadas), 1)

    async def test_ocupado_depois_da_resposta_da_vm_nao_aplica_nem_marca(self):
        antigo = self.s._agente

        def agente(rota, corpo, timeout=180, rotulo="sala"):  # a conversa abre enquanto a VM responde
            self.s.maestro.estado = "ouvindo"
            return antigo(rota, corpo, timeout, rotulo)
        self.s._agente = agente
        r = self.s._limiar_diario_passo(self.MANHA)
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])
        self.assertEqual(self.muda, [])
        self.assertFalse(os.path.exists(self.estado))
        self.s._agente = antigo
        self.s.maestro.estado = "parada"
        self.respostas.append(self._resposta())
        self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)

    async def test_envio_que_falha_tenta_de_novo(self):
        self.respostas[:] = [{"ok": False, "error": "none"}, {"ok": False, "error": "TimeoutError"},
                             {"ok": False, "error": "none"}, {"ok": True, "queued": True}]
        self.s._limiar_diario_passo(self.MANHA)
        self.assertFalse(os.path.exists(self.estado))  # o envio falhou: não gasta o dia
        self.s._limiar_diario_passo(self.MANHA.replace(minute=45))
        self.assertEqual(self._estado_gravado(), {"friday": "2026-12-20"})
        n = len(self.chamadas)
        self.s._limiar_diario_passo(self.MANHA.replace(minute=50))
        self.assertEqual(len(self.chamadas), n)  # enviou com sucesso: no máximo um envio por dia

    async def test_chamadas_do_passo_levam_o_rotulo_do_passo_diario(self):
        self.respostas[:] = [{"ok": False, "error": "none"}, {"ok": True, "queued": True}]
        self.s._limiar_diario_passo(self.MANHA)  # um resultado e um envio
        self.assertEqual(self.rotulos, ["limiar_diario", "limiar_diario"])

    async def test_agente_registra_o_rotulo_pedido_e_sala_por_padrao(self):
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"ok": true}'
        self.s.cfg["agente_url"], self.s.cfg["senha_porta_local"] = "http://127.0.0.1:1", "x"
        with mock.patch.object(fs.urllib.request, "urlopen", return_value=Resp()), \
                mock.patch("builtins.print") as imprime:
            fs.Satelite._agente(self.s, "/v1/local/wake_rates/result", {"word": "friday"})
            fs.Satelite._agente(self.s, "/v1/local/wake_rates/result", {"word": "friday"}, rotulo="limiar_diario")
        linhas = [json.loads(c.args[0]) for c in imprime.call_args_list if c.args]
        self.assertEqual([l["aprendizagem"] for l in linhas], ["sala", "limiar_diario"])

    async def test_ocupado_registra_uma_vez_por_dia_e_fecha_na_ultima_tentativa(self):
        self.s.maestro.estado = "ouvindo"
        with mock.patch("builtins.print") as imprime:
            for hora, minuto in ((7, 0), (7, 30), (8, 0)):
                self.s._limiar_diario_passo(self.MANHA.replace(hour=hora, minute=minuto))
        linhas = [json.loads(c.args[0]) for c in imprime.call_args_list if c.args]
        self.assertEqual(linhas, [{"limiar_diario": "ocupado"}])  # só a primeira tentativa do dia
        with mock.patch("builtins.print") as imprime:
            self.s._limiar_diario_passo(self.MANHA.replace(hour=9, minute=15))  # 09:45 já é fora da janela
        linhas = [json.loads(c.args[0]) for c in imprime.call_args_list if c.args]
        self.assertEqual(linhas, [{"limiar_diario": "friday", "acao": "pulado", "motivo": "ocupado"}])
        with mock.patch("builtins.print") as imprime:  # no dia seguinte volta a registrar a primeira
            self.s._limiar_diario_passo(self.MANHA.replace(day=21))
        linhas = [json.loads(c.args[0]) for c in imprime.call_args_list if c.args]
        self.assertEqual(linhas, [{"limiar_diario": "ocupado"}])
        self.assertEqual(self.chamadas, [])

    async def test_ultima_tentativa_ocupada_so_cita_as_palavras_nao_resolvidas(self):
        self.s.cfg["palavras_extras"] = [{"nome": "sexta_feira", "arquivo": "/home/jose/modelos/sexta_feira.onnx",
                                          "limiar": 0.5, "modo": "ativa", "paciencia": 2,
                                          "verificador": "/home/jose/modelos/sexta_feira_verificador.pkl"}]
        self.s._marcar_limiar_diario("friday", "2026-12-20")  # a friday já foi resolvida hoje
        self.s.maestro.estado = "ouvindo"
        with mock.patch("builtins.print") as imprime:
            self.s._limiar_diario_passo(self.MANHA.replace(hour=9, minute=15))
        linhas = [json.loads(c.args[0]) for c in imprime.call_args_list if c.args]
        self.assertEqual([l["limiar_diario"] for l in linhas if l.get("acao")], ["sexta_feira"])

    async def test_falha_ao_gravar_o_estado_nao_repete_o_envio_ate_reiniciar(self):
        self.respostas[:] = [{"ok": False, "error": "none"}, {"ok": True, "queued": True}]
        with mock.patch.object(fs.os, "replace", side_effect=OSError("disco cheio")), \
                mock.patch("builtins.print"):
            self.s._limiar_diario_passo(self.MANHA)
            n = len(self.chamadas)
            self.respostas[:] = [{"ok": False, "error": "none"}, {"ok": True, "queued": True}]
            self.s._limiar_diario_passo(self.MANHA.replace(minute=30))
        self.assertEqual(n, 2)  # resultado + envio
        self.assertEqual(len(self.chamadas), n)  # o dia ficou na memória: nenhum segundo envio
        self.assertFalse(os.path.exists(self.estado))

    async def test_falha_ao_gravar_o_estado_vai_para_o_diario(self):
        self.s._limiar_diario_passo(self.MANHA)  # cria a pasta; depois o arquivo vira diretório e a escrita falha
        os.remove(self.estado)
        os.mkdir(self.estado)
        with mock.patch("builtins.print") as imprime:
            self.s._marcar_limiar_diario("friday", "2026-12-20")
        linhas = [c.args[0] for c in imprime.call_args_list if c.args]
        self.assertTrue(any("limiar_diario_estado_erro" in l for l in linhas), linhas)

    async def test_tique_com_falha_ao_iniciar_a_thread_solta_a_trava(self):
        with mock.patch.object(fs.ld, "na_janela", return_value=True), \
                mock.patch.object(fs.threading.Thread, "start", side_effect=RuntimeError("sem threads")), \
                mock.patch("builtins.print") as imprime:
            self.s._limiar_diario_tique(1000.0)
        self.assertFalse(self.s._limiar_diario_rodando)
        self.assertTrue(any("limiar_diario_erro" in str(c.args[0]) for c in imprime.call_args_list if c.args))
