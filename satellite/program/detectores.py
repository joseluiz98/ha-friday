"""Detectores puros do satélite: transformam pontuações e áudio em eventos (testes: test_detectores.py)."""
import array
import math
import threading


class DetectorPalavra:
    """Dispara uma vez ao cruzar o limiar; só rearma quando a pontuação cai abaixo de 0.2.
    Porta de voz (06/10): só vale com `voz` (maior prob. do VAD nos últimos ~0,5 s) >= `limiar_voz`. Medido:
    19 "Friday" reais com voz >= 0,81; 11 disparos falsos com música da Echo com voz <= 0,25 (um com nota 0,99).
    Sem voz o detector segue armado. `limiar_voz=0` desliga a porta.
    Quase-ativação (spec 2026-10-15 D8): um episódio que passou de `limiar_quase` e terminou (nota < 0,2) sem
    disparar fica guardado com a nota e a voz máximas; `pegar_quase()` o devolve uma vez.
    Sussurro (spec 2026-10-20 D2): com `razao` (2-6 kHz / 100-600 Hz, dB) >= `limiar_sussurro` a palavra vale mesmo
    com voz baixa, e `ultimo_sussurro` diz que a ativação foi sussurrada. `limiar_sussurro=None` desliga.
    Paciência (02/11/2026): só dispara depois de `paciencia` quadros SEGUIDOS que passariam sozinhos (nota, voz ou
    sussurro); 1 = o detector de sempre. Medido offline na Sexta: 2 tirou ~60% dos disparos falsos da sombra."""
    def __init__(self, limiar: float, limiar_voz: float = 0.0, limiar_quase: float = 0.3, limiar_sussurro=None,
                 paciencia: int = 1):
        self.limiar, self.limiar_voz, self.limiar_quase, self._armado = limiar, limiar_voz, limiar_quase, True
        self.paciencia, self._seguidos = paciencia, 0
        self.limiar_sussurro, self.ultimo_sussurro = limiar_sussurro, False
        self._episodio, self._quase = None, None

    @property
    def armado(self) -> bool:
        return self._armado

    def alimentar(self, pontuacao: float, voz: float = 1.0, razao=None) -> bool:
        if pontuacao >= self.limiar_quase:
            ep = self._episodio or {"nota": 0.0, "voz": 0.0, "disparou": False}
            ep["nota"], ep["voz"] = max(ep["nota"], pontuacao), max(ep["voz"], voz)
            self._episodio = ep
        sussurro = self.limiar_sussurro is not None and razao is not None and razao >= self.limiar_sussurro
        passa = pontuacao >= self.limiar and (voz >= self.limiar_voz or sussurro)
        self._seguidos = self._seguidos + 1 if passa else 0
        if self._armado and passa and self._seguidos >= self.paciencia:
            self._armado = False
            self.ultimo_sussurro = sussurro
            if self._episodio:
                self._episodio["disparou"] = True
            return True
        if pontuacao < 0.2:
            self._armado = True
            ep, self._episodio = self._episodio, None
            if ep and not ep["disparou"]:
                self._quase = {"nota": round(ep["nota"], 2), "voz": round(ep["voz"], 2)}
        return False

    def pegar_quase(self):
        q, self._quase = self._quase, None
        return q


def escolher_acao(modo: str, disparou: bool, ja_houve_evento: bool):
    """spec 2026-10-24: o que fazer quando uma palavra dispara. 'evento' acorda (uma vez por quadro, mesmo com
    duas palavras ativas); 'sombra' só registra; 'desligada' nunca chega aqui com efeito."""
    if modo == "ativa" and disparou and not ja_houve_evento:
        return "evento"
    if modo == "sombra" and disparou:
        return "sombra"
    return None


