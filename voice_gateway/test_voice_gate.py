"""Testes do DecisorTurno (núcleo puro do portão de voz) e do PortaoDeVoz (frames, com pipecat)."""
import asyncio
import importlib.util
import os
import tempfile
import unittest
import wave
from datetime import datetime, timedelta


import voice_gate as vg
from voice_gate import DecisorTurno, GuardaAudio, PortaoDeVoz

IN_CONTAINER = importlib.util.find_spec("pipecat") is not None  # pipecat only exists in the friday image
if IN_CONTAINER:
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames.frames import (CancelFrame, EndFrame, InputAudioRawFrame, UserStartedSpeakingFrame,
                                       UserStoppedSpeakingFrame)
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
    from pipecat.utils.asyncio.task_manager import TaskManager

    D = FrameDirection.DOWNSTREAM
SAT = "sat-aaaaaa"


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

    def test_first_turn_no_match_goes_live_at_6s(self):
        # 05/12 (A): sem janela aceita em 6.0 s, o 1º turno é encaminhado sem filtro e segue ao vivo
        d = DecisorTurno(True, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        d.audio(s(1.5))          # janela 1 em 4.5 s
        d.nota(1, 0.10, None)
        d.audio(s(1.5))          # janela 2 em 6.0 s
        acoes = d.nota(2, 0.10, None)
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 6)
        self.assertEqual(d.registro()["action"], "forwarded_first_no_match")
        self.assertEqual(d.registro()["heldMs"], 6000)
        acoes = d.audio(s(1.0))  # áudio seguinte: ao vivo, sem pontuar
        self.assertEqual(tipos(acoes), ["enviar"])
        self.assertEqual(len(acoes[0][1]), 32000)
        self.assertEqual(d.fim_da_fala(), [("parar",)])
        r = d.registro()
        self.assertEqual(r["action"], "forwarded_first_no_match")
        self.assertIsNone(r["trimmedAtS"])

    def test_first_turn_live_ignores_later_verdicts(self):
        d = DecisorTurno(True, 0.47)
        d.audio(s(6.0))
        for i in range(3):
            d.nota(i, 0.10, None)
        self.assertEqual(d.audio(s(2.0)), [("enviar", s(2.0))])
        self.assertEqual(d.nota(0, 0.90, "ana"), [])
        self.assertEqual(d.prazo(0), [])
        self.assertEqual(d.registro()["action"], "forwarded_first_no_match")
        self.assertEqual(d.fim_da_fala(), [("parar",)])

    def test_first_turn_accepted_before_6s_unchanged(self):
        # regressão: aceite antes dos 6 s segue o caminho de sempre (iniciar + 4.5 s, depois ao vivo)
        d = DecisorTurno(True, 0.47)
        d.audio(s(4.5))
        acoes = d.nota(1, 0.60, "ana")
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), 32000 * 4.5)
        self.assertEqual(d.registro()["action"], "forwarded")
        self.assertEqual(tipos(d.audio(s(0.5))), ["enviar"])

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

    def test_followup_6s_all_rejected_is_dropped_and_closed(self):
        # 05/12 (B): seguimento sem janela aceita em 6.0 s: descarta o que tem, fecha e não emite mais nada
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        d.audio(s(1.5))
        d.nota(1, 0.10, None)
        d.audio(s(1.5))
        acoes = d.nota(2, 0.10, None)
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(len(acoes[0][1]), int(32000 * 4.5))
        self.assertEqual(len(d.sobra), int(32000 * 1.5))  # kept for the next segment
        self.assertTrue(d.fechado)
        r = d.registro()
        self.assertEqual(r["action"], "dropped")
        self.assertIsNone(r["trimmedAtS"])
        self.assertEqual(set(tipos(d.audio(s(1.0)))) - {"descartado"}, set())
        self.assertEqual(d.fim_da_fala(), [])
        self.assertEqual(d.prazo(2), [])

    def test_followup_6s_rule_waits_for_pending_verdict(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(3.0))
        d.nota(0, 0.10, None)
        d.audio(s(1.5))
        d.nota(1, 0.10, None)
        d.audio(s(1.5))                  # janela 2 pendente em 6.0 s: ainda não decide
        self.assertFalse(d.fechado)
        acoes = d.nota(2, 0.60, "ana")   # aceita: vale o caminho normal, não o descarte
        self.assertEqual(tipos(acoes), ["descartado", "iniciar", "enviar"])
        self.assertEqual(d.registro()["action"], "forwarded")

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

    def test_continuation_shorter_than_1_5s_is_dropped(self):
        # 05/12 owner rule: an unrecognised continuation is noise, so it is dropped, not forwarded
        d = DecisorTurno(False, 0.47, continuacao=True)
        d.audio(s(1.0))
        acoes = d.fim_da_fala()
        self.assertEqual(tipos(acoes), ["descartado"])
        self.assertEqual(d.registro()["action"], "dropped")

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


# ---- PortaoDeVoz: frames, com pontuar falso (futuros que o teste libera) -------------------------

_PELO_NOME = object()  # Pontuar.responde: the identity is the best profile's name, as the agent sends it
_SEM_CHAVE = object()  # Pontuar.responde: the answer has no `identity` key (an agent from before Task 10)


class Pontuar:
    """pontuar falso: cada chamada fica pendente até o teste responder pelo número da chamada."""

    def __init__(self):
        self.pedidos, self.futuros, self.referencias = [], {}, []

    async def __call__(self, sat_id, pcm, reference=None, reference_threshold=None):
        n = len(self.pedidos)
        self.pedidos.append(pcm)
        self.referencias.append((reference, reference_threshold))
        self.futuros[n] = asyncio.get_running_loop().create_future()
        return await self.futuros[n]

    def responde(self, n, score, best="ana", threshold=0.47, available=True, vector=None, person=None,
                 identity=_PELO_NOME):
        r = {"available": available, "score": score, "best": best, "threshold": threshold}
        if vector is not None:
            r["vector"] = vector
        if person is not None:
            r["person"] = person
        if identity is not _SEM_CHAVE:  # 22/12: the identity of the best profile (None for a learned voice or the reference)
            r["identity"] = best if identity is _PELO_NOME else identity
        self.futuros[n].set_result(r)

    def falha(self, n):
        self.futuros[n].set_exception(RuntimeError("servidor fora"))

    async def espera(self, total):
        for _ in range(200):
            if len(self.pedidos) >= total:
                return
            await asyncio.sleep(0.005)
        raise AssertionError("pontuar não foi chamado")


class Reporta:
    def __init__(self):
        self.chamadas = []

    async def __call__(self, sat_id, estado, since, razao):
        self.chamadas.append(estado)
        return True


class Oscila(Pontuar):
    """Falha enquanto `falhando`; depois pontua como o Pontuar normal."""

    def __init__(self):
        super().__init__()
        self.falhando = True

    async def __call__(self, sat_id, pcm_):
        if self.falhando:
            self.pedidos.append(pcm_)
            raise RuntimeError("servidor fora")
        return await super().__call__(sat_id, pcm_)


class Guarda:
    def __init__(self):
        self.gravados = []

    def gravar(self, sessao, turno, acao, pcm):
        self.gravados.append((sessao, turno, acao, pcm))


def pcm(segundos):
    return b"\0\0" * int(round(16000 * segundos))


def entrada(segundos):
    return InputAudioRawFrame(audio=pcm(segundos), sample_rate=16000, num_channels=1)


def bytes_de_audio(saida):
    return sum(len(f.audio) for f in saida if isinstance(f, InputAudioRawFrame))


