"""DoA do XVF3800: direção de quem disse a palavra e trava de feixe (spec 2026-11-17-xvf3800-support).

Fonte (desde 04/12, commit 0407332): o feixe livre, `AEC_AZIMUTH_VALUES[2]` (radianos). Cada leitura pesa a sua energia
(`AEC_SPENERGY_VALUES[2]`); sem energia positiva e finita, ou sem azimute finito, a leitura é silêncio (None). A leitura
contínua faz duas leituras USB a cada 80 ms, com buffer de 8 s. A palavra é reconhecida depois que termina, por isso a
direção é a média circular ponderada das leituras da janela da palavra, de −0,70 s a 0,0 s; só vale com ≥ 2 leituras e
resultante ≥ 0,8 (melhor não travar do que travar na TV).

Regra (dono, 17/11; a do projeto ESPHome da comunidade, revista em 21/11 e em 28/11): trava na palavra.
- Um feixe (v0): fica travado durante a primeira troca (o pedido E a resposta dela, nos dois canais) e solta quando a
  primeira resposta termina (o microfone reabre ou a palavra a corta: `resposta_acabou`); no resto da conversa vale o
  comportamento de fábrica (segue quem anda).
- Dois feixes (MK2, desde 28/11): a trava dura a conversa inteira (`resposta_acabou` não solta); o teto de 90 s é renovado
  a cada fala de quem chamou (`renovar`), então uma trava pode passar de 90 s.
Solta também ao fechar a conversa, em erro, no teto de 90 s e na partida do programa (xvf_link.apply_startup).
Travar = `AEC_FIXEDBEAMSAZIMUTH_VALUES [θ, θ]` → `AEC_FIXEDBEAMSONOFF 1` → canal 1 do feixe travado (`AUDIO_MGR_OP_R
7 0`, seguro qualquer que seja o comportamento do auto-select) → canal 0, o da conversa, também (`AUDIO_MGR_OP_L 6 0`,
feixe focado processado 0), conferido por leitura; se a placa não confirmar `6 0`, o canal 0 volta a `8 0` e a trava
segue só no canal 1. Soltar = `AEC_FIXEDBEAMSONOFF 0` → `AUDIO_MGR_OP_R 7 3` → `AUDIO_MGR_OP_L 8 0`.

Diário (17/12): `wake_direction` e `two_beam_reaim` levam `poll_log`, a lista das leituras dos 1,5 s antes da palavra
(`[ms desde a decisão, azimute livre em graus, energia livre]`), sem áudio.
"""
import collections
import json
import math
import os
import threading
import time
import typing

JANELA_BUFFER_S = 8.0
JANELA_DIARIO_S = 1.5
PALAVRA_ANTES_S = 0.70
PALAVRA_DEPOIS_S = 0.0
MIN_LEITURAS = 2
RESULTANTE_MIN = 0.8
TETO_S = 90.0
PERIODO_LEITURA_S = 0.08
PAUSA_MINIMA_S = 0.02
REAPONTA_DISTANCIA_GRAUS = 30.0
TV_SETOR_GRAUS = 30.0
HISTORICO_S = 7 * 86400.0
MIN_HISTORICO = 10
TURNO_JANELA_S = 3.0  # soltar: as últimas 3 s do turno
SOLTA_MIN_LEITURAS = 5
SOLTA_SPAN_S = 1.0
SOLTA_GRAUS = 45.0
SOLTA_FRACAO = 0.8
TURNO_POLLS_LOG = 40


def _dif_graus(a: float, b: float) -> float:
    d = abs(math.degrees(a - b)) % 360
    return min(d, 360 - d)


def registro_polls(polls, agora: float) -> list:
    """Journal form of polls `(t, azimuth rad or None, energy or None)`: `[ms from `agora`, azimuth deg or None, energy
    (3 significant digits) or None]`. Numbers only, JSON-safe (NaN becomes None)."""
    out = []
    for t, az, e in polls:
        graus = None if az is None or not math.isfinite(az) else round(math.degrees(az), 1) % 360
        en = None if e is None or not math.isfinite(e) else float(f"{e:.3g}")
        out.append([round((t - agora) * 1000), graus, en])
    return out


