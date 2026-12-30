"""cd voice_gateway && python3 -m unittest test_anuncios -v   (spec 2026-11-20 satellite announcements, Flow 4)"""
import asyncio, hashlib, io, json, os, struct, tempfile, time, types, unittest, wave
from unittest import mock

import anuncios as an
import canal_casa as cc
import voice_settings as vs

SATS = {
    "sat-0a1b2c": {"comodo": "Sala", "senha": "a" * 43, "ip": "192.0.2.15"},
    "sat-0d1e2f": {"comodo": "Quarto", "senha": "b" * 43, "ip": "192.0.2.16"},
}
PCM = b"\x01\x00\x02\x00" * 100  # 200 frames, 24 kHz mono


class Deps:
    """IO simulado: relógio falso, TTS contado, satélites com respostas roteirizadas por IP."""

    def __init__(self, pasta, ajustes=None):
        self.satelites = dict(SATS)
        self.wifi = {"sat-0a1b2c": "192.0.2.8", "sat-0d1e2f": "192.0.2.9"}
        self.cache = an.Cache(pasta)
        self.ajustes = ajustes or vs.tts({}, ambiente={})
        self.roteiro = {}  # ip -> lista de respostas (str ou Exception); a última se repete
        self.enviados = []  # (ip, anuncio_id, tamanho do corpo)
        self.idades = []  # (ip, X-Announcement-Age enviado)
        self.tts_chamadas = []
        self.tts_erro = None
        self.tts_atraso = 0
        self.atraso_envio = {}  # ip -> segundos (reais) antes de a Pi responder
        self.primeira_rodada_s = 0.4  # o real é 18 s; aqui cabe no teste
        self.registros, self.usos = [], []
        self.agora_ = 1000.0
        self.dormidas = []
        self.stream = None
        self.chime = CHIME
        self.pausa_entre_s = 0  # the real 1 s has its own test
        self.syncs = []  # (ip, sync) of each request
        self.gates = {}  # ip -> asyncio.Event the satellite waits for before it answers

    def campainha(self):
        return self.chime

    def ajustes_tts(self):
        return self.ajustes

    async def tts(self, ajustes, texto):
        self.tts_chamadas.append((dict(ajustes), texto))
        if self.tts_atraso:
            await asyncio.sleep(self.tts_atraso)
        if self.tts_erro:
            raise self.tts_erro
        return PCM, {"input_text": 10, "output_audio": 50}

    async def ip_wifi(self, sid):
        return self.wifi.get(sid)

    async def enviar(self, ip, senha, anuncio_id, wav, idade_s, sync=False):
        assert wav[:4] == b"RIFF"
        assert isinstance(idade_s, int) and idade_s >= 0
        self.enviados.append((ip, anuncio_id, len(wav)))
        self.idades.append((ip, idade_s))
        self.syncs.append((ip, sync))
        if ip in self.gates:
            await self.gates[ip].wait()
        if self.atraso_envio.get(ip):
            await asyncio.sleep(self.atraso_envio[ip])
        fila = self.roteiro.get(ip)
        if not fila:
            raise ConnectionError(ip)
        r = fila.pop(0) if len(fila) > 1 else fila[0]
        if isinstance(r, Exception):
            raise r
        return r

    def registrar(self, linha):
        self.registros.append(linha)

    def registrar_uso(self, anuncio_id, modelo, uso):
        self.usos.append((anuncio_id, modelo, uso))

    def agora(self):
        return self.agora_

    async def dormir(self, s):
        self.dormidas.append(s)
        self.agora_ += s
        await asyncio.sleep(0)


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.deps = Deps(os.path.join(self._tmp.name, "cache"))
        self.saude = os.path.join(self._tmp.name, "tts-health.json")  # o contador de falhas de TTS (spec 2026-11-24)
        antes = os.environ.get("FRIDAY_TTS_HEALTH")
        os.environ["FRIDAY_TTS_HEALTH"] = self.saude
        self.addCleanup(lambda: os.environ.__setitem__("FRIDAY_TTS_HEALTH", antes) if antes is not None
                        else os.environ.pop("FRIDAY_TTS_HEALTH", None))

    async def anunciar(self, corpo=None, **kw):
        r = await an.anunciar(corpo or {"text": "O jantar está pronto"}, self.deps)
        await an.aguardar_pendentes()
        return r


class TestValidar(unittest.TestCase):
    def test_contrato_do_pedido_do_agente(self):
        """announce_request.json é o corpo que o agente do servidor posta (tests/agents/test_announce.py o confere
        do outro lado): o bot tem de aceitá-lo como está. Dois lados com nomes de campo diferentes recusavam
        todo anúncio real como `invalid`."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "announce_request.json"),
                  encoding="utf-8") as f:
            corpo = json.load(f)
        self.assertEqual(set(corpo), {"text", "satellites"})
        self.assertEqual(an.validar(corpo, SATS), (corpo["text"], corpo["satellites"]))

    def test_sem_satelites_vale_todos(self):
        self.assertEqual(an.validar({"text": " Oi "}, SATS), ("Oi", ["sat-0a1b2c", "sat-0d1e2f"]))

    def test_lista_explicita(self):
        self.assertEqual(an.validar({"text": "Oi", "satellites": ["sat-0d1e2f"]}, SATS)[1], ["sat-0d1e2f"])

    def test_recusas(self):
        for corpo in (None, [], {"text": "   "}, {"text": "x" * 501}, {"text": 5}, {},
                      {"text": "Oi", "satellites": "sat-0a1b2c"},
                      {"text": "Oi", "satellites": []}):
            with self.assertRaises(ValueError, msg=repr(corpo)):
                an.validar(corpo, SATS)

    def test_limite_500_vale(self):
        self.assertEqual(len(an.validar({"text": "x" * 500}, SATS)[0]), 500)


class TestWav(unittest.TestCase):
    def test_48k_estereo_com_o_dobro_de_quadros(self):
        w = wave.open(io.BytesIO(an.wav_48k_estereo(PCM)))
        self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (48000, 2, 2))
        self.assertEqual(w.getnframes(), 2 * len(PCM) // 2)
        dados = w.readframes(w.getnframes())
        self.assertEqual(dados[0:2], dados[2:4])  # canais iguais


def _wav(frames: bytes, rate: int, canais: int, extra: bytes = b"") -> bytes:
    """A complete WAV file as the TTS returns it: RIFF header, data chunk and optionally a trailing chunk."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(canais)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    b = buf.getvalue() + extra
    return b[:4] + struct.pack("<I", len(b) - 8) + b[8:]


