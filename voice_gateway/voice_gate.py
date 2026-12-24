"""Núcleo puro de decisão do portão de voz (um turno por instância).

Sem asyncio e sem I/O: recebe áudio e notas de voz, devolve ações. A camada de
frames (Tarefa 7) traduz as ações. Semântica: spec 2026-12-04-tv-proof-listening,
Parte 3 (segurar, pontuar, aceitar, cortar, fail open) e o brief da Tarefa 6.

Janelas: a i-ésima cobre [1.5*i, 1.5*i + 3.0) s do turno, 16 kHz, 16 bit mono.
"""
import asyncio
import base64
import math
import os
import re
import shutil
import time
import wave
from datetime import datetime

try:  # a camada de frames só existe na imagem da friday; o DecisorTurno e os testes puros não precisam dela
    from loguru import logger
    from pipecat.frames.frames import (
        CancelFrame,
        EndFrame,
        InputAudioRawFrame,
        UserStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
except ImportError:  # pragma: no cover - fora da imagem
    FrameProcessor = object

URL_BASE = "http://127.0.0.1:8801/v1/speaker_gate/"  # o mesmo agente de voz que o modo sombra usava
PRAZO_S = 1.0          # veredito mais tarde que isso = fail open (spec R3)
LIMIAR_INICIAL = 0.47  # até o primeiro veredito da sessão
MARGEM_REFINO = 0.05   # refina só janelas acima de limiar + margem (spec D9)
# 16/12 (Task 12, conversation reference, spec 2026-12-14 C4). Fitted on the 04/12 guided set with ECAPA: the smallest
# 0.01 step at which the reference takes no more TV than the profiles do at 0.25 (4.9% of the 123 TV-only windows),
# pooled and in each of the two sessions: pooled 2.3% (A3 7.0%, BC 1.5%) against 4.9% (A3 7.0%, BC 3.8%). The server
# judges it at max(this, the satellite's gate threshold), so it is never looser than the profiles.
# 16/12 re-run (owner OK): production builds a reference only from a QUIET first turn, so the fit above (TV-on
# requests) was too strict. 175 quiet references (enrolment windows) take 1.0% of the TV windows at 0.25 (A3 2.2%,
# BC 0.4%), under the profiles' 4.9%; the rule already holds at 0.20 (3.3%). Set to the gate threshold, 0.25.
REFERENCE_THRESHOLD = 0.25
REFERENCIA = "conversation"  # `person` of a window accepted by the conversation reference (server: REFERENCE_PERSON)
ROOM_QUIET_FLOOR_DBFS = -50.0  # a turn is quiet when the room report's noise floor stays at or under this (spec Part 6)
# Off-beam energy of the TV level: the spec leaves the value to the builder, from logs of the off-beam energy, and that
# report exists only since this release (Task 7), so no log has it. Not set = not checked; the floor and the music
# flag still gate the reference. Task 13 must set it from the first logs.
OFFBEAM_TV_DB = None
# Task 13 (learned voices): a turn of nobody enrolled goes to the server after the conversation, at most this long
COLETA_MAX_S = 15.0
COLETA_MAX_TURNOS = 6
RATE = 16000
TRECHO = 640           # 20 ms de PCM 16 kHz mono 16 bit: o áudio retido sai em pedaços pequenos
RAIZ_AUDIO = "/srv/friday/state/voice-gate/audio"
DIAS_DE_AUDIO = 7

SEGURANDO = "segurando"   # nada enviado ainda; aguarda o primeiro veredito
ACEITO = "aceito"         # iniciar emitido; transmitindo ao vivo, com corte
FALHA = "falha_aberta"    # fail open: transmite tudo, sem corte nem descarte
CORTADO = "cortado"       # parar emitido; o resto do turno é descartado
LIVRE = "livre"           # 05/12 (A): 1º turno sem janela aceita em 6 s; vai ao vivo, sem filtro, até o Stop da Pi
SEM_ACEITE_PRIMEIRO_S = 6.0  # 05/12 (A): sem janela aceita em tanto áudio, o 1º turno segue sem filtro
SEM_ACEITE_SEGUIDO_S = 6.0   # 05/12 (B): sem janela aceita em tanto áudio, o seguimento é descartado


def room_is_quiet(room, offbeam_tv_db=None) -> bool:
    """Spec 2026-12-14 Part 6 condition 4, used by the conversation reference (and by learned voices): the turn's room
    report has a noise floor at or under -50 dBFS, no music and, once the TV level is known, off-beam energy under it.
    Anything the report does not prove (no report, no floor, a missing music flag) is not quiet."""
    if not isinstance(room, dict):
        return False
    floor = room.get("floor_dbfs")
    if isinstance(floor, bool) or not isinstance(floor, (int, float)) or not math.isfinite(floor):
        return False
    if floor > ROOM_QUIET_FLOOR_DBFS or room.get("music") is not False:
        return False
    limite = offbeam_tv_db if offbeam_tv_db is not None else OFFBEAM_TV_DB
    if limite is not None:
        fora = room.get("offbeam_db")
        if isinstance(fora, bool) or not isinstance(fora, (int, float)) or not math.isfinite(fora) or fora >= limite:
            return False
    return True


def reference_vector(vetores):
    """The conversation reference: the unit-length mean of the first turn's window vectors, or None when there is no
    usable vector (empty, sizes that differ, a zero mean)."""
    vetores = list(vetores)
    if not vetores or any(len(v) != len(vetores[0]) for v in vetores):
        return None
    media = [sum(c) / len(vetores) for c in zip(*vetores)]
    n = math.sqrt(sum(x * x for x in media))
    return [x / n for x in media] if n > 1e-9 else None


def _vetor_valido(v) -> bool:
    return (isinstance(v, list) and 0 < len(v) <= 1024
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)
            and any(v))