class EpisodioVerificador:
    """20/10: o openWakeWord TROCA a nota base (>= limiar do verificador) pela nota do verificador, e a base some;
    um "Friday" que o verificador rejeita cai para perto de zero e não deixava rastro. Um episódio = quadros seguidos
    em que o verificador foi consultado; se termina sem disparar, devolve uma vez a nota máxima dele e a voz máxima.
    Um episódio barrado com nota >= 0,3 também aparece como quase-ativação (são o mesmo "Friday")."""
    def __init__(self):
        self._ep = None

    def alimentar(self, consultado: bool, nota: float, voz: float, disparou: bool):
        if consultado:
            ep = self._ep or {"nota": 0.0, "voz": 0.0, "disparou": False}
            ep["nota"], ep["voz"] = max(ep["nota"], nota), max(ep["voz"], voz)
            ep["disparou"] = ep["disparou"] or disparou
            self._ep = ep
            return None
        ep, self._ep = self._ep, None
        if ep and not (ep["disparou"] or disparou):  # 26/12: com música a nota base acorda no quadro que fecha o episódio
            return {"nota": round(ep["nota"], 2), "voz": round(ep["voz"], 2)}
        return None


class PicoDaFala:
    """20/10 (instrumentação): a nota que o modelo base deu a cada trecho de fala, mesmo abaixo do "quase" (0,3).
    Mostra quanto tirou um "Friday" que não ativou. Quadro com o verificador consultado não entra em `pico_base`
    (o openWakeWord troca a nota base pela dele; consultado = base >= limiar_verificador). `pont=None` = inferência
    pulada (microfone aberto): não conta; trecho sem nenhum quadro julgado não emite."""
    def __init__(self):
        self._t = None

    def alimentar(self, evento, pont, consultado, nota_verificador, voz, disparou, extras=None):
        """`extras` (spec 2026-10-24): {nome: nota} das palavras extras não desligadas neste quadro."""
        if evento == "fala_comecou":
            self._t = {"pico_base": 0.0, "verificador_consultas": 0, "nota_verificador": 0.0, "voz": 0.0,
                       "quadros": 0, "julgados": 0, "ativou": False, "picos_extras": {}}
        t = self._t
        if t is None:
            return None
        if evento == "fala_parou":  # o quadro que fecha o trecho já é silêncio
            self._t = None
            if not t["julgados"]:
                return None
            r = {"pico_base": round(t["pico_base"], 2), "verificador_consultas": t["verificador_consultas"],
                 "nota_verificador": round(t["nota_verificador"], 2), "voz": round(t["voz"], 2),
                 "duracao_s": round(t["quadros"] * 0.08, 2), "ativou": t["ativou"]}
            if t["picos_extras"]:
                r["picos_extras"] = {n: round(v, 2) for n, v in t["picos_extras"].items()}
            return r
        t["quadros"] += 1
        if pont is not None:
            t["julgados"] += 1
            t["voz"] = max(t["voz"], voz)
            t["ativou"] = t["ativou"] or bool(disparou)
            for nome, v in (extras or {}).items():
                t["picos_extras"][nome] = max(t["picos_extras"].get(nome, 0.0), float(v))
            if consultado:
                t["verificador_consultas"] += 1
                t["nota_verificador"] = max(t["nota_verificador"], nota_verificador)
            else:
                t["pico_base"] = max(t["pico_base"], pont)
        return None


