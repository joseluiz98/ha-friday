"""cd ~/satelite && ~/oww/bin/python -m unittest test_porta_local_anuncio -v   (na Pi: precisa de aiohttp)
Spec 2026-11-20 (announcements on the satellites): POST /announce grava <dir>/<id>.wav e pergunta ao maestro."""
import contextlib, io, os, shutil, tempfile, unittest
import importlib.util
if importlib.util.find_spec("aiohttp") is None:  # the Pi venv and CI have it; a bare python does not
    raise unittest.SkipTest("needs aiohttp")
from aiohttp.test_utils import TestClient, TestServer
import configuracao as c
import porta_local
from maestro import Ajustes, Maestro

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 40


class Base(unittest.IsolatedAsyncioTestCase):
    com_fn = True

    async def asyncSetUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p = os.path.join(self.d, "config.json")
        c.carregar(self.p)
        self.pasta = os.path.join(self.d, "anuncios")
        self.pedidos = []

        self.seguros = set()  # ids que o "maestro" já tem (na fila ou tocando)

        self.idades = []
        self.syncs = []

        def fn(aid, idade_s=0, sync=False):
            self.pedidos.append(aid)
            self.idades.append(idade_s)
            self.syncs.append(sync)
            return "na_fila" if aid in self.seguros else "vou_tocar"
        app = porta_local.criar_app(self.p, lambda: {"estado": "parada"}, lambda n: None,
                                    anuncio_fn=fn if self.com_fn else None, anuncio_dir=self.pasta,
                                    anuncio_tem_fn=lambda aid: aid in self.seguros)
        self.cli = TestClient(TestServer(app)); await self.cli.start_server()
        self.h = {"Authorization": f"Bearer {c.carregar(self.p)['senha_porta_local']}"}

    async def asyncTearDown(self):
        await self.cli.close()