def tipos_de_quadro(saida):
    out = []
    for f in saida:
        if isinstance(f, UserStartedSpeakingFrame):
            out.append("start")
        elif isinstance(f, UserStoppedSpeakingFrame):
            out.append("stop")
        elif isinstance(f, InputAudioRawFrame):
            out.append("audio")
    # colapsa rajadas de áudio para comparar a ordem sem depender do tamanho do pedaço
    colapsado = []
    for t in out:
        if not (colapsado and t == "audio" and colapsado[-1] == "audio"):
            colapsado.append(t)
    return colapsado


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestPortaoDeVoz(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        # estado de módulo (fila de avisos e cache de indisponibilidade) não pode vazar entre testes
        vg._FILAS_FO.clear()
        vg._FO_ATIVO.clear()
        vg._DRENANDO.clear()
        vg._INDISP.clear()

    async def montar(self, pontuar=None, reportar=None, prazo_s=1.0, guarda=None, registros=None,
                     refinar=None, indisp_ttl_s=60.0, avisar=None, turno_da_pi=None, voz_de_quem_chamou=None,
                     aberto_pela_palavra=None):
        self.sala = None  # the room report of the first turn, as the bot gives it (None = no report)
        self.de_quem_abriu = []  # 22/12: (Pi turn id, turn_ended) of each caller_voice message
        self.pontuar = pontuar or Pontuar()
        self.reportar = reportar or Reporta()
        self.guarda = guarda or Guarda()
        self.refinos = []
        self.registros = registros if registros is not None else []

        async def refinar_falso(sat_id, pessoa, pcm_):
            self.refinos.append((pessoa, len(pcm_)))

        self.avisos, self.depois_do_stop = [], []

        async def avisar_falso(veredito, turno_acabou):
            self.avisos.append(veredito)
            self.depois_do_stop.append(turno_acabou)

        async def voz_falsa(turn_id, turn_ended):
            self.de_quem_abriu.append((turn_id, turn_ended))

        portao = PortaoDeVoz(SAT, self.pontuar, refinar or refinar_falso,
                             lambda rec, n: self.registros.append((n, rec)), self.guarda, self.reportar,
                             sessao="sessao-a", prazo_s=prazo_s, indisponivel_ttl_s=indisp_ttl_s,
                             avisar=avisar or avisar_falso, sala_do_primeiro=lambda: self.sala,
                             turno_da_pi=turno_da_pi, voz_de_quem_chamou=voz_de_quem_chamou or voz_falsa,
                             aberto_pela_palavra=aberto_pela_palavra)
        await portao.setup(FrameProcessorSetup(clock=SystemClock(), task_manager=TaskManager(),
                                               pipeline_worker=None))
        saida = []

        async def push(frame, direction=D):
            saida.append(frame)
        portao.push_frame = push
        self.saida = saida
        return portao

    async def quadro(self, portao, frame):
        await portao.process_frame(frame, D)

    async def fala(self, portao):
        await self.quadro(portao, UserStartedSpeakingFrame())

    async def para(self, portao):
        await self.quadro(portao, UserStoppedSpeakingFrame())

    # spec 2026-12-14 (turn protocol): a new turn id drops the old turn's held audio and pending scores
    async def test_reset_turn_drops_held_audio_and_late_verdict(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        await g.reset_turn()
        self.pontuar.responde(0, 0.05)  # late verdict of the old turn: would be "dropped"
        await asyncio.sleep(0.02)
        self.assertEqual(self.saida, [])
        self.assertEqual(self.avisos, [])
        await self.quadro(g, entrada(3.0))  # the new turn's audio: held in a fresh segment
        self.assertEqual(self.saida, [])
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.60)
        await asyncio.sleep(0.02)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio"])
        self.assertEqual(bytes_de_audio(self.saida), 96000)
        self.assertEqual(self.avisos, ["accepted"])

    async def test_reset_turn_after_accept_closes_the_open_window(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.02)
        await g.reset_turn()
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio", "stop"])
        self.assertEqual(self.avisos, ["accepted"])

    async def test_reset_turn_without_a_turn_is_a_no_op(self):
        g = await self.montar()
        await g.reset_turn()
        await self.quadro(g, entrada(0.5))
        self.assertEqual(tipos_de_quadro(self.saida), ["audio"])

    async def test_no_start_before_verdict(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(2.0))
        self.assertEqual(self.saida, [])

    async def test_accept_orders_start_then_held_audio(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio"])
        self.assertEqual(bytes_de_audio(self.saida), 96000)
        await self.quadro(g, entrada(0.5))
        await self.para(g)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio", "stop"])
        self.assertEqual(bytes_de_audio(self.saida), 112000)
        self.assertEqual(self.registros[0][1]["action"], "forwarded")

    # 06/12: the satellite hears each verdict, so dropped audio can count as silence there
    async def _primeiro_aceito(self, g):
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)

    async def test_accepted_notice_once_per_segment(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.quadro(g, entrada(0.5))
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted"])

    async def test_dropped_follow_up_notifies(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.para(g)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.10)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted", "dropped"])

    async def test_trim_notifies_ended(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted", "ended"])

    async def test_short_follow_up_notifies_short(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.para(g)
        await self.fala(g)
        await self.quadro(g, entrada(1.0))
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted", "short"])
        self.assertEqual(self.depois_do_stop, [False, True])

    async def test_notice_says_whether_the_turn_had_already_ended(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.para(g)
        await self.fala(g)
        await self.quadro(g, entrada(6.0))      # dropped mid-turn
        await self.pontuar.espera(4)
        for n in (1, 2, 3):
            self.pontuar.responde(n, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual((self.avisos[-1], self.depois_do_stop[-1]), ("dropped", False))

    async def test_turn_cut_short_by_the_next_one_sends_no_notice(self):
        g = await self.montar()
        await self._primeiro_aceito(g)
        await self.para(g)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))      # its window is still being scored
        await self.fala(g)                      # a new start with no Stop before it: ended by force, not judged
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted"])

    # 21/12: the Pi reopens right after the server ended the turn (the room is still loud). The score of the last window
    # is on its way (25-87 ms late in production): the new turn waits for it, up to the usual limit.
    async def _segundo_turno_parado_sem_nota(self, g):
        await self._primeiro_aceito(g)
        await self.para(g)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        await self.para(g)
        return len(self.saida)

    async def test_reopen_waits_for_the_pending_verdict_of_the_stopped_turn(self):
        g = await self.montar()
        antes = await self._segundo_turno_parado_sem_nota(g)
        reabre = asyncio.create_task(self.fala(g))
        await asyncio.sleep(0.05)
        self.pontuar.responde(1, 0.60)
        await reabre
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[1][1]["action"], "forwarded")
        self.assertEqual(self.reportar.chamadas, [])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio", "stop"])
        self.assertEqual((self.avisos[-1], self.depois_do_stop[-1]), ("accepted", True))

    async def test_reopen_after_tv_speech_sends_none_of_it_and_judges_the_new_turn(self):
        g = await self.montar()
        antes = await self._segundo_turno_parado_sem_nota(g)
        reabre = asyncio.create_task(self.fala(g))
        await asyncio.sleep(0.05)
        self.pontuar.responde(1, 0.05)
        await reabre
        await asyncio.sleep(0.01)
        self.assertEqual(self.saida[antes:], [])
        self.assertEqual(self.registros[1][1]["action"], "dropped")
        self.assertEqual((self.avisos[-1], self.depois_do_stop[-1]), ("dropped", True))
        await self.quadro(g, entrada(3.0))      # the new turn is held and judged on its own
        self.assertEqual(self.saida[antes:], [])
        await self.pontuar.espera(3)
        self.pontuar.responde(2, 0.60)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(bytes_de_audio(self.saida[antes:]), 96000)
        self.assertEqual(self.reportar.chamadas, [])

    async def test_reopen_wait_ends_at_the_score_limit_with_a_fail_open(self):
        g = await self.montar(prazo_s=0.2)
        antes = await self._segundo_turno_parado_sem_nota(g)
        inicio = asyncio.get_running_loop().time()
        await self.fala(g)                      # the score never comes
        espera = asyncio.get_running_loop().time() - inicio
        await asyncio.sleep(0.01)
        self.assertGreater(espera, 0.1)
        self.assertLess(espera, 0.5)
        self.assertEqual(self.registros[1][1]["action"], "fail_open")
        self.assertEqual(self.reportar.chamadas, ["start"])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio", "stop"])

    async def test_reset_turn_while_the_reopen_waits_keeps_the_stopped_turn(self):
        # the reset is for the turn that is still waiting to open, not for the stopped one
        g = await self.montar()
        antes = await self._segundo_turno_parado_sem_nota(g)
        reabre = asyncio.create_task(self.fala(g))
        await asyncio.sleep(0.01)
        await g.reset_turn()
        self.pontuar.responde(1, 0.60)
        await reabre
        self.assertEqual([r[1]["action"] for r in self.registros], ["forwarded", "forwarded"])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio", "stop"])
        self.assertEqual(g.turnos_abertos, 3)

    async def test_reset_turn_just_before_the_reopen_waits_releases_the_wait(self):
        g = await self.montar()
        await self._segundo_turno_parado_sem_nota(g)
        async with g._lock:                     # a verdict is going out: the reset queues behind it
            zera = asyncio.create_task(g.reset_turn())
            await asyncio.sleep(0)
            reabre = asyncio.create_task(self.fala(g))
            await asyncio.sleep(0.01)
        await asyncio.wait_for(reabre, 0.5)     # the stopped turn is gone: nothing to wait for
        await zera
        self.assertEqual(g.turnos_abertos, 3)

    async def test_reopen_keeps_the_pi_turn_that_started_it(self):
        # the Pi turn picks the room report that decides what is learned: a later one may be of another room state
        pi = [2]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._segundo_turno_parado_sem_nota(g)
        pi[0] = 3
        reabre = asyncio.create_task(self.fala(g))
        await asyncio.sleep(0.01)
        pi[0] = 4                               # the Pi opens one more while turn 3 waits
        self.pontuar.responde(1, 0.60)
        await reabre
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(3)
        self.pontuar.responde(2, 0.05)          # a voice nobody knows
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual([tid for tid, _ in g.para_aprender], [3])

    async def test_end_of_conversation_while_the_reopen_waits_opens_nothing(self):
        g = await self.montar()
        antes = await self._segundo_turno_parado_sem_nota(g)
        reabre = asyncio.create_task(self.fala(g))
        await asyncio.sleep(0.01)
        await self.quadro(g, EndFrame())        # a control frame: pipecat handles it while the start frame waits
        await asyncio.wait_for(reabre, 0.5)
        self.assertEqual([type(f) for f in self.saida[antes:]], [EndFrame])
        self.assertEqual(self.reportar.chamadas, [])

    async def test_fail_open_notifies_accepted(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.falha(0)
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted"])

    async def test_avisar_that_raises_does_not_break_the_turn(self):
        async def quebrado(veredito, turno_acabou):
            raise RuntimeError("data channel gone")

        g = await self.montar(avisar=quebrado)
        await self._primeiro_aceito(g)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio", "stop"])

    async def test_dropped_turn_emits_no_activity_frames(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        antes = len(self.saida)
        await self.fala(g)                      # turno de seguimento, nunca aceito
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.10)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.saida[antes:], [])
        self.assertEqual(self.registros[-1][1]["action"], "dropped")
        self.assertEqual(self.guarda.gravados[-1][:3], ("sessao-a", 2, "dropped"))

    async def test_trim_then_pi_stop_adds_no_frames(self):
        # 05/12 (C): corte com a Pi ainda aberta e depois o Stop da Pi, sem áudio entre eles: nada mais sai
        g = await self.montar()
        await self.fala(g)                      # turno 1: aceito na janela 0, depois sem fala
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(3.0))      # 6.0 s: janelas 1 e 2 pontuadas
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio", "stop"])
        depois_do_corte = len(self.saida)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.saida), depois_do_corte)
        self.assertEqual(len(self.registros), 1)
        self.assertEqual(self.registros[-1][1]["action"], "trimmed")
        self.assertEqual(self.registros[-1][1]["trimmedAtS"], 6.0)

    async def test_trim_with_pi_open_then_accepted_window_reopens_with_recuo(self):
        # 05/12 (C): corte com a Pi aberta; a voz seguinte abre um novo segmento, com 0.5 s antes da janela aceita
        g = await self.montar()
        await self.fala(g)                      # turno 1: aceito na janela 0
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(3.0))      # 6.0 s: janelas 1 e 2
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][1]["action"], "trimmed")
        antes = len(self.saida)
        await self.quadro(g, entrada(4.5))      # segmento novo: janelas 3 (3.0 s) e 4 (4.5 s), ainda sem a Pi parar
        await self.pontuar.espera(5)
        self.pontuar.responde(3, 0.10)
        self.pontuar.responde(4, 0.60, best="ana")  # aceita a janela de 1.5 s do segmento
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(bytes_de_audio(self.saida[antes:]), 112000)  # 3.5 s: de 1.0 s (0.5 s antes da janela) em diante
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio", "stop"])
        self.assertEqual([n for n, _ in self.registros], [1, 2])
        self.assertEqual(self.registros[-1][1]["action"], "forwarded")
        self.assertEqual(self.registros[-1][1]["windows"][-1]["person"], "ana")

    async def test_trim_with_pi_open_and_no_more_audio_opens_nothing(self):
        # sem áudio depois do corte, o Stop da Pi não gera segmento vazio nem registro extra
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.registros), 1)
        self.assertEqual(len(self.pontuar.pedidos), 3)
        self.assertEqual(self.registros[0][1]["action"], "trimmed")

    async def test_followup_6s_rejected_drops_segment_and_next_audio_goes_to_new_decisor(self):
        # 05/12 (B): seguimento com a Pi aberta, 6 s sem janela aceita: um registro "dropped" e o áudio seguinte
        # vai para um decisor novo (pontua de novo do zero)
        g = await self.montar()
        await self.fala(g)                      # turno 1: aceito (só para sair do primeiro)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        await self.fala(g)                      # turno 2: seguimento, a Pi continua aberta
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.10)
        await self.quadro(g, entrada(1.5))
        await self.pontuar.espera(3)
        self.pontuar.responde(2, 0.10)
        await self.quadro(g, entrada(1.5))      # 6.0 s
        await self.pontuar.espera(4)
        self.pontuar.responde(3, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][0], 2)
        self.assertEqual(self.registros[-1][1]["action"], "dropped")
        self.assertEqual(self.guarda.gravados[-1][:3], ("sessao-a", 2, "dropped"))
        self.assertEqual(len(self.guarda.gravados[-1][3]), 96000 + 48000)  # 4.5 s: the last 1.5 s go on
        antes = len(self.saida)
        await self.quadro(g, entrada(0.5))      # início do segmento novo: ainda em segura
        self.assertEqual(len(self.saida), antes)
        await self.quadro(g, entrada(1.0))      # 1.5 s kept + 1.5 s new: its window 0
        await self.pontuar.espera(5)
        self.assertEqual(len(self.pontuar.pedidos[4]), 96000)
        self.pontuar.responde(4, 0.60, best="ana")
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(self.registros[-1][0], 2)  # o registro do segmento aberto sai só no Stop da Pi

    async def test_drop_keeps_the_last_hop_for_the_next_segment(self):
        # the caller started to speak at 5 s of a turn that the TV opened: the start of the sentence is in the last hop
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        await self.fala(g)
        for n, pedaco in enumerate((b"\0\0" * 48000, b"\0\0" * 24000, b"\1\0" * 24000), 1):
            await self.quadro(g, InputAudioRawFrame(audio=pedaco, sample_rate=16000, num_channels=1))
            await self.pontuar.espera(n + 1)
            self.pontuar.responde(n, 0.10)
            await asyncio.sleep(0.01)
        antes = len(self.saida)
        await self.quadro(g, entrada(1.5))
        await self.pontuar.espera(5)
        self.pontuar.responde(4, 0.60)
        await asyncio.sleep(0.01)
        audio = b"".join(f.audio for f in self.saida[antes:] if isinstance(f, InputAudioRawFrame))
        self.assertEqual(audio, b"\1\0" * 24000 + pcm(1.5))

    async def test_a_new_pi_turn_does_not_take_the_kept_audio(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        await self.fala(g)
        for n, segundos in enumerate((3.0, 1.5, 1.5), 1):
            await self.quadro(g, entrada(segundos))
            await self.pontuar.espera(n + 1)
            self.pontuar.responde(n, 0.10)
            await asyncio.sleep(0.01)
        await self.para(g)                      # the Pi stops before any new audio
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(5)
        self.assertEqual(len(self.pontuar.pedidos[4]), 96000)
        await self.quadro(g, entrada(0.1))
        self.assertEqual(len(self.pontuar.pedidos), 5)

    async def test_segment_closed_by_pi_stop_after_drop_adds_no_frames(self):
        # o Stop da Pi chega depois de um descarte, sem áudio novo: nada sai e nenhum registro extra
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.10)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(4)
        self.pontuar.responde(2, 0.10)
        self.pontuar.responde(3, 0.10)
        await asyncio.sleep(0.01)
        antes = len(self.saida)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.saida), antes)
        self.assertEqual(self.registros[-1][1]["action"], "dropped")

    async def test_short_segment_after_trim_and_pi_stop_is_dropped_without_frames(self):
        g = await self.montar()
        await self.fala(g)                      # turno 1: aceito na janela 0, depois cortado aos 6 s
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)
        antes = len(self.saida)
        await self.quadro(g, entrada(1.0))      # Pi ainda aberta: seguimento curto (menos de 1.5 s), sem voz
        await self.para(g)                      # Stop da Pi fecha o segmento
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.saida), antes)
        self.assertEqual(self.registros[-1][1]["action"], "dropped")

    async def test_real_short_followup_turn_is_still_forwarded(self):
        # um turno novo da Pi (com speech_started) de 1 s, tipo "sim", segue como antes
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        antes = len(self.saida)
        await self.fala(g)
        await self.quadro(g, entrada(1.0))
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio", "stop"])
        self.assertEqual(self.registros[-1][1]["action"], "forwarded_short")

    async def test_audio_between_turns_passes_through(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await asyncio.sleep(0.01)
        livre = entrada(0.5)
        await self.quadro(g, livre)
        self.assertIs(self.saida[-1], livre)

    async def test_fail_open_matches_today(self):
        class Quebrado(Pontuar):
            async def __call__(self, sat_id, pcm_):
                raise RuntimeError("servidor fora")
        reporta = Reporta()
        g = await self.montar(pontuar=Quebrado(), reportar=reporta)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(1.0))
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio", "stop"])
        self.assertEqual(bytes_de_audio(self.saida), 128000)
        self.assertEqual(reporta.chamadas, ["start"])
        self.assertEqual(self.registros[0][1]["action"], "fail_open")

    async def test_fail_open_notice_pairs_with_recovery_not_with_conversation_end(self):
        # I1: o aviso de fail open é por satélite. Enquanto o portão continua fora, nenhum start novo e
        # nenhum end; o end só sai quando uma pontuação chega a tempo.
        pont = Oscila()
        reporta = Reporta()
        g = await self.montar(pontuar=pont, reportar=reporta, indisp_ttl_s=0)
        for _ in range(2):  # duas conversas com o portão fora
            await self.fala(g)
            await self.quadro(g, entrada(3.0))
            await asyncio.sleep(0.01)
            await self.para(g)
            await asyncio.sleep(0.01)
        self.assertEqual(reporta.chamadas, ["start"])
        pont.falhando = False
        await self.fala(g)                      # terceira conversa: o agente voltou
        await self.quadro(g, entrada(3.0))
        await pont.espera(3)
        pont.responde(2, 0.60)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(reporta.chamadas, ["start", "end"])

    async def test_each_failure_and_each_recovery_of_a_conversation_is_reported(self):
        pont = Oscila()
        reporta = Reporta()
        g = await self.montar(pontuar=pont, reportar=reporta, indisp_ttl_s=0)
        for n, falhando in enumerate((True, False, True, False)):
            pont.falhando = falhando
            await self.fala(g)
            await self.quadro(g, entrada(3.0))
            await pont.espera(n + 1)
            if not falhando:
                pont.responde(n, 0.60)
            await asyncio.sleep(0.01)
            await self.para(g)
            await asyncio.sleep(0.01)
        self.assertEqual(reporta.chamadas, ["start", "end", "start", "end"])

    async def test_a_late_score_of_the_failed_turn_does_not_report_it_again(self):
        reporta = Reporta()
        g = await self.montar(reportar=reporta)
        await self.fala(g)
        await self.quadro(g, entrada(4.5))      # two windows
        await self.pontuar.espera(2)
        self.pontuar.falha(0)                   # the turn fails open
        await asyncio.sleep(0.01)
        self.pontuar.responde(1, 0.60)          # the other window of the same turn is in time
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(reporta.chamadas, ["start", "end"])

    # 21/12: two drains asked for in the same step both started, sent the same item and the second one popped an empty
    # list (IndexError in production)
    async def test_two_drains_in_a_row_report_each_item_once(self):
        class Lenta(Reporta):
            async def __call__(self, *a):
                await asyncio.sleep(0.005)      # the real report is a POST: it yields
                return await super().__call__(*a)
        g = await self.montar(reportar=Lenta())
        vg._FILAS_FO[SAT] = [("start", "20:00", "atraso"), ("end", "20:00", "atraso")]
        g._fo_drenar()
        g._fo_drenar()
        fins = await asyncio.gather(*list(g._tarefas), return_exceptions=True)
        self.assertEqual([f for f in fins if f is not None], [])
        self.assertEqual(self.reportar.chamadas, ["start", "end"])
        self.assertEqual((vg._FILAS_FO[SAT], vg._DRENANDO), ([], set()))

    async def test_drain_cancelled_before_it_runs_does_not_block_the_next_one(self):
        g = await self.montar()
        vg._FILAS_FO[SAT] = [("start", "20:00", "atraso")]
        g._fo_drenar()
        for tarefa in list(g._tarefas):         # the conversation ends in the same step
            tarefa.cancel()
        await asyncio.sleep(0.01)
        self.assertEqual(vg._DRENANDO, set())
        self.assertEqual(self.reportar.chamadas, [])
        g._fo_drenar()                          # next contact
        await asyncio.sleep(0.01)
        self.assertEqual(self.reportar.chamadas, ["start"])

    async def test_known_unavailable_gate_forwards_live_without_hold(self):
        # I2: com o portão indisponível (cache de curta duração), o turno segue ao vivo, sem segurar nada
        reporta = Reporta()

        class Quebrado(Pontuar):
            async def __call__(self, sat_id, pcm_):
                self.pedidos.append(pcm_)
                raise RuntimeError("connection refused")
        g = await self.montar(pontuar=Quebrado(), reportar=reporta, indisp_ttl_s=60)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        pedidos = len(self.pontuar.pedidos)
        antes = len(self.saida)
        await self.fala(g)                      # segundo turno: não deve pontuar nem segurar
        await self.quadro(g, entrada(0.5))
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(len(self.pontuar.pedidos), pedidos)
        self.assertEqual(reporta.chamadas, ["start"])

    async def test_first_turn_is_decided_with_the_calibrated_threshold(self):
        # I3: o limiar que o agente devolve vale já no primeiro veredito da primeira conversa
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.50, threshold=0.55)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[0][1]["action"], "forwarded_first_no_match")
        self.assertEqual(self.registros[0][1]["threshold"], 0.55)

    async def test_late_score_over_1s_is_fail_open(self):
        g = await self.montar(prazo_s=0.05)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await asyncio.sleep(0.1)
        self.assertEqual(tipos_de_quadro(self.saida), ["start", "audio"])
        self.assertEqual(bytes_de_audio(self.saida), 96000)
        self.pontuar.responde(0, 0.90)          # veredito tardio: ignorado
        await asyncio.sleep(0.01)
        self.assertEqual(bytes_de_audio(self.saida), 96000)

    async def test_no_audio_turn_sends_neither_start_nor_stop(self):
        g = await self.montar()
        await self.fala(g)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.saida, [])

    async def test_accepted_turn_refines_windows_above_threshold_plus_margin(self):
        g = await self.montar()
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60, best="ana")
        await self.para(g)
        await asyncio.sleep(0.05)
        self.assertEqual(self.refinos, [("ana", 96000)])

    async def test_dropped_turn_audio_is_kept_once_per_turn(self):
        g = await self.montar()
        await self.fala(g)                      # turno 1 aceito (só para sair do primeiro turno)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await self.para(g)
        await self.fala(g)                      # turno 2: descartado
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.pontuar.responde(1, 0.10)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual([(s, t, a, len(p)) for s, t, a, p in self.guarda.gravados],
                         [("sessao-a", 2, "dropped", 96000)])


    # ---- Task 12: the conversation reference (spec 2026-12-14 Part 5, C4) -----------------------------------------

    QUIETA = {"floor_dbfs": -56.0, "offbeam_db": None, "music": False}

    async def _primeiro_sem_voz_conhecida(self, g, vetor, segundos=3.0, fim=True):
        """Turn 1 of an unknown caller: scored, no profile reaches the threshold; the Pi stops it."""
        await self.fala(g)
        await self.quadro(g, entrada(segundos))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.10, vector=vetor)
        await asyncio.sleep(0.01)
        if fim:
            await self.para(g)
            await asyncio.sleep(0.01)

    async def _seguimento(self, g, segundos=3.0):
        n = len(self.pontuar.pedidos)
        await self.fala(g)
        await self.quadro(g, entrada(segundos))
        await self.pontuar.espera(n + 1)
        return n

    async def test_reference_built_only_from_quiet_first_turn(self):
        casos = [
            ("quiet", self.QUIETA, True),
            ("loud room", {"floor_dbfs": -40.0, "offbeam_db": None, "music": False}, False),
            ("floor at the limit", {"floor_dbfs": -50.0, "offbeam_db": None, "music": False}, True),
            ("just above the limit", {"floor_dbfs": -49.9, "offbeam_db": None, "music": False}, False),
            ("music", {"floor_dbfs": -56.0, "offbeam_db": None, "music": True}, False),
            ("no floor yet", {"floor_dbfs": None, "offbeam_db": None, "music": False}, False),
            ("no music field", {"floor_dbfs": -56.0, "offbeam_db": None}, False),
            ("no report", None, False),
        ]
        for nome, sala, esperado in casos:
            with self.subTest(nome):
                vg._FILAS_FO.clear()
                g = await self.montar()
                self.sala = sala
                await self._primeiro_sem_voz_conhecida(g, [3.0, 4.0])
                n = await self._seguimento(g)
                ref, limiar = self.pontuar.referencias[n]
                if esperado:
                    self.assertEqual(ref, [0.6, 0.8])  # unit mean of the first turn's window vectors
                    self.assertEqual(limiar, vg.REFERENCE_THRESHOLD)
                else:
                    self.assertEqual((ref, limiar), (None, None))
                self.assertEqual(self.pontuar.referencias[0], (None, None))  # the first turn never has one

    async def test_reference_is_the_mean_of_all_scored_windows_of_the_first_turn(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self.fala(g)
        await self.quadro(g, entrada(4.6))          # window 0 (3 s), window 1 (1.5..4.5 s)
        await self.pontuar.espera(2)
        self.pontuar.responde(0, 0.10, vector=[1.0, 0.0])
        self.pontuar.responde(1, 0.10, vector=[0.0, 1.0])
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        n = await self._seguimento(g)
        ref, _ = self.pontuar.referencias[n]
        self.assertAlmostEqual(ref[0], 0.70710678, places=6)
        self.assertAlmostEqual(ref[1], 0.70710678, places=6)

    async def test_no_reference_from_short_first_turn(self):
        for segundos, esperado in ((1.0, False), (1.4, False), (1.5, True)):
            with self.subTest(segundos=segundos):
                g = await self.montar()
                self.sala = self.QUIETA
                await self.fala(g)
                await self.quadro(g, entrada(segundos))
                await self.para(g)                  # fim_da_fala scores a tail window only from 1.5 s
                if segundos >= 1.5:
                    await self.pontuar.espera(1)
                    self.pontuar.responde(0, 0.10, vector=[1.0, 0.0])
                await asyncio.sleep(0.01)
                n = await self._seguimento(g)
                self.assertEqual(self.pontuar.referencias[n][0] is not None, esperado)

    async def test_follow_up_accepted_by_reference(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        antes = len(self.saida)
        n = await self._seguimento(g)
        self.assertEqual(self.saida[antes:], [])    # held until the verdict
        # the profile score is far below the threshold; the server says the reference took the window
        self.pontuar.responde(n, 0.05, person="conversation", vector=[1.0, 0.0])
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(self.avisos[-1], "accepted")
        await self.para(g)
        await asyncio.sleep(0.01)
        rec = self.registros[-1][1]
        self.assertEqual(rec["action"], "forwarded")
        self.assertEqual(rec["windows"][0]["person"], "conversation")
        self.assertEqual(self.refinos, [])          # the reference is no enrolled person: nothing to refine

    async def test_reference_accepts_even_when_the_calibrated_threshold_is_higher(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.10, threshold=0.6, vector=[1.0, 0.0])
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        antes = len(self.saida)
        n = await self._seguimento(g)
        self.pontuar.responde(n, 0.30, threshold=0.6, person="conversation")
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])

    async def test_follow_up_without_reference_match_is_dropped_as_before(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        antes = len(self.saida)
        n = await self._seguimento(g)
        self.pontuar.responde(n, 0.05, person="ana", vector=[0.0, 1.0])
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.saida[antes:], [])
        self.assertEqual(self.registros[-1][1]["action"], "dropped")

    async def test_server_answer_conversation_is_ignored_when_no_reference_was_sent(self):
        g = await self.montar()
        self.sala = {"floor_dbfs": -40.0, "offbeam_db": None, "music": False}  # loud: no reference sent
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        antes = len(self.saida)
        n = await self._seguimento(g)
        self.assertEqual(self.pontuar.referencias[n], (None, None))
        self.pontuar.responde(n, 0.05, person="conversation")
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.saida[antes:], [])

    async def test_reference_dropped_with_conversation(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        self.assertTrue(g.referencia_pronta)
        await self.quadro(g, EndFrame())
        self.assertFalse(g.referencia_pronta)
        # a new conversation (a new gate) starts with none, whatever the room report says
        g2 = await self.montar()
        self.sala = self.QUIETA
        self.assertFalse(g2.referencia_pronta)
        await self.fala(g2)
        await self.quadro(g2, entrada(3.0))
        await self.pontuar.espera(1)
        self.assertEqual(self.pontuar.referencias[0], (None, None))

    async def test_reference_dropped_when_the_conversation_is_cancelled(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        await self.quadro(g, CancelFrame())
        self.assertFalse(g.referencia_pronta)

    async def test_only_the_first_gate_turn_builds_the_reference(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        n = await self._seguimento(g)
        self.pontuar.responde(n, 0.05, person="conversation", vector=[0.0, 1.0])  # turn 2's vector must not join
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        n = await self._seguimento(g)
        self.assertEqual(self.pontuar.referencias[n][0], [1.0, 0.0])

    async def test_reference_is_dropped_when_turn_one_was_reset(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.10, vector=[1.0, 0.0])
        await asyncio.sleep(0.01)
        await g.reset_turn()                        # the Pi cut turn 1 and opened a new turn id
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(2)
        self.assertEqual(self.pontuar.referencias[1], (None, None))

    async def test_vectors_never_reach_the_turn_record(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        rec = self.registros[0][1]
        self.assertTrue(rec["windows"])
        for w in rec["windows"]:
            self.assertEqual(set(w), {"i", "t0", "score", "person"})
        self.assertNotIn("1.0, 0.0", repr(rec))

    async def test_malformed_vector_from_the_server_builds_no_reference(self):
        for ruim in ([], [float("nan"), 1.0], ["a", "b"], [0.0, 0.0], "x"):
            with self.subTest(vector=repr(ruim)):
                g = await self.montar()
                self.sala = self.QUIETA
                await self._primeiro_sem_voz_conhecida(g, ruim)
                n = await self._seguimento(g)
                self.assertEqual(self.pontuar.referencias[n], (None, None))

    async def test_no_reference_inside_the_first_pi_turn(self):
        # a segment opened by a cut inside Pi turn 1 (the Pi has not stopped): the room report is not final yet
        g = await self.montar()
        self.sala = self.QUIETA
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60, vector=[1.0, 0.0])
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.10)
        self.pontuar.responde(2, 0.10)
        await asyncio.sleep(0.01)                   # trimmed with the Pi open
        await self.quadro(g, entrada(3.0))          # a new segment of the same Pi turn
        await self.pontuar.espera(4)
        self.assertEqual(self.pontuar.referencias[3], (None, None))
        self.pontuar.responde(3, 0.10)
        await asyncio.sleep(0.01)
        await self.para(g)                          # the Pi stops turn 1: from now on the reference may be used
        await asyncio.sleep(0.01)
        n = await self._seguimento(g)
        self.assertEqual(self.pontuar.referencias[n][0], [1.0, 0.0])


    # ---- Task 13: turns that may teach a new voice ------------------------------------------------------------------

    async def test_unknown_voice_turn_is_kept_for_learning_with_its_pi_turn(self):
        g = await self.montar(turno_da_pi=lambda: 7)
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])
        self.assertEqual([(tid, len(p)) for tid, p in g.para_aprender], [(7, 96000)])

    async def test_turn_of_an_enrolled_person_is_not_kept_for_learning(self):
        g = await self.montar(turno_da_pi=lambda: 1)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60, best="jose")
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(g.para_aprender, [])

    async def test_learned_voice_and_reference_turns_are_kept_for_learning(self):
        for pessoa in ("voz_2", vg.REFERENCIA):
            with self.subTest(pessoa):
                rec = {"action": "forwarded", "windows": [{"i": 0, "t0": 0.0, "score": 0.6, "person": pessoa}]}
                self.assertTrue(vg.turno_para_aprender(rec, 0.25))
        self.assertFalse(vg.turno_para_aprender({"action": "fail_open", "windows": [{"score": 0.1, "person": None}]},
                                                0.25))
        self.assertFalse(vg.turno_para_aprender({"action": "dropped", "windows": []}, 0.25))

    async def test_turn_with_loud_room_report_is_not_collected(self):
        salas = {1: self.QUIETA, 2: {"floor_dbfs": -40.0, "offbeam_db": None, "music": False},
                 3: {"floor_dbfs": -56.0, "offbeam_db": None, "music": True}}
        guardados = [(1, b"q"), (2, b"tv"), (3, b"music"), (4, b"no report"), (None, b"no pi turn")]
        self.assertEqual(vg.turnos_quietos(guardados, salas.get), [b"q"])

    async def test_collect_client_sends_turns_and_room(self):
        enviados = []

        async def post(caminho, corpo):
            enviados.append((caminho, corpo))
            return {"ok": True, "turns": {"stored": 1}}
        r = await vg.cliente_coletar(SAT, "voz-1", "2026-12-17", "Living Room", [b"\x01\x00" * 4], post=post)
        self.assertEqual(r["turns"], {"stored": 1})
        caminho, corpo = enviados[0]
        self.assertEqual(caminho, "collect")
        self.assertEqual((corpo["sat_id"], corpo["conversation"], corpo["day"], corpo["room"]),
                         (SAT, "voz-1", "2026-12-17", "Living Room"))
        self.assertEqual(len(corpo["turns"]), 1)


    # ---- 22/12: caller_voice, the person who opened the conversation speaks again ---------------------------------
    # The first turn is the opening: its best window (score at or over the threshold, with an identity) names the
    # caller. A follow-up window of that identity at the threshold plus 0.05 sends one message for the turn.

    async def _primeiro_de(self, g, identidade="ana", score=0.60, **kw):
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, score, threshold=0.25, identity=identidade, **kw)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)

    async def _seguimento_de(self, g, segundos=3.0):
        n = len(self.pontuar.pedidos)  # the pontuar call of the turn's first window
        await self.fala(g)
        await self.quadro(g, entrada(segundos))
        await self.pontuar.espera(n + 1)
        return n

    async def test_caller_voice_when_the_caller_speaks_again_once_per_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        await self._seguimento_de(g, 4.6)
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.40, threshold=0.25)
        self.pontuar.responde(2, 0.40, threshold=0.25)  # a second window of the same turn: no second message
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    async def test_caller_voice_turn_ended_when_the_verdict_comes_after_the_stop(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        await self.para(g)                      # the Pi stopped before the verdict
        await asyncio.sleep(0.01)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, True)])

    async def test_caller_voice_matches_the_identity_not_the_profile_name(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25, best="ana_2", identity="ana")
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    async def test_caller_voice_at_the_margin_is_sent_and_below_it_is_not(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        antes = len(self.saida)
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.29, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])  # the turn is still accepted
        pi[0] = 3
        await self.para(g)
        await asyncio.sleep(0.01)
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.30, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(3, False)])

    async def test_caller_voice_on_the_second_window_when_the_first_is_under_the_margin(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        await self._seguimento_de(g, 4.6)
        await self.pontuar.espera(3)
        self.pontuar.responde(1, 0.27, threshold=0.25)  # accepted, but under the margin
        self.pontuar.responde(2, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    async def test_caller_voice_not_sent_for_another_person(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.60, threshold=0.25, best="bruno")
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_names_the_best_window_of_the_first_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self.fala(g)
        await self.quadro(g, entrada(4.6))      # windows 0 and 1
        await self.pontuar.espera(2)
        self.pontuar.responde(0, 0.40, threshold=0.25, best="ana", identity="ana")
        self.pontuar.responde(1, 0.60, threshold=0.25, best="bruno", identity="bruno")
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25, best="ana", identity="ana")
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])  # the caller is bruno: an ana window is not the caller
        await self.para(g)
        await asyncio.sleep(0.01)
        pi[0] = 3
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25, best="bruno", identity="bruno")
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(3, False)])

    async def test_caller_voice_none_for_the_conversation_anchor(self):
        g = await self.montar()
        self.sala = self.QUIETA                 # set after montar, which clears the room report
        await self._primeiro_de(g, vector=[1.0, 0.0])
        n = await self._seguimento_de(g)
        self.assertNotEqual(self.pontuar.referencias[n], (None, None))  # the reference was sent
        antes = len(self.saida)
        self.pontuar.responde(n, 0.40, threshold=0.25, person="conversation", identity=None)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])

    async def test_caller_voice_none_when_nobody_opened_the_first_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_sem_voz_conhecida(g, [1.0, 0.0])  # best window 0.10, under the threshold
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.60, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_for_the_first_turn_itself(self):
        g = await self.montar(turno_da_pi=lambda: 1)
        await self._primeiro_de(g)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_without_identity_in_the_answer(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25, identity=_SEM_CHAVE)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_on_fail_open(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.falha(n)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_for_a_short_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        await self.fala(g)
        await self.quadro(g, entrada(1.0))
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_for_a_dropped_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.10, threshold=0.25)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][1]["action"], "dropped")
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_after_reset_turn_before_the_verdict(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        await g.reset_turn()
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_none_without_a_turn_id(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = None
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])

    async def test_caller_voice_callback_that_raises_does_not_stop_the_audio(self):
        async def quebrado(turn_id, turn_ended):
            raise RuntimeError("data channel gone")

        from loguru import logger
        avisos = []
        sink = logger.add(lambda m: avisos.append(str(m)), level="WARNING")
        try:
            pi = [1]
            g = await self.montar(turno_da_pi=lambda: pi[0], voz_de_quem_chamou=quebrado)
            await self._primeiro_de(g)
            pi[0] = 2
            antes = len(self.saida)
            n = await self._seguimento_de(g)
            self.pontuar.responde(n, 0.40, threshold=0.25)
            await asyncio.sleep(0.01)
        finally:
            logger.remove(sink)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertTrue(any("aviso de quem chamou falhou (turno 2)" in m for m in avisos), avisos)

    # ---- fix round 1: one message per Pi turn id, across gate segments ------------------------------------------

    async def _audio_do_segmento(self, g, segundos=3.0):
        """Audio of a segment the Pi opened again with the same turn id (no speech_started in between)."""
        n = len(self.pontuar.pedidos)
        await self.quadro(g, entrada(segundos))
        await self.pontuar.espera(n + 1)
        return n

    async def _corta_o_turno(self, g):
        """The open turn holds window 0 (3.0 s). 3.0 s more score windows 1 and 2 under the threshold: cut at 6.0 s."""
        n = len(self.pontuar.pedidos)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(n + 2)
        self.pontuar.responde(n, 0.10, threshold=0.25)
        self.pontuar.responde(n + 1, 0.10, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][1]["action"], "trimmed")

    async def test_caller_voice_once_per_turn_id_when_a_trimmed_turn_gets_a_segment(self):  # (a) and (c)
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.27, threshold=0.25)  # accepted, under the margin: no message
        await asyncio.sleep(0.01)
        await self._corta_o_turno(g)            # the Pi still holds turn 2
        self.assertEqual(self.de_quem_abriu, [])
        m = await self._audio_do_segmento(g)    # a second segment of turn 2
        self.pontuar.responde(m, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])
        await self.para(g)
        await asyncio.sleep(0.01)
        pi[0] = 3                               # (c) the next turn id: one more message
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False), (3, False)])

    async def test_caller_voice_not_again_for_the_same_turn_id_after_its_message(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)   # the message of turn 2
        await asyncio.sleep(0.01)
        await self._corta_o_turno(g)
        m = await self._audio_do_segmento(g)    # a segment of turn 2 again, ana 0.40
        self.pontuar.responde(m, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    async def test_caller_voice_never_for_the_turn_id_of_the_first_turn(self):  # (b) and (c)
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.27, threshold=0.25, identity="ana")  # the caller, under the margin
        await asyncio.sleep(0.01)
        await self._corta_o_turno(g)            # the first turn is cut while the Pi still holds turn 1
        m = await self._audio_do_segmento(g)    # a segment of turn 1 with ana 0.40
        self.pontuar.responde(m, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])
        await self.para(g)
        await asyncio.sleep(0.01)
        pi[0] = 2                               # (c) the next turn id: one message
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    async def test_caller_voice_again_in_a_new_conversation_with_the_same_turn_id(self):  # (d)
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        primeira = list(self.de_quem_abriu)
        pi[0] = 1                               # a new conversation: its own gate, the Pi numbers from 1 again
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25)
        await asyncio.sleep(0.01)
        self.assertEqual(primeira, [(2, False)])
        self.assertEqual(self.de_quem_abriu, [(2, False)])

    # ---- fix round 1: the anchor with an identity, and malformed identities -----------------------------------

    async def test_caller_voice_none_for_the_conversation_anchor_even_with_an_identity(self):
        g = await self.montar()
        self.sala = self.QUIETA
        await self._primeiro_de(g, vector=[1.0, 0.0])
        n = await self._seguimento_de(g)
        self.assertNotEqual(self.pontuar.referencias[n], (None, None))
        antes = len(self.saida)
        self.pontuar.responde(n, 0.40, threshold=0.25, person="conversation", identity="ana")
        await asyncio.sleep(0.01)
        self.assertEqual(self.de_quem_abriu, [])
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])

    async def test_caller_voice_none_for_a_malformed_identity(self):
        for identidade in (7, ["ana"], ""):
            with self.subTest(identidade=identidade):
                pi = [1]
                g = await self.montar(turno_da_pi=lambda: pi[0])
                await self._primeiro_de(g)
                pi[0] = 2
                antes = len(self.saida)
                n = await self._seguimento_de(g)
                self.pontuar.responde(n, 0.40, threshold=0.25, identity=identidade)
                await asyncio.sleep(0.01)
                self.assertEqual(self.de_quem_abriu, [])
                self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])

    async def _registros_do_cenario(self, identidade):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        await self._primeiro_de(g, identidade=identidade)
        pi[0] = 2
        n = await self._seguimento_de(g)
        self.pontuar.responde(n, 0.40, threshold=0.25, identity=identidade)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        # extraLatencyMs comes from the real clock: compared without it
        return [(n, {k: v for k, v in rec.items() if k != "extraLatencyMs"}) for n, rec in self.registros]

    async def test_caller_voice_leaves_the_turn_records_as_they_were(self):
        com = await self._registros_do_cenario("ana")
        sem = await self._registros_do_cenario(_SEM_CHAVE)
        self.assertEqual(com, sem)
        self.assertEqual(len(com), 2)

    # the protection of the first request: an empty wake does not use it, a turn opened by the word always has it
    async def _turn(self, g, score=0.1, vector=None, empty=None, seconds=3.0):
        n = len(self.pontuar.pedidos)
        await self.fala(g)
        await self.quadro(g, entrada(seconds))
        await self.pontuar.espera(n + 1)
        self.pontuar.responde(n, score, vector=vector)
        await asyncio.sleep(0.01)
        if empty is not None:
            g.turno_vazio(empty)
        await self.para(g)
        await asyncio.sleep(0.01)
        return self.registros[-1][1]["action"]

    async def test_empty_wake_turn_keeps_the_first_turn_protection(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        self.assertEqual(await self._turn(g, empty=1), "forwarded_first_no_match")  # still sent, as before
        pi[0] = 2
        self.assertEqual(await self._turn(g), "forwarded_first_no_match")  # the request
        pi[0] = 3
        self.assertEqual(await self._turn(g), "dropped")

    async def test_turn_opened_by_the_word_is_protected(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0], aberto_pela_palavra=lambda t: t == 2)
        await self._turn(g, score=0.6)
        pi[0] = 2
        self.assertEqual(await self._turn(g), "forwarded_first_no_match")
        pi[0] = 3
        self.assertEqual(await self._turn(g), "dropped")

    async def test_segment_of_the_same_word_turn_is_not_protected_again(self):
        g = await self.montar(turno_da_pi=lambda: 1, aberto_pela_palavra=lambda t: True)
        await self.fala(g)
        await self.quadro(g, entrada(3.0))
        await self.pontuar.espera(1)
        self.pontuar.responde(0, 0.60)
        await asyncio.sleep(0.01)
        await self.quadro(g, entrada(4.5))          # 7.5 s: the three windows after the accepted one are rejected
        await self.pontuar.espera(4)
        for n in (1, 2, 3):
            self.pontuar.responde(n, 0.10)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][1]["action"], "trimmed")
        await self.quadro(g, entrada(3.0))          # new segment, same Pi turn
        await self.pontuar.espera(5)
        self.pontuar.responde(4, 0.10)
        await asyncio.sleep(0.01)
        await self.para(g)
        await asyncio.sleep(0.01)
        self.assertEqual(self.registros[-1][1]["action"], "dropped")

    async def test_no_reference_and_no_caller_from_an_empty_turn(self):
        pi = [1]
        g = await self.montar(turno_da_pi=lambda: pi[0])
        self.sala = self.QUIETA
        await self._turn(g, vector=[0.0, 1.0], empty=1)
        self.assertFalse(g.referencia_pronta)
        pi[0] = 2
        await self._turn(g, vector=[1.0, 0.0])      # the first request is the source
        self.assertEqual(g.turno_do_primeiro, 2)
        pi[0] = 3
        await self._turn(g)
        self.assertEqual(self.pontuar.referencias[-1][0], [1.0, 0.0])


