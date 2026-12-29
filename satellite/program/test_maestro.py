"""Testes do Maestro: cd /homeassistant/tools/satelite/programa && python3 -m unittest test_maestro -v"""
import unittest
from maestro import Ajustes, Maestro


def tipos(acoes):
    return [a[0] if a[1] is None else f"{a[0]}:{a[1]}" for a in acoes if a[0] not in ("registrar", "registrar_espera", "fim_da_resposta")]


def registro(acoes):
    return next(a[1] for a in acoes if a[0] == "registrar")


class Base(unittest.TestCase):
    def setUp(self):
        self.m = Maestro(Ajustes())

    def abrir_e_conectar(self, t=0.0):
        self.m.evento("palavra", t)
        self.m.evento("conectou", t + 1)


class TestAbrir(Base):
    def test_palavra_abre_com_som_luz_e_conexao(self):
        self.assertEqual(tipos(self.m.evento("palavra", 0.0)), ["som:inicio", "luz:ouvindo", "conectar"])
        self.assertEqual(self.m.estado, "conectando")

    def test_botao_parado_abre_igual_a_palavra(self):
        self.assertEqual(tipos(self.m.evento("botao", 0.0)), ["som:inicio", "luz:ouvindo", "conectar"])

    def test_palavra_dupla_nao_reconecta(self):
        self.m.evento("palavra", 0.0)
        self.assertEqual(self.m.evento("palavra", 0.3), [])

    def test_palavra_ignorada_ouvindo(self):
        self.abrir_e_conectar()
        self.assertEqual(self.m.evento("palavra", 2.0), [])
        self.assertEqual(self.m.estado, "ouvindo")


class TestWhileUpdating(Base):
    """Spec 2026-12-23 §7: while the ring shows `updating`, a wake word or the button opens no conversation; a time
    limit so that a lost `off` cannot leave her deaf."""
    MAX = 45 * 60

    def test_no_word_and_no_button_opens_a_conversation(self):
        self.m.updating(True, 0.0)
        for word in ("friday", "sexta_feira"):
            self.assertEqual(self.m.evento("palavra", 1.0, {"wake_word": word}), [])
            self.assertFalse(self.m.palavra_agiria({"wake_word": word}))
        self.assertEqual(self.m.evento("botao", 2.0, "verde"), [])
        self.assertEqual(self.m.estado, "parada")

    def test_off_ends_it_at_once(self):
        self.m.updating(True, 0.0)
        self.m.updating(False, 1.0)
        self.assertIn("conectar", [a[0] for a in self.m.evento("palavra", 2.0)])

    def test_it_ends_by_itself_45_minutes_after_the_first_updating(self):
        self.m.updating(True, 100.0)
        self.m.updating(True, 100.0 + self.MAX - 10)  # sent again: the time does not start again
        self.m.evento("tique", 100.0 + self.MAX - 1)
        self.assertTrue(self.m.updating_block)
        self.m.evento("tique", 100.0 + self.MAX)
        self.assertFalse(self.m.updating_block)
        self.m.updating(True, 100.0 + self.MAX + 5)  # still the same series
        self.assertFalse(self.m.updating_block)
        self.assertIn("conectar", [a[0] for a in self.m.evento("palavra", 100.0 + self.MAX + 6)])

    def test_a_new_series_after_off_blocks_again(self):
        self.m.updating(True, 0.0)
        self.m.updating(False, self.MAX + 1)
        self.m.updating(True, self.MAX + 2)
        self.assertTrue(self.m.updating_block)

    def test_the_word_does_not_cut_an_alarm_or_a_recado_and_alarms_still_ring(self):
        self.m.updating(True, 0.0)
        acoes = self.m.evento("timer_venceu", 1.0, {"id": "t1", "nome": None, "duracao_s": 60})
        self.assertIn(("alarme", "tocar"), acoes)
        self.assertEqual(self.m.evento("palavra", 2.0, {"wake_word": "friday"}), [])
        self.assertEqual(self.m.estado, "alarme")
        self.assertTrue(self.m.evento("botao", 3.0, "verde"))  # the button still stops it: it opens nothing
        self.assertEqual(self.m.estado, "parada")

    def test_a_reminder_still_rings(self):
        self.m.updating(True, 0.0)
        self.assertEqual(self.m.campainha("e1", 1.0, tipo="lembrete")[0], "vou_abrir")

    def test_the_button_still_cuts_a_conversation_that_was_already_open(self):
        self.abrir_e_conectar()
        self.m.updating(True, 2.0)
        self.assertIn("cortar", [a[0] for a in self.m.evento("botao", 3.0, "verde")])
        self.assertEqual(self.m.evento("botao", 4.0, "verde"), [])  # ... but does not open it again


class TestEsperaInicial(Base):
    def test_sem_fala_em_4s_fecha(self):
        self.abrir_e_conectar()
        self.assertEqual(self.m.evento("tique", 3.9), [])
        acoes = self.m.evento("tique", 4.0)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "sem_fala")
        self.assertEqual(self.m.estado, "parada")

    def test_fala_cancela_espera_inicial(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.5)
        self.assertEqual(self.m.evento("tique", 10.0), [])

    def test_espera_conta_mesmo_conectando(self):
        self.m.evento("palavra", 0.0)
        self.assertEqual(tipos(self.m.evento("tique", 4.0)), ["som:fim", "luz:parada", "desconectar"])


class TestFalaLonga(Base):
    """Spec 2026-10-21 R13: música cantada que o VAD confunde com voz não pode manter o microfone aberto."""
    def test_continuous_speech_closes_after_speech_max_s(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 0.5)
        self.assertEqual(self.m.evento("tique", 15.4), [])
        acoes = self.m.evento("tique", 15.6)
        self.assertIn(("desconectar", None), acoes)
        self.assertEqual(registro(acoes)["como_fechou"], "fala_longa")

    def test_speech_pauses_reset_the_ceiling(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 0.5)
        self.m.evento("fala_parou", 10.0)
        self.m.evento("fala_comecou", 10.3)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 20.0))
        self.assertEqual(self.m.estado, "ouvindo")

    def test_a_pause_the_detector_did_not_close_restarts_the_count(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 0.5)
        self.assertEqual(self.m.evento("fala_pausa", 10.0), [])
        self.assertEqual(self.m.evento("tique", 24.9), [])
        self.assertEqual(registro(self.m.evento("tique", 25.1))["como_fechou"], "fala_longa")

    def test_brain_pending_is_not_cut(self):
        self.abrir_e_conectar()
        self.m.evento("cerebro_pendente", 1.0, 1)
        self.m.evento("fala_comecou", 2.0)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 32.0))

    def test_whispered_open_with_speech_in_progress_also_has_ceiling(self):
        self.m.evento("palavra", 0.0, {"whisper": True})
        self.m.evento("conectou", 0.5)
        acoes = self.m.evento("tique", 16.0)
        self.assertEqual(registro(acoes)["como_fechou"], "fala_longa")

    def test_zero_turns_the_ceiling_off(self):  # 10/11: ditado longo no MK1; com ou sem música, nunca fecha
        self.m = Maestro(Ajustes(speech_max_s=0))
        self.abrir_e_conectar()
        self.m.evento("musica", 1.0, True)
        self.m.evento("fala_comecou", 0.5)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 60.0))
        self.assertEqual(self.m.estado, "ouvindo")

    def test_her_speech_is_not_counted(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 0.5)
        self.m.evento("ela_comecou", 1.0)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 30.0))
        self.assertEqual(self.m.estado, "ouvindo")


class TestModelUnreachable(Base):
    """28/12: four requests got no answer, no sound and no light: the server was not connected to the model."""

    def ask(self, *ready):
        self.m.evento("palavra", 0.0)
        for value in ready:
            self.m.evento("model_ready", 0.5, value)
        self.m.evento("conectou", 1.0)
        self.m.evento("fala_comecou", 1.2)
        self.m.evento("fala_parou", 3.0)

    def end(self, t=11.1):
        acoes = self.m.evento("tique", t)
        return registro(acoes)["como_fechou"], tipos(acoes)[0]

    def test_no_answer_and_no_model_is_an_error(self):
        self.ask(False)
        self.assertEqual(self.end(), ("model_unreachable", "som:erro"))
        self.assertEqual(self.m.estado, "parada")

    def test_no_answer_with_the_model_there_is_her_choice(self):
        self.ask(False, True)
        self.assertEqual(self.end(), ("calada", "som:fim"))

    def test_a_server_that_does_not_say_it_changes_nothing(self):
        self.ask()
        self.assertEqual(self.end(), ("calada", "som:fim"))

    def test_the_model_lost_in_the_middle_is_an_error(self):
        self.ask(False, True)
        self.m.evento("ela_comecou", 4.0); self.m.evento("ela_parou", 5.0)
        self.m.evento("model_ready", 5.5, False)
        self.m.evento("fala_comecou", 6.0); self.m.evento("fala_parou", 7.0)
        self.assertEqual(self.end(15.1), ("model_unreachable", "som:erro"))

    def test_nobody_spoke_closes_as_before(self):
        self.m.evento("palavra", 0.0); self.m.evento("model_ready", 0.5, False); self.m.evento("conectou", 1.0)
        self.assertEqual(self.end(30.0)[0], "sem_fala")

    def test_quiet_after_her_answer_closes_as_before(self):
        self.ask(True)
        self.m.evento("ela_comecou", 4.0); self.m.evento("ela_parou", 5.0)
        self.m.evento("model_ready", 6.0, False)
        self.assertEqual(self.end(30.0)[0], "silencio")

    def test_an_answer_of_the_brain_nobody_can_speak_is_an_error(self):
        self.ask(True)
        self.m.evento("cerebro_pendente", 4.0, 1)
        self.m.evento("tique", 11.1)
        self.assertEqual(self.m.estado, "aguardando")
        self.m.evento("model_ready", 12.0, False)
        self.m.evento("cerebro_pendente", 13.0, 0)
        self.assertEqual(self.end(40.0), ("model_unreachable", "som:erro"))

    def test_a_late_connection_still_gives_her_the_time_to_answer(self):
        self.ask(False)
        self.m.evento("model_ready", 10.5, True)
        self.assertEqual(self.m.evento("tique", 11.1), [])
        self.assertEqual(self.m.estado, "ouvindo")
        self.assertEqual(self.end(18.6), ("calada", "som:fim"))

    def test_a_reminder_she_cannot_speak_is_an_error(self):
        self.m.campainha("e1", 0.0)
        self.m.evento("model_ready", 0.5, False)
        self.m.evento("conectou", 1.0)
        self.assertEqual(self.end(30.0), ("model_unreachable", "som:erro"))

    def test_a_verdict_that_comes_after_the_limit_is_an_error_too(self):
        self.ask(False)
        self.m.evento("fala_comecou", 4.0)  # the room goes on talking: only the verdict of the gate closes
        self.m.evento("voice_gate", 5.0, "short_after_stop")
        acoes = self.m.evento("voice_gate", 11.5, "dropped")
        self.assertEqual(registro(acoes)["como_fechou"], "model_unreachable")

    def test_the_red_button_closes_with_no_error(self):
        self.ask(False)
        self.assertNotIn("som:erro", tipos(self.m.evento("botao", 5.0, "vermelho")))

    def test_the_next_conversation_starts_clean(self):
        self.ask(False)
        self.end()
        self.assertEqual(self.m.evento("model_ready", 12.0, False), [])
        self.m.evento("palavra", 20.0); self.m.evento("conectou", 21.0)
        self.m.evento("fala_comecou", 21.2); self.m.evento("fala_parou", 23.0)
        self.assertEqual(self.end(31.1), ("calada", "som:fim"))


class TestContinuacao(Base):
    def conversa(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.5)
        self.m.evento("ela_comecou", 3.0); self.m.evento("ela_parou", 5.0)

    def test_8s_de_silencio_depois_dela_fecha(self):
        self.conversa()
        self.assertEqual(self.m.evento("tique", 12.9), [])
        acoes = self.m.evento("tique", 13.0)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "silencio")

    def test_pedido_encadeado_mantem_aberto(self):
        self.conversa()
        self.m.evento("fala_comecou", 8.0)
        self.assertEqual(self.m.evento("tique", 13.0), [])
        self.m.evento("fala_parou", 9.0); self.m.evento("ela_comecou", 9.5); self.m.evento("ela_parou", 11.0)
        self.assertEqual(self.m.evento("tique", 18.9), [])
        self.assertEqual(tipos(self.m.evento("tique", 19.0)), ["som:fim", "luz:parada", "desconectar"])

    def test_cerebro_pendente_vai_para_aguardando(self):
        self.conversa()
        self.m.evento("cerebro_pendente", 6.0, 1)
        acoes = self.m.evento("tique", 13.0)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(self.m.estado, "aguardando")

    def test_resposta_que_nunca_vem_fecha_calada_em_8s(self):
        # spec 2026-10-15 D1: conversa aberta pela palavra; ela calada (áudio proativo) fecha em 8 s, não em 20 s
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.0)
        self.assertEqual(self.m.evento("tique", 9.9), [])
        self.assertEqual(registro(self.m.evento("tique", 10.0))["como_fechou"], "calada")