class Medida(typing.NamedTuple):
    theta: float | None      # energy-weighted circular mean, radians in (-pi, pi]; None with no reading
    resultante: float        # 0..1; 0.0 with no reading
    n: int                   # readings (speech) in the window
    n_polls: int             # all polls in the window


class Direcao:
    def __init__(self, janela_s: float = JANELA_BUFFER_S):
        self._amostras = collections.deque()  # (t, azimuth rad or None for silence, weight: energy, 1.0 without bruto)
        self._polls = collections.deque()  # every poll, for the journal and the weight: (t, raw azimuth, energy)
        self._janela = janela_s
        self._lock = threading.Lock()

    def alimentar(self, t: float, az_rad, bruto=None) -> None:
        """`bruto` = (raw azimuth, energy) of the same poll: the energy is the weight, and a poll without a finite positive
        energy is silence. Without `bruto` the weight is 1.0. Every poll is kept for the journal (`polls`)."""
        az_b, e_b = (az_rad, None) if bruto is None else bruto
        peso_ok = bruto is None or (e_b is not None and math.isfinite(e_b) and e_b > 0)
        fala = az_rad is not None and math.isfinite(az_rad) and peso_ok
        with self._lock:
            peso = 1.0 if e_b is None else float(e_b)
            self._amostras.append((t, float(az_rad) if fala else None, peso if fala else 0.0))
            self._polls.append((t, None if az_b is None else float(az_b), None if e_b is None else float(e_b)))
            while self._amostras and self._amostras[0][0] < t - self._janela:
                self._amostras.popleft()
            while self._polls and self._polls[0][0] < t - self._janela:
                self._polls.popleft()

    def polls(self, agora: float, janela_s: float = JANELA_DIARIO_S) -> list:
        """Journal list of the polls in [agora - janela_s, agora] (see `registro_polls`)."""
        with self._lock:
            na_janela = [p for p in self._polls if agora - janela_s <= p[0] <= agora]
        return registro_polls(na_janela, agora)

    def polls_entre(self, ini: float, fim: float, agora: float, maximo: int = TURNO_POLLS_LOG) -> list:
        """Lista do diário das leituras em [ini, fim], as últimas `maximo` (ver `registro_polls`)."""
        with self._lock:
            na_janela = [p for p in self._polls if ini <= p[0] <= fim]
        return registro_polls(na_janela[-maximo:], agora)

    def _leituras_locked(self, ini: float, fim: float) -> list:
        """Speech readings in [ini, fim]: [(t, azimuth rad, weight)]. The caller holds self._lock."""
        return [(t, a, w) for t, a, w in self._amostras if a is not None and ini <= t <= fim]

    def leituras(self, ini: float, fim: float) -> list:
        """Speech readings in [ini, fim] (both limits inclusive): [(t, azimuth rad, weight)]. Silence is left out."""
        with self._lock:
            return self._leituras_locked(ini, fim)

    def medir(self, ini: float, fim: float, excluir=None) -> Medida:
        """Speech readings in [ini, fim], weighted by energy. `excluir` = (theta_rad, meia_largura_graus): readings inside
        that sector (the TV) do not count; the poll count does."""
        with self._lock:
            falas = [(a, w) for _, a, w in self._leituras_locked(ini, fim)]
            n_polls = sum(1 for t, _, _ in self._amostras if ini <= t <= fim)
        if excluir is not None:
            centro, meia = excluir
            falas = [(a, w) for a, w in falas if _dif_graus(a, centro) > meia]
        if not falas:
            return Medida(None, 0.0, 0, n_polls)
        sx = sum(w * math.cos(a) for a, w in falas)
        sy = sum(w * math.sin(a) for a, w in falas)
        total = sum(w for _, w in falas)
        return Medida(math.atan2(sy, sx), math.hypot(sx, sy) / total, len(falas), n_polls)

    def decidir(self, em: float, excluir=None):
        """Direction (radians) of the word said at `em`: the readings of [em - PALAVRA_ANTES_S, em + PALAVRA_DEPOIS_S].
        None with fewer than MIN_LEITURAS readings or a resultant below RESULTANTE_MIN. `excluir` as in `medir`."""
        m = self.medir(em - PALAVRA_ANTES_S, em + PALAVRA_DEPOIS_S, excluir)
        if m.n < MIN_LEITURAS or m.resultante < RESULTANTE_MIN:
            return None
        return m.theta


