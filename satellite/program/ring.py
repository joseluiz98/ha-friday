"""Anel de LEDs: uma camada "estado -> aparência" e dois drivers (spec 2026-11-05 §11–§12).

Estados (contrato): off, listen (conversa; com `direction` mostra a direção), respond (ela respondendo na conversa),
think (cérebro), speak, dnd, alarm,
setup, updating, error (erro momentâneo), muted, net_error (erro persistente), update_pending (update achado e não
instalado).
Composição (spec 2026-11-16-ring-state-priority): o anel guarda CAMADAS (a luz do maestro, os comandos de fora) e três
sinais próprios (o erro momentâneo, o servidor fora do ar, o sistema que falhou) mais o update pendente, e desenha o de maior prioridade
(`PRIORIDADE`); o MUDO é um indicador à parte, por cima de qualquer base, nos dois aparelhos. `muted` como estado só
existe na prévia (um estado por vez, sem composição).
Duas classes de erro (spec 2026-12-01), decididas na camada comum; o driver só desenha:
- momentâneo (`flash_error`; `show("error")`, de agentes antigos, é o mesmo): dura ERROR_TRANSIENT_S em qualquer placa.
  Só o próprio timer, `preview` ou `close` o encerram; um novo recomeça a contagem. Nunca fica numa camada.
- persistente (`set_server_down` e `set_system_error`, base `net_error`; a camada `net_error` do maestro segue
  valendo): sem timer, sai só quando quem a ligou desliga. Com as duas causas, só apaga quando as duas desligam.
O programa nunca cai por causa do anel: falha de driver vira NullRing/registro.
Módulo puro: usb/vendor só são importados dentro de `default_xvf_transport` / `default_usb_find`."""
import contextlib, io, math, os, sys, threading

ESTADOS = ("off", "listen", "respond", "think", "speak", "dnd", "alarm", "setup", "updating", "error", "muted", "net_error",
           "update_pending")

# o que os comandos de fora (agente: OTA, setup) põem na camada externa; o resto só como prévia (M7)
ESTADOS_DE_FORA = ("off", "setup", "updating")

# a base de maior prioridade primeiro (spec 2026-11-16); o mudo não entra: é indicador por cima
PRIORIDADE = ("alarm", "updating", "error", "setup", "speak", "respond", "listen", "think", "net_error", "dnd", "update_pending",
              "off")

# nomes do maestro (hardware.BITS_DO_ANEL) -> estado
ESTADO_DO_MAESTRO = {"parada": "off", "ouvindo": "listen", "respondendo": "respond", "falando": "speak", "cerebro": "think", "nao_perturbe": "dnd", "alarme": "alarm",
                     "rede_esgotada": "net_error"}

# calibrar na chegada (18–27/11): valores de partida, não medidos
SPEED_FAST = 3
SPEED_SLOW = 1
SPEED_RESPOND = 2  # 18/11: pulso da resposta, como a Echo de 5ª geração (calibrar no MK2)
COR_RESPOSTA_FATOR = 0.7  # 18/11 (dono, visto no MK2): 30% mais fraca; o LED_BRIGHTNESS no efeito 1 mexe na velocidade
BRIGHTNESS = 255
LED_OFFSET = 5     # 17/11 (bancada): índice do LED 0 em relação a 0° do DOA (LED 0 às 7h, USB às 12h)
LED_SENTIDO = 1    # 17/11 (bancada): sentido horário
# spec 2026-12-01: classes de erro, os mesmos tempos em qualquer placa
ERROR_TRANSIENT_S = 5.0     # quanto dura o erro momentâneo
ERROR_LOW = 0.25            # nível fixo (baixo) da luz de erro; 06/12 (dono): igual ao do não perturbe
PULSE_PEAK = 0.8            # pico do pulso
ERROR_PULSE_S = 2.0         # duração do pulso da luz de erro
ERROR_PULSE_EVERY_S = 30.0  # intervalo entre pulsos do erro persistente
COR_ERRO = 0xFF0000
COR_BASE_CONVERSA = 0x000010
COR_PONTEIRO = 0x0000FF
COR_PONTEIRO_VIZINHO = 0x000060
COR_CONTAGEM = 0xFF8000  # laranja: não confunde com o vermelho do mudo nem do erro