class TestCorte(Base):
    def test_botao_durante_conectando_corta(self):
        self.m.evento("palavra", 0.0)
        self.assertEqual(tipos(self.m.evento("botao", 0.5)), ["som:fim", "luz:parada", "cortar"])

    def test_mudo_fisico_ouvindo_corta(self):
        self.abrir_e_conectar()
        acoes = self.m.evento("mudo", 2.0, True)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "cortar"])  # no Jabra quem retém a luz é o anel
        self.assertEqual(self.m.estado, "cortada")

    def test_sentences_while_the_brain_works_keep_the_conversation(self):
        """28/12: she speaks at 5 s and at 30 s with the request still pending; the answer comes at 62 s. Also with
        music, which closes the conversation at the end of an answer."""
        for only_word in (True, False):
            for music in (False, True):
                m, log = Maestro(Ajustes(only_wake_word_interrupts=only_word)), []

                def ev(name, t, value=None):
                    log.extend(m.evento(name, t, value))

                def until(t0, t1):
                    for i in range(int(t0 * 10), int(t1 * 10)):
                        ev("tique", i / 10)

                def sentence(t):
                    ev("wait_sentence", t), ev("ela_comecou", t + 0.1), ev("musica", t + 0.2, music)
                    self.assertEqual(m.estado, "aguardando")
                    until(t + 0.3, t + 2), ev("ela_parou", t + 2)
                    self.assertEqual(m.estado, "aguardando")
                ev("palavra", 0.0), ev("conectou", 1.0), ev("fala_comecou", 1.2), ev("fala_parou", 3.0)
                ev("cerebro_pendente", 3.5, 1), until(3.6, 8.5)
                log.clear()
                sentence(8.5), until(10.6, 33.5), sentence(33.5), until(35.6, 65.0)
                case = (only_word, music)
                names = [a[0] for a in log]
                for never in ("desconectar", "registrar", "som", "fim_da_resposta", "registrar_espera"):
                    self.assertNotIn(never, names, case)
                self.assertNotIn(("microfone", True), log, case)
                ev("cerebro_pendente", 65.0, 0), until(65.1, 66.0), ev("ela_comecou", 66.0), ev("musica", 66.1, music)
                until(66.2, 72.0)
                self.assertNotIn("desconectar", [a[0] for a in log], case)
                self.assertEqual(m.estado, "ouvindo", case)
                ev("ela_parou", 72.0), until(72.1, 100.0)
                self.assertEqual(m.estado, "parada", case)

    def waiting(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2), self.m.evento("fala_parou", 3.0)
        self.m.evento("cerebro_pendente", 3.5, 1)

    def test_the_quiet_part_of_the_wait(self):
        """28/12 (owner): the music comes back during a long wait, and goes down for each thing she says."""
        self.assertFalse(self.m.quiet_wait(0.0))
        self.waiting()
        self.assertFalse(self.m.quiet_wait(4.0))  # the microphone is still open
        self.m.evento("wait_sentence", 8.0)
        self.assertFalse(self.m.quiet_wait(8.05))
        self.m.evento("ela_comecou", 8.1)
        self.assertFalse(self.m.quiet_wait(9.0))
        self.m.evento("ela_parou", 10.0)
        self.assertTrue(self.m.quiet_wait(10.1))
        self.m.evento("wait_sentence", 33.0)  # down before her voice
        self.assertFalse(self.m.quiet_wait(33.01))
        self.assertTrue(self.m.quiet_wait(36.0))  # the sentence never came
        self.m.evento("cerebro_pendente", 60.0, 0)  # the answer is about 1 s away
        self.assertFalse(self.m.quiet_wait(60.1))
        self.m.evento("ela_comecou", 61.0)
        self.assertFalse(self.m.quiet_wait(61.1))

    def test_the_word_during_the_wait_ends_its_quiet_part(self):
        self.waiting()
        self.m.evento("wait_sentence", 8.0), self.m.evento("ela_comecou", 8.1), self.m.evento("ela_parou", 10.0)
        self.assertTrue(self.m.quiet_wait(11.0))
        self.m.evento("palavra", 12.0)
        self.assertFalse(self.m.quiet_wait(12.1))

    def test_the_answer_that_comes_with_the_sentence_still_has_its_limit(self):
        self.waiting()
        self.m.evento("wait_sentence", 8.0), self.m.evento("cerebro_pendente", 8.05, 0), self.m.evento("ela_comecou", 8.1)
        self.assertEqual(self.m.estado, "aguardando")
        self.m.evento("ela_parou", 10.0)
        self.assertEqual(registro(self.m.evento("tique", 8.2 + self.m.a.cerebro_fim_s))["como_fechou"], "cerebro_concluido")

    def test_the_word_during_the_sentence_opens_the_microphone_for_good(self):
        self.waiting()
        self.m.evento("wait_sentence", 8.0), self.m.evento("ela_comecou", 8.1)
        self.assertIn(("microfone", True), self.m.evento("palavra", 8.5))
        self.assertEqual(self.m.evento("ela_parou", 10.0), [])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_a_notice_with_no_sentence_does_not_swallow_the_answer(self):
        self.waiting()
        self.m.evento("wait_sentence", 8.0), self.m.evento("cerebro_pendente", 9.0, 0)
        self.m.evento("ela_comecou", 10.5)
        self.assertFalse(self.m._wait_speaking)
        self.m.evento("ela_parou", 12.0), self.m.evento("tique", 14.0)
        self.assertIsNotNone(self.m._prazo)

    def test_her_own_words_before_the_request_with_music_do_not_close(self):
        """The model says "let me see" by itself while the brain works: the answer must still have a conversation."""
        m = Maestro(Ajustes(only_wake_word_interrupts=False))
        m.evento("palavra", 0.0), m.evento("conectou", 1.0), m.evento("fala_comecou", 1.2), m.evento("fala_parou", 3.0)
        m.evento("cerebro_pendente", 3.5, 1), m.evento("ela_comecou", 4.0), m.evento("musica", 4.1, True)
        self.assertNotIn("desconectar", [a[0] for a in m.evento("ela_parou", 5.0)])
        self.assertEqual(m.estado, "aguardando")

    def test_corte_com_cerebro_pendente_aguarda(self):
        self.abrir_e_conectar()
        self.m.evento("cerebro_pendente", 1.5, 1)
        self.m.evento("botao", 2.0); self.m.evento("ela_comecou", 3.0)
        self.assertEqual(tipos(self.m.evento("ela_parou", 4.0)), ["luz:cerebro"])
        self.assertEqual(self.m.estado, "aguardando")


class TestCerebro(Base):
    def aguardando(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.0)
        self.m.evento("cerebro_pendente", 2.5, 1)
        self.m.evento("ela_comecou", 3.0); self.m.evento("ela_parou", 4.0)
        self.m.evento("tique", 12.0)
        assert self.m.estado == "aguardando"

    def test_entrega_reabre_com_som_de_inicio(self):
        self.aguardando()
        self.assertEqual(tipos(self.m.evento("cerebro_entregando", 40.0)),
                         ["som:inicio", "luz:falando", "microfone:False"])  # v0.3.7: o recado sai com o mic fechado
        self.m.evento("ela_comecou", 40.5)
        self.m.evento("cerebro_pendente", 40.6, 0)
        self.m.evento("ela_parou", 45.0)
        self.assertIn(("microfone", True), self.m.evento("tique", 46.6))  # v0.3.7: fim do recado (pausa de 1,5 s)
        self.assertEqual(tipos(self.m.evento("tique", 53.0)), ["som:fim", "luz:parada", "desconectar"])

    def test_palavra_aguardando_reabre_na_mesma_conversa(self):
        self.aguardando()
        self.assertEqual(tipos(self.m.evento("palavra", 20.0)), ["som:inicio", "luz:ouvindo", "microfone:True"])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_pendentes_zerados_aguardando_espera_fala_e_fecha_sem_som(self):
        # 06/10: o cérebro avisa "0" logo que devolve; a fala dela vem ~1 s depois. Não fechar na hora.
        self.aguardando()
        self.assertEqual(self.m.evento("cerebro_pendente", 30.0, 0), [])
        self.assertEqual(self.m.evento("tique", 37.9), [])
        acoes = self.m.evento("tique", 38.0)
        self.assertEqual(tipos(acoes), ["luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "cerebro_concluido")

    def test_cerebro_fim_nao_usa_continuacao_s(self):
        # M10 (revisão 08/10): a tolerância para a fala COMEÇAR depois do cérebro devolver reaproveitava
        # continuacao_s (tolerância para a fala CONTINUAR no meio da conversa) — um prazo curto para o
        # outro caso faz a resposta sumir calada. Agora são campos independentes de Ajustes.
        m = Maestro(Ajustes(espera_inicial_s=4.0, continuacao_s=2.0, cerebro_fim_s=12.0))
        m.evento("palavra", 0.0); m.evento("conectou", 1.0)
        m.evento("fala_comecou", 1.2); m.evento("fala_parou", 2.0)
        m.evento("cerebro_pendente", 2.5, 1)
        m.evento("ela_comecou", 3.0); m.evento("ela_parou", 4.0)
        m.evento("tique", 12.0)
        self.assertEqual(m.estado, "aguardando")
        m.evento("cerebro_pendente", 30.0, 0)
        # continuacao_s (2 s) teria fechado em 32 s; cerebro_fim_s (12 s) só fecha em 42 s.
        self.assertEqual(m.evento("tique", 35.0), [])
        self.assertEqual(m.evento("tique", 41.9), [])
        acoes = m.evento("tique", 42.0)
        self.assertEqual(tipos(acoes), ["luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "cerebro_concluido")

    def test_ela_falar_aguardando_reabre_como_entrega(self):
        # 06/10: resposta do cérebro dentro da janela de 8 s chega sem "cerebro_entregando".
        self.aguardando()
        self.m.evento("cerebro_pendente", 30.0, 0)
        self.assertEqual(tipos(self.m.evento("ela_comecou", 31.0)), ["som:inicio", "luz:falando", "microfone:False"])  # v0.3.7: recado com mic fechado
        self.assertEqual(self.m.estado, "ouvindo")
        self.m.evento("ela_parou", 35.0)
        self.assertIn(("microfone", True), self.m.evento("tique", 36.6))  # v0.3.7: fim do recado (pausa de 1,5 s)
        self.assertEqual(self.m.evento("tique", 42.9), [])  # Ajustes() padrão: continuação de 8 s
        self.assertEqual(tipos(self.m.evento("tique", 43.0)), ["som:fim", "luz:parada", "desconectar"])

    def test_cerebro_comeca_dentro_da_continuacao(self):
        # 06/10 (caso real): "Deixa eu ver" + cérebro; a continuação de 5–8 s não pode fechar a conversa.
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.0)
        self.m.evento("ela_comecou", 2.5); self.m.evento("cerebro_pendente", 2.6, 1); self.m.evento("ela_parou", 3.0)
        self.assertEqual(tipos(self.m.evento("tique", 11.0)), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(self.m.estado, "aguardando")


class TestNuncaFechaComCerebro(Base):
    """06/10 (caso real 12:12): a palavra reabriu o microfone durante a espera, 4 s sem fala fecharam a
    conversa e a resposta do cérebro chegou 2 s depois, perdida. Com cérebro pendente, prazos voltam a aguardar."""

    def aguardando(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.0)
        self.m.evento("cerebro_pendente", 2.5, 1)
        self.m.evento("ela_comecou", 3.0); self.m.evento("ela_parou", 4.0)
        self.m.evento("tique", 12.0)
        assert self.m.estado == "aguardando"

    def test_espera_inicial_com_cerebro_volta_a_aguardar(self):
        self.aguardando()
        self.m.evento("palavra", 20.0)
        acoes = self.m.evento("tique", 24.0)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(self.m.estado, "aguardando")

    def test_resposta_sem_fala_com_cerebro_volta_a_aguardar(self):
        self.aguardando()
        self.m.evento("palavra", 20.0); self.m.evento("fala_comecou", 21.0); self.m.evento("fala_parou", 22.0)
        self.assertEqual(tipos(self.m.evento("tique", 42.0)), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(self.m.estado, "aguardando")



class TestCerebroDevolveComConversaAberta(unittest.TestCase):
    """19/10 (caso real 10:46): o cérebro devolveu 45 ms antes de vencer a continuação de 5 s, ainda em "ouvindo";
    sem nada pendente o prazo fechou a conversa por "silencio" e a resposta nunca foi falada. A resposta devolvida e
    ainda não falada conta como pendente até ela começar a falar (teto cerebro_fim_s). O microfone fecha no mesmo
    instante em que fecharia antes: a conversa só espera a fala dela, como nos casos que já iam para "aguardando"."""

    def setUp(self):
        self.m = Maestro(Ajustes(espera_inicial_s=4.0, continuacao_s=5.0, cerebro_fim_s=8.0))
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 1.0)
        self.m.evento("fala_comecou", 36.7); self.m.evento("fala_parou", 38.7)
        self.m.evento("ela_comecou", 39.5); self.m.evento("cerebro_pendente", 39.7, 1)
        self.m.evento("ela_parou", 40.68)  # continuação vence em 45.68
        self.m.evento("cerebro_pendente", 45.635, 0)

    def test_prazo_vencido_logo_apos_o_cerebro_vai_aguardar_e_fecha_o_microfone(self):
        acoes = self.m.evento("tique", 45.7)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(self.m.estado, "aguardando")

    def test_fala_dela_reabre_a_conversa(self):
        self.m.evento("tique", 45.7)
        self.assertEqual(tipos(self.m.evento("ela_comecou", 46.5)), ["som:inicio", "luz:falando", "microfone:False"])  # v0.3.7: recado com mic fechado

    def test_sem_fala_fecha_calado_em_cerebro_fim_s_a_partir_da_resposta(self):
        self.m.evento("tique", 45.7)
        self.assertEqual(self.m.evento("tique", 53.6), [])
        acoes = self.m.evento("tique", 53.7)
        self.assertEqual(tipos(acoes), ["luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "cerebro_concluido")


class TestRespostaFaladaNaoSegura(unittest.TestCase):
    """Depois que ela começa a falar a resposta, a conversa volta às regras normais: o microfone não fica aberto
    nem a conversa espera mais do que antes."""

    def test_continuacao_normal_depois_da_fala_da_resposta(self):
        m = Maestro(Ajustes(espera_inicial_s=4.0, continuacao_s=5.0, cerebro_fim_s=8.0))
        m.evento("palavra", 0.0); m.evento("conectou", 1.0)
        m.evento("fala_comecou", 1.2); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 2.5); m.evento("cerebro_pendente", 2.6, 1); m.evento("ela_parou", 3.0)
        m.evento("cerebro_pendente", 5.0, 0)
        m.evento("ela_comecou", 5.8); m.evento("ela_parou", 9.0)
        self.assertEqual(m.evento("tique", 13.9), [])
        acoes = m.evento("tique", 14.0)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "silencio")


class TestFalhas(Base):
    def test_falha_ao_conectar_toca_erro(self):
        self.m.evento("palavra", 0.0)
        acoes = self.m.evento("falha_conexao", 1.0)
        self.assertEqual(tipos(acoes), ["som:erro", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "falha")

    def test_caiu_e_reabre(self):
        self.abrir_e_conectar()
        self.assertEqual(tipos(self.m.evento("caiu", 3.0)), ["som:erro", "luz:parada", "desconectar"])
        self.assertEqual(self.m.estado, "parada")
        self.assertEqual(tipos(self.m.evento("palavra", 5.0)), ["som:inicio", "luz:ouvindo", "conectar"])

    def test_caiu_parado_nao_faz_nada(self):
        self.assertEqual(self.m.evento("caiu", 1.0), [])


class TestMudo(Base):
    def test_palavra_ignorada_e_botao_com_som_de_erro_com_mudo(self):
        self.m.evento("mudo", 0.0, True)
        self.assertEqual(self.m.evento("palavra", 1.0), [])
        self.assertEqual(self.m.evento("botao", 2.0), [("som", "erro")])  # 14/12: o botão com mudo avisa

    def test_botao_sem_saber_o_mudo_continua_calado(self):
        m = Maestro(Ajustes(), mudo_inicial=None)  # partida: o mudo ainda é desconhecido, nada se escreve
        self.assertEqual(m.evento("botao", 1.0), [])

    def test_soltar_mudo_restaura_luz(self):
        self.m.evento("mudo", 0.0, True)
        self.assertEqual(tipos(self.m.evento("mudo", 5.0, False)), ["luz:parada"])


class TestRegistro(Base):
    def test_registro_tem_campos_da_spec(self):
        self.m.evento("botao", 10.0); self.m.evento("conectou", 11.0)
        r = registro(self.m.evento("tique", 14.0))
        self.assertEqual(r["como_abriu"], "botao")
        self.assertEqual(r["duracao_s"], 4.0)
        self.assertIn("inicio", r)
        self.assertEqual(self.m.publico()["ultima_abertura"], r)


class TestEncerrar(Base):
    """07/10: "parar" (ou ela percebe que a conversa não é com ela) fecha NA HORA, sem continuação."""
    def test_ouvindo_fecha_na_hora_com_som_de_fim(self):
        self.abrir_e_conectar()
        self.m.evento("ela_comecou", 2.0)
        acoes = self.m.evento("encerrar", 2.5)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "encerrar")
        self.assertEqual(self.m.estado, "parada")

    def test_descarta_cerebro_pendente(self):
        self.abrir_e_conectar()
        self.m.evento("cerebro_pendente", 2.0, 1)
        self.m.evento("ela_parou", 3.0)
        self.m.evento("tique", 12.0)  # continuação (8 s) vence com cérebro pendente: aguardando
        self.assertEqual(self.m.estado, "aguardando")
        self.assertEqual(tipos(self.m.evento("encerrar", 13.0)), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(self.m.pendentes, 0)

    def test_cortada_nao_repete_som(self):
        self.abrir_e_conectar()
        self.m.evento("botao", 2.0)
        self.assertEqual(tipos(self.m.evento("encerrar", 2.5)), ["luz:parada", "desconectar"])

    def test_parada_ignora(self):
        self.assertEqual(self.m.evento("encerrar", 1.0), [])
        self.assertEqual(self.m.evento("encerrar", 1.0, "takeover"), [])

    def test_takeover_closes_silently_even_with_someone_speaking(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 2.0)
        self.m.evento("cerebro_pendente", 2.2, 1)
        actions = self.m.evento("encerrar", 2.5, "takeover")
        self.assertEqual(tipos(actions), ["luz:parada", "desconectar"])
        self.assertFalse([a for a in actions if a[0] == "som"])
        self.assertEqual(registro(actions)["como_fechou"], "takeover")
        self.assertEqual(self.m.estado, "parada")

    def test_takeover_while_connecting_closes_silently(self):
        self.m.evento("palavra", 0.0)
        actions = self.m.evento("encerrar", 0.4, "takeover")
        self.assertFalse([a for a in actions if a[0] == "som"])
        self.assertIn(("desconectar", None), actions)
        self.assertEqual(self.m.estado, "parada")


class TestNaoPerturbe(Base):
    def test_luz_de_repouso_muda(self):
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 0.0, True)), ["som:nao_perturbe_ligou", "luz:nao_perturbe"])
        self.abrir_e_conectar(1.0)
        self.assertEqual(tipos(self.m.evento("tique", 5.0)), ["som:fim", "luz:nao_perturbe", "desconectar"])

    def test_palavra_funciona_normalmente(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.assertEqual(tipos(self.m.evento("palavra", 1.0)), ["som:inicio", "luz:ouvindo", "conectar"])

    def test_entrega_espontanea_e_calada(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.abrir_e_conectar(1.0)
        self.m.evento("fala_comecou", 1.5); self.m.evento("fala_parou", 2.0)
        self.m.evento("cerebro_pendente", 2.5, 1)
        self.m.evento("ela_comecou", 3.0); self.m.evento("ela_parou", 4.0)
        self.m.evento("tique", 12.0)
        acoes = self.m.evento("cerebro_entregando", 30.0)
        self.assertEqual(tipos(acoes), ["luz:nao_perturbe", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "nao_perturbe")

    def test_desligar_volta_ao_branco(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 1.0, False)), ["som:nao_perturbe_desligou", "luz:parada"])

    def test_ligar_no_meio_da_conversa_nao_troca_a_luz_de_ouvindo(self):
        self.abrir_e_conectar()
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 2.0, True)), ["som:nao_perturbe_ligou", "luz:ouvindo"])

    def test_soltar_mudo_volta_a_luz_do_nao_perturbe(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.m.evento("mudo", 1.0, True)
        self.assertEqual(tipos(self.m.evento("mudo", 2.0, False)), ["luz:nao_perturbe"])

    def test_encerrar_volta_a_luz_do_nao_perturbe(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.abrir_e_conectar(1.0)
        self.assertEqual(tipos(self.m.evento("encerrar", 2.0)), ["som:fim", "luz:nao_perturbe", "desconectar"])

    def test_sobrevive_ao_fim_da_conversa(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.abrir_e_conectar(1.0)
        self.m.evento("tique", 5.0)
        self.assertTrue(self.m.publico()["nao_perturbe"])

    # ---- spec 2026-10-20: som de confirmação quando o não perturbe MUDA de fato
    def test_pedido_sem_mudanca_nao_toca_som(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 1.0, True)), ["luz:nao_perturbe"])

    # 20/10 (Alex, depois do teste ao vivo): na conversa o som toca NA HORA do pedido e o fim daquela conversa some
    def test_mudanca_na_conversa_toca_na_hora_e_tira_o_fim(self):
        self.abrir_e_conectar()
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 2.0, True)), ["som:nao_perturbe_ligou", "luz:ouvindo"])
        self.assertEqual(tipos(self.m.evento("encerrar", 2.1)), ["luz:nao_perturbe", "desconectar"])

    def test_desligar_na_conversa_toca_na_hora_e_tira_o_fim(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.abrir_e_conectar(1.0)
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 3.0, False))[0], "som:nao_perturbe_desligou")
        self.assertNotIn("som:fim", tipos(self.m.evento("encerrar", 3.5)))

    def test_sem_mudanca_na_conversa_mantem_o_fim(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.abrir_e_conectar(1.0)
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 3.0, True)), ["luz:ouvindo"])
        self.assertEqual(tipos(self.m.evento("encerrar", 3.5)), ["som:fim", "luz:nao_perturbe", "desconectar"])

    def test_duas_mudancas_tocam_as_duas_na_hora(self):
        self.abrir_e_conectar()
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 2.0, True))[0], "som:nao_perturbe_ligou")
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 2.2, False))[0], "som:nao_perturbe_desligou")
        self.assertNotIn("som:fim", tipos(self.m.evento("encerrar", 2.5)))

    def test_corte_depois_da_mudanca_nao_toca_fim(self):
        self.abrir_e_conectar()
        self.m.evento("nao_perturbe", 1.5, True)
        self.assertNotIn("som:fim", tipos(self.m.evento("botao", 2.0)))  # cortada
        self.assertEqual(tipos(self.m.evento("encerrar", 2.5)), ["luz:nao_perturbe", "desconectar"])

    def test_aguardar_cerebro_depois_da_mudanca_nao_toca_fim(self):
        self.abrir_e_conectar()
        self.m.evento("cerebro_pendente", 1.2, 1)
        self.m.evento("nao_perturbe", 1.5, True)
        self.assertNotIn("som:fim", tipos(self.m.evento("encerrar", 2.0, "agradecimento")))
        self.assertEqual(self.m.estado, "aguardando")

    def test_proxima_conversa_volta_a_ter_fim(self):
        self.test_mudanca_na_conversa_toca_na_hora_e_tira_o_fim()
        self.abrir_e_conectar(10.0)
        self.assertEqual(tipos(self.m.evento("encerrar", 12.0)), ["som:fim", "luz:nao_perturbe", "desconectar"])

    def test_sussurro_nao_filtra_o_som_do_nao_perturbe(self):
        self.m.evento("palavra", 0.0, {"whisper": True})
        self.m.evento("conectou", 1.0)
        self.assertIn("som:nao_perturbe_ligou", tipos(self.m.evento("nao_perturbe", 2.0, True)))
        self.assertNotIn("som:fim", tipos(self.m.evento("encerrar", 2.5)))

    def test_estado_inicial_nao_toca_som(self):
        self.assertEqual(tipos(self.m.evento("nao_perturbe_inicial", 0.0, True)), ["luz:nao_perturbe"])
        self.assertIs(self.m.nao_perturbe, True)
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 1.0, True)), ["luz:nao_perturbe"])

    def test_mudanca_com_alarme_toca_quando_o_alarme_acaba(self):
        self.m.evento("timer_venceu", 0.0, {"id": "t1", "nome": "x"})
        self.assertEqual(tipos(self.m.evento("nao_perturbe", 1.0, True)), ["luz:alarme"])
        t = tipos(self.m.evento("botao", 2.0))
        self.assertEqual(t[0], "som:nao_perturbe_ligou")