class DirecaoDoTurno:
    """As últimas 3 falas da conversa, pelo id do turno (soltar, spec parte 4). O turno abre na mensagem que o começa e
    fecha onde a janela do bot fecha; o satélite o julga com `conferir`."""
    GUARDA = 3

    def __init__(self):
        self._turnos = collections.OrderedDict()  # id do turno -> [início, fim ou None enquanto aberto]
        self.pendente = None  # id de um turno aberto que o servidor já encerrou: julgado quando fechar

    def comecou(self, t: float, turn_id) -> None:
        """Abre um turno. Id já conhecido (aberto ou fechado) não faz nada; o turno aberto termina onde o novo começa.
        Um turno `pendente` fechado assim não é julgado (`parou` não o devolve): a trava fica."""
        if turn_id is None or turn_id in self._turnos:
            return
        for v in self._turnos.values():
            if v[1] is None:
                v[1] = t
        self._turnos[turn_id] = [t, None]
        while len(self._turnos) > self.GUARDA:
            self._turnos.popitem(last=False)

    def parou(self, t: float, pausa_s: float):
        """Fecha o turno aberto em max(início, t - pausa_s), o fim da fala antes da pausa. Devolve o id."""
        for tid, v in self._turnos.items():
            if v[1] is None:
                v[1] = max(v[0], t - pausa_s)
                return tid
        return None

    def zerar(self) -> None:
        self._turnos.clear()
        self.pendente = None

    def conferir(self, direcao: "Direcao", agora: float, theta_a: float, turn_id: int, turno_acabou: bool):
        """Julga as leituras do turno `turn_id` contra o feixe `theta_a` (radianos). None para turno desconhecido e para
        turno aberto que o servidor já encerrou (fica em `pendente`, julgado quando o turno fechar)."""
        self.pendente = None  # cada chamada limpa
        if turn_id not in self._turnos:
            return None
        ini, fim = self._turnos[turn_id]
        aberto = fim is None
        if aberto and turno_acabou:
            self.pendente = turn_id
            return None
        fim = agora if aberto else fim
        ini = max(ini, fim - TURNO_JANELA_S)
        m = direcao.medir(ini, fim)
        leit = direcao.leituras(ini, fim)
        n = len(leit)
        span = (max(t for t, _, _ in leit) - min(t for t, _, _ in leit)) if n else 0.0
        longe = sum(1 for _, a, _ in leit if _dif_graus(a, theta_a) > SOLTA_GRAUS)
        off = _dif_graus(m.theta, theta_a) if m.theta is not None else None
        if n < SOLTA_MIN_LEITURAS or span < SOLTA_SPAN_S:
            resultado = "few_readings"
            if aberto:
                self.pendente = turn_id
        elif m.resultante < RESULTANTE_MIN:
            resultado = "scattered"
        elif off <= SOLTA_GRAUS:
            resultado = "near"
        elif longe / n < SOLTA_FRACAO:
            resultado = "mixed"
        else:
            resultado = "moved"
        return {
            "turn_id": turn_id,
            "result": resultado,
            "to_deg": None if m.theta is None else round(math.degrees(m.theta) % 360, 1),
            "off_deg": None if off is None else round(off, 1),
            "resultant": round(m.resultante, 2),
            "n": n,
            "span_ms": None if n == 0 else round(span * 1000),
            "far": None if n == 0 else round(longe / n, 2),
            "poll_log": direcao.polls_entre(ini, fim, agora),
        }