LIST_CHUNK = b"LIST" + struct.pack("<I", 12) + b"INFOISFTabcd"


class BlobTest(unittest.TestCase):
    def test_blob_wav_drops_trailing_chunk(self):
        amostras = struct.pack("<100h", *[100, -100] * 50)
        blob = _wav(amostras, 24000, 1, LIST_CHUNK)
        pcm, rate = an.pcm_do_blob(blob, "audio/wav")
        self.assertEqual(rate, 24000)
        self.assertEqual(pcm, amostras)  # first sample is audio (not "RIFF"), nothing from the LIST chunk

    def test_blob_raw_unchanged(self):
        self.assertEqual(an.pcm_do_blob(PCM + b"\x07", "audio/L16;codec=pcm;rate=24000"), (PCM, 24000))

    def test_blob_wav_stereo_48k(self):
        blob = _wav(struct.pack("<20h", *[200, 0] * 10), 48000, 2)
        pcm, rate = an.pcm_do_blob(blob, "audio/wav")
        self.assertEqual(rate, 48000)
        self.assertEqual(pcm, struct.pack("<10h", *[100] * 10))

    def test_blob_wav_invalid_raises(self):
        with self.assertRaises(RuntimeError):
            an.pcm_do_blob(b"RIFF" + b"\x00" * 10, "audio/wav")

    def test_blob_wav_not_16_bit_raises(self):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(1)
            w.setframerate(24000)
            w.writeframes(b"\x80" * 10)
        with self.assertRaises(RuntimeError):
            an.pcm_do_blob(buf.getvalue(), "audio/wav")

    def test_chave_has_version(self):
        t = vs.tts({}, ambiente={})
        antiga = hashlib.sha256(f"{t['voice']}\n{t['model']}\nnormal\noi".encode()).hexdigest()
        self.assertNotEqual(an.chave(t, "oi"), antiga)
        self.assertEqual(an.chave(t, "oi"), an.chave(dict(t), "oi"))


