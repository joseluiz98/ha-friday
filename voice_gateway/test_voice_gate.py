"""Testes do DecisorTurno (núcleo puro do portão de voz, sem asyncio nem I/O)."""
import unittest

from voice_gate import DecisorTurno


def s(segundos):
    """PCM de N segundos a 16 kHz, 16 bit mono."""
    return b"\0\0" * int(round(16000 * segundos))


def tipos(acoes):
    return [a[0] for a in acoes]


class Relogio:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class TestDecisorTurno(unittest.TestCase):
    # --- segurar e pontuar -------------------------------------------------

    def test_holds_until_3s_then_asks_one_window(self):
        d = DecisorTurno(True, 0.47)
        self.assertEqual(d.audio(s(2.9)), [])
        acoes = d.audio(s(0.2))
        self.assertEqual(acoes[0][0], "pontuar")
        self.assertEqual(acoes[0][1], 0)
        self.assertEqual(len(acoes[0][2]), 32000 * 3)

    def test_windows_hop_1_5s(self):
        d = DecisorTurno(False, 0.47)
        acoes = d.audio(s(6.0))
        self.assertEqual([a[1] for a in acoes if a[0] == "pontuar"], [0, 1, 2])
        self.assertEqual(tipos(acoes), ["pontuar", "pontuar", "pontuar"])
        for a in acoes:
            self.assertEqual(len(a[2]), 96000)

    # --- aceitação ---------------------------------------------------------

    def test_accept_forwards_held_then_streams(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        acoes = d.nota(0, 0.60, "jose")
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 3)
        self.assertEqual(d.audio(s(0.08))[-1][0], "enviar")
        self.assertEqual(d.registro()["action"], "forwarded")
        self.assertEqual(d.registro()["windows"][0]["person"], "jose")

    def test_first_turn_no_match_forwards_whole_and_never_trims(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        d.audio(s(3.0))          # janela 1 em 4.5 s, janela 2 em 6.0 s
        d.nota(1, 0.10, None)
        d.nota(2, 0.10, None)
        self.assertEqual(d.audio(s(0.0)), [])
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["iniciar", "enviar", "parar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 6)
        r = d.registro()
        self.assertEqual(r["action"], "forwarded_first_no_match")
        self.assertIsNone(r["trimmedAtS"])

    def test_first_turn_short_forwarded_whole(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(1.0))
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["iniciar", "enviar", "parar"])
        self.assertEqual(d.registro()["action"], "forwarded_first_no_match")

    def test_first_turn_accepted_is_trimmed_like_any_accepted_turn(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, "jose")          # aceita janela 0 (fim em 3.0 s)
        d.audio(s(3.0))                  # chega a 6.0 s: janelas 1 e 2 pontuadas
        d.nota(1, 0.10, None)
        acoes = d.nota(2, 0.10, None)    # 3 s após o fim da janela 0 sem aceitar nada
        self.assertEqual(tipos(acoes), ["parar"])
        acoes = d.audio(s(1.0))
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(len(acoes[0][1]), 32000)
        r = d.registro()
        self.assertEqual(r["action"], "trimmed")
        self.assertEqual(r["trimmedAtS"], 6.0)
        self.assertEqual(d.fim_da_fala(), [])

    def test_followup_no_match_until_end_is_dropped(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(len(acoes[0][1]), 32000 * 3)
        self.assertEqual(d.registro()["action"], "dropped")

    def test_followup_late_accept_forwards_from_window(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        d.audio(s(1.5))
        d.nota(1, 0.10, None)
        acoes = d.audio(s(1.5))  # janela 2 em 6.0 s
        self.assertEqual(tipos(acoes), ["pontuar"])
        acoes = d.nota(2, 0.60, "jose")
        self.assertEqual(tipos(acoes), ["descartado", "iniciar", "enviar"])
        # t0 da janela 2 = 3.0 s; envio começa em 3.0 - 0.5 = 2.5 s
        self.assertEqual(len(acoes[0][1]), int(2.5 * 32000))
        self.assertEqual(len(acoes[2][1]), int(3.5 * 32000))
        self.assertEqual(d.registro()["windows"][-1]["t0"], 3.0)

    def test_followup_accept_on_window_zero_sends_all(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        acoes = d.nota(0, 0.60, "ana")
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 3)

    # --- trim --------------------------------------------------------------

    def test_trim_after_3s_without_accepted_window(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, "jose")          # aceita janela 0 (termina em 3.0 s)
        acoes = d.audio(s(3.0))          # chega a 6.0 s: janelas 1 e 2 pontuadas
        self.assertEqual([a[1] for a in acoes if a[0] == "pontuar"], [1, 2])
        self.assertEqual(d.nota(1, 0.10, None), [])
        acoes = d.nota(2, 0.10, None)
        self.assertEqual(tipos(acoes), ["parar"])
        acoes = d.audio(s(1.0))
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(len(acoes[0][1]), 32000)
        r = d.registro()
        self.assertEqual(r["action"], "trimmed")
        self.assertEqual(r["trimmedAtS"], 6.0)
        self.assertEqual(d.fim_da_fala(), [])

    def test_trim_waits_for_pending_verdict_then_holds_tail(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, None)
        d.audio(s(3.0))
        d.nota(1, 0.10, None)
        # janela 2 ainda sem nota: o áudio até 6.0 s segue, nada além
        self.assertEqual(d.audio(s(0.5)), [])
        acoes = d.nota(2, 0.10, None)
        self.assertEqual(tipos(acoes), ["parar", "descartado"])
        self.assertEqual(len(acoes[1][1]), 16000)  # 0.5 s que chegaram além de 6.0 s
        self.assertEqual(d.registro()["action"], "trimmed")

    def test_newer_accept_postpones_trim(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, None)
        d.audio(s(3.0))
        d.nota(1, 0.10, None)
        d.nota(2, 0.60, None)            # aceita janela 2 (fim em 6.0 s): corte adiado
        acoes = d.audio(s(5.0))
        self.assertNotIn("parar", tipos(acoes))
        self.assertNotIn("descartado", tipos(acoes))
        self.assertIsNone(d.registro()["trimmedAtS"])

    # --- turnos curtos e fim ------------------------------------------------

    def test_followup_shorter_than_1_5s_forwarded(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(1.0))
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["iniciar", "enviar", "parar"])
        self.assertEqual(len(acoes[1][1]), 32000)
        self.assertEqual(d.registro()["action"], "forwarded_short")

    def test_turn_ends_between_1_5_and_3s_scores_what_exists(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(2.0))
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["pontuar"])
        self.assertEqual(acoes[0][1], 0)
        self.assertEqual(len(acoes[0][2]), 32000 * 2)
        acoes = d.nota(0, 0.60, "jose")
        self.assertEqual(tipos(acoes), ["iniciar", "enviar", "parar"])
        self.assertEqual(d.registro()["action"], "forwarded")

    def test_turn_ends_partial_rejected_followup_dropped(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(2.0))
        d.fim_da_fala()
        acoes = d.nota(0, 0.10, None)
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(len(acoes[0][1]), 32000 * 2)
        self.assertEqual(d.registro()["action"], "dropped")

    def test_fim_of_accepted_turn_sends_parar(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, None)
        d.audio(s(0.5))
        self.assertEqual(tipos(d.fim_da_fala()), ["parar"])
        self.assertEqual(d.registro()["action"], "forwarded")

    # --- fail open ---------------------------------------------------------

    def test_failure_or_late_score_is_fail_open(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        acoes = d.nota(0, None, None)
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 3)
        self.assertEqual(tipos(d.audio(s(1.5))), ["enviar"])
        self.assertEqual(d.nota(0, 0.90, "jose"), [])  # verdict tardio ignorado
        self.assertEqual(d.audio(s(4.0))[-1][0], "enviar")
        self.assertEqual(tipos(d.fim_da_fala()), ["parar"])
        r = d.registro()
        self.assertEqual(r["action"], "fail_open")
        self.assertIsNone(r["trimmedAtS"])

    def test_late_prazo_is_fail_open_and_no_trim(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, None)
        d.audio(s(3.0))                  # janelas 1 e 2 pendentes
        self.assertEqual(d.prazo(1), [])  # já tudo enviado até agora
        self.assertEqual(d.audio(s(4.0)), [("enviar", s(4.0))])
        self.assertEqual(d.registro()["action"], "fail_open")

    def test_prazo_while_holding_forwards_whole_turn(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        acoes = d.prazo(0)
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 3)
        self.assertEqual(d.registro()["action"], "fail_open")

    def test_prazo_of_decided_window_is_noop(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        self.assertEqual(d.prazo(0), [])
        self.assertIsNone(d.registro()["action"])  # turno segue aberto, sem decisão

    # --- registro ----------------------------------------------------------

    def test_registro_shape_and_held_ms(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.60, "jose")
        r = d.registro()
        self.assertEqual(set(r), {"heldMs", "windows", "threshold", "action",
                                  "trimmedAtS", "extraLatencyMs"})
        self.assertEqual(r["heldMs"], 3000)
        self.assertEqual(r["threshold"], 0.47)
        self.assertEqual(r["windows"], [{"i": 0, "t0": 0.0, "score": 0.60, "person": "jose"}])

    def test_extra_latency_uses_injected_clock(self):
        clock = Relogio()
        d = DecisorTurno(True, 0.47, relogio=clock)
        d.audio(s(3.0))                  # janela 0 completa em t=100.0
        clock.t = 100.25
        d.nota(0, 0.60, "jose")
        self.assertAlmostEqual(d.registro()["extraLatencyMs"], 250.0)

    def test_audio_after_fim_is_ignored(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(1.0))
        d.fim_da_fala()
        self.assertEqual(d.audio(s(1.0)), [])
        self.assertEqual(d.fim_da_fala(), [])


if __name__ == "__main__":
    unittest.main()
