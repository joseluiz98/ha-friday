"""cd /srv/friday/app && python3 -m unittest test_canal_casa -v   (spec 2026-10-12 §3)"""
import asyncio, json, os, stat, tempfile, time, unittest
from datetime import datetime, timezone
import canal_casa as cc
from arbitration import Arbiter

SAT = {"sat-0a1b2c": {"comodo": "Escritório", "senha": "s" * 43, "ip": "192.0.2.15"}}


class Deps:
    """IO simulado: presença do Alex, IP do Wi-Fi, campainha da Pi e registro."""

    def __init__(self, presenca="home", respostas=None, ip_wifi="192.0.2.8"):
        self.entregas = cc.Entregas()
        self.satelites = dict(SAT)
        self._presenca, self._ip_wifi = presenca, ip_wifi
        self.respostas = {"192.0.2.15": "vou_abrir"} if respostas is None else respostas
        self.tocadas, self.registros, self.tipos = [], [], []
        self.espera_conexao_s, self.espera_fim_s = 0.5, 0.5

    async def presenca(self):
        if isinstance(self._presenca, Exception):
            raise self._presenca
        return self._presenca

    async def ip_wifi(self, sid):
        return self._ip_wifi

    async def campainha(self, ip, senha, eid, tipo=None):
        self.tocadas.append(ip)
        self.tipos.append(tipo)
        r = self.respostas.get(ip)
        if r is None or isinstance(r, Exception):
            raise ConnectionError(ip)
        return r

    def registrar(self, linha):
        self.registros.append(linha)


async def simular_satelite(deps, atender=True, conectar=True, atraso=0.05, falar=True):
    """O que o bot faz quando a Pi abre a conversa de entrega: ela fala (`falar`), alguém responde (`atender`) e a
    conversa termina."""
    for _ in range(200):  # até 2 s: se o bot não criou a entrega (ex.: "fora de casa"), não há o que simular
        if deps.entregas.ativas():
            break
        await asyncio.sleep(0.01)
    else:
        return
    eid = deps.entregas.ativas()[0]
    await asyncio.sleep(atraso)
    if conectar:
        e = deps.entregas.conectou(eid)
        assert e.texto
        if falar:
            deps.entregas.falou(eid)
        if atender:
            deps.entregas.atendida(eid)
        deps.entregas.terminou(eid)


class TestValidar(unittest.TestCase):
    def test_pedido_valido(self):
        self.assertEqual(cc.validar_pedido({"destino": "jose", "texto": " Roupa ", "tipo": "lembrete"}),
                         ("jose", "Roupa", "lembrete"))
        self.assertEqual(cc.validar_pedido({"destino": "satelite:sat-0a1b2c", "texto": "x"})[2], "aviso")

    def test_pedido_invalido(self):
        for ruim in (None, [], {"destino": "bia", "texto": "x"}, {"destino": "jose"}, {"destino": "jose", "texto": ""},
                     {"destino": "jose", "texto": "x" * 1001}, {"destino": "satelite:../x", "texto": "x"},
                     {"destino": "jose", "texto": "x", "tipo": "spam"}):
            with self.assertRaises(ValueError, msg=ruim):
                cc.validar_pedido(ruim)