class TestFalarUnwrapsWav(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(__import__("importlib").util.find_spec("pipecat"), "falar() imports whisper_mode (pipecat)")
    async def test_falar_unwraps_wav(self):
        amostras = struct.pack("<100h", *[100, -100] * 50)
        blob = _wav(amostras, 24000, 1, LIST_CHUNK)
        part = types.SimpleNamespace(inline_data=types.SimpleNamespace(data=blob, mime_type="audio/wav"))
        resp = types.SimpleNamespace(candidates=[types.SimpleNamespace(content=types.SimpleNamespace(parts=[part]))],
                                     usage_metadata=None)

        async def gerar(**kw):
            return resp

        client = types.SimpleNamespace(aio=types.SimpleNamespace(models=types.SimpleNamespace(generate_content=gerar)))
        pcm, _ = await an.falar(client, vs.tts({}, ambiente={}), "oi")
        self.assertEqual(pcm, amostras)
        self.assertNotIn(b"RIFF", pcm)

    @unittest.skipUnless(__import__("importlib").util.find_spec("pipecat"), "falar() imports whisper_mode (pipecat)")
    async def test_rate_goes_in_the_style_and_never_in_the_text(self):
        part = types.SimpleNamespace(inline_data=types.SimpleNamespace(data=b"\x01\x00" * 10, mime_type="audio/L16;rate=24000"))
        resp = types.SimpleNamespace(candidates=[types.SimpleNamespace(content=types.SimpleNamespace(parts=[part]))],
                                     usage_metadata=None)
        calls = []

        async def gerar(**kw):
            calls.append(kw["contents"].parts[0])
            return resp

        client = types.SimpleNamespace(aio=types.SimpleNamespace(models=types.SimpleNamespace(generate_content=gerar)))
        for rate, style in (("normal", None), ("slow", "speaking slowly"), ("fast", "speaking rapidly")):
            await an.falar(client, vs.tts({"speaking_rate": rate}, ambiente={}), "oi")
            self.assertEqual(calls[-1].text, "oi")
            self.assertEqual(getattr(calls[-1].speech_metadata, "style", None), style)


class TestCache(unittest.TestCase):
    def test_gravar_ler_e_limite(self):
        with tempfile.TemporaryDirectory() as t:
            c = an.Cache(os.path.join(t, "c"), limite=3)
            self.assertIsNone(c.ler("a" * 64))
            for i, k in enumerate("abcd"):
                c.gravar(k * 64, b"RIFF" + bytes([i]))
                os.utime(os.path.join(t, "c", k * 64 + ".wav"), (1000 + i, 1000 + i))
            c.gravar("e" * 64, b"RIFFe")
            nomes = sorted(os.listdir(os.path.join(t, "c")))
            self.assertEqual(len(nomes), 3)
            self.assertIsNone(c.ler("a" * 64))
            self.assertIsNone(c.ler("b" * 64))
            self.assertEqual(c.ler("e" * 64), b"RIFFe")


class TestChave(unittest.TestCase):
    def test_voz_ritmo_modelo_e_texto_mudam_a_chave(self):
        base = vs.tts({}, ambiente={})
        k = an.chave(base, "oi")
        self.assertEqual(len(k), 64)
        self.assertEqual(k, an.chave(dict(base), "oi"))
        for outro in (dict(base, voice="Kore"), dict(base, rate="fast"), dict(base, model="models/x")):
            self.assertNotEqual(k, an.chave(outro, "oi"))
        self.assertNotEqual(k, an.chave(base, "oi!"))


class TestAnunciar(Base):
    def ok(self, ip="192.0.2.15", r="vou_tocar"):
        self.deps.roteiro[ip] = [r]

    async def test_fluxo_feliz_e_log_de_uso(self):
        self.ok("192.0.2.15"); self.ok("192.0.2.16", "na_fila")
        r = await self.anunciar()
        self.assertEqual(r["satelites"], {"sat-0a1b2c": "playing", "sat-0d1e2f": "queued"})
        self.assertEqual(r["cache"], "miss")
        self.assertRegex(r["id"], r"^[a-z0-9]{8,32}$")
        self.assertEqual(len(self.deps.tts_chamadas), 1)
        self.assertEqual(self.deps.tts_chamadas[0][1], "O jantar está pronto")
        self.assertEqual(self.deps.usos[0][0], r["id"])
        self.assertEqual(self.deps.usos[0][1], self.deps.ajustes["model"])
        self.assertEqual({e[1] for e in self.deps.enviados}, {r["id"]})
        linha = self.deps.registros[0]
        self.assertEqual((linha["tipo"], linha["id"], linha["cache"]), ("anuncio", r["id"], "miss"))
        self.assertNotIn("jantar", json.dumps(linha))  # o texto não vai para o log

    async def test_satelite_desconhecido_nao_cala_os_outros(self):
        """Um id que o HA conhece e o satellites.json não (aposentado, renomeado): só ele responde sem_satelite."""
        self.ok("192.0.2.15")
        r = await self.anunciar({"text": "O jantar está pronto", "satellites": ["sat-0a1b2c", "sat-ffffff"]})
        self.assertEqual(r["satelites"], {"sat-0a1b2c": "playing", "sat-ffffff": "unknown_satellite"})
        self.assertEqual(len(self.deps.tts_chamadas), 1)

    async def test_so_desconhecidos_nao_chama_o_tts(self):
        r = await self.anunciar({"text": "Oi", "satellites": ["sat-ffffff"]})
        self.assertEqual(r["satelites"], {"sat-ffffff": "unknown_satellite"})
        self.assertEqual(self.deps.tts_chamadas, [])

    async def test_cache_hit_nao_chama_o_tts(self):
        self.ok("192.0.2.15"); self.ok("192.0.2.16")
        await self.anunciar()
        r2 = await self.anunciar()
        self.assertEqual(r2["cache"], "hit")
        self.assertEqual(len(self.deps.tts_chamadas), 1)
        self.assertEqual(len(self.deps.usos), 1)

    async def test_deleted_cache_file_is_made_again_on_demand(self):
        self.ok("192.0.2.15"); self.ok("192.0.2.16")
        with tempfile.TemporaryDirectory() as t:
            self.deps.cache = an.Cache(os.path.join(t, "c"))
            await self.anunciar()
            self.assertEqual((await self.anunciar())["cache"], "hit")
            (name,) = os.listdir(self.deps.cache.pasta)
            os.unlink(os.path.join(self.deps.cache.pasta, name))
            r = await self.anunciar()
            self.assertEqual(r["cache"], "miss")
            self.assertEqual(set(r["satelites"].values()), {"playing"})
            self.assertEqual(len(self.deps.tts_chamadas), 2)
            self.assertEqual(os.listdir(self.deps.cache.pasta), [name])  # same key, new audio
            self.assertEqual((await self.anunciar())["cache"], "hit")

    async def test_mudar_ritmo_ou_voz_erra_o_cache_e_o_tts_recebe_os_valores(self):
        self.ok("192.0.2.15"); self.ok("192.0.2.16")
        with tempfile.TemporaryDirectory() as t:
            arq = os.path.join(t, "voice-settings.json")
            self.deps.ajustes_tts = lambda: vs.tts(vs.ler(arq), ambiente={})
            await self.anunciar()
            self.assertEqual(self.deps.tts_chamadas[-1][0]["rate"], "normal")
            with open(arq, "w") as f:
                json.dump({"speaking_rate": "slow"}, f)
            r = await self.anunciar()
            self.assertEqual(r["cache"], "miss")
            self.assertEqual(self.deps.tts_chamadas[-1][0]["rate"], "slow")
            with open(arq, "w") as f:
                json.dump({"speaking_rate": "slow", "voice": "Kore"}, f)
            r = await self.anunciar()
            self.assertEqual(r["cache"], "miss")
            self.assertEqual(self.deps.tts_chamadas[-1][0]["voice"], "Kore")
            self.assertEqual(len(self.deps.tts_chamadas), 3)
            self.assertEqual((await self.anunciar())["cache"], "hit")

    async def test_texto_invalido_nao_chama_o_tts(self):
        for corpo in ({"text": "   "}, {"text": "x" * 501}):
            with self.assertRaises(ValueError):
                await an.anunciar(corpo, self.deps)
        self.assertEqual(self.deps.tts_chamadas, [])
        self.assertEqual(self.deps.enviados, [])

    async def test_tts_falha_todos_erro(self):
        self.deps.tts_erro = RuntimeError("boom")
        r = await self.anunciar()
        self.assertEqual(r["satelites"], {"sat-0a1b2c": "error", "sat-0d1e2f": "error"})
        self.assertEqual(self.deps.enviados, [])
        self.assertEqual(self.deps.registros[0]["tts_erro"], "RuntimeError")

    async def test_tts_failures_count_in_the_streak_and_a_success_clears_it(self):
        import tts_saude
        self.deps.tts_erro = RuntimeError("boom")
        for i in range(3):
            await self.anunciar({"text": f"aviso {i}"})
        self.assertTrue(tts_saude.estado()["falhando"])
        self.assertEqual(tts_saude.estado()["origem"], "anuncio")
        self.deps.tts_erro = None
        await self.anunciar({"text": "agora vai"})
        self.assertFalse(tts_saude.estado()["falhando"])

    async def test_tts_timeout_counts_as_a_failure(self):
        import tts_saude
        self.deps.tts_atraso, self.deps.tts_timeout_s = 5, 0.05
        await self.anunciar()
        self.assertEqual(tts_saude.estado()["seguidas"], 1)

    async def test_cache_hit_does_not_touch_the_streak(self):
        import tts_saude
        await self.anunciar()  # miss: TTS ok
        tts_saude.registrar(False, "timer", "E", agora=time.time())
        await self.anunciar()  # hit: não chama o TTS, não limpa nem soma
        self.assertEqual(tts_saude.estado()["seguidas"], 1)

    async def test_tts_estoura_o_prazo(self):
        self.deps.tts_atraso, self.deps.tts_timeout_s = 5, 0.05
        r = await self.anunciar()
        self.assertEqual(set(r["satelites"].values()), {"error"})

    async def test_cabo_falha_tenta_o_wifi(self):
        self.ok("192.0.2.8"); self.ok("192.0.2.16")
        r = await self.anunciar()
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "playing")
        self.assertEqual([e[0] for e in self.deps.enviados if e[0] in ("192.0.2.15", "192.0.2.8")],
                         ["192.0.2.15", "192.0.2.8"])

    async def test_404_is_not_supported_and_has_no_retry(self):
        self.ok("192.0.2.15", "not_supported"); self.ok("192.0.2.16")
        r = await self.anunciar()
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "not_supported")
        self.assertEqual(self.deps.dormidas, [])
        self.assertEqual(len([e for e in self.deps.enviados if e[0] == "192.0.2.15"]), 1)

    async def test_resposta_estranha_ou_erro_http_e_erro_final(self):
        self.ok("192.0.2.15", "error"); self.ok("192.0.2.16", "qualquer_coisa")
        r = await self.anunciar()
        self.assertEqual(set(r["satelites"].values()), {"error"})
        self.assertEqual(self.deps.dormidas, [])

    async def test_recusa_depois_aceita_na_segunda_tentativa(self):
        self.deps.roteiro["192.0.2.15"] = [ConnectionError("x"), "vou_tocar"]  # cabo falha 1x, depois aceita
        self.deps.roteiro["192.0.2.8"] = [ConnectionError("w")]
        self.ok("192.0.2.16")
        r = await self.anunciar()
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "retrying")
        self.assertEqual(r["satelites"]["sat-0d1e2f"], "playing")
        self.assertEqual(self.deps.dormidas, [15])
        final = [l for l in self.deps.registros if l.get("tipo") == "anuncio_final"]
        self.assertEqual(len(final), 1)
        self.assertEqual((final[0]["satelite"], final[0]["resposta"], final[0]["id"]),
                         ("sat-0a1b2c", "playing", r["id"]))

    async def test_idade_vai_em_toda_tentativa_reenvios_incluidos(self):
        """F6: segundos inteiros desde o pedido, em cada tentativa (cabo e Wi-Fi), para a Pi contar os 5 min do pedido."""
        self.deps.roteiro["192.0.2.15"] = [ConnectionError("x"), ConnectionError("x"), "vou_tocar"]
        self.deps.roteiro["192.0.2.8"] = [ConnectionError("w")]
        self.ok("192.0.2.16")
        await self.anunciar()
        sala = [i for ip, i in self.deps.idades if ip in ("192.0.2.15", "192.0.2.8")]
        self.assertEqual(sala, [0, 0, 15, 15, 30])
        self.assertEqual([i for ip, i in self.deps.idades if ip == "192.0.2.16"], [0])

    async def test_old_and_new_answer_words_give_the_same_english_word(self):
        """An old satellite (Portuguese) and a new one (English, with the header) change the word, not the result."""
        casos = (("vou_tocar", "playing"), ("playing", "playing"), ("na_fila", "queued"), ("queued", "queued"),
                 ("calado", "do_not_disturb"), ("do_not_disturb", "do_not_disturb"),
                 ("expirado", "expired"), ("expired", "expired"))
        for vinda, esperada in casos:
            self.ok("192.0.2.15", vinda)
            r = await self.anunciar({"text": "O jantar está pronto", "satellites": ["sat-0a1b2c"]})
            self.assertEqual(r["satelites"], {"sat-0a1b2c": esperada}, vinda)

    async def test_an_unknown_word_gives_error(self):
        self.ok("192.0.2.15", "tocando"); self.ok("192.0.2.16", "playing_soon")
        r = await self.anunciar()
        self.assertEqual(r["satelites"], {"sat-0a1b2c": "error", "sat-0d1e2f": "error"})

    async def test_empty_answer_is_retried(self):
        """None means no answer: it is not an error, it goes to the resend."""
        self.deps.roteiro["192.0.2.15"] = [None, "vou_tocar"]
        self.ok("192.0.2.16")
        r = await self.anunciar()
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "retrying")
        final = [l for l in self.deps.registros if l.get("tipo") == "anuncio_final"]
        self.assertEqual([l["resposta"] for l in final], ["playing"])

    async def test_expirado_da_pi_e_resposta_final(self):
        self.ok("192.0.2.15", "expirado"); self.ok("192.0.2.16")
        r = await self.anunciar()
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "expired")

    async def test_never_delivered_is_logged_after_300_s(self):
        self.ok("192.0.2.16")
        r = await self.anunciar()  # o outro satélite não responde em IP nenhum
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "retrying")
        self.assertEqual(sum(self.deps.dormidas), 315)
        tentativas = len([e for e in self.deps.enviados if e[0] == "192.0.2.15"])
        self.assertEqual(tentativas, 1 + 20)  # imediata + a cada 15 s até 300 s
        final = [l for l in self.deps.registros if l.get("tipo") == "anuncio_final"]
        self.assertEqual(final[0]["resposta"], "not_delivered")

    async def test_responde_dentro_da_primeira_rodada_com_tts_e_envios_lentos(self):
        """G2-b: TTS lento + um satélite lento: a resposta sai no orçamento da 1ª rodada (18 s no real, 0,4 s aqui)
        com o lento em `reenviando`; ele segue em segundo plano e o resultado final vai para o log."""
        self.deps.tts_atraso = 0.15
        self.ok("192.0.2.15"); self.ok("192.0.2.16")
        self.deps.atraso_envio["192.0.2.15"] = 1.0
        t0 = time.monotonic()
        r = await an.anunciar({"text": "Oi"}, self.deps)
        gasto = time.monotonic() - t0
        self.assertLess(gasto, 0.4 + 0.25)
        self.assertGreaterEqual(gasto, 0.35)  # esperou o orçamento, não respondeu antes da hora
        self.assertEqual(r["satelites"], {"sat-0a1b2c": "retrying", "sat-0d1e2f": "playing"})
        self.assertEqual(self.deps.registros[0]["satelites"], r["satelites"])
        await an.aguardar_pendentes()
        final = [l for l in self.deps.registros if l.get("tipo") == "anuncio_final"]
        self.assertEqual([(l["satelite"], l["resposta"]) for l in final], [("sat-0a1b2c", "playing")])
        # a primeira tentativa continuou (não foi cancelada nem repetida com o mesmo id)
        self.assertEqual(len([e for e in self.deps.enviados if e[0] == "192.0.2.15"]), 1)

    async def test_envio_lento_que_falha_depois_do_orcamento_segue_o_reenvio_normal(self):
        self.deps.atraso_envio["192.0.2.15"] = 0.6
        self.deps.roteiro["192.0.2.15"] = [ConnectionError("x"), "vou_tocar"]
        self.deps.roteiro["192.0.2.8"] = [ConnectionError("w")]
        self.ok("192.0.2.16")
        r = await an.anunciar({"text": "Oi"}, self.deps)
        self.assertEqual(r["satelites"]["sat-0a1b2c"], "retrying")
        await an.aguardar_pendentes()
        final = [l for l in self.deps.registros if l.get("tipo") == "anuncio_final"]
        self.assertEqual([l["resposta"] for l in final], ["playing"])
        self.assertEqual(self.deps.dormidas, [15])

    async def test_tarefas_de_reenvio_ficam_referenciadas(self):
        self.deps.roteiro["192.0.2.16"] = ["vou_tocar"]
        await an.anunciar({"text": "Oi"}, self.deps)
        self.assertGreaterEqual(len(an._em_curso), 1)
        await an.aguardar_pendentes()
        self.assertEqual(len(an._em_curso), 0)


