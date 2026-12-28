"""Turn protocol on the Pi (spec 2026-12-14 Parts 1-2, plan Task 7): the speech detector proposes the end of a turn, the
program numbers the turns, reports the room and applies the server's decision.
cd satellite/program && python3 -m unittest test_turn_protocol -v"""
import asyncio
import os
import sys
import unittest
from unittest import mock

import configuracao as cfgmod
import test_satelite_ligacao as tl
from detectores import DetectorFala, RelatorioSala
from maestro import Ajustes, Maestro
from turno_protocolo import ACEITE_S, PARA_APOS, PARA_APOS_CARENCIA, ProtocoloTurnos

F, fs = tl.F, tl.fs
ARBITER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "voice_gateway")


def tipos(acoes):
    return [a[0] if a[1] is None else f"{a[0]}:{a[1]}" for a in acoes if a[0] not in ("registrar", "registrar_espera", "fim_da_resposta")]


class TestDetectorProposta(unittest.TestCase):
    def novo(self):
        d = DetectorFala(proposta_apos=6, proposta_cada=3, para_apos=25)
        d.iniciar_falando()
        return d

    def test_detector_proposes_at_half_second_and_every_three_frames(self):
        d = self.novo()
        eventos = [d.alimentar(0.0) for _ in range(25)]
        self.assertEqual([i + 1 for i, e in enumerate(eventos) if e == "fala_pausa"], [6, 9, 12, 15, 18, 21, 24])
        self.assertEqual(eventos[24], "fala_parou")  # frame 25: the absolute limit, no more proposals
        self.assertFalse(d.falando)

    def test_silence_is_what_the_pi_saw(self):
        d = self.novo()
        for _ in range(5):
            d.alimentar(0.0)
        self.assertEqual(d.alimentar(0.0), "fala_pausa")
        self.assertEqual(d.silencio_s, 0.48)

    def test_speech_inside_pause_resets_sequence(self):
        d = self.novo()
        for _ in range(6):
            d.alimentar(0.0)
        self.assertEqual(d.pausa_seq, 1)
        self.assertIsNone(d.alimentar(0.9))  # speech again: same turn, no new start
        self.assertTrue(d.retomou)
        self.assertEqual(d.pausa_seq, 2)
        self.assertEqual([d.alimentar(0.0) for _ in range(6)], [None] * 5 + ["fala_pausa"])
        self.assertFalse(d.retomou)
        self.assertEqual(d.silencio_s, 0.48)  # silence counts again from the new pause

    def test_speech_before_the_first_proposal_is_not_a_resumption(self):
        d = self.novo()
        for _ in range(4):
            d.alimentar(0.0)
        d.alimentar(0.9)
        self.assertFalse(d.retomou)
        self.assertEqual(d.pausa_seq, 1)

    def test_without_proposals_the_detector_is_today_s(self):
        d = DetectorFala()
        d.iniciar_falando()
        self.assertEqual([d.alimentar(0.0) for _ in range(10)], [None] * 9 + ["fala_parou"])

    def test_fallback_is_absolute(self):
        d = self.novo()
        for _ in range(24):
            d.alimentar(0.0)
        self.assertEqual(d.alimentar(0.0), "fala_parou")  # 2.0 s: it closes whatever was proposed
        self.assertEqual(d.pausa_seq, 1)

    def test_encerrar_ends_the_speech_and_the_next_starts_clean(self):
        d = self.novo()
        for _ in range(7):
            d.alimentar(0.0)
        d.encerrar()
        self.assertFalse(d.falando)
        self.assertEqual(d.alimentar(0.9), None)
        self.assertEqual(d.alimentar(0.9), "fala_comecou")
        self.assertEqual(d.pausa_seq, 1)
        self.assertEqual([d.alimentar(0.0) for _ in range(6)], [None] * 5 + ["fala_pausa"])


class TestRelatorioSala(unittest.TestCase):
    def test_room_report_flags_tv_started_mid_turn(self):
        r = RelatorioSala()
        r.iniciar()
        r.alimentar(-60.0, None, False)  # the wake, quiet room
        r.alimentar(-58.0, 10.0, False)
        r.alimentar(-40.0, 25.5, False)  # two seconds later the TV came on
        self.assertEqual(r.resumo(), {"floor_dbfs": -40.0, "offbeam_db": 25.5, "music": False})

    def test_music_during_the_turn_sticks(self):
        r = RelatorioSala()
        r.alimentar(None, None, False)
        r.alimentar(-50.0, None, True)
        r.alimentar(-50.0, None, False)
        self.assertTrue(r.resumo()["music"])

    def test_iniciar_forgets_the_last_turn(self):
        r = RelatorioSala()
        r.alimentar(-30.0, 5.0, True)
        r.iniciar()
        self.assertEqual(r.resumo(), {"floor_dbfs": None, "offbeam_db": None, "music": False})