class DecisorTurno:
    def __init__(self, primeiro, limiar, rate=16000, relogio=time.monotonic, continuacao=False):
        self._primeiro = primeiro
        self._continuacao = continuacao      # 05/12 (C): segmento aberto depois de um corte/descarte com a Pi aberta
        self._limiar = limiar
        self._relogio = relogio
        self._bps = rate * 2                 # bytes por segundo
        self._hop = int(1.5 * rate) * 2      # 1.5 s em bytes
        self._win = 3 * rate * 2             # 3.0 s em bytes
        self._recuo = self._bps // 2         # 0.5 s em bytes

        self._buf = bytearray()              # áudio do turno inteiro
        self._enviado = 0                    # bytes já emitidos como enviar/descartado
        self._estado = SEGURANDO
        self._fim = False                    # fim_da_fala recebido: não entra mais áudio
        self._fechado = False                # turno resolvido: nada mais sai
        self._prox = 0                       # próxima janela a pontuar
        self._pendentes = set()              # janelas pontuadas sem veredito
        self._pontuadas_em = {}              # i -> relógio quando ficou completa
        self._veredictos = []                # registro: notas recebidas
        self._ultima = None                  # última janela aceita
        self.sobra = b""                     # after a 6 s discard: the last hop, for the next segment
        self._acao = None
        self._corte_s = None
        self._held_ms = None
        self._latencia_ms = None

    # --- estado público (para o PortaoDeVoz) -------------------------------

    @property
    def fechado(self):
        return self._fechado

    @property
    def pendentes(self):
        return sorted(self._pendentes)

    def falhar(self):
        """Fail open do turno inteiro (ex.: áudio fora do formato 16 kHz mono)."""
        return self._falha_aberta()

    def ajustar_limiar(self, limiar):
        """I3: o limiar calibrado do agente vale a partir do próximo veredito, também no 1º turno."""
        self._limiar = float(limiar)

    # --- utilitários -------------------------------------------------------

    def _fim_janela(self, i):
        return i * self._hop + self._win

    def _iniciar(self, acoes):
        if self._held_ms is None:
            self._held_ms = len(self._buf) * 1000 / self._bps
        acoes.append(("iniciar",))

    @staticmethod
    def _enviar(acoes, pcm):
        if pcm:
            acoes.append(("enviar", bytes(pcm)))

    @staticmethod
    def _descartar(acoes, pcm):
        if pcm:
            acoes.append(("descartado", bytes(pcm)))

    def _pontuar(self, i, fim, acoes):
        ini = i * self._hop
        acoes.append(("pontuar", i, bytes(self._buf[ini:fim])))
        self._pendentes.add(i)
        self._pontuadas_em[i] = self._relogio()
        self._prox = i + 1

    def _pontuar_completas(self):
        acoes = []
        total = len(self._buf)
        while self._fim_janela(self._prox) <= total:
            self._pontuar(self._prox, self._fim_janela(self._prox), acoes)
        return acoes

    # --- entradas ----------------------------------------------------------

    def audio(self, pcm):
        if self._fim:
            return []
        if self._estado == CORTADO:
            return [("descartado", bytes(pcm))] if pcm else []
        self._buf.extend(pcm)
        acoes = []
        if self._estado == SEGURANDO:
            acoes += self._pontuar_completas()
        elif self._estado == ACEITO:
            acoes += self._pontuar_completas()
            self._avancar(acoes)
        elif self._estado in (FALHA, LIVRE):
            self._enviar(acoes, pcm)
            self._enviado = len(self._buf)
        return acoes

    def nota(self, indice, score, pessoa):
        if self._fechado or self._estado in (FALHA, LIVRE) or indice not in self._pendentes:
            return []
        if score is None:
            return self._falha_aberta()
        self._pendentes.discard(indice)
        self._veredictos.append({"i": indice, "t0": 1.5 * indice,
                                 "score": float(score), "person": pessoa})
        aceita = score >= self._limiar or pessoa == REFERENCIA  # the reference has its own threshold (server side)
        acoes = []
        if self._estado == SEGURANDO:
            if aceita:
                self._aceitar(acoes, indice)
                if self._fim:
                    acoes.append(("parar",))
                    self._fechado = True
                else:
                    self._avancar(acoes)
            elif self._fim:
                if not self._pendentes:
                    self._decidir_sem_aceite(acoes)
            else:
                self._checar_sem_aceite(acoes)
        elif self._estado == ACEITO:
            if aceita and indice > self._ultima:
                self._ultima = indice
            self._avancar(acoes)
        return acoes

    def prazo(self, indice):
        if self._fechado or self._estado == LIVRE or indice not in self._pendentes:
            return []
        return self._falha_aberta()

    def fim_da_fala(self):
        if self._fechado or self._fim:
            return []
        self._fim = True
        acoes = []
        total = len(self._buf)
        if self._estado == ACEITO:
            self._enviar(acoes, self._buf[self._enviado:total])
            self._enviado = total
            acoes.append(("parar",))
            self._fechado = True
            return acoes
        if self._estado in (FALHA, LIVRE):
            acoes.append(("parar",))
            self._fechado = True
            return acoes
        # SEGURANDO: nenhuma janela aceita ainda.
        if not self._primeiro and not self._continuacao and total < self._hop:
            self._iniciar(acoes)
            self._enviar(acoes, self._buf[0:total])
            self._enviado = total
            acoes.append(("parar",))
            self._acao = "forwarded_short"
            self._fechado = True
            return acoes
        if self._cauda_sem_janela(total):
            # Pontua o que existe da janela ainda incompleta.
            self._pontuar(self._prox, total, acoes)
        if not self._pendentes:
            self._decidir_sem_aceite(acoes)
        return acoes

    def registro(self):
        held = self._held_ms
        if held is None:
            held = len(self._buf) * 1000 / self._bps
        latencia = self._latencia_ms
        return {
            "heldMs": int(round(held)),
            "windows": [dict(v) for v in self._veredictos],
            "threshold": self._limiar,
            "action": self._acao,
            "trimmedAtS": self._corte_s,
            "extraLatencyMs": None if latencia is None else round(latencia, 1),
        }

    # --- decisões internas -------------------------------------------------

    def _cauda_sem_janela(self, total):
        """Há áudio do turno fora de qualquer janela já pontuada?"""
        if self._prox == 0:
            return total >= self._hop
        return total > self._fim_janela(self._prox - 1)

    def _aceitar(self, acoes, i):
        total = len(self._buf)
        # an earlier window with no score yet can hold the start of the sentence: trim nothing then
        inteiro = self._primeiro or i == 0 or any(j < i for j in self._pendentes)
        inicio = 0 if inteiro else max(0, i * self._hop - self._recuo)
        if inicio:
            self._descartar(acoes, self._buf[0:inicio])
        self._iniciar(acoes)
        self._enviar(acoes, self._buf[inicio:total])
        self._enviado = total
        self._estado = ACEITO
        self._acao = "forwarded"
        self._ultima = i
        self._latencia_ms = (self._relogio() - self._pontuadas_em[i]) * 1000

    def _avancar(self, acoes):
        """Estado ACEITO: transmite, e corta 3 s após a última janela aceita."""
        total = len(self._buf)
        k = self._ultima
        corte = self._fim_janela(k) + self._win
        if total < corte:
            self._enviar(acoes, self._buf[self._enviado:total])
            self._enviado = total
            return
        seguintes = []
        j = k + 1
        while self._fim_janela(j) <= corte:
            seguintes.append(j)
            j += 1
        if any(j in self._pendentes or j not in self._pontuadas_em for j in seguintes):
            # Segura o áudio além do corte até o veredito das janelas seguintes.
            self._enviar(acoes, self._buf[self._enviado:corte])
            self._enviado = max(self._enviado, corte)
            return
        self._enviar(acoes, self._buf[self._enviado:corte])
        acoes.append(("parar",))
        self._descartar(acoes, self._buf[corte:total])
        self._enviado = total
        self._estado = CORTADO
        self._fechado = True
        self._acao = "trimmed"
        self._corte_s = corte / self._bps

    def _checar_sem_aceite(self, acoes):
        """05/12: sem janela aceita e sem veredito pendente, o turno deixa de segurar áudio ao fim de N s."""
        if self._pendentes:
            return
        total = len(self._buf)
        if self._primeiro:  # (A) o 1º turno nunca se perde: vai inteiro e segue ao vivo até o Stop da Pi
            if total < SEM_ACEITE_PRIMEIRO_S * self._bps:
                return
            self._iniciar(acoes)
            self._enviar(acoes, self._buf[0:total])
            self._enviado = total
            self._estado = LIVRE
            self._acao = "forwarded_first_no_match"
        else:  # (B) seguimento sem voz reconhecida: descartado, e o decisor fecha
            if total < SEM_ACEITE_SEGUIDO_S * self._bps:
                return
            # a sentence can start in the last hop: no later window of the next segment would cover it
            self.sobra = bytes(self._buf[total - self._hop:total])
            self._descartar(acoes, self._buf[0:total - self._hop])
            self._enviado = total
            self._estado = CORTADO
            self._acao = "dropped"
            self._fechado = True

    def _decidir_sem_aceite(self, acoes):
        total = len(self._buf)
        if self._primeiro:
            self._iniciar(acoes)
            self._enviar(acoes, self._buf[0:total])
            acoes.append(("parar",))
            self._acao = "forwarded_first_no_match"
        else:
            self._descartar(acoes, self._buf[0:total])
            self._acao = "dropped"
        self._enviado = total
        self._fechado = True

    def _falha_aberta(self):
        if self._fechado or self._estado in (FALHA, LIVRE):
            return []
        acoes = []
        total = len(self._buf)
        if self._estado == SEGURANDO:
            self._iniciar(acoes)
            self._enviar(acoes, self._buf[0:total])
        else:
            self._enviar(acoes, self._buf[self._enviado:total])
        self._enviado = total
        self._estado = FALHA
        self._acao = "fail_open"
        if self._fim:
            acoes.append(("parar",))
            self._fechado = True
        return acoes