CHIME = b"\x07\x00\x07\x00" * 50
THIRD = {"comodo": "Office", "senha": "c" * 43, "ip": "192.0.2.17"}
A, B, C = "sat-0a1b2c", "sat-0d1e2f", "sat-1a2b3c"
IP_A, IP_B, IP_C = "192.0.2.15", "192.0.2.16", "192.0.2.17"


class FakeStream:
    """AnnounceStream seen from the gateway: who is connected, what was played, and `done` in the test's hands."""

    def __init__(self, *sids):
        self.on = set(sids)
        self.plays = []  # (satellites, pcm)
        self.dones = []
        self.hold = False  # True: `done` ends only when the test says so
        self.error = None
        self.hang = False

    def connected(self):
        return set(self.on)

    async def play(self, sids, pcm):
        self.plays.append((list(sids), pcm))
        if self.error:
            raise self.error
        if self.hang:
            await asyncio.Event().wait()
        done = asyncio.get_running_loop().create_future()
        if not self.hold:
            done.set_result(None)
        self.dones.append(done)
        return types.SimpleNamespace(satellites=list(sids), start_delay_ms=40, done=done)


async def until(condition, limit=1.0):
    end = time.monotonic() + limit
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)


class SyncBase(Base):
    def setUp(self):
        super().setUp()
        for name, value in (("_ordem", asyncio.Lock()), ("_na_ordem", 0)):  # one event loop per test
            patcher = mock.patch.object(an, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.deps.stream = self.stream = FakeStream(A, B)
        self.answers(IP_A, "pronto")
        self.answers(IP_B, "pronto")

    def answers(self, ip, *what):
        self.deps.roteiro[ip] = list(what)

    def gate(self, ip):
        self.deps.gates[ip] = asyncio.Event()
        return self.deps.gates[ip]

    def speech(self):
        with wave.open(io.BytesIO(an.wav_48k_estereo(PCM))) as w:
            return w.readframes(w.getnframes())

    def lines(self, kind):
        return [line for line in self.deps.registros if line.get("tipo") == kind]

    def sync_field(self):
        return self.lines("anuncio")[-1]["sync"]

    def synced(self, ip):
        return [sync for i, sync in self.deps.syncs if i == ip]

    async def request(self, text="Dinner is ready"):
        return await an.anunciar({"text": text}, self.deps)


class TestStream(SyncBase):
    async def test_two_ready_satellites_get_one_stream_with_chime_then_speech(self):
        r = await self.anunciar()
        self.assertEqual(self.stream.plays, [([A, B], CHIME + self.speech())])
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})
        self.assertEqual((self.synced(IP_A), self.synced(IP_B)), ([True], [True]))
        self.assertEqual(self.sync_field(), {"satellites": [A, B], "start_delay_ms": 40})

    async def test_ready_of_a_new_satellite_joins_the_stream_like_pronto(self):
        self.answers(IP_A, "ready")
        self.answers(IP_B, "pronto")
        r = await self.anunciar()
        self.assertEqual(self.stream.plays, [([A, B], CHIME + self.speech())])
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})

    async def test_header_goes_only_to_connected_players(self):
        self.deps.satelites[C] = THIRD
        self.answers(IP_C, "vou_tocar")
        await self.anunciar()
        self.assertEqual((self.synced(IP_A), self.synced(IP_B), self.synced(IP_C)), ([True], [True], [False]))
        self.assertEqual(self.stream.plays[0][0], [A, B])

    async def test_ready_answer_older_than_3_s_does_not_join(self):
        self.deps.janela_s = 1.0
        gate = self.gate(IP_B)
        task = asyncio.create_task(self.anunciar())
        await until(lambda: len(self.deps.syncs) == 2)
        await asyncio.sleep(0.02)  # the first one has answered
        self.deps.agora_ += 3.1
        gate.set()
        r = await task
        self.assertEqual(self.stream.plays[0][0], [B])
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})

    async def test_one_satellite_never_uses_the_header(self):
        self.answers(IP_A, "vou_tocar")
        await self.anunciar({"text": "Oi", "satellites": [A]})
        self.assertEqual((self.synced(IP_A), self.stream.plays), ([False], []))
        self.assertEqual(self.sync_field(), {"reason": "one_satellite"})

    async def test_only_one_player_connected_uses_todays_path(self):
        self.stream.on = {A}
        self.answers(IP_A, "vou_tocar")
        self.answers(IP_B, "vou_tocar")
        await self.anunciar()
        self.assertEqual((self.synced(IP_A), self.synced(IP_B), self.stream.plays), ([False], [False], []))
        self.assertEqual(self.sync_field(), {"reason": "not_connected"})

    async def test_no_stream_server_is_off(self):
        self.deps.stream = None
        self.answers(IP_A, "vou_tocar")
        self.answers(IP_B, "vou_tocar")
        await self.anunciar()
        self.assertEqual((self.synced(IP_A), self.synced(IP_B)), ([False], [False]))
        self.assertEqual(self.sync_field(), {"reason": "off"})

    async def test_busy_satellite_does_not_delay_the_free_one(self):
        self.deps.janela_s = self.deps.primeira_rodada_s = 5.0
        self.answers(IP_B, "na_fila")
        t0 = time.monotonic()
        r = await self.anunciar()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(self.stream.plays[0][0], [A])
        self.assertEqual(r["satelites"], {A: "playing", B: "queued"})

    async def test_silent_satellite_is_left_out(self):
        self.answers(IP_B, "calado")
        r = await self.anunciar()
        self.assertEqual(self.stream.plays[0][0], [A])
        self.assertEqual(r["satelites"], {A: "playing", B: "do_not_disturb"})

    async def test_slow_satellite_is_left_out_1_5_s_after_the_first_ready(self):
        self.assertEqual(an.JANELA_INICIO_S, 1.5)
        self.deps.janela_s, self.deps.primeira_rodada_s = 0.05, 5.0
        gate = self.gate(IP_B)
        task = asyncio.create_task(self.anunciar())
        await until(lambda: self.stream.plays)  # the start does not wait for the slow one
        self.assertEqual(self.stream.plays[0][0], [A])
        self.assertFalse(task.done())
        gate.set()
        r = await task
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})
        self.assertEqual(len(self.stream.plays), 1)

    async def test_first_round_budget_ends_before_the_window(self):
        self.deps.janela_s, self.deps.primeira_rodada_s = 5.0, 0.1
        gate = self.gate(IP_B)
        r = await self.request()
        self.assertEqual(self.stream.plays[0][0], [A])
        self.assertEqual(r["satelites"], {A: "playing", B: "retrying"})
        gate.set()
        await an.aguardar_pendentes()

    async def test_budget_ends_with_nobody_ready(self):
        self.deps.primeira_rodada_s = 0.05
        gates = [self.gate(IP_A), self.gate(IP_B)]
        r = await self.request()
        self.assertEqual(self.sync_field(), {"reason": "nobody_ready"})
        self.assertEqual(set(r["satelites"].values()), {"retrying"})
        await until(lambda: not an._ordem.locked())  # the turn does not wait for the slow satellites
        for gate in gates:
            gate.set()
        await an.aguardar_pendentes()
        self.assertEqual(self.stream.plays, [])

    async def test_old_satellite_answers_vou_tocar_and_the_other_streams(self):
        self.answers(IP_B, "vou_tocar")
        r = await self.anunciar()
        self.assertEqual(self.stream.plays[0][0], [A])
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})

    async def test_nobody_ready_does_not_play(self):
        self.answers(IP_A, "calado")
        self.answers(IP_B, "na_fila")
        await self.anunciar()
        self.assertEqual(self.stream.plays, [])
        self.assertEqual(self.sync_field(), {"reason": "nobody_ready"})
        self.assertFalse(an._ordem.locked())

    async def test_stream_error_keeps_the_answers(self):
        self.stream.error = RuntimeError("no player")
        with self.assertLogs(level="WARNING"):
            r = await self.anunciar()
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})
        self.assertEqual(self.sync_field(), {"reason": "stream_error"})
        self.assertFalse(an._ordem.locked())

    async def test_start_that_hangs_releases_the_turn(self):
        self.stream.hang, self.deps.largada_max_s = True, 0.05
        with self.assertLogs(level="WARNING"):
            await asyncio.wait_for(self.anunciar(), 1.0)
        self.assertEqual(self.sync_field(), {"reason": "stream_error"})
        self.assertFalse(an._ordem.locked())

    async def test_no_chime_uses_todays_path(self):
        self.deps.chime = None
        self.answers(IP_A, "vou_tocar")
        self.answers(IP_B, "vou_tocar")
        await self.anunciar()
        self.assertEqual((self.synced(IP_A), self.synced(IP_B), self.stream.plays), ([False], [False], []))
        self.assertEqual(self.sync_field(), {"reason": "no_chime"})

    async def test_resend_never_uses_the_header(self):
        self.answers(IP_B, ConnectionError("x"), "vou_tocar")
        self.deps.wifi = {}
        await self.anunciar()
        self.assertEqual(self.synced(IP_B), [True, False])
        self.assertEqual([line["resposta"] for line in self.lines("anuncio_final")], ["playing"])


