"""cd /srv/friday/app && /opt/pc/bin/python -m unittest test_whisper_mode -v
Spec 2026-10-20 D7-D9: turnos dirigidos pela Pi e voz sussurrada (TTS), com o Live e o TTS falsos."""
import asyncio
import os
import unittest

import importlib.util

IN_CONTAINER = importlib.util.find_spec("pipecat") is not None  # pipecat only exists in the friday image
if IN_CONTAINER:
    import numpy as np
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames.frames import (
        CancelFrame,
        InputAudioRawFrame,
        InterruptionFrame,
        OutputAudioRawFrame,
        TTSAudioRawFrame,
        TTSStoppedFrame,
        TTSTextFrame,
        UserStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
    from pipecat.utils.asyncio.task_manager import TaskManager

    import voice_gate as vg
    import whisper_mode as wm  # imports pipecat too

    D = FrameDirection.DOWNSTREAM


async def ligar(proc):
    """Processador solto, sem pipeline: um coletor no lugar do próximo da fila."""
    await proc.setup(FrameProcessorSetup(clock=SystemClock(), task_manager=TaskManager(), pipeline_worker=None))
    saida = []

    async def push(frame, direction=D):
        saida.append(frame)
    proc.push_frame = push
    return saida


def texto(t):
    f = TTSTextFrame(t, aggregated_by="sentence")
    f.includes_inter_frame_spaces = True
    return f


def audio(n, valor=1000):
    return OutputAudioRawFrame(audio=np.full(n // 2, valor, dtype=np.int16).tobytes(), sample_rate=24000,
                               num_channels=1)


def marcado(b):
    """PCM falso de uma frase: todas as amostras com o mesmo valor, para identificar de onde veio."""
    return np.full(480, b, dtype=np.int16).tobytes()


def tts_falso(por_frase, atraso=0.0, falha_em=None):
    async def tts(frase):
        if falha_em and frase in falha_em:
            raise RuntimeError("TTS fora")
        if atraso:
            await asyncio.sleep(atraso)
        yield por_frase[frase]
    return tts


def valores(saida):
    """Valor de cada quadro de áudio que saiu, sem o marcador de fala (silêncio) que o primeiro áudio do Live gera."""
    return [int(np.frombuffer(f.audio, dtype=np.int16)[0]) for f in saida
            if isinstance(f, OutputAudioRawFrame) and np.frombuffer(f.audio, dtype=np.int16).any()]


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestStreamWhisperTts(unittest.IsolatedAsyncioTestCase):
    """stream_whisper_tts builds the request from the tts dict (voice, model, rate) and keeps style whispers."""

    def _cliente(self, chamadas):
        class Blob:
            data = b"\x01\x00" * 10
            mime_type = "audio/L16;rate=24000"

        class Resp:
            candidates = [type("C", (), {"content": type("K", (), {"parts": [type("P", (), {"inline_data": Blob})()]})()})()]

        async def stream():
            yield Resp()

        async def gerar(**kw):
            chamadas.append(kw)
            return stream()

        return type("Cl", (), {"aio": type("A", (), {"models": type("M", (), {"generate_content_stream": staticmethod(gerar)})()})()})()

    async def _rodar(self, tts, texto):
        chamadas = []
        saida = [p async for p in wm.stream_whisper_tts(self._cliente(chamadas), tts, texto)]
        self.assertTrue(saida)
        return chamadas[0]

    async def test_request_comes_from_the_dict(self):
        kw = await self._rodar({"voice": "Kore", "model": "models/m", "rate": "normal"}, "Oi")
        self.assertEqual(kw["model"], "models/m")
        voz = kw["config"].speech_config.voice_config.prebuilt_voice_config.voice_name
        self.assertEqual(voz, "Kore")
        parte = kw["contents"].parts[0]
        self.assertEqual(parte.speech_metadata.style, "whispers")
        self.assertEqual(parte.text, "Oi")

    async def test_rate_changes_the_text(self):
        kw = await self._rodar({"voice": "Kore", "model": "models/m", "rate": "slow"}, "Oi")
        self.assertEqual(kw["contents"].parts[0].text, "Fale devagar: Oi")
        kw = await self._rodar({"voice": "Kore", "model": "models/m", "rate": "fast"}, "Oi")
        self.assertEqual(kw["contents"].parts[0].text, "Fale rápido: Oi")
        self.assertEqual(kw["contents"].parts[0].speech_metadata.style, "whispers")


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestSplit(unittest.TestCase):
    def test_corta_depois_da_pontuacao_com_espaco(self):
        self.assertEqual(wm.split_sentences("Oi. Tudo bem? Sim"), (["Oi.", "Tudo bem?"], "Sim"))

    def test_sem_espaco_depois_ainda_nao_fecha(self):
        self.assertEqual(wm.split_sentences("São 5h10."), ([], "São 5h10."))

    def test_vazio(self):
        self.assertEqual(wm.split_sentences(""), ([], ""))


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestWhisperVoice(unittest.IsolatedAsyncioTestCase):
    async def test_audio_do_live_nao_passa(self):
        p = wm.WhisperVoice(tts_falso({}))
        saida = await ligar(p)
        await p.process_frame(audio(960), D)
        self.assertEqual(valores(saida), [])  # só o marcador de silêncio sai (TestMarcaDeFala)

    async def test_frases_viram_tts_em_ordem(self):
        p = wm.WhisperVoice(tts_falso({"Oi.": marcado(11), "Tudo bem?": marcado(22)}))
        saida = await ligar(p)
        parar = TTSStoppedFrame()
        for f in (texto("Oi. "), texto("Tudo bem? "), parar):
            await p.process_frame(f, D)
        await asyncio.sleep(0.2)
        self.assertEqual(valores(saida), [11, 22])
        self.assertIs(saida[-1], parar)
        self.assertEqual([type(f) for f in saida if isinstance(f, TTSTextFrame)], [TTSTextFrame] * 2)  # a transcrição segue

    async def test_resto_sem_pontuacao_vira_a_ultima_frase(self):
        p = wm.WhisperVoice(tts_falso({"Sim": marcado(7)}))
        saida = await ligar(p)
        for f in (texto("Sim"), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.2)
        self.assertEqual(valores(saida), [7])

    async def test_falha_no_meio_cai_na_reserva(self):
        p = wm.WhisperVoice(tts_falso({"Aaaaaaa.": marcado(11)}, falha_em=["Bbbbbbb."]), first_audio_timeout_s=1.0)
        saida = await ligar(p)
        await p.process_frame(audio(48000, 1000), D)
        for f in (texto("Aaaaaaa. "), texto("Bbbbbbb. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.3)
        pcm = [f for f in saida if isinstance(f, OutputAudioRawFrame) and np.frombuffer(f.audio, dtype=np.int16).any()]
        da_frase = [f for f in pcm if np.frombuffer(f.audio, dtype=np.int16)[0] == 11]
        reserva = b"".join(f.audio for f in pcm if np.frombuffer(f.audio, dtype=np.int16)[0] != 11)
        self.assertEqual(len(b"".join(f.audio for f in da_frase)), 960)  # a 1ª frase, uma vez só
        self.assertLessEqual(abs(len(reserva) - 24000), 2)
        self.assertLessEqual(abs(int(np.frombuffer(reserva, dtype=np.int16)[0]) - 251), 1)  # -12 dB de 1000
        self.assertIsInstance(saida[-1], TTSStoppedFrame)
        # o resto do turno, se o Live ainda mandar áudio, também sai baixo (turno anterior já fechado: novo turno normal)

    async def test_audio_do_live_depois_da_falha_sai_baixo(self):
        p = wm.WhisperVoice(tts_falso({}, falha_em=["Oi."]), first_audio_timeout_s=1.0)
        saida = await ligar(p)
        await p.process_frame(texto("Oi. "), D)
        await asyncio.sleep(0.2)
        await p.process_frame(audio(960, 1000), D)
        self.assertEqual(valores(saida)[-1], 251)

    async def test_timeout_do_primeiro_audio_cai_na_reserva(self):
        p = wm.WhisperVoice(tts_falso({"Oi.": marcado(11)}, atraso=5), first_audio_timeout_s=0.1)
        saida = await ligar(p)
        await p.process_frame(audio(960, 1000), D)
        for f in (texto("Oi. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.5)
        self.assertEqual(set(valores(saida)), {251})
        self.assertIsInstance(saida[-1], TTSStoppedFrame)

    async def test_sem_transcricao_o_audio_do_live_sai_baixo(self):
        p = wm.WhisperVoice(tts_falso({}))
        saida = await ligar(p)
        await p.process_frame(audio(960, 1000), D)
        await p.process_frame(TTSStoppedFrame(), D)
        await asyncio.sleep(0.2)
        self.assertEqual(set(valores(saida)), {251})

    async def test_interrupcao_cancela_tts(self):
        p = wm.WhisperVoice(tts_falso({"Oi.": marcado(11)}, atraso=0.3))
        saida = await ligar(p)
        for f in (texto("Oi. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.05)
        await p.process_frame(InterruptionFrame(), D)
        n = len(saida)
        await asyncio.sleep(0.6)
        self.assertEqual(valores(saida), [])
        self.assertEqual(len(saida), n)
        self.assertTrue(any(isinstance(f, InterruptionFrame) for f in saida))
        self.assertTrue(any(isinstance(f, TTSStoppedFrame) for f in saida))  # o fim de turno segurado segue

    async def test_turno_seguinte_nao_se_mistura_com_o_anterior(self):
        p = wm.WhisperVoice(tts_falso({"Um.": marcado(1), "Dois.": marcado(2)}, atraso=0.05))
        saida = await ligar(p)
        for f in (texto("Um. "), TTSStoppedFrame(), texto("Dois. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.5)
        self.assertEqual(valores(saida), [1, 2])


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestMarcaDeFala(unittest.IsolatedAsyncioTestCase):
    """Revisão de 20/10 (caso real 19:18, previsão do tempo): com OutputAudioRawFrame simples o transporte não vê o bot
    falando — sem BotStarted/StoppedSpeaking a Pi não recebe `ela_comecou` (a espera curta de 8 s cortou a resposta)
    e o RegistroObserver não fecha o turno (conversa fora do Logbook)."""
    async def test_audio_sai_como_tts_audio(self):
        p = wm.WhisperVoice(tts_falso({"Oi.": marcado(11)}))
        saida = await ligar(p)
        for f in (audio(960), texto("Oi. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.2)
        audios = [f for f in saida if isinstance(f, OutputAudioRawFrame)]
        self.assertTrue(audios)
        self.assertTrue(all(isinstance(f, TTSAudioRawFrame) for f in audios), [type(f).__name__ for f in audios])

    async def test_primeiro_audio_do_live_marca_a_fala_na_hora(self):
        p = wm.WhisperVoice(tts_falso({}))
        saida = await ligar(p)
        await p.process_frame(audio(960), D)
        marcas = [f for f in saida if isinstance(f, TTSAudioRawFrame)]
        self.assertEqual(len(marcas), 1)
        self.assertFalse(np.frombuffer(marcas[0].audio, dtype=np.int16).any())  # silêncio
        await p.process_frame(audio(960), D)
        self.assertEqual(len([f for f in saida if isinstance(f, TTSAudioRawFrame)]), 1)  # uma marca por turno

    async def test_reserva_sai_como_tts_audio(self):
        p = wm.WhisperVoice(tts_falso({}, falha_em={"Oi."}))
        saida = await ligar(p)
        for f in (audio(4800), texto("Oi. "), TTSStoppedFrame()):
            await p.process_frame(f, D)
        await asyncio.sleep(0.2)
        audios = [f for f in saida if isinstance(f, OutputAudioRawFrame)]
        self.assertTrue([f for f in audios if np.frombuffer(f.audio, dtype=np.int16).any()])
        self.assertTrue(all(isinstance(f, TTSAudioRawFrame) for f in audios))


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestPiSpeechTurns(unittest.IsolatedAsyncioTestCase):
    async def test_pi_speech_turns_idempotente(self):
        p = wm.PiSpeechTurns(min_audio_s=0)
        saida = await ligar(p)
        await p.started(); await p.started(); await p.stopped(); await p.stopped()
        self.assertEqual([type(f) for f in saida], [UserStartedSpeakingFrame, UserStoppedSpeakingFrame])

    async def test_speaking_follows_the_open_turn(self):
        p = wm.PiSpeechTurns(min_audio_s=0)
        await ligar(p)
        self.assertFalse(p.speaking)
        await p.started()
        self.assertTrue(p.speaking)
        await p.stopped()
        self.assertFalse(p.speaking)

    async def test_espera_o_live_ficar_pronto_e_mantem_a_ordem(self):
        pronto = [False]
        p = wm.PiSpeechTurns(ready=lambda: pronto[0], min_audio_s=0)
        saida = await ligar(p)
        await p.started(); await p.stopped()
        await asyncio.sleep(0.1)
        self.assertEqual(saida, [])
        pronto[0] = True
        await asyncio.sleep(0.2)
        self.assertEqual([type(f) for f in saida], [UserStartedSpeakingFrame, UserStoppedSpeakingFrame])


def mic(segundos):
    return InputAudioRawFrame(audio=bytes(int(16000 * 2 * segundos)), sample_rate=16000, num_channels=1)


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestJanelaComAudio(unittest.IsolatedAsyncioTestCase):
    """Revisão de 21/10 (reproduzido na bancada): activity_start + activity_end SEM áudio entre eles derruba a sessão
    do Gemini (1007 Precondition check failed). Acontecia quando a frase sussurrada acabava antes de a conexão abrir:
    a Pi mandava "começou" e "parou" juntos e o áudio ainda estava retido. O "parou" espera áudio dentro da janela."""
    async def test_fim_espera_o_audio_passar(self):
        p = wm.PiSpeechTurns()
        saida = await ligar(p)
        await p.started(); await p.stopped()
        self.assertEqual([type(f) for f in saida], [UserStartedSpeakingFrame])
        await p.process_frame(mic(0.1), D)
        self.assertNotIn(UserStoppedSpeakingFrame, [type(f) for f in saida])
        await p.process_frame(mic(0.15), D)
        self.assertEqual([type(f) for f in saida],
                         [UserStartedSpeakingFrame, InputAudioRawFrame, InputAudioRawFrame, UserStoppedSpeakingFrame])

    async def test_com_audio_suficiente_o_fim_sai_na_hora(self):
        p = wm.PiSpeechTurns()
        saida = await ligar(p)
        await p.started()
        await p.process_frame(mic(0.3), D)
        await p.stopped()
        self.assertEqual(type(saida[-1]), UserStoppedSpeakingFrame)

    async def test_nova_fala_cancela_o_fim_pendente(self):
        p = wm.PiSpeechTurns()
        saida = await ligar(p)
        await p.started(); await p.stopped(); await p.started()
        await p.process_frame(mic(0.5), D)
        self.assertNotIn(UserStoppedSpeakingFrame, [type(f) for f in saida])

    async def test_sem_audio_nenhum_o_fim_sai_depois_do_prazo(self):
        p = wm.PiSpeechTurns(stop_timeout_s=0.2)
        saida = await ligar(p)
        await p.started(); await p.stopped()
        await asyncio.sleep(0.4)
        self.assertEqual([type(f) for f in saida], [UserStartedSpeakingFrame, UserStoppedSpeakingFrame])


    async def test_window_without_audio_warning_prefix_by_mode(self):
        for preroll, esperado in (((_FakeLlm(), 1.5, 0.5), "two-beam: window without audio"),
                                  (None, "whisper: fim da fala sem")):
            p = wm.PiSpeechTurns(stop_timeout_s=0.1, preroll=preroll)
            await ligar(p)
            with _CapturaLoguru() as cap:
                await p.started(); await p.stopped()
                await asyncio.sleep(0.3)
            self.assertTrue(any(esperado in m for m in cap), (preroll, cap))


class _FakeLlm:
    _user_audio_preroll_secs = 1.5


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestPreroll(unittest.IsolatedAsyncioTestCase):
    async def test_first_turn_preroll_then_short(self):
        llm = _FakeLlm()
        p = wm.PiSpeechTurns(min_audio_s=0, preroll=(llm, 1.5, 0.5))
        await ligar(p)
        await p.started()
        self.assertEqual(llm._user_audio_preroll_secs, 1.5)
        await p.stopped()
        self.assertEqual(llm._user_audio_preroll_secs, 0.5)

    async def test_whisper_keeps_long_preroll(self):
        llm = _FakeLlm()
        p = wm.PiSpeechTurns(min_audio_s=0)  # whispers pass no preroll
        await ligar(p)
        await p.started()
        await p.stopped()
        self.assertEqual(llm._user_audio_preroll_secs, 1.5)

    def test_pipecat_preroll_attribute_exists(self):
        import inspect
        from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
        self.assertIn("self._user_audio_preroll_secs", inspect.getsource(GeminiLiveLLMService.__init__))

    def test_no_answer_logged_once_after_10s(self):
        w = wm.SemResposta(10.0, "sat-1")
        w.stopped(100.0)
        with _CapturaLoguru() as cap:
            self.assertFalse(w.verificar(105.0))
            self.assertTrue(w.verificar(110.5))
            self.assertFalse(w.verificar(120.0))
        self.assertEqual(sum("two-beam: no answer" in m for m in cap), 1)

    def test_no_answer_line_carries_the_turn_payload(self):
        w = wm.SemResposta(10.0, "sat-1")
        w.stopped(100.0, {"by": "pause", "tv_runs": 2})
        with _CapturaLoguru() as cap:
            w.verificar(111.0)
        self.assertTrue(any("twoBeam={'by': 'pause', 'tv_runs': 2}" in m for m in cap), cap)
        w.stopped(200.0); w.respondeu()
        self.assertFalse(w.verificar(230.0))


class _CapturaLoguru:
    def __enter__(self):
        from loguru import logger
        self.msgs = []
        self._id = logger.add(lambda m: self.msgs.append(str(m)), level="WARNING")
        return self.msgs

    def __exit__(self, *a):
        from loguru import logger
        logger.remove(self._id)


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestSemRespostaESink(unittest.TestCase):
    def test_sem_resposta_ignores_dropped_turn(self):
        s = wm.SemResposta(10.0, "sat-aaaaaa")
        s.stopped(0.0)
        self.assertFalse(s.verificar(11.0, ignorar=lambda: True))
        s.stopped(0.0)
        self.assertTrue(s.verificar(11.0, ignorar=lambda: False))



class FakeLLM:
    """The audio side of Pipecat's GeminiLiveLLMService with the server VAD off (_send_user_audio and the speaking
    handlers): audio is dropped until ready; outside a turn only a rolling pre-roll survives."""

    def __init__(self):
        self.ready = False
        self._user_audio_preroll_secs = 1.5
        self.window, self.preroll = bytearray(), bytearray()
        self.speaking = False
        self.out = []

    @property
    def preroll_secs(self):
        return self._user_audio_preroll_secs

    async def push(self, frame, direction=None):
        self.out.append(frame)
        if isinstance(frame, UserStartedSpeakingFrame):
            self.speaking = True
            if self.ready:
                self.window += self.preroll
                self.preroll = bytearray()
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self.speaking = False
            self.preroll = bytearray()
        elif isinstance(frame, InputAudioRawFrame) and self.ready:
            if self.speaking:
                self.window += frame.audio
            else:
                self.preroll += frame.audio
                n = int(frame.sample_rate * frame.num_channels * 2 * self._user_audio_preroll_secs)
                self.preroll = self.preroll[-n:]


def numbered_frames(n=100):
    """20 ms frames of 16 kHz mono, each one with its own byte value."""
    return [InputAudioRawFrame(audio=bytes([i % 255 + 1]) * 640, sample_rate=16000, num_channels=1) for i in range(n)]


def joined(frames):
    return b"".join(f.audio for f in frames)


def audio_of(out):
    return [f for f in out if isinstance(f, InputAudioRawFrame)]


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class HeldAudioInTurnTest(unittest.IsolatedAsyncioTestCase):
    """08/12: what is said before the model is ready reached it outside a turn, where only the pre-roll survives."""

    async def mount(self, preroll=True, **kw):
        llm = FakeLLM()
        p = wm.PiSpeechTurns(ready=lambda: llm.ready, preroll=(llm, 1.5, 0.5) if preroll else None,
                             widen_preroll=lambda s: setattr(llm, "_user_audio_preroll_secs", s), **kw)
        await ligar(p)
        p.push_frame = llm.push
        return p, llm

    async def feed(self, p, frames):
        for f in frames:
            await p.process_frame(f, D)

    async def become_ready(self, llm):
        llm.ready = True
        await asyncio.sleep(0.2)

    def assert_start_between(self, llm, before, after):
        at = [type(f) for f in llm.out].index(UserStartedSpeakingFrame)
        self.assertEqual(joined(llm.out[:at]), joined(before))
        self.assertEqual(joined(audio_of(llm.out[at:])), joined(after))

    async def test_start_before_ready_sends_all_held_audio_inside_the_window(self):
        p, llm = await self.mount()
        frames = numbered_frames()
        await p.started()
        await self.feed(p, frames)
        await self.become_ready(llm)
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertIsInstance(llm.out[0], UserStartedSpeakingFrame)
        self.assertEqual(llm.preroll_secs, 1.5)

    async def test_start_and_stop_before_ready(self):
        p, llm = await self.mount()
        frames = numbered_frames()
        await p.started()
        await self.feed(p, frames)
        await p.stopped()
        self.assertEqual(llm.preroll_secs, 1.5)  # not on receipt of the stop
        await self.become_ready(llm)
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertIsInstance(llm.out[0], UserStartedSpeakingFrame)
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)
        self.assertEqual(llm.preroll_secs, 0.5)

    async def test_start_after_a_pending_stop_cancels_it(self):
        p, llm = await self.mount()
        await p.started()
        await self.feed(p, numbered_frames(50))
        await p.stopped()
        await p.started()
        await self.become_ready(llm)
        self.assertEqual([type(f) for f in llm.out if not isinstance(f, InputAudioRawFrame)],
                         [UserStartedSpeakingFrame])

    async def test_short_held_turn_still_waits_for_audio_before_the_stop(self):
        p, llm = await self.mount()
        await p.started()
        await self.feed(p, numbered_frames(5))  # 0.1 s: start + stop now would break the Gemini session (1007)
        await p.stopped()
        await self.become_ready(llm)
        self.assertNotIn(UserStoppedSpeakingFrame, [type(f) for f in llm.out])
        self.assertEqual(llm.preroll_secs, 1.5)
        await self.feed(p, numbered_frames(5))
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)
        self.assertEqual(llm.preroll_secs, 0.5)

    async def test_start_after_ready_recovers_held_audio(self):
        p, llm = await self.mount()
        frames = numbered_frames()
        await self.feed(p, frames)
        await self.become_ready(llm)
        await p.started()
        self.assertEqual(bytes(llm.window), joined(frames))

    async def test_live_frames_before_a_late_start_lose_nothing(self):
        p, llm = await self.mount()
        frames = numbered_frames(160)
        await self.feed(p, frames[:100])
        await self.become_ready(llm)
        await self.feed(p, frames[100:150])  # 1 s of live audio before the Pi reports the speech
        self.assertEqual(llm.out, [])
        await p.started()
        await self.feed(p, frames[150:])
        self.assert_start_between(llm, frames[:150], frames[150:])
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertEqual(joined(audio_of(llm.out)), joined(frames))  # once, in order

    async def test_widened_preroll_keeps_whole_samples(self):
        # 4.02 s: int(32000 * (128640 / 32000)) is 128639, which would shift every sample by one byte
        p, llm = await self.mount()
        frames = numbered_frames(201)
        await self.feed(p, frames)
        await self.become_ready(llm)
        await p.started()
        self.assertEqual(bytes(llm.window), joined(frames))

    async def test_late_start_and_stop_together_keep_the_long_preroll_until_the_stop_goes_out(self):
        # the Pi sends both at once when the phrase ended while it was still connecting
        p, llm = await self.mount()
        frames = numbered_frames(110)
        await self.feed(p, frames[:100])
        await self.become_ready(llm)
        await p.started()
        await p.stopped()
        self.assertAlmostEqual(llm.preroll_secs, 2.0, places=3)
        await self.feed(p, frames[100:])
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertEqual(llm.preroll_secs, 0.5)

    async def test_late_start_while_reconnecting_keeps_the_order(self):
        p, llm = await self.mount()
        frames = numbered_frames(130)
        await self.feed(p, frames[:100])
        await self.become_ready(llm)
        llm.ready = False
        await p.started()
        await self.feed(p, frames[100:])
        self.assertEqual(llm.out, [])
        await self.become_ready(llm)
        self.assert_start_between(llm, frames[:100], frames[100:])
        self.assertEqual(bytes(llm.window), joined(frames))

    async def test_held_audio_beyond_the_cap_drops_the_oldest(self):
        p, llm = await self.mount()
        frames = numbered_frames(600)  # the retention keeps 500
        await self.feed(p, frames[:300])
        await self.become_ready(llm)
        await self.feed(p, frames[300:])
        await p.started()
        self.assertEqual(bytes(llm.window), joined(frames[-500:]))
        self.assertEqual(joined(audio_of(llm.out)), joined(frames[-500:]))

    async def test_stop_without_start_releases_nothing(self):
        p, llm = await self.mount()
        frames = numbered_frames()
        await self.feed(p, frames)
        await p.stopped()
        await self.become_ready(llm)
        await p.stopped()
        self.assertEqual(llm.out, [])
        self.assertEqual(llm.preroll_secs, 1.5)
        await p.started()
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertNotIn(UserStoppedSpeakingFrame, [type(f) for f in llm.out])

    async def test_whisper_only_restores_the_preroll_on_the_first_stop(self):
        p, llm = await self.mount(preroll=False)
        frames = numbered_frames(120)
        await self.feed(p, frames[:100])
        await self.become_ready(llm)
        await p.started()
        self.assertAlmostEqual(llm.preroll_secs, 2.0, places=3)
        await self.feed(p, frames[100:])
        await p.stopped()
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertEqual(llm.preroll_secs, 1.5)

    async def test_ready_with_nothing_held_passes_audio_at_once(self):
        p, llm = await self.mount()
        llm.ready = True
        frames = numbered_frames(3)
        await self.feed(p, frames)
        self.assertEqual(joined(audio_of(llm.out)), joined(frames))

    async def test_reconnect_between_ready_and_the_late_start(self):
        p, llm = await self.mount(ready_timeout_s=0.1)
        frames = numbered_frames()
        await self.feed(p, frames[:50])
        await self.become_ready(llm)
        llm.ready = False  # reconnecting: the watcher must not release just because no start came
        await self.feed(p, frames[50:])
        await asyncio.sleep(0.3)
        self.assertEqual(llm.out, [])
        llm.ready = True
        await p.started()
        self.assertEqual(bytes(llm.window), joined(frames))

    async def test_never_ready_with_start_and_stop_releases_in_order(self):
        p, llm = await self.mount(ready_timeout_s=0.1)
        frames = numbered_frames()
        before = asyncio.all_tasks()
        await p.started()
        await self.feed(p, frames)
        await p.stopped()
        self.assertEqual(llm.out, [])
        await asyncio.sleep(0.4)
        self.assertIsInstance(llm.out[0], UserStartedSpeakingFrame)
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)
        self.assertEqual(joined(llm.out[1:-1]), joined(frames))
        self.assertEqual([t for t in asyncio.all_tasks() - before if not t.done()], [])

    async def test_a_failing_watcher_is_logged(self):
        def ready():
            if asyncio.current_task() is p._watcher:
                raise RuntimeError("boom")
            return False

        p = wm.PiSpeechTurns(ready=ready)
        await ligar(p)
        with _CapturaLoguru() as cap:
            await p.process_frame(numbered_frames(1)[0], D)
            await asyncio.sleep(0.1)
        self.assertTrue(any("the ready watcher failed" in m and "boom" in m for m in cap), cap)

    async def test_live_frame_right_after_ready_does_not_overtake_the_held_ones(self):
        p, llm = await self.mount()
        frames = numbered_frames()
        await p.started()
        await self.feed(p, frames[:99])
        llm.ready = True  # the watcher has not run yet
        await self.feed(p, frames[99:])
        self.assertEqual(bytes(llm.window), joined(frames))
        await asyncio.sleep(0.2)
        self.assertEqual(bytes(llm.window), joined(frames))  # released once

    async def test_never_ready_releases_after_timeout(self):
        p, llm = await self.mount(ready_timeout_s=0.1)
        frames = numbered_frames()
        before = asyncio.all_tasks()
        await self.feed(p, frames)
        self.assertEqual(audio_of(llm.out), [])
        await asyncio.sleep(0.4)
        self.assertEqual(joined(audio_of(llm.out)), joined(frames))
        self.assertEqual([t for t in asyncio.all_tasks() - before if not t.done()], [])

    async def test_cancel_frame_stops_the_watcher(self):
        p, llm = await self.mount()
        before = asyncio.all_tasks()
        await self.feed(p, numbered_frames(3))
        watcher = p._watcher
        await p.process_frame(CancelFrame(), D)
        await asyncio.sleep(0.05)
        self.assertTrue(watcher.done())
        self.assertEqual(audio_of(llm.out), [])

    async def test_second_turn_after_ready_behaves_as_today(self):
        p, llm = await self.mount()
        await p.started()
        await self.feed(p, numbered_frames(20))
        await p.stopped()
        await self.become_ready(llm)
        del llm.out[:]
        await p.started()
        self.assertIsInstance(llm.out[-1], UserStartedSpeakingFrame)
        await self.feed(p, numbered_frames(20))
        self.assertEqual(len(audio_of(llm.out)), 20)
        await p.stopped()
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)

    async def mount_with_gate(self, scored=None):
        for state in (vg._FILAS_FO, vg._FO_ATIVO, vg._DRENANDO, vg._INDISP):
            state.clear()

        async def score(sat_id, pcm):
            if scored is not None:
                scored.append(bytes(pcm))
            return {"available": True, "score": 0.9, "best": "ana", "threshold": 0.47}

        async def nothing(*a):
            return True

        class Store:
            def gravar(self, *a):
                pass

        llm = FakeLLM()
        gate = vg.PortaoDeVoz("sat-aaaaaa", score, nothing, lambda rec, n: None, Store(), nothing)
        await ligar(gate)
        gate.push_frame = llm.push
        p = wm.PiSpeechTurns(ready=lambda: llm.ready, preroll=(llm, 1.5, 0.5),
                             widen_preroll=lambda s: setattr(llm, "_user_audio_preroll_secs", s))
        await ligar(p)
        p.push_frame = gate.process_frame
        return p, llm

    def assert_one_whole_turn(self, llm, frames):
        self.assertEqual(bytes(llm.window), joined(frames))
        self.assertEqual(joined(audio_of(llm.out)), joined(frames))  # once, in order
        self.assertIsInstance(llm.out[-1], UserStoppedSpeakingFrame)

    async def test_held_turn_goes_through_the_voice_gate(self):
        p, llm = await self.mount_with_gate()
        frames = numbered_frames()
        await p.started()
        await self.feed(p, frames)
        await p.stopped()
        await self.become_ready(llm)
        self.assert_one_whole_turn(llm, frames)
        self.assertIsInstance(llm.out[0], UserStartedSpeakingFrame)

    async def test_start_after_ready_goes_through_the_voice_gate(self):
        p, llm = await self.mount_with_gate()
        frames = numbered_frames(110)
        await self.feed(p, frames[:100])
        await self.become_ready(llm)
        await p.started()
        await self.feed(p, frames[100:])
        await p.stopped()
        await asyncio.sleep(0.2)
        self.assert_one_whole_turn(llm, frames)


    async def test_audio_before_a_late_start_is_not_part_of_the_gates_first_turn(self):
        scored = []
        p, llm = await self.mount_with_gate(scored)
        frames = numbered_frames(400)  # 6 s of pause after the wake word, then a 2 s command
        await self.feed(p, frames[:300])
        await self.become_ready(llm)
        await p.started()
        await self.feed(p, frames[300:])
        await p.stopped()
        await asyncio.sleep(0.2)
        self.assertTrue(scored)
        for pcm in scored:  # every window the gate judged is made of audio from the start on
            self.assertTrue(joined(frames[300:]).startswith(pcm), (len(pcm), pcm[:1]))
        self.assert_one_whole_turn(llm, frames)


class HeldAudioWiringTest(unittest.TestCase):
    """bot.py does not boot in tests: the wiring is checked in the source."""

    def test_only_pi_speech_turns_holds_audio_in_pi_driven_sessions(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("SeguraAudioAteGemini(llm, ativo=not turnos_pi_ativos)", src)
        self.assertIn('widen_preroll=lambda s: setattr(llm, "_user_audio_preroll_secs", s)', src)


if __name__ == "__main__":
    unittest.main()
