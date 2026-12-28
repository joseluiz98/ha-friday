"""Modo sussurro da voz (spec 2026-10-20 D7-D9): turnos dirigidos pela Pi e resposta pelo TTS sussurrado.

Conversa sussurrada: o Gemini Live roda sem a detecção de atividade do servidor (a Pi avisa início e fim da fala,
PiSpeechTurns) e o áudio dele é trocado, frase a frase, pelo do TTS `gemini-3.8-flash-tts` com `style: whispers`
(WhisperVoice). Se o TTS falha ou demora, o resto do turno sai pelo áudio do próprio Live, mais baixo.
"""
import asyncio
import re
import time

import numpy as np
from loguru import logger
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    TTSAudioRawFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from retencao import RetencaoDeAudio

TTS_RATE = 24000
CHUNK_BYTES = TTS_RATE * 2 // 50  # 20 ms de PCM 16 bits mono
_FIM_DE_FRASE = re.compile(r"[.!?…]+\s")


def split_sentences(buffer: str):
    """Corta o texto depois de `.`, `!`, `?` ou `…` seguidos de espaço. Devolve (frases completas, resto)."""
    frases, ini = [], 0
    for m in _FIM_DE_FRASE.finditer(buffer):
        frase = buffer[ini:m.end()].strip()
        if frase:
            frases.append(frase)
        ini = m.end()
    return frases, buffer[ini:]


def _rate_do_mime(mime: str, padrao: int = TTS_RATE) -> int:
    m = re.search(r"rate=(\d+)", mime or "")
    return int(m.group(1)) if m else padrao


def _reamostrar(pcm: bytes, de: int, para: int = TTS_RATE) -> bytes:
    from anuncios import reamostrar
    return reamostrar(pcm, de, para)