class TestEntregar(unittest.IsolatedAsyncioTestCase):
    async def test_atendida_e_entregue(self):
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa"}, d), simular_satelite(d))
        self.assertEqual(r, {"resultado": "entregue", "satelite": "sat-0a1b2c"})
        self.assertEqual(d.registros[-1]["resultado"], "entregue")
        self.assertEqual(d.entregas.ativas(), [])

    async def test_ninguem_responde_e_nao_entregue(self):
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa"}, d),
                                    simular_satelite(d, atender=False))
        self.assertEqual(r["resultado"], "nao_entregue")

    async def test_a_spoken_unanswered_reminder_is_falado(self):
        # 2026-12-18: the satellite closes a reminder right after her speech, so nobody can answer; the brain's
        # Telegram rule must not read that as a failure
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": "lembrete"}, d),
                                    simular_satelite(d, atender=False))
        self.assertEqual(r, {"resultado": "falado", "satelite": "sat-0a1b2c"})
        self.assertEqual(d.registros[-1]["resultado"], "falado")

    async def test_a_spoken_unanswered_aviso_stays_nao_entregue(self):
        for tipo in ("aviso", "aprendizagem"):
            d = Deps()
            r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": tipo}, d),
                                        simular_satelite(d, atender=False))
            self.assertEqual(r["resultado"], "nao_entregue", tipo)

    async def test_a_reminder_with_the_button_is_entregue(self):
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": "lembrete"}, d),
                                    simular_satelite(d, atender=True))
        self.assertEqual(r["resultado"], "entregue")

    async def test_a_reminder_that_was_never_spoken_stays_nao_entregue(self):
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": "lembrete"}, d),
                                    simular_satelite(d, atender=False, falar=False))
        self.assertEqual(r["resultado"], "nao_entregue")
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": "lembrete"}, d),
                                    simular_satelite(d, conectar=False))
        self.assertEqual(r["resultado"], "nao_entregue")

    async def test_the_doorbell_carries_the_delivery_type(self):
        # 2026-12-18: the satellite closes a reminder after her speech; it learns the type from the doorbell
        for tipo in ("lembrete", "aviso", "aprendizagem"):
            d = Deps()
            await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": tipo}, d),
                                 simular_satelite(d))
            self.assertEqual(d.tipos, [tipo])

    async def test_a_request_without_type_rings_as_aviso(self):
        d = Deps()
        await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa"}, d), simular_satelite(d))
        self.assertEqual(d.tipos, ["aviso"])

    async def test_pi_nao_abre_a_conversa_e_nao_entregue(self):
        d = Deps()
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "Roupa"}, d),
                                    simular_satelite(d, conectar=False))
        self.assertEqual(r["resultado"], "nao_entregue")

    async def test_jose_fora_de_casa(self):
        d = Deps(presenca="not_home")
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "fora_de_casa")
        self.assertEqual(d.tocadas, [])

    async def test_ha_fora_do_ar_tenta_o_satelite(self):
        d = Deps(presenca=ConnectionError("HA"))
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "x"}, d), simular_satelite(d))
        self.assertEqual(r["resultado"], "entregue")

    async def test_presenca_desconhecida_tenta_o_satelite(self):
        # HA recém-reiniciado: a pessoa nasce "unknown"; não é "fora de casa"
        for estado in ("unknown", "unavailable"):
            d = Deps(presenca=estado)
            r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "x"}, d), simular_satelite(d))
            self.assertEqual(r["resultado"], "entregue", estado)

    async def test_zona_diferente_de_casa_e_fora(self):
        d = Deps(presenca="Trabalho")
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "fora_de_casa")

    async def test_destino_satelite_ignora_presenca(self):
        d = Deps(presenca="not_home")
        r, _ = await asyncio.gather(cc.entregar({"destino": "satelite:sat-0a1b2c", "texto": "x"}, d),
                                    simular_satelite(d))
        self.assertEqual(r["resultado"], "entregue")

    async def test_nao_perturbe_responde_calado(self):
        d = Deps(respostas={"192.0.2.15": "calado"})
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "calado")

    async def test_cabo_mudo_usa_o_ip_do_wifi(self):
        d = Deps(respostas={"192.0.2.15": None, "192.0.2.8": "vou_abrir"})
        r, _ = await asyncio.gather(cc.entregar({"destino": "jose", "texto": "x"}, d), simular_satelite(d))
        self.assertEqual((r["resultado"], d.tocadas), ("entregue", ["192.0.2.15", "192.0.2.8"]))

    def two_rooms(self, **kw):
        d = Deps(**kw)
        d.satelites = {"sat-0a1b2c": SAT["sat-0a1b2c"], "sat-9f8e7d": {**SAT["sat-0a1b2c"], "ip": "192.0.2.16"}}
        d.respostas = {"192.0.2.15": "vou_abrir", "192.0.2.16": "vou_abrir"}
        return d

    async def deliver_reminder(self, d, asked_on):
        r, _ = await asyncio.gather(
            cc.entregar({"destino": "jose", "texto": "Roupa", "tipo": "lembrete"}, d, asked_on=asked_on),
            simular_satelite(d, atender=False))
        return r

    async def test_reminder_rings_on_the_satellite_that_was_asked(self):
        d = self.two_rooms()
        r = await self.deliver_reminder(d, "sat-9f8e7d")
        self.assertEqual((r["satelite"], d.tocadas), ("sat-9f8e7d", ["192.0.2.16"]))
        self.assertEqual(d.registros[0]["pedido_no"], "sat-9f8e7d")

    async def test_reminder_without_a_known_satellite_rings_on_the_first(self):
        for asked_on in (None, "", "sat-000000", "lixo"):
            d = self.two_rooms()
            r = await self.deliver_reminder(d, asked_on)
            self.assertEqual((r["satelite"], d.tocadas), ("sat-0a1b2c", ["192.0.2.15"]), asked_on)

    async def test_reminder_asked_on_a_satellite_still_needs_the_owner_at_home(self):
        d = self.two_rooms(presenca="not_home")
        self.assertEqual((await self.deliver_reminder(d, "sat-9f8e7d"))["resultado"], "fora_de_casa")
        self.assertEqual(d.tocadas, [])

    async def test_reminder_never_moves_to_another_room(self):
        for answer, result in ((None, "sem_satelite"), ("calado", "calado")):
            d = self.two_rooms()
            d._ip_wifi = None
            d.respostas["192.0.2.16"] = answer
            self.assertEqual((await self.deliver_reminder(d, "sat-9f8e7d"))["resultado"], result)
            self.assertEqual(d.tocadas, ["192.0.2.16"])

    async def test_satelite_fora_do_ar(self):
        d = Deps(respostas={}, ip_wifi=None)
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "sem_satelite")

    async def test_satelite_desconhecido(self):
        d = Deps()
        r = await cc.entregar({"destino": "satelite:sat-000000", "texto": "x"}, d)
        self.assertEqual(r["resultado"], "sem_satelite")

    async def test_sem_satelite_cadastrado(self):
        d = Deps()
        d.satelites = {}
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "sem_satelite")

    async def test_resposta_estranha_da_pi_e_erro(self):
        d = Deps(respostas={"192.0.2.15": "talvez"})
        self.assertEqual((await cc.entregar({"destino": "jose", "texto": "x"}, d))["resultado"], "erro")

    async def test_pedido_invalido_e_erro_sem_tocar(self):
        d = Deps()
        r = await cc.entregar({"destino": "jose"}, d)
        self.assertEqual(r["resultado"], "erro")
        self.assertEqual(d.tocadas, [])

    async def test_conexao_de_entrega_desconhecida(self):
        d = Deps()
        self.assertIsNone(d.entregas.conectou("naoexiste1"))