COR_MUDO = 0xFF0000
MUTE_LEDS = (10, 11, 0)   # 17/11 (bancada, opção B do dono): LEDs vermelhos com o mudo (XVF3800)
DND_LOW = 0.25            # 17/11 (dono: roxo a 25%) não perturbe discreto: brilho baixo (cor escalada) a maior parte do tempo
DND_PULSE_EVERY_S = 30.0  # ... e um "relapso" de brilho cheio, respirando, de tempos em tempos
DND_PULSE_S = 2.0

VID_SEEED, PID_XVF3800 = 0x2886, 0x001A


def escalar(cor: int, f: float) -> int:
    r, g, b = (cor >> 16) & 0xFF, (cor >> 8) & 0xFF, cor & 0xFF
    return (round(r * f) << 16) | (round(g * f) << 8) | round(b * f)


# 18/11 (dono, visto no MK2): o pensando do XVF é um anel passando, como a Echo: base azul e um trecho ciano com rastro,
# 3/4 de volta por segundo (12 LEDs, 9 passos/s), as duas cores no brilho da luz de resposta
GIRO_PASSO_S = 1 / 9
COR_GIRO_BASE = escalar(0x0000FF, COR_RESPOSTA_FATOR)
# 23/11 (dono): luzes do sistema (update achado, instalando, setup) num laranja fraco; o amarelo fica para as
# notificações que virão. Instalando pulsa mais rápido que o update achado, e mais devagar que o alarme (laranja forte)
COR_SISTEMA_FATOR = 0.4
COR_SISTEMA = escalar(0xFF8000, COR_SISTEMA_FATOR)
SPEED_UPDATING = 2
# 24/11 (dono): o alarme do timer é roxo, a 40% e pulsando rápido; o laranja fica só para o sistema. O não perturbe
# segue como estava (roxo fixo a 25% e um respiro de brilho cheio de tempos em tempos)
COR_ALARME_FATOR = 0.4
COR_ALARME = escalar(0x8000FF, COR_ALARME_FATOR)
COR_GIRO = (escalar(0x00C8FF, COR_RESPOSTA_FATOR), escalar(0x00C8FF, 0.4), escalar(0x00C8FF, 0.15))  # cabeça, meio, cauda


def quadro_giro(i: int) -> list:
    q = [COR_GIRO_BASE] * 12
    for k, cor in enumerate(COR_GIRO):
        q[(i - k) % 12] = cor
    return q


# 28/11 (spec 2026-11-28-xvf-volume-ring): barra de volume do XVF3800, 10 níveis nos LEDs 1..10 (abertura embaixo: 11 e 0)
VOLUME_BAR_S = 1.5
VOLUME_NIVEIS = 10
COR_BARRA_VOLUME = COR_GIRO_BASE  # o azul da resposta
BARRA_BLOQUEADA = ("alarm", "updating", "error", "setup")  # luzes que a barra nunca cobre