async def stream_whisper_tts(client, tts: dict, text: str):
    """PCM 24 kHz mono S16LE da frase sussurrada, em pedaços, conforme o TTS entrega (1º áudio em ~0,8 s, P4).
    `tts` = voice_settings.tts(): voz, modelo e ritmo vêm da fonte única."""
    from google.genai import types
    import voice_settings
    voice = tts["voice"]
    stream = await client.aio.models.generate_content_stream(
        model=tts["model"],
        contents=types.Content(role="user", parts=[types.Part(
            text=text,
            speech_metadata=types.SpeechMetadata(
                style=voice_settings.tts_style(tts.get("rate", "normal"), "whispers")))]),
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))))
    sobra = b""
    async for resp in stream:
        for cand in (getattr(resp, "candidates", None) or []):
            for part in (getattr(getattr(cand, "content", None), "parts", None) or []):
                blob = getattr(part, "inline_data", None)
                if not blob or not blob.data:
                    continue
                dados = sobra + blob.data
                sobra = dados[len(dados) // 2 * 2:]
                dados = dados[:len(dados) // 2 * 2]
                if dados:
                    yield _reamostrar(dados, _rate_do_mime(blob.mime_type))


class SemResposta:
    """Two-beam traceability: after `stopped()` the model should answer (speech or tool call) within `prazo_s`.
    Pure: feed `stopped(t)`, `respondeu()`, and poll `verificar(t)`; logs `two-beam: no answer` once per turn."""

    def __init__(self, prazo_s=10.0, sat_id=None):
        self.prazo_s, self._sat_id = prazo_s, sat_id
        self._desde, self._payload = None, None

    def stopped(self, agora: float, payload=None):
        self._desde, self._payload = agora, payload

    def respondeu(self):
        self._desde = None

    def verificar(self, agora: float, ignorar=lambda: False) -> bool:
        """`ignorar()` = o turno não deveria ter sido respondido (o portão de voz descartou): não loga."""
        if self._desde is None or agora - self._desde < self.prazo_s:
            return False
        self._desde = None  # once per turn
        if ignorar():
            return False
        logger.warning(f"two-beam: no answer {self.prazo_s:.0f}s after the end of speech (sat={self._sat_id}) twoBeam={self._payload}")
        return True


class PiSpeechTurns(FrameProcessor):
    """D7: transforma `speech_started`/`speech_stopped` da Pi em UserStarted/StoppedSpeakingFrame, para baixo, rumo ao
    Gemini Live (que então manda activity_start/activity_end). Idempotente. Com `ready`, espera o Live ficar pronto
    (antes disso ele não manda activity_start e o áudio ficaria sem janela).

    08/12: até o Live ficar pronto pela primeira vez, o áudio de entrada também fica aqui, e os sinais da Pi só são
    anotados. Na liberação sai, nesta ordem: início (se houve), áudio guardado, fim (se pendente) — o que foi dito
    antes de pronto cai dentro da janela do turno. Se algo foi guardado e o início ainda não veio, a retenção segue
    (com o áudio ao vivo, até o teto dela) até o primeiro início: o preroll do Live é móvel e perderia o começo.
    Nesse início tardio o preroll é alargado (`widen_preroll`) e o áudio de antes sai ANTES do quadro de início: o
    portão de voz não o conta no turno (contado, cortava o comando aos 6 s) e o Live o manda dentro da janela."""

    def __init__(self, ready=None, ready_timeout_s=10.0, min_audio_s=0.2, stop_timeout_s=3.0, preroll=None,
                 sat_id=None, widen_preroll=None):
        super().__init__()
        # `preroll` = (llm, first_s, after_s): after the first stop the Live preroll drops to `after_s` (pi_turns)
        self._preroll, self._sat_id, self._ja_parou = preroll, sat_id, False
        # retenção até o primeiro "pronto" (ou o primeiro início, se há áudio guardado); a trava mantém a ordem entre
        # o guardado, o ao vivo e os sinais
        self._widen_preroll, self._widened = widen_preroll, False
        self._released = False
        self._held = RetencaoDeAudio()
        self._has_held_audio = self._was_ready = False
        self._held_start = self._held_stop = False
        self._late_start, self._frames_after_start = False, 0  # início anotado com o Live já tendo estado pronto
        self._watcher = None
        self._lock = asyncio.Lock()
        self._ready, self._timeout = ready or (lambda: True), ready_timeout_s
        self._falando = False
        self._cadeia = None
        # 21/10 (reproduzido na bancada): activity_start + activity_end sem áudio entre eles = 1007 "Precondition check
        # failed" e a sessão do Gemini morre. O fim só sai depois de `min_audio_s` de áudio dentro da janela.
        self._min_bytes = int(16000 * 2 * min_audio_s)
        self._stop_timeout = stop_timeout_s
        self._bytes_na_janela = 0
        self._fim_pendente = None  # tarefa do prazo de segurança

    @property
    def speaking(self) -> bool:
        """True while a turn of the Pi is open towards Gemini."""
        return self._falando

    async def _emitir(self, falando: bool):
        if not falando and self._falando and self._bytes_na_janela < self._min_bytes:
            if self._fim_pendente is None:
                self._fim_pendente = asyncio.get_running_loop().create_task(self._fim_por_prazo())
            return
        await self._trocar(falando)

    async def _trocar(self, falando: bool):
        if self._fim_pendente is not None and not falando:
            tarefa, self._fim_pendente = self._fim_pendente, None
            if tarefa is not asyncio.current_task():
                tarefa.cancel()
        if falando and self._fim_pendente is not None:  # falou de novo antes de o fim sair: o fim some
            self._fim_pendente.cancel()
            self._fim_pendente = None
        if falando == self._falando:
            return
        self._falando = falando
        if falando:
            self._bytes_na_janela = 0
        await self.push_frame(UserStartedSpeakingFrame() if falando else UserStoppedSpeakingFrame(),
                              FrameDirection.DOWNSTREAM)
        if not falando and not self._ja_parou:  # o primeiro fim saiu de fato: o preroll volta a ser curto
            self._ja_parou = True
            if self._preroll:
                llm, _primeiro, depois = self._preroll
                llm._user_audio_preroll_secs = depois
            elif self._widened:
                self._widen_preroll(1.5)

    async def _fim_por_prazo(self):
        await asyncio.sleep(self._stop_timeout)
        prefixo = "two-beam: window without audio" if self._preroll else "whisper: fim da fala sem áudio na janela"
        logger.warning(f"{prefixo}; enviando assim mesmo (sat={self._sat_id})")
        await self._trocar(False)

    async def _depois_de_pronto(self, anterior, falando):
        if anterior is not None:
            await asyncio.gather(anterior, return_exceptions=True)
        fim = time.monotonic() + self._timeout
        while not self._ready() and time.monotonic() < fim:
            await asyncio.sleep(0.05)
        await self._emitir(falando)

    async def _pedir(self, falando: bool):
        pendente = self._cadeia is not None and not self._cadeia.done()
        if self._ready() and not pendente:
            await self._emitir(falando)
            return
        self._cadeia = asyncio.get_running_loop().create_task(
            self._depois_de_pronto(self._cadeia if pendente else None, falando))

    # ---- retenção até o primeiro "pronto" (todas as chamadas com a trava)
    def _can_release(self) -> bool:
        """Com o Live pronto: solta se há um início anotado ou se nenhum áudio ficou guardado."""
        return self._held_start or not self._has_held_audio

    async def _release_if_ready(self):
        if self._ready():
            self._was_ready = True
            if self._can_release():
                await self._release()
        elif self._watcher is None or self._watcher.done():
            self._watcher = asyncio.get_running_loop().create_task(self._watch())
            self._watcher.add_done_callback(self._log_watcher)

    def _log_watcher(self, task):
        if not task.cancelled() and task.exception() is not None:
            logger.opt(exception=task.exception()).error(f"pi turns: the ready watcher failed (sat={self._sat_id})")

    async def _watch(self):
        fim = time.monotonic() + self._timeout
        while not self._ready() and time.monotonic() < fim:
            await asyncio.sleep(0.05)
        async with self._lock:
            if self._released:
                return
            if self._ready():
                self._was_ready = True
                if self._can_release():
                    await self._release()
            elif self._held_start or not self._was_ready:  # já esteve pronto e sem início: segue guardando
                logger.warning(f"pi turns: model not ready after {self._timeout:.0f}s; releasing the held audio "
                               f"(sat={self._sat_id})")
                await self._release()

    def _stop_watcher(self):
        if self._watcher is not None and self._watcher is not asyncio.current_task():
            self._watcher.cancel()

    async def _release(self):
        self._released = True
        self._stop_watcher()
        quadros = self._held.liberar_se_pronto(True)
        if self._held_start:
            if self._late_start:
                corte = len(quadros) - min(self._frames_after_start, len(quadros))
                await self._send_as_preroll(quadros[:corte])
                quadros = quadros[corte:]
            await self._trocar(True)
        for q in quadros:
            await self._passar(q, FrameDirection.DOWNSTREAM)
        if self._held_stop:
            await self._emitir(False)

    async def _send_as_preroll(self, quadros):
        """O áudio de antes de um início tardio sai sem turno aberto, com o preroll do Live do tamanho dele."""
        if not quadros:
            return
        if self._widen_preroll:
            segundos = sum(len(q.audio) / (q.sample_rate * q.num_channels * 2) for q in quadros)
            # o Pipecat corta em int(bytes_por_segundo * s): sem a folga, o arredondamento pode tirar 1 byte e
            # desalinhar todas as amostras
            self._widen_preroll(max(1.5, segundos + 1e-6))
            self._widened = True
        for q in quadros:
            await self._passar(q, FrameDirection.DOWNSTREAM)

    async def _signal(self, falando: bool):
        async with self._lock:
            if not self._released:
                if falando:
                    if not self._held_start:
                        self._late_start = self._was_ready or self._ready()
                    self._held_start, self._held_stop = True, False  # falou de novo: o fim pendente some
                else:
                    self._held_stop = True
                await self._release_if_ready()
                return
        await self._pedir(falando)

    async def started(self):
        await self._signal(True)

    async def stopped(self):
        await self._signal(False)

    async def _passar(self, frame: Frame, direction: FrameDirection):
        await self.push_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame) and direction == FrameDirection.DOWNSTREAM and self._falando:
            self._bytes_na_janela += len(frame.audio)
            if self._fim_pendente is not None and self._bytes_na_janela >= self._min_bytes:
                await self._trocar(False)  # depois do áudio: o Live recebe o áudio antes do activity_end

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame) and direction == FrameDirection.DOWNSTREAM:
            async with self._lock:
                if not self._released and not self._held_start and not self._has_held_audio and self._ready():
                    self._released = True  # pronto sem nada guardado: o áudio passa, como sempre
                    self._stop_watcher()
                if self._released:
                    await self._passar(frame, direction)
                else:
                    self._held.entrar(frame, False)
                    self._has_held_audio = True
                    if self._held_start:
                        self._frames_after_start += 1
                    await self._release_if_ready()
            return
        if isinstance(frame, (EndFrame, CancelFrame)):
            self._stop_watcher()
        await self.push_frame(frame, direction)


