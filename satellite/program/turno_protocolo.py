"""Protocolo de turnos de uma conversa, lado da Pi (spec 2026-12-14, partes 1 e 2; docs/protocol.md "Turn protocol").

A VM decide quando o turno de quem chamou termina; a Pi propõe (`end_candidate`), numera os turnos e guarda os seus
limites. Esta classe é o estado dessa conversa: puro (o relógio vem de fora), com um trinco, porque a thread de captura
(quadros, decisões) e o laço asyncio (mensagens) a tocam. Testes: test_turn_protocol.py.

Estados (`modo`):
- `off`: a conversa não ofereceu o protocolo, ou ofereceu e o servidor não respondeu a tempo: tudo como antes.
- `pendente`: ofereceu (`turn_proposals: 1` na oferta) e ainda espera o `turn_protocol` do servidor, até `ACEITE_S`
  depois do `conectou`. O detector já segura a pausa até o limite absoluto (2,0 s), para o "Friday" + respiro não virar
  turno sozinho antes de o aperto de mão chegar; nada de proposta sai.
- `ativo`: o servidor respondeu `turn_protocol`: propostas e `speech_resumed` saem, `turn_decision` vale.
O aceite tardio ainda vale (a conversa muda de `off` para `ativo` e o programa reenvia o início do turno)."""
import threading

from detectores import RelatorioSala

PROPOSTA_APOS = 6      # pedaços de 80 ms: 0,5 s de silêncio (spec: proposal_pause_s)
PROPOSTA_CADA = 3      # e a cada 0,25 s enquanto o silêncio dura
PARA_APOS = 25         # 2,0 s: limite absoluto da Pi (silence_s do fallback)
PARA_APOS_CARENCIA = 38  # 3,0 s (dono, 15/12): o mesmo limite enquanto o turno está na carência (nada dito depois da
                         # palavra ou do botão); quando o pedido começa, volta a PARA_APOS
ACEITE_S = 1.0         # espera pelo `turn_protocol` depois do `conectou`
APOS_PALAVRA_S = 0.1   # fim da palavra = instante da detecção + 0,1 s
ANCORA_FALA_S = 0.3    # dono, 15/12: a fala só conta 0,3 s depois do fim da palavra (o rabo do "Friday" não é pedido)
QUADROS_APOS_PALAVRA = 2
MARCA_VALE_S = 10.0    # uma abertura (palavra/botão) sem fala depois dela envelhece: o próximo turno é continuação