class TestLateStart(SyncBase):
    """play() that returns after the satellites stopped waiting (4 s after `pronto`)."""

    def slow_play(self, seconds):
        self.stopped = []

        async def play(sids, pcm):
            self.stream.plays.append((list(sids), pcm))
            self.deps.agora_ += seconds

            async def sound():
                try:
                    await asyncio.Event().wait()
                finally:
                    self.stopped.append(True)

            done = asyncio.create_task(sound())
            self.stream.dones.append(done)
            return types.SimpleNamespace(satellites=list(sids), start_delay_ms=40, done=done)

        self.stream.play = play

    async def test_late_for_everybody_is_recorded_and_frees_the_turn(self):
        self.assertEqual(an.ESPERA_PRONTO_S, 4.0)
        self.slow_play(4.5)
        await self.request()
        self.assertEqual(self.sync_field(), {"reason": "late"})
        await until(lambda: not an._ordem.locked(), limit=0.5)
        self.assertEqual(self.stopped, [True])  # nobody hears it: the stream is stopped, not left running

    async def test_late_for_one_keeps_the_turn_for_the_others(self):
        self.deps.janela_s = 1.0
        gate = self.gate(IP_B)
        self.slow_play(2.0)
        task = asyncio.create_task(self.request())
        await until(lambda: len(self.deps.syncs) == 2)
        await asyncio.sleep(0.02)
        self.deps.agora_ += 2.5  # the first one is 2.5 s old when the second answers
        gate.set()
        await task
        self.assertEqual(self.sync_field(), {"satellites": [B], "start_delay_ms": 40, "late": [A]})
        self.assertTrue(an._ordem.locked())
        self.stream.dones[0].cancel()
        await an.aguardar_pendentes()
        self.assertFalse(an._ordem.locked())