class TestMudoDesconhecidoNaPartida(unittest.TestCase):
    """Revisão final C1 (08/10): escrever 0x41/0x10 com o mudo físico ligado RELIGA o microfone (medido).
    Na partida o mudo é desconhecido até a captura decidir: nenhuma palavra nem botão até lá. As luzes saem do maestro
    e o anel as retém (test_satelite_ligacao.TestAnelComMudo)."""
    def setUp(self):
        self.m = Maestro(Ajustes(), mudo_inicial=None)

    def test_does_not_open_while_mute_is_unknown(self):
        self.assertEqual(tipos(self.m.evento("nao_perturbe_inicial", 0.0, True)), ["luz:nao_perturbe"])  # o que o arranque manda desde 20/10
        self.assertEqual(self.m.evento("botao", 0.2), [])
        self.assertEqual(self.m.evento("palavra", 0.3), [])
        self.assertEqual(tipos(self.m.evento("mudo", 0.5, False)), ["luz:nao_perturbe"])

    def test_start_with_mute_on_does_not_open(self):
        self.m.evento("nao_perturbe", 0.0, True)
        self.assertEqual(self.m.evento("mudo", 0.5, True), [])
        self.assertEqual(self.m.evento("botao", 1.0), [("som", "erro")])  # mute known to be on: the button says so (14/12)
        self.assertEqual(tipos(self.m.evento("mudo", 9.0, False)), ["luz:nao_perturbe"])


class TestEventosDeConexaoVelha(Base):
    """Revisão final I1 (08/10): eventos que chegam com o satélite parado não podem contaminar a próxima conversa."""
    def test_cerebro_pendente_parado_e_ignorado(self):
        self.m.evento("cerebro_pendente", 0.0, 1)
        self.abrir_e_conectar(1.0)
        self.assertEqual(tipos(self.m.evento("tique", 5.5)), ["som:fim", "luz:parada", "desconectar"])

    def test_ela_comecou_parado_e_ignorado(self):
        self.m.evento("ela_comecou", 0.0)
        self.abrir_e_conectar(1.0)
        self.m.evento("fala_comecou", 2.0); self.m.evento("fala_parou", 3.0)
        self.m.evento("tique", 30.0)
        self.assertEqual(self.m.estado, "parada")