class ProtocoloTurnos:
    def __init__(self):
        self._l = threading.Lock()
        self._zerar()

    def _zerar(self):
        self._oferecida, self._aceita, self._t_conectou = False, False, None
        self.turn_id, self.aberto = 0, False
        self._marca = None            # (opened_by, instante da palavra/botão): a próxima abertura de turno
        self._aberto_por, self._t0 = "follow", 0.0   # do turno aberto
        self._ref = None              # instante depois do qual a fala conta como "depois da palavra"
        self._n_apos, self._falou = 0, False
        self._pausa, self._candidato = 1, False
        self._decisao = None
        self.fonte_aplicada = None    # o `source` da última decisão aplicada (a thread de captura o lê logo depois)
        self.sala = RelatorioSala()

    def zerar(self):
        """Conversa nova (ou fechada): nada do turno anterior sobra."""
        with self._l:
            self._zerar()

    # ---- ciclo da conversa (laço asyncio)
    def oferecer(self):
        with self._l:
            self._oferecida = True

    @property
    def oferecida(self) -> bool:
        return self._oferecida

    def conectou(self, agora):
        with self._l:
            if self._t_conectou is None:
                self._t_conectou = agora

    def aceitar(self) -> bool:
        """O servidor respondeu `turn_protocol`. False se esta conversa não ofereceu (nada a fazer)."""
        with self._l:
            if not self._oferecida:
                return False
            self._aceita = True
            return True

    def modo(self, agora) -> str:
        with self._l:
            if not self._oferecida:
                return "off"
            if self._aceita:
                return "ativo"
            if self._t_conectou is None or agora - self._t_conectou < ACEITE_S:
                return "pendente"
            return "off"

    # ---- aberturas e turnos (laço asyncio)
    def marcar_abertura(self, quem, agora):
        """A palavra (`quem` = "wake") ou o botão verde ("green") abriu a conversa ou cortou a fala dela: o próximo
        turno é dela e começa na carência. `agora` = o instante da detecção (do aperto, no botão)."""
        with self._l:
            if not self._oferecida:
                return
            self._marca = (quem, agora)
            self._ref = agora + (APOS_PALAVRA_S + ANCORA_FALA_S if quem == "wake" else 0.0)
            self._n_apos, self._falou = 0, False
            self.sala.iniciar()

    def inicio(self, agora) -> dict:
        """Dados do `speech_started`: um turno aberto mantém o seu id (um início repetido não abre outro)."""
        with self._l:
            if not self.aberto:
                self.turn_id += 1
                marca, self._marca = self._marca, None
                if marca is not None and agora - marca[1] <= MARCA_VALE_S:
                    self._aberto_por, self._t0 = marca[0], marca[1]
                else:
                    self._aberto_por, self._t0, self._ref = "follow", agora, None
                    self._n_apos, self._falou = 0, False
                    self.sala.iniciar()
                self.aberto, self._pausa, self._candidato = True, 1, False
            return {"turn_id": self.turn_id, "opened_by": self._aberto_por}

    def em_carencia(self) -> bool:
        """Turno aberto (ou por abrir) pela palavra ou pelo botão em que ainda nada foi dito depois dela: a Pi espera até
        PARA_APOS_CARENCIA de silêncio. Um turno de continuação nunca está na carência."""
        with self._l:
            if self._falou:
                return False
            if self.aberto:
                return self._aberto_por in ("wake", "green")
            return self._marca is not None

    @property
    def request_heard(self) -> bool:
        """Something was said after the word or the button in the turn that is open now."""
        with self._l:
            return self.aberto and self._falou

    def parada(self):
        """Dados do `speech_stopped` que a Pi manda por conta própria; fecha o turno. None = não há turno aberto."""
        with self._l:
            if not self.aberto:
                return None
            dados = {"turn_id": self.turn_id, "room": self.sala.resumo()}
            self._fechar()
            return dados

    def _fechar(self):
        self.aberto, self._ref, self._n_apos, self._falou, self._candidato = False, None, 0, False, False

    def proposta(self, agora, silencio_s, forced=False):
        """Dados do `end_candidate`, ou None (sem turno aberto ou sem aceite). `forced` = o botão verde (spec parte 4):
        o servidor encerra na hora, sem modelo; leva o mesmo `pause_seq` das propostas (senão ele a descarta)."""
        with self._l:
            if not (self.aberto and self._aceita):
                return None
            self._candidato = True
            return {"turn_id": self.turn_id, "pause_seq": self._pausa, "silence_s": round(silencio_s, 2),
                    "since_open_s": round(max(0.0, agora - self._t0), 2),
                    "spoke_after_wake": self._falou or self._aberto_por == "follow", "forced": bool(forced),
                    "room": self.sala.resumo()}

    def retomada(self):
        """Dados do `speech_resumed` (None se nenhuma proposta ficou para trás); a próxima pausa é a seguinte."""
        with self._l:
            if not (self.aberto and self._aceita and self._candidato):
                return None
            self._candidato, self._pausa = False, self._pausa + 1
            return {"turn_id": self.turn_id}

    def decisao(self, turn_id, fonte=None):
        """`turn_decision end` do servidor (laço asyncio); quem aplica é a thread de captura. `fonte` = o `source`."""
        with self._l:
            self._decisao = (turn_id, fonte)

    # ---- quadros (thread de captura)
    def quadro(self, agora, fala, floor_dbfs, offbeam_db, music):
        with self._l:
            if not self._oferecida:
                return
            self.sala.alimentar(floor_dbfs, offbeam_db, music)
            if fala and self._ref is not None and agora >= self._ref and not self._falou:
                self._n_apos += 1
                self._falou = self._n_apos >= QUADROS_APOS_PALAVRA

    def aplicar_decisao(self, falando) -> bool:
        """Antes de alimentar o detector: a decisão vale se é do turno aberto e o detector ainda está falando (senão a
        Pi já fechou esse turno pelo limite absoluto e a decisão chegou velha). Fecha o turno."""
        with self._l:
            d, self._decisao = self._decisao, None
            if d is None or not (falando and self.aberto and d[0] == self.turn_id):
                return False
            self.fonte_aplicada = d[1]
            self._fechar()
            return True