class TestAnnounce(Base):
    async def test_sem_senha_401(self):
        r = await self.cli.post("/announce", data=WAV, headers={"X-Announcement-Id": "abcd1234"})
        self.assertEqual(r.status, 401)
        self.assertEqual(self.pedidos, [])

    async def test_id_invalido_400(self):
        for ruim in (None, "curto", "ABCD1234", "../../etc/passwd", "a" * 33):
            h = dict(self.h)
            if ruim is not None:
                h["X-Announcement-Id"] = ruim
            r = await self.cli.post("/announce", data=WAV, headers=h)
            self.assertEqual(r.status, 400, ruim)
        self.assertEqual(self.pedidos, [])

    async def test_corpo_sem_riff_400(self):
        r = await self.cli.post("/announce", data=b"ID3 not a wav", headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 400)
        self.assertEqual(self.pedidos, [])
        self.assertEqual(os.listdir(self.pasta) if os.path.isdir(self.pasta) else [], [])

    async def test_acima_do_teto_413(self):
        corpo = b"RIFF" + b"\x00" * (porta_local.ANUNCIO_MAX_BYTES + 10)
        r = await self.cli.post("/announce", data=corpo, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 413)
        self.assertEqual(self.pedidos, [])
        self.assertEqual(os.listdir(self.pasta) if os.path.isdir(self.pasta) else [], [])

    async def test_grava_o_wav_e_devolve_a_resposta_do_maestro(self):
        r = await self.cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"resposta": "vou_tocar"})
        self.assertEqual(self.pedidos, ["abcd1234"])
        with open(os.path.join(self.pasta, "abcd1234.wav"), "rb") as f:
            self.assertEqual(f.read(), WAV)
        self.assertEqual(os.listdir(self.pasta), ["abcd1234.wav"])  # nenhum .tmp sobra

    async def test_funcao_que_levanta_nao_deixa_o_arquivo(self):
        def quebra(aid, idade_s=0, sync=False):
            raise RuntimeError("boom")
        # a second app whose fn raises
        app = porta_local.criar_app(self.p, lambda: {}, lambda n: None, anuncio_fn=quebra, anuncio_dir=self.pasta)
        cli = TestClient(TestServer(app)); await cli.start_server()
        try:
            r = await cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
            self.assertEqual(r.status, 500)
        finally:
            await cli.close()
        self.assertEqual(os.listdir(self.pasta), [])

    async def test_id_ja_em_maos_do_maestro_nao_regrava_o_arquivo(self):
        """G2-c: reenvio do mesmo id (o POST estourou o prazo depois de a Pi receber): o arquivo que está na fila ou
        tocando não pode ser sobrescrito nem apagado."""
        r = await self.cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(await r.json(), {"resposta": "vou_tocar"})
        destino = os.path.join(self.pasta, "abcd1234.wav")
        self.seguros.add("abcd1234")
        os.utime(destino, (1, 1))
        outro = WAV + b"outro corpo"
        r = await self.cli.post("/announce", data=outro, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"resposta": "na_fila"})
        with open(destino, "rb") as f:
            self.assertEqual(f.read(), WAV)  # intacto
        self.assertEqual(os.stat(destino).st_mtime, 1)  # nem reescrito
        self.assertEqual(os.listdir(self.pasta), ["abcd1234.wav"])

    async def test_id_em_maos_do_maestro_cujo_fn_levanta_nao_apaga_o_arquivo(self):
        def quebra(aid, idade_s=0, sync=False):
            raise RuntimeError("boom")
        r = await self.cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 200)
        app = porta_local.criar_app(self.p, lambda: {}, lambda n: None, anuncio_fn=quebra, anuncio_dir=self.pasta,
                                    anuncio_tem_fn=lambda aid: True)
        cli = TestClient(TestServer(app)); await cli.start_server()
        try:
            r = await cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
            self.assertEqual(r.status, 500)
        finally:
            await cli.close()
        self.assertEqual(os.listdir(self.pasta), ["abcd1234.wav"])  # o dono (maestro) é quem apaga

    async def test_dois_ids_dois_arquivos(self):
        for aid in ("abcd1234", "efgh5678"):
            r = await self.cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": aid}))
            self.assertEqual(r.status, 200)
        self.assertEqual(sorted(os.listdir(self.pasta)), ["abcd1234.wav", "efgh5678.wav"])
        self.assertEqual(self.pedidos, ["abcd1234", "efgh5678"])


    def test_teto_de_16_mb(self):
        """F5: 500 caracteres em ritmo lento passam de 8 MB; o teto é 16 MB."""
        self.assertEqual(porta_local.ANUNCIO_MAX_BYTES, 16 * 1024 * 1024)

    async def test_corpo_de_12_mb_passa(self):
        corpo = WAV + b"\x00" * (12 * 1024 * 1024)
        r = await self.cli.post("/announce", data=corpo, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 200)

    async def test_idade_do_cabecalho_vai_ao_maestro(self):
        """F6: X-Announcement-Age (segundos inteiros desde o pedido ao bot); ausente ou inválido = 0."""
        casos = [("120", 120), ("0", 0), (None, 0), ("abc", 0), ("-5", 0), ("1.5", 0), ("", 0)]
        for n, (valor, esperado) in enumerate(casos):
            h = dict(self.h, **{"X-Announcement-Id": f"abcd12{n:02d}"})
            if valor is not None:
                h["X-Announcement-Age"] = valor
            r = await self.cli.post("/announce", data=WAV, headers=h)
            self.assertEqual(r.status, 200, valor)
        self.assertEqual(self.idades, [e for _, e in casos])


