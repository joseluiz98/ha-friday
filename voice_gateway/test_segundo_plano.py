"""Testes do modo em segundo plano da voz (lógica pura, roda sem o Pipecat).

    cd /srv/friday/app && python3 -m unittest test_segundo_plano
"""

import asyncio
import os
import unittest

import segundo_plano as sp


class RelogioFalso:
    def __init__(self):
        self.agora = 100.0

    def __call__(self):
        return self.agora


class TestJanela(unittest.TestCase):
    def test_resposta_dentro_da_janela_volta_direto(self):
        async def cenario():
            async def cerebro():
                await asyncio.sleep(0.01)
                return "pronto"

            tarefa = asyncio.create_task(cerebro())
            return await sp.esperar_com_janela(tarefa, 1.0)

        self.assertEqual(asyncio.run(cenario()), (True, "pronto"))

    def test_estouro_da_janela_nao_cancela_o_cerebro(self):
        async def cenario():
            async def cerebro():
                await asyncio.sleep(0.2)
                return "atrasado"

            tarefa = asyncio.create_task(cerebro())
            primeira = await sp.esperar_com_janela(tarefa, 0.01)
            depois = await tarefa
            return primeira, depois

        self.assertEqual(asyncio.run(cenario()), ((False, None), "atrasado"))


class TestSilencio(unittest.TestCase):
    def test_voz_falando_nao_e_silencio(self):
        relogio = RelogioFalso()
        estado = sp.EstadoDaConversa(relogio)
        estado.voz_comecou()
        relogio.agora += 10
        self.assertFalse(estado.silencio(2.0))

    def test_atividade_recente_nao_e_silencio(self):
        relogio = RelogioFalso()
        estado = sp.EstadoDaConversa(relogio)
        estado.jose_falou()
        relogio.agora += 1.0
        self.assertFalse(estado.silencio(2.0))

    def test_silencio_depois_do_minimo(self):
        relogio = RelogioFalso()
        estado = sp.EstadoDaConversa(relogio)
        estado.voz_comecou()
        estado.voz_parou()
        relogio.agora += 2.5
        self.assertTrue(estado.silencio(2.0))

    def test_esperar_silencio_devolve_true_quando_cala(self):
        relogio = RelogioFalso()
        estado = sp.EstadoDaConversa(relogio)
        estado.voz_comecou()
        passos = []

        async def dormir(_):
            passos.append(1)
            if len(passos) == 2:
                estado.voz_parou()
            relogio.agora += 1.0

        self.assertTrue(asyncio.run(sp.esperar_silencio(estado, 2.0, 0.3, dormir)))

    def test_esperar_silencio_devolve_false_se_a_conversa_fecha(self):
        relogio = RelogioFalso()
        estado = sp.EstadoDaConversa(relogio)
        estado.voz_comecou()

        async def dormir(_):
            estado.aberta = False

        self.assertFalse(asyncio.run(sp.esperar_silencio(estado, 2.0, 0.3, dormir)))