class TestProtocoloTurnos(unittest.TestCase):
    def aceito(self, agora=100.0):
        p = ProtocoloTurnos()
        p.oferecer()
        p.conectou(agora)
        p.aceitar()
        return p

    def test_modes(self):
        p = ProtocoloTurnos()
        self.assertEqual(p.modo(0), "off")
        p.oferecer()
        self.assertEqual(p.modo(0), "pendente")  # not connected yet
        p.conectou(10.0)
        self.assertEqual(p.modo(10.0 + ACEITE_S - 0.01), "pendente")
        self.assertEqual(p.modo(10.0 + ACEITE_S), "off")  # nobody answered: today's pause
        self.assertTrue(p.aceitar())  # a late answer still counts
        self.assertEqual(p.modo(99.0), "ativo")

    def test_a_conversation_that_did_not_offer_ignores_the_answer(self):
        p = ProtocoloTurnos()
        self.assertFalse(p.aceitar())
        self.assertEqual(p.modo(5.0), "off")

    def test_turn_id_increments_on_barge_in_and_new_turn(self):
        p = self.aceito()
        p.marcar_abertura("wake", 100.0)
        self.assertEqual(p.inicio(101.0), {"turn_id": 1, "opened_by": "wake"})
        self.assertEqual(p.inicio(101.5)["turn_id"], 1)  # a repeated start is the same turn
        self.assertEqual(p.parada()["turn_id"], 1)
        self.assertIsNone(p.parada())  # nothing open: no stop to send
        self.assertEqual(p.inicio(105.0), {"turn_id": 2, "opened_by": "follow"})
        p.parada()
        p.marcar_abertura("wake", 110.0)  # the wake word cut her answer
        self.assertEqual(p.inicio(111.0), {"turn_id": 3, "opened_by": "wake"})
        p.parada()
        p.marcar_abertura("green", 120.0)
        self.assertEqual(p.inicio(121.0), {"turn_id": 4, "opened_by": "green"})

    def test_an_old_opening_does_not_label_a_later_turn(self):
        p = self.aceito()
        p.marcar_abertura("wake", 100.0)
        self.assertEqual(p.inicio(130.0)["opened_by"], "follow")

    def test_spoke_after_wake_counts_speech_in_wake_segment(self):
        p = self.aceito()
        p.marcar_abertura("wake", 100.0)  # detection time; the word ends at 100.1
        p.inicio(101.0)
        for t in (100.0, 100.05):  # the tail of the word itself
            p.quadro(t, True, None, None, False)
        p.quadro(100.2, True, None, None, False)
        self.assertFalse(p.proposta(101.5, 0.5)["spoke_after_wake"])  # one frame is not a command
        p.quadro(100.3, True, None, None, False)
        p.parada()
        # same segment: the command followed the word
        p2 = self.aceito()
        p2.marcar_abertura("wake", 100.0)
        p2.inicio(101.0)
        p2.quadro(100.5, True, None, None, False)
        p2.quadro(100.6, False, None, None, False)
        p2.quadro(100.7, True, None, None, False)
        dados = p2.proposta(101.5, 0.5)
        self.assertTrue(dados["spoke_after_wake"])
        self.assertEqual(dados["since_open_s"], 1.5)  # from the wake, not from the message

    def test_speech_counts_from_point_three_after_the_word_end(self):
        """Owner, 15/12: the tail of "Friday" is not the request. Speech counts from the word's end (detection + 0.1 s)
        + 0.3 s."""
        p = self.aceito()
        p.marcar_abertura("wake", 100.0)
        p.inicio(100.0)
        for t in (100.15, 100.25, 100.35):  # still the word's tail
            p.quadro(t, True, None, None, False)
        self.assertFalse(p.proposta(101.0, 0.5)["spoke_after_wake"])
        for t in (100.45, 100.55):
            p.quadro(t, True, None, None, False)
        self.assertTrue(p.proposta(101.2, 0.5)["spoke_after_wake"])

    def test_in_grace_until_the_request_starts(self):
        p = self.aceito()
        self.assertFalse(p.em_carencia())
        p.marcar_abertura("wake", 100.0)
        self.assertTrue(p.em_carencia())  # before the turn opens, too
        p.inicio(100.0)
        self.assertTrue(p.em_carencia())
        for t in (100.5, 100.6):
            p.quadro(t, True, None, None, False)
        self.assertFalse(p.em_carencia())
        p.parada()
        p.inicio(105.0)  # a follow-up turn has no grace
        self.assertFalse(p.em_carencia())

    def test_follow_up_turn_always_spoke(self):
        p = self.aceito()
        p.inicio(105.0)
        self.assertTrue(p.proposta(105.8, 0.5)["spoke_after_wake"])

    def test_green_opened_turn_counts_from_the_press(self):
        p = self.aceito()
        p.marcar_abertura("green", 100.0)
        p.inicio(100.5)
        p.quadro(100.0, True, None, None, False)
        p.quadro(100.1, True, None, None, False)
        self.assertTrue(p.proposta(101.0, 0.5)["spoke_after_wake"])

    def test_pause_seq_follows_the_proposals_the_server_saw(self):
        p = self.aceito()
        p.inicio(100.0)
        self.assertIsNone(p.retomada())  # speech without a proposal before it: nothing to resume
        self.assertEqual(p.proposta(101.0, 0.48)["pause_seq"], 1)
        self.assertEqual(p.proposta(101.24, 0.72)["pause_seq"], 1)
        self.assertEqual(p.retomada(), {"turn_id": 1})
        self.assertIsNone(p.retomada())
        self.assertEqual(p.proposta(103.0, 0.48)["pause_seq"], 2)

    def test_no_proposal_before_the_answer(self):
        p = ProtocoloTurnos()
        p.oferecer()
        p.inicio(100.0)  # ids go from the start of the conversation
        self.assertIsNone(p.proposta(101.0, 0.5))
        p.aceitar()
        self.assertEqual(p.proposta(101.2, 0.5)["pause_seq"], 1)

    def test_room_report_goes_with_the_proposal(self):
        p = self.aceito()
        p.marcar_abertura("wake", 100.0)
        p.inicio(100.5)
        p.quadro(100.0, True, -60.0, None, False)
        p.quadro(102.0, True, -40.0, 12.0, False)
        self.assertEqual(p.proposta(103.0, 0.5)["room"], {"floor_dbfs": -40.0, "offbeam_db": 12.0, "music": False})

    def test_decision_applies_once_to_the_open_turn(self):
        p = self.aceito()
        p.inicio(100.0)
        p.decisao(1)
        self.assertTrue(p.aplicar_decisao(True))
        self.assertFalse(p.aberto)
        self.assertFalse(p.aplicar_decisao(True))

    def test_stale_decision_is_dropped(self):
        p = self.aceito()
        p.inicio(100.0)
        p.decisao(1)
        self.assertFalse(p.aplicar_decisao(False))  # the Pi's fallback already closed that speech
        self.assertTrue(p.aberto)
        p.decisao(7)  # a turn that is not the open one
        self.assertFalse(p.aplicar_decisao(True))
        self.assertTrue(p.aberto)

    def test_zerar_forgets_everything(self):
        p = self.aceito()
        p.inicio(100.0)
        p.zerar()
        self.assertEqual(p.modo(100.0), "off")
        self.assertFalse(p.aberto)
        self.assertEqual(p.inicio(1.0), {"turn_id": 1, "opened_by": "follow"})