class TestEsperaCurta(Base):
    """Spec 2026-10-15 D1–D4: depois da fala humana, 8 s para ela começar; se ela não falar, fecha como "calada"."""

    def falou(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.5)

    def test_sem_resposta_em_8s_fecha_calada(self):
        self.falou()
        self.assertEqual(self.m.evento("tique", 10.4), [])
        acoes = self.m.evento("tique", 10.5)
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "calada")

    def test_ferramenta_em_andamento_usa_o_teto_e_rearma_ao_terminar(self):
        self.falou()
        self.m.evento("ferramenta", 3.0, 1)
        self.assertEqual(self.m.evento("tique", 10.5), [])
        self.m.evento("ferramenta", 9.0, 0)
        self.assertEqual(self.m.evento("tique", 16.9), [])
        self.assertEqual(registro(self.m.evento("tique", 17.0))["como_fechou"], "calada")

    def test_ferramenta_que_nunca_termina_fecha_no_teto(self):
        self.falou()
        self.m.evento("ferramenta", 3.0, 1)
        self.assertEqual(self.m.evento("tique", 22.9), [])
        self.assertEqual(registro(self.m.evento("tique", 23.0))["como_fechou"], "sem_resposta")

    def test_ferramenta_antes_da_fala_parar_usa_o_teto(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("ferramenta", 2.0, 1); self.m.evento("fala_parou", 2.5)
        self.assertEqual(self.m.evento("tique", 22.4), [])
        self.assertEqual(registro(self.m.evento("tique", 22.5))["como_fechou"], "sem_resposta")

    def test_alguem_falando_quando_vence_nao_fecha(self):
        self.falou()
        self.m.evento("fala_comecou", 10.0)
        self.assertEqual(self.m.evento("tique", 10.5), [])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_cerebro_pendente_vai_aguardar(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("cerebro_pendente", 2.0, 1); self.m.evento("fala_parou", 2.5)
        self.assertEqual(tipos(self.m.evento("tique", 10.5)), ["som:fim", "luz:cerebro", "microfone:False"])

    def test_registra_quanto_ela_levou_para_falar(self):
        self.falou()
        acoes = self.m.evento("ela_comecou", 3.7)
        self.assertIn(("registrar_espera", {"espera_resposta": 1.2, "como_abriu": "palavra"}), acoes)

    def test_entrega_mantem_os_20s(self):
        self.m.mudo = False
        self.assertEqual(self.m.campainha("e1abcdef", 0.0)[0], "vou_abrir")
        self.m.evento("conectou", 0.5)
        self.m.evento("ela_comecou", 1.0); self.m.evento("ela_parou", 3.0)
        self.m.evento("tique", 4.6)  # v0.3.7: fim do recado (pausa de 1,5 s): o microfone abre
        self.m.evento("fala_comecou", 4.8); self.m.evento("fala_parou", 5.0)
        self.assertEqual(self.m.evento("tique", 24.9), [])
        self.assertEqual(registro(self.m.evento("tique", 25.0))["como_fechou"], "sem_resposta")

    def test_ferramenta_de_conexao_velha_e_ignorada(self):
        self.assertEqual(self.m.evento("ferramenta", 0.0, 3), [])
        self.assertEqual(self.m.ferramentas, 0)

    def test_encerrar_com_motivo_registra_o_motivo(self):
        self.abrir_e_conectar()
        acoes = self.m.evento("encerrar", 3.0, "agradecimento")
        self.assertEqual(tipos(acoes), ["som:fim", "luz:parada", "desconectar"])
        self.assertEqual(registro(acoes)["como_fechou"], "agradecimento")


class TestBotaoVermelho(Base):
    """Spec 2026-11-04: o vermelho corta tudo e fecha a conversa em qualquer estado aberto; o verde fica como hoje."""

    def aguardando(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.0)
        self.m.evento("cerebro_pendente", 2.5, 1)
        self.m.evento("ela_comecou", 3.0); self.m.evento("ela_parou", 4.0)
        self.m.evento("tique", 12.0)
        assert self.m.estado == "aguardando"

    def test_vermelho_ouvindo_cancela_e_fecha(self):
        self.abrir_e_conectar()
        acoes = self.m.evento("botao", 5.0, "vermelho")
        t = tipos(acoes)
        self.assertIn("cancelar_conversa", t)
        self.assertLess(t.index("cancelar_conversa"), t.index("desconectar"))
        self.assertIn("som:fim", t)
        self.assertEqual(self.m.estado, "parada")
        self.assertEqual(registro(acoes)["como_fechou"], "botao_vermelho")

    def test_vermelho_com_ela_falando_cancela(self):
        self.abrir_e_conectar()
        self.m.evento("ela_comecou", 3.0)
        acoes = self.m.evento("botao", 4.0, "vermelho")
        self.assertIn("cancelar_conversa", tipos(acoes))
        self.assertEqual(self.m.estado, "parada")

    def test_vermelho_aguardando_cerebro_cancela(self):
        self.aguardando()
        acoes = self.m.evento("botao", 13.0, "vermelho")
        self.assertIn("cancelar_conversa", tipos(acoes))
        self.assertEqual(self.m.estado, "parada")
        self.assertEqual(self.m.pendentes, 0)

    def test_vermelho_depois_do_corte_cancela(self):
        self.abrir_e_conectar()
        self.m.evento("botao", 3.0, "verde")
        self.assertEqual(self.m.estado, "cortada")
        acoes = self.m.evento("botao", 4.5, "vermelho")
        self.assertIn("cancelar_conversa", tipos(acoes))
        self.assertEqual(self.m.estado, "parada")

    def test_vermelho_parado_nao_abre(self):
        self.assertEqual(self.m.evento("botao", 0.0, "vermelho"), [])
        self.assertEqual(self.m.estado, "parada")

    def test_verde_parado_abre(self):
        self.assertEqual(tipos(self.m.evento("botao", 0.0, "verde")), ["som:inicio", "luz:ouvindo", "conectar"])

class TestTestePalavra(Base):
    """spec 2026-11-05: teste da palavra de ativação na instalação."""
    def setUp(self):
        super().setUp()
        self.m.mudo = False

    def ob(self, acoes):
        return [a[1] for a in acoes if a[0] == "onboarding"]

    def test_so_a_partir_de_parada(self):
        self.m.evento("palavra", 0.0)
        self.assertEqual(self.m.evento("teste_palavra", 1.0, 30), [])
        self.assertEqual(self.m.estado, "conectando")

    def test_entra_toca_say_wake_word(self):
        a = self.m.evento("teste_palavra", 0.0, 30)
        self.assertEqual(self.m.estado, "teste_palavra")
        self.assertIn(("frase", "say_wake_word"), a)

    def test_duas_palavras_dao_ok(self):
        self.m.evento("teste_palavra", 0.0, 30)
        a1 = self.m.evento("palavra", 2.0, {"wake_word": "friday"})
        self.assertEqual(a1, [("frase", "heard_it")])
        self.assertEqual(self.m.estado, "teste_palavra")  # nenhuma conversa abriu
        a2 = self.m.evento("palavra", 5.0)
        self.assertEqual(self.ob(a2), [{"resultado": "wake_word_ok"}])
        self.assertEqual(self.m.estado, "parada")
        self.assertNotIn("conectar", [x[0] for x in a1 + a2])

    def test_timeout_falha(self):
        self.m.evento("teste_palavra", 0.0, 30)
        self.m.evento("palavra", 2.0)
        self.assertEqual(self.m.evento("tique", 29.9), [])
        a = self.m.evento("tique", 30.0)
        self.assertEqual(self.ob(a), [{"resultado": "wake_word_failed", "motivo": "tempo_esgotado"}])
        self.assertEqual(self.m.estado, "parada")

    def test_15s_sem_palavra_avisa_mic_mudo_uma_vez(self):
        self.m.evento("teste_palavra", 0.0, 30)
        self.assertEqual(self.m.evento("tique", 14.9), [])
        self.assertEqual(self.m.evento("tique", 15.0), [("frase", "mic_muted")])
        self.assertEqual(self.m.evento("tique", 20.0), [])

    def test_aviso_nao_sai_depois_de_ouvir_uma(self):
        self.m.evento("teste_palavra", 0.0, 30)
        self.m.evento("palavra", 3.0)
        self.assertEqual(self.m.evento("tique", 16.0), [])

    def test_vermelho_cancela(self):
        self.m.evento("teste_palavra", 0.0, 30)
        a = self.m.evento("botao", 1.0, "vermelho")
        self.assertEqual(self.ob(a), [{"resultado": "wake_word_failed", "motivo": "botao_vermelho"}])
        self.assertEqual(self.m.estado, "parada")

    def test_verde_nao_cancela(self):
        self.m.evento("teste_palavra", 0.0, 30)
        self.assertEqual(self.m.evento("botao", 1.0, "verde"), [])
        self.assertEqual(self.m.estado, "teste_palavra")

    def test_mudo_cancela(self):
        self.m.evento("teste_palavra", 0.0, 30)
        a = self.m.evento("mudo", 1.0, True)
        self.assertEqual(self.ob(a), [{"resultado": "wake_word_failed", "motivo": "mudo"}])
        self.assertEqual(self.m.estado, "parada")

    def test_mudo_na_partida_falha_na_hora(self):
        self.m.mudo = True
        a = self.m.evento("teste_palavra", 0.0, 30)
        self.assertEqual(self.m.estado, "parada")
        self.assertIn(("frase", "mic_muted"), a)
        self.assertEqual(self.ob(a), [{"resultado": "wake_word_failed", "motivo": "mudo"}])

    def test_timer_cancela_o_teste(self):
        self.m.evento("teste_palavra", 0.0, 30)
        a = self.m.evento("timer_venceu", 1.0, {"id": "t1", "nome": "x"})
        self.assertEqual(self.ob(a), [{"resultado": "wake_word_failed", "motivo": "timer"}])
        self.assertEqual(self.m.estado, "alarme")


class TestApresentacao(Base):
    def setUp(self):
        super().setUp()
        self.m.mudo = False

    def test_abre_conversa_propria_sem_som_de_lembrete(self):
        a = self.m.evento("abrir_apresentacao", 0.0, {"areas": []})
        self.assertEqual(a, [("luz", "falando"), ("conectar", {"presentation": {"areas": []}}),
                             ("microfone", False)])  # 19/11: toda fala dela é recado
        self.assertEqual(self.m.estado, "conectando")

    def abrir(self):
        self.m.evento("abrir_apresentacao", 0.0, {"areas": []})
        self.m.evento("conectou", 0.5)

    def test_every_speech_of_hers_closes_the_mic(self):  # 19/11
        self.abrir()
        self.assertIn(("microfone", False), self.m.evento("ela_comecou", 1.0))
        self.m.evento("ela_parou", 3.0)
        self.assertIn(("microfone", True), self.m.evento("tique", 4.6))
        self.m.evento("fala_comecou", 5.0); self.m.evento("fala_parou", 6.0)  # a pessoa responde
        self.assertIn(("microfone", False), self.m.evento("ela_comecou", 7.0))  # a próxima pergunta: fecha de novo

    def test_room_speech_does_not_cut_the_presentation(self):
        self.abrir(); self.m.evento("ela_comecou", 1.0)
        a = self.m.evento("fala_comecou", 1.5) + self.m.evento("fala_parou", 2.0)
        self.assertNotIn(("parar_fala", None), a)

    def test_active_word_cuts_the_presentation(self):
        self.abrir(); self.m.evento("ela_comecou", 1.0)
        self.assertIn(("parar_fala", None), self.m.evento("palavra", 1.5, {"wake_word": "friday"}))

    def test_pause_inside_one_reply_keeps_the_mic_closed(self):  # Review Focus 4
        self.abrir(); self.m.evento("ela_comecou", 1.0); self.m.evento("ela_parou", 2.0)
        self.m.evento("ela_comecou", 2.5)
        self.assertNotIn(("microfone", True), self.m.evento("tique", 4.4))

    def test_word_while_she_waits_behaves_as_today(self):  # Review Focus 5
        self.abrir(); self.m.evento("ela_comecou", 1.0); self.m.evento("ela_parou", 2.0); self.m.evento("tique", 3.6)
        self.assertEqual(self.m.evento("palavra", 4.0, {"wake_word": "friday"}), [])

    def test_regated_speech_shows_speaking_light(self):  # 19/11 revisão I1
        self.abrir(); self.m.evento("ela_comecou", 1.0); self.m.evento("ela_parou", 2.0); self.m.evento("tique", 3.6)
        self.m.evento("fala_comecou", 4.0); self.m.evento("fala_parou", 5.0)
        self.assertIn(("luz", "falando"), self.m.evento("ela_comecou", 6.0))

    def test_tv_talking_through_her_speech_does_not_close_it(self):  # 19/11 revisão I2
        self.abrir()
        self.m.evento("fala_comecou", 0.6)  # TV falando sem parar
        self.m.evento("ela_comecou", 1.0); self.m.evento("ela_parou", 10.0)
        self.m.evento("ela_comecou", 10.5); self.m.evento("ela_parou", 20.0)
        acoes = self.m.evento("tique", 20.5)
        self.assertNotIn("desconectar", [a[0] for a in acoes])
        self.assertNotEqual(self.m.estado, "parada")

    def test_fora_de_parada_ou_mudo_nao_abre(self):
        self.m.evento("palavra", 0.0)
        self.assertEqual(self.m.evento("abrir_apresentacao", 1.0, {}), [])
        m2 = Maestro(Ajustes(), mudo_inicial=True)
        self.assertEqual(m2.evento("abrir_apresentacao", 0.0, {}), [])



if __name__ == "__main__":
    unittest.main()


class TestAgradecimentoComCerebroPendente(unittest.TestCase):
    """Revisão final (I1): "valeu" depois de "vou ver com o cérebro" não pode jogar fora a resposta pendente."""
    def test_agradecimento_com_pendente_aguarda_o_cerebro(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0); m.evento("conectou", 0.5)
        m.evento("fala_comecou", 1.0); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 3.0); m.evento("cerebro_pendente", 3.5, 1); m.evento("ela_parou", 5.0)
        acoes = m.evento("encerrar", 7.0, "agradecimento")
        self.assertNotIn(("desconectar", None), acoes)
        self.assertEqual(m.estado, "aguardando")

    def test_agradecimento_sem_pendente_fecha(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0); m.evento("conectou", 0.5)
        m.evento("fala_comecou", 1.0); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 3.0); m.evento("ela_parou", 5.0)
        self.assertIn(("desconectar", None), m.evento("encerrar", 7.0, "agradecimento"))


class TestFecharMicrofoneEsperandoResposta(unittest.TestCase):
    """04/11 (pedido do Alex, para testar): com `close_mic_awaiting_reply`, o microfone fecha quando a pessoa para de
    falar e só reabre quando ela começa a responder (como a Alexa). Desligado = comportamento de sempre."""

    def abrir(self, ligado):
        self.m = Maestro(Ajustes(close_mic_awaiting_reply=ligado))
        self.m.evento("palavra", 0.0)
        self.m.evento("conectou", 1.0)
        self.m.evento("fala_comecou", 1.5)

    def test_desligado_nao_mexe_no_microfone(self):
        self.abrir(False)
        self.assertEqual(tipos(self.m.evento("fala_parou", 3.0)), [])

    def test_ligado_fecha_ao_parar_de_falar_e_mostra_que_pensa(self):
        self.abrir(True)
        self.assertEqual(tipos(self.m.evento("fala_parou", 3.0)), ["cortar", "luz:cerebro"])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_reabre_quando_ela_comeca_a_falar(self):
        self.abrir(True)
        self.m.evento("fala_parou", 3.0)
        self.assertEqual(tipos(self.m.evento("ela_comecou", 4.0)), ["microfone:True", "luz:respondendo"])
        self.assertEqual(tipos(self.m.evento("ela_parou", 6.0)), ["luz:ouvindo"])  # continuação normal depois da fala dela

    def test_fala_com_o_microfone_fechado_nao_estica_a_espera(self):
        self.abrir(True)
        self.m.evento("fala_parou", 3.0)  # espera curta até 3 + 8 = 11
        self.m.evento("fala_comecou", 5.0)  # conversa da sala com o microfone fechado
        self.assertEqual(tipos(self.m.evento("fala_parou", 7.0)), [])
        acoes = self.m.evento("tique", 11.1)
        self.assertEqual(registro(acoes)["como_fechou"], "calada")

    def test_conversa_nova_comeca_com_o_microfone_normal(self):
        self.abrir(True)
        self.m.evento("fala_parou", 3.0)
        self.m.evento("tique", 11.1)  # fecha calada
        self.m.evento("palavra", 20.0)
        self.m.evento("conectou", 21.0)
        self.m.evento("fala_comecou", 21.5)
        self.assertEqual(tipos(self.m.evento("fala_parou", 23.0)), ["cortar", "luz:cerebro"])