class TestSync(Base):
    async def test_header_reaches_the_program(self):
        for n, value in enumerate(("1", None, "0", "true", "")):
            headers = dict(self.h, **{"X-Announcement-Id": f"abcd12{n:02d}"})
            if value is not None:
                headers["X-Announcement-Sync"] = value
            r = await self.cli.post("/announce", data=WAV, headers=headers)
            self.assertEqual(r.status, 200, value)
        self.assertEqual(self.syncs, [True, False, False, False, False])

    async def test_announce_player_route_token_404_401(self):
        answers = ["SP:pairing-word", None, RuntimeError("SP:pairing-word")]

        async def token_fn():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        app = porta_local.criar_app(self.p, lambda: {}, lambda n: None, announce_token_fn=token_fn)
        cli = TestClient(TestServer(app)); await cli.start_server()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                r = await cli.get("/announce_player")
                self.assertEqual(r.status, 401)
                r = await cli.get("/announce_player", headers={"Authorization": "Bearer wrong"})
                self.assertEqual(r.status, 401)
                self.assertEqual(len(answers), 3)  # nothing was asked without the password
                r = await cli.get("/announce_player", headers=self.h)
                self.assertEqual((r.status, await r.json()), (200, {"token": "SP:pairing-word"}))
                for _ in range(2):  # off, and a failure
                    r = await cli.get("/announce_player", headers=self.h)
                    self.assertEqual(r.status, 404)
        finally:
            await cli.close()
        self.assertNotIn("SP:", out.getvalue())

    async def test_without_the_function_the_route_does_not_exist(self):
        r = await self.cli.get("/announce_player", headers=self.h)
        self.assertEqual(r.status, 404)


class TestEndedId(Base):
    async def test_a_resend_of_an_ended_announcement_writes_no_file(self):
        maestro = Maestro(Ajustes())
        app = porta_local.criar_app(self.p, lambda: {}, lambda n: None, anuncio_dir=self.pasta,
                                    anuncio_fn=lambda aid, idade_s=0, sync=False: maestro.anuncio(aid, 0.0)[0],
                                    anuncio_tem_fn=maestro.anuncio_conhecido)
        cli = TestClient(TestServer(app)); await cli.start_server()
        headers = dict(self.h, **{"X-Announcement-Id": "abcd1234"})
        try:
            r = await cli.post("/announce", data=WAV, headers=headers)
            self.assertEqual(await r.json(), {"resposta": "vou_tocar"})
            maestro.evento("botao", 3.0)
            os.unlink(os.path.join(self.pasta, "abcd1234.wav"))  # the program does this for the action
            r = await cli.post("/announce", data=WAV, headers=headers)
            self.assertEqual(await r.json(), {"resposta": "na_fila"})
        finally:
            await cli.close()
        self.assertEqual(os.listdir(self.pasta), [])


class TestEnglishAnswers(Base):
    """A gateway with the X-Announcement-Answers: en header gets English words; without it, the Portuguese ones."""

    async def responde(self, resposta, com_cabecalho):
        def fn(aid, idade_s=0, sync=False):
            return resposta
        app = porta_local.criar_app(self.p, lambda: {}, lambda n: None, anuncio_fn=fn, anuncio_dir=self.pasta)
        cli = TestClient(TestServer(app)); await cli.start_server()
        try:
            headers = dict(self.h, **{"X-Announcement-Id": "abcd1234"})
            if com_cabecalho:
                headers["X-Announcement-Answers"] = "en"
            r = await cli.post("/announce", data=WAV, headers=headers)
            return r.status, await r.json()
        finally:
            await cli.close()

    async def test_with_the_header_the_answer_is_in_english(self):
        for antiga, nova in (("vou_tocar", "playing"), ("na_fila", "queued"), ("calado", "do_not_disturb"),
                             ("expirado", "expired"), ("pronto", "ready")):
            self.assertEqual(await self.responde(antiga, True), (200, {"resposta": nova}), antiga)

    async def test_without_the_header_the_answer_stays_in_portuguese(self):
        for antiga in ("vou_tocar", "na_fila", "calado", "expirado", "pronto"):
            self.assertEqual(await self.responde(antiga, False), (200, {"resposta": antiga}), antiga)

    async def test_a_word_outside_the_table_passes_as_it_is(self):
        self.assertEqual(await self.responde("qualquer_coisa", True), (200, {"resposta": "qualquer_coisa"}))


class TestSemFuncao(Base):
    com_fn = False

    async def test_rota_nao_existe_404(self):
        r = await self.cli.post("/announce", data=WAV, headers=dict(self.h, **{"X-Announcement-Id": "abcd1234"}))
        self.assertEqual(r.status, 404)


if __name__ == "__main__":
    unittest.main()
