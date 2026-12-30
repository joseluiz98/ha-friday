"""Anúncios nos satélites (spec 2026-11-20 satellite announcements, Flow 4): POST /announce do bot.

Texto fixo → TTS do Gemini (voz, modelo e ritmo da fonte única `voice_settings.tts`) → WAV 48 kHz estéreo (cache por
sha256 de voz+modelo+ritmo+texto) → todos os satélites pedidos, em paralelo, no IP do cabo e depois no do Wi-Fi.
A resposta sai em até 18 s do pedido; quem não respondeu (conexão recusada/prazo/ainda enviando) fica `retrying` e o bot tenta de novo a cada 15 s por até 300 s.
Com dois ou mais satélites de player ligado, campainha + fala saem num stream só (announce_stream.py, spec 2026-12-23
§7): um anúncio em sincronia por vez, e o satélite que responde `ready` espera o som pelo stream.
Lógica com IO injetado (deps): roda sem Pipecat e sem rede (test_anuncios.py); quem liga isto ao servidor é o bot.py."""
import asyncio
import hashlib
import io
import logging
import os
import re
import secrets
import tempfile
import time
import wave

import tts_saude

MAX_TEXTO = 500
TTS_TIMEOUT_S = 15.0
RETRY_CADA_S = 15.0
RETRY_ATE_S = 300.0
PRIMEIRA_RODADA_S = 18.0  # a resposta sai até aqui (a integração espera 30 s); o que faltar segue em segundo plano
CACHE_LIMITE = 100
CACHE_VERSAO = "v2"  # v1 entries hold WAV headers played as audio (click/hiss); never served again
RESPOSTAS_DA_PI = ("playing", "queued", "do_not_disturb", "expired")
# An old satellite (before the X-Announcement-Answers header) answers in Portuguese: translated in _enviar_uma.
OLD_ANSWERS = {"vou_tocar": "playing", "na_fila": "queued", "calado": "do_not_disturb", "expirado": "expired",
               "pronto": "ready"}
JANELA_INICIO_S = 1.5  # depois do primeiro "ready", quanto o stream ainda espera pelos outros
PRONTO_VALE_S = 3.0  # o satélite espera o stream por 4 s: um "ready" mais velho não entra
ESPERA_PRONTO_S = 4.0  # depois disto o satélite desiste do stream e toca o arquivo dele
MARGEM_LARGADA_S = 0.1  # quando a largada sai no fim do orçamento, a resposta ainda a registra
ORDEM_MAX_S = 300.0  # quem esperou a vez mais que isto, contado do pedido, expira
LARGADA_MAX_S = 8.0  # um play() preso não pode segurar a vez para sempre
FOLGA_FIM_S = 5.0  # a vez dura no máximo a campainha, a fala e esta folga, mesmo que `done` não termine
PAUSA_ENTRE_S = 1.0  # o satélite só sai do anúncio no gancho de fim do player, depois de `done`
BYTES_POR_SEGUNDO = 48000 * 4

_em_curso: set = set()  # referência às tarefas em segundo plano (o laço só guarda referência fraca)
_ordem = asyncio.Lock()  # do primeiro envio de um anúncio em sincronia até o fim do som
_na_ordem = 0  # quantos têm a vez ou a esperam: o Lock sozinho parece livre enquanto passa ao próximo da fila


def prazo_envio(tamanho: int) -> tuple[float, float]:
    """(sock_connect, total) em segundos do POST do WAV à Pi: 3 s para conectar; 5 s + 1 s por 500 KB do corpo
    (até 6,7 MB no Wi-Fi). Prazo curto demais virava erro de conexão e reenvio de um WAV que a Pi já recebera."""
    return 3.0, 5.0 + tamanho / 500_000