class TestAnswerBudget(SyncBase):
    async def test_the_answer_does_not_wait_for_a_slow_play(self):
        self.deps.primeira_rodada_s = 0.1
        go = asyncio.Event()
        play = self.stream.play

        async def slow(sids, pcm):
            await go.wait()
            return await play(sids, pcm)

        self.stream.play = slow
        t0 = time.monotonic()
        r = await asyncio.wait_for(self.request(), 1.0)
        self.assertLess(time.monotonic() - t0, 0.6)
        self.assertEqual(r["satelites"], {A: "playing", B: "playing"})
        self.assertEqual(self.sync_field(), {"reason": "pending"})
        self.assertTrue(an._ordem.locked())
        go.set()
        await an.aguardar_pendentes()
        self.assertEqual([(line["id"], line["sync"]) for line in self.lines("anuncio_sync")],
                         [(r["id"], {"satellites": [A, B], "start_delay_ms": 40})])
        self.assertFalse(an._ordem.locked())


class TestOrder(SyncBase):
    def setUp(self):
        super().setUp()
        self.stream.hold = True

    async def finish_first(self):
        self.stream.hold = False
        self.stream.dones[0].set_result(None)
        await an.aguardar_pendentes()

    async def test_second_announcement_waits_for_the_first(self):
        await self.request("one")
        second = await asyncio.wait_for(self.request("two"), 0.5)
        self.assertEqual(second["satelites"], {A: "queued", B: "queued"})
        self.assertEqual(len(self.deps.tts_chamadas), 2)  # the speech does not wait
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.deps.enviados), 2)
        await self.finish_first()
        self.assertEqual(len(self.deps.enviados), 4)
        self.assertEqual(len(self.stream.plays), 2)
        self.assertEqual([(line["id"], line["satelite"], line["resposta"]) for line in self.lines("anuncio_final")],
                         [(second["id"], A, "playing"), (second["id"], B, "playing")])
        self.assertEqual([(line["id"], line["sync"]) for line in self.lines("anuncio_sync")],
                         [(second["id"], {"satellites": [A, B], "start_delay_ms": 40})])
        self.assertFalse(an._ordem.locked())

    async def test_waiting_announcement_older_than_300_s_expires(self):
        self.assertEqual(an.ORDEM_MAX_S, 300.0)
        await self.request("one")
        await self.request("two")
        self.deps.agora_ += 301
        await self.finish_first()
        self.assertEqual(len(self.deps.enviados), 2)
        self.assertEqual([line["resposta"] for line in self.lines("anuncio_final")], ["expired", "expired"])
        self.assertFalse(an._ordem.locked())

    async def test_age_of_a_waiting_announcement_counts_from_the_request(self):
        await self.request("one")
        await self.request("two")
        self.deps.agora_ += 42
        await self.finish_first()
        self.assertEqual([age for _, age in self.deps.idades], [0, 0, 42, 42])

    async def test_waiting_announcement_reads_the_players_again(self):
        await self.request("one")
        await self.request("two")
        self.stream.on = set()
        self.answers(IP_A, "vou_tocar")
        self.answers(IP_B, "vou_tocar")
        await self.finish_first()
        self.assertEqual(self.deps.syncs[2:], [(IP_A, False), (IP_B, False)])
        self.assertEqual([line["sync"] for line in self.lines("anuncio_sync")], [{"reason": "not_connected"}])
        self.assertFalse(an._ordem.locked())

    async def test_one_satellite_does_not_wait_for_the_turn(self):
        await self.request("one")
        self.answers(IP_A, "na_fila")
        r = await an.anunciar({"text": "two", "satellites": [A]}, self.deps)
        self.assertEqual(r["satelites"], {A: "queued"})
        self.assertEqual(self.deps.syncs[-1], (IP_A, False))
        await self.finish_first()

    async def test_turn_is_released_when_done_does_not_end(self):
        self.deps.folga_fim_s = 0.05
        with self.assertLogs(level="WARNING"):
            await self.request("one")
            await self.request("two")
            await until(lambda: len(self.stream.plays) == 2)
            self.assertFalse(self.stream.dones[0].done())  # not cancelled: that would cut the stream
            for done in self.stream.dones:
                done.set_result(None)
            await an.aguardar_pendentes()

    async def test_turn_limit_is_chime_plus_speech_plus_5_s(self):
        self.assertEqual(an.FOLGA_FIM_S, 5.0)
        self.deps.chime = bytes(int(0.4 * an.BYTES_POR_SEGUNDO))
        self.deps.folga_fim_s = 0.05

        async def long_speech(ajustes, texto):
            return bytes(int(0.4 * 48000)), {}  # 0.4 s, 24 kHz mono

        self.deps.tts = long_speech
        starts, play = [], self.stream.play

        async def timed(sids, pcm):
            starts.append((time.monotonic(), len(pcm) / an.BYTES_POR_SEGUNDO))
            return await play(sids, pcm)

        self.stream.play = timed
        with self.assertLogs(level="WARNING"):
            await self.request("one")
            await self.request("two")
            await until(lambda: len(starts) == 2, limit=2.0)
            for done in self.stream.dones:
                done.set_result(None)
            await an.aguardar_pendentes()
        length = starts[0][1]
        self.assertAlmostEqual(length, 0.8, places=2)
        self.assertGreaterEqual(starts[1][0] - starts[0][0], length + 0.05 - 0.01)
        self.assertLess(starts[1][0] - starts[0][0], length + 0.5)

    async def test_the_next_announcement_leaves_a_pause_after_the_end(self):
        self.assertEqual(an.PAUSA_ENTRE_S, 1.0)
        self.deps.pausa_entre_s = 0.2
        await self.request("one")
        await self.request("two")
        await until(lambda: self.stream.dones)
        self.stream.hold = False
        ended = time.monotonic()
        self.stream.dones[0].set_result(None)
        await asyncio.sleep(0.05)
        third = await asyncio.wait_for(self.request("three"), 0.1)
        self.assertEqual(third["satelites"], {A: "queued", B: "queued"})
        await until(lambda: len(self.deps.enviados) > 2)
        self.assertGreaterEqual(time.monotonic() - ended, 0.19)
        await an.aguardar_pendentes()

    async def test_no_pause_when_nothing_played(self):
        self.deps.pausa_entre_s = 30
        self.stream.error = RuntimeError("x")
        with self.assertLogs(level="WARNING"):
            await self.request("one")
            await until(lambda: not an._ordem.locked(), limit=0.5)
        self.stream.error = None
        self.answers(IP_A, "na_fila")
        self.answers(IP_B, "na_fila")
        await self.request("two")  # nobody ready
        await until(lambda: not an._ordem.locked(), limit=0.5)

    async def test_two_waiting_announcements_keep_their_order(self):
        ids = [(await self.request("one"))["id"], (await self.request("two"))["id"],
               (await self.request("three"))["id"]]
        for number in range(3):
            await until(lambda: len(self.stream.dones) == number + 1)
            await asyncio.sleep(0.02)
            self.assertEqual(len(self.stream.plays), number + 1)  # one at a time
            self.stream.dones[number].set_result(None)
        await an.aguardar_pendentes()
        self.assertEqual(list(dict.fromkeys(anuncio_id for _, anuncio_id, _ in self.deps.enviados)), ids)
        self.assertEqual([line["id"] for line in self.lines("anuncio_sync")], ids[1:])

    async def test_cancelled_request_keeps_the_turn_and_the_stream(self):
        gates = [self.gate(IP_A), self.gate(IP_B)]
        request = asyncio.create_task(self.request())
        await until(lambda: len(self.deps.syncs) == 2)
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        self.assertTrue(an._ordem.locked())
        for gate in gates:
            gate.set()
        await until(lambda: self.stream.plays)
        self.assertEqual(self.stream.plays[0][0], [A, B])
        self.assertTrue(an._ordem.locked())  # until the sound ends
        await self.finish_first()
        self.assertFalse(an._ordem.locked())
        self.assertEqual(an._na_ordem, 0)

    async def test_cancelled_holder_and_waiter_release_the_turn(self):
        await self.request("one")
        holder = set(an._em_curso)
        await self.request("two")
        waiter = set(an._em_curso) - holder
        for task in waiter | holder:
            await asyncio.sleep(0)
            task.cancel()
        await asyncio.gather(*waiter, *holder, return_exceptions=True)
        self.assertFalse(an._ordem.locked())
        self.assertEqual(an._na_ordem, 0)


