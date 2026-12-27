"""Spec 2026-12-06: audio the voice gate drops counts as silence. cd satellite/program && python3 -m unittest -q test_maestro_voice_gate"""
import dataclasses
import unittest

from maestro import Ajustes, Maestro

AJUSTES = Ajustes(continuacao_s=5, espera_resposta_s=8, speech_max_s=0, only_wake_word_interrupts=True)


def closed(actions):
    return next((a[1]["como_fechou"] for a in actions if a[0] == "registrar"), None)


class Base(unittest.TestCase):
    def setUp(self):
        self.m = Maestro(dataclasses.replace(AJUSTES), mudo_inicial=False)

    def ev(self, name, t, value=None):
        return self.m.evento(name, t, value)

    def gate(self, verdict, t):
        return self.ev("voice_gate", t, verdict)

    def answered(self, notices=True):
        """Wake word, a request, her answer ending at t=38 with the TV already talking (as on 06/12)."""
        self.ev("palavra", 0.0)
        self.m.turnos_pi(True)
        self.ev("conectou", 1.0)
        self.ev("fala_comecou", 2.0)
        if notices:
            self.gate("accepted", 5.0)
        self.ev("fala_parou", 8.0)
        self.ev("ela_comecou", 30.0)
        self.ev("fala_comecou", 31.0)  # TV during her answer
        self.ev("resposta_completa", 37.0)
        self.ev("ela_parou", 38.0)

    def assert_open(self):
        self.assertEqual(self.m.estado, "ouvindo")