class TestSatelites(unittest.TestCase):
    def test_ler_cadastro_valida(self):
        with tempfile.TemporaryDirectory() as dd:
            p = os.path.join(dd, "satelites.json")
            with open(p, "w") as f:
                json.dump({"sat-0a1b2c": SAT["sat-0a1b2c"], "lixo": {"senha": "x"}, "sat-111111": {"ip": "1"}}, f)
            self.assertEqual(list(cc.ler_satelites(p)), ["sat-0a1b2c"])
        self.assertEqual(cc.ler_satelites("/nao/existe.json"), {})

    def test_autenticar_satelite_pela_senha_da_porta(self):
        self.assertEqual(cc.autenticar_satelite(SAT, "Bearer " + "s" * 43), "sat-0a1b2c")
        for ruim in ("Bearer errada", "", None, "s" * 43):
            self.assertIsNone(cc.autenticar_satelite(SAT, ruim))

    def test_token_do_canal(self):
        self.assertTrue(cc.token_confere("abc", "Bearer abc"))
        for ruim in ("Bearer abd", "abc", None, ""):
            self.assertFalse(cc.token_confere("abc", ruim))
        self.assertFalse(cc.token_confere("", "Bearer "))


class TestSatellitesWithoutBlocking(unittest.IsolatedAsyncioTestCase):
    """Revisão final de 19/10: com o Samba fora, o open() de /share/friday/satellites.json prendia o laço de eventos do
    bot (todas as sessões de voz) por ~25 s a cada aviso. A leitura vai para uma thread com prazo; estourou, vale o
    cache local."""

    async def test_stuck_share_falls_back_to_cache_without_blocking_the_loop(self):
        import threading, time
        with tempfile.TemporaryDirectory() as dd:
            cache = os.path.join(dd, "satellites.cache.json")
            with open(cache, "w") as f:
                json.dump({"sat-0a1b2c": SAT["sat-0a1b2c"]}, f)
            release = threading.Event()
            self.addCleanup(release.set)

            def stuck_read(primary, cache_path):
                release.wait(5)
                return {}

            ticks = []

            async def ticker():
                while True:
                    ticks.append(time.monotonic())
                    await asyncio.sleep(0.02)

            t = asyncio.create_task(ticker())
            start = time.monotonic()
            got = await cc.read_satellites_without_blocking("/share/x.json", cache, timeout_s=0.3, read=stuck_read)
            elapsed = time.monotonic() - start
            t.cancel()
            release.set()
            self.assertEqual(list(got), ["sat-0a1b2c"])
            self.assertLess(elapsed, 1.0)
            self.assertGreater(len(ticks), 5)  # o laço seguiu girando enquanto a leitura estava presa

    async def test_normal_read_returns_primary(self):
        got = await cc.read_satellites_without_blocking("p", "c", read=lambda p, c: {"sat-0a1b2c": SAT["sat-0a1b2c"]})
        self.assertEqual(list(got), ["sat-0a1b2c"])


class TestAviso(unittest.TestCase):
    def test_texto_do_timer_nao_atendido(self):
        t = cc.texto_aviso({"tipo": "timer_nao_atendido", "nome": "arroz", "duracao_s": 600,
                            "venceu_em": 1791849180.0}, SAT["sat-0a1b2c"])
        self.assertIn("arroz", t)
        self.assertIn("10 minutos", t)
        self.assertIn("Escritório", t)
        self.assertRegex(t, r"\d\d:\d\d")

    def test_texto_sem_nome(self):
        t = cc.texto_aviso({"tipo": "timer_nao_atendido", "nome": None, "duracao_s": 60}, SAT["sat-0a1b2c"])
        self.assertIn("sem nome", t)

    def test_tipo_desconhecido_recusa(self):
        for ruim in ({"tipo": "qualquer"}, {}, None, {"tipo": "timer_nao_atendido", "duracao_s": "x"}):
            with self.assertRaises(ValueError):
                cc.texto_aviso(ruim, SAT["sat-0a1b2c"])

    def test_nome_do_timer_nao_entra_cru(self):
        t = cc.texto_aviso({"tipo": "timer_nao_atendido", "nome": "x" * 200, "duracao_s": 60}, SAT["sat-0a1b2c"])
        self.assertLess(len(t), 250)


class TestTelegram(unittest.IsolatedAsyncioTestCase):
    async def test_direto_primeiro(self):
        feitos = []

        async def direto(t):
            feitos.append(("direto", t))

        async def cerebro(t):
            feitos.append(("cerebro", t))
        self.assertEqual(await cc.mandar_telegram("oi", direto, cerebro), "telegram")
        self.assertEqual(feitos, [("direto", "oi")])

    async def test_cai_no_cerebro_se_o_direto_falha(self):
        async def direto(t):
            raise RuntimeError("sem a ferramenta")

        feitos = []

        async def cerebro(t):
            feitos.append(t)
        self.assertEqual(await cc.mandar_telegram("oi", direto, cerebro), "cerebro")
        self.assertEqual(feitos, ["oi"])

    async def test_os_dois_falham(self):
        async def falha(t):
            raise RuntimeError("x")
        self.assertEqual(await cc.mandar_telegram("oi", falha, falha), "falhou")