class _Turno:
    def __init__(self, anterior):
        self.live = bytearray()   # áudio do Live deste turno (descartado, salvo na reserva)
        self.recebido = 0         # caracteres de transcrição recebidos
        self.enfileirado = 0      # caracteres cobertos pelas frases já enfileiradas
        self.falado = 0           # caracteres cobertos pelo que o TTS já falou
        self.pendente = ""
        self.fila = asyncio.Queue()
        self.fim = None           # TTSStoppedFrame segurado até a fila esvaziar
        self.reserva = False
        self.tarefa = None
        self.anterior = anterior  # tarefa do turno anterior: os áudios nunca se misturam
        self.frases_ok = 0
        self.marcou = False       # já avisou o transporte de que ela está falando (revisão 20/10)


class WhisperVoice(FrameProcessor):
    """D8/D9: troca o áudio do Live pelo TTS sussurrado, frase a frase, com reserva no áudio do Live.
    `tts(texto)` devolve um iterador assíncrono de PCM 24 kHz mono S16LE."""

    def __init__(self, tts, first_audio_timeout_s=3.0, fallback_gain_db=-12.0):
        super().__init__()
        self._tts, self._timeout = tts, first_audio_timeout_s
        self._ganho = 10 ** (fallback_gain_db / 20.0)
        self._lock = asyncio.Lock()
        self._turno = _Turno(None)
        self._tarefas = []
        self._fins = []  # TTSStoppedFrame segurados

    # ---- saída
    def _com_ganho(self, pcm: bytes) -> bytes:
        x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) * self._ganho
        return np.clip(np.rint(x), -32768, 32767).astype(np.int16).tobytes()

    async def _empurrar_audio(self, pcm, rate=TTS_RATE, canais=1):
        for i in range(0, len(pcm), CHUNK_BYTES):
            # TTSAudioRawFrame (revisão 20/10): só com ele o transporte vê o bot falando (BotStarted/StoppedSpeaking →
            # `ela_comecou` na Pi e o turno no Logbook); o fim vem do TTSStoppedFrame, não das pausas entre frases
            await self.push_frame(TTSAudioRawFrame(audio=pcm[i:i + CHUNK_BYTES], sample_rate=rate,
                                                   num_channels=canais), FrameDirection.DOWNSTREAM)

    async def _entrar_na_reserva(self, t, motivo):
        """Com o lock: o que o TTS ainda não falou sai pelo áudio do Live, com ganho menor."""
        if t.reserva:
            return
        t.reserva = True
        logger.warning(f"whisper: reserva ({motivo})")
        total = len(t.live)
        corte = int(total * t.falado / t.recebido) // 2 * 2 if t.recebido else 0
        resto = bytes(t.live[min(corte, total):])
        t.live = bytearray()
        if resto:
            await self._empurrar_audio(self._com_ganho(resto))

    # ---- tarefa do turno
    async def _falar_frase(self, t, n, frase, cobertura):
        t0 = time.monotonic()
        agen = self._tts(frase)
        try:
            try:
                pedaco = await asyncio.wait_for(agen.__anext__(), timeout=self._timeout)
            except StopAsyncIteration:
                raise RuntimeError("o TTS não devolveu áudio") from None
            logger.info(f"whisper: frase {n} 1º áudio {int((time.monotonic() - t0) * 1000)} ms")
            primeiro = True
            while True:
                async with self._lock:
                    if t.reserva:
                        return
                    await self._empurrar_audio(pedaco)
                if primeiro:
                    t.falado, primeiro = cobertura, False  # a parte falada nunca se repete na reserva
                try:
                    pedaco = await asyncio.wait_for(agen.__anext__(), timeout=self._timeout * 3)
                except StopAsyncIteration:
                    break
        finally:
            aclose = getattr(agen, "aclose", None)
            if aclose:
                try:
                    await aclose()
                except Exception:  # noqa: BLE001
                    pass

    async def _trabalhar(self, t):
        if t.anterior is not None:
            await asyncio.gather(t.anterior, return_exceptions=True)
        n = 0
        while True:
            item = await t.fila.get()
            if item is None:
                break
            if t.reserva:
                continue
            n += 1
            try:
                await self._falar_frase(t, n, *item)
                t.frases_ok += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                motivo = "1º áudio lento" if isinstance(e, asyncio.TimeoutError) else f"{type(e).__name__}: {e}"
                async with self._lock:
                    await self._entrar_na_reserva(t, motivo)
        if not t.reserva and t.frases_ok == 0 and t.live:  # o Live falou sem texto para o TTS: melhor baixo que mudo
            async with self._lock:
                await self._entrar_na_reserva(t, "sem transcrição")
        if t.fim is not None:
            fim, t.fim = t.fim, None
            if fim in self._fins:
                self._fins.remove(fim)
            await self.push_frame(fim, FrameDirection.DOWNSTREAM)

    def _iniciar(self, t):
        if t.tarefa is None:
            self._tarefas = [x for x in self._tarefas if not x.done()]
            t.tarefa = asyncio.get_running_loop().create_task(self._trabalhar(t))
            self._tarefas.append(t.tarefa)

    def _enfileirar(self, t, frases, cobertura):
        for i, f in enumerate(frases):
            t.enfileirado = cobertura if i == len(frases) - 1 else t.enfileirado + len(f) + 1
            t.fila.put_nowait((f, t.enfileirado))
        if frases:
            self._iniciar(t)

    # ---- quadros
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if direction != FrameDirection.DOWNSTREAM:
            await self.push_frame(frame, direction)
            return
        t = self._turno
        if isinstance(frame, OutputAudioRawFrame):
            if not t.marcou:
                # revisão 20/10: o Live começou a responder; marca a fala já (20 ms de silêncio), como no modo normal,
                # para a espera curta da Pi não correr enquanto o TTS alcança o Live (19:18: cortou a previsão)
                t.marcou = True
                async with self._lock:
                    await self._empurrar_audio(bytes(CHUNK_BYTES))
            if t.reserva:
                async with self._lock:
                    await self._empurrar_audio(self._com_ganho(frame.audio), frame.sample_rate, frame.num_channels)
            else:
                t.live.extend(frame.audio)
        elif isinstance(frame, TTSTextFrame):
            await self.push_frame(frame, direction)
            texto = frame.text or ""
            t.recebido += len(texto)
            frases, t.pendente = split_sentences(t.pendente + texto)
            self._enfileirar(t, frases, t.recebido - len(t.pendente))
        elif isinstance(frame, TTSStoppedFrame):
            resto, t.pendente = t.pendente.strip(), ""
            if resto:
                self._enfileirar(t, [resto], t.recebido)
            t.fim = frame
            self._fins.append(frame)
            self._iniciar(t)
            t.fila.put_nowait(None)
            self._turno = _Turno(t.tarefa)
        elif isinstance(frame, InterruptionFrame):
            await self._cancelar()
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)

    async def _cancelar(self):
        """A pessoa falou por cima: nada mais do TTS sai; os quadros de fim de turno segurados seguem."""
        tarefas, self._tarefas = self._tarefas, []
        for tarefa in tarefas:
            tarefa.cancel()
        if tarefas:
            await asyncio.gather(*tarefas, return_exceptions=True)
        fins, self._fins = self._fins, []
        self._turno = _Turno(None)
        for fim in fins:
            await self.push_frame(fim, FrameDirection.DOWNSTREAM)