class DetectorFala:
    """VAD com histerese, em pedaços de 80 ms: começa após `comeca_apos` pedaços de fala e para após
    `para_apos` pedaços sem fala (padrão: 160 ms e 800 ms). `max_quadros` (opcional) é o teto de um turno:
    depois desse tanto de pedaços seguidos falando, emite "fala_parou" com `parou_por_teto` e o turno se divide.

    Modo proposta (spec 2026-12-14, protocolo de turnos): com `proposta_apos` (pedaços, 6 = 0,5 s) o detector emite
    "fala_pausa" ao completar esse silêncio e de novo a cada `proposta_cada` pedaços, até `para_apos`, que continua
    sendo o "fala_parou" (o limite absoluto da Pi). `silencio_s` é o silêncio visto no momento do evento. `retomou`
    fica verdadeiro no pedaço em que a fala volta depois de uma proposta (`pausa_seq` sobe: é a pausa seguinte);
    `encerrar()` fecha a fala em curso por decisão de fora (a próxima fala começa limpa)."""
    QUADRO_S = 0.08

    def __init__(self, limiar=0.5, comeca_apos=2, para_apos=10, max_quadros=None, proposta_apos=None, proposta_cada=3):
        self.limiar, self.comeca_apos, self.para_apos = limiar, comeca_apos, para_apos
        self.max_quadros = max_quadros
        self.proposta_apos, self.proposta_cada = proposta_apos, proposta_cada
        self.falando, self._seq = False, 0
        self.parou_por_teto, self._n_falando = False, 0
        self.pausa_seq, self.retomou, self._propos = 1, False, False

    @property
    def silencio_s(self) -> float:
        return round(self._seq * self.QUADRO_S, 2) if self.falando else 0.0

    def _novo_turno(self):
        self.pausa_seq, self.retomou, self._propos = 1, False, False

    def iniciar_falando(self):
        """Conversa sussurrada (spec 2026-10-20 §4.2): a fala já está em andamento; só o fim é emitido."""
        self.falando, self._seq = True, 0
        self.parou_por_teto, self._n_falando = False, 0
        self._novo_turno()

    def encerrar(self):
        """O servidor decidiu o fim do turno: a fala em curso acaba aqui, sem evento; a próxima começa limpa."""
        self.falando, self._seq = False, 0
        self.parou_por_teto, self._n_falando = False, 0
        self._novo_turno()

    def alimentar(self, prob: float):
        self.retomou = False
        e_fala = prob >= self.limiar
        evento = None
        if e_fala != self.falando:
            self._seq += 1
            if self._seq >= (self.comeca_apos if e_fala else self.para_apos):
                self.falando, self._seq = e_fala, 0
                evento = "fala_comecou" if e_fala else "fala_parou"
                self._novo_turno()
            elif (self.falando and self.proposta_apos is not None and self._seq >= self.proposta_apos
                  and (self._seq - self.proposta_apos) % self.proposta_cada == 0):
                evento, self._propos = "fala_pausa", True
        else:
            if self._propos and self._seq:  # a fala voltou dentro da pausa: a proposta anterior ficou velha
                self.retomou, self.pausa_seq, self._propos = True, self.pausa_seq + 1, False
            self._seq = 0
        if self.max_quadros is None:
            return evento
        if evento == "fala_comecou":
            self._n_falando, self.parou_por_teto = 0, False
        elif evento == "fala_parou":
            self.parou_por_teto = False
        elif self.falando:
            self._n_falando += 1
            if self._n_falando >= self.max_quadros:
                self.falando, self._seq, self._n_falando = False, 0, 0
                self.parou_por_teto = True
                self._novo_turno()
                return "fala_parou"
        return evento


class RelatorioSala:
    """A sala durante um turno (spec 2026-12-14, partes 5 e 6): o maior piso de ruído (dBFS), a maior energia dos
    feixes fora do travado (dB; None sem a leitura) e se a música dela tocou. Um turno com a TV ligada no meio aparece
    aqui mesmo que a palavra tenha sido dita numa sala quieta."""
    def __init__(self):
        self.iniciar()

    def iniciar(self):
        self._piso, self._fora, self._musica = None, None, False

    def alimentar(self, floor_dbfs, offbeam_db, music):
        if floor_dbfs is not None:
            self._piso = floor_dbfs if self._piso is None else max(self._piso, floor_dbfs)
        if offbeam_db is not None:
            self._fora = offbeam_db if self._fora is None else max(self._fora, offbeam_db)
        self._musica = self._musica or bool(music)

    def resumo(self) -> dict:
        return {"floor_dbfs": r1(self._piso), "offbeam_db": r1(self._fora), "music": self._musica}


class EnergiaFeixes:
    """Guarda as últimas energias dos feixes (AEC_SPENERGY_VALUES); escrita pela leitura da DoA, leitura pelo VAD."""
    def __init__(self):
        self._lock = threading.Lock()
        self._valores, self._t = None, None

    def atualizar(self, t, valores):
        """`valores` None = a leitura falhou: o último valor bom e seu instante ficam, e quem lê decide pela
        validade (1 s) se já está velho; uma falha isolada não vira passagem."""
        with self._lock:
            if valores is None or len(valores) < 3:
                return
            self._valores, self._t = (float(valores[0]), float(valores[1]), float(valores[2])), t

    def ultimas(self):
        with self._lock:
            return self._valores, self._t