class TestPrazoDeEnvio(unittest.TestCase):
    def test_prazo_cresce_com_o_corpo(self):
        """G2-c: conexão 3 s; total 5 s + 1 s por 500 KB (6,7 MB de WAV não cabem em 5 s no Wi-Fi da Pi)."""
        self.assertEqual(an.prazo_envio(0), (3.0, 5.0))
        self.assertEqual(an.prazo_envio(500_000), (3.0, 6.0))
        c, total = an.prazo_envio(6_700_000)
        self.assertEqual(c, 3.0)
        self.assertAlmostEqual(total, 5.0 + 6_700_000 / 500_000)

    def test_bot_usa_o_prazo(self):
        t = open(os.path.join(os.path.dirname(__file__), "bot.py")).read()
        corpo = t.split("class DepsAnuncio", 1)[1].split("async def telegram_direto", 1)[0]
        self.assertIn("an.prazo_envio(len(wav))", corpo)
        self.assertIn("sock_connect=", corpo)
        self.assertIn('"X-Announcement-Age": str(idade_s)', corpo)
        self.assertNotIn("ClientTimeout(total=5)", corpo)


class TestToken(unittest.TestCase):
    def test_token_confere(self):
        self.assertTrue(cc.token_confere("segredo", "Bearer segredo"))
        self.assertFalse(cc.token_confere("segredo", "Bearer outro"))
        self.assertFalse(cc.token_confere("", "Bearer "))
        self.assertFalse(cc.token_confere("segredo", None))


class TestBotRota(unittest.TestCase):
    def test_rota_e_fiacao_no_bot(self):
        t = open(os.path.join(os.path.dirname(__file__), "bot.py")).read()
        self.assertIn('@app.post("/announce")', t)
        corpo = t.split('@app.post("/announce")', 1)[1].split("@app.", 1)[0]
        self.assertIn("cc.token_confere(_ler_token_announce()", corpo)
        self.assertIn("status_code=401", corpo)
        self.assertIn("except ValueError", corpo)
        self.assertIn("status_code=400", corpo)
        self.assertIn("an.anunciar(", corpo)


if __name__ == "__main__":
    unittest.main()