class TestPessoaFalando(unittest.TestCase):
    """The answer of the brain does not start over a person: it waits for the end of the open Pi turn, 8 s at most."""

    def setUp(self):
        self.relogio = RelogioFalso()

    def _dormir(self, depois=None):
        async def dormir(s):
            self.relogio.agora += s
            self.assertLess(self.relogio.agora, 200.0, "the wait never ends")
            if depois:
                depois()
        return dormir

    def _fim_da_fala(self, falando):
        asyncio.run(sp.esperar_fim_da_fala(falando, dormir=self._dormir(), relogio=self.relogio))
        return self.relogio.agora - 100.0

    def test_without_pi_turns_nothing_waits(self):
        self.assertEqual(self._fim_da_fala(lambda: False), 0.0)

    def test_waits_for_the_end_of_the_turn(self):
        self.assertAlmostEqual(self._fim_da_fala(lambda: self.relogio.agora < 103.0), 3.0, delta=0.15)

    def test_a_turn_that_the_tv_holds_open_waits_8_s_at_most(self):
        self.assertAlmostEqual(self._fim_da_fala(lambda: True), 8.0, delta=0.15)

    def _entrega(self, falando, estado):
        ok = asyncio.run(sp.esperar_silencio(estado, dormir=self._dormir(), falando=falando, relogio=self.relogio))
        return ok, self.relogio.agora - 100.0

    def test_background_delivery_waits_for_the_turn_and_then_for_silence(self):
        estado = sp.EstadoDaConversa(self.relogio)
        self.relogio.agora += 10
        estado.ultima_atividade = 0.0
        self.relogio.agora = 100.0
        ok, levou = self._entrega(lambda: self.relogio.agora < 103.0, estado)
        self.assertTrue(ok)
        self.assertGreaterEqual(levou, 4.5)  # end of the turn at 3 s, then 2 s of silence from the last look
        self.assertLess(levou, 5.7)

    def test_background_delivery_is_not_held_by_the_tv_beyond_8_s(self):
        estado = sp.EstadoDaConversa(self.relogio)
        estado.ultima_atividade = 0.0
        ok, levou = self._entrega(lambda: True, estado)
        self.assertTrue(ok)
        self.assertAlmostEqual(levou, 8.0, delta=0.35)

    def test_the_limit_starts_again_after_she_speaks(self):
        """Person 0-3 s, she 4-14 s, the person again from 14.5 to 17 s: the answer does not start over the second turn."""
        estado = sp.EstadoDaConversa(self.relogio)

        def she():
            t = self.relogio.agora - 100.0
            if 4 <= t < 14 and not estado.voz_falando:
                estado.voz_comecou()
            elif t >= 14 and estado.voz_falando:
                estado.voz_parou()

        def falando():
            t = self.relogio.agora - 100.0
            return t < 3 or 14.5 <= t < 17
        ok = asyncio.run(sp.esperar_silencio(estado, dormir=self._dormir(she), falando=falando, relogio=self.relogio))
        self.assertTrue(ok)
        self.assertGreaterEqual(self.relogio.agora - 100.0, 18.5)

    def test_tv_talk_with_short_pauses_does_not_hold_it_without_end(self):
        estado = sp.EstadoDaConversa(self.relogio)
        ok, levou = self._entrega(lambda: (self.relogio.agora - 100.0) % 6.5 < 5, estado)  # 5 s of talk, 1.5 s of pause
        self.assertTrue(ok)
        self.assertLess(levou, 10.5)

    def test_background_delivery_without_pi_turns_is_as_before(self):
        estado = sp.EstadoDaConversa(self.relogio)
        estado.ultima_atividade = 0.0
        self.assertEqual(self._entrega(lambda: False, estado), (True, 0.0))

    def test_bot_wiring(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py"), encoding="utf-8") as f:
            bot = f.read()
        self.assertIn("return bool(turnos_pi and turnos_pi.speaking)", bot)
        self.assertIn("sp.esperar_silencio(estado, falando=pessoa_falando)", bot)
        janela = bot[bot.index("async def cerebro_desta_sessao"):]
        janela = janela[:janela.index("llm.register_function(")]
        espera = janela.index("await sp.esperar_fim_da_fala(pessoa_falando)")
        self.assertLess(espera, janela.index("pelo_telegram.vai_pelo_telegram(tarefa)"))
        self.assertLess(espera, janela.rindex("except asyncio.CancelledError"))


class TestManterAberta(unittest.TestCase):
    def test_so_mantem_com_pedido_pendente(self):
        estado = sp.EstadoDaConversa(RelogioFalso())
        self.assertFalse(estado.manter_aberta())
        estado.pendentes = 1
        self.assertTrue(estado.manter_aberta())


class TestTextos(unittest.TestCase):
    def test_texto_para_gemini_leva_pedido_e_resposta(self):
        t = sp.texto_para_gemini("ver a lavadora", "Foi o lembrete das 3h.")
        self.assertTrue(t.startswith("[Resposta do cérebro"))
        self.assertIn("ver a lavadora", t)
        self.assertIn("Foi o lembrete das 3h.", t)

    def test_push_limpa_markdown_e_preserva_entity_id(self):
        t = sp.texto_push("briefing", "**Pronto:** `automation.briefing_matinal_diario` desligada.")
        self.assertNotIn("**", t)
        self.assertNotIn("`", t)
        self.assertIn("automation.briefing_matinal_diario", t)
        self.assertIn("briefing", t)

    def test_push_longo_e_cortado_com_aviso(self):
        t = sp.texto_push("x", "a" * 2000, limite=300)
        self.assertLessEqual(len(t), 300)
        self.assertTrue(t.endswith("(resposta completa no app da Sexta-feira)"))


class TestRespostasPeloTelegram(unittest.TestCase):
    """14/11 (árvore de Natal): "me manda pelo Telegram" veio depois da chamada ao cérebro."""

    def _tarefas(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        aberta, pronta = loop.create_future(), loop.create_future()
        pronta.set_result("r")
        return aberta, pronta

    def test_marca_so_as_abertas(self):
        aberta, pronta = self._tarefas()
        r = sp.RespostasPeloTelegram()
        r.acompanhar(aberta)
        r.acompanhar(pronta)
        self.assertEqual(r.marcar(), 1)
        self.assertTrue(r.vai_pelo_telegram(aberta))
        self.assertFalse(r.vai_pelo_telegram(pronta))

    def test_sem_marca_nada_vai_pelo_telegram(self):
        aberta, _ = self._tarefas()
        r = sp.RespostasPeloTelegram()
        r.acompanhar(aberta)
        self.assertFalse(r.vai_pelo_telegram(aberta))
        self.assertEqual(r.segurando(1), 1)

    def test_marcada_nao_segura_a_conversa(self):
        aberta, _ = self._tarefas()
        r = sp.RespostasPeloTelegram()
        r.acompanhar(aberta)
        r.marcar()
        self.assertEqual(r.segurando(1), 0)
        self.assertEqual(r.segurando(2), 1)
        self.assertEqual(r.segurando(0), 0)

    def test_sem_pedido_marcar_devolve_zero(self):
        self.assertEqual(sp.RespostasPeloTelegram().marcar(), 0)


class TestTextoTelegram(unittest.TestCase):
    def test_resposta_inteira_sem_markdown(self):
        t = sp.texto_telegram("pedido x", "**Um:** a `rotina`\n\n2. dois")
        self.assertEqual(t, "Sobre “pedido x”:\n\nUm: a rotina\n\n2. dois")

    def test_corta_no_limite_do_telegram(self):
        t = sp.texto_telegram("p", "a" * 5000)
        self.assertLessEqual(len(t), 3500)
        self.assertTrue(t.endswith("(resposta completa no app da Sexta-feira)"))


if __name__ == "__main__":
    unittest.main()