class TestContinuacaoEstiloAlexa(unittest.TestCase):
    """04/11: sem continuação com música tocando nem depois de comando da casa; janela de continuação ajustável."""

    def abrir(self, **kw):
        self.m = Maestro(Ajustes(continuacao_s=5.0, **kw))
        self.m.evento("palavra", 0.0)
        self.m.evento("conectou", 1.0)
        self.m.evento("fala_comecou", 1.5)
        self.m.evento("fala_parou", 3.0)
        self.m.evento("ela_comecou", 4.0)

    def test_com_musica_fecha_quando_ela_termina(self):
        self.abrir()
        self.m.evento("musica", 4.2, True)
        acoes = self.m.evento("ela_parou", 6.0)
        self.assertEqual(registro(acoes)["como_fechou"], "musica")
        self.assertIn("som:fim", tipos(acoes))
        self.assertEqual(self.m.estado, "parada")

    def test_a_command_that_failed_with_music_keeps_the_conversation_open(self):
        for kw in ({}, {"only_wake_word_interrupts": True}):  # owner, 29/12
            self.abrir(**kw)
            self.m.evento("command_failed", 3.5, True)
            self.m.evento("musica", 4.2, True)
            acoes = self.m.evento("resposta_completa", 5.9) + self.m.evento("ela_parou", 6.0)
            self.assertNotIn(("desconectar", None), acoes)
            self.assertEqual(self.m.estado, "ouvindo")
            self.m.evento("fala_comecou", 6.5); self.m.evento("fala_parou", 7.5)
            self.m.evento("ela_comecou", 8.0); self.m.evento("musica", 8.1, True)
            acoes = self.m.evento("resposta_completa", 8.9) + self.m.evento("ela_parou", 9.0)
            self.assertEqual(registro(acoes)["como_fechou"], "musica")  # the next answer ends as before

    def test_a_command_that_worked_when_tried_again_closes_with_music(self):
        self.abrir()
        self.m.evento("command_failed", 3.5, True); self.m.evento("command_failed", 3.8, False)
        self.m.evento("musica", 4.2, True)
        self.assertEqual(registro(self.m.evento("ela_parou", 6.0))["como_fechou"], "musica")

    def _cut_with_music(self, cut, **kw):
        self.abrir(only_wake_word_interrupts=True, **kw)
        self.m.evento("musica", 4.2, True)
        cut()
        return self.m.evento("ela_parou", 5.2)  # the end of the speech that was cut

    def test_a_word_cut_with_music_keeps_the_conversation_open(self):
        acoes = self._cut_with_music(lambda: self.m.evento("palavra", 5.0))
        self.assertNotIn(("desconectar", None), acoes)
        self.assertEqual(self.m.estado, "ouvindo")
        self.m.evento("fala_comecou", 5.5); self.m.evento("fala_parou", 7.0)
        self.m.evento("ela_comecou", 8.0)
        self.assertEqual(registro(self.m.evento("ela_parou", 9.0) + self.m.evento("tique", 11.0))["como_fechou"],
                         "musica")  # the next answer ends as before

    def test_a_green_button_cut_with_music_keeps_the_conversation_open(self):
        def green():
            self.m.turn_proto = True
            self.m.evento("botao", 5.0, "verde")
        self.assertNotIn(("desconectar", None), self._cut_with_music(green))
        self.assertEqual(self.m.estado, "ouvindo")

    def test_a_cut_in_a_pause_starts_the_usual_wait(self):
        for green in (False, True):
            self.abrir(only_wake_word_interrupts=True)
            self.m.evento("ela_parou", 5.0)  # a pause inside her answer
            if green:
                self.m.turn_proto = True
                self.m.evento("botao", 5.5, "verde")
            else:
                self.m.evento("palavra", 5.5)
            self.assertNotIn(("desconectar", None), self.m.evento("tique", 10.4))
            self.assertEqual(registro(self.m.evento("tique", 10.6))["como_fechou"], "silencio", green)

    def test_a_request_that_runs_through_the_cut_in_a_pause_is_not_closed(self):
        """A delivery or an old connection (no turn protocol): "Friday, <long request>" in a pause of her speech."""
        self.abrir(only_wake_word_interrupts=True)
        self.m.evento("ela_parou", 5.0)
        self.m.evento("fala_comecou", 5.4)
        self.m.evento("palavra", 6.0)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 16.0))
        self.m.evento("fala_parou", 17.0)
        self.assertIsNotNone(self.m._prazo)

    def test_sem_musica_abre_a_janela(self):
        self.abrir()
        self.m.evento("musica", 4.2, False)
        self.assertEqual(self.m.evento("ela_parou", 6.0), [("luz", "ouvindo"), ("fim_da_resposta", None)])
        self.assertEqual(self.m.evento("tique", 10.9), [])
        self.assertEqual(registro(self.m.evento("tique", 11.1))["como_fechou"], "silencio")

    def test_musica_com_switch_desligado_mantem_a_janela(self):
        self.abrir(no_follow_up_while_music=False)
        self.m.evento("musica", 4.2, True)
        self.assertEqual(self.m.evento("ela_parou", 6.0), [("luz", "ouvindo"), ("fim_da_resposta", None)])

    def test_musica_nao_vaza_para_a_conversa_seguinte(self):
        self.abrir()
        self.m.evento("musica", 4.2, True)
        self.m.evento("ela_parou", 6.0)
        self.m.evento("palavra", 20.0)
        self.m.evento("conectou", 21.0)
        self.m.evento("fala_comecou", 21.5)
        self.m.evento("fala_parou", 23.0)
        self.m.evento("ela_comecou", 24.0)
        self.assertEqual(self.m.evento("ela_parou", 26.0), [("luz", "ouvindo"), ("fim_da_resposta", None)])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_comando_casa_fecha(self):
        self.abrir()
        self.m.evento("ela_parou", 6.0)
        acoes = self.m.evento("encerrar", 7.0, "comando_casa")
        self.assertEqual(registro(acoes)["como_fechou"], "comando_casa")

    def test_comando_casa_ignorado_com_alguem_falando(self):
        self.abrir()
        self.m.evento("ela_parou", 6.0)
        self.m.evento("fala_comecou", 6.5)
        self.assertEqual(self.m.evento("encerrar", 7.0, "comando_casa"), [])
        self.assertEqual(self.m.estado, "ouvindo")

    def test_comando_casa_ignorado_parado_e_com_switch_desligado(self):
        m = Maestro(Ajustes())
        self.assertEqual(m.evento("encerrar", 1.0, "comando_casa"), [])
        self.abrir(no_follow_up_after_home_commands=False)
        self.m.evento("ela_parou", 6.0)
        self.assertEqual(self.m.evento("encerrar", 7.0, "comando_casa"), [])

    def test_follow_up_window_zero_fecha_no_proximo_tique(self):
        self.m = Maestro(Ajustes(continuacao_s=0.0))
        self.m.evento("palavra", 0.0)
        self.m.evento("conectou", 1.0)
        self.m.evento("fala_comecou", 1.5)
        self.m.evento("fala_parou", 3.0)
        self.m.evento("ela_comecou", 4.0)
        self.assertEqual(self.m.evento("ela_parou", 6.0), [("luz", "ouvindo"), ("fim_da_resposta", None)])
        self.assertEqual(registro(self.m.evento("tique", 6.05))["como_fechou"], "silencio")


class TestFalaComCerebroPendente(unittest.TestCase):
    """10/11 (MK1, ditado do lembrete): com o cérebro pendente o prazo de 8 s fechava o microfone com a pessoa
    falando. `keep_listening_while_speaking` (padrão ligado) espera a próxima pausa; desligado = como antes."""
    def ditado(self, **kw):
        m = Maestro(Ajustes(**kw))
        m.evento("palavra", 0.0)
        m.evento("conectou", 1.0)
        m.evento("fala_comecou", 2.0)
        m.evento("fala_parou", 6.0)
        m.evento("cerebro_pendente", 6.5, 1)
        m.evento("fala_comecou", 6.6)  # o ditado continua depois de a Gemini chamar o cérebro
        m.evento("fala_parou", 8.0)
        m.evento("fala_comecou", 8.1)  # respira e continua
        return m

    def test_default_keeps_the_mic_open_while_someone_speaks(self):
        m = self.ditado()
        self.assertEqual(m.evento("tique", 16.1), [])
        self.assertEqual(m.estado, "ouvindo")

    def test_waits_the_next_pause_and_then_thinks(self):
        m = self.ditado()
        m.evento("tique", 16.1)
        m.evento("fala_parou", 20.0)
        self.assertEqual(m.evento("tique", 27.9), [])
        self.assertEqual(tipos(m.evento("tique", 28.1)), ["som:fim", "luz:cerebro", "microfone:False"])
        self.assertEqual(m.estado, "aguardando")

    def test_switch_off_is_the_old_behaviour(self):
        m = self.ditado(keep_listening_while_speaking=False)
        self.assertEqual(tipos(m.evento("tique", 16.1)), ["som:fim", "luz:cerebro", "microfone:False"])

    def test_answer_back_but_not_spoken_also_waits_for_the_pause(self):
        m = self.ditado()
        m.evento("cerebro_pendente", 9.0, 0)  # resposta devolvida, ela ainda não falou
        self.assertNotIn(("microfone", False), m.evento("tique", 16.1))
        self.assertEqual(m.estado, "ouvindo")


class TestRecadoSoAPalavraInterrompe(TestCerebro):
    """v0.3.7 (spec 2026-11-16-delivery-barge-in-wakeword): resposta pendente/entrega sai com o microfone fechado;
    conversa no cômodo não corta; uma palavra ativa corta e abre a escuta; ao fim do recado o microfone abre."""
    def recado(self):
        self.aguardando()
        self.m.evento("cerebro_entregando", 40.0)
        return self.m.evento("ela_comecou", 40.5)

    def test_delivery_closes_mic_while_she_speaks(self):
        self.assertNotIn(("microfone", True), self.recado())

    def test_delivery_light_says_speaking_until_the_mic_opens(self):  # M4
        self.aguardando()
        self.assertIn(("luz", "falando"), self.m.evento("cerebro_entregando", 40.0))
        self.m.evento("ela_comecou", 40.5)
        self.assertEqual(self.m._luz_do_estado(), "falando")
        self.m.evento("ela_parou", 45.0)
        self.assertIn(("luz", "ouvindo"), self.m.evento("tique", 46.6))
        self.assertEqual(self.m._luz_do_estado(), "ouvindo")

    def test_pi_delivery_light_says_speaking(self):  # M4
        self.m.mudo = False
        _, acoes = self.m.campainha("e1abcdef", 0.0)
        self.assertIn(("luz", "falando"), acoes)
        self.assertNotIn(("luz", "ouvindo"), acoes)

    def test_pi_delivery_mic_closed_from_connect(self):  # 19/11
        self.m.mudo = False
        _, acoes = self.m.campainha("e1abcdef", 0.0)
        i = [a[0] for a in acoes].index("conectar")
        self.assertEqual(acoes[i + 1], ("microfone", False))

    def test_delivery_without_her_speech_still_closes_by_deadline(self):  # 19/11, Review Focus 1
        self.m.mudo = False
        self.m.campainha("e1abcdef", 0.0)
        self.m.evento("conectou", 0.5)
        acoes = self.m.evento("tique", 0.5 + self.m.a.resposta_max_s + 0.1)
        self.assertIn("desconectar", [a[0] for a in acoes])

    def test_answer_arriving_in_the_window_also_closes_the_mic(self):
        self.aguardando()
        acoes = self.m.evento("ela_comecou", 20.0)  # resposta dentro da janela, sem cerebro_entregando
        self.assertIn(("microfone", False), acoes)
        self.assertNotIn(("microfone", True), acoes)

    def test_room_speech_does_not_interrupt_delivery(self):
        self.recado()
        acoes = self.m.evento("fala_comecou", 41.0) + self.m.evento("fala_parou", 42.0)
        self.assertNotIn(("parar_fala", None), acoes)
        self.assertNotIn(("microfone", True), acoes)

    def test_active_word_interrupts_delivery(self):
        self.recado()
        acoes = self.m.evento("palavra", 41.0, {"wake_word": "friday"})
        self.assertEqual(tipos(acoes), ["parar_fala", "microfone:True", "luz:ouvindo"])

    def test_extra_active_word_interrupts_delivery(self):
        self.recado()
        acoes = self.m.evento("palavra", 41.0, {"wake_word": "sexta_feira"})
        self.assertIn(("parar_fala", None), acoes)

    def test_mic_opens_when_delivery_speech_ends(self):
        self.recado()
        self.m.evento("ela_parou", 45.0)
        self.assertIn(("microfone", True), self.m.evento("tique", 46.6))

    def test_after_the_delivery_a_word_works_as_today(self):
        self.recado()
        self.m.evento("ela_parou", 45.0)
        self.m.evento("tique", 46.6)
        self.assertEqual(self.m.evento("palavra", 47.0, {"wake_word": "friday"}), [])  # conversa aberta: como antes

    def test_pi_delivery_closes_the_mic_too(self):
        self.m.mudo = False
        self.m.campainha("e1abcdef", 0.0)
        self.m.evento("conectou", 0.5)
        self.assertIn(("microfone", False), self.m.evento("ela_comecou", 1.0))
        self.assertIn(("parar_fala", None), self.m.evento("palavra", 1.5, {"wake_word": "friday"}))

    def test_conversation_opened_by_the_word_unchanged(self):
        self.m.mudo = False
        self.abrir_e_conectar(0.0)
        self.assertNotIn(("microfone", False), self.m.evento("ela_comecou", 2.0))


class TestRecadoComMicFechadoEsperandoResposta(unittest.TestCase):  # 19/11, revisão M1
    def test_room_speech_during_the_gate_leaves_a_deadline_after_the_answer(self):
        m = Maestro(Ajustes(close_mic_awaiting_reply=True))
        m.mudo = False
        m.campainha("e1", 0.0)  # 24/11: o recado é a entrega (o timer não abre mais conversa)
        m.evento("conectou", 2.5)
        m.evento("ela_comecou", 3.0); m.evento("ela_parou", 5.0)
        m.evento("fala_comecou", 5.2); m.evento("fala_parou", 5.5)  # sala, na pausa de 1,5 s do fim do recado
        m.evento("tique", 6.6)  # o recado acabou: o microfone abre
        m.evento("fala_comecou", 7.0); m.evento("fala_parou", 8.0)  # a resposta da pessoa
        self.assertIsNotNone(m._prazo)


class TestRecadoFecha(TestRecadoSoAPalavraInterrompe):
    def test_closing_clears_the_delivery(self):
        self.recado()
        self.m.evento("encerrar", 41.0)
        self.assertFalse(self.m._recado)


class TestRevisaoFinalV037(TestRecadoSoAPalavraInterrompe):
    def test_cut_clears_the_delivery_and_never_reopens_the_mic(self):  # I4
        self.recado()
        self.m.evento("botao", 41.0)  # verde: corta
        self.assertFalse(self.m._recado)
        self.assertNotIn(("microfone", True), self.m.evento("ela_parou", 42.0))

    def test_a_pause_inside_the_delivery_keeps_the_mic_closed(self):  # I5
        self.recado()
        self.assertNotIn(("microfone", True), self.m.evento("ela_parou", 42.0))
        self.m.evento("ela_comecou", 42.5)  # continuou depois da pausa
        self.assertNotIn(("microfone", True), self.m.evento("tique", 44.5))
        self.assertIn(("parar_fala", None), self.m.evento("palavra", 45.0, {"wake_word": "friday"}))

    def test_the_mic_opens_after_the_pause_grace(self):  # I5
        self.recado()
        self.m.evento("ela_parou", 42.0)
        self.assertEqual(self.m.evento("tique", 42.0 + 1.0), [])
        self.assertIn(("microfone", True), self.m.evento("tique", 42.0 + 1.6))
        self.assertFalse(self.m._recado)


