"""cd ~/satelite && ~/oww/bin/python -m unittest test_porta_local_wakewords -v   (na Pi: precisa de aiohttp)
spec 2026-10-24 (wakeword-retrain): GET /wakewords e PUT /wakewords/{nome}."""
import json, os, tempfile, unittest
import importlib.util
if importlib.util.find_spec("aiohttp") is None:  # the Pi venv and CI have it; a bare python does not
    raise unittest.SkipTest("needs aiohttp")
from aiohttp.test_utils import TestClient, TestServer
import configuracao as c
import porta_local

EXTRA = {"nome": "sexta_feira", "arquivo": "/home/jose/modelos/sexta_feira.onnx", "limiar": 0.5, "modo": "sombra"}


class Base(unittest.IsolatedAsyncioTestCase):
    carregadas = {"friday", "sexta_feira"}

    async def asyncSetUp(self):
        self.d = tempfile.mkdtemp(); self.p = os.path.join(self.d, "config.json")
        cfg = c.carregar(self.p)
        cfg["palavras_extras"] = [dict(EXTRA)]
        c.gravar(self.p, cfg)
        self.mudancas = []
        app = porta_local.criar_app(self.p, lambda: {"estado": "parada"}, self.mudancas.append,
                                    palavras_fn=lambda: self.carregadas)
        self.cli = TestClient(TestServer(app)); await self.cli.start_server()
        self.h = {"Authorization": f"Bearer {c.carregar(self.p)['senha_porta_local']}"}

    async def asyncTearDown(self):
        await self.cli.close()


class TestWakewords(Base):
    async def test_get_sem_senha_401(self):
        self.assertEqual((await self.cli.get("/wakewords")).status, 401)

    async def test_put_sem_senha_401(self):
        r = await self.cli.put("/wakewords/friday", json={"modo": "sombra"})
        self.assertEqual(r.status, 401)

    async def test_get_lista_duas_palavras_sem_caminho(self):
        r = await self.cli.get("/wakewords", headers=self.h)
        self.assertEqual(r.status, 200)
        corpo = await r.json()
        self.assertEqual(corpo, [
            {"nome": "friday", "modo": "ativa", "limiar": c.carregar(self.p)["limiar_palavra"], "principal": True,
             "treinada": True},
            {"nome": "sexta_feira", "modo": "sombra", "limiar": 0.5, "principal": False, "treinada": True}])
        self.assertNotIn("onnx", json.dumps(corpo))

    async def test_put_ativa_grava_e_avisa_uma_vez(self):
        r = await self.cli.put("/wakewords/sexta_feira", headers=self.h, json={"modo": "ativa"})
        self.assertEqual(r.status, 200)
        self.assertEqual(json.load(open(self.p))["palavras_extras"][0]["modo"], "ativa")
        self.assertEqual(len(self.mudancas), 1)
        self.assertEqual([p["modo"] for p in await r.json()], ["ativa", "ativa"])

    async def test_put_inexistente_404(self):
        antes = open(self.p).read()
        r = await self.cli.put("/wakewords/nao_existe", headers=self.h, json={"modo": "ativa"})
        self.assertEqual(r.status, 404)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_modo_invalido_400(self):
        antes = open(self.p).read()
        for corpo in ({"modo": "x"}, {}, [1], {"modo": None}):
            r = await self.cli.put("/wakewords/sexta_feira", headers=self.h, json=corpo)
            self.assertEqual(r.status, 400, corpo)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_friday_desligada(self):
        r = await self.cli.put("/wakewords/friday", headers=self.h, json={"modo": "desligada"})
        self.assertEqual(r.status, 200)
        self.assertEqual(json.load(open(self.p))["modo_friday"], "desligada")
        self.assertEqual(len(self.mudancas), 1)


class TestNaoCarregada(Base):
    carregadas = {"friday"}

    async def test_ligar_sem_modelo_carregado_409_e_nada_muda(self):
        """Foco 2: o .onnx não carregou -> recusa e o arquivo não muda."""
        antes = open(self.p).read()
        for modo in ("ativa", "sombra"):
            r = await self.cli.put("/wakewords/sexta_feira", headers=self.h, json={"modo": modo})
            self.assertEqual(r.status, 409)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_desligar_sempre_pode(self):
        r = await self.cli.put("/wakewords/sexta_feira", headers=self.h, json={"modo": "desligada"})
        self.assertEqual(r.status, 200)
        self.assertEqual(json.load(open(self.p))["palavras_extras"][0]["modo"], "desligada")
        lista = await r.json()
        self.assertFalse([p for p in lista if p["nome"] == "sexta_feira"][0]["treinada"])


class TestSemPalavrasFn(unittest.IsolatedAsyncioTestCase):
    async def test_rotas_nao_registradas(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "config.json"); cfg = c.carregar(p)
        cli = TestClient(TestServer(porta_local.criar_app(p, lambda: {}, lambda n: None)))
        await cli.start_server()
        try:
            r = await cli.get("/wakewords", headers={"Authorization": f"Bearer {cfg['senha_porta_local']}"})
            self.assertEqual(r.status, 404)
        finally:
            await cli.close()