class TravaFeixe:
    def __init__(self, link, log, teto_s: float = TETO_S, relogio=time.monotonic):
        """`log` aceita str (linha de diário) ou dict (evento; o programa imprime como JSON de topo)."""
        self._link, self._log, self._teto, self._relogio = link, log, teto_s, relogio
        self.travado, self._desde = False, None
        self.soltura_pendente = False  # a write of the release failed: the next close writes it again
        self.theta_a, self.theta_t = None, None
        self.travada_desde, self.motivo_soltura = None, None
        self.soltada_em = None  # when the beams were last released (the lock duration ends there, not at the close)

    def nova_conversa(self) -> None:
        """A new conversation starts: forget the previous lock's start, release time and reason, so a conversation that
        does not lock reports no lock (`two_beam_summary`). A live lock is left alone."""
        if not self.travado:
            self.travada_desde, self.motivo_soltura, self.soltada_em = None, None, None

    def _sufixo_tv(self) -> str:
        return "" if self.theta_t is None else f", beam_t_deg={math.degrees(self.theta_t) % 360:.0f}"

    def travar(self, theta_a: float, theta_t=None, elev_t: float = 0.0) -> bool:
        theta_a = theta_a % (2 * math.pi)  # o firmware espera [0, 2π); a média circular devolve (−π, π]
        if theta_t is not None:
            theta_t = theta_t % (2 * math.pi)
        self.soltura_pendente = False  # the new lock writes the board again
        ok = self._link.write("AEC_FIXEDBEAMSAZIMUTH_VALUES", [theta_a, theta_a if theta_t is None else theta_t])
        if ok and theta_t is not None:
            ok = self._link.write("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, elev_t])
        ok = (ok and self._link.write("AEC_FIXEDBEAMSONOFF", [1])
              and self._link.write("AUDIO_MGR_OP_R", [7, 0]))
        if ok:
            # the conversation audio is channel 0 (since 18/11): lock it too, and confirm the board took it
            if not (self._link.write("AUDIO_MGR_OP_L", [6, 0]) and self._link.read("AUDIO_MGR_OP_L") == [6, 0]):
                self._link.write("AUDIO_MGR_OP_L", [8, 0])
                self._log("trava de feixe: canal 0 ficou no 8 0")
        if not ok:
            self._log("trava de feixe: falha ao travar; volta ao modo de fábrica")
            self.travado = True  # para o soltar escrever
            self.soltar("error")
            return False
        self.theta_a, self.theta_t = theta_a, theta_t
        self.travado, self._desde = True, self._relogio()
        self.travada_desde, self.motivo_soltura, self.soltada_em = self._desde, None, None
        self._log(f"trava de feixe: travada em {math.degrees(theta_a) % 360:.0f}°{self._sufixo_tv()}")
        return True

    def reapontar(self, theta_a: float, causa: str = "wake_word", polls: int = 0, poll_log=None) -> bool:
        """Re-aim beam A only: rewrite the azimuth pair [θa, current θt]; the TV beam stays."""
        if not self.travado:
            return False
        theta_a = theta_a % (2 * math.pi)
        ok = self._link.write("AEC_FIXEDBEAMSAZIMUTH_VALUES",
                              [theta_a, theta_a if self.theta_t is None else self.theta_t])
        if ok:
            antes = self.theta_a
            self.theta_a = theta_a
            evento = {"cause": causa, "from_deg": round(math.degrees(antes) % 360, 1),
                      "to_deg": round(math.degrees(theta_a) % 360, 1), "polls": polls}
            if poll_log is not None:
                evento["poll_log"] = poll_log
            self._log({"two_beam_reaim": evento})
        return ok

    def renovar(self) -> None:
        """Re-arm the ceiling from now (a turn is still going on)."""
        if self.travado:
            self._desde = self._relogio()

    def _escrever_soltura(self) -> bool:
        ok = self._link.write("AEC_FIXEDBEAMSONOFF", [0])
        ok = self._link.write("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]) and ok
        ok = self._link.write("AUDIO_MGR_OP_R", [7, 3]) and ok
        ok = self._link.write("AUDIO_MGR_OP_L", [8, 0]) and ok
        self.soltura_pendente = not ok
        return ok

    def soltar(self, motivo: str = "closed") -> bool:
        if not self.travado:
            if not self.soltura_pendente:
                return True
            ok = self._escrever_soltura()
            self._log("trava de feixe: soltura escrita de novo" + ("" if ok else " (com falha de USB)"))
            return ok
        sufixo = self._sufixo_tv()
        ok = self._escrever_soltura()
        self.travado, self._desde = False, None
        self.theta_a, self.theta_t = None, None
        self.motivo_soltura, self.soltada_em = motivo, self._relogio()
        self._log("trava de feixe: solta" + sufixo + ("" if ok else " (com falha de USB)"))
        return ok

    def tique(self) -> None:
        if self.travado and self._desde is not None and self._relogio() - self._desde > self._teto:
            self._log("trava de feixe: teto de 90 s")
            self.soltar("ceiling90")


class Regra:
    """Quando travar e soltar (regra do ESPHome). `ligada()` lê o switch Beam lock.

    Dois feixes (`dois_feixes()` verdadeiro): trava o feixe do falante e o da TV (`tv()` = (theta_rad, elev_rad) ou None)
    durante a conversa inteira, e ignora o switch Beam lock (os feixes fazem parte do recurso)."""
    def __init__(self, direcao: Direcao, trava: TravaFeixe, ligada, dois_feixes=lambda: False, tv=lambda: None):
        """`direcao` is the buffer the word decides from (the free beam)."""
        self.direcao, self.trava, self._ligada = direcao, trava, ligada
        self._dois_feixes, self._tv = dois_feixes, tv
        self.dois_feixes_ativo = False
        self.ultima_decisao = ""
        self.ultima_direcao = {}  # {"free_deg", "free_mean_deg", "resultant", "n_free", "n_polls", "word_ms", "window_ms",
        # "poll_log"} from the last word that tried to decide
        self.ocupada = False  # the TV calibration owns the board: no lock on a wake word meanwhile

    def palavra(self, agora: float, em: float | None = None):
        """Na palavra: trava se a direção for consistente; devolve os graus para o anel. `em` = hora da captura da palavra
        (None = `agora`); a janela da decisão fica em torno de `em`."""
        em = agora if em is None else em
        self.ultima_direcao = {}  # reset first: a word that does not try to decide must not carry the previous log
        self.trava.nova_conversa()  # and a new conversation starts with no memory of the previous lock
        if self.ocupada:
            self.ultima_decisao = "board_busy"
            return None
        if self._dois_feixes():
            return self._palavra_dois_feixes(agora, em)
        if not self._ligada():
            return None
        self._registrar_direcoes(agora, em)
        theta = self.direcao.decidir(em)
        if theta is None or not self.trava.travar(theta):
            self.ultima_decisao = "lock_failed"
            return None
        self.ultima_decisao = "locked"
        return math.degrees(theta) % 360

    def _registrar_direcoes(self, agora: float, em: float) -> None:
        livre = self.direcao.decidir(em)
        medida = self.direcao.medir(em - PALAVRA_ANTES_S, em + PALAVRA_DEPOIS_S)
        self.ultima_direcao = {
            "free_deg": None if livre is None else round(math.degrees(livre) % 360, 1),
            "free_mean_deg": None if medida.theta is None else round(math.degrees(medida.theta) % 360, 1),
            "resultant": round(medida.resultante, 2),
            "n_free": medida.n,
            "n_polls": medida.n_polls,
            "word_ms": round((em - agora) * 1000),
            "window_ms": [round((em - PALAVRA_ANTES_S - agora) * 1000), round((em + PALAVRA_DEPOIS_S - agora) * 1000)],
            "poll_log": self.direcao.polls(agora),
        }

    def _palavra_dois_feixes(self, agora: float, em: float):
        self._registrar_direcoes(agora, em)
        tv = self._tv()
        theta = self.direcao.decidir(em)
        excluida = False
        if theta is None and tv is not None:
            theta = self.direcao.decidir(em, excluir=(tv[0], TV_SETOR_GRAUS))
            excluida = theta is not None
        ok = theta is not None and (self.trava.travar(theta, tv[0], tv[1]) if tv is not None
                                    else self.trava.travar(theta))
        if not ok:
            self.ultima_decisao = "lock_failed"
            return None
        self.ultima_decisao = "locked_tv_excluded" if excluida else "locked"
        self.dois_feixes_ativo = True
        return math.degrees(theta) % 360

    def resposta_acabou(self) -> None:
        """The first answer ended (mic reopened, or the word cut her): release the lock, unless it is a whole-conversation one."""
        if self.dois_feixes_ativo:
            return
        if self.trava.travado:
            self.trava.soltar()

    def conversa_fechou(self) -> None:
        self.trava.soltar()
        self.dois_feixes_ativo = False


def registrar_direcao(caminho: str, theta: float, agora: float) -> None:
    """Append one caller direction (degrees) to an NDJSON file, pruning lines older than 7 days."""
    mantidas = [r for r in _ler_direcoes(caminho) if r["t"] >= agora - HISTORICO_S]
    mantidas.append({"t": agora, "deg": round(math.degrees(theta) % 360, 1)})
    tmp = caminho + ".tmp"
    with open(tmp, "w") as f:
        f.write("".join(json.dumps(r) + "\n" for r in mantidas))
    os.replace(tmp, caminho)


def _ler_direcoes(caminho: str) -> list:
    try:
        with open(caminho) as f:
            linhas = f.read().splitlines()
    except OSError:
        return []
    out = []
    for ln in linhas:
        try:
            r = json.loads(ln)
            out.append({"t": float(r["t"]), "deg": float(r["deg"])})
        except (ValueError, KeyError, TypeError):
            continue
    return out


def mediana_direcoes(caminho: str, agora: float):
    """Circular median (radians, [0, 2π)) of the last 7 days; None with fewer than 10 lines."""
    graus = [r["deg"] for r in _ler_direcoes(caminho) if r["t"] >= agora - HISTORICO_S]
    if len(graus) < MIN_HISTORICO:
        return None
    melhor = min(graus, key=lambda c: sum(_dif_graus(math.radians(c), math.radians(g)) for g in graus))
    return math.radians(melhor) % (2 * math.pi)


def direcao_da_palavra(direcao: Direcao, em: float, tv=None, theta_a=None):
    """Direction (radians) of a wake word said inside a two-beam conversation: the TV sector never counts. `direcao` is
    fed by the free-running beam (the fixed beams only ever report theta_a or theta_t). Within REAPONTA_DISTANCIA_GRAUS
    of the current beam A there is nothing to re-aim: None."""
    if tv is not None:
        theta = direcao.decidir(em, excluir=(tv[0], TV_SETOR_GRAUS))
    else:
        theta = direcao.decidir(em)
    if theta is not None and theta_a is not None and _dif_graus(theta, theta_a) < REAPONTA_DISTANCIA_GRAUS:
        return None
    return theta


def ler_continuo(link, livre: Direcao, parar: threading.Event, relogio=time.monotonic,
                 periodo_s: float = PERIODO_LEITURA_S, energia=None, ativo=None) -> None:
    """Reader thread (XVF only), one cycle every `periodo_s` counted from its start: two bounded USB reads (energies,
    then the free azimuth). A USB failure becomes silence (the link already records it). The free beam feeds `livre`
    (it decides the word, spec 2026-12-01). With `ativo()` true, the energies feed `energia`."""
    espera = periodo_s
    while not parar.wait(espera):
        t0 = relogio()
        e = link.read_bounded("AEC_SPENERGY_VALUES")
        t = relogio()
        az = link.read_bounded("AEC_AZIMUTH_VALUES")
        az_livre = az[2] if az and len(az) > 2 else None
        e_livre = e[2] if e and len(e) > 2 else None
        livre.alimentar(t, az_livre if e_livre is not None and e_livre > 0 else None, bruto=(az_livre, e_livre))
        if energia is not None and ativo is not None and ativo():
            energia.atualizar(t, e)
        espera = max(PAUSA_MINIMA_S, periodo_s - (relogio() - t0))


CALIB_PERIODO_S = 0.125
CALIB_AZIMUTE_S = 20.0
CALIB_ELEVACAO_S = 3.0
CALIB_MIN_QUADROS = 40
CALIB_DISPERSAO_MAX_GRAUS = 30.0
CALIB_PERTO_DO_FALANTE_GRAUS = 45.0
CALIB_ELEVACOES = (0, 15, 30, 45, 60, 75)


def _mediana_circular(rads):
    return min(rads, key=lambda c: sum(_dif_graus(c, r) for r in rads)) % (2 * math.pi)


def _percentil90(valores):
    v = sorted(valores)
    return v[max(0, math.ceil(0.9 * len(v)) - 1)]


def aprender_tv(link, agora, dormir, parar, historico_rad, ocioso=None):
    """Learn where the TV is (spec D5). Blocking: the program runs it in a thread. Free beam azimuth for 20 s (circular
    median of the frames with energy), then a sweep of the fixed beam's elevation (3 s each, highest mean energy wins).
    Always releases the board at the end (`ocioso()` when given, else the factory routing). Returns result/reason/azimuth_deg/elevation_deg/spread_deg/frames and
    energy_by_elevation (the means, rounded; empty if the sweep did not run)."""
    r = {"result": "refused", "reason": None, "azimuth_deg": None, "elevation_deg": None, "spread_deg": None,
         "frames": 0, "energy_by_elevation": []}
    try:
        link.write("AEC_FIXEDBEAMSONOFF", [0])
        azimutes, t0 = [], agora()
        while agora() - t0 < CALIB_AZIMUTE_S:
            if parar():
                r["reason"] = "aborted"
                return r
            e, az = link.read_bounded("AEC_SPENERGY_VALUES"), link.read_bounded("AEC_AZIMUTH_VALUES")
            if e and az and len(e) > 2 and len(az) > 2 and e[2] > 0 and not math.isnan(az[2]):
                azimutes.append(az[2] % (2 * math.pi))
            dormir(CALIB_PERIODO_S)
        r["frames"] = len(azimutes)
        if len(azimutes) < CALIB_MIN_QUADROS:
            r["reason"] = "too_few_frames"
            return r
        theta = _mediana_circular(azimutes)
        dispersao = _percentil90([_dif_graus(a, theta) for a in azimutes])
        r["azimuth_deg"], r["spread_deg"] = round(math.degrees(theta) % 360, 1) % 360, round(dispersao, 1)
        if dispersao > CALIB_DISPERSAO_MAX_GRAUS:
            r["reason"] = "spread"
            return r
        if historico_rad is not None and _dif_graus(theta, historico_rad) <= CALIB_PERTO_DO_FALANTE_GRAUS:
            r["reason"] = "near_caller"
            return r
        medias = []
        for fi in CALIB_ELEVACOES:
            if parar():
                r["reason"] = "aborted"
                return r
            phi = math.radians(fi)
            link.write("AEC_FIXEDBEAMSAZIMUTH_VALUES", [theta, theta])
            link.write("AEC_FIXEDBEAMSELEVATION_VALUES", [phi, phi])
            link.write("AEC_FIXEDBEAMSONOFF", [1])
            soma, n, t1 = 0.0, 0, agora()
            while agora() - t1 < CALIB_ELEVACAO_S:
                if parar():
                    r["reason"] = "aborted"
                    return r
                e = link.read_bounded("AEC_SPENERGY_VALUES")
                if e:
                    soma, n = soma + e[0], n + 1
                dormir(CALIB_PERIODO_S)
            medias.append(soma / n if n else 0.0)
            r["energy_by_elevation"] = [round(m, 4) for m in medias]
        r["elevation_deg"] = CALIB_ELEVACOES[max(range(len(medias)), key=medias.__getitem__)]
        r["result"] = "stored"
        return r
    except Exception:  # noqa: BLE001 - a USB failure ends the routine; the cleanup below still runs
        r.update(result="refused", reason="error", elevation_deg=None)
        return r
    finally:
        if ocioso is not None:
            try:
                ocioso()
            except Exception:  # noqa: BLE001
                pass
        else:
            for nome, valores in (("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                                  ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])):
                try:
                    link.write(nome, valores)
                except Exception:  # noqa: BLE001
                    pass