# ---- clientes do agente de voz (loopback) ----------------------------------------------------

_sessao_http = None


async def post_http(caminho: str, corpo: dict) -> dict:
    """POST JSON ao agente de voz. Levanta em erro de rede ou HTTP: quem chama decide o fail open."""
    global _sessao_http
    import aiohttp
    if _sessao_http is None or _sessao_http.closed:
        _sessao_http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=PRAZO_S + 0.5))
    async with _sessao_http.post(URL_BASE + caminho, json=corpo) as r:
        r.raise_for_status()
        return await r.json()


async def cliente_pontuar(sat_id: str, pcm: bytes, post=post_http, reference=None, reference_threshold=None) -> dict:
    corpo = {"sat_id": sat_id, "pcm16_b64": base64.b64encode(pcm).decode()}
    if reference is not None:  # Task 12: only follow-ups of a conversation whose first turn made a reference
        corpo |= {"reference": reference, "reference_threshold": reference_threshold}
    return await post("score", corpo)


_sessao_coleta = None


async def cliente_coletar(sat_id: str, conversa: str, dia: str, sala, pcms: list, post=None) -> dict:
    """Task 13: POST the eligible turns of one conversation to the server (it keeps window vectors, never audio)."""
    corpo = {"sat_id": sat_id, "conversation": conversa, "day": dia,
             "turns": [{"pcm16_b64": base64.b64encode(p).decode()} for p in pcms]}
    if sala:
        corpo["room"] = sala
    if post is not None:
        return await post("collect", corpo)
    global _sessao_coleta
    import aiohttp
    if _sessao_coleta is None or _sessao_coleta.closed:  # the server embeds ~9 windows per turn: not the 1.5 s of score
        _sessao_coleta = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
    async with _sessao_coleta.post(URL_BASE + "collect", json=corpo) as r:
        r.raise_for_status()
        return await r.json()