class DetectorQuemChamou:
    """Classifica cada pedaço de 80 ms por quem fala (quem chamou / TV) com as energias dos dois feixes.
    Puro: sem I/O nem relógio (`agora` vem de fora)."""
    QUADRO_S = 0.08
    TRECHO_TV_MIN_S = 0.5

    def __init__(self, tv_configurada, margem_quem_chamou_db=3.0, margem_tv_db=6.0, silencio_quem_chamou_s=1.5,
                 pausa_s=0.8, limiar=0.5, validade_s=1.0):
        self.tv_configurada = tv_configurada
        self.margem_quem_chamou_db, self.margem_tv_db = margem_quem_chamou_db, margem_tv_db
        self.silencio_quem_chamou_s, self.pausa_s = silencio_quem_chamou_s, pausa_s
        self.limiar, self.validade_s = limiar, validade_s
        self.cortou_por_voz = False
        self.em_passagem, self.motivo_passagem = not tv_configurada, None if tv_configurada else "no_tv"
        self._em_segmento, self._t_ini_silencio, self._t_ult_caller = False, None, None
        self._corrida_tv, self._razoes_corrida, self._trecho = 0, [], None
        self.zerar_estatisticas()

    def zerar_estatisticas(self):
        self._frames = {"caller": 0, "tv": 0, "unclear": 0}
        self._razoes, self._tv_runs = [], 0

    def estatisticas(self):
        r = sorted(self._razoes)
        n = len(r)
        mediana = None if not n else (r[n // 2] if n % 2 else (r[n // 2 - 1] + r[n // 2]) / 2)
        return {"frames": dict(self._frames), "ratio_db_median": mediana, "tv_runs": self._tv_runs}

    def trecho_tv(self):
        t, self._trecho = self._trecho, None
        return t

    @staticmethod
    def _mediana(v):
        v = sorted(v)
        n = len(v)
        return None if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)

    def _fim_corrida_tv(self):
        s = self._corrida_tv * self.QUADRO_S
        if s >= self.TRECHO_TV_MIN_S:
            self._tv_runs += 1
            self._trecho = {"s": s, "ratio_db_median": self._mediana(self._razoes_corrida)}
        self._corrida_tv, self._razoes_corrida = 0, []

    def alimentar(self, prob, energias, t_energias, agora):
        motivo = None
        if not self.tv_configurada:
            motivo = "no_tv"
        elif energias is None or t_energias is None or agora - t_energias > self.validade_s:
            motivo = "stale"
        self.motivo_passagem, self.em_passagem = motivo, motivo is not None
        candidato = prob >= self.limiar
        if not candidato:
            classe, eff = "silence", 0.0
        elif motivo is not None:
            classe, eff = "unclear", prob
        else:
            eA, eT = energias[0], energias[1]
            razao = 10 * math.log10(eA / eT) if eA > 0 and eT > 0 else None
            if eA <= 0 and eT <= 0:  # the board reports no speech energy in either beam: nothing says who is talking
                classe, eff = "unclear", prob
            elif eT <= 0 or (razao is not None and razao >= self.margem_quem_chamou_db):
                classe, eff = "caller", 1.0
            elif eA <= 0 or (razao is not None and razao <= -self.margem_tv_db):
                classe, eff = "tv", 0.0
            else:
                classe, eff = "unclear", prob
            self._frames[classe] += 1
            if razao is not None:
                self._razoes.append(razao)
            if classe == "tv":
                self._corrida_tv += 1
                if razao is not None:
                    self._razoes_corrida.append(razao)
            elif self._corrida_tv:
                self._fim_corrida_tv()
        if classe != "tv" and self._corrida_tv:  # silêncio/passagem também encerram a corrida
            self._fim_corrida_tv()
        # segmento: começa no 1º quadro de fala depois de >= pausa_s de silêncio (silêncio medido no bruto)
        eff_bruto_fala = classe != "silence" and classe != "tv"
        if classe == "tv" or classe == "silence":
            if self._t_ini_silencio is None:
                self._t_ini_silencio = agora
            if agora - self._t_ini_silencio >= self.pausa_s:
                self._em_segmento, self._t_ult_caller = False, None
        else:
            if self._t_ini_silencio is not None and agora - self._t_ini_silencio >= self.pausa_s:
                self._em_segmento, self._t_ult_caller = False, None
            self._t_ini_silencio = None
            if not self._em_segmento:
                self._em_segmento, self._t_ult_caller, self.cortou_por_voz = True, None, False
        if classe == "caller":
            self._t_ult_caller = agora
            self.cortou_por_voz = False
        elif (classe == "unclear" and eff_bruto_fala and self._em_segmento and self._t_ult_caller is not None
              and agora - self._t_ult_caller >= self.silencio_quem_chamou_s):
            eff, self.cortou_por_voz = 0.0, True
        return eff, classe


def notas_simples(pred) -> dict:
    """07/12: as notas saem do modelo em numpy.float32, que o json recusa (`round` mantém o tipo). Converte na saída
    do modelo, antes de qualquer uso, igual para toda palavra."""
    return {palavra: float(nota) for palavra, nota in pred.items()}


def r1(x):
    return None if x is None else round(float(x), 1)


class JanelaPi:
    """Two-beam: is a Pi-driven speech window open at the bot (`speech_started` sent, no `speech_stopped` yet)?
    The maestro swallows `fala_parou` while a recado holds the mic, so the program closes the window itself."""
    def __init__(self):
        self.aberta = False

    def enviou(self, tipo):
        if tipo == "speech_started":
            self.aberta = True
        elif tipo == "speech_stopped":
            self.aberta = False


class ResumoDoisFeixes:
    """Accumulates one two-beam conversation for the single `two_beam_summary` line (pure, no I/O, no clock)."""
    CAIDO_S = 1.0  # a caller frame within this long after a TV run saves it from being a dropped candidate

    def __init__(self, falhas_ini=0):
        self.falhas_ini = falhas_ini
        self.turnos, self.por = 0, {"pause": 0, "caller_voice": 0, "ceiling": 0}
        self.frames = {"caller": 0, "tv": 0, "unclear": 0}
        self.tv_runs = self.candidatos = self.reaims = 0
        self.energia_stale_s = 0.0
        self._pend = None

    def somar(self, stats):
        for k, n in stats["frames"].items():
            self.frames[k] = self.frames.get(k, 0) + n
        self.tv_runs += stats.get("tv_runs", 0)

    def turno(self, por):
        """A speech_stopped really went to the bot (a swallowed `fala_parou` is not a turn)."""
        self.turnos += 1
        self.por[por] += 1

    def reapontou(self):
        self.reaims += 1

    def energia_ruim(self, s):
        self.energia_stale_s += s

    def trecho_tv(self, trecho, agora, mic_aberto, em_turno, estado):
        """A finished run of >= 0.5 s of TV frames: a candidate only with the mic open and no turn in progress."""
        if trecho is not None and mic_aberto and not em_turno:
            self._pend = (agora, trecho, estado)

    def quadro_quem_chamou(self):
        self._pend = None

    def candidato(self, agora):
        """The pending candidate once a full second passed without a caller frame; None otherwise (never twice)."""
        if self._pend is None or agora - self._pend[0] < self.CAIDO_S:
            return None
        _, trecho, estado = self._pend
        self._pend = None
        self.candidatos += 1
        return {"s": r1(trecho["s"]), "ratio_db_median": r1(trecho["ratio_db_median"]), "state": estado}

    def fechar(self, falhas, lock_s, release):
        return {"turns": self.turnos, "by": dict(self.por), "frames": dict(self.frames), "tv_runs": self.tv_runs,
                "dropped_candidates": self.candidatos, "reaims": self.reaims,
                "energy_stale_s": r1(self.energia_stale_s), "failed_reads": max(0, falhas - self.falhas_ini),
                "lock_s": r1(lock_s), "release": release}


class OuvidoDoisFeixes:
    """One two-beam conversation's listening, per frame (pure): wraps the caller detector, the energies shared with the
    DoA poll thread and the summary. Returns what to print; never prints, never per frame."""
    STALE_CARENCIA_S = 1.0  # at conversation start the first energy read is still on its way: not an episode yet

    def __init__(self, detector, energia, resumo, falhas=lambda: 0, quem_chamou_cada_s=1.0):
        self.det, self.energia, self.resumo, self._falhas = detector, energia, resumo, falhas
        self._cada, self._ult_post = quem_chamou_cada_s, None
        self._ult_tv, self._t_turno = None, None
        self._estado, self._t0, self._t_stale = None, None, None

    def tv_ativa(self, agora) -> bool:
        return self._ult_tv is not None and agora - self._ult_tv <= 1.0

    def alimentar(self, prob, agora, mic_aberto, em_turno, estado):
        """-> (probabilidade efetiva, postar `fala_quem_chamou`, linhas a imprimir)."""
        energias, t_en = self.energia.ultimas()
        eff, classe = self.det.alimentar(prob, energias, t_en, agora)
        linhas = []
        if energias is not None and energias[1] > 0 and t_en is not None and agora - t_en <= self.det.validade_s:
            self._ult_tv = agora
        self._energia(agora, linhas)
        self.resumo.trecho_tv(self.det.trecho_tv(), agora, mic_aberto, em_turno, estado)
        postar = False
        if classe == "caller":
            self.resumo.quadro_quem_chamou()
            if self._ult_post is None or agora - self._ult_post >= self._cada:
                self._ult_post, postar = agora, True
        cand = self.resumo.candidato(agora)
        if cand is not None:
            linhas.append({"two_beam_dropped_candidate": cand})
        return eff, postar, linhas

    def _energia(self, agora, linhas):
        if self._t0 is None:
            self._t0 = agora
        velha = self.det.motivo_passagem == "stale"
        if velha and self._estado != "stale":
            if self._estado == "ok" or agora - self._t0 >= self.STALE_CARENCIA_S:
                self._estado, self._t_stale = "stale", agora
                linhas.append({"two_beam_energy": {"state": "stale", "failed_reads": self._falhas() - self.resumo.falhas_ini,
                                                   "stale_s": 0.0}})
        elif not velha:
            if self._estado == "stale":
                dur = agora - self._t_stale
                self.resumo.energia_ruim(dur)
                linhas.append({"two_beam_energy": {"state": "ok", "failed_reads": self._falhas() - self.resumo.falhas_ini,
                                                   "stale_s": r1(dur)}})
            self._estado = "ok"

    def fala(self, evento, agora, teto, beam_a_deg, beam_t_deg):
        """`fala_comecou`/`fala_parou` from the speech detector -> (payload do speech_stopped ou None, linhas)."""
        if evento == "fala_comecou":
            self._t_turno = agora
            return None, []
        if evento != "fala_parou":
            return None, []
        por = "ceiling" if teto else "caller_voice" if self.det.cortou_por_voz else "pause"
        return self._fim(por, agora, beam_a_deg, beam_t_deg)

    def fim_agora(self, agora, beam_a_deg, beam_t_deg):
        """The program closes an open window by itself (the mic closed for a recado): same payload, counted as a pause."""
        return self._fim("pause", agora, beam_a_deg, beam_t_deg)

    def _fim(self, por, agora, beam_a_deg, beam_t_deg):
        stats = self.det.estatisticas()
        payload = {"frames": stats["frames"], "ratio_db_median": r1(stats["ratio_db_median"]),
                   "tv_runs": stats["tv_runs"], "by": por, "beam_a_deg": r1(beam_a_deg), "beam_t_deg": r1(beam_t_deg)}
        linhas = []
        if por == "ceiling":
            dur = 0.0 if self._t_turno is None else agora - self._t_turno
            linhas.append({"two_beam_turn_ceiling": {"turn_s": r1(dur), "frames": stats["frames"]}})
        self.resumo.somar(stats)  # the frames count whether or not the stop reaches the bot; the turn does not
        self.det.zerar_estatisticas()
        return payload, linhas

    def fechar(self, agora, lock_s, release):
        """The single `two_beam_summary` line, at close."""
        if self._estado == "stale" and self._t_stale is not None:
            self.resumo.energia_ruim(agora - self._t_stale)
        self.resumo.somar(self.det.estatisticas())
        self.det.zerar_estatisticas()
        return {"two_beam_summary": self.resumo.fechar(self._falhas(), lock_s, release)}


class DetectorMudo:
    """Mudo físico do Jabra = zeros digitais exatos (medido em 04/10). Entra após `pedacos` pedaços só de
    zeros (6 × 80 ms ≈ 0,5 s) e sai no primeiro pedaço com qualquer amostra diferente de zero.
    `desconhecido=True` (partida do programa, revisão final C1 de 08/10): começa em None e decide no primeiro
    sinal — False no primeiro pedaço com som, True após `pedacos` de zeros."""
    def __init__(self, pedacos=6, desconhecido=False):
        self.pedacos, self.mudo, self._zeros = pedacos, (None if desconhecido else False), 0

    def alimentar(self, pcm: bytes):
        if pcm.count(0) == len(pcm):
            self._zeros += 1
            if not self.mudo and self._zeros >= self.pedacos:
                self.mudo = True
                return True
            return None
        self._zeros = 0
        if self.mudo is not False:  # saindo do mudo, ou partida decidida
            self.mudo = False
            return False
        return None


MUDO = 0x04  # = hardware.BIT_MUDO_JABRA (sem importar hardware, que só existe na Pi)


class DetectorBotaoTelefone:
    """Botões de telefone do Jabra 410 (relatório HID 3, byte 1). O byte espelha o estado de telefone:
    bit 0x01 = fora do gancho, 0x10 = sinal de toque ("flash"). Devolve a COR do botão: "verde", "vermelho",
    "ambos" (alarme) ou None. Tabela medida em 06/10 e na bancada de 04/11 (spec 2026-11-04):
      luz comandada                       | verde                      | vermelho
      0x00 repouso                        | relatório com bit 0x01     | 0x00
      bit 0x01 (0x11 ouvindo, 0x01 cérebro,
        0x41 não perturbe)                | relatório com bit 0x10     | 0x00
      0x10 alarme                         | "ambos" (os dois mandam 10, 00: não se distinguem)
    A luz "ouvindo" é 0x11 desde 04/11 (visual idêntica à antiga 0x10, mas com o bit 0 o vermelho é distinguível).
    As luzes ecoam (entrar em 01 → 01; sair de 01 → 00; trocar a luz devolve um 00 igual ao do vermelho): ignorar
    `eco_s` após cada comando. `eco_s=1.2` (revisão final M9, 09/10): 0,6 s era apertado — com a CPU ocupada o eco
    pode chegar depois da janela e virar um toque falso, cortando a conversa recém-aberta; toques reais não
    acontecem a <1,2 s de uma troca de luz (que só ocorre em transição de estado, não em rajada).
    Um toque por `toque_s`."""
    def __init__(self, eco_s=1.2, toque_s=1.0):
        self.eco_s, self.toque_s = eco_s, toque_s
        self._last_command = (0x00, -1e9)  # (byte, instante) num atributo só: `comandou` também roda em threads de timer
        self._t_toque = -1e9

    def comandou(self, byte: int, agora: float):
        self._last_command = (byte, agora)

    def relatorio(self, byte: int, agora: float):
        byte &= ~MUDO  # v0.3.7: o bit do LED de mudo (0x04) não faz parte da tabela medida
        commanded, commanded_at = self._last_command  # lido uma vez: byte e instante do mesmo comando
        comandado = commanded & ~MUDO
        if agora - commanded_at < self.eco_s or agora - self._t_toque < self.toque_s:
            return None
        if comandado == 0x10:
            cor = "ambos"
        elif comandado & 0x01:  # 0x11/0x01/0x41 (medido 08/10 e 04/11): o verde liga o 0x10
            cor = "verde" if byte & 0x10 else ("vermelho" if byte == 0x00 else None)
        else:
            cor = "verde" if byte & 0x01 else ("vermelho" if byte == 0x00 else None)
        if cor:
            self._t_toque = agora
        return cor


class RejeicaoEpisodio:
    """Spec 2026-11-03 (detalhes da ativação): descobre a CAUSA real de um "Friday" que não ativou. Um episódio abre num
    quadro com nota >= limiar (ou com o verificador consultado) e fecha num quadro sem consulta e nota < 0,2; o quadro
    de fechamento é avaliado antes. Se nenhum quadro disparou, devolve uma vez: causa "paciencia" (nota e voz/sussurro
    passaram, faltou persistência), "sem_voz" (nota passou, voz não) ou "verificador" (a nota base caiu antes do
    limiar, o verificador rejeitou). Guarda o nome da PRIMEIRA gravação anotada no episódio. `quadros` (09/11) = quantos
    quadros o episódio durou, incluindo o de fechamento."""
    def __init__(self):
        self._ep = None

    def anotar_gravacao(self, nome):
        if self._ep is not None and self._ep["gravacao"] is None and nome is not None:
            self._ep["gravacao"] = nome

    def alimentar(self, nota, voz, limiar, limiar_voz, disparou, consultado=False, nota_verificador=None,
                  sussurro=False, razao=None):
        if self._ep is None and (nota >= limiar or consultado):
            self._ep = {"nota": 0.0, "voz": 0.0, "nv": None, "razao": None, "disparou": False,
                        "passou_nota": False, "passou_tudo": False, "gravacao": None, "quadros": 0}
        ep = self._ep
        if ep is None:
            return None
        ep["nota"], ep["voz"] = max(ep["nota"], nota), max(ep["voz"], voz)
        ep["quadros"] += 1
        if nota_verificador is not None:
            ep["nv"] = nota_verificador if ep["nv"] is None else max(ep["nv"], nota_verificador)
        if razao is not None:
            ep["razao"] = razao if ep["razao"] is None else max(ep["razao"], razao)
        ep["disparou"] = ep["disparou"] or bool(disparou)
        if nota >= limiar:
            ep["passou_nota"] = True
            if voz >= limiar_voz or sussurro:
                ep["passou_tudo"] = True
        if consultado or nota >= 0.2:
            return None
        self._ep = None
        if ep["disparou"]:
            return None
        causa = "paciencia" if ep["passou_tudo"] else ("sem_voz" if ep["passou_nota"] else "verificador")
        return {"causa": causa, "nota": round(ep["nota"], 2), "voz": round(ep["voz"], 2),
                "nota_verificador": None if ep["nv"] is None else round(ep["nv"], 2),
                "razao_sussurro_db": None if ep["razao"] is None else round(ep["razao"], 1),
                "gravacao": ep["gravacao"], "quadros": ep["quadros"]}


def trecho_do_episodio(contexto, quadros, antes=25):
    """09/11: o áudio de um episódio que só se resolve no fim (rejeição por paciência): os `quadros` do episódio mais
    `antes` pedaços de folga (~2 s, a palavra começa antes da nota subir), tirados do fim do contexto."""
    return list(contexto)[-(quadros + antes):]


# ---- spec 2026-11-04: portão de eco (a fala dela voltando pelo microfone), desligado por padrão
def rms_dbfs(pcm: bytes) -> float:
    """Nível RMS de PCM int16 em dBFS (0 = fundo de escala); -120.0 para silêncio digital."""
    a = array.array("h")
    a.frombytes(pcm[:len(pcm) - (len(pcm) % 2)])
    if not a:
        return -120.0
    soma = sum(x * x for x in a)
    if soma == 0:
        return -120.0
    return 20 * math.log10(math.sqrt(soma / len(a)) / 32768.0)


def portao_eco(pcm: bytes, ela_falando: bool, limiar_db) -> bytes:
    """Com ela falando, só deixa passar o que está bem acima do eco esperado (interrupção real). Sem limiar (None) ou
    com ela calada, o áudio passa inalterado; abaixo do limiar vira silêncio do mesmo tamanho."""
    if limiar_db is None or not ela_falando or rms_dbfs(pcm) >= limiar_db:
        return pcm
    return bytes(len(pcm))


class MedidorEco:
    """Mede (em dBFS) o microfone enquanto ela fala, para escolher o limiar do portão. `resumo()` zera."""
    def __init__(self):
        self._niveis, self._trava = [], threading.Lock()

    def alimentar(self, pcm: bytes):
        n = rms_dbfs(pcm)
        with self._trava:
            self._niveis.append(n)

    def resumo(self):
        with self._trava:
            niveis, self._niveis = sorted(self._niveis), []
        if not niveis:
            return None
        pos = lambda p: niveis[min(len(niveis) - 1, int(p * len(niveis)))]
        return {"p50": round(pos(0.5), 1), "p90": round(pos(0.9), 1), "max": round(niveis[-1], 1), "n": len(niveis)}