class TestDroppedIsSilence(Base):
    def test_drop_after_a_cut_in_a_pause_closes_too(self):
        """Desk-check C4: the word cuts her in a pause of her answer and only the TV talks after that."""
        self.ev("palavra", 0.0)
        self.m.turnos_pi(True)
        self.ev("conectou", 1.0)
        self.m._recado = True  # a message that she speaks with the microphone closed
        self.ev("ela_comecou", 2.0)
        self.ev("ela_parou", 5.0)
        self.ev("palavra", 5.5)
        self.ev("fala_comecou", 6.0)
        self.assertEqual(closed(self.gate("dropped", 12.0)), "silencio")

    def test_drop_after_her_answer_closes_at_once(self):
        self.answered()
        self.assertIsNone(closed(self.ev("tique", 43.5)))
        actions = self.gate("dropped", 44.0)
        self.assertEqual(closed(actions), "silencio")
        self.assertIn(("som", "fim"), actions)

    def test_drop_before_the_deadline_keeps_it(self):
        self.answered()
        self.gate("dropped", 40.0)
        self.ev("fala_parou", 41.0)
        self.assertIsNone(closed(self.gate("dropped", 41.5)))
        self.assertIsNone(closed(self.ev("tique", 42.9)))
        self.assertEqual(closed(self.ev("tique", 43.0)), "silencio")

    def test_expiry_while_speaking_waits_then_accept_cancels(self):
        self.answered()
        self.ev("tique", 43.5)
        self.gate("accepted", 44.0)
        self.assertIsNone(closed(self.ev("tique", 60.0)))
        self.assert_open()

    def test_one_false_accept_costs_one_deadline(self):
        self.answered()
        self.gate("accepted", 50.0)
        self.gate("ended", 56.0)
        self.assertIsNone(closed(self.ev("tique", 64.5)))
        self.assertEqual(closed(self.gate("dropped", 68.0)), "calada")

    def test_short_renews_once(self):
        self.answered()
        self.ev("fala_parou", 40.0)
        self.gate("short", 40.0)
        self.assertEqual(self.m._prazo, ("resposta_curta", 48.0))
        self.ev("fala_comecou", 44.0)
        self.ev("fala_parou", 46.0)
        self.gate("short", 46.0)
        self.assertEqual(self.m._prazo, ("resposta_curta", 48.0))

    def test_verdict_after_end_of_speech_counts(self):
        self.answered()
        self.ev("fala_parou", 39.0)
        self.ev("fala_comecou", 40.0)
        self.ev("fala_parou", 41.0)
        self.gate("accepted", 41.5)
        self.assertIsNone(closed(self.gate("dropped", 43.0)))
        self.assertIsNone(closed(self.ev("tique", 48.9)))
        self.assertEqual(closed(self.ev("tique", 49.0)), "calada")

    def test_deadlines_follow_the_live_settings(self):
        self.answered()
        self.m.a = dataclasses.replace(AJUSTES, continuacao_s=20)
        self.assertIsNone(closed(self.gate("dropped", 44.0)))
        self.assertEqual(closed(self.gate("dropped", 58.5)), "silencio")

    def test_live_espera_resposta_applies_after_accepted_speech(self):
        self.answered()
        self.gate("accepted", 50.0)
        self.gate("ended", 56.0)
        self.m.a = dataclasses.replace(AJUSTES, espera_resposta_s=30)
        self.assertIsNone(closed(self.gate("dropped", 68.0)))
        self.assertEqual(closed(self.gate("dropped", 86.5)), "calada")

    def test_ignored_while_she_speaks_or_in_a_recado(self):
        self.ev("palavra", 0.0)
        self.m.turnos_pi(True)
        self.ev("conectou", 1.0)
        self.gate("accepted", 3.0)
        self.ev("fala_parou", 4.0)
        self.ev("ela_comecou", 6.0)
        self.assertEqual(self.gate("dropped", 40.0), [])
        self.assert_open()

    def test_brain_pending_is_not_closed(self):
        self.answered()
        self.ev("cerebro_pendente", 40.0, 1)
        self.assertIsNone(closed(self.gate("dropped", 44.0)))
        self.assertNotEqual(self.m.estado, "parada")

    def test_tool_running_is_not_closed(self):
        self.answered()
        self.ev("ferramenta", 40.0, 1)
        self.assertIsNone(closed(self.gate("dropped", 44.0)))
        self.assert_open()

    def test_delivery_conversation_unchanged(self):
        self.answered()
        self.m._abertura["como_abriu"] = "entrega"
        self.assertIsNone(closed(self.gate("dropped", 44.0)))
        self.assert_open()

    def test_delivery_deadline_over_speech_is_consumed_as_today(self):
        self.answered()
        self.m._abertura["como_abriu"] = "entrega"
        self.ev("tique", 43.5)
        self.assertIsNone(self.m._prazo)

    # final review: a verdict about a turn that already ended never judges the speech running now
    def test_late_accept_does_not_adopt_the_speech_running_now(self):
        self.answered()
        self.ev("fala_parou", 39.0)
        self.ev("fala_comecou", 39.3)            # TV again
        self.gate("accepted_after_stop", 39.35)  # about the caller's turn that ended at 39
        self.assertIsNone(closed(self.gate("dropped", 45.3)))
        self.assertEqual(closed(self.gate("dropped", 47.5)), "calada")

    def test_late_drop_never_closes_over_new_speech(self):
        self.answered()
        self.ev("fala_parou", 44.0)
        self.ev("fala_comecou", 44.4)            # the caller starts
        self.assertIsNone(closed(self.gate("dropped_after_stop", 44.45)))
        self.assertIsNone(closed(self.ev("tique", 47.0)))
        self.gate("accepted", 48.0)
        self.assertIsNone(closed(self.ev("tique", 80.0)))
        self.assert_open()

    def test_late_drop_with_the_room_quiet_closes(self):
        self.answered()
        self.ev("fala_parou", 44.0)
        self.assertEqual(closed(self.gate("dropped_after_stop", 44.4)), "silencio")

    def test_reopen_by_wake_word_forgets_the_old_quiet(self):
        self.answered()
        self.gate("accepted", 39.0)
        self.ev("fala_parou", 40.0)
        self.ev("botao", 41.0)                   # cut
        self.ev("palavra", 60.0)
        self.assertIsNone(closed(self.gate("dropped", 60.5)))
        self.assert_open()

    def test_tool_end_restarts_the_quiet(self):
        self.answered()
        self.gate("accepted", 39.0)
        self.ev("fala_parou", 40.0)
        self.ev("ferramenta", 41.0, 1)
        self.ev("ferramenta", 60.0, 0)
        self.assertIsNone(closed(self.gate("dropped", 61.0)))
        self.assertEqual(closed(self.gate("dropped", 68.5)), "calada")

    def test_without_notices_behaves_as_today(self):
        self.answered(notices=False)
        self.assertIsNone(closed(self.ev("tique", 100.0)))
        self.assert_open()


if __name__ == "__main__":
    unittest.main()