class TestLuzComMudoPorSoftware(Base):  # I3
    def test_software_mute_lets_lights_through(self):
        self.m.mudo = True  # zeros na captura: o próprio mudo por software
        self.m.mudo_software = True
        self.assertIn(("luz", "nao_perturbe"), self.m.evento("nao_perturbe_inicial", 0.0, True))

    def test_button_mute_keeps_light_actions(self):  # the ring layer holds the writes (set_held), not the maestro
        self.m.mudo = True
        self.m.mudo_software = False
        self.assertIn("luz", [a[0] for a in self.m.evento("nao_perturbe_inicial", 0.0, True)])


class TestLuzRespondendo(Base):
    """Echo-like light while she speaks (18/11): the ring changes when her answer starts and goes back to listening
    when it ends; recado, cadastro and closing keep their own lights."""

    def test_her_speech_shows_responding_and_back_to_listening(self):
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.5)
        self.assertIn("luz:respondendo", tipos(self.m.evento("ela_comecou", 3.0)))
        self.assertEqual(self.m._luz_do_estado(), "respondendo")
        self.assertIn("luz:ouvindo", tipos(self.m.evento("ela_parou", 5.0)))
        self.assertEqual(self.m._luz_do_estado(), "ouvindo")

    def test_closed_mic_reopens_as_responding(self):
        self.m = Maestro(Ajustes(close_mic_awaiting_reply=True))
        self.abrir_e_conectar()
        self.m.evento("fala_comecou", 1.2); self.m.evento("fala_parou", 2.5)
        acoes = tipos(self.m.evento("ela_comecou", 3.0))
        self.assertIn("luz:respondendo", acoes)
        self.assertNotIn("luz:ouvindo", acoes)

    def test_cut_conversation_keeps_its_light(self):
        self.abrir_e_conectar()
        self.m.evento("botao", 2.0)
        self.assertNotIn("luz:respondendo", tipos(self.m.evento("ela_comecou", 3.0)))


FIM = ("fim_da_resposta", None)


class TestDesligadoRecadoComoHoje(TestCerebro):  # 21/11, final review: switch off = today's recado exactly
    def test_recado_sem_guardar_pausa_nem_atalho(self):
        self.aguardando()
        self.m.evento("cerebro_entregando", 40.0)
        self.m.evento("ela_comecou", 40.5)
        self.m.evento("resposta_completa", 44.0)
        acoes = self.m.evento("ela_parou", 45.0)
        self.assertEqual(acoes, [])
        self.assertNotIn(("microfone", True), self.m.evento("tique", 46.0))
        self.assertIn(("microfone", True), self.m.evento("tique", 46.6))


class TestSoAPalavraInterrompe(unittest.TestCase):
    """21/11: while she answers no audio goes to Gemini (the answer is a recado); only the wake word cuts her. The mic
    reopens at her stop when Gemini marked the turn complete, else after the 1.5 s pause; `fim_da_resposta` tells the
    program the answer ended (beam lock release)."""

    def setUp(self):
        self.m = Maestro(Ajustes(only_wake_word_interrupts=True))
        self.abrir()

    def abrir(self, m=None):
        m = m or self.m
        m.evento("palavra", 0.0); m.evento("conectou", 1.0)
        m.evento("fala_comecou", 2.0); m.evento("fala_parou", 3.0)

    def test_resposta_fecha_o_microfone(self):
        acoes = tipos(self.m.evento("ela_comecou", 4.0))
        self.assertIn("microfone:False", acoes)
        self.assertIn("luz:respondendo", acoes)
        self.assertNotIn("luz:falando", acoes)

    def test_fala_da_sala_durante_a_resposta_nao_conta(self):
        self.m.evento("ela_comecou", 4.0)
        self.assertEqual(self.m.evento("fala_comecou", 5.0), [])

    def test_completa_reabre_na_hora(self):
        self.m.evento("ela_comecou", 4.0)
        self.assertEqual(self.m.evento("resposta_completa", 5.0), [])
        acoes = self.m.evento("ela_parou", 6.0)
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn("luz:ouvindo", tipos(acoes))
        self.assertIn(FIM, acoes)
        self.assertEqual(self.m.estado, "ouvindo")

    def test_completa_antes_de_ela_comecar(self):
        self.m.evento("resposta_completa", 4.0)
        self.m.evento("ela_comecou", 4.1)  # the flag survives her start
        acoes = self.m.evento("ela_parou", 6.0)
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn(FIM, acoes)

    def test_sem_completa_espera_a_pausa(self):
        self.m.evento("ela_comecou", 4.0)
        self.assertEqual(tipos(self.m.evento("ela_parou", 6.0)), ["guardar_pausa:True"])
        self.assertNotIn("microfone:True", tipos(self.m.evento("tique", 7.0)))
        acoes = self.m.evento("tique", 7.6)
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn(FIM, acoes)

    def test_pausa_dentro_da_resposta(self):
        self.m.evento("ela_comecou", 4.0); self.m.evento("ela_parou", 6.0)
        acoes = tipos(self.m.evento("ela_comecou", 6.5))
        self.assertIn("guardar_pausa:False", acoes)
        self.assertNotIn("microfone:True", acoes)
        self.assertIn("luz:respondendo", acoes)  # still an answer, not a "falando" recado
        self.assertNotIn("microfone:True", tipos(self.m.evento("tique", 8.5)))

    def test_completa_durante_a_pausa_reabre(self):
        self.m.evento("ela_comecou", 4.0); self.m.evento("ela_parou", 6.0)
        acoes = self.m.evento("resposta_completa", 6.3)
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn(FIM, acoes)

    def test_palavra_corta_a_resposta(self):
        self.m.evento("ela_comecou", 4.0)
        acoes = self.m.evento("palavra", 5.0)
        self.assertIn("parar_fala", tipos(acoes))
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn(FIM, acoes)

    def test_palavra_corta_na_pausa(self):
        self.m.evento("ela_comecou", 4.0); self.m.evento("ela_parou", 6.0)
        acoes = self.m.evento("palavra", 6.5)
        self.assertIn("parar_fala", tipos(acoes))
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn(FIM, acoes)
        self.assertNotIn("microfone:True", tipos(self.m.evento("tique", 8.0)))  # the pause is over

    def test_desligado_como_hoje(self):
        m = Maestro(Ajustes())
        self.abrir(m)
        self.assertEqual(tipos(m.evento("ela_comecou", 4.0)), ["luz:respondendo"])
        acoes = m.evento("ela_parou", 6.0)
        self.assertIn("luz:ouvindo", tipos(acoes))
        self.assertIn(FIM, acoes)
        self.assertNotIn("guardar_pausa:True", tipos(acoes))

    def test_resposta_do_cerebro_com_completa(self):
        m = self.m = Maestro(Ajustes(only_wake_word_interrupts=True))  # the steps of TestCerebro.aguardando()
        m.evento("palavra", 0.0); m.evento("conectou", 1.0)
        m.evento("fala_comecou", 1.2); m.evento("fala_parou", 2.0)
        m.evento("cerebro_pendente", 2.5, 1)
        m.evento("ela_comecou", 3.0); m.evento("ela_parou", 4.0)
        m.evento("tique", 12.0)
        self.assertEqual(self.m.estado, "aguardando")
        self.m.evento("cerebro_entregando", 40.0)
        self.m.evento("ela_comecou", 40.5)
        self.m.evento("resposta_completa", 44.0)
        acoes = self.m.evento("ela_parou", 45.0)
        self.assertIn("microfone:True", tipos(acoes))
        self.assertIn("luz:ouvindo", tipos(acoes))
        self.assertIn(FIM, acoes)

    def test_completa_parada_ignorado(self):
        self.assertEqual(Maestro(Ajustes(only_wake_word_interrupts=True)).evento("resposta_completa", 0.0), [])

    def test_completa_velha_nao_reabre_no_meio(self):
        m = Maestro(Ajustes(only_wake_word_interrupts=True))
        m.evento("palavra", 0.0); m.evento("conectou", 1.0)
        m.evento("resposta_completa", 3.5)  # a turn she never answered (e.g. a dropped <no speech>)
        m.evento("fala_comecou", 8.0); m.evento("fala_parou", 9.0)
        m.evento("ela_comecou", 10.0)
        self.assertEqual(tipos(m.evento("ela_parou", 11.0)), ["guardar_pausa:True"])


class TestFalaEmAndamento(unittest.TestCase):
    """25/11 (MK1 18:03): the speech the detector already hears when the conversation opens, or that started while
    her answer held the mic closed, is still someone speaking: the short deadlines must not close over it. The
    continuous sound cutoff (speech_max_s) is the ceiling."""

    def setUp(self):
        self.m = Maestro(Ajustes(only_wake_word_interrupts=True, continuacao_s=5.0))

    def test_fala_que_comecou_antes_da_palavra_segura_a_espera_inicial(self):
        self.m.evento("fala_comecou", -0.5)  # "Friday, ..." in one breath: the segment starts with the word
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.6)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 4.5))
        self.assertEqual(self.m.estado, "ouvindo")

    def test_conversa_das_18h03(self):
        self.m.evento("fala_comecou", -0.5)
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.25)
        self.m.evento("ela_comecou", 2.6)  # a blip at a pause
        self.m.evento("ela_parou", 2.75)
        self.m.evento("resposta_completa", 2.8)  # mic reopens
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 7.9))  # was "silencio" here
        self.assertEqual(self.m.estado, "ouvindo")
        acoes = self.m.evento("fala_parou", 9.3)  # he finishes: the reply deadline starts as usual
        self.assertNotIn(("desconectar", None), acoes)

    def test_fala_iniciada_durante_a_resposta_conta_quando_o_microfone_reabre(self):
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.5)
        self.m.evento("fala_comecou", 1.0); self.m.evento("fala_parou", 2.0)
        self.m.evento("ela_comecou", 3.0)
        self.assertEqual(self.m.evento("fala_comecou", 3.5), [])  # 19/11 rule kept: nothing while she answers
        self.m.evento("resposta_completa", 4.0); self.m.evento("ela_parou", 4.1)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 9.5))
        self.assertEqual(self.m.estado, "ouvindo")

    def test_conversa_das_18h03_com_o_teto_desligado(self):
        """MK1 runs with speech_max_s 0 (10/11: a 15 s dictation was cut): the fix must not depend on the cutoff."""
        m = Maestro(Ajustes(only_wake_word_interrupts=True, continuacao_s=5.0, speech_max_s=0))
        m.evento("fala_comecou", -0.5)
        m.evento("palavra", 0.0); m.evento("conectou", 0.25)
        m.evento("ela_comecou", 2.6); m.evento("ela_parou", 2.75); m.evento("resposta_completa", 2.8)
        for t in (4.5, 7.9, 20.0, 60.0):  # he keeps dictating: nothing closes over him
            self.assertNotIn(("desconectar", None), m.evento("tique", t))
        m.evento("fala_parou", 61.0)
        m.evento("ela_comecou", 62.0)  # and she answers the whole request
        self.assertEqual(m.estado, "ouvindo")

    def test_teto_de_som_continuo_vale_para_a_fala_herdada(self):
        self.m.evento("fala_comecou", -30.0)  # noise running long before the word
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.5)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 14.9))  # counts from the opening
        acoes = self.m.evento("tique", 15.1)
        self.assertEqual(registro(acoes)["como_fechou"], "fala_longa")

    def test_sound_from_before_a_close_still_holds_the_next_opening(self):
        self.m.evento("fala_comecou", -30.0)  # a podcast with no pause
        self.m.evento("palavra", -20.0); self.m.evento("conectou", -19.5)
        self.assertEqual(registro(self.m.evento("tique", -4.0))["como_fechou"], "fala_longa")
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.5)
        self.assertNotIn(("desconectar", None), self.m.evento("tique", 4.5))  # was "sem_fala" over the request
        self.assertTrue(self.m.som_herdado)

    def test_sound_from_before_a_close_is_not_the_caller_for_the_direction_history(self):
        self.m.evento("fala_comecou", -30.0)
        self.m.evento("palavra", -20.0); self.m.evento("conectou", -19.5)
        self.m.evento("tique", -4.0)
        self.m.evento("palavra", 0.0); self.m.turnos_pi(True)
        self.assertEqual(_bot(self.m.evento("conectou", 0.5)), ["speech_started"])
        self.assertTrue(self.m.start_replays_ended_speech)
        self.m.evento("fala_parou", 2.0); self.m.evento("fala_comecou", 3.0)
        self.assertFalse(self.m.som_herdado)  # new speech is the caller again

    def test_fala_que_parou_antes_da_palavra_nao_e_herdada(self):
        self.m.evento("fala_comecou", -3.0); self.m.evento("fala_parou", -1.0)
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.5)
        self.assertEqual(registro(self.m.evento("tique", 4.0))["como_fechou"], "sem_fala")


class TestEncerrarComFalaNova(unittest.TestCase):
    """25/11 (MK1 18:12): she ended the conversation 20 ms after the person started a new sentence. Her own close
    (encerrar_conversa or a thank-you) waits while someone who started speaking after her answer is still speaking;
    TV or chatter that was already running when she stopped does not hold it."""

    def setUp(self):
        self.m = Maestro(Ajustes(only_wake_word_interrupts=True))
        self.m.evento("palavra", 0.0); self.m.evento("conectou", 0.5)
        self.m.evento("fala_comecou", 1.0); self.m.evento("fala_parou", 2.0)
        self.m.evento("ela_comecou", 3.0); self.m.evento("resposta_completa", 4.0)
        self.m.evento("ela_parou", 4.1)

    def test_fala_nova_segura_o_encerrar(self):
        self.m.evento("fala_comecou", 4.3)
        self.assertEqual(self.m.evento("encerrar", 4.32), [])
        self.assertEqual(self.m.estado, "ouvindo")
        self.m.evento("fala_parou", 6.0)
        acoes = self.m.evento("tique", 30.0)  # nothing else came: the usual deadlines still close it
        self.assertIn(("desconectar", None), acoes)
        self.assertEqual(registro(acoes)["encerrar_ignorado"], 1)

    def test_agradecimento_tambem_espera(self):
        self.m.evento("fala_comecou", 4.3)
        self.assertEqual(self.m.evento("encerrar", 4.4, "agradecimento"), [])

    def test_sem_fala_nova_fecha_na_hora(self):
        self.assertIn(("desconectar", None), self.m.evento("encerrar", 4.5))

    def test_fala_ja_terminada_nao_segura(self):
        self.m.evento("fala_comecou", 4.3); self.m.evento("fala_parou", 4.8)
        self.assertIn(("desconectar", None), self.m.evento("encerrar", 5.0))

    def test_som_que_ja_rolava_quando_ela_parou_nao_segura(self):
        m = Maestro(Ajustes(only_wake_word_interrupts=False))
        m.evento("palavra", 0.0); m.evento("conectou", 0.5)
        m.evento("fala_comecou", 1.0)  # TV, never stops
        m.evento("ela_comecou", 3.0); m.evento("ela_parou", 4.0)
        self.assertIn(("desconectar", None), m.evento("encerrar", 4.5))