class TestLembreteDoAgendador(unittest.TestCase):
    """POST /reminder: o OpenClaw avisa a conclusão de um lembrete (delivery.completionDestination webhook)."""

    def evento(self, **kw):
        e = {"action": "finished", "jobId": "e256aeec", "status": "ok",
             "summary": "Alex, lembrete das 18:30: hora de testar."}
        e.update(kw)
        return e

    def test_vira_pedido_de_lembrete_para_o_jose(self):
        self.assertEqual(cc.pedido_do_lembrete(self.evento()),
                         {"destino": "jose", "tipo": "lembrete", "texto": "Alex, lembrete das 18:30: hora de testar."})

    def test_pedido_passa_na_validacao_da_entrega(self):
        self.assertEqual(cc.validar_pedido(cc.pedido_do_lembrete(self.evento()))[2], "lembrete")

    def test_texto_longo_e_cortado_no_limite_da_entrega(self):
        p = cc.pedido_do_lembrete(self.evento(summary="a" * 3000))
        self.assertEqual(len(p["texto"]), cc.MAX_TEXTO)

    def test_ignora_o_que_nao_e_lembrete_concluido(self):
        for ruim in (None, [], {}, self.evento(status="error"), self.evento(action="started"),
                     self.evento(summary=""), self.evento(summary="   "), self.evento(summary=None),
                     self.evento(summary="NO_REPLY")):
            self.assertIsNone(cc.pedido_do_lembrete(ruim), ruim)


class TestFailedReminder(unittest.TestCase):
    """30/12: the scheduler does not run a failed reminder again, so its text goes out from here."""

    def event(self, payload=None, **kw):
        job = {"id": "j1", "payload": payload or {"kind": "command", "argv": ["printf", "%s", "pagar o imposto"]}}
        return {"action": "finished", "jobId": "j1", "status": "error", "job": job, **kw}

    def test_the_text_that_was_asked_and_what_failed(self):
        brain = {"kind": "agentTurn", "message": "This is a scheduled reminder for X. Rules.\n\ncomprar ração\n\n"
                                                 "Before the reply, do this: ver o preço"}
        out = cc.failed_reminder(self.event(brain))
        self.assertEqual(out["texto"], "comprar ração\nA parte que dependia de pesquisa não foi feita.")
        self.assertEqual(cc.validar_pedido(out)[2], "lembrete")
        old = {"kind": "agentTurn", "message": "dar o remédio"}
        self.assertEqual(cc.failed_reminder(self.event(old))["texto"], "dar o remédio\nEste lembrete teve uma falha.")
        day = {"kind": "command", "argv": ["python3", "/s/criar-lembrete/business_day.py", "20", "previous", "*", "2026-12-30-ab", "emitir a nota"]}
        self.assertIn("emitir a nota\nNão foi possível conferir", cc.failed_reminder(self.event(day))["texto"])

    def test_a_skipped_run_and_a_run_with_no_text_are_failures(self):
        self.assertIsNotNone(cc.failed_reminder(self.event(status="skipped")))
        self.assertIsNotNone(cc.failed_reminder(self.event(status="ok", summary=" ")))

    def test_a_good_or_silent_run_is_not(self):
        for good in (self.event(status="ok", summary="x"), self.event(status="ok", summary="NO_REPLY"),
                     self.event(status="ok", deliverySuppressionReason="silent"), self.event(action="started"),
                     self.event(job=None), None, []):
            self.assertIsNone(cc.failed_reminder(good), good)

    def test_a_long_text_stays_in_the_limit(self):
        out = cc.failed_reminder(self.event({"kind": "command", "argv": ["printf", "%s", "a" * 3000]}))
        self.assertLessEqual(len(out["texto"]), cc.MAX_TEXTO)

    def test_the_tries_of_one_job_are_told_one_time(self):
        clock = [0.0]
        seen = cc.RecentFailures(window_s=100, now=lambda: clock[0])
        once = lambda i: {"jobId": i, "job": {"schedule": {"kind": "at"}}}
        self.assertEqual([seen.first(once("a")), seen.first(once("a")), seen.first(once("b"))], [True, False, True])
        clock[0] = 101
        self.assertTrue(seen.first(once("a")))

    def test_each_failure_of_a_repeating_job_is_told(self):
        seen, daily = cc.RecentFailures(), {"jobId": "a", "job": {"schedule": {"kind": "cron"}}}
        self.assertEqual([seen.first(daily), seen.first(daily)], [True, True])