def niveis_de_pct(pct) -> int:
    """LEDs da barra: ⌈pct/10⌉ de 1 a 10 (o volume nunca é mudo, então nunca zero)."""
    return max(1, min(VOLUME_NIVEIS, -(-int(pct) // 10)))


def quadro_volume(n: int) -> list:
    q = [0] * 12
    for i in range(1, max(1, min(VOLUME_NIVEIS, int(n))) + 1):
        q[i] = COR_BARRA_VOLUME
    return q


class RingState:
    """Camadas -> (base, mudo). Puro: `resolve()` é a única regra de quem aparece."""
    CAMADAS = ("maestro", "externo")

    def __init__(self):
        self._camadas = dict.fromkeys(self.CAMADAS)
        self.muted = False
        self.pendente = False
        self.transient = False
        self.server_down = False
        self.system_error = False  # spec 2026-12-23 §12: a System OTA left the satellite unable to work

    def set_layer(self, nome: str, state) -> None:
        if state is not None and state not in ESTADOS:
            raise ValueError(f"estado de anel desconhecido: {state}")
        self._camadas[nome] = None if state in (None, "off", "error") else state  # `error` é só o sinal momentâneo

    def set_muted(self, on: bool) -> None:
        self.muted = bool(on)

    def set_pending(self, on: bool) -> None:
        self.pendente = bool(on)

    def set_transient(self, on: bool) -> None:
        self.transient = bool(on)

    def set_server_down(self, on: bool) -> None:
        self.server_down = bool(on)

    def set_system_error(self, on: bool) -> None:
        self.system_error = bool(on)

    def resolve(self) -> tuple:
        cand = [v for v in self._camadas.values() if v in PRIORIDADE]
        if self.transient:
            cand.append("error")
        if self.server_down or self.system_error:
            cand.append("net_error")
        if self.pendente:
            cand.append("update_pending")
        return (min(cand, key=PRIORIDADE.index) if cand else "off"), self.muted


class _Composto:
    """Entrada comum dos drivers. `show` = comandos de fora (OTA, porta local); `show_maestro` = a luz da conversa;
    `preview` = um estado cru, sem composição (botão de prévia). Cada driver só implementa `_draw(base, mudo, dir)`."""
    MUDO_NA_PREVIA = False

    def _init_composto(self):
        self._estado = RingState()
        self._direcao = None
        self._dir_fixa = None     # 17/11 (DOA v0): direção travada, desenhada na escuta enquanto a trava durar
        self._cru = None          # prévia / `muted` legado: desenhado como está
        self._iniciado = False    # nada desenha antes do primeiro show
        self._held = False        # `set_held`: o estado segue, nada é desenhado
        self._transient_timer = None   # fim do erro momentâneo

    @staticmethod
    def _timer_padrao(atraso, fn):
        t = threading.Timer(atraso, fn)
        t.daemon = True
        return t

    def _agendar_proprio(self, atraso, fn, campo):
        """O callback só age se o seu timer ainda for o atual em `campo` (um callback velho pode estar parado na
        trava enquanto o timer é trocado)."""
        caixa = []
        t = self._timer_factory(atraso, lambda: fn(caixa[0]))
        caixa.append(t)
        t.start()
        return t

    @property
    def pendente(self):
        return self._estado.pendente

    @property
    def system_error(self):
        return self._estado.system_error

    def _validar(self, state):
        if state not in ESTADOS:
            raise ValueError(f"estado de anel desconhecido: {state}")

    def show(self, state, direction=None):
        self._validar(state)
        if state == "error":  # agentes antigos: um erro momentâneo
            self.flash_error()
            return
        with self._trava:
            if state == "muted":  # só a prévia pede `muted` como estado
                self._cru = "muted"
            else:
                self._cru = None
                self._estado.set_layer("externo", state)
                if state == "listen":
                    self._direcao = direction
            self._redesenhar()

    # ---- erros (spec 2026-12-01)
    def flash_error(self, hold_s: float = ERROR_TRANSIENT_S) -> None:
        """O erro momentâneo, igual em qualquer placa; o programa chama a cada bipe de erro. Um novo recomeça."""
        with self._trava:
            self._fim_do_erro()
            self._transient_timer = self._agendar_proprio(hold_s, self._expire_transient, "_transient_timer")
            self._estado.set_transient(True)
            self._cru = None
            self._restart_error_frame()
            self._redesenhar()

    def set_server_down(self, on: bool) -> None:
        """Falha persistente: sem timer; só quem ligou desliga."""
        self._mudar(lambda: self._estado.set_server_down(on))

    def set_system_error(self, on: bool) -> None:
        """The second cause of the persistent error: a failed System OTA (the agent's `system_error`)."""
        self._mudar(lambda: self._estado.set_system_error(on))

    def redraw(self):
        """friday-error-light wrote to the board behind our back: the next frame goes out even if it is equal."""
        with self._trava:
            if self._iniciado:
                self._forget_frame()
                self._redesenhar()

    def _fim_do_erro(self):
        if self._transient_timer is not None:
            self._transient_timer.cancel()
            self._transient_timer = None
        self._estado.set_transient(False)

    def _expire_transient(self, meu):
        with self._trava:
            if meu is not self._transient_timer:
                return  # cancelado ou trocado
            self._mudar(self._fim_do_erro)

    def _restart_error_frame(self):
        """Para o driver com cache: o próximo desenho do erro recomeça do início."""

    def _forget_frame(self):
        """For a driver with a cache: the next draw writes even an equal frame."""

    def show_maestro(self, state, direction=None):
        self._validar(state)
        with self._trava:
            self._estado.set_layer("maestro", state)
            if state == "listen":
                self._direcao = direction
            self._cru = None  # uma luz da conversa encerra a prévia (prévia interrompida não manda o fim)
            self._redesenhar()

    def preview(self, state):
        with self._trava:
            if state is None:
                self._cru = None
            else:
                self._validar(state)
                self._fim_do_erro()
                self._cru = state
                self._restart_error_frame()
            self._redesenhar()

    def _mudar(self, fn):
        with self._trava:
            antes = self._estado.resolve()
            fn()
            if self._iniciado and self._cru is None and self._estado.resolve() != antes:
                self._redesenhar()

    def fixar_direcao(self, graus) -> None:
        """DOA v0 (17/11): ponteiro na direção travada durante a conversa; None apaga (em repouso o anel segue apagado)."""
        with self._trava:
            self._dir_fixa = graus
            if self._iniciado:
                self._redesenhar()

    def set_muted(self, on: bool) -> None:
        self._mudar(lambda: self._estado.set_muted(on))

    def set_pending(self, on: bool) -> None:
        self._mudar(lambda: self._estado.set_pending(on))

    def mostrar_volume(self, pct) -> None:
        """Barra de volume momentânea (28/11): só o XVF3800 desenha. O anel do Jabra é do firmware (um LED por posição)."""
        pass

    def set_held(self, on: bool) -> None:
        """Retido: o estado segue e os timers correm, mas `_draw` não é chamado (nem na prévia). Ao soltar, redesenha o
        estado atual, se algo já foi desenhado. Repetir o mesmo valor não escreve nada: o programa chama a cada evento.
        No Jabra com o mudo do botão, um relatório sem o bit do mudo religa o microfone.
        Atenção: os timers do XVF (`_pulso`, `_baixo`, `_baixo_erro`, `_pulso_erro`, `_passo_giro`) chamam `_aplicar`
        direto e furariam a retenção; inofensivo hoje, porque o programa nunca retém o XVF."""
        with self._trava:
            antes, self._held = self._held, bool(on)
            if antes and not self._held and self._iniciado:
                self._redesenhar()

    def _redesenhar(self):
        self._iniciado = True
        if self._held:
            return
        if self._cru is not None:  # prévia: um estado cru; no Jabra o bit do mudo vai junto (sem ele, desmutaria)
            self._draw(self._cru, self.MUDO_NA_PREVIA and self._estado.muted,
                       self._direcao if self._cru == "listen" else None)
            return
        base, mudo = self._estado.resolve()
        direcao = self._direcao if self._direcao is not None else self._dir_fixa
        self._draw(base, mudo, direcao if base == "listen" else None)

    def close(self):
        with self._trava:
            self._fim_do_erro()


class RingDriver:
    """Protocolo informal dos drivers."""
    def show(self, state: str, direction=None) -> None: ...
    def countdown(self, fraction: float) -> None: ...  # 1.0 cheio -> 0.0 vazio; quem encerra chama reapply
    def close(self) -> None: ...
    def flash_error(self, hold_s: float = ERROR_TRANSIENT_S) -> None: ...  # erro momentâneo; novo bipe recomeça
    def set_server_down(self, on: bool) -> None: ...  # falha persistente do servidor, sem timer
    def set_system_error(self, on: bool) -> None: ...  # falha persistente do sistema (System OTA), sem timer
    def redraw(self) -> None: ...  # outro processo escreveu na placa: desenha de novo
    def set_held(self, on: bool) -> None: ...  # retém as escritas (mudo do botão do Jabra); soltar redesenha
    def preview(self, state) -> None: ...  # prévia de um estado cru; None volta


class Contagem:
    """Contagem regressiva visível (confirmação do reset de fábrica, 06/11). Só tempo: quem desenha é o driver."""
    def __init__(self):
        self._inicio = self._duracao = None

    def iniciar(self, agora, atraso, duracao):
        self._inicio, self._duracao = agora + atraso, duracao

    def cancelar(self) -> bool:
        ativa, self._inicio = self._inicio is not None, None
        return ativa

    def tique(self, agora):
        """None = nada a desenhar; senão a fração restante (0.0 é o último quadro, e a contagem termina)."""
        if self._inicio is None or agora < self._inicio:
            return None
        resta = 1.0 - (agora - self._inicio) / self._duracao
        if resta <= 0:
            self._inicio = None
            return 0.0
        return resta


# Jabra: estado -> nome do relatório HID de hoje (hardware.BITS_DO_ANEL)
# speak = recado do cérebro com o microfone fechado (M4): a luz do cérebro, não a de ouvindo
_JABRA = {"off": "parada", "listen": "ouvindo", "respond": "ouvindo", "speak": "cerebro", "think": "cerebro", "dnd": "nao_perturbe",
          "alarm": "alarme", "setup": "cerebro", "updating": "cerebro", "error": "alarme", "muted": "parada",
          "net_error": "alarme", "update_pending": "cerebro"}  # o Jabra não tem amarelo: update_pending = luz do setup


class JabraRing(_Composto):
    """Usa o `Anel` atual (sem cache: o comportamento tem de ser idêntico ao de antes, inclusive o detector do botão).
    Com mudo, todo relatório leva o bit do LED vermelho do próprio Jabra: uma luz nova nunca tira o mudo.
    A contagem usa os LEDs de volume (uma posição do PCM por LED): `posicao_fn(k)` escreve no mixer, sem gravar."""
    MUDO_NA_PREVIA = True
    def __init__(self, anel, posicao_fn=None, timer_factory=None):
        self._anel = anel
        self._timer_factory = timer_factory or self._timer_padrao
        self._posicao_fn = posicao_fn
        self._ultima = None
        self._trava = threading.RLock()
        self._init_composto()

    def countdown(self, fraction):
        k = math.ceil(max(0.0, min(1.0, fraction)) * 11)
        if self._posicao_fn is not None and k != self._ultima:
            self._ultima = k
            self._posicao_fn(k)

    def _draw(self, base, mudo, direction):
        if mudo:
            self._anel.mostrar(_JABRA[base], mudo=True)
        else:
            self._anel.mostrar(_JABRA[base])

    def reapply(self):
        self._ultima = None


# estado -> (efeito, cor, velocidade). velocidade None = sem respiração (cor fixa)
_XVF = {"speak": (3, 0x0000FF, None), "respond": (1, escalar(0x00C8FF, COR_RESPOSTA_FATOR), SPEED_RESPOND), "think": (5, COR_GIRO_BASE, None), "dnd": (1, 0x8000FF, SPEED_SLOW),
        "alarm": (1, COR_ALARME, SPEED_FAST), "setup": (1, COR_SISTEMA, SPEED_SLOW), "updating": (1, COR_SISTEMA, SPEED_UPDATING),
        "muted": (3, 0xFF0000, None), "update_pending": (1, COR_SISTEMA, SPEED_SLOW)}
_ERROR_BASES = ("error", "net_error")


class Xvf3800Ring(_Composto):
    """Dono único do anel do XVF3800. `transport.write(nome, valores)` (o vendor.xvf_host ou um falso nos testes).
    Escreve a cor antes do efeito; não reenvia o mesmo quadro; falha de USB não levanta (reaplica no próximo show).
    Mudo: quadro parado (efeito 5) na cor da base com `MUTE_LEDS` em vermelho — os efeitos do firmware não sobrepõem
    LEDs isolados, então a animação congela enquanto durar o mudo (decisão de 16/11)."""

    def __init__(self, transport, log=None, timer_factory=None):
        self._t = transport
        self._timer_factory = timer_factory or self._timer_padrao
        self._timer_dnd = None  # pulso do não perturbe
        self._timer_giro = None  # passo do anel do pensando
        self._giro_i = 0
        self._timer_vol = None   # fim da barra de volume
        self._vol_n = None       # LEDs da barra ativa (None = sem barra)
        self._timer_erro = None  # ciclo do erro: pulso, depois baixo (e, no persistente, o próximo pulso)
        self._trava = threading.RLock()
        self._log = log or (lambda *a: print(*a, file=sys.stderr, flush=True))
        self._ultimo = None     # chave do quadro já aplicado com sucesso
        self._init_composto()

    def _restart_error_frame(self):
        if self._ultimo is not None and self._ultimo[0] == "error":
            self._ultimo = None

    def _forget_frame(self):
        self._ultimo = None

    # ---- não perturbe discreto
    def _parar_animacoes(self):
        if self._timer_dnd is not None:
            self._timer_dnd.cancel()
            self._timer_dnd = None
        if self._timer_giro is not None:
            self._timer_giro.cancel()
            self._timer_giro = None
        if self._timer_erro is not None:
            self._timer_erro.cancel()
            self._timer_erro = None

    def _giro_vale(self):
        return self._cru == "think" or (self._cru is None and self._estado.resolve() == ("think", False))

    def _passo_giro(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_giro:
                return
            self._timer_giro = None
            if not self._giro_vale():
                return
            self._giro_i += 1
            self._aplicar(("think", "giro"), [("LED_RING_COLOR", quadro_giro(self._giro_i))])
            self._timer_giro = self._agendar_proprio(GIRO_PASSO_S, self._passo_giro, "_timer_giro")

    def _dnd_vale(self):
        return self._cru is None and self._estado.resolve() == ("dnd", False)

    def _pulso(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_dnd:
                return
            self._timer_dnd = None
            if not self._dnd_vale():
                return
            efeito, cor, vel = _XVF["dnd"]
            self._aplicar(("dnd", "pulso"), [("LED_COLOR", [escalar(cor, PULSE_PEAK)]), ("LED_SPEED", [vel]),
                                             ("LED_BRIGHTNESS", [BRIGHTNESS]), ("LED_EFFECT", [1])])
            self._timer_dnd = self._agendar_proprio(DND_PULSE_S, self._baixo, "_timer_dnd")

    def _baixo(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_dnd:
                return
            self._timer_dnd = None
            if not self._dnd_vale():
                return
            self._aplicar(("dnd", "baixo"), [("LED_COLOR", [escalar(_XVF["dnd"][1], DND_LOW)]), ("LED_EFFECT", [3])])
            self._timer_dnd = self._agendar_proprio(DND_PULSE_EVERY_S, self._pulso, "_timer_dnd")

    # ---- erro (spec 2026-12-01): pulso e, depois, baixo; no persistente, um novo pulso a cada ERROR_PULSE_EVERY_S
    def _base_erro(self):
        """A base de erro que está na luz agora (prévia ou composição, sem mudo), ou None."""
        if self._cru is not None:
            return self._cru if self._cru in _ERROR_BASES else None
        base, mudo = self._estado.resolve()
        return base if base in _ERROR_BASES and not mudo else None

    def _draw_erro(self, base):
        if self._ultimo is not None and self._ultimo[0] == "error" and self._ultimo[1] == base:
            return  # o ciclo já roda (ou o baixo já está aceso): nada a reescrever, os timers ficam
        self._parar_animacoes()
        self._iniciar_pulso_erro(base)

    def _iniciar_pulso_erro(self, base):
        self._aplicar(("error", base, "pulso"), [("LED_COLOR", [escalar(COR_ERRO, PULSE_PEAK)]), ("LED_SPEED", [SPEED_SLOW]),
                                                 ("LED_BRIGHTNESS", [BRIGHTNESS]), ("LED_EFFECT", [1])])
        self._timer_erro = self._agendar_proprio(ERROR_PULSE_S, self._baixo_erro, "_timer_erro")

    def _baixo_erro(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_erro:
                return
            self._timer_erro = None
            base = self._base_erro()
            if base is None:
                return
            self._aplicar(("error", base, "baixo"), self._sequencia("error", None))
            if base == "net_error":
                self._timer_erro = self._agendar_proprio(ERROR_PULSE_EVERY_S, self._pulso_erro, "_timer_erro")

    def _pulso_erro(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_erro:
                return
            self._timer_erro = None
            base = self._base_erro()
            if base is None:
                return
            self._iniciar_pulso_erro(base)  # o timer sempre age: o guarda de `_draw_erro` não vale aqui

    # ---- barra de volume (28/11)
    def mostrar_volume(self, pct):
        with self._trava:
            if not self._iniciado:
                return  # nada desenha antes do primeiro show
            if self._timer_vol is not None:
                self._timer_vol.cancel()
            self._vol_n = niveis_de_pct(pct)
            self._timer_vol = self._agendar_proprio(VOLUME_BAR_S, self._fim_barra, "_timer_vol")
            self._redesenhar()

    def _fim_barra(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_vol:
                return
            self._timer_vol = None
            self._vol_n = None
            self._redesenhar()

    # ---- desenho
    @staticmethod
    def _quadro(direction):
        centro = (LED_OFFSET + LED_SENTIDO * round((direction % 360) / 30)) % 12
        q = [COR_BASE_CONVERSA] * 12
        q[(centro - 1) % 12] = q[(centro + 1) % 12] = COR_PONTEIRO_VIZINHO
        q[centro] = COR_PONTEIRO
        return q

    def _sequencia(self, state, direction):
        if state == "off":
            return [("LED_EFFECT", [0])]
        if state == "listen":
            if direction is None:
                return [("LED_DOA_COLOR", [COR_BASE_CONVERSA, COR_PONTEIRO]), ("LED_EFFECT", [4])]
            return [("LED_RING_COLOR", self._quadro(direction)), ("LED_EFFECT", [5])]
        if state in _ERROR_BASES:
            return [("LED_COLOR", [escalar(COR_ERRO, ERROR_LOW)]), ("LED_EFFECT", [3])]
        efeito, cor, vel = _XVF[state]
        if state == "dnd":
            cor = escalar(cor, PULSE_PEAK)  # a prévia mostra o pulso; o baixo do ciclo sai de `_baixo`
        seq = [("LED_COLOR", [cor])]
        if efeito == 1:
            seq += [("LED_SPEED", [vel]), ("LED_BRIGHTNESS", [BRIGHTNESS])]
        return seq + [("LED_EFFECT", [efeito])]

    @staticmethod
    def _cor_da_base(base):
        if base == "off":
            return 0
        if base == "listen":
            return COR_PONTEIRO
        if base == "dnd":  # M9: o mesmo brilho baixo do não perturbe sem mudo
            return escalar(_XVF["dnd"][1], DND_LOW)
        if base in _ERROR_BASES:
            return escalar(COR_ERRO, ERROR_LOW)
        return _XVF[base][1]

    def _draw(self, base, mudo, direction):
        if self._vol_n is not None and self._cru is None and base not in BARRA_BLOQUEADA:
            self._parar_animacoes()
            chave = ("volume", self._vol_n)
            if chave != self._ultimo:
                self._aplicar(chave, [("LED_RING_COLOR", quadro_volume(self._vol_n)), ("LED_EFFECT", [5])])
            return
        if mudo:
            self._parar_animacoes()
            q = [self._cor_da_base(base)] * 12
            for i in MUTE_LEDS:
                q[i % 12] = COR_MUDO
            self._aplicar(("mudo", tuple(q)), [("LED_RING_COLOR", q), ("LED_EFFECT", [5])])
            return
        if base in _ERROR_BASES:
            self._draw_erro(base)
            return
        if base == "dnd" and self._cru is None:
            if self._ultimo in (("dnd", "baixo"), ("dnd", "pulso")) and self._timer_dnd is not None:
                return  # já no ciclo do não perturbe
            self._parar_animacoes()
            self._ultimo = None if self._ultimo == ("dnd", "pulso") else self._ultimo
            self._aplicar(("dnd", "baixo"), [("LED_COLOR", [escalar(_XVF["dnd"][1], DND_LOW)]), ("LED_EFFECT", [3])])
            self._timer_dnd = self._agendar_proprio(DND_PULSE_EVERY_S, self._pulso, "_timer_dnd")
            return
        if base == "think" and self._ultimo == ("think", "giro") and self._timer_giro is not None:
            return  # já girando
        self._parar_animacoes()
        if base == "think":
            self._giro_i = 0
            self._aplicar(("think", "giro"), [("LED_RING_COLOR", quadro_giro(0)), ("LED_EFFECT", [5])])
            self._timer_giro = self._agendar_proprio(GIRO_PASSO_S, self._passo_giro, "_timer_giro")
            return
        chave = (base, None if base != "listen" or direction is None else tuple(self._quadro(direction)))
        if chave == self._ultimo:
            return
        self._aplicar(chave, self._sequencia(base, direction))

    def _aplicar(self, chave, seq):
        try:
            for nome, valores in seq:
                self._t.write(nome, valores)
            self._ultimo = chave
        except Exception as e:
            self._ultimo = None
            self._log(f"anel xvf3800: falha ao escrever ({type(e).__name__}: {e})")

    def countdown(self, fraction):
        n = math.ceil(max(0.0, min(1.0, fraction)) * 12)
        with self._trava:
            chave = ("countdown", n)
            if chave != self._ultimo:
                self._parar_animacoes()
                self._aplicar(chave, [("LED_RING_COLOR", [COR_CONTAGEM] * n + [0] * (12 - n)), ("LED_EFFECT", [5])])

    def reapply(self):
        """Depois de uma reconexão USB o anel volta ao padrão de fábrica (e quem encerra a contagem): redesenha."""
        with self._trava:
            if not self._iniciado:
                return
            self._ultimo = None
            self._parar_animacoes()
            self._redesenhar()

    def close(self):
        with self._trava:
            self._fim_do_erro()
            if self._timer_vol is not None:
                self._timer_vol.cancel()
                self._timer_vol = None
            self._vol_n = None
            self._parar_animacoes()
            self._init_composto()
            self._ultimo = None
        try:
            self._t.write("LED_EFFECT", [0])
        except Exception as e:
            self._log(f"anel xvf3800: falha ao apagar ({type(e).__name__}: {e})")


class NullRing(_Composto):
    def __init__(self, timer_factory=None):
        self._timer_factory = timer_factory or self._timer_padrao
        self._trava = threading.RLock()
        self._init_composto()

    def countdown(self, fraction):
        pass

    def _draw(self, base, mudo, direction):
        pass

    def reapply(self):
        pass


def default_usb_find(**kw):
    import usb.core  # só na Pi
    return usb.core.find(**kw)


def detect_ring(usb_find=None) -> str:
    """"xvf3800" se houver USB 2886:001a, senão "jabra". Erro de USB (sem libusb) = "jabra"."""
    try:
        achou = (usb_find or default_usb_find)(idVendor=VID_SEEED, idProduct=PID_XVF3800)
    except Exception:
        return "jabra"
    return "xvf3800" if achou else "jabra"


class _XvfTransport:
    """Adapta o `vendor/xvf_host.py` (sem editá-lo): timeout curto e sem os prints dele."""
    def __init__(self, dev):
        self._dev = dev
        dev.TIMEOUT = 1000

    def write(self, nome, valores):
        with contextlib.redirect_stdout(io.StringIO()):
            self._dev.write(nome, list(valores))


def default_xvf_transport():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
    try:
        import xvf_host  # vendor: pyusb + libusb_package
    finally:
        sys.path.pop(0)
    dev = xvf_host.find(VID_SEEED, PID_XVF3800)
    if dev is None:
        raise RuntimeError("XVF3800 não encontrado")
    return _XvfTransport(dev)


def make_ring(jabra_factory, xvf_factory=None, usb_find=None, log=None, posicao_fn=None):
    """Cria o driver certo. Falha do XVF cai no Jabra (se houver); sem nenhum, NullRing."""
    log = log or (lambda *a: print(*a, file=sys.stderr, flush=True))
    if detect_ring(usb_find) == "xvf3800":
        try:
            return Xvf3800Ring((xvf_factory or default_xvf_transport)(), log=log)
        except Exception as e:
            log(f"anel: XVF3800 indisponível ({type(e).__name__}: {e}); tentando o Jabra")
    try:
        return JabraRing(jabra_factory(), posicao_fn)
    except Exception as e:
        log(f"anel: sem anel ({type(e).__name__}: {e})")
        return NullRing()