def turno_para_aprender(rec, limiar) -> bool:
    """Task 13: a gate turn that may teach a new voice. It was scored (at least one window), not fail open, and no
    window was taken by an enrolled person (a person name that is not the conversation reference or a learned voz_N).
    The server checks the rest (one voice; nobody enrolled at 0.35 or more)."""
    if not isinstance(rec, dict) or rec.get("action") == "fail_open" or not rec.get("windows"):
        return False
    for w in rec["windows"]:
        pessoa = w.get("person")
        conhecida = pessoa and pessoa != REFERENCIA and not str(pessoa).startswith("voz_")
        if conhecida and isinstance(w.get("score"), (int, float)) and w["score"] >= limiar:
            return False
    return True


def turnos_quietos(guardados, sala_do_turno) -> list:
    """Task 13, condition 4: keep the turns whose Pi turn has a final room report that is quiet. Each item of
    `guardados` is (pi turn id, pcm); `sala_do_turno(id)` gives the final report or None."""
    out = []
    for tid, pcm in guardados:
        if tid is not None and room_is_quiet(sala_do_turno(tid)):
            out.append(pcm)
    return out


async def cliente_refinar(sat_id: str, pessoa: str, pcm: bytes, post=post_http) -> dict:
    return await post("refine", {"sat_id": sat_id, "person": pessoa,
                                 "pcm16_b64": base64.b64encode(pcm).decode()})


async def reportar_fail_open(sat_id: str, estado: str, since: str, razao: str, post=post_http) -> bool:
    """True se o agente recebeu. False = fica pendente e é reenviado no próximo contato (spec R8)."""
    try:
        await post("fail_open", {"sat_id": sat_id, "state": estado, "since": since, "reason": razao})
        return True
    except Exception:  # noqa: BLE001 - o aviso não pode derrubar a conversa
        return False


# ---- retenção do áudio descartado / cortado (spec: GuardaAudio) ------------------------------