def _bot(acoes):
    return [a[1] for a in acoes if a[0] == "avisar_bot"]


class TestPiTurns(unittest.TestCase):
    """Two-beam: with `turnos_pi(True)` the Pi's speech start/stop go to the bot, as in whispered conversations."""

    def novo(self, **kw):
        m = Maestro(Ajustes(**kw))
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("conectou", 0.5)
        return m

    def test_pi_turns_sends_speech_events(self):
        m = self.novo()
        self.assertEqual(_bot(m.evento("fala_comecou", 1.0)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 2.0)), ["speech_stopped"])

    def test_pi_turns_connect_with_speech_running_starts_turn(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", -0.5)
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started"])

    def test_pi_turns_lone_wake_word_ended_before_connect_sends_the_pair(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", -0.9)
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        self.assertEqual(m.evento("fala_parou", 0.3), [])  # nothing to the bot before the connection
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started", "speech_stopped"])

    def test_pi_turns_request_ended_before_connect_keeps_the_deadline(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", -0.5)
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("fala_parou", 1.8)
        deadline = m._prazo
        self.assertEqual(_bot(m.evento("conectou", 2.0)), ["speech_started", "speech_stopped"])
        self.assertEqual(deadline, ("resposta_curta", 1.8 + Ajustes().espera_resposta_s))
        self.assertEqual(m._prazo, deadline)

    def test_pi_turns_segment_ended_before_the_conversation_opened(self):  # claim delay
        m = Maestro(Ajustes())
        m.evento("fala_comecou", -2.0)
        m.evento("fala_parou", -0.1)
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started", "speech_stopped"])
        # the speech did end: the wait for her answer replaces the initial wait, as after any end of speech
        self.assertEqual(m._prazo, ("resposta_curta", 0.5 + Ajustes().espera_resposta_s))
        self.assertEqual(m.evento("tique", Ajustes().espera_inicial_s + 0.1), [])
        self.assertEqual(m.estado, "ouvindo")
        self.assertEqual(registro(m.evento("tique", 0.5 + Ajustes().espera_resposta_s))["como_fechou"], "calada")

    def test_pi_turns_still_speaking_at_connect_stops_when_the_speech_ends(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", -0.5)
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 2.0)), ["speech_stopped"])

    def test_pi_turns_speech_resumed_before_connect_sends_only_the_start(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("fala_comecou", 0.1); m.evento("fala_parou", 1.0); m.evento("fala_comecou", 1.2)
        self.assertEqual(_bot(m.evento("conectou", 1.5)), ["speech_started"])

    def test_pi_turns_second_connect_replays_nothing(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("conectou", 0.5)
        self.assertEqual(m.evento("conectou", 0.6), [])
        m.evento("fala_comecou", 1.0)
        self.assertEqual(m.evento("conectou", 1.1), [])

    def test_pi_turns_each_conversation_gets_its_own_signals(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("fala_comecou", 0.1)
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started"])
        m.evento("encerrar", 3.0)  # closes with the speech still running
        m.evento("fala_parou", 3.5)
        for t in (10.0, 20.0):
            m.evento("palavra", t)
            m.turnos_pi(True)
            self.assertEqual(_bot(m.evento("conectou", t + 0.5)), ["speech_started", "speech_stopped"])
            m.evento("encerrar", t + 3)

    def test_pi_turns_sound_running_across_a_close_gets_no_early_stop(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", 0.0)  # TV or music that does not pause
        m.evento("palavra", 1.0); m.turnos_pi(True); m.evento("conectou", 1.5)
        m.evento("encerrar", 5.0)
        m.evento("palavra", 6.0); m.turnos_pi(True)
        self.assertEqual(_bot(m.evento("conectou", 6.5)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 8.0)), ["speech_stopped"])

    def test_pi_turns_end_of_speech_heard_during_an_alarm_is_not_forgotten(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", 0.0)
        m.evento("timer_venceu", 0.2, {"id": "t1"})
        m.evento("fala_parou", 1.0)  # the alarm state ignores speech, but the sound did end
        m.evento("palavra", 2.0); m.turnos_pi(True)
        self.assertEqual(_bot(m.evento("conectou", 2.5)), ["speech_started", "speech_stopped"])
        # nobody is speaking any more: the armed wait closes the conversation and the alarm comes back
        deadline = 2.5 + Ajustes().espera_resposta_s
        self.assertEqual(m.evento("tique", deadline - 0.1), [])
        self.assertEqual(registro(m.evento("tique", deadline))["como_fechou"], "calada")
        self.assertEqual(m.estado, "alarme")

    def test_pi_turns_pair_after_an_alarm_is_not_stopped_twice(self):
        m = Maestro(Ajustes(only_wake_word_interrupts=True))
        m.evento("fala_comecou", 0.0)
        m.evento("timer_venceu", 0.2, {"id": "t1"})
        m.evento("fala_parou", 1.0)
        m.evento("palavra", 2.0); m.turnos_pi(True)
        m.evento("conectou", 2.5)
        self.assertEqual(_bot(m.evento("ela_comecou", 3.0)), [])

    def test_pi_turns_late_connect_of_a_discarded_connection_does_not_silence_the_next(self):
        for speaking, expected in ((False, ["speech_started", "speech_stopped"]), (True, ["speech_started"])):
            m = Maestro(Ajustes())
            m.evento("palavra", 0.0); m.turnos_pi(True)
            m.evento("botao", 0.5, "vermelho")
            self.assertEqual(m.evento("conectou", 0.6), [])  # the red button's connection completes late
            m.evento("palavra", 5.0); m.turnos_pi(True)
            if speaking:
                m.evento("fala_comecou", 5.1)
            self.assertEqual(_bot(m.evento("conectou", 5.5)), expected, speaking)

    def test_pi_turns_button_opening_unchanged(self):
        m = Maestro(Ajustes())
        m.evento("botao", 0.0)
        m.turnos_pi(True)
        self.assertEqual(m.evento("conectou", 0.5), [])

    def test_without_pi_turns_a_wake_word_connect_sends_nothing(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0)
        m.evento("fala_comecou", 0.1); m.evento("fala_parou", 1.0)
        self.assertEqual(m.evento("conectou", 1.5), [])

    def test_pi_turns_conversations_she_opens_send_nothing(self):
        delivery, presentation = Maestro(Ajustes()), Maestro(Ajustes())
        delivery.campainha("e1", 0.0)
        presentation.evento("mudo", 0.0, False)
        presentation.evento("abrir_apresentacao", 0.0, "x")
        for m in (delivery, presentation):
            self.assertEqual(m.estado, "conectando")
            m.turnos_pi(True)
            self.assertEqual(_bot(m.evento("conectou", 0.5)), [])

    def test_pi_turns_muted_or_cut_before_connect_sends_nothing(self):
        for event, value in (("mudo", True), ("botao", None)):
            m = Maestro(Ajustes())
            m.evento("palavra", 0.0)
            m.turnos_pi(True)
            m.evento(event, 0.2, value)
            self.assertEqual(_bot(m.evento("conectou", 0.5)), [], event)

    def test_pi_turns_start_already_sent_before_connect_is_not_repeated(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0)
        m.turnos_pi(True)
        m.evento("botao", 0.1)  # cut and reopened while still connecting: the conversation is already listening
        m.evento("palavra", 0.2)
        self.assertEqual(_bot(m.evento("fala_comecou", 0.3)), ["speech_started"])
        self.assertEqual(_bot(m.evento("conectou", 0.5)), [])
        self.assertEqual(_bot(m.evento("fala_parou", 1.5)), ["speech_stopped"])

    def test_pi_turns_off_by_default_no_events(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0); m.evento("conectou", 0.5)
        self.assertEqual(_bot(m.evento("fala_comecou", 1.0)), [])
        self.assertEqual(_bot(m.evento("fala_parou", 2.0)), [])

    def test_pi_turns_reset_when_the_conversation_ends(self):
        m = self.novo()
        m.evento("encerrar", 3.0)
        self.assertFalse(m.pi_turns)

    def test_pi_turns_repeat_during_her_pause_opens_turn(self):
        m = self.novo(only_wake_word_interrupts=True)
        m.evento("fala_comecou", 1.0); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 3.0)
        m.evento("ela_parou", 4.0)  # her 1.5 s pause
        self.assertEqual(m.evento("fala_comecou", 4.5), [])  # mic closed: nothing yet
        acoes = m.evento("tique", 5.6)  # the pause ends: the mic reopens over the speech begun in it
        self.assertIn(("microfone", True), acoes)
        self.assertEqual(_bot(acoes), ["speech_started"])

    def test_pi_turns_word_cuts_her_then_request_opens_turn(self):
        m = self.novo(only_wake_word_interrupts=True)
        m.evento("fala_comecou", 1.0); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 3.0)
        acoes = m.evento("palavra", 4.0)
        self.assertIn(("microfone", True), acoes)
        self.assertEqual(_bot(acoes), [])  # nobody speaking yet
        self.assertEqual(_bot(m.evento("fala_comecou", 4.5)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 6.0)), ["speech_stopped"])

    def test_pi_turns_word_and_request_in_one_breath_opens_turn(self):
        m = self.novo(only_wake_word_interrupts=True)
        m.evento("fala_comecou", 1.0); m.evento("fala_parou", 2.0)
        m.evento("ela_comecou", 3.0)
        m.evento("fala_comecou", 3.9)  # the word begins the segment; the detector hears speech
        self.assertEqual(_bot(m.evento("palavra", 4.0)), ["speech_started"])

    def test_pi_turns_close_mic_awaiting_reply_leaves_no_orphan_window(self):
        m = self.novo(close_mic_awaiting_reply=True)
        self.assertEqual(_bot(m.evento("fala_comecou", 1.0)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 2.0)), ["speech_stopped"])  # the mic is cut now
        self.assertEqual(_bot(m.evento("fala_comecou", 3.0)), [])  # a follow-up with the mic cut: no window
        self.assertEqual(_bot(m.evento("fala_parou", 4.0)), [])  # and no stop either

    def test_pi_turns_answer_starting_over_the_caller_closes_the_turn_and_reopens_it(self):
        m = self.novo(only_wake_word_interrupts=True)
        self.assertEqual(_bot(m.evento("fala_comecou", 1.0)), ["speech_started"])
        acoes = m.evento("ela_comecou", 1.5)  # her answer closes the mic while the caller is still talking
        self.assertEqual(_bot(acoes), ["speech_stopped"])
        self.assertLess(acoes.index(("avisar_bot", "speech_stopped")), acoes.index(("microfone", False)))
        self.assertEqual(_bot(m.evento("fala_parou", 2.0)), [])  # swallowed by the recado: no orphan stop
        self.assertEqual(_bot(m.evento("fala_comecou", 2.5)), [])  # she is still answering
        m.evento("resposta_completa", 3.0)
        acoes = m.evento("ela_parou", 3.2)  # the recado ends while the caller talks: the window reopens
        self.assertEqual(_bot(acoes), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 4.0)), ["speech_stopped"])

    def test_pi_turns_caller_resuming_across_a_recado_keeps_a_window(self):
        m = self.novo(only_wake_word_interrupts=True)
        m.evento("fala_comecou", 1.0)
        m.evento("ela_comecou", 1.5)  # stop sent by the maestro, caller still talking
        acoes = m.evento("palavra", 2.0)  # the word cuts her: the speech that is running starts a new window
        self.assertEqual(_bot(acoes), ["speech_started"])

    def test_whisper_speech_events_unchanged(self):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0, {"whisper": True})
        self.assertEqual(_bot(m.evento("conectou", 0.5)), ["speech_started"])
        self.assertEqual(_bot(m.evento("fala_parou", 1.0)), ["speech_stopped"])

    def test_caller_speech_never_hits_speech_max(self):
        m = self.novo(speech_max_s=15)
        m.evento("fala_comecou", 0.5)
        for t in range(1, 41):
            self.assertEqual(m.evento("fala_quem_chamou", float(t)), [])
            self.assertNotIn(("desconectar", None), m.evento("tique", float(t)))
        self.assertEqual(m.estado, "ouvindo")

    def test_unclear_speech_still_hits_speech_max(self):
        m = self.novo(speech_max_s=15)
        m.evento("fala_comecou", 0.5)
        self.assertEqual(registro(m.evento("tique", 15.6))["como_fechou"], "fala_longa")

    def test_caller_speech_event_without_speech_is_noop(self):
        m = self.novo()
        self.assertEqual(m.evento("fala_quem_chamou", 1.0), [])
        self.assertIsNone(m._fala_desde)