class TestAvisoCadastro(unittest.TestCase):
    """Spec 2026-10-15 D18, D25."""

    def test_aprovado(self):
        t = cc.texto_aviso({"tipo": "cadastro_voz", "nome": "Bia", "aprovado": True, "motivo": None,
                            "numeros": {"nova": "9/10", "falsas_barradas": "28/31"}}, SAT["sat-0a1b2c"])
        self.assertIn("a voz de Bia foi aprendida", t)
        self.assertIn("9/10", t); self.assertIn("28/31", t)

    def test_reprovado(self):
        t = cc.texto_aviso({"tipo": "cadastro_voz", "nome": "Bia", "aprovado": False,
                            "motivo": "tentativas da pessoa nova aceitas: 6 de 10", "numeros": {}}, SAT["sat-0a1b2c"])
        self.assertIn("não foi aprendida", t); self.assertIn("6 de 10", t)

    def corpo(self, palavras, aprovado):
        return {"tipo": "cadastro_voz", "nome": "Bia", "aprovado": aprovado, "palavras": palavras}

    def test_duas_palavras_aprovadas(self):
        t = cc.texto_aviso(self.corpo([{"palavra": "Friday", "aprovado": True, "numeros": {"nova": "9/10"}},
                                       {"palavra": "Sexta-feira", "aprovado": True, "numeros": {"nova": "8/10"}}], True),
                           SAT["sat-0a1b2c"])
        self.assertIn("foi aprendida para Friday", t); self.assertIn("e Sexta-feira", t)
        self.assertIn("9/10", t); self.assertIn("8/10", t)

    def test_uma_aprovada_e_uma_reprovada_diz_as_duas_coisas(self):
        t = cc.texto_aviso(self.corpo([{"palavra": "Friday", "aprovado": True, "numeros": {}},
                                       {"palavra": "Sexta-feira", "aprovado": False,
                                        "motivo": "faltam negativos para provar o verificador"}], True), SAT["sat-0a1b2c"])
        self.assertIn("foi aprendida para Friday", t)
        self.assertIn("não para Sexta-feira (faltam negativos", t)
        self.assertIn("continua como antes", t)

    def test_nenhuma_aprovada(self):
        t = cc.texto_aviso(self.corpo([{"palavra": "Friday", "aprovado": False, "motivo": "a"},
                                       {"palavra": "Sexta-feira", "aprovado": False, "motivo": "b"}], False), SAT["sat-0a1b2c"])
        self.assertIn("não foi aprendida: Friday (a); Sexta-feira (b)", t)

    def test_diz_quem_ainda_precisa_ensinar_a_voz(self):
        item = {"palavra": "Sexta-feira", "aprovado": True, "numeros": {}, "sem": ["Ana", "Caio"], "primeira": True}
        t = cc.texto_aviso(self.corpo([item], True), {})
        self.assertIn("com Sexta-feira posso deixar de ouvir Ana e Caio", t)
        self.assertIn("aprender a voz", t)
        for interno in ("satélite", "cérebro", "modelo", "verificador", "servidor", "trein"):
            self.assertNotIn(interno, t.lower())

    def test_duas_palavras_com_a_mesma_pessoa_vao_no_plural(self):
        itens = [{"palavra": p, "aprovado": True, "numeros": {}, "sem": ["Ana"]} for p in ("Friday", "Sexta-feira")]
        t = cc.texto_aviso(self.corpo(itens, True), {})
        self.assertIn("com Friday e Sexta-feira posso deixar de ouvir Ana; falta eu aprender a voz com essas palavras.", t)

    def test_na_primeira_vez_sem_nomes_avisa_quem_mais_usa_a_palavra(self):
        itens = [{"palavra": p, "aprovado": True, "numeros": {}, "sem": [], "primeira": True}
                 for p in ("Friday", "Sexta-feira")]
        t = cc.texto_aviso(self.corpo(itens, True), {})
        self.assertIn("Quem mais usa Friday e Sexta-feira", t)
        self.assertEqual(t.count("Quem mais usa"), 1)

    def test_sem_novidade_ou_reprovada_nao_avisa(self):
        for item in ({"palavra": "Friday", "aprovado": True, "numeros": {}, "sem": [], "primeira": False},
                     {"palavra": "Friday", "aprovado": False, "motivo": "x", "sem": ["Ana"], "primeira": True}):
            t = cc.texto_aviso(self.corpo([item], item["aprovado"]), {})
            self.assertNotIn("Quem mais usa", t)
            self.assertNotIn("deixar de ouvir", t)

    def test_o_comodo_entra_sem_preposicao(self):
        c = {"tipo": "cadastro_voz", "nome": "Bia", "aprovado": True, "numeros": {}}
        self.assertTrue(cc.texto_aviso(c, {"comodo": "sala"}).startswith("Aprendizagem de voz (sala): "))
        self.assertTrue(cc.texto_aviso(c, {}).startswith("Aprendizagem de voz em casa: "))

    def test_o_texto_falado_nao_expoe_o_mecanismo(self):
        casos = [{"tipo": "cadastro_voz", "nome": "Bia", "aprovado": False, "motivo": "x", "numeros": {}},
                 self.corpo([{"palavra": "Friday", "aprovado": True, "numeros": {}}], True),
                 self.corpo([{"palavra": "Friday", "aprovado": False, "motivo": "x"}], False)]
        for c in casos:
            for sat in (SAT["sat-0a1b2c"], {}):
                for interno in ("satélite", "cérebro", "modelo"):
                    self.assertNotIn(interno, cc.texto_aviso(c, sat).lower())

    def test_palavras_invalidas(self):
        for ruim in ([], "x", [{"palavra": "", "aprovado": True}], [{"palavra": "A", "aprovado": "sim"}],
                     [{"palavra": "A", "aprovado": True}] * 7):
            with self.assertRaises(ValueError, msg=ruim):
                cc.texto_aviso(self.corpo(ruim, True), SAT["sat-0a1b2c"])

    def test_invalido(self):
        for ruim in ({"tipo": "cadastro_voz", "nome": "", "aprovado": True},
                     {"tipo": "cadastro_voz", "nome": "Bia", "aprovado": "sim"},
                     {"tipo": "cadastro_voz", "nome": "K" * 21, "aprovado": True}):
            with self.assertRaises(ValueError, msg=ruim):
                cc.texto_aviso(ruim, SAT["sat-0a1b2c"])

    def test_tipo_de_entrega_aprendizagem(self):
        self.assertEqual(cc.validar_pedido({"destino": "satelite:sat-0a1b2c", "texto": "x", "tipo": "aprendizagem"})[2],
                         "aprendizagem")

    def test_e_aviso_de_cadastro(self):
        self.assertTrue(cc.e_aviso_de_cadastro({"tipo": "cadastro_voz"}))
        self.assertFalse(cc.e_aviso_de_cadastro({"tipo": "timer_nao_atendido"}))
        self.assertFalse(cc.e_aviso_de_cadastro(None))


