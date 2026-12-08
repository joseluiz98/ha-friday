"""Ciclo de vida do feixe de escuta (spec tv-proof, Tarefa 9): dono único de "o feixe de escuta está ligado?".

Pura (sem I/O): o programa chama `aprendeu` com a direção de escuta.aprender, `conversa` ao abrir/fechar uma
conversa, `saude` com a saúde do worker do XVF e `quer_ligado` antes de apontar o feixe.

Eventos (dicts com "aviso"): listen_beam_learned (primeira direção), listen_beam_moved (> 20 graus),
listen_beam_guard (state "off" com reason/retry_at, ou "on" quando a guarda libera). `aprendeu` e `saude` devolvem
os eventos; `quer_ligado` não tem retorno de evento, então o aviso "on" da guarda fica na fila: `drenar_avisos()`.
Testes: python3 -m unittest -q test_feixe_escuta
"""
import time

import escuta

TAXA_MINIMA = 0.98
ATRASO_MAXIMO_S = 1.0
RETENTATIVA_S = 600.0
PAUSE_WINDOW_S = 3600.0   # window that counts the pauses, and the quiet time after a notice
PAUSES_FOR_NOTICE = 3


class FeixeEscuta:
    """Dono único de "o feixe de escuta está ligado?".

    Todo argumento `agora` e todo `retry_at` são segundos de relógio de parede (epoch, como time.time()). O relógio
    padrão é time.time, para que o aviso de pausa traga uma hora local correta.
    """

    def __init__(self, relogio=time.time, ligado_na_config: bool = True, announced_deg: float = None):
        self.relogio = relogio
        self.theta_deg = None
        self.announced_deg = announced_deg  # last direction told to the owner; the program persists it
        self.ligado = False
        self.motivo_desligado = "no_direction"
        self.retentar_em = None
        self._configurado = ligado_na_config
        self._conversa = False
        self._pause_reason = None
        self._pause_times = []
        self._noticed_at = None
        self._journal = []

    def configurar(self, ligado: bool) -> None:
        """Chave de configuração do feixe. False = config_off, vence todos os outros motivos."""
        self._configurado = bool(ligado)

    def aprendeu(self, resultado: dict, agora: float) -> list:
        """Recebe o resultado de escuta.aprender. listen_beam_learned só quando nada foi anunciado ainda
        (`announced_deg`). Depois, mudança de mais de 20 graus: listen_beam_moved, medida contra o theta anterior ou,
        sem ele (reinício, direção perdida), contra o anunciado. Sem direção (None): theta volta a None e o anunciado
        fica."""
        novo = resultado.get("theta_deg")
        if novo is None:
            self.theta_deg = None
            return []
        eventos = []
        referencia = self.theta_deg if self.theta_deg is not None else self.announced_deg
        if self.announced_deg is None:
            self.announced_deg = novo
            eventos.append({"aviso": "listen_beam_learned", "deg": novo, "t": agora})
        elif escuta.moveu(referencia, novo):
            self.announced_deg = novo
            eventos.append({"aviso": "listen_beam_moved", "from_deg": referencia, "to_deg": novo, "t": agora})
        self.theta_deg = novo
        return eventos

    def conversa(self, aberta: bool) -> None:
        """Conversa aberta desliga o feixe (motivo conversation), sem aviso. Ao fechar, quer_ligado reavalia."""
        self._conversa = bool(aberta)
        if self._conversa:
            self.ligado = False
            self.motivo_desligado = "conversation"

    def saude(self, taxa, atraso_s: float, vivo: bool, agora: float) -> list:
        """Avalia a saúde do worker. Dispara a guarda se: worker morto (worker_dead), taxa < 0.98 (overload_rate)
        ou atraso > 1 s (overload_queue), nessa ordem de prioridade. Não estende uma guarda já ativa.
        Toda pausa vira um registro de journal; o aviso só sai na pausa persistente (`_pause_notice`)."""
        if not vivo:
            motivo = "worker_dead"
        elif taxa is not None and taxa < TAXA_MINIMA:
            motivo = "overload_rate"
        elif atraso_s > ATRASO_MAXIMO_S:
            motivo = "overload_queue"
        else:
            return []
        if self.retentar_em is not None and agora < self.retentar_em:
            return []
        self.retentar_em = agora + RETENTATIVA_S
        self.motivo_desligado = motivo
        self.ligado = False
        self._pause_reason = motivo
        self._journal.append({"listen_beam_pause": motivo, "retry_at": self.retentar_em})
        return self._pause_notice(motivo, agora)

    def _pause_notice(self, reason: str, agora: float) -> list:
        """The third pause within an hour is one notice with the count in the window; then silence for an hour."""
        self._pause_times = [t for t in self._pause_times if agora - t <= PAUSE_WINDOW_S] + [agora]
        if len(self._pause_times) < PAUSES_FOR_NOTICE:
            return []
        if self._noticed_at is not None and agora - self._noticed_at < PAUSE_WINDOW_S:
            return []
        self._noticed_at = agora
        return [{"aviso": "listen_beam_guard", "state": "off", "reason": reason, "retry_at": self.retentar_em,
                 "pauses": len(self._pause_times)}]

    def quer_ligado(self, agora: float = None) -> bool:
        """Feixe deve estar ligado agora? Ordem: config_off, conversation, sem direção, guarda (até retentar_em)."""
        if agora is None:
            agora = self.relogio()
        if not self._configurado:
            self.ligado = False
            self.motivo_desligado = "config_off"
            return False
        if self._conversa:
            self.ligado = False
            self.motivo_desligado = "conversation"
            return False
        if self.theta_deg is None:
            self.ligado = False
            self.motivo_desligado = "no_direction"
            return False
        if self.retentar_em is not None:
            if agora < self.retentar_em:
                self.ligado = False
                return False
            self.retentar_em = None
            self._journal.append({"listen_beam_resume": self._pause_reason})
        self.ligado = True
        self.motivo_desligado = None
        return True

    def drain_journal(self) -> list:
        """Returns and empties the pause and return records, for the program's journal (never sent to the owner)."""
        out, self._journal = self._journal, []
        return out