def validar(corpo, satelites: dict) -> tuple[str, list[str]]:
    """(texto, ids). `satelites` ausente = todos os cadastrados. Levanta ValueError."""
    if not isinstance(corpo, dict):
        raise ValueError("corpo precisa ser um objeto")
    texto = corpo.get("text")
    texto = texto.strip() if isinstance(texto, str) else ""
    if not 1 <= len(texto) <= MAX_TEXTO:
        raise ValueError(f"texto de 1 a {MAX_TEXTO} caracteres")
    ids = corpo.get("satellites")
    if ids is None:
        ids = sorted(satelites)
    elif not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ValueError("satellites é uma lista de ids")
    ids = list(dict.fromkeys(ids))  # um id fora do cadastro não cala os outros: responde unknown_satellite (anunciar)
    if not ids:
        raise ValueError("nenhum satélite cadastrado")
    return texto, ids


class Cache:
    """WAVs prontos em disco, um arquivo por chave; passou de `limite`, sai o de mtime mais antigo. Ler renova o mtime."""

    def __init__(self, pasta: str, limite: int = CACHE_LIMITE):
        self.pasta, self.limite = pasta, limite

    def _arq(self, chave: str) -> str:
        return os.path.join(self.pasta, f"{chave}.wav")

    def ler(self, chave: str) -> bytes | None:
        try:
            with open(self._arq(chave), "rb") as f:
                dados = f.read()
            os.utime(self._arq(chave))
            return dados
        except OSError:
            return None

    def gravar(self, chave: str, wav: bytes) -> None:
        os.makedirs(self.pasta, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.pasta, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(wav)
            os.replace(tmp, self._arq(chave))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        arqs = []
        for nome in os.listdir(self.pasta):
            if nome.endswith(".wav"):
                p = os.path.join(self.pasta, nome)
                try:
                    arqs.append((os.stat(p).st_mtime, p))
                except OSError:
                    pass
        arqs.sort()
        for _, p in arqs[:max(0, len(arqs) - self.limite)]:
            try:
                os.unlink(p)
            except OSError:
                pass


def chave(tts: dict, texto: str) -> str:
    return hashlib.sha256(
        f"{CACHE_VERSAO}\n{tts['voice']}\n{tts['model']}\n{tts.get('rate', 'normal')}\n{texto}".encode()).hexdigest()


def reamostrar(pcm: bytes, de: int, para: int) -> bytes:
    """Reamostra PCM S16LE mono por interpolação linear (sem pipecat: o CI importa este módulo)."""
    import numpy as np
    if de == para or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n = max(1, int(round(len(x) * para / de)))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(y, -32768, 32767).astype(np.int16).tobytes()


def wav_48k_estereo(pcm24_mono: bytes) -> bytes:
    import numpy as np
    pcm = pcm24_mono[:len(pcm24_mono) // 2 * 2]
    mono = np.frombuffer(reamostrar(pcm, 24000, 48000), dtype=np.int16)
    estereo = np.repeat(mono[:, None], 2, axis=1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(estereo.tobytes())
    return buf.getvalue()


def _tokens_da_resposta(resp) -> dict:
    import usage_ledger as ul
    u = getattr(resp, "usage_metadata", None)

    def audio(detalhes):
        total = 0
        for d in (detalhes or []):
            if "AUDIO" in str(getattr(d, "modality", "")).upper():
                total += getattr(d, "token_count", 0) or 0
        return total

    return ul.voice_tokens(getattr(u, "prompt_token_count", 0), getattr(u, "candidates_token_count", 0),
                           getattr(u, "cached_content_token_count", 0), getattr(u, "thoughts_token_count", 0),
                           audio(getattr(u, "prompt_tokens_details", None)),
                           audio(getattr(u, "candidates_tokens_details", None)),
                           audio(getattr(u, "cache_tokens_details", None)))


def pcm_do_blob(dados: bytes, mime: str) -> tuple[bytes, int]:
    """(mono S16LE PCM, rate) of one TTS inline blob. The model may return a complete WAV file (header + trailing
    chunk), which must not be played as samples; a blob without RIFF is raw PCM at the mime's rate."""
    import numpy as np
    if dados[:4] != b"RIFF":
        m = re.search(r"rate=(\d+)", mime or "")  # same rule as whisper_mode._rate_do_mime, without pipecat
        return dados[:len(dados) // 2 * 2], int(m.group(1)) if m else 24000
    try:
        with wave.open(io.BytesIO(dados), "rb") as w:
            canais, largura, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            quadros = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise RuntimeError(f"TTS returned an unreadable WAV: {e}") from e
    if largura != 2 or canais not in (1, 2):
        raise RuntimeError(f"TTS WAV not supported: {largura * 8}-bit, {canais} channel(s)")
    x = np.frombuffer(quadros[:len(quadros) // (2 * canais) * 2 * canais], dtype=np.int16)
    if canais == 2:
        x = x.reshape(-1, 2).astype(np.int32).sum(axis=1) // 2  # average of the two channels
    return x.astype(np.int16).tobytes(), rate


async def falar(client, tts: dict, texto: str) -> tuple[bytes, dict]:
    """TTS não-streaming: (PCM 24 kHz mono S16LE, tokens para o registro de custo). O estilo leva só o ritmo."""
    from google.genai import types
    import voice_settings
    from whisper_mode import _reamostrar
    style = voice_settings.tts_style(tts.get("rate", "normal"))
    resp = await client.aio.models.generate_content(
        model=tts["model"],
        contents=types.Content(role="user", parts=[types.Part(
            text=texto, speech_metadata=types.SpeechMetadata(style=style) if style else None)]),
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=tts["voice"])))))
    pcm = b""
    for cand in (getattr(resp, "candidates", None) or []):
        for part in (getattr(getattr(cand, "content", None), "parts", None) or []):
            blob = getattr(part, "inline_data", None)
            if blob and blob.data:
                pcm_b, rate = pcm_do_blob(blob.data, blob.mime_type)
                pcm += _reamostrar(pcm_b, rate, 24000)
    if not pcm:
        raise RuntimeError("TTS sem áudio")
    return pcm, _tokens_da_resposta(resp)


async def _enviar_uma(deps, sid: str, anuncio_id: str, wav: bytes, t0: float, sync: bool = False):
    """IP do cabo e, se ele não responder, o do Wi-Fi. Resposta da Pi, ou None se nenhum IP respondeu. Cada tentativa
    leva a idade do pedido (segundos inteiros desde t0): a Pi conta os 5 min do pedido, não do recebimento."""
    sat = deps.satelites[sid]
    extra = {"sync": True} if sync else {}
    tentados = []
    for origem in (lambda: sat.get("ip"), lambda: deps.ip_wifi(sid)):
        try:
            ip = origem()
            ip = await ip if asyncio.iscoroutine(ip) else ip
        except Exception:
            continue
        if not ip or ip in tentados:
            continue
        tentados.append(ip)
        try:
            r = await deps.enviar(ip, sat["senha"], anuncio_id, wav, max(0, int(deps.agora() - t0)), **extra)
            return OLD_ANSWERS.get(r, r) if isinstance(r, str) else r  # None still means no answer
        except Exception:
            continue
    return None


def _resposta_valida(r) -> str:
    if r == "ready":  # esperando o stream: para quem pediu, é o mesmo que vai tocar
        return "playing"
    return r if r in RESPOSTAS_DA_PI or r in ("not_supported", "error") else "error"


async def _reenviar(deps, sid: str, anuncio_id: str, wav: bytes, t0: float, primeira=None) -> None:
    """Segundo plano de um satélite sem resposta: espera a 1ª tentativa, se ainda corre (estourou o orçamento da 1ª
    rodada), e depois reenvia a cada 15 s até 300 s do início. O resultado final vai para o log."""
    resposta = "not_delivered"
    try:
        r = await primeira if primeira is not None else None
        if r is not None:
            resposta = _resposta_valida(r)
        else:
            while True:
                await deps.dormir(RETRY_CADA_S)
                if deps.agora() - t0 > RETRY_ATE_S:
                    break
                r = await _enviar_uma(deps, sid, anuncio_id, wav, t0)
                if r is not None:
                    resposta = _resposta_valida(r)
                    break
    except Exception as e:
        logging.warning(f"announce: retry for {sid} failed: {e!r}")
        resposta = "error"
    deps.registrar({"tipo": "anuncio_final", "id": anuncio_id, "satelite": sid, "resposta": resposta,
                    "fim_em": round(deps.agora(), 1)})


def _plano(deps, ids: list[str]) -> tuple[set, bytes | None, str | None]:
    """(satélites de player ligado, campainha, motivo). Com motivo, o anúncio segue o caminho de hoje."""
    stream = getattr(deps, "stream", None)
    if stream is None:
        return set(), None, "off"
    if len(ids) < 2:
        return set(), None, "one_satellite"
    try:
        ligados = stream.connected() & set(ids)
        if len(ligados) < 2:
            return set(), None, "not_connected"
        campainha = deps.campainha()
    except Exception as e:
        logging.warning(f"announce: stream unavailable: {type(e).__name__}")
        return set(), None, "stream_error"
    if not campainha:
        return set(), None, "no_chime"
    return ligados, campainha, None


def _sair_da_ordem() -> None:
    global _na_ordem
    _na_ordem -= 1
    _ordem.release()


def _em_segundo_plano(coroutine) -> asyncio.Task:
    tarefa = asyncio.create_task(coroutine)
    _em_curso.add(tarefa)
    tarefa.add_done_callback(_em_curso.discard)
    return tarefa


async def _esperar_largada(deps, tarefas: list, algum_pronto: asyncio.Event, prazo: float) -> None:
    """Até todas as primeiras tentativas acabarem, ou JANELA_INICIO_S depois do primeiro "ready"; nunca além do
    `prazo` da 1ª rodada. Não cancela as tentativas."""
    todas = asyncio.create_task(asyncio.wait(tarefas))
    primeiro = asyncio.create_task(algum_pronto.wait())
    try:
        await asyncio.wait([todas, primeiro], timeout=max(0.0, prazo - time.monotonic()),
                           return_when=asyncio.FIRST_COMPLETED)
        if primeiro.done() and not todas.done():
            janela = getattr(deps, "janela_s", JANELA_INICIO_S)
            await asyncio.wait([todas], timeout=max(0.0, min(janela, prazo - time.monotonic())))
    finally:
        todas.cancel()
        primeiro.cancel()


async def _tocar_em_sincronia(deps, tarefas: dict, prontos: dict, algum_pronto: asyncio.Event, prazo: float,
                              wav: bytes, campainha: bytes, largada: asyncio.Future) -> None:
    """Dá a largada do stream e só termina com o som. `largada` recebe o campo `sync` do registro."""
    try:
        await _esperar_largada(deps, list(tarefas.values()), algum_pronto, prazo)
        agora = deps.agora()
        ids = [sid for sid in tarefas if sid in prontos and agora - prontos[sid] < PRONTO_VALE_S]
        if not ids:
            largada.set_result({"reason": "nobody_ready"})
            return
        with wave.open(io.BytesIO(wav), "rb") as w:
            pcm = campainha + w.readframes(w.getnframes())
        tocando = await asyncio.wait_for(deps.stream.play(ids, pcm), getattr(deps, "largada_max_s", LARGADA_MAX_S))
        agora = deps.agora()
        atrasados = [sid for sid in tocando.satellites if agora - prontos[sid] > ESPERA_PRONTO_S]
        a_tempo = [sid for sid in tocando.satellites if sid not in atrasados]
        if not a_tempo:  # todos já tocam o arquivo: ninguém ouve o stream
            largada.set_result({"reason": "late"})
            await asyncio.sleep(0)  # `done` cancelado antes de começar não encerraria o stream
            tocando.done.cancel()
            await asyncio.wait([tocando.done], timeout=getattr(deps, "folga_fim_s", FOLGA_FIM_S))
            return
        sync = {"satellites": a_tempo, "start_delay_ms": tocando.start_delay_ms}
        if atrasados:
            sync["late"] = atrasados
        largada.set_result(sync)
        limite = len(pcm) / BYTES_POR_SEGUNDO + getattr(deps, "folga_fim_s", FOLGA_FIM_S)
        try:
            await asyncio.wait_for(asyncio.shield(tocando.done), limite)  # cancelar `done` cortaria o som
        except TimeoutError:
            logging.warning("announce: the stream did not end in time, the next announcement does not wait for it")
        await asyncio.sleep(getattr(deps, "pausa_entre_s", PAUSA_ENTRE_S))
    except Exception as e:
        logging.warning(f"announce: stream failed: {type(e).__name__}")


async def _primeira_rodada(deps, ids: list[str], anuncio_id: str, wav: bytes, t0: float, inicio: float,
                           plano: tuple) -> tuple[dict, dict]:
    """Primeira tentativa em todos: (resposta por satélite, campo `sync`). Com plano de stream, quem chama já tem a
    vez, e ela é devolvida aqui dentro, quando o som termina.

    O orçamento é contado desde `inicio` (TTS incluído): passou dele, quem ainda não respondeu vira `retrying` e a
    tentativa em curso continua em segundo plano (não é cancelada: a Pi pode já estar recebendo)."""
    ligados, campainha, motivo = plano
    prontos: dict[str, float] = {}  # sid -> quando respondeu "ready"
    algum_pronto = asyncio.Event()

    async def uma(sid):
        try:
            r = await _enviar_uma(deps, sid, anuncio_id, wav, t0, sync=sid in ligados)
        except Exception:
            return None
        if r == "ready" and sid in ligados:
            prontos[sid] = deps.agora()
            algum_pronto.set()
        return r

    prazo = inicio + getattr(deps, "primeira_rodada_s", PRIMEIRA_RODADA_S)
    tarefas = {sid: asyncio.create_task(uma(sid)) for sid in ids}
    largada = None
    if motivo is None:
        largada = asyncio.get_running_loop().create_future()

        def fim(_):
            if not largada.done():
                largada.set_result({"reason": "stream_error"})
            _sair_da_ordem()

        # Tarefa própria: um satélite lento não segura a largada.
        _em_segundo_plano(_tocar_em_sincronia(
            deps, tarefas, prontos, algum_pronto, prazo, wav, campainha, largada)).add_done_callback(fim)
    await asyncio.wait(list(tarefas.values()), timeout=max(0.0, prazo - time.monotonic()))
    resultado = {}
    for sid, tarefa in tarefas.items():
        r = tarefa.result() if tarefa.done() else "pendente"
        if r is None or r == "pendente":
            resultado[sid] = "retrying"
            _em_segundo_plano(_reenviar(deps, sid, anuncio_id, wav, t0, None if r is None else tarefa))
        else:
            resultado[sid] = _resposta_valida(r)
    if largada is None:
        return resultado, {"reason": motivo}
    # Um play() lento não segura a resposta além do orçamento: o campo sai depois, numa linha própria.
    await asyncio.wait([largada], timeout=max(0.0, prazo - time.monotonic()) + MARGEM_LARGADA_S)
    if largada.done():
        return resultado, largada.result()
    largada.add_done_callback(
        lambda f: deps.registrar({"tipo": "anuncio_sync", "id": anuncio_id, "sync": f.result()}))
    return resultado, {"reason": "pending"}


async def _esperar_a_vez(deps, ids: list[str], anuncio_id: str, wav: bytes, t0: float) -> None:
    """Segundo plano de um anúncio em sincronia que chegou com outro tocando. Quem pediu já recebeu `queued`: o que
    acontece depois vai para o log."""
    global _na_ordem
    try:
        await _ordem.acquire()
    except BaseException:
        _na_ordem -= 1
        raise
    if deps.agora() - t0 > ORDEM_MAX_S:
        _sair_da_ordem()
        resultado, sync = {sid: "expired" for sid in ids}, None
    else:
        plano = _plano(deps, ids)  # os players podem ter mudado durante a espera
        if plano[2] is not None:
            _sair_da_ordem()  # o caminho de hoje não precisa da vez
        resultado, sync = await _primeira_rodada(deps, ids, anuncio_id, wav, t0, time.monotonic(), plano)
    for sid, resposta in resultado.items():
        if resposta != "retrying":  # esses o _reenviar registra
            deps.registrar({"tipo": "anuncio_final", "id": anuncio_id, "satelite": sid, "resposta": resposta,
                            "fim_em": round(deps.agora(), 1)})
    if sync and sync != {"reason": "pending"}:  # a pendente sai do próprio _primeira_rodada
        deps.registrar({"tipo": "anuncio_sync", "id": anuncio_id, "sync": sync})


async def anunciar(corpo, deps) -> dict:
    global _na_ordem
    texto, pedidos = validar(corpo, deps.satelites)  # ValueError → 400, sem TTS
    ids = [i for i in pedidos if i in deps.satelites]
    sem = {i: "unknown_satellite" for i in pedidos if i not in deps.satelites}
    if not ids:
        return {"id": None, "satelites": sem, "cache": None}
    inicio = time.monotonic()
    t0 = deps.agora()
    anuncio_id = secrets.token_hex(6)
    ajustes = deps.ajustes_tts()  # lido a cada anúncio: o que o HA muda vale sem reiniciar
    k = chave(ajustes, texto)
    linha = {"tipo": "anuncio", "id": anuncio_id, "pedido_em": round(t0, 1), "chars": len(texto), "voz": ajustes["voice"],
             "ritmo": ajustes.get("rate", "normal")}
    wav = deps.cache.ler(k)
    linha["cache"] = "hit" if wav else "miss"
    if wav is None:
        t_tts = time.monotonic()
        try:
            try:
                pcm, uso = await asyncio.wait_for(deps.tts(ajustes, texto),
                                                  getattr(deps, "tts_timeout_s", TTS_TIMEOUT_S))
            except Exception as e:  # spec 2026-11-24: falhas de TTS seguidas viram um problema no HA
                tts_saude.registrar(False, "anuncio", type(e).__name__)
                raise
            tts_saude.registrar(True, "anuncio")
            wav = wav_48k_estereo(pcm)
            deps.cache.gravar(k, wav)
        except Exception as e:
            linha.update(tts_erro=type(e).__name__, tts_ms=round((time.monotonic() - t_tts) * 1000),
                         satelites={sid: "error" for sid in ids})
            deps.registrar(linha)
            return {"id": anuncio_id, "satelites": {**linha["satelites"], **sem}, "cache": "miss"}
        linha["tts_ms"] = round((time.monotonic() - t_tts) * 1000)
        try:
            deps.registrar_uso(anuncio_id, ajustes["model"], uso)
        except Exception:
            logging.warning("announce: could not write the usage", exc_info=True)

    plano = _plano(deps, ids)
    em_sincronia = plano[2] is None
    if em_sincronia and _na_ordem:
        _na_ordem += 1
        _em_segundo_plano(_esperar_a_vez(deps, ids, anuncio_id, wav, t0))
        resultado = {sid: "queued" for sid in ids}
    else:
        if em_sincronia:
            _na_ordem += 1
            await _ordem.acquire()  # livre: não cede o laço
        resultado, linha["sync"] = await _primeira_rodada(deps, ids, anuncio_id, wav, t0, inicio, plano)
    resultado.update(sem)
    linha["satelites"] = resultado
    deps.registrar(linha)
    return {"id": anuncio_id, "satelites": resultado, "cache": linha["cache"]}


async def aguardar_pendentes() -> None:
    """Testes: espera o que corre em segundo plano."""
    while _em_curso:
        await asyncio.gather(*list(_em_curso), return_exceptions=True)
        await asyncio.sleep(0)  # o gather de tarefas já prontas não cede o laço, e é o callback que as tira daqui