class TestBotaoVerdeProtocolo(unittest.TestCase):
    """Spec 2026-12-14 parte 4 (plano, tarefa 8): o verde deixa de fechar a conversa. Cada linha da tabela de botões."""

    def conversa(self, protocolo=True):
        m = Maestro(Ajustes(only_wake_word_interrupts=True))
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 1.0)
        if protocolo:
            m.evento("turn_protocol", 1.1, 1)
        return m

    def test_green_while_caller_talks_ends_turn_keeps_conversation(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        acoes = m.evento("botao", 3.0, "verde")
        self.assertEqual(acoes, [("avisar_bot", ("end_candidate_forced", None))])  # nothing closes or cuts on the Pi
        self.assertEqual(m.estado, "ouvindo")
        self.assertTrue(m._alguem_falando)  # the end is the server's decision, which returns as `fim_decidido`
        acoes = m.evento("fim_decidido", 3.1)
        self.assertNotIn("desconectar", tipos(acoes))
        self.assertEqual(m._prazo[0], "resposta_curta")
        self.assertEqual(m.estado, "ouvindo")
        m.evento("ela_comecou", 4.0)
        m.evento("resposta_completa", 5.5)
        m.evento("ela_parou", 6.0)  # only_wake_word_interrupts: the answer closed the mic, its end reopens it
        self.assertEqual(m.estado, "ouvindo")  # the follow-up window, as after any answer
        self.assertEqual(m._prazo, ("continuacao", 6.0 + m.a.continuacao_s))

    def test_green_in_quiet_window_reopens_mic_and_restarts_window(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("ela_comecou", 4.0)
        m.evento("resposta_completa", 5.5)
        m.evento("ela_parou", 6.0)
        self.assertEqual(m._prazo, ("continuacao", 6.0 + m.a.continuacao_s))
        acoes = m.evento("botao", 10.0, "verde")
        self.assertEqual(tipos(acoes), ["som:inicio", "microfone:True", "luz:ouvindo", "abertura_turno:green"])
        self.assertEqual(m._prazo, ("continuacao", 10.0 + m.a.continuacao_s))  # restarted from the press
        self.assertEqual(m.estado, "ouvindo")
        self.assertEqual(m.evento("tique", 17.9), [])  # the old deadline (14.0) no longer closes it
        self.assertEqual(m.estado, "ouvindo")

    def test_green_with_the_mic_closed_awaiting_the_reply_reopens_it(self):
        m = Maestro(Ajustes(only_wake_word_interrupts=True, close_mic_awaiting_reply=True))
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 1.0)
        m.evento("turn_protocol", 1.1, 1)
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)  # the mic closed waiting for her answer
        self.assertTrue(m._mic_fechado)
        m.evento("fala_comecou", 4.0)  # room noise with the mic closed: nobody is "caller talking" for the server
        acoes = m.evento("botao", 5.0, "verde")
        self.assertIn(("microfone", True), acoes)
        self.assertNotIn(("avisar_bot", ("end_candidate_forced", None)), acoes)
        self.assertFalse(m._mic_fechado)

    def test_green_while_she_speaks_interrupts_like_wake_word(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("ela_comecou", 4.0)
        self.assertTrue(m._recado)
        verde = m.evento("botao", 5.0, "verde")
        self.assertEqual(tipos(verde), ["parar_fala:green", "microfone:True", "luz:ouvindo"])
        self.assertFalse(m._recado)
        self.assertEqual(m.estado, "ouvindo")
        # the same as the word does, except for who opened the turn
        w = self.conversa()
        w.evento("fala_comecou", 2.0)
        w.evento("fim_decidido", 3.0)
        w.evento("ela_comecou", 4.0)
        palavra = w.evento("palavra", 5.0, {"wake_word": "friday"})
        self.assertEqual(tipos(palavra), ["parar_fala", "microfone:True", "luz:ouvindo"])

    def test_green_while_she_speaks_takes_the_speech_already_running(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("ela_comecou", 4.0)
        m.evento("fala_comecou", 4.5)  # the caller talks over her; during a recado it is room sound for the bot
        acoes = m.evento("botao", 5.0, "verde")
        self.assertIn(("avisar_bot", "speech_started"), acoes)
        self.assertTrue(m._alguem_falando)

    def test_button_while_muted_plays_error_sound(self):
        for cor in ("verde", "vermelho", None):
            m = Maestro(Ajustes(), mudo_inicial=True)
            self.assertEqual(m.evento("botao", 1.0, cor), [("som", "erro")], cor)
            self.assertEqual(m.estado, "parada")
        m = Maestro(Ajustes(only_wake_word_interrupts=True))  # muted and still finishing a cut conversation
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 1.0)
        m.evento("mudo", 2.0, True)
        self.assertEqual(m.estado, "cortada")
        self.assertEqual(m.evento("botao", 3.0, "verde"), [("som", "erro")])

    def test_green_without_protocol_keeps_old_cut(self):
        m = self.conversa(protocolo=False)
        m.evento("fala_comecou", 1.2)
        self.assertEqual(tipos(m.evento("botao", 2.0, "verde")), ["som:fim", "luz:parada", "cortar"])
        self.assertEqual(m.estado, "cortada")
        m.evento("ela_comecou", 4.0)
        acoes = m.evento("ela_parou", 6.0)
        self.assertEqual(tipos(acoes), ["luz:parada", "desconectar"])  # the conversation closes after her answer
        self.assertEqual(registro(acoes)["como_fechou"], "botao")
        m = self.conversa(protocolo=False)  # and with time to spare there is still no continuation
        m.evento("botao", 2.0)
        m.evento("ela_comecou", 3.0)
        self.assertEqual(m.evento("tique", 3.5), [])
        self.assertEqual(m.estado, "cortada")
        m = self.conversa(protocolo=False)
        self.assertNotIn("cancelar_conversa", tipos(m.evento("botao", 5.0, "verde")))

    def test_green_while_still_connecting_keeps_the_cut(self):
        m = Maestro(Ajustes(only_wake_word_interrupts=True))
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("turn_protocol", 0.3, 1)  # the answer landed before `conectou`
        self.assertEqual(m.estado, "conectando")
        self.assertEqual(tipos(m.evento("botao", 0.5, "verde")), ["som:fim", "luz:parada", "cortar"])

    def test_green_in_other_states_is_as_before(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("cerebro_pendente", 3.5, 1)
        m.evento("tique", 12.0)
        self.assertEqual(m.estado, "aguardando")  # waiting for the brain: the green reopens the mic (unchanged)
        self.assertEqual(tipos(m.evento("botao", 13.0, "verde")), ["som:inicio", "luz:ouvindo", "microfone:True"])
        m = Maestro(Ajustes())  # idle: opens
        self.assertEqual(tipos(m.evento("botao", 0.0, "verde")), ["som:inicio", "luz:ouvindo", "conectar"])

    def test_red_unchanged_in_every_state(self):
        def vermelho(m, t):
            acoes = m.evento("botao", t, "vermelho")
            return tipos(acoes), m.estado
        m = Maestro(Ajustes())  # idle: nothing
        self.assertEqual(vermelho(m, 0.0), ([], "parada"))
        m = self.conversa()  # listening, nobody talking
        self.assertEqual(vermelho(m, 2.0), (["cancelar_conversa", "som:fim", "luz:parada", "desconectar"], "parada"))
        m = self.conversa()  # caller talking
        m.evento("fala_comecou", 2.0)
        self.assertIn("cancelar_conversa", vermelho(m, 3.0)[0])
        self.assertEqual(m.estado, "parada")
        m = self.conversa()  # she is speaking
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("ela_comecou", 4.0)
        self.assertIn("cancelar_conversa", vermelho(m, 5.0)[0])
        self.assertEqual(m.estado, "parada")
        m = self.conversa()  # waiting for the brain
        m.evento("fala_comecou", 2.0)
        m.evento("fim_decidido", 3.0)
        m.evento("cerebro_pendente", 3.5, 1)
        m.evento("tique", 12.0)
        self.assertEqual(m.estado, "aguardando")
        self.assertIn("cancelar_conversa", vermelho(m, 13.0)[0])
        self.assertEqual(m.estado, "parada")
        m = self.conversa(protocolo=False)  # no protocol: as always
        self.assertIn("cancelar_conversa", vermelho(m, 2.0)[0])


class TestLembreteFechaDepoisDaFala(unittest.TestCase):
    """2026-12-18: a reminder delivery speaks with the mic closed and then closes the conversation, like a timer ring
    (which opens no conversation at all). Room noise after the reminder is never taken as a request. The wake word
    still opens a normal conversation. Only the `lembrete` type does this: `aviso` can ask a question."""

    def abrir(self, tipo="lembrete", ajustes=None, t=0.0):
        m = Maestro(ajustes or Ajustes())
        m.mudo = False
        r, acoes = m.campainha("e1abcdef", t, tipo=tipo)
        self.assertEqual(r, "vou_abrir")
        m.evento("conectou", t + 0.5)
        m.evento("ela_comecou", t + 1.0)
        return m

    def mic_aberto(self, acoes):
        return ("microfone", True) in acoes

    def fim_da_fala(self, m, parou=4.5):
        """She stops: the pause of 1.5 s runs out (a tick) and the recado ends."""
        return m.evento("ela_parou", parou) + m.evento("tique", parou + 1.6)

    def test_the_mic_never_reopens_when_the_reminder_ends(self):
        m = self.abrir()
        m.evento("resposta_completa", 4.0)
        acoes = self.fim_da_fala(m)
        self.assertFalse(self.mic_aberto(acoes))
        self.assertIn("desconectar", [a[0] for a in acoes])
        self.assertEqual(m.estado, "parada")
        self.assertEqual(next(a[1] for a in acoes if a[0] == "registrar")["como_fechou"], "lembrete")

    def test_the_conversation_closes_without_an_end_sound(self):
        m = self.abrir()
        m.evento("resposta_completa", 4.0)
        self.assertNotIn("som", [a[0] for a in self.fim_da_fala(m)])

    def test_the_pause_path_also_closes(self):  # no resposta_completa: cerebro_fim_s runs out (only_wake_word off)
        m = self.abrir()
        self.assertEqual(m.evento("ela_parou", 4.5), [])
        self.assertEqual(m.evento("tique", 12.4), [])
        acoes = m.evento("tique", 12.6)
        self.assertFalse(self.mic_aberto(acoes))
        self.assertIn("desconectar", [a[0] for a in acoes])

    def test_a_gap_in_the_reminder_does_not_drop_the_rest_of_it(self):
        for only in (False, True):
            m = self.abrir(ajustes=Ajustes(only_wake_word_interrupts=only))
            m.evento("ela_parou", 4.5)
            self.assertEqual(m.evento("tique", 7.0), [], only)  # 2.5 s of silence inside the speech
            m.evento("ela_comecou", 7.5)
            m.evento("ela_parou", 9.0)
            acoes = m.evento("resposta_completa", 9.1) + m.evento("tique", 17.1)
            self.assertEqual(registro(acoes)["como_fechou"], "lembrete", only)

    def test_the_pause_path_with_only_the_wake_word_interrupts(self):
        m = self.abrir(ajustes=Ajustes(only_wake_word_interrupts=True))
        m.evento("ela_parou", 4.5)
        acoes = m.evento("resposta_completa", 4.6)
        self.assertFalse(self.mic_aberto(acoes))
        self.assertIn("desconectar", [a[0] for a in acoes])

    def test_a_pause_inside_the_reminder_does_not_close(self):
        m = self.abrir()
        m.evento("ela_parou", 4.5)
        m.evento("ela_comecou", 5.0)  # she speaks again within the 1.5 s pause
        self.assertEqual(m.estado, "ouvindo")
        self.assertEqual(m.evento("tique", 6.6), [])

    def test_the_mic_stays_closed_all_through_the_delivery(self):
        m = self.abrir()
        for t, nome in ((2.0, "fala_comecou"), (3.0, "fala_parou")):  # room speech while she talks
            self.assertFalse(self.mic_aberto(m.evento(nome, t)))

    def test_the_wake_word_during_the_reminder_opens_a_normal_conversation(self):
        m = self.abrir()
        acoes = m.evento("palavra", 2.0, {"wake_word": "friday"})
        self.assertIn(("microfone", True), acoes)
        m.evento("ela_comecou", 8.0)  # her answer to the person
        m.evento("resposta_completa", 9.0)
        acoes = self.fim_da_fala(m, 9.5)
        self.assertNotIn("desconectar", [a[0] for a in acoes])  # as any answer: the follow-up window stays open
        self.assertEqual(m.estado, "ouvindo")

    def test_the_button_during_the_reminder_cuts_it_and_the_next_answer_is_normal(self):
        m = self.abrir()
        acoes = m.evento("botao", 2.0, "verde")
        self.assertIn(("avisar_bot", "atendida"), acoes)
        self.assertEqual(m.estado, "cortada")
        self.assertFalse(m._lembrete)

    def test_other_delivery_types_keep_the_mic_open(self):
        for tipo in ("aviso", "aprendizagem", None):
            m = self.abrir(tipo=tipo)
            m.evento("resposta_completa", 4.0)
            acoes = self.fim_da_fala(m)
            self.assertTrue(self.mic_aberto(acoes), tipo)
            self.assertNotIn("desconectar", [a[0] for a in acoes], tipo)

    def test_an_unknown_type_is_treated_as_no_type(self):
        m = self.abrir(tipo="qualquer")
        m.evento("resposta_completa", 4.0)
        self.assertTrue(self.mic_aberto(self.fim_da_fala(m)))

    def test_a_queued_reminder_keeps_its_type(self):
        m = Maestro(Ajustes())
        m.mudo = False
        m.evento("palavra", 0.0)  # a conversation is open: the doorbell waits in the queue
        m.evento("conectou", 0.5)
        self.assertEqual(m.campainha("e1abcdef", 1.0, tipo="lembrete")[0], "na_fila")
        m.evento("encerrar", 2.0)
        acoes = m.evento("tique", 3.0)
        self.assertIn("conectar", [a[0] for a in acoes])
        m.evento("conectou", 3.5)
        m.evento("ela_comecou", 4.0)
        m.evento("resposta_completa", 6.0)
        acoes = self.fim_da_fala(m, 6.5)
        self.assertFalse(self.mic_aberto(acoes))
        self.assertIn("desconectar", [a[0] for a in acoes])

    def test_the_next_conversation_is_not_marked(self):
        m = self.abrir()
        m.evento("resposta_completa", 4.0)
        self.fim_da_fala(m)
        m.evento("palavra", 10.0, {"wake_word": "friday"})
        m.evento("conectou", 10.5)
        m.evento("ela_comecou", 11.0)
        m.evento("resposta_completa", 12.0)
        self.assertNotIn("desconectar", [a[0] for a in self.fim_da_fala(m, 12.5)])
        self.assertEqual(m.estado, "ouvindo")

    def test_the_timer_ring_is_unchanged(self):  # no conversation, one recorded notice, the word opens a normal one
        m = Maestro(Ajustes(volta_alarme_s=1.65, rampa_s=3.0, voltas_antes_do_nome=3, alarme_max_s=300.0))
        m.mudo = False
        acoes = m.evento("timer_venceu", 0.0, {"id": "t1", "nome": "arroz", "duracao_s": 600, "termino": 0.0})
        self.assertNotIn("conectar", [a[0] for a in acoes])
        self.assertEqual(m.estado, "alarme")
        acoes = m.evento("tique", 3.0 + 3 * 1.65 + 0.1)
        self.assertEqual([a[0] for a in acoes], ["aviso_timer"])
        acoes = m.evento("palavra", 9.0, {"wake_word": "friday"})
        self.assertIn("conectar", [a[0] for a in acoes])
        m.evento("conectou", 9.5)
        m.evento("ela_comecou", 10.0)
        m.evento("resposta_completa", 11.0)
        self.assertNotIn("desconectar", [a[0] for a in self.fim_da_fala(m, 11.5)])
        self.assertEqual(m.estado, "ouvindo")
