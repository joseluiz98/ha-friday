"""Registro das conversas da Friday no NDJSON do CV (spec 2026-10-05 §4): mesmos campos, mode=friday.

Um turno vai da primeira transcrição do usuário (ou da entrega do cérebro) até ela parar de falar.
Só texto, nunca áudio. Lógica pura: roda sem o Pipecat.
"""
import json, logging, os, queue, threading
from datetime import datetime, timezone


def _iso(agora: float) -> str:
    return datetime.fromtimestamp(agora, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{int(agora * 1000) % 1000:03d}Z"


def _linha(chave, sessao, alvo, prompt, resposta, ok, erro, dur_ms, ferramentas, turno, agora, whisper=False,
           wake_word=None, speech_gate=None, user_speech=None, two_beam=None, pi_turns=False,
           speaker_gate=None, turn_mode=None):
    r = {"ts": _iso(agora), "prompt": prompt, "response": resposta, "ok": ok, "error": erro,
         "durationMs": dur_ms, "sessionKey": chave, "sessionId": sessao, "speakTarget": alvo,
         "warmState": None, "mode": "friday", "tools": ferramentas, "turnNumber": turno, "resumed": False}
    if whisper:  # 22/10: modo sussurro (spec 2026-10-20); sem o campo = conversa normal (retrocompatível)
        r["whisper"] = True
    if wake_word:  # 28/10: a palavra que abriu a conversa, só no 1º turno (Jarvis Logbook)
        r["wakeWord"] = wake_word
    if speech_gate:  # 12/11: quanto o portão de fala segurou o começo do turno, e se o descartou (<no speech>)
        r["speechGate"] = speech_gate
    if user_speech:  # 21/11: trechos da transcrição do usuário, do 1º ao último, e a maior pausa (fala da TV no fim)
        r["userSpeech"] = user_speech
    if turn_mode is not None:  # Tarefa 13b: "pi" (com a trava) ou "pi_unlocked" (sem a trava)
        r["turnMode"] = turn_mode
    elif pi_turns:  # 26/11: the Pi drove the turn (two-beam listening)
        r["turnMode"] = "pi"
    if speaker_gate:  # portão de voz: o que ele decidiu neste turno (+ activationId no 1º turno)
        r["speakerGate"] = speaker_gate
    if two_beam:  # per-turn stats the Pi measured (frames per class, ratio, tv runs, how it ended, beam angles)
        r["twoBeam"] = two_beam
    return r


class Turnos:
    def __init__(self, session_key: str, session_id: str, speak_target: str, whisper: bool = False,
                 wake_word: str | None = None, pi_turns: bool = False, turn_mode: str | None = None):
        self.pi_turns = bool(pi_turns)
        self.turn_mode = turn_mode
        self.chave, self.sessao, self.alvo = session_key, session_id, speak_target
        self.whisper = bool(whisper)
        self.wake_word = wake_word
        self.numero = 0
        self._linhas_de_segmento = 0  # linhas de segmento extra (portao_voz) que já gastaram um número
        self._corte_portao = 0       # I7: turnos do portão até este número já pertencem a uma conversa encerrada
        self._portao_turnos = None   # I7: quantos turnos o portão já abriu (função, ligada pelo bot)
        self._novo()

    def _novo(self):
        self._usuario, self._ela, self._ferramentas, self._t_usuario = [], [], [], None
        self._ids = set()
        self._portao = []
        self._two_beam = None  # last `speech_stopped` payload of the turn, with tv_active ORed over the turn
        self._tv_active = False
        self._speaker_gate = None
        self._t_trechos = []  # hora de cada trecho da transcrição do usuário (não conta a entrega do cérebro)

    def dois_feixes(self, d):
        """`speech_started`/`speech_stopped` data from the Pi: keeps the last stopped payload, ORs `tv_active`."""
        if not isinstance(d, dict) or not d:
            return
        if d.get("tv_active") is True:
            self._tv_active = True
        if "frames" in d or "by" in d:
            self._two_beam = dict(d)

    def ligar_portao(self, turnos_abertos):
        """I7: `turnos_abertos()` devolve quantos turnos o portão já abriu (PortaoDeVoz.turnos_abertos)."""
        self._portao_turnos = turnos_abertos

    def portao_voz(self, d, n=None, agora=None):
        """Registro do portão de voz (PortaoDeVoz, ao encerrar o turno n do portão).

        Devolve uma linha própria quando o turno não pertence a esta conversa: descartado (sem resposta da Friday),
        fechado depois da fala da Friday, ou um segundo segmento na mesma conversa (o 1º já ficou guardado). Senão,
        guarda o registro para a linha desta conversa."""
        if not (isinstance(d, dict) and d):
            return None
        if d.get("action") == "dropped" or (n is not None and n <= self._corte_portao):
            return self._linha_do_portao(d, agora if agora is not None else 0.0)
        if self._speaker_gate is not None:  # segundo segmento da conversa: linha própria
            return self._linha_do_portao(d, agora if agora is not None else 0.0)
        self._speaker_gate = dict(d)
        return None

    def _linha_do_portao(self, d, agora: float):
        """Linha própria de um registro do portão (sem prompt nem resposta). Gasta um número e conta como linha de
        segmento, para a palavra que abriu a conversa continuar na 1ª linha de conversa de verdade."""
        self.numero += 1
        self._linhas_de_segmento += 1
        return _linha(self.chave, self.sessao, self.alvo, "", "", True, None, None, [], self.numero,
                      agora, self.whisper, speaker_gate=dict(d), pi_turns=self.pi_turns, turn_mode=self.turn_mode)

    def usuario(self, texto: str, agora: float):
        self._usuario.append(texto)
        self._t_usuario = agora
        self._t_trechos.append(agora)

    def entrega_do_cerebro(self, pedido: str, agora: float):
        self._usuario.append(f"[resposta do cérebro a: {pedido}]")
        self._t_usuario = agora

    def portao(self, acao: str, segurou_s: float):
        """Decisão do portão de fala neste turno: "released" (a fala saiu) ou "dropped" (marcador descartado)."""
        self._portao.append({"action": acao, "heldMs": int(round(segurou_s * 1000))})

    def ela(self, texto: str):
        self._ela.append(texto)

    def ferramenta(self, nome: str, resumo: str, chamada_id=None):
        if chamada_id is not None:
            if chamada_id in self._ids:
                return  # o mesmo quadro passa nas duas direções
            self._ids.add(chamada_id)
        self._ferramentas.append({"name": nome, "summary": resumo[:200]})

    def _fala_do_usuario(self):
        ts = self._t_trechos
        if not ts:
            return None
        pausas = [b - a for a, b in zip(ts, ts[1:])]
        ms = lambda x: int(round(x * 1000))
        return {"pieces": len(ts), "spanMs": ms(ts[-1] - ts[0]), "maxGapMs": ms(max(pausas, default=0.0))}

    def ela_parou(self, agora: float):
        if self._portao_turnos is not None:  # I7: o que o portão abrir depois disto não é deste turno
            self._corte_portao = max(self._corte_portao, self._portao_turnos())
        if not self._ela and not self._usuario:
            if self._speaker_gate is None:
                return None
            # o portão segurou um registro e a parada veio sem fala: sai numa linha própria, sem grudar no turno seguinte
            r = self._linha_do_portao(self._speaker_gate, agora)
            self._novo()
            return r
        return self._turn_line(agora)

    def _turn_line(self, agora: float):
        """Fecha o turno pendente numa linha (com o que houver: pedido, fala dela, ferramentas) e começa outro."""
        self.numero += 1
        dur = int(round((agora - self._t_usuario) * 1000)) if self._t_usuario else None
        two_beam = None
        if self._two_beam is not None:
            two_beam = dict(self._two_beam, tv_active=self._tv_active or bool(self._two_beam.get("tv_active")))
        r = _linha(self.chave, self.sessao, self.alvo, "".join(self._usuario).strip(),
                   "".join(self._ela).strip(), True, None, dur, self._ferramentas, self.numero, agora,
                   self.whisper, self.wake_word if self.numero - self._linhas_de_segmento == 1 else None, self._portao,
                   self._fala_do_usuario(), two_beam, self.pi_turns, self._speaker_gate, self.turn_mode)
        self._novo()
        return r

    def nova_fala(self, agora: float):
        """A Pi ouviu uma nova fala (speech_started). Um turno só com ferramentas e sem fala dela ainda está aberto
        porque o BotStoppedSpeaking nunca veio (ela só agiu): fecha-o aqui. Qualquer outro caso, não mexe."""
        if not self._ferramentas or self._ela:
            return None
        return self._turn_line(agora)

    def speech_start(self, dados, agora: float):
        """speech_started da Pi: primeiro fecha o turno só de ação (nova_fala), depois aplica a marca de TV da nova
        fala (dois_feixes). Nessa ordem, a marca não cai na linha que está fechando."""
        closed = self.nova_fala(agora)
        self.dois_feixes(dados)
        return closed

    def fechar(self, agora: float):
        """Fim da sessão: a linha pendente (ferramentas, pedido ou fala dela), se houver; senão None."""
        if not (self._ferramentas or self._usuario or self._ela):
            return None
        return self._turn_line(agora)


def linha_avulsa(chave, sessao, alvo, pedido, resposta, erro, agora, whisper=False):
    return _linha(chave, sessao, alvo, f"[resposta do cérebro a: {pedido}]", resposta, False, erro, None, [], None,
                  agora, whisper)


def linha_telegram(chave, sessao, alvo, pedido, resposta, via, agora, whisper=False):
    """14/11: resposta do cérebro mandada pelo Telegram a pedido de quem falou (via = retorno de mandar_telegram)."""
    ok = via != "falhou"
    r = _linha(chave, sessao, alvo, f"[resposta do cérebro a: {pedido}]", resposta, ok,
               None if ok else "o Telegram falhou", None, [], None, agora, whisper)
    if ok:
        r["deliveredVia"] = "telegram"
    return r


def gravar(registro: dict, pasta: str):
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    caminho = os.path.join(pasta, registro["ts"][:10] + ".ndjson")
    novo = not os.path.exists(caminho)
    _anexar(caminho, json.dumps(registro, ensure_ascii=False) + "\n")
    if novo:
        os.chmod(caminho, 0o600)


def _anexar(caminho: str, texto: str) -> None:
    """Anexa num único write. Se o arquivo terminar sem quebra de linha (escrita cortada pelo Samba ou do outro
    escritor), começa numa linha nova para não colar o registro numa linha quebrada (minor 12 de 19/10)."""
    dado = texto.encode("utf-8")
    with open(caminho, "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                dado = b"\n" + dado
        f.write(dado)


def descarregar_reserva(pasta: str, reserva: str) -> int:
    """Passa para a pasta compartilhada o que ficou guardado na reserva local (spec 2026-10-18 §4.9).
    Faz append em arquivo de mesmo nome (o Claude Voice grava no mesmo) e só apaga o da reserva depois de completo.
    Linhas que o destino já tem (um descarregamento anterior que anexou mas não chegou a apagar a reserva) não
    são anexadas de novo (minor 12 de 19/10)."""
    try:
        nomes = sorted(n for n in os.listdir(reserva) if n.endswith(".ndjson"))
    except OSError:
        return 0
    total = 0
    for nome in nomes:
        origem = os.path.join(reserva, nome)
        with open(origem, "r", encoding="utf-8") as f:
            conteudo = f.read()
        if conteudo:
            destino = os.path.join(pasta, nome)
            novo = not os.path.exists(destino)
            ja = set()
            if not novo:
                with open(destino, "r", encoding="utf-8", errors="replace") as f:
                    ja = set(f.read().splitlines())
            faltam = [x for x in conteudo.splitlines() if x and x not in ja]
            if faltam:
                _anexar(destino, "\n".join(faltam) + "\n")
                if novo:
                    os.chmod(destino, 0o600)
            total += len(faltam)
        os.remove(origem)
    return total


def gravar_com_reserva(registro: dict, pasta: str, reserva: str) -> str:
    """Grava na pasta compartilhada; se ela estiver fora, guarda na reserva local. Nunca cria a pasta.
    Devolve "pasta" ou "reserva"."""
    if os.path.isdir(pasta) and os.access(pasta, os.W_OK):
        try:
            descarregar_reserva(pasta, reserva)
            gravar(registro, pasta)
            return "pasta"
        except OSError:
            pass
    gravar(registro, reserva)
    return "reserva"


def spool_has_files(reserva: str) -> bool:
    try:
        return any(n.endswith(".ndjson") for n in os.listdir(reserva))
    except OSError:
        return False


def drain_if_back(pasta: str, reserva: str) -> int:
    """Descarrega a reserva se houver o que descarregar e a pasta compartilhada estiver de volta."""
    if spool_has_files(reserva) and os.path.isdir(pasta) and os.access(pasta, os.W_OK):
        return descarregar_reserva(pasta, reserva)
    return 0


class GravadorEmFila:
    """Uma única thread grava; `enviar` nunca bloqueia (com o Samba travado, um write pode levar ~1 min).
    Enquanto houver algo na reserva (gravado lá ou achado ao iniciar), tenta descarregá-la a cada `idle_s` sem
    registros: ela desce quando o compartilhamento volta, mesmo sem conversa nova. Com a reserva vazia, só espera."""

    def __init__(self, pasta: str, reserva: str, gravar=gravar_com_reserva, ao_gravar=None, idle_s: float = 60,
                 drain=drain_if_back):
        self._pasta, self._reserva, self._gravar, self._ao_gravar = pasta, reserva, gravar, ao_gravar
        self._idle_s, self._drain = idle_s, drain
        self._spool_pending = spool_has_files(reserva)
        self._fila = queue.Queue()
        self._thread = threading.Thread(target=self._laco, name="gravador-conversas", daemon=True)
        self._thread.start()

    def enviar(self, registro: dict) -> None:
        self._fila.put_nowait(registro)

    def _laco(self):
        while True:
            try:
                registro = self._fila.get(timeout=self._idle_s if self._spool_pending else None)
            except queue.Empty:
                try:
                    self._drain(self._pasta, self._reserva)
                except Exception:
                    logging.getLogger(__name__).exception("falha ao descarregar a reserva de conversas")
                self._spool_pending = spool_has_files(self._reserva)
                continue
            try:
                destino = self._gravar(registro, self._pasta, self._reserva)
                self._spool_pending = destino == "reserva"
                if self._ao_gravar:
                    self._ao_gravar(destino)
            except Exception:
                logging.getLogger(__name__).exception("falha ao gravar o registro da conversa")
            finally:
                self._fila.task_done()

    def esperar(self, timeout: float) -> bool:
        feito = threading.Event()
        threading.Thread(target=lambda: (self._fila.join(), feito.set()), daemon=True).start()
        return feito.wait(timeout)