class TestOwnerAlert(unittest.TestCase):
    """POST /owner_alert {text}: the VM's server agent tells the owner on Telegram (the same sender as /satellite_alert)."""

    def run_alert(self, header, body, via="telegram"):
        sent = []

        async def send(texto):
            sent.append(texto)
            return via

        r = asyncio.run(cc.handle_owner_alert("segredo", header, body, send))
        return r, sent

    def test_owner_alert_requires_token(self):
        for header in (None, "Bearer outro", "segredo", "Bearer "):
            (status, saida), sent = self.run_alert(header, {"text": "Oi"})
            self.assertEqual(status, 401, header)
            self.assertEqual(sent, [], header)  # nothing leaves without the token
        (status, _), sent = self.run_alert("Bearer segredo", {"text": "Oi"})
        self.assertEqual((status, sent), (200, ["Oi"]))

    def test_owner_alert_refuses_when_the_token_file_is_empty(self):
        sent = []

        async def send(texto):
            sent.append(texto)
            return "telegram"

        status, _ = asyncio.run(cc.handle_owner_alert("", "Bearer ", {"text": "Oi"}, send))
        self.assertEqual((status, sent), (401, []))

    def test_owner_alert_sends_telegram_text(self):
        (status, saida), sent = self.run_alert("Bearer segredo", {"text": "  Atualizei o reconhecimento de voz de Ana.  "})
        self.assertEqual(status, 200)
        self.assertEqual(saida, {"enviado": "telegram"})
        self.assertEqual(sent, ["Atualizei o reconhecimento de voz de Ana."])  # trimmed, the text as it came

    def test_owner_alert_reports_the_brain_fallback(self):
        (status, saida), _ = self.run_alert("Bearer segredo", {"text": "Oi"}, via="cerebro")
        self.assertEqual((status, saida), (200, {"enviado": "cerebro"}))

    def test_owner_alert_failure_is_a_502(self):
        (status, saida), sent = self.run_alert("Bearer segredo", {"text": "Oi"}, via="falhou")
        self.assertEqual((status, saida), (502, {"enviado": "falhou"}))
        self.assertEqual(sent, ["Oi"])

    def test_owner_alert_bad_body_is_a_400_and_sends_nothing(self):
        for body in (None, [], {}, {"text": ""}, {"text": "   "}, {"text": 7}, {"text": "x" * (cc.MAX_TEXTO + 1)}):
            (status, _), sent = self.run_alert("Bearer segredo", body)
            self.assertEqual((status, sent), (400, []), body)

    def test_owner_alert_route_wiring_and_brain_fallback_wording(self):
        """The brain reads the fallback prompt: it must not call the owner's house "satélite" (designing-for-friday)."""
        t = open(os.path.join(os.path.dirname(__file__), "bot.py")).read()
        corpo = t.split('@app.post("/owner_alert")', 1)[1].split("@app.", 1)[0]
        self.assertIn("cc.handle_owner_alert(", corpo)
        self.assertIn("_ler_token_announce()", corpo)  # the agent's own token, as /announce
        self.assertNotIn("satélite", corpo)
        self.assertIn("telegram_via_cerebro_casa", corpo)


class TestCadastroComCache(unittest.TestCase):
    SAT = {"sat-0a1b2c": {"comodo": "escritorio", "senha": "x" * 40, "ip": "192.0.2.15"}}
    def setUp(self):
        d = tempfile.mkdtemp(); self.principal = os.path.join(d, "satellites.json"); self.cache = os.path.join(d, "cache.json")
    def test_principal_ok_atualiza_o_cache(self):
        json.dump(self.SAT, open(self.principal, "w"))
        self.assertEqual(cc.ler_satelites_com_cache(self.principal, self.cache), self.SAT)
        self.assertEqual(json.load(open(self.cache)), self.SAT)
        self.assertEqual(stat.S_IMODE(os.stat(self.cache).st_mode), 0o600)
    def test_principal_fora_usa_o_cache(self):
        json.dump(self.SAT, open(self.cache, "w"))
        self.assertEqual(cc.ler_satelites_com_cache(self.principal, self.cache), self.SAT)
    def test_sem_nenhum_devolve_vazio(self):
        self.assertEqual(cc.ler_satelites_com_cache(self.principal, self.cache), {})
    def test_principal_vazio_nao_apaga_o_cache(self):
        json.dump(self.SAT, open(self.cache, "w")); json.dump({}, open(self.principal, "w"))
        self.assertEqual(cc.ler_satelites_com_cache(self.principal, self.cache), self.SAT)


class TestMusicaDoAlarme(unittest.IsolatedAsyncioTestCase):
    """Spec 2026-10-21 R11: POST /satellite_media → script music_play no player do satélite."""
    class D:
        def __init__(self, sats, resposta=None, erro=None):
            self.satelites, self.chamadas, self._r, self._e = sats, [], resposta, erro

        async def play_music(self, player, query):
            self.chamadas.append((player, query))
            if self._e:
                raise self._e
            return self._r

    async def test_satellite_without_player_does_not_call_ha(self):
        d = self.D({"sat-1": {"comodo": "X"}})
        r = await cc.play_for_satellite("sat-1", "Legião Urbana", d)
        self.assertFalse(r["ok"])
        self.assertIn("erro", r)
        self.assertEqual(d.chamadas, [])

    async def test_satellite_with_player_calls_the_script_once(self):
        d = self.D({"sat-1": {"player": "media_player.x"}}, {"ok": True, "title": "Tempo Perdido"})
        r = await cc.play_for_satellite("sat-1", "Legião Urbana", d)
        self.assertEqual(r, {"ok": True, "title": "Tempo Perdido"})
        self.assertEqual(d.chamadas, [("media_player.x", "Legião Urbana")])

    async def test_script_not_ok_is_not_ok(self):
        d = self.D({"sat-1": {"player": "media_player.x"}}, {"ok": False, "title": None})
        self.assertFalse((await cc.play_for_satellite("sat-1", "x", d))["ok"])

    async def test_ha_error_is_not_ok_and_does_not_raise(self):
        d = self.D({"sat-1": {"player": "media_player.x"}}, erro=OSError("HA fora"))
        r = await cc.play_for_satellite("sat-1", "x", d)
        self.assertFalse(r["ok"])

    async def test_bad_query_is_refused_without_calling_ha(self):
        d = self.D({"sat-1": {"player": "media_player.x"}}, {"ok": True})
        for ruim in ("", "x" * 81, "a\nb", None, 3):
            r = await cc.play_for_satellite("sat-1", ruim, d)
            self.assertFalse(r["ok"], repr(ruim))
        self.assertEqual(d.chamadas, [])


