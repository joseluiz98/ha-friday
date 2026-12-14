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
    from pipecat.frames.frames import InputAudioRawFrame, UserStartedSpeakingFrame, UserStoppedSpeakingFrame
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
        self.assertEqual(len(acoes[0][1]), 32000 * 6)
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

class Pontuar:
    """pontuar falso: cada chamada fica pendente até o teste responder pelo número da chamada."""

    def __init__(self):
        self.pedidos, self.futuros = [], {}

    async def __call__(self, sat_id, pcm):
        n = len(self.pedidos)
        self.pedidos.append(pcm)
        self.futuros[n] = asyncio.get_running_loop().create_future()
        return await self.futuros[n]

    def responde(self, n, score, best="ana", threshold=0.47, available=True):
        self.futuros[n].set_result({"available": available, "score": score, "best": best,
                                    "threshold": threshold})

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
                     refinar=None, indisp_ttl_s=60.0, avisar=None):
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

        portao = PortaoDeVoz(SAT, self.pontuar, refinar or refinar_falso,
                             lambda rec, n: self.registros.append((n, rec)), self.guarda, self.reportar,
                             sessao="sessao-a", prazo_s=prazo_s, indisponivel_ttl_s=indisp_ttl_s,
                             avisar=avisar or avisar_falso)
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
        await self.quadro(g, entrada(3.0))
        await self.para(g)                      # its window is still being scored
        await self.fala(g)                      # the room speaks again at once
        await asyncio.sleep(0.01)
        self.assertEqual(self.avisos, ["accepted"])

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
        self.assertEqual(len(self.guarda.gravados[-1][3]), 96000 * 2)
        antes = len(self.saida)
        await self.quadro(g, entrada(1.5))      # início do segmento novo: ainda em segura
        self.assertEqual(len(self.saida), antes)
        await self.quadro(g, entrada(1.5))      # 3.0 s do segmento novo: pontua a janela 0 dele
        await self.pontuar.espera(5)
        self.assertEqual(len(self.pontuar.pedidos[4]), 96000)
        self.pontuar.responde(4, 0.60, best="ana")
        await asyncio.sleep(0.01)
        self.assertEqual(tipos_de_quadro(self.saida[antes:]), ["start", "audio"])
        self.assertEqual(self.registros[-1][0], 2)  # o registro do segmento aberto sai só no Stop da Pi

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


if __name__ == "__main__":
    unittest.main()