class TestOutOfOrderScores(unittest.TestCase):
    def test_no_trim_while_an_earlier_window_is_pending(self):
        d = DecisorTurno(False, 0.47)
        d.audio(s(4.5))                          # windows 0 and 1
        acoes = d.nota(1, 0.60, "ana")           # the second score arrives first
        self.assertEqual(tipos(acoes), ["iniciar", "enviar"])
        self.assertEqual(len(acoes[1][1]), int(32000 * 4.5))


class TestGuardaAudio(unittest.TestCase):

    def test_guarda_grava_wav_do_dia(self):
        with tempfile.TemporaryDirectory() as raiz:
            g = GuardaAudio(raiz)
            g.gravar("sessao-a", 2, "dropped", pcm(0.5))
            hoje = datetime.now().strftime("%Y-%m-%d")
            caminho = os.path.join(raiz, hoje, "sessao-a_t2_dropped.wav")
            with wave.open(caminho, "rb") as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 16000))
                self.assertEqual(w.getnframes(), 8000)

    def test_guarda_prunes_older_than_7_days(self):
        agora = datetime(2026, 12, 5, 12, 0).timestamp()
        with tempfile.TemporaryDirectory() as raiz:
            for dias in (0, 7, 8, 30):
                os.makedirs(os.path.join(raiz, (datetime(2026, 12, 5) - timedelta(days=dias)).strftime("%Y-%m-%d")))
            os.makedirs(os.path.join(raiz, "nao-e-data"))
            GuardaAudio(raiz).podar(agora)
            self.assertEqual(sorted(os.listdir(raiz)),
                             sorted(["2026-12-05", "2026-11-28", "nao-e-data"]))

    def test_guarda_sem_pasta_nao_levanta(self):
        GuardaAudio("/nao/existe/de/jeito/nenhum").podar(0)