class ArbitrationRoutesTest(unittest.IsolatedAsyncioTestCase):
    SATS = {"sat-1": {"senha": "s1"}, "sat-2": {"senha": "s2"}}

    def make(self, **kw):
        self.logs = []
        return Arbiter(window_s=0.05, log=self.logs.append, **kw)

    @staticmethod
    def body(**extra):
        return {"claim_id": "c1", "wake_word": "friday", "score": 0.8, "voice_dbfs": -30.0, **extra}

    async def test_presence_ok(self):
        arb = self.make()
        status, out = await cc.handle_presence(arb, self.SATS, "Bearer s1")
        self.assertEqual((status, out), (200, {"others_online": 0}))
        status, out = await cc.handle_presence(arb, self.SATS, "Bearer s2")
        self.assertEqual((status, out), (200, {"others_online": 1}))

    async def test_presence_unauthorized(self):
        arb = self.make()
        for auth in (None, "Bearer errada", "s1"):
            status, out = await cc.handle_presence(arb, self.SATS, auth)
            self.assertEqual((status, out), (401, {"error": "unauthorized"}))
        self.assertEqual(arb.presence("sat-9"), 0)  # nobody was registered by the failed calls

    async def test_claim_ok_returns_verdict(self):
        arb = self.make()
        status, out = await cc.handle_wake_claim(arb, self.SATS, "Bearer s1", self.body())
        self.assertEqual(status, 200)
        self.assertEqual((out["verdict"], out["reason"]), ("go", "alone"))

    async def test_claim_unauthorized(self):
        arb = self.make()
        arb.presence("sat-2")
        for auth in (None, "Bearer errada"):
            status, out = await cc.handle_wake_claim(arb, self.SATS, auth, self.body(satellite_id="sat-1"))
            self.assertEqual((status, out), (401, {"error": "unauthorized"}))
        self.assertEqual(self.logs, [])
        self.assertIsNone(arb._round)  # never joined or opened a round

    async def test_claim_bad_body_400(self):
        arb = self.make()
        bad = [None, [], "x", {}, self.body(claim_id=None), self.body(claim_id=""), self.body(claim_id=5),
               {k: v for k, v in self.body().items() if k != "score"},
               {k: v for k, v in self.body().items() if k != "voice_dbfs"},
               self.body(score="alto"), self.body(voice_dbfs=None), self.body(score=True),
               self.body(voice_dbfs=float("nan")), self.body(score=float("inf"))]
        for b in bad:
            status, out = await cc.handle_wake_claim(arb, self.SATS, "Bearer s1", b)
            self.assertEqual(status, 400, repr(b))
            self.assertIn("error", out)
        self.assertEqual(self.logs, [])

    async def test_claim_uses_authenticated_sid_not_body(self):
        arb = self.make()
        status, out = await cc.handle_wake_claim(arb, self.SATS, "Bearer s1", self.body(satellite_id="sat-2"))
        self.assertEqual(status, 200)
        self.assertEqual(self.logs[0]["winner"], "sat-1")
        self.assertEqual(self.logs[0]["candidates"][0]["sid"], "sat-1")
        self.assertEqual(arb.presence("sat-1"), 0)  # sat-2 was never marked online by the body

    async def test_two_satellites_one_round(self):
        arb = self.make()
        arb.presence("sat-1"); arb.presence("sat-2")
        (s1, o1), (s2, o2) = await asyncio.gather(
            cc.handle_wake_claim(arb, self.SATS, "Bearer s1", self.body(claim_id="a", voice_dbfs=-40.0)),
            cc.handle_wake_claim(arb, self.SATS, "Bearer s2", self.body(claim_id="b", voice_dbfs=-20.0)))
        self.assertEqual((o1["verdict"], o2["verdict"]), ("lost", "go"))

    async def test_log_writes_one_line_per_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "arbitration")
            old = os.environ.get("FRIDAY_ARBITRATION_DIR")
            os.environ["FRIDAY_ARBITRATION_DIR"] = d
            try:
                arb = Arbiter(window_s=0.05, same_activation_s=0.0, log=cc.write_arbitration_record)
                await cc.handle_wake_claim(arb, self.SATS, "Bearer s1", self.body(claim_id="a"))
                await cc.handle_wake_claim(arb, self.SATS, "Bearer s1", self.body(claim_id="b"))
            finally:
                if old is None:
                    del os.environ["FRIDAY_ARBITRATION_DIR"]
                else:
                    os.environ["FRIDAY_ARBITRATION_DIR"] = old
            files = os.listdir(d)
            self.assertEqual(len(files), 1)
            self.assertRegex(files[0], r"^\d{4}-\d{2}-\d{2}\.ndjson$")
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            path = os.path.join(d, files[0])
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            with open(path, encoding="utf-8") as f:
                lines = [json.loads(x) for x in f.read().splitlines()]
            self.assertEqual([r["candidates"][0]["claim_id"] for r in lines], ["a", "b"])
            self.assertEqual({r["reason"] for r in lines}, {"alone"})

    def test_log_day_uses_sao_paulo(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 2026-11-17 01:30 UTC is still 2026-11-16 in Sao Paulo (UTC-3)
            t = datetime(2026, 11, 17, 1, 30, tzinfo=timezone.utc).timestamp()
            cc.write_arbitration_record({"x": 1}, directory=tmp, now=t)
            self.assertEqual(os.listdir(tmp), ["2026-11-16.ndjson"])

    def test_log_writer_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = os.path.join(tmp, "file")
            open(blocker, "w").close()
            with self.assertLogs(level="WARNING"):
                cc.write_arbitration_record({"x": 1}, directory=os.path.join(blocker, "sub"))

    def test_offsets_reload_at_most_every_60s(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "offsets.json")
            with open(p, "w") as f:
                f.write('{"sat-1": 3}')
            now = [1000.0]
            arb = Arbiter()
            reloader = cc.OffsetsReloader(p, clock=lambda: now[0])
            reloader.apply(arb)
            self.assertEqual(arb.offsets, {"sat-1": 3.0})
            with open(p, "w") as f:
                f.write('{"sat-1": 5}')
            now[0] += 30
            reloader.apply(arb)
            self.assertEqual(arb.offsets, {"sat-1": 3.0})
            now[0] += 31
            reloader.apply(arb)
            self.assertEqual(arb.offsets, {"sat-1": 5.0})


class SatelliteRegistryCacheTest(unittest.IsolatedAsyncioTestCase):
    """Final review 16/11 (item 1): /satellite_presence (every 4 s per satellite) and /wake_claim authenticate against
    an in-memory copy; the SMB read runs in the background, single flight, at most every refresh_s."""
    A = {"sat-0a1b2c": {"senha": "a" * 32, "ip": "1.1.1.1"}}
    B = {"sat-0a1b2d": {"senha": "b" * 32, "ip": "1.1.1.2"}}

    def make(self, read, seed=lambda c: {}, refresh_s=45.0):
        self.now = [1000.0]
        return cc.SatelliteRegistryCache("p", "c", read=read, seed=seed, clock=lambda: self.now[0],
                                         refresh_s=refresh_s)

    async def test_current_never_awaits_a_stuck_read(self):
        import threading
        gate = threading.Event()
        calls = []

        def stuck(p, c):
            calls.append(1)
            gate.wait(5)
            return {}
        reg = self.make(stuck, seed=lambda c: dict(self.A))
        try:
            t0 = time.monotonic()
            for _ in range(50):
                self.assertEqual(reg.current(), self.A)  # seeded from the local cache, returned at once
            self.assertLess(time.monotonic() - t0, 0.2)
            self.now[0] += 100  # stale, but the first refresh is still stuck: no second read
            reg.current()
            await asyncio.sleep(0.05)
            self.assertEqual(len(calls), 1)
        finally:
            gate.set()
            await reg.wait_idle()

    async def test_refresh_replaces_copy_and_is_rate_limited(self):
        calls = []

        def read(p, c):
            calls.append(1)
            return dict(self.B)
        reg = self.make(read, seed=lambda c: dict(self.A))
        self.assertEqual(reg.current(), self.A)
        await reg.wait_idle()
        self.assertEqual(reg.current(), self.B)
        self.now[0] += 10
        reg.current()
        await reg.wait_idle()
        self.assertEqual(len(calls), 1)  # within refresh_s: no new read
        self.now[0] += 50
        reg.current()
        await reg.wait_idle()
        self.assertEqual(len(calls), 2)

    async def test_failed_or_empty_refresh_keeps_the_stale_copy(self):
        def boom(p, c):
            raise OSError("smb down")
        reg = self.make(boom, seed=lambda c: dict(self.A))
        reg.current()
        await reg.wait_idle()
        self.assertEqual(reg.current(), self.A)
        reg2 = self.make(lambda p, c: {}, seed=lambda c: dict(self.A))
        reg2.current()
        await reg2.wait_idle()
        self.assertEqual(reg2.current(), self.A)

    async def test_no_seed_starts_empty_then_fills(self):
        reg = self.make(lambda p, c: dict(self.B))
        self.assertEqual(reg.current(), {})
        await reg.wait_idle()
        self.assertEqual(reg.current(), self.B)

    async def test_seed_failure_is_empty(self):
        def bad(c):
            raise OSError("no cache")
        reg = self.make(lambda p, c: {}, seed=bad)
        self.assertEqual(reg.current(), {})
        await reg.wait_idle()


class TestIpWifiDaIntegracao(unittest.TestCase):  # 16/11: o webhook antigo saiu; o IP vem do agente do satélite
    def test_entidades_do_satelite(self):
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py")).read()
        self.assertNotIn("sensor.satelite_ultimo_contato", src)
        i = src.index("def entidades_ip_wifi")
        trecho = src[i:i + 300]
        self.assertIn('"sensor.friday_" + sid.replace("-", "_")', trecho)
        self.assertIn('"_wifi_ip_address"', trecho)
        self.assertIn('"_ip_address"', trecho)


if __name__ == "__main__":
    unittest.main()