class GuardaAudio:
    """Guarda, em WAV 16 kHz mono, o áudio que o portão descartou ou cortou: `<raiz>/AAAA-MM-DD/<sessao>_t<n>_<acao>.wav`.
    Síncrono: quem chama leva a `asyncio.to_thread`. Limpa as pastas de dias com mais de 7 dias."""

    def __init__(self, raiz: str = RAIZ_AUDIO):
        self.raiz = raiz

    def gravar(self, sessao: str, turno: int, acao: str, pcm: bytes, agora=None) -> str:
        dia = datetime.fromtimestamp(agora if agora is not None else time.time()).strftime("%Y-%m-%d")
        pasta = os.path.join(self.raiz, dia)
        os.makedirs(pasta, exist_ok=True)
        nome = re.sub(r"[^A-Za-z0-9_-]", "_", str(sessao)) or "sessao"
        caminho = os.path.join(pasta, f"{nome}_t{int(turno)}_{acao}.wav")
        with wave.open(caminho, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm[:len(pcm) // 2 * 2])
        return caminho

    def podar(self, agora: float) -> int:
        """Remove as pastas de dia mais antigas que 7 dias. Devolve quantas saíram; nunca levanta."""
        removidas = 0
        try:
            hoje = datetime.fromtimestamp(agora).date()
            for nome in os.listdir(self.raiz):
                try:
                    dia = datetime.strptime(nome, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if (hoje - dia).days > DIAS_DE_AUDIO:
                    shutil.rmtree(os.path.join(self.raiz, nome), ignore_errors=True)
                    removidas += 1
        except Exception:  # noqa: BLE001 - faxina é melhor esforço
            pass
        return removidas


async def _em_thread(fn, *args):
    """Roda uma escrita de disco fora do loop; nunca levanta para o pipeline."""
    try:
        await asyncio.to_thread(fn, *args)
    except Exception:  # noqa: BLE001
        logger.exception("voice-gate: falha ao gravar o áudio retido")


# fila de avisos de fail open por satélite: sobrevive à conversa e é reenviada no próximo contato (R8)
_FILAS_FO: dict = {}
_DRENANDO: set = set()
# I1: fail open em curso por satélite (sobrevive às conversas); o "start" sai uma vez e o "end" só com nota a tempo
_FO_ATIVO: dict = {}
# I2: satélite com o portão indisponível: nome -> instante (relógio) até o qual os turnos não seguram nada
_INDISP: dict = {}
INDISPONIVEL_TTL_S = 60.0  # por quanto tempo um turno não tenta o portão depois de vê-lo fora


class _Turno:
    def __init__(self, decisor: DecisorTurno, n: int, limiar: float):
        self.d, self.n, self.limiar = decisor, n, limiar
        self.pi_parou = False         # o Stop da Pi já chegou
        self.sem_aviso = False        # 06/12: encerrado à força pelo turno seguinte: não é um julgamento de voz
        self.janelas = {}             # i -> pcm (para refinar as janelas aceitas)
        self.prazos = {}              # i -> tarefa do prazo de 1 s
        self.descartado = bytearray()  # áudio descartado/cortado do turno, gravado uma vez no fim
        self.resolvido = asyncio.Event()  # 21/12: the turn is over for the gate (a reopen waits for this)
        self.pi_turno = None          # Task 13: the Pi's turn id when this gate turn opened (for its room report)
        self.falhou = False           # its fail open was already seen
        self.conta = True             # False: not a request (empty wake, or a fragment), the first-request protection stays
        self.vetores = {}             # Task 12: i -> unit vector of each scored window (only kept for gate turn 1; memory only)
        self.identidades = {}         # 22/12: i -> identity of the window's enrolment (never a reference or a learned voice)
        self.avisou_quem_chamou = False  # 22/12: the caller_voice message went out for this turn


class PortaoDeVoz(FrameProcessor):
    """Segura cada turno dirigido pela Pi até o veredito do CAM++ e então encaminha, corta, descarta ou faz fail open.
    Fica entre `turnos_pi` e o `llm`. Fora de turno, o áudio passa direto (preroll do Live). Toda chamada ao
    DecisorTurno e a publicação dos seus quadros acontecem sob um único lock, para a ordem dos quadros valer."""

    def __init__(self, sat_id, pontuar, refinar, ao_registrar, guarda, reportar, sessao="", prazo_s=PRAZO_S,
                 indisponivel_ttl_s=INDISPONIVEL_TTL_S, relogio=time.monotonic, avisar=None, sala_do_primeiro=None,
                 turno_da_pi=None, voz_de_quem_chamou=None, aberto_pela_palavra=None):
        super().__init__()
        self._sat_id, self._pontuar, self._refinar = sat_id, pontuar, refinar
        self._ao_registrar, self._guarda, self._reportar = ao_registrar, guarda, reportar
        self._avisar = avisar  # 06/12: o satélite ouve cada veredito (descartado conta como silêncio lá)
        self._sessao, self._prazo_s = sessao or "sessao", prazo_s
        self._indisp_ttl_s, self._relogio = indisponivel_ttl_s, relogio
        self._lock = asyncio.Lock()
        self._turno = None
        self._segmento = False        # 05/12 (C): o decisor fechou com a Pi ainda aberta; o áudio seguinte abre um segmento
        self._sobra = b""             # the audio that the next segment starts with
        self._esperando = False       # 21/12: a new turn waits for the verdict of the one the Pi already stopped
        self._terminou = False        # EndFrame/CancelFrame seen: nothing opens after it
        self._n = 0
        self._limiar = LIMIAR_INICIAL
        self._limiar_definido = False
        self._tarefas = set()
        self._ultimo_descartado = False
        self._fo_avisou = False       # fail open já avisado, até o portão voltar
        self._fo_since = None
        self._fo_razao = None
        # Task 12: the conversation reference lives here, in memory, and goes with the conversation. `_sala` gives the
        # final room report of the Pi's first turn (None while it is not over or was never sent).
        self._sala = sala_do_primeiro or (lambda: None)
        self._turno1 = None           # the first request: the only source of the reference and of the caller
        self._protegido = True        # no request yet: the next turn is never dropped
        self._sem_primeiro = False    # the first request was cut by a new turn id: no reference and no caller
        self._pi_vistos = set()       # Pi turn ids that already have a gate turn
        self._pela_palavra = aberto_pela_palavra or (lambda _turn: False)  # the word or the button opened it
        self._pi_parou_1 = False      # the Pi has stopped turn 1: its room report is final
        # Task 13: the turns that may teach a new voice, (Pi turn id, pcm), in memory until the conversation ends
        self._turno_da_pi = turno_da_pi or (lambda: None)
        self.para_aprender = []
        # 22/12: the satellite is told when the person who opened the conversation speaks again (turn id, turn_ended)
        self._voz_de_quem_chamou = voz_de_quem_chamou
        self._quem_chamou_avisado = set()  # 22/12: the Pi turn ids that already sent it in this conversation

    @property
    def referencia_pronta(self) -> bool:
        """True while the first turn left window vectors for a reference (the room is judged when it is used)."""
        return self._turno1 is not None and bool(self._turno1.vetores)

    @property
    def turno_do_primeiro(self):
        """The Pi's turn id of the first request (None without one): its room report judges the reference."""
        return self._turno1.pi_turno if self._turno1 is not None else None

    def turno_vazio(self, pi_turno) -> None:
        """The arbiter ended this Pi turn with nothing said after the word: it is no request. Its audio goes on as
        usual, but it uses no protection and gives no reference."""
        t = self._turno
        if t is None or t.pi_turno != pi_turno:
            return
        t.conta = False
        if t is self._turno1:
            self._turno1 = None

    @property
    def ultimo_descartado(self) -> bool:
        return self._ultimo_descartado

    @property
    def turnos_abertos(self) -> int:
        """Quantos turnos o portão já abriu nesta conversa (I7: o registro separa o que é de cada conversa)."""
        return self._n

    # ---- quadros -----------------------------------------------------------

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if direction != FrameDirection.DOWNSTREAM:
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, (EndFrame, CancelFrame)):
            self._turno1 = None   # the reference is dropped with the conversation
            self._quem_chamou_avisado = set()  # and the caller message's ids with it
            self._terminou = True
            for tarefa in list(self._tarefas):
                tarefa.cancel()
            if self._turno is not None:
                self._turno.resolvido.set()  # its scores were just cancelled: a waiting reopen must not hang
            await self.push_frame(frame, direction)
        elif isinstance(frame, UserStartedSpeakingFrame):
            await self._abrir()
        elif isinstance(frame, UserStoppedSpeakingFrame):
            await self._parar_pi(frame)
        elif isinstance(frame, InputAudioRawFrame):
            await self._audio(frame)
        else:
            await self.push_frame(frame, direction)

    async def _esperar_anterior(self):
        """21/12: the Pi can reopen right after the server ended the turn, while the score of its last window is on its
        way. That verdict goes out before the new turn opens. Outside the lock: the score needs it. Each window's own
        limit bounds the wait (fail open, as always)."""
        t = self._turno
        if t is None or not t.pi_parou or not t.d.pendentes:
            return
        self._esperando = True
        try:
            await asyncio.wait_for(t.resolvido.wait(), self._prazo_s + 0.1)
        except asyncio.TimeoutError:
            pass
        finally:
            self._esperando = False

    async def _abrir(self):
        pi_turno = self._turno_da_pi()  # read before the wait: the Pi may open one more meanwhile
        await self._esperar_anterior()
        if self._terminou:
            return
        async with self._lock:
            self._segmento, self._sobra = False, b""
            anterior = self._turno
            if anterior is not None:  # a Pi abriu outro sem fechar o anterior: o anterior termina já, sem veredito
                anterior.sem_aviso = True
                anterior.conta = anterior.conta and anterior.pi_parou  # never stopped by the Pi: a fragment
                await self._executar(anterior, anterior.d.fim_da_fala())
                anterior.pi_parou = True
                for i in anterior.d.pendentes:
                    await self._executar(anterior, anterior.d.prazo(i), "atraso")
                self._checar_fim(anterior)
            t = self._novo_turno(pi_turno)
            self._fo_drenar()
            if self._indisponivel():  # I2: o portão está fora há pouco: não segura o turno
                await self._executar(t, t.d.falhar(), "indisponivel")

    async def _parar_pi(self, frame):
        async with self._lock:
            if self._turno1 is not None:
                self._pi_parou_1 = True  # the Pi's first turn is over: its room report is final
            t = self._turno
            if t is None:
                if self._segmento:  # o segmento nunca abriu (sem áudio depois do corte): o Stop não sai
                    self._segmento = False
                    return
                await self.push_frame(frame, FrameDirection.DOWNSTREAM)
                return
            t.pi_parou = True
            await self._executar(t, t.d.fim_da_fala())
            self._checar_fim(t)

    async def _audio(self, frame):
        async with self._lock:
            t = self._turno
            if t is None:
                if not self._segmento:
                    await self.push_frame(frame, FrameDirection.DOWNSTREAM)
                    return
                t = self._abrir_segmento()  # 05/12 (C): a Pi segue aberta depois do corte: esta voz é um seguimento novo
                if self._indisponivel():
                    await self._executar(t, t.d.falhar(), "indisponivel")
            if frame.sample_rate != RATE or frame.num_channels != 1:
                logger.warning(f"voice-gate [{self._sessao}] áudio fora de 16 kHz mono: fail open do turno")
                await self._executar(t, t.d.falhar(), "formato")
                await self.push_frame(frame, FrameDirection.DOWNSTREAM)
                self._checar_fim(t)
                return
            await self._executar(t, t.d.audio(frame.audio))
            self._checar_fim(t)

    # ---- execução dos quadros do decisor (sob o lock) ------------------------

    async def _executar(self, t, acoes, razao=""):
        tipos = [a[0] for a in acoes]
        # start e stop sem nenhum áudio entre eles derrubam a sessão do Gemini (1007): não saem
        sem_audio = "iniciar" in tipos and "parar" in tipos and "enviar" not in tipos
        for a in acoes:
            tipo = a[0]
            if tipo == "iniciar":
                if not sem_audio:
                    await self.push_frame(UserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
                    self._avisar_veredito(t, "short" if t.d.registro()["action"] == "forwarded_short" else "accepted")
            elif tipo == "enviar":
                pcm = a[1]
                for ini in range(0, len(pcm), TRECHO):
                    await self.push_frame(InputAudioRawFrame(audio=pcm[ini:ini + TRECHO], sample_rate=RATE,
                                                             num_channels=1), FrameDirection.DOWNSTREAM)
            elif tipo == "parar":
                if not sem_audio:
                    await self.push_frame(UserStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
            elif tipo == "descartado":
                t.descartado.extend(a[1])
            elif tipo == "pontuar":
                self._agendar(t, a[1], a[2])
        if not t.falhou and t.d.registro()["action"] == "fail_open":
            t.falhou = True  # a later score of this turn can end the outage, but this turn is no new failure
            if not self._fo_avisou:
                self._avisar_fail_open(razao or "falha")

    async def reset_turn(self):
        """Spec 2026-12-14 (turn protocol): the Pi opened a new turn id while this turn was still open (a cut on the
        Pi). The old turn's held audio and pending scores are dropped, its verdicts never reach the satellite, and an
        open Gemini window is closed. The next audio opens a fresh segment, held as usual.
        While a reopen waits for the verdict of a stopped turn, the turn to drop has not opened yet and `self._turno`
        is the stopped one: nothing to reset."""
        if self._esperando:
            return
        async with self._lock:
            t = self._turno
            if t is None:
                self._segmento = False
                return
            t.sem_aviso = True
            if t is self._turno1:
                self._turno1, self._sem_primeiro = None, True  # a cut first turn is no caller sample
            for tarefa in t.prazos.values():
                tarefa.cancel()
            t.prazos.clear()
            if t.d._estado in (ACEITO, FALHA, LIVRE):  # "iniciar" went out: the window is open on Gemini
                await self.push_frame(UserStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
            t.d._fechado = True
            self._turno = None
            t.resolvido.set()
            self._segmento, self._sobra = True, b""  # the old turn's audio is dropped
            logger.info(f"voice-gate [{self._sessao}] turn {t.n} reset by a new turn id (held audio dropped)")

    def _abrir_segmento(self):
        """05/12 (C): depois de um corte ou de um descarte com a Pi aberta, o áudio seguinte é um seguimento novo,
        com número de turno próprio (o registro sai por segmento) e sem a palavra de ativação."""
        self._segmento = False
        t = self._novo_turno(self._turno_da_pi(), continuacao=True)
        t.d.audio(self._sobra)  # 1.5 s at most: no window is complete yet, so there is nothing to carry out
        self._sobra = b""
        self._fo_drenar()
        return t

    def _novo_turno(self, pi_turno, continuacao=False):
        """The first request of a conversation is never dropped, and neither is the first gate turn of a Pi turn that
        the word or the button opened."""
        self._n += 1
        primeiro = self._protegido or (pi_turno is not None and pi_turno not in self._pi_vistos
                                       and self._pela_palavra(pi_turno))
        self._pi_vistos.add(pi_turno)
        t = _Turno(DecisorTurno(primeiro, self._limiar, rate=RATE, continuacao=continuacao), self._n, self._limiar)
        t.pi_turno = pi_turno
        self._turno = t
        if self._protegido and not self._sem_primeiro:
            self._turno1, self._pi_parou_1 = t, False
        return t

    def _checar_fim(self, t):
        if t is not self._turno or not t.d.fechado:
            return
        self._encerrar(t)
        if not t.pi_parou:  # 05/12 (C): só o Stop da Pi fecha a fala; o decisor fechado não recebe mais áudio
            self._segmento, self._sobra = True, t.d.sobra

    # ---- veredito para o satélite --------------------------------------------

    def _avisar_veredito(self, t, veredito):
        # o satélite precisa saber se o veredito é de um turno que ele já encerrou (a fala atual pode ser outra)
        if self._avisar is not None and not t.sem_aviso:
            self._segundo_plano(self._avisar_depois(veredito, t.pi_parou))

    async def _avisar_depois(self, veredito, turno_acabou):
        try:
            await self._avisar(veredito, turno_acabou)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - o aviso é melhor esforço; o áudio segue
            logger.warning(f"voice-gate [{self._sessao}] aviso ao satélite falhou ({veredito})")

    # ---- quem abriu a conversa fala de novo (22/12) ---------------------------------

    def _quem_abriu(self):
        """The identity of the best window of the first turn: the highest score at or over its threshold that has an
        identity. None when there is none (no first turn, nobody matched, a reference or a learned voice)."""
        t = self._turno1
        if t is None:
            return None
        melhor = None
        for w in t.d.registro()["windows"]:
            ident = t.identidades.get(w["i"])
            if ident is None or w["score"] < t.limiar:
                continue
            if melhor is None or w["score"] > melhor[0]:
                melhor = (w["score"], ident)
        return melhor[1] if melhor else None

    def _e_quem_abriu(self, t, i):
        """True when window `i` of turn `t` is the same identity as the one that opened the conversation, scored at
        the threshold plus the refinement margin. The first turn never counts."""
        if t is self._turno1:
            return False
        quem = self._quem_abriu()
        if quem is None:
            return False
        w = next((w for w in t.d.registro()["windows"] if w["i"] == i), None)
        if w is None:
            return False
        return t.identidades.get(i) == quem and w["score"] >= t.limiar + MARGEM_REFINO

    def _avisar_quem_chamou(self, t):
        """One message per Pi turn id in the conversation (`turn_id`), for the first window that passes `_e_quem_abriu`.
        A cut turn can open a second gate segment with the same id: that is the same turn, so no second message. The
        first turn's id never gets one. Background, like the verdict: it never breaks the turn."""
        if self._voz_de_quem_chamou is None or t.sem_aviso or t.avisou_quem_chamou:
            return
        pi = t.pi_turno
        if not isinstance(pi, int) or isinstance(pi, bool) or pi < 1 or pi in self._quem_chamou_avisado:
            return
        if self._turno1 is not None and pi == self._turno1.pi_turno:
            return
        for w in t.d.registro()["windows"]:
            if self._e_quem_abriu(t, w["i"]):
                t.avisou_quem_chamou = True
                self._quem_chamou_avisado.add(pi)
                self._segundo_plano(self._voz_depois(pi, t.pi_parou))
                return

    async def _voz_depois(self, turn_id, turno_acabou):
        try:
            await self._voz_de_quem_chamou(turn_id, turno_acabou)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - o aviso é melhor esforço; o áudio segue
            logger.warning(f"voice-gate [{self._sessao}] aviso de quem chamou falhou (turno {turn_id})")

    # ---- janelas: pontuar, prazo e veredito ---------------------------------

    def _segundo_plano(self, coro):
        tarefa = asyncio.get_running_loop().create_task(coro)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)
        return tarefa

    def _agendar(self, t, i, pcm):
        t.janelas[i] = pcm
        self._fo_drenar()
        t.prazos[i] = self._segundo_plano(self._prazo_depois(t, i))
        self._segundo_plano(self._pontuar_depois(t, i, pcm, self._referencia_para(t)))

    def _referencia_para(self, t):
        """The conversation reference for a window of turn `t`, or None. Only follow-ups after the Pi's first turn is
        over use it, and only when that turn was scored (at least one window vector, so at least 1.5 s of audio) in a
        quiet room by its own room report (spec 2026-12-14 C4). It is rebuilt from memory on each call: the report is
        judged as it stands, never remembered as quiet."""
        src = self._turno1
        if src is None or t is src or not self._pi_parou_1 or not src.vetores:
            return None
        if not room_is_quiet(self._sala()):
            return None
        return reference_vector([src.vetores[i] for i in sorted(src.vetores)])

    async def _pontuar_depois(self, t, i, pcm, referencia=None):
        r, razao = None, "indisponivel"
        try:
            if referencia is None:
                r = await self._pontuar(self._sat_id, pcm)
            else:
                r = await self._pontuar(self._sat_id, pcm, reference=referencia, reference_threshold=REFERENCE_THRESHOLD)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - falha do agente = fail open, nunca levanta
            logger.warning(f"voice-gate [{self._sessao}] pontuar falhou (sat={self._sat_id})")
            r = None
        disponivel = isinstance(r, dict) and bool(r.get("available"))
        score = person = identidade = None
        if disponivel:
            score, person = r.get("score"), r.get("best")
            identidade = r.get("identity")  # 22/12: an agent from before Task 10 sends none: None
            razao = "sem_nota"
            if referencia is not None and r.get("person") == REFERENCIA:
                person = REFERENCIA  # only believed when a reference was sent: it took a window the profiles refused
            if t is self._turno1 and _vetor_valido(r.get("vector")):
                t.vetores[i] = [float(x) for x in r["vector"]]  # memory only: never in the turn record or on disk
        if score is None:
            self._marcar_indisponivel()
        else:
            _INDISP.pop(self._sat_id, None)
        self._fo_drenar()
        async with self._lock:
            tarefa = t.prazos.pop(i, None)
            if tarefa is not None:
                tarefa.cancel()
                if score is not None:  # I1: nota a tempo com o portão fora = recuperação
                    self._recuperou()
            if disponivel and not self._limiar_definido and isinstance(r.get("threshold"), (int, float)) \
                    and math.isfinite(r["threshold"]):
                self._limiar, self._limiar_definido = float(r["threshold"]), True
                t.d.ajustar_limiar(self._limiar)  # I3: o primeiro veredito já usa o limiar calibrado
                t.limiar = self._limiar
            if t is not self._turno:
                return
            if score is None:
                person = None
            if score is not None and person != REFERENCIA and isinstance(identidade, str) and identidade:
                t.identidades[i] = identidade
            await self._executar(t, t.d.nota(i, score, person), razao)
            self._avisar_quem_chamou(t)
            self._checar_fim(t)

    async def _prazo_depois(self, t, i):
        try:
            await asyncio.sleep(self._prazo_s)
        except asyncio.CancelledError:
            return
        async with self._lock:
            t.prazos.pop(i, None)
            if t is not self._turno:
                return
            await self._executar(t, t.d.prazo(i), "atraso")
            self._checar_fim(t)

    # ---- fim do turno --------------------------------------------------------

    def _encerrar(self, t):
        self._turno = None
        if t.conta:
            self._protegido = False
        t.resolvido.set()
        for tarefa in t.prazos.values():
            tarefa.cancel()
        t.prazos.clear()
        rec = t.d.registro()
        self._ultimo_descartado = rec["action"] == "dropped"
        if rec["action"] == "dropped":
            self._avisar_veredito(t, "dropped")
        elif rec["action"] == "trimmed":
            self._avisar_veredito(t, "ended")
        if rec["action"] in ("forwarded", "trimmed"):
            for w in rec["windows"]:
                if w["score"] >= t.limiar + MARGEM_REFINO and w["person"] and w["person"] != REFERENCIA \
                        and w["i"] in t.janelas:
                    self._segundo_plano(self._refinar_depois(w["person"], t.janelas[w["i"]]))
        if not t.sem_aviso and turno_para_aprender(rec, t.limiar) and len(self.para_aprender) < COLETA_MAX_TURNOS \
                and len(t.d._buf) >= RATE * 2 * 3:
            self.para_aprender.append((t.pi_turno, bytes(t.d._buf[:int(COLETA_MAX_S * RATE) * 2])))
        if t.descartado:
            acao = "dropped" if rec["action"] == "dropped" else "trimmed"
            self._segundo_plano(_em_thread(self._guarda.gravar, self._sessao, t.n, acao, bytes(t.descartado)))
        try:
            self._ao_registrar(rec, t.n)
        except Exception:  # noqa: BLE001
            logger.exception("voice-gate: falha ao registrar o turno")

    async def _refinar_depois(self, pessoa, pcm):
        try:
            await self._refinar(self._sat_id, pessoa, pcm)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - refinar é melhor esforço
            logger.warning(f"voice-gate [{self._sessao}] refinar falhou (sat={self._sat_id})")

    # ---- fail open: aviso ao agente -----------------------------------------

    def _avisar_fail_open(self, razao):
        self._fo_avisou = True
        if self._sat_id in _FO_ATIVO:  # I1: o portão já estava fora; o "start" desta falha continua valendo
            return
        self._fo_since = time.strftime("%H:%M")
        self._fo_razao = razao
        _FO_ATIVO[self._sat_id] = {"since": self._fo_since, "razao": razao}
        logger.warning(f"voice-gate [{self._sessao}] fail open ({razao}) sat={self._sat_id}")
        _FILAS_FO.setdefault(self._sat_id, []).append(("start", self._fo_since, razao))
        self._fo_drenar()

    def _recuperou(self):
        """I1: o "end" sai só quando o portão volta a pontuar a tempo (nunca no fim da conversa)."""
        ativo = _FO_ATIVO.pop(self._sat_id, None)
        self._fo_avisou = False  # the next failure is a new one, also in this conversation
        if ativo is None:
            return
        logger.info(f"voice-gate [{self._sessao}] portão voltou sat={self._sat_id}")
        _FILAS_FO.setdefault(self._sat_id, []).append(("end", ativo["since"], ativo["razao"]))
        self._fo_drenar()

    def _marcar_indisponivel(self):
        _INDISP[self._sat_id] = self._relogio() + self._indisp_ttl_s

    def _indisponivel(self):
        return _INDISP.get(self._sat_id, 0.0) > self._relogio()

    def _fo_drenar(self):
        if self._sat_id in _DRENANDO or not _FILAS_FO.get(self._sat_id):
            return
        # 21/12: marked here, not in the task: two calls in the same step would start two drains of the same queue
        _DRENANDO.add(self._sat_id)
        self._segundo_plano(self._fo_drenar_laco()).add_done_callback(self._fo_cancelada)

    def _fo_cancelada(self, tarefa):
        """A task cancelled before its first step never reaches its own `finally`."""
        if tarefa.cancelled():
            _DRENANDO.discard(self._sat_id)

    async def _fo_drenar_laco(self):
        sat = self._sat_id
        try:
            fila = _FILAS_FO.get(sat, [])
            while fila:
                estado, since, razao = fila[0]
                try:
                    ok = bool(await self._reportar(sat, estado, since, razao))
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    return  # fica na fila: reenvia no próximo contato
                fila.pop(0)
        finally:
            _DRENANDO.discard(sat)