class TestDecisorPublico(unittest.TestCase):
    def test_fechado_pendentes_e_falhar(self):
        d = DecisorTurno(False, 0.47)
        d.audio(pcm(3.0))
        self.assertEqual(d.pendentes, [0])
        self.assertFalse(d.fechado)
        acoes = d.falhar()
        self.assertEqual([a[0] for a in acoes], ["iniciar", "enviar"])
        self.assertEqual(d.pendentes, [0])
        d.fim_da_fala()
        self.assertTrue(d.fechado)


class TestReferenciaPura(unittest.TestCase):
    """Task 12: the pure pieces of the conversation reference."""

    def test_room_is_quiet_needs_a_floor_at_or_under_minus_50_and_no_music(self):
        q = vg.room_is_quiet
        self.assertTrue(q({"floor_dbfs": -56.0, "offbeam_db": None, "music": False}))
        self.assertTrue(q({"floor_dbfs": -50.0, "offbeam_db": None, "music": False}))
        self.assertFalse(q({"floor_dbfs": -49.9, "offbeam_db": None, "music": False}))
        self.assertFalse(q({"floor_dbfs": -56.0, "offbeam_db": None, "music": True}))
        self.assertFalse(q({"floor_dbfs": None, "offbeam_db": None, "music": False}))
        self.assertFalse(q({"offbeam_db": None, "music": False}))
        self.assertFalse(q({"floor_dbfs": -56.0, "offbeam_db": None}))      # unproved is not quiet
        self.assertFalse(q({"floor_dbfs": "-56", "offbeam_db": None, "music": False}))
        self.assertFalse(q({"floor_dbfs": float("nan"), "offbeam_db": None, "music": False}))
        self.assertFalse(q(None))
        self.assertFalse(q("quiet"))

    def test_room_is_quiet_checks_the_off_beam_level_once_it_is_set(self):
        sala = {"floor_dbfs": -56.0, "offbeam_db": 20.0, "music": False}
        self.assertIsNone(vg.OFFBEAM_TV_DB)            # no off-beam data exists yet: not checked, reported as open
        self.assertTrue(vg.room_is_quiet(sala))
        self.assertTrue(vg.room_is_quiet(sala, offbeam_tv_db=30.0))
        self.assertFalse(vg.room_is_quiet(sala, offbeam_tv_db=20.0))                 # at the TV level: not quiet
        self.assertFalse(vg.room_is_quiet(dict(sala, offbeam_db=None), offbeam_tv_db=30.0))  # no read: unproved

    def test_reference_vector_is_the_unit_mean(self):
        self.assertEqual(vg.reference_vector([[3.0, 4.0]]), [0.6, 0.8])
        r = vg.reference_vector([[1.0, 0.0], [0.0, 1.0]])
        self.assertAlmostEqual(r[0], 0.70710678, places=6)
        self.assertIsNone(vg.reference_vector([]))
        self.assertIsNone(vg.reference_vector([[0.0, 0.0]]))
        self.assertIsNone(vg.reference_vector([[1.0, 0.0], [1.0]]))     # different sizes

    def test_decisor_accepts_the_conversation_person_below_the_threshold(self):
        d = DecisorTurno(False, 0.47)
        d.audio(pcm(3.0))
        acoes = d.nota(0, 0.05, "conversation")
        self.assertEqual(tipos(acoes)[:2], ["iniciar", "enviar"])
        d2 = DecisorTurno(False, 0.47)
        d2.audio(pcm(3.0))
        self.assertEqual(d2.nota(0, 0.05, "ana"), [])

    def test_cliente_pontuar_sends_the_reference_only_when_given(self):
        sent = []

        async def post(caminho, corpo):
            sent.append((caminho, corpo))
            return {}
        asyncio.run(vg.cliente_pontuar(SAT, b"\0\0", post=post))
        asyncio.run(vg.cliente_pontuar(SAT, b"\0\0", post=post, reference=[1.0, 0.0], reference_threshold=0.42))
        self.assertNotIn("reference", sent[0][1])
        self.assertEqual((sent[1][1]["reference"], sent[1][1]["reference_threshold"]), ([1.0, 0.0], 0.42))
        self.assertEqual(vg.REFERENCE_THRESHOLD, 0.25)


if __name__ == "__main__":
    unittest.main()