class TestMaestroProtocolo(unittest.TestCase):
    def conversa(self, protocolo=True):
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 1.0)
        if protocolo:
            m.evento("turn_protocol", 1.1, 1)
        return m

    def test_turn_decision_end_closes_like_today(self):
        """`fim_decidido` = `fala_parou` minus the stop message: the server already closed the turn."""
        a, b = self.conversa(), self.conversa()
        a.evento("fala_comecou", 2.0)
        b.evento("fala_comecou", 2.0)
        da_decisao, do_parou = b.evento("fim_decidido", 3.0), a.evento("fala_parou", 3.0)
        self.assertIn(("avisar_bot", "speech_stopped"), do_parou)
        self.assertEqual(da_decisao, [x for x in do_parou if x != ("avisar_bot", "speech_stopped")])
        self.assertEqual(a._prazo, b._prazo)
        self.assertFalse(b._alguem_falando)

    def test_decision_closes_the_mic_too_when_configured(self):
        m = Maestro(Ajustes(close_mic_awaiting_reply=True))
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 1.0)
        m.evento("turn_protocol", 1.1, 1)
        m.evento("fala_comecou", 2.0)
        self.assertEqual(tipos(m.evento("fim_decidido", 3.0)), ["cortar", "luz:cerebro"])

    def test_a_proposal_changes_nothing(self):
        m = self.conversa()
        m.evento("fala_comecou", 2.0)
        self.assertEqual(m.evento("fala_pausa", 2.6), [])
        self.assertTrue(m._alguem_falando)

    def test_protocol_conversation_sends_speech_start_and_stop_on_any_board(self):
        m = self.conversa()
        self.assertEqual(m.evento("fala_comecou", 2.0), [("avisar_bot", "speech_started")])
        self.assertIn(("avisar_bot", "speech_stopped"), m.evento("fala_parou", 3.0))

    def test_without_the_protocol_nothing_is_sent(self):
        m = self.conversa(protocolo=False)
        self.assertEqual(m.evento("fala_comecou", 2.0), [])
        self.assertNotIn(("avisar_bot", "speech_stopped"), m.evento("fala_parou", 3.0))

    def test_answer_before_connect_is_replayed_by_it(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", 0.0)  # "Friday, <request>" in one breath: the speech began before the word was taken
        m.evento("palavra", 0.3, {"wake_word": "friday"})
        self.assertEqual(m.evento("turn_protocol", 0.5, 1), [])  # still connecting
        self.assertEqual(m.evento("conectou", 0.8), [("avisar_bot", "speech_started")])

    def test_answer_after_connect_replays_the_speech_running(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", 0.0)
        m.evento("palavra", 0.3, {"wake_word": "friday"})
        self.assertEqual(m.evento("conectou", 0.8), [])  # MK1: nothing yet, the answer is the handshake
        self.assertEqual(m.evento("turn_protocol", 0.9, 1), [("avisar_bot", "speech_started")])
        self.assertEqual(m.evento("turn_protocol", 0.95, 1), [])  # once

    def test_late_answer_with_speech_already_over_sends_the_whole_turn(self):
        m = Maestro(Ajustes())
        m.evento("fala_comecou", 0.0)
        m.evento("palavra", 0.3, {"wake_word": "friday"})
        m.evento("conectou", 0.8)
        m.evento("fala_parou", 1.0)  # the Pi's own limit closed it before the answer
        self.assertEqual(m.evento("turn_protocol", 1.2, 1),
                         [("avisar_bot", "speech_started"), ("avisar_bot", "speech_stopped")])

    def test_word_over_at_connect_keeps_the_turn_open_during_the_grace(self):
        """26/12: "Friday" ended before the connection and the request comes next. The start and the stop together ended
        the turn at once (`pi_fallback`), so the 3 s for the request did not count: 12 of 215 openings, half of them mute."""
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.turnos_pi(True)
        m.waiting_request = True
        self.assertEqual(m.evento("conectou", 0.5), [("turn_running", None), ("avisar_bot", "speech_started")])
        self.assertTrue(m.start_replays_ended_speech)  # not proof that the caller spoke
        self.assertIsNone(m._prazo)
        self.assertEqual(m.evento("tique", Ajustes().espera_inicial_s + 0.1), [])  # the grace holds the conversation
        self.assertEqual(m.evento("turn_protocol", 0.6, 1), [])  # once
        self.assertNotIn(("avisar_bot", "speech_stopped"), m.evento("fim_decidido", 3.1, "grace_empty"))
        self.assertEqual(m._prazo[0], "resposta_curta")  # then the usual wait for her

    def test_word_over_at_the_late_answer_keeps_the_turn_open_too(self):  # MK1: the start goes out at `turn_protocol`
        m = Maestro(Ajustes())
        m.evento("palavra", 0.0, {"wake_word": "friday"})
        m.evento("conectou", 0.5)
        m.waiting_request = True
        self.assertEqual(m.evento("turn_protocol", 0.6, 1), [("turn_running", None), ("avisar_bot", "speech_started")])

    def test_waiting_request_does_not_pass_to_the_next_conversation(self):
        m = Maestro(Ajustes())
        m.waiting_request = True
        m._zerar()
        self.assertFalse(m.waiting_request)

    def test_answer_without_a_conversation_is_ignored(self):
        m = Maestro(Ajustes())
        self.assertEqual(m.evento("turn_protocol", 0.0, 1), [])
        self.assertFalse(m.turn_proto)


class TestOferta(unittest.TestCase):
    def test_scope(self):
        cfg = {}
        self.assertTrue(cfgmod.turn_proposals_ok(cfg, None))  # the green button
        self.assertTrue(cfgmod.turn_proposals_ok(cfg, {"wake_word": "friday"}))
        self.assertTrue(cfgmod.turn_proposals_ok(cfg, {"wake_word": "friday", "timers_tocando": []}))
        self.assertFalse(cfgmod.turn_proposals_ok(cfg, {"wake_word": "friday", "whisper": True}))
        self.assertFalse(cfgmod.turn_proposals_ok(cfg, {"entrega": "abc"}))
        self.assertFalse(cfgmod.turn_proposals_ok(cfg, {"presentation": "x"}))
        self.assertFalse(cfgmod.turn_proposals_ok({"only_wake_word_interrupts": False}, {"wake_word": "friday"}))
        self.assertFalse(cfgmod.turn_proposals_ok({"only_wake_word_interrupts": False}, None))

    def test_body_carries_it_only_when_offered(self):
        self.assertEqual(cfgmod.dados_conexao("sat-1", {}, None, turn_proposals=True)["turn_proposals"], 1)
        self.assertEqual(cfgmod.dados_conexao("sat-1", {}, None, turn_proposals=True)["wait_sentences"], 1)
        self.assertNotIn("wait_sentences", cfgmod.dados_conexao("sat-1", {}))
        self.assertNotIn("turn_proposals", cfgmod.dados_conexao("sat-1", {}, {"wake_word": "friday"}))
        self.assertNotIn("turn_proposals", cfgmod.dados_conexao("sat-1", {}))


class Ligacao(tl.Base):
    """The program with fake hardware and connection: messages that would reach the bot are in `F.mensagens`."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.df = DetectorFala()
        self.t = 100.0

    async def flush(self):
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    def msgs(self, *tipos_):
        return [(t, d) for t, d in F.mensagens if not tipos_ or t in tipos_]

    async def quadros(self, probs, com_musica=False):
        """The capture thread's per-frame work (`_turnos_antes`/`_turnos_depois`/`_postar_fala`), run from the loop."""
        for p in probs:
            modo, decidiu = self.s._turnos_antes(self.df, p, com_musica)
            fala = self.df.alimentar(p)
            fala, _ = self.s._turnos_depois(self.df, fala, decidiu)
            self.s._postar_fala(self.df, fala, modo, decidiu)
            await self.flush()

    async def abrir_por_palavra(self, aceitar=True, fala_antes=True):
        if fala_antes:
            self.s._despachar("fala_comecou")  # the word is part of the speech segment
            self.df.iniciar_falando()
        self.s._despachar("palavra", {"wake_word": "friday"})
        self.s._despachar("conectou")
        if aceitar:
            self.s._de_fora("turn_protocol", 1)

    async def test_conversation_offers_turn_proposals(self):
        await self.abrir_por_palavra(aceitar=False)
        self.assertEqual(F.conexoes[-1].dados["turn_proposals"], 1)

    async def test_out_of_scope_conversations_do_not_offer(self):
        self.s._agir("conectar", {"entrega": "abc"})
        self.assertNotIn("turn_proposals", F.conexoes[-1].dados)
        self.s._agir("conectar", {"wake_word": "friday", "whisper": True})
        self.assertNotIn("turn_proposals", F.conexoes[-1].dados)
        self.s.cfg["only_wake_word_interrupts"] = False
        self.s._agir("conectar", {"wake_word": "friday"})
        self.assertNotIn("turn_proposals", F.conexoes[-1].dados)
        self.assertEqual(self.s.proto.modo(0.0), "off")

    async def test_speech_started_carries_the_turn_id_and_who_opened_it(self):
        await self.abrir_por_palavra()
        self.assertEqual(self.msgs("speech_started"), [("speech_started", {"turn_id": 1, "opened_by": "wake"})])

    async def test_a_pause_of_the_setting_restarts_the_continuous_sound_count(self):
        """The protocol holds the detector's stop to 2.0 s; a pause of `end_of_speech_pause_s` still restarts it."""
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        start = self.s.maestro._fala_desde
        await self.quadros([0.0] * 9)  # 0.72 s: shorter than the 0.8 s of the setting
        self.assertEqual(self.s.maestro._fala_desde, start)
        await self.quadros([0.0])
        self.assertGreater(self.s.maestro._fala_desde, start)
        self.assertEqual(self.msgs("speech_stopped"), [])

    async def test_without_turn_protocol_pi_closes_at_pause(self):
        """No answer (old gateway): after the wait the detector is today's, nothing is proposed, no ids on the wire."""
        await self.abrir_por_palavra(aceitar=False)
        self.assertEqual(self.s.proto.modo(self.s.proto._t_conectou + ACEITE_S + 0.1), "off")
        self.s.proto._t_conectou -= ACEITE_S + 1  # the wait is over
        modo, _ = self.s._turnos_antes(self.df, 0.0, False)
        self.assertEqual(modo, "off")
        self.assertEqual(self.df.para_apos, 10)  # end_of_speech_pause_s 0.8 s
        self.assertIsNone(self.df.proposta_apos)
        await self.quadros([0.0] * 10)
        self.assertEqual(self.msgs("end_candidate"), [])
        self.assertEqual(self.s.maestro._prazo[0], "resposta_curta")  # closed at the pause, as today

    async def test_conversation_that_never_offered_is_untouched(self):
        self.s.cfg["only_wake_word_interrupts"] = False
        self.s._despachar("palavra", {"wake_word": "friday"})
        self.s._despachar("conectou")
        modo, _ = self.s._turnos_antes(self.df, 0.0, False)
        self.assertEqual((modo, self.df.para_apos, self.df.proposta_apos), ("off", 10, None))

    async def test_pending_holds_the_pause_to_the_absolute_limit(self):
        await self.abrir_por_palavra(aceitar=False)
        modo, _ = self.s._turnos_antes(self.df, 0.0, False)
        self.assertEqual((modo, self.df.para_apos, self.df.proposta_apos), ("pendente", PARA_APOS, None))

    async def test_grace_holds_the_pi_limit_at_three_seconds(self):
        """Owner, 15/12: while nothing was said after the wake word the Pi waits up to 3 s of silence; once the request
        starts every pause rule is today's."""
        await self.abrir_por_palavra()
        self.s._turnos_antes(self.df, 0.0, False)
        self.assertEqual((PARA_APOS_CARENCIA, self.df.para_apos), (38, 38))
        ref = self.s.proto._ref
        for dt in (0.05, 0.1):
            self.s.proto.quadro(ref + dt, True, None, None, False)
        self.s._turnos_antes(self.df, 0.0, False)
        self.assertEqual(self.df.para_apos, PARA_APOS)

    async def test_three_seconds_of_quiet_after_the_word_close_the_turn_on_the_pi(self):
        await self.abrir_por_palavra()
        await self.quadros([0.0] * 37)
        self.assertEqual(self.msgs("speech_stopped"), [])
        await self.quadros([0.0])
        self.assertEqual(len(self.msgs("speech_stopped")), 1)

    async def test_friday_and_a_breath_is_held_until_the_answer_arrives(self):
        """Review Focus 1, the handshake race: a 1.2 s pause right after the word, before the server answered, does not
        close the turn on the Pi; once the answer lands the proposals start at once."""
        await self.abrir_por_palavra(aceitar=False)
        await self.quadros([0.9] * 3 + [0.0] * 15)  # 1.2 s of quiet, still waiting for `turn_protocol`
        self.assertEqual(self.msgs("speech_stopped"), [])
        self.assertTrue(self.df.falando)
        self.s._de_fora("turn_protocol", 1)
        await self.quadros([0.0] * 3)
        self.assertEqual([d["pause_seq"] for _, d in self.msgs("end_candidate")], [1])  # 1.44 s .. next one at 1.68 s

    async def test_proposals_go_after_the_answer_with_the_room(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6)
        (tipo, d), = self.msgs("end_candidate")
        self.assertEqual((d["turn_id"], d["pause_seq"], d["silence_s"], d["forced"]), (1, 1, 0.48, False))
        self.assertEqual(set(d["room"]), {"floor_dbfs", "offbeam_db", "music"})
        await self.quadros([0.0] * 3)
        self.assertEqual([d["silence_s"] for _, d in self.msgs("end_candidate")], [0.48, 0.72])

    async def test_resumed_speech_is_told_and_the_next_pause_is_the_second(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6 + [0.9])
        self.assertEqual(self.msgs("speech_resumed"), [("speech_resumed", {"turn_id": 1})])
        await self.quadros([0.9] * 2 + [0.0] * 6)
        self.assertEqual([d["pause_seq"] for _, d in self.msgs("end_candidate")], [1, 2])

    async def test_turn_decision_end_ends_the_turn_without_a_stop_message(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6)
        antes = self.s.maestro._prazo
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
        await self.quadros([0.0])
        self.assertEqual(self.msgs("speech_stopped"), [])  # the server closed it itself
        self.assertFalse(self.s.proto.aberto)
        self.assertFalse(self.df.falando)
        self.assertFalse(self.s.maestro._alguem_falando)
        self.assertEqual(self.s.maestro._prazo[0], "resposta_curta")  # the same wait `fala_parou` arms today
        self.assertNotEqual(antes, self.s.maestro._prazo)
        self.assertFalse(self.s.janela_pi.aberta)

    async def test_speech_after_a_decision_opens_the_next_turn(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6)
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
        await self.quadros([0.0] + [0.9] * 3)  # she keeps talking: new turn, it was already ended at the server
        self.assertEqual([d["turn_id"] for _, d in self.msgs("speech_started")], [1, 2])
        self.assertEqual(self.msgs("speech_started")[1][1]["opened_by"], "follow")

    async def test_fallback_is_absolute(self):
        await self.abrir_por_palavra()
        self.s.proto._ref -= 1.0  # the frames below come after the word's end + 0.3 s: the request, not the grace
        await self.quadros([0.9] * 3 + [0.0] * 25)  # the server never decides
        (tipo, d), = self.msgs("speech_stopped")
        self.assertEqual((d["turn_id"], d["fallback"]), (1, True))
        self.assertIn("room", d)
        self.assertEqual(len(self.msgs("end_candidate")), 7)  # 0.5 s .. 1.92 s, then the limit

    async def test_green_button_sends_a_forced_candidate_and_the_decision_ends_the_turn(self):
        """Plan Task 8: the maestro's `end_candidate_forced` becomes the message; the server's `green` decision ends
        the turn like any other, the conversation stays open."""
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        self.s._despachar("botao", "verde")
        (tipo, d), = self.msgs("end_candidate")
        self.assertTrue(d["forced"])
        self.assertEqual((d["turn_id"], d["pause_seq"]), (1, 1))  # the pause the server counts, or it drops the candidate
        self.assertIsInstance(d["silence_s"], float)
        self.assertIsInstance(d["since_open_s"], float)
        self.assertEqual(self.s.maestro.estado, "ouvindo")  # nothing closed on the Pi
        self.assertTrue(self.s.proto.aberto)
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "green"})
        await self.quadros([0.9])
        self.assertEqual(self.msgs("speech_stopped"), [])
        self.assertFalse(self.s.proto.aberto)
        self.assertEqual(self.s.maestro.estado, "ouvindo")
        self.assertEqual(self.s.maestro._prazo[0], "resposta_curta")

    async def test_forced_candidate_after_a_proposal_keeps_the_pause_count(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6 + [0.9] + [0.0] * 2)  # a proposal, speech again: second pause
        self.s._despachar("botao", "verde")
        forcados = [d for _, d in self.msgs("end_candidate") if d["forced"]]
        self.assertEqual([d["pause_seq"] for d in forcados], [2])

    async def test_green_button_end_sends_no_closing_silence_but_other_cuts_do(self):
        self.s.cfg["close_mic_awaiting_reply"] = True
        self.s.maestro.a.close_mic_awaiting_reply = True
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        with mock.patch.object(tl.Conexao, "enviar_silencio") as silencio:
            self.s._despachar("botao", "verde")
            self.s._de_fora("turn_decision", {"turn_id": 1, "source": "green"})
            await self.quadros([0.9])
            silencio.assert_not_called()
            self.assertFalse(self.s.microfone_aberto)  # the mic closed awaiting her answer, as for any end of turn
            self.s._agir("cortar", None)  # any other cut (mute, delivery, ...) keeps its silence
            silencio.assert_called_once_with(1.5)

    async def test_model_decision_with_closed_mic_keeps_the_silence(self):
        self.s.maestro.a.close_mic_awaiting_reply = True
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6)
        with mock.patch.object(tl.Conexao, "enviar_silencio") as silencio:
            self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
            await self.quadros([0.0])
            silencio.assert_called_once_with(1.5)

    async def test_green_button_with_no_open_turn_sends_nothing(self):
        await self.abrir_por_palavra()
        self.s.maestro._alguem_falando = True  # the maestro thinks someone talks; the Pi has no turn open
        self.s.proto._fechar()
        self.s._despachar("botao", "verde")
        self.assertEqual(self.msgs("end_candidate"), [])

    async def test_green_button_while_she_speaks_opens_the_next_turn_by_button(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        self.s._despachar("botao", "verde")
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "green"})
        await self.quadros([0.9])
        self.s._despachar("ela_comecou")
        self.assertTrue(self.s.maestro._recado)
        self.s._despachar("botao", "verde")
        self.assertEqual(F.cortes, 1)  # `cortar_fala`: the rest of her answer is dropped, as for the word
        self.assertFalse(self.s.maestro._recado)
        await self.quadros([0.9] * 3)
        speech = self.msgs("speech_started")
        self.assertEqual([d["turn_id"] for _, d in speech], [1, 2])
        self.assertEqual(speech[1][1]["opened_by"], "green")

    async def test_green_button_in_the_quiet_window_marks_the_next_turn_as_the_button_s(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        self.s._despachar("botao", "verde")
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "green"})
        await self.quadros([0.9])
        self.s._despachar("botao", "verde")  # quiet window: reopens the mic
        self.assertEqual(self.s.maestro.estado, "ouvindo")
        self.assertTrue(self.s.microfone_aberto)
        await self.quadros([0.9] * 3)
        speech = self.msgs("speech_started")
        self.assertEqual(speech[-1][1]["opened_by"], "green")

    async def test_button_while_muted_plays_error_sound_without_a_light_write_on_a_held_jabra(self):
        """The error sound lights the ring; on a Jabra muted by its own button a light write unmutes the mic, so the ring
        is held (`_atualizar_retencao` runs before the actions) and the write never happens (test_ring covers the hold)."""
        escritas = []
        self.s.anel.set_held = lambda on: escritas.append(("held", on))
        self.s.anel.flash_error = lambda *a, **k: escritas.append(("flash_error",))
        self.s._despachar("mudo", True)
        escritas.clear()
        self.s._despachar("botao", "vermelho")
        self.assertEqual(escritas, [("held", True), ("flash_error",)])  # the hold first, then the (held) flash

    async def test_stale_decision_after_the_fallback_is_dropped(self):
        await self.abrir_por_palavra()
        self.s.proto._ref -= 1.0  # the request, not the grace (see test_fallback_is_absolute)
        await self.quadros([0.9] * 3 + [0.0] * 25)
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
        await self.quadros([0.9] * 3)
        self.assertEqual([d["turn_id"] for _, d in self.msgs("speech_started")], [1, 2])  # and the new turn is live
        self.assertTrue(self.s.proto.aberto)

    async def test_ceiling_cut_is_not_a_fallback(self):
        await self.abrir_por_palavra()
        self.df.max_quadros = 5
        await self.quadros([0.9] * 8)
        stops = self.msgs("speech_stopped")
        self.assertEqual(len(stops), 1)
        self.assertNotIn("fallback", stops[0][1])

    async def test_wake_word_cut_starts_a_wake_turn_and_a_new_id(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 6)
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
        await self.quadros([0.0])
        self.s._despachar("ela_comecou")
        self.s._despachar("palavra", {"wake_word": "friday"})  # the word cuts her answer
        await self.quadros([0.9] * 3)
        starts = self.msgs("speech_started")
        self.assertEqual([(d["turn_id"], d["opened_by"]) for _, d in starts], [(1, "wake"), (2, "wake")])

    async def test_her_answer_closing_the_mic_stops_the_open_turn_once(self):
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3)
        self.s._despachar("ela_comecou")  # she answers over a turn still open: the Pi closes it with a stop
        (tipo, d), = self.msgs("speech_stopped")
        self.assertEqual(d["turn_id"], 1)
        self.assertNotIn("fallback", d)
        self.assertFalse(self.s.proto.aberto)

    async def test_late_answer_sends_the_start_with_its_id(self):
        await self.abrir_por_palavra(aceitar=False)  # MK1 after `conectou`, answer still to come
        self.assertEqual(self.msgs("speech_started"), [])
        self.s._de_fora("turn_protocol", 1)
        self.assertEqual(self.msgs("speech_started"), [("speech_started", {"turn_id": 1, "opened_by": "wake"})])

    async def test_short_command_in_wake_segment_still_proposes_with_spoke_after_wake(self):
        """Review Focus 1 on the Pi side: speech after the word, in the same segment as the word, counts."""
        await self.abrir_por_palavra()
        ref = self.s.proto._ref  # the wake detection time + 0.1 s
        self.assertIsNotNone(ref)
        for dt in (0.05, 0.1):  # after the word's end
            self.s.proto.quadro(ref + dt, True, None, None, False)
        await self.quadros([0.0] * 6)
        (tipo, d), = self.msgs("end_candidate")
        self.assertTrue(d["spoke_after_wake"])

    async def test_room_report_is_sampled_with_the_frame(self):
        await self.abrir_por_palavra()
        self.s.room_floor.floor_dbfs = lambda: -40.0
        await self.quadros([0.9] * 3 + [0.0] * 6)
        self.assertEqual(self.msgs("end_candidate")[0][1]["room"]["floor_dbfs"], -40.0)

    async def test_offbeam_energy_comes_from_the_two_beam_reads(self):
        self.s.energia.atualizar(fs.time.monotonic(), (100.0, 10.0, 1000.0))
        _, fora, musica = self.s._sala_agora(True)
        self.assertAlmostEqual(fora, 30.0)
        self.assertTrue(musica)
        self.s.energia.atualizar(fs.time.monotonic() - 5, (100.0, 10.0, 1000.0))
        self.assertIsNone(self.s._sala_agora(False)[1])  # stale read: no number

    async def test_conversation_close_forgets_the_protocol(self):
        await self.abrir_por_palavra()
        self.s._agir("desconectar", None)
        self.assertEqual(self.s.proto.modo(0.0), "off")
        self.assertFalse(self.s.proto.aberto)

    def _quadro_sem_loop(self, p):
        """Um quadro da thread de captura, como `quadros`, mas o laço não roda nada até o teste aguardar."""
        modo, decidiu = self.s._turnos_antes(self.df, p, False)
        fala = self.df.alimentar(p)
        fala, _ = self.s._turnos_depois(self.df, fala, decidiu)
        self.s._postar_fala(self.df, fala, modo, decidiu)

    async def test_a_decision_stores_the_silence_that_ended_the_turn(self):
        """22/12: o fim da fala (sem a pausa) vem da thread de captura, antes da decisão."""
        await self.abrir_por_palavra()
        await self.quadros([0.9] * 3 + [0.0] * 8)  # 8 frames = 0.64 s of silence
        self.s._de_fora("turn_decision", {"turn_id": 1, "source": "model"})
        self.s._turnos_antes(self.df, 0.0, False)
        self.assertAlmostEqual(self.s._pausa_fim, 0.6, delta=0.08)
        await self.flush()

    async def test_the_absolute_fallback_stores_two_seconds(self):
        await self.abrir_por_palavra()
        for _ in range(3):
            self._quadro_sem_loop(0.9)
        ref = self.s.proto._ref  # the request has started: the pause is the protocol's 2.0 s again
        for dt in (0.05, 0.1):
            self.s.proto.quadro(ref + dt, True, None, None, False)
        for _ in range(25):
            self._quadro_sem_loop(0.0)
        self.assertAlmostEqual(self.s._pausa_fim, 2.0, delta=0.08)
        await self.flush()

    async def test_a_ceiling_cut_stores_no_pause(self):
        await self.abrir_por_palavra()
        self.df.max_quadros = 5
        self.s._pausa_fim = 9.9
        for _ in range(8):
            self._quadro_sem_loop(0.9)
        self.assertEqual(self.s._pausa_fim, 0.0)
        await self.flush()

    # ---- 26/12: "Friday" is over when the conversation connects: one turn carries the word and the request
    async def word_over_at_connect(self, probs, aceitar=True):
        """The program, its detector and the arbiter of the server, together and frame by frame. -> the ends decided."""
        if not os.path.exists(os.path.join(ARBITER, "turn_arbiter.py")):
            self.skipTest("needs the voice gateway of the repository")
        if ARBITER not in sys.path:
            sys.path.append(ARBITER)
        from turn_arbiter import TurnArbiter
        arb, fins, vistos, agora = TurnArbiter(model_on=True, threshold=0.3), [], 0, [100.0]
        with mock.patch.object(fs.time, "monotonic", side_effect=lambda: agora[0]):
            self.s._despachar("palavra", {"wake_word": "friday"})
            agora[0] += 0.4
            self.s._despachar("conectou")
            if aceitar:
                self.s._de_fora("turn_protocol", 1)
            for p in probs:
                if self.s.fala_em_andamento:  # what the capture thread does with it
                    self.s.fala_em_andamento = False
                    self.df.iniciar_falando()
                await self.quadros([p])
                for tipo, d in F.mensagens[vistos:]:
                    acoes = []
                    if tipo == "speech_started" and aceitar:
                        arb.open_turn(d["turn_id"], d["opened_by"])
                    elif tipo == "speech_resumed":
                        arb.on_speech_resumed(d["turn_id"])
                    elif tipo == "end_candidate":
                        acoes = arb.on_candidate(d["turn_id"], d["pause_seq"], d["silence_s"], d["since_open_s"],
                                                 d["spoke_after_wake"], d["forced"])
                        if acoes and acoes[0].kind == "ask_model":
                            acoes = arb.on_model_result(d["turn_id"], d["pause_seq"], 0.9)
                    elif tipo == "speech_stopped" and aceitar:
                        acoes = arb.on_hard_end(d["turn_id"], "pi_fallback")
                    for x in acoes:
                        fins.append((x.turn_id, x.source, round(agora[0] - 100.0, 1)))
                        if x.source != "pi_fallback":
                            self.s._de_fora("turn_decision", {"turn_id": x.turn_id, "source": x.source})
                vistos = len(F.mensagens)
                agora[0] += 0.08
        return fins

    async def test_a_request_after_a_breath_is_one_turn_ended_by_the_model(self):
        fins = await self.word_over_at_connect([0.0] * 10 + [0.9] * 15 + [0.0] * 20)  # silent for 0.8 s, 1.2 s of request
        self.assertEqual([f[:2] for f in fins], [(1, "model")])
        self.assertEqual(self.msgs("speech_started"), [("speech_started", {"turn_id": 1, "opened_by": "wake"})])
        self.assertEqual(self.msgs("speech_stopped"), [])

    async def test_the_word_alone_ends_as_an_empty_wake_after_three_seconds(self):
        fins = await self.word_over_at_connect([0.0] * 60)
        self.assertEqual([f[:2] for f in fins], [(1, "grace_empty")])
        self.assertAlmostEqual(fins[0][2], 3.0, delta=0.3)
        self.assertEqual(self.s.maestro._prazo[0], "resposta_curta")

    async def test_a_request_after_the_wait_for_the_server_still_counts_as_said(self):
        """The server answers after `ACEITE_S`: what was said until then is a request, so the turn is not empty."""
        self.s._despachar("palavra", {"wake_word": "friday"})
        self.s._despachar("conectou")
        self.s.proto._t_conectou -= ACEITE_S + 1  # the wait is over: the mode is "off"
        self.s.proto._ref -= 1
        self.assertEqual(self.s._turnos_antes(self.df, 0.9, False)[0], "off")
        self.s._turnos_antes(self.df, 0.9, False)
        self.assertFalse(self.s.proto.em_carencia())

    async def test_an_old_server_gets_the_stop_of_the_pi(self):
        await self.word_over_at_connect([0.0] * 40, aceitar=False)
        self.assertEqual(self.msgs("end_candidate"), [])
        self.assertFalse(self.df.falando)
        self.assertFalse(self.s.maestro._alguem_falando)


if __name__ == "__main__":
    unittest.main()