class TestStatusMusica(unittest.IsolatedAsyncioTestCase):
    """OTA (spec 2026-11-10 §6.7): `musica` só quando pedida (o sendspin-cli é um subprocesso na Pi)."""

    async def test_musica_so_com_o_parametro(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "config.json"); cfg = c.carregar(p); c.gravar(p, cfg)
        chamadas = []

        async def musica():
            chamadas.append(1)
            return True
        cli = TestClient(TestServer(porta_local.criar_app(p, lambda: {"estado": "parada"}, lambda n: None,
                                                          musica_fn=musica)))
        await cli.start_server()
        try:
            h = {"Authorization": f"Bearer {c.carregar(p)['senha_porta_local']}"}
            self.assertNotIn("musica", await (await cli.get("/status", headers=h)).json())
            self.assertEqual(chamadas, [])
            self.assertIs((await (await cli.get("/status?musica=1", headers=h)).json())["musica"], True)
        finally:
            await cli.close()


class TestNomesEmIngles(Base):
    """The settings show the English name and the old one; a request may use either; both at once is refused."""
    SENHAS = ("senha_porta_local", "local_port_password")

    async def test_put_com_nome_ingles_e_resposta_com_os_dois(self):
        r = await self.cli.put("/config", headers=self.h, json={"wake_threshold": 0.6, "mute": True})
        self.assertEqual(r.status, 200)
        corpo = await r.json()
        self.assertEqual((corpo["wake_threshold"], corpo["limiar_palavra"]), (0.6, 0.6))
        self.assertIs(json.load(open(self.p))["mudo"], True)
        self.assertEqual(len(self.mudancas), 1)
        for nome in self.SENHAS:
            self.assertNotIn(nome, corpo)

    async def test_put_com_nome_antigo_de_versao_anterior(self):
        r = await self.cli.put("/config", headers=self.h, json={"limiar_palavra": 0.7})
        self.assertEqual(r.status, 200)
        self.assertEqual(json.load(open(self.p))["wake_threshold"], 0.7)

    async def test_put_palavra_extra_em_ingles_vira_o_nome_do_programa(self):
        extra = {"name": "sexta_feira", "file": "/m/sexta_feira.onnx", "threshold": 0.4, "mode": "shadow"}
        r = await self.cli.put("/config", headers=self.h, json={"extra_wake_words": [extra]})
        self.assertEqual(r.status, 200)
        self.assertEqual((await r.json())["palavras_extras"][0],
                         {"nome": "sexta_feira", "arquivo": "/m/sexta_feira.onnx", "limiar": 0.4, "modo": "sombra"})

    async def test_put_de_uma_palavra_com_um_ajuste_em_dois_nomes_400_e_nada_muda(self):
        antes = open(self.p).read()
        palavra = {"name": "sexta_feira", "file": "/m/sexta_feira.onnx", "threshold": 0.4, "limiar": 0.5,
                   "mode": "shadow"}
        r = await self.cli.put("/config", headers=self.h, json={"extra_wake_words": [palavra]})
        self.assertEqual(r.status, 400)
        self.assertIn("extra_wake_words.threshold", (await r.json())["erro"])
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_com_os_dois_nomes_da_mesma_chave_400_e_nada_muda(self):
        antes = open(self.p).read()
        r = await self.cli.put("/config", headers=self.h, json={"mute": True, "mudo": False})
        self.assertEqual(r.status, 400)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_fora_da_faixa_erro_com_o_nome_ingles(self):
        antes = open(self.p).read()
        r = await self.cli.put("/config", headers=self.h, json={"wake_threshold": 7})
        self.assertEqual(r.status, 400)
        self.assertIn("wake_threshold", (await r.json())["erro"])
        self.assertEqual(open(self.p).read(), antes)

    async def test_put_da_senha_com_nome_ingles_400_e_nome_em_ingles(self):
        antes = open(self.p).read()
        r = await self.cli.put("/config", headers=self.h, json={"local_port_password": "x"})
        self.assertEqual(r.status, 400)
        self.assertIn("local_port_password", (await r.json())["erro"])
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_de_ajuste_retirado_400(self):
        antes = open(self.p).read()
        r = await self.cli.put("/config", headers=self.h, json={"volume_sons": -5})
        self.assertEqual(r.status, 400)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_put_com_lista_em_vez_de_objeto_400(self):
        antes = open(self.p).read()
        r = await self.cli.put("/config", headers=self.h, json=[1, 2])
        self.assertEqual(r.status, 400)
        self.assertEqual(open(self.p).read(), antes); self.assertEqual(self.mudancas, [])

    async def test_get_config_nao_mostra_a_senha_com_nenhum_dos_nomes(self):
        corpo = await (await self.cli.get("/config", headers=self.h)).json()
        for nome in self.SENHAS:
            self.assertNotIn(nome, corpo)
        self.assertNotIn(self.h["Authorization"].removeprefix("Bearer "), json.dumps(corpo))
        self.assertEqual(corpo["wake_threshold"], corpo["limiar_palavra"])


if __name__ == "__main__":
    unittest.main()
