"""Banco de mesa do feixe travado na palavra (spec 2026-12-22, tarefa 6): 32 situações da sala.

Roda o programa real (`Satelite`) com eventos. O `doa.ler_continuo` real lê uma placa simulada a cada 80 ms do relógio
simulado. Nenhuma regra é chamada direto, e nenhum resultado é forçado. Estado privado que o banco escreve: só o da
lista do brief (`_captured_at` antes de cada palavra; `_pausa_fim` antes de cada `fala_parou`, o valor que a thread de
captura grava; `_relogio` da trava; `cfg["tv_azimuth_deg"]`; `maestro.mudo`). O `soltar` da trava só é observado.

Rodar: `python3 -m unittest -q test_doa_bench` (um teste por cenário) ou `python3 test_doa_bench.py` (a tabela).
"""
import asyncio
import collections
import contextlib
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import test_satelite_ligacao as lig  # import, não `from`: um `from` rodaria os testes dele de novo aqui

fs = lig.fs
doa = fs.doa
EMISSOR_ORIGINAL = fs.Emissor  # o do programa, sem a thread de envio (o banco não fala com a rede)
MIXER_ORIGINAL = fs.placa.MixerXvf  # o do programa; o banco troca só o executor (o amixer não roda)
VOLUME_ORIGINAL = fs.volume_inicial.aplicar
CHAMADAS_EVITADAS = []  # o que o programa tentou executar pelo executor trocado


def _executor_falso(args, **kw):
    CHAMADAS_EVITADAS.append(list(args))
    return subprocess.CompletedProcess(args, 0, stdout="", stderr="")


def _sem_processo(*a, **k):
    raise AssertionError(f"o banco não inicia processos: {a!r}")

INICIO = 1000.0
T = 1002.0  # hora da palavra nos cenários
SOFA, PORTA, CORREDOR, TV = 178.0, 120.0, 270.0, 100.0
TOLERANCIA_GRAUS = 10.0
PAUSA_S = 0.8  # pausa do detector ao fim de cada fala (end_of_speech_pause_s)
PEDACO_S = 0.08


class Relogio:
    """Stands for the `time` module in friday_satelite only; the rest of the process keeps the real clock."""
    def __init__(self):
        self.t = INICIO

    def monotonic(self):
        return self.t

    def __getattr__(self, nome):
        return getattr(time, nome)


class PlacaSimulada(lig.LinkFalso):
    """A placa do XVF: cada leitura avança 16 ms do relógio. O som mais forte ativo no instante dá a leitura."""
    def __init__(self, relogio):
        super().__init__()
        self.relogio, self.sons, self.falha = relogio, [], None
        self.falhas_leitura, self.leituras_energia = 0, 0
        self.diario = []  # o registro do quadro falso: (relógio, nome, valores) de cada escrita, na ordem

    def write(self, nome, valores):
        self.diario.append((self.relogio.t, nome, list(valores)))
        return super().write(nome, valores)

    def read(self, nome):  # o último valor escrito nesse registrador (a trava confere o OP_L)
        for n, v in reversed(self.escritas):
            if n == nome:
                return list(v)
        return None

    def read_bounded(self, nome):
        self.relogio.t += 0.016
        if self.falha and self.falha[0] <= self.relogio.t <= self.falha[1]:
            self.falhas_leitura += 1
            return None
        if nome == "AEC_SPENERGY_VALUES":
            self.leituras_energia += 1
        ativos = [s for s in self.sons if s[0] <= self.relogio.t <= s[1]]
        _, _, g, e = max(ativos, key=lambda x: x[3]) if ativos else (0, 0, 0.0, 0.0)
        g = g(self.relogio.t) if callable(g) else g
        return [0, 0, e, 0] if nome == "AEC_SPENERGY_VALUES" else [0, 0, math.radians(g), 0]


class Roteiro:
    """O `parar` de `ler_continuo`: move o relógio e dispara os eventos do cenário."""
    def __init__(self, relogio, eventos, fim):
        self.relogio, self.eventos, self.fim = relogio, sorted(eventos, key=lambda x: x[0]), fim

    def wait(self, s):
        alvo = self.relogio.t + s
        while self.eventos and self.eventos[0][0] <= alvo:
            t, fn = self.eventos.pop(0)
            self.relogio.t = max(self.relogio.t, t)
            fn()
        self.relogio.t = max(self.relogio.t, alvo)
        return self.relogio.t >= self.fim


def perto(a, b, tol=TOLERANCIA_GRAUS):
    return a is not None and abs(((a - b + 180) % 360) - 180) <= tol


class Cena:
    """Roteiro de um cenário: sons da sala e eventos no relógio simulado."""
    def __init__(self):
        self.sons, self.eventos, self.falha, self.marcas = [], [], None, {}
        self.inicios, self.fins = [], []  # início e fim (por fala) das falas de quem chama
        self.banco = None  # o teste que roda a cena: dá o `s` do programa, criado depois

    def som(self, ini, fim, graus, energia=1.0):
        self.sons.append((ini, fim, graus, energia))

    def at(self, t, fn):
        self.eventos.append((t, fn))

    def ev(self, t, nome, valor=None):
        self.at(t, lambda: self.banco.s.evento(nome, valor))

    def palavra(self, t, graus, nome="friday", energia=1.0, som=True, conecta_em=None):
        """A palavra: o som vai de t-0,70 a t-0,10 (salvo `som=False`); o `conectou` vem em `conecta_em` (None = t,
        False = não manda)."""
        if som:
            self.som(t - 0.70, t - 0.10, graus, energia)

        def dispara():
            s = self.banco.s
            s._captured_at = t  # o instante da captura da palavra (brief)
            s.evento("palavra", s._valor_palavra(False, nome, 0.9))
        self.at(t, dispara)
        if conecta_em is not False:
            self.at(t if conecta_em is None else conecta_em, lambda: self.banco.s.evento("conectou"))

    def resposta_dela(self, t, dur=1.5):
        self.ev(t, "ela_comecou")
        self.ev(t + dur, "resposta_completa")
        self.ev(t + dur, "ela_parou")

    def inicio_fala(self, t):
        self.inicios.append(t)
        self.ev(t, "fala_comecou")

    def parada(self, t, pausa=PAUSA_S, valor=None):
        """O `fala_parou` do detector. O `_pausa_fim` é o valor que a thread de captura grava antes do evento."""
        self.fins.append(t - pausa)

        def para():
            s = self.banco.s
            s._pausa_fim = pausa
            s.evento("fala_parou", valor)
        self.at(t, para)

    def veredito(self, t, turn_ended=True, k=None):
        """`caller_voice` com o turn_id do k-ésimo `speech_started` mandado (k None = o último)."""
        self.at(t, lambda: self.banco.s.evento("caller_voice", {"turn_id": self.banco.turno(k),
                                                                "turn_ended": turn_ended}))

    def fala_em(self, ini, fim, trechos, veredito=True):
        """Uma fala de quem chamou: `trechos` = [(ini, fim, graus, energia)]; a parada vem depois da pausa."""
        for a, b, g, e in trechos:
            self.som(a, b, g, e)
        self.inicio_fala(ini)
        self.parada(fim + PAUSA_S)
        if veredito:
            self.veredito(fim + PAUSA_S + 0.2)

    def fala(self, ini, fim, graus, energia=1.0, veredito=True):
        self.fala_em(ini, fim, [(ini, fim, graus, energia)], veredito)

    def alternada(self, ini, pedacos, graus_a, graus_b, energia=1.0, veredito=True):
        """Pedaços de 80 ms, `graus_a` primeiro, alternando com `graus_b`."""
        trechos = [(ini + i * PEDACO_S, ini + (i + 1) * PEDACO_S, graus_a if i % 2 == 0 else graus_b, energia)
                   for i in range(pedacos)]
        self.fala_em(ini, ini + pedacos * PEDACO_S, trechos, veredito)

    def marca(self, t, nome):
        def tira():
            s = self.banco.s
            self.marcas[nome] = {"travado": s.doa_trava.travado, "escritas": len(self.banco.placa.escritas)}
        self.at(t, tira)

    def tique_de(self, ini, fim):
        t = ini
        while t <= fim:
            self.at(t, lambda: self.banco.s.tique())
            t += 1.0

    def janelas(self):
        """(início, fim) de cada fala de quem chama, na ordem: a primeira é o turno 2."""
        return list(zip(self.inicios, self.fins))


class Resultado:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def res(self, tid):
        """O último `result` do turno `tid` (None se o turno não foi julgado)."""
        achados = [t["result"] for t in self.turnos if t["turn_id"] == tid]
        return achados[-1] if achados else None

    def resultados(self, tid):
        """Todos os `result` do turno `tid`, na ordem em que saíram."""
        return [t["result"] for t in self.turnos if t["turn_id"] == tid]

    def turno_aberto(self, tid):
        return any(t == "speech_started" and i == tid for t, i in self.msgs)

    def turno_fechado(self, tid):
        ids = [k for k, (t, i) in enumerate(self.msgs) if t == "speech_started" and i == tid]
        return bool(ids) and any(t == "speech_stopped" for t, _ in self.msgs[ids[0] + 1:])

    def feixe_do_turno(self, tid):
        """Graus médios das leituras livres na janela da fala do turno `tid` (o 2 é a primeira fala de quem chama)."""
        i = tid - 2
        return self.feixe[i][0] if 0 <= i < len(self.feixe) else None

    def turno_no_feixe(self, tid, graus):
        """O turno abriu, fechou e as leituras livres da janela dele apontam para `graus` (tolerância da tabela)."""
        return self.turno_aberto(tid) and self.turno_fechado(tid) and perto(self.feixe_do_turno(tid), graus)

    def resumo(self):
        partes = []
        if self.travado:
            partes.append(f"locked {self.graus:.0f}")
        elif self.motivos:
            partes.append(f"released {self.motivos[-1]}")
        else:
            partes.append("no lock")
        partes += [f"turn {t['turn_id']} {t['result']}" for t in self.turnos]
        if not self.coerente:
            partes.append("BOARD INCOHERENT")
        return ", ".join(partes)


Cen = collections.namedtuple("Cen", "num nome esperado montar ok")


# ---- os cenários (builders) -------------------------------------------------------------------------------------

def _sequencia_13(c):
    """A palavra do sofá e a conversa em que quem chamou vai ao corredor (usada também pelos cenários 22 e 25)."""
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 6.5, CORREDOR)


def _sequencia_26(c):
    """A palavra do sofá; outra voz conhecida fala um turno inteiro do corredor (veredito aceito, sem caller_voice)."""
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 6.5, [(T + 3.0, T + 6.5, CORREDOR, 1.0)], veredito=False)
    c.ev(T + 6.5 + PAUSA_S + 0.1, "voice_gate", "accepted_after_stop")


def c01(c):
    c.palavra(T, SOFA)


def c02(c):
    c.som(0, 1e9, TV, 0.3)
    c.palavra(T, SOFA)


def c03(c):
    c.palavra(T, SOFA, som=False)
    c.alternada(T - 0.70, 8, TV, SOFA)  # 8 pedaços: TV primeiro, número par, mesma energia


def c04(c):
    c.som(0, T - 0.72, TV, 3.0)
    c.palavra(T, SOFA)


def c05(c):
    c.som(T + 0.02, 1e9, TV, 3.0)
    c.palavra(T, SOFA, conecta_em=T + 0.35)


def c06(c):
    c.palavra(T, 355)
    c.som(T - 0.10, T, 5.0, 1.0)  # a palavra segue 355° e depois 5°


def c07(c):
    c.palavra(T, SOFA, som=False)
    c.som(T - 0.07, T - 0.04, SOFA)  # uma só leitura na janela (a do instante T-0,05)


def c08(c):
    c.palavra(T, SOFA, energia=0.0)


def c09(c):
    c.falha = (T - 0.72, T)  # o USB falha durante a palavra
    c.palavra(T, SOFA)


def c10_friday(c):
    c.palavra(T, PORTA, nome="friday")


def c10_sexta(c):
    c.palavra(T, PORTA, nome="sexta_feira")


def c11(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 6.5, SOFA)


def c12(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 6.5, SOFA + 30)


def c13(c):
    _sequencia_13(c)


def c14(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 6.5, PORTA)


def c15(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 6.0, [(T + 3.0, T + 4.5, SOFA, 1.0), (T + 4.5, T + 6.0, CORREDOR, 1.0)])
    c.marca(T + 7.1, "depois_1")  # depois do veredito do primeiro turno
    c.fala(T + 8.0, T + 11.5, CORREDOR)


def c16(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 5.0, [(T + 3.0, T + 5.0, TV, 1.0)], veredito=False)  # 2 s de TV, sem caller_voice
    c.ev(T + 5.5, "voice_gate", "dropped_after_stop")  # 3 s depois do fim da resposta dela


def c17(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.alternada(T + 3.0, 36, SOFA, TV)


def c18(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 6.0, [(T + 3.0, T + 6.0, SOFA, 1.0), (T + 3.0, T + 6.0, TV, 3.0)])  # a TV mais forte
    c.fala(T + 8.0, T + 9.5, SOFA, veredito=False)  # o turno seguinte vai ao servidor


def c19(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 4.2, [(T + 3.0, T + 4.2, CORREDOR, 1.0)], veredito=False)
    c.ev(T + 4.2 + PAUSA_S + 0.1, "voice_gate", "short_after_stop")


def c20(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 6.5, CORREDOR, veredito=False)  # o turno 2 para em T+7,3
    c.fala(T + 7.5, T + 9.0, TV, veredito=False)  # a TV abre o turno 3 antes do veredito do turno 2
    c.veredito(T + 8.1, True, k=2)  # o veredito do turno 2, pelo id dele


def c21(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 6.5, [(T + 3.0, T + 6.5, CORREDOR, 1.0)], veredito=False)
    c.veredito(T + 3.6, False, k=2)  # veredito cedo, com poucas leituras
    c.marca(T + 5.0, "antes_do_fim")  # o turno fecha na parada: só o pendente o julga


def c22(c):
    _sequencia_13(c)  # o cenário 13 inteiro, dentro deste cenário
    c.resposta_dela(T + 9.0)
    c.palavra(T + 10.0, CORREDOR, conecta_em=False)  # "Friday" do corredor por cima da resposta dela


def c23(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.ev(T + 2.5, "cerebro_pendente", 1)
    c.tique_de(T + 1.0, T + 95.0)  # o teto de 90 s solta a trava em T+91 s; a conversa segue aberta
    c.ev(T + 92.0, "cerebro_entregando")  # a resposta chega com a conversa em aguardando
    c.ev(T + 92.2, "cerebro_pendente", 0)
    c.resposta_dela(T + 92.5, dur=1.5)  # ela fala: ela_comecou, resposta_completa, ela_parou
    c.fala(T + 96.0, T + 99.5, CORREDOR)  # quem chamou fala do corredor, depois da resposta: turno 2


def c24(c):
    c.palavra(T, SOFA, energia=0.0)  # sem direção: sem trava
    c.resposta_dela(T + 1.0)
    c.fala(T + 3.0, T + 4.5, CORREDOR)


def c25(c):
    _sequencia_13(c)
    c.ev(T + 9.0, "encerrar", "agradecimento")  # a conversa fecha
    c.palavra(T + 12.0, SOFA)  # nova palavra do sofá


def c26(c):
    _sequencia_26(c)


def c27(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.alternada(T + 3.0, 36, SOFA, CORREDOR)  # os dois falam juntos, alternando


def c28(c):
    _sequencia_26(c)
    c.fala(T + 8.0, T + 10.5, SOFA)  # quem chamou fala do sofá; o turno da outra voz não conta


def c29(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.som(T + 3.0, T + 6.5, CORREDOR)  # quem chamou sai do feixe
    c.inicio_fala(T + 3.0)
    c.som(T + 6.6, T + 8.4, TV, 1.0)  # a TV na pausa
    c.parada(T + 8.5, pausa=2.0, valor="fallback")  # fecha pelo fallback de 2,0 s
    c.veredito(T + 8.7, True)


def c30(c):
    c.palavra(T, SOFA)  # quem chamou não tem cadastro
    c.resposta_dela(T + 1.0)
    c.fala_em(T + 3.0, T + 6.5, [(T + 3.0, T + 6.5, CORREDOR, 1.0)], veredito=False)
    c.ev(T + 6.5 + PAUSA_S + 0.1, "voice_gate", "accepted_after_stop")  # aceito pela âncora da conversa


def c31(c):
    c.palavra(T, SOFA)
    c.resposta_dela(T + 1.0)
    c.som(T + 3.0, T + 4.2, SOFA, 1.0)
    c.som(T + 4.2, T + 6.3, TV, 3.0)
    c.inicio_fala(T + 3.0)
    c.veredito(T + 6.3, False, k=2)  # veredito aos 3,3 s do início, com o turno ainda aberto
    c.parada(T + 6.3 + PAUSA_S)


def c32(c):
    c.palavra(T, SOFA, som=False)
    c.som(T - 0.70, T - 0.40, SOFA, 1.0)  # a voz só até -0,40 s; a janela de 0,70 s precisa dela


# ---- o que é esperado (o da tabela do brief) ---------------------------------------------------------------------

def _travado_em(graus):
    return lambda rs: rs[0].travado and perto(rs[0].graus, graus)


def _soltou_por(motivo, rs):
    return (not rs[0].travado) and rs[0].motivos[-1:] == [motivo]


CENARIOS = [
    Cen(1, "quiet_room_word_from_sofa", "locked 178", [c01], _travado_em(SOFA)),
    Cen(2, "tv_on_quiet_under_voice_locks", "locked 178", [c02], _travado_em(SOFA)),
    Cen(3, "tv_as_loud_alternating_no_lock", "no lock",
        [c03], lambda rs: (not rs[0].travado) and rs[0].wake[0]["n_free"] >= 2 and rs[0].wake[0]["resultant"] < 0.8),
    Cen(4, "tv_ends_before_word_window_locks", "locked 178", [c04], _travado_em(SOFA)),
    Cen(5, "tv_starts_after_word_connection_late", "locked 178", [c05], _travado_em(SOFA)),
    Cen(6, "word_355_then_5_locks_at_0", "locked 0", [c06], _travado_em(0.0)),
    Cen(7, "one_reading_only_no_lock", "no lock",
        [c07], lambda rs: (not rs[0].travado) and rs[0].wake[0]["n_free"] == 1),
    Cen(8, "zero_energy_sound_no_lock", "no lock",
        [c08], lambda rs: (not rs[0].travado) and rs[0].wake[0]["n_polls"] > 0 and rs[0].wake[0]["n_free"] == 0),
    Cen(9, "usb_fails_during_word_conversation_opens", "no lock, the conversation opens",
        [c09], lambda rs: (not rs[0].travado) and rs[0].falhas > 0 and rs[0].conexoes >= 1),
    Cen(10, "each_wake_word_locks_at_door_same_fields", "locked 120 for each word, same log fields",
        [c10_friday, c10_sexta],
        lambda rs: all(r.travado and perto(r.graus, PORTA) for r in rs) and rs[0].campos == rs[1].campos),
    Cen(11, "caller_stays_one_followup_is_near", "locked, near", [c11],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) == "near"),
    Cen(12, "caller_30_degrees_away_is_near", "locked, near", [c12],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) == "near"),
    Cen(13, "caller_moves_sofa_to_corridor_released", "released caller_moved", [c13],
        lambda rs: _soltou_por("caller_moved", rs) and rs[0].res(2) == "moved" and rs[0].conexao_aberta),
    Cen(14, "caller_moves_sofa_to_door_released", "released caller_moved", [c14],
        lambda rs: _soltou_por("caller_moved", rs) and rs[0].res(2) == "moved"),
    Cen(15, "move_inside_first_turn_locked_then_second_released", "locked after the first, released after the second",
        [c15],
        lambda rs: rs[0].marcas["depois_1"]["travado"] is True and rs[0].res(3) == "moved"
        and _soltou_por("caller_moved", rs)),
    Cen(16, "tv_followup_no_verdict_stays_locked", "locked", [c16],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) is None and rs[0].turno_no_feixe(2, TV)),
    Cen(17, "caller_and_tv_alternating_is_scattered", "locked, scattered", [c17],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) == "scattered"),
    Cen(18, "tv_louder_whole_turn_released_known_limit", "released (known limit); conversation open, next turn sent",
        [c18],
        lambda rs: _soltou_por("caller_moved", rs) and rs[0].res(2) == "moved" and rs[0].conexao_aberta
        and rs[0].turnos_inicio >= 3),
    Cen(19, "move_followup_under_1_5s_short_locked", "locked", [c19],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) is None and rs[0].turno_no_feixe(2, CORREDOR)),
    Cen(20, "verdict_after_stop_with_tv_in_new_turn_released_by_first_id", "released, by the id of the first turn",
        [c20],
        lambda rs: _soltou_por("caller_moved", rs) and rs[0].res(2) == "moved"),
    Cen(21, "early_verdict_few_readings_judged_at_turn_end", "released at the end of the turn", [c21],
        lambda rs: rs[0].marcas["antes_do_fim"]["travado"] is True and _soltou_por("caller_moved", rs)
        and rs[0].resultados(2) == ["few_readings", "moved"]),
    Cen(22, "friday_from_corridor_over_answer_after_13_locks_270", "locked 270", [c22],
        lambda rs: _travado_em(CORREDOR)(rs) and rs[0].motivos[:1] == ["caller_moved"]),
    Cen(23, "cerebro_pendente_95s_ceiling_then_verdict_writes_nothing", "released ceiling90; a later caller_voice writes nothing",
        [c23],
        lambda rs: _soltou_por("ceiling90", rs) and rs[0].conexao_aberta and rs[0].conexoes == 1
        and rs[0].turno_aberto(2) and rs[0].turno_fechado(2) and rs[0].res(2) is None
        and rs[0].ultima_escrita_feixe is not None and rs[0].ultima_escrita_feixe <= rs[0].soltou_em[-1]),
    Cen(24, "conversation_without_lock_verdict_writes_nothing", "no lock, no write", [c24],
        lambda rs: (not rs[0].travado) and rs[0].turnos == [] and not rs[0].ligou and rs[0].turno_aberto(2)),
    Cen(25, "new_word_after_release_and_close_locks_clean_summary",
        "locked 178; the old summary says caller_moved", [c25],
        lambda rs: _travado_em(SOFA)(rs) and len(rs[0].resumos) == 1 and rs[0].resumos[0].get("release") == "caller_moved"
        and rs[0].modos[-1]["reason"] == "locked"),
    Cen(26, "other_known_voice_full_turn_from_corridor_keeps_lock", "locked 178", [c26],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) is None and rs[0].turno_no_feixe(2, CORREDOR)),
    Cen(27, "caller_and_other_voice_at_once_scattered_or_mixed", "locked, scattered or mixed", [c27],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) in ("scattered", "mixed")),
    Cen(28, "after_26_caller_from_sofa_is_near_other_turn_not_counted", "locked, near", [c28],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(3) == "near" and rs[0].res(2) is None),
    Cen(29, "fallback_closes_followup_tv_in_pause_released", "released", [c29],
        lambda rs: _soltou_por("caller_moved", rs) and rs[0].res(2) == "moved"),
    Cen(30, "unenrolled_caller_accepted_by_anchor_moves_locked", "locked", [c30],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) is None and rs[0].turno_no_feixe(2, CORREDOR)),
    Cen(31, "caller_1_2s_then_tv_open_turn_verdict_3_3s_mixed", "locked, mixed", [c31],
        lambda rs: _travado_em(SOFA)(rs) and rs[0].res(2) == "mixed"),
    Cen(32, "word_voice_ends_at_0_40s_still_locks_178", "locked 178", [c32], _travado_em(SOFA)),
]


# ---- o banco: monta o programa, roda o roteiro e mede ------------------------------------------------------------

class BancoDeMesa(lig.Base):
    """Um teste por cenário. Cada teste monta o programa do zero, sozinho, sem thread e sem sleep."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.obtido, self.leituras_por_s = None, None
        self.threads_antes = set(threading.enumerate())

    async def asyncTearDown(self):
        # o giro do anel é um Timer que se repete enquanto ela pensa: "off" para a cadeia e o Timer pendente é cancelado
        self.s.anel.show("off")
        novas = [t for t in threading.enumerate() if t not in self.threads_antes and t.is_alive()]
        for t in novas:
            if isinstance(t, threading.Timer):
                t.cancel()
        for t in novas:
            t.join(timeout=1.0)
        await super().asyncTearDown()

    def turno(self, k=None):
        """O turn_id do k-ésimo `speech_started` mandado à conversa (k None = o último)."""
        inicios = [d for tipo, d in lig.F.mensagens if tipo == "speech_started"]
        return inicios[-1 if k is None else k - 1]["turn_id"]

    def _montar(self, relogio, placa):
        import cadastro
        self.p_placa.stop()
        self.p_placa = mock.patch.object(fs.placa, "ler_placa", return_value="xvf3800")
        self.p_placa.start()
        for alvo in (mock.patch.object(fs.xvf_link, "XvfLink", return_value=placa),
                     mock.patch.object(fs, "time", relogio),
                     mock.patch.object(fs, "DIRECOES", os.path.join(self.d, "direcoes.ndjson")),
                     mock.patch.object(fs, "Emissor",
                                       lambda url, token: EMISSOR_ORIGINAL(url, token, iniciar_thread=False)),
                     mock.patch.object(fs.placa, "MixerXvf",
                                       lambda *a, **k: MIXER_ORIGINAL(*a, executar=_executor_falso, **k)),
                     mock.patch.object(fs.volume_inicial, "aplicar",
                                       lambda *a, **k: VOLUME_ORIGINAL(*a, run=_executor_falso, **k)),
                     mock.patch.object(subprocess, "Popen", _sem_processo),
                     mock.patch.object(subprocess, "run", _sem_processo)):
            alvo.start()
            self.addCleanup(alvo.stop)
        s = fs.Satelite(asyncio.get_running_loop())
        s.doa_trava._relogio = relogio.monotonic
        s.cfg["tv_azimuth_deg"] = None  # sem feixe da TV (brief)
        s.maestro.mudo = False
        s.vozes = cadastro.Vozes(os.path.join(self.d, "vozes"))
        self.s = s
        return s

    async def _rodar(self, montar):
        cena = Cena()
        cena.banco = self
        montar(cena)
        lig.F.__init__()
        relogio = Relogio()
        placa = PlacaSimulada(relogio)
        placa.sons, placa.falha = list(cena.sons), cena.falha
        self.placa = placa
        s = self._montar(relogio, placa)
        motivos, soltou_em = [], []
        soltar_original = s.doa_trava.soltar

        def soltar(motivo="closed"):  # só observa: o soltar do programa, com o motivo e a hora do relógio simulado
            motivos.append(motivo)
            soltou_em.append(relogio.t)
            return soltar_original(motivo)
        s.doa_trava.soltar = soltar
        fim = max(t for t, _ in cena.eventos) + 0.5
        roteiro = Roteiro(relogio, cena.eventos, fim)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            doa.ler_continuo(placa, s.doa_livre, roteiro, relogio=relogio.monotonic,
                             energia=s.energia, ativo=s._escuta_dois_feixes)
        linhas = []
        for ln in buf.getvalue().splitlines():
            try:
                linhas.append(json.loads(ln))
            except ValueError:
                pass
        await asyncio.sleep(0)  # as tarefas que a conversa agendou rodam aqui, não no meio do roteiro

        ult, ligou = {}, False
        for nome, valores in placa.escritas:
            ult[nome] = valores
            ligou = ligou or (nome == "AEC_FIXEDBEAMSONOFF" and valores == [1])
        if s.doa_trava.travado:
            esperado = {"AEC_FIXEDBEAMSONOFF": [1], "AUDIO_MGR_OP_R": [7, 0], "AUDIO_MGR_OP_L": [6, 0]}
        elif ligou:
            esperado = {"AEC_FIXEDBEAMSONOFF": [0], "AUDIO_MGR_OP_R": [7, 3], "AUDIO_MGR_OP_L": [8, 0]}
        else:
            esperado = {}
        coerente = all(ult.get(k) == v for k, v in esperado.items()) and (ligou or not esperado)

        def de(nome):
            return [l[nome] for l in linhas if nome in l]
        def de_feixe(nome):  # os registradores que a trava escreve (TravaFeixe) e só eles
            return nome.startswith("AEC_FIXEDBEAMS") or nome in ("AUDIO_MGR_OP_R", "AUDIO_MGR_OP_L")
        ultima_escrita_feixe = max((t for t, nome, _ in placa.diario if de_feixe(nome)), default=None)
        feixe = []
        for ini, fim in cena.janelas():
            m = s.doa_livre.medir(ini, fim)
            feixe.append((None if m.theta is None else round(math.degrees(m.theta) % 360), m.n))
        return Resultado(
            soltou_em=soltou_em, ultima_escrita_feixe=ultima_escrita_feixe,
            feixe=feixe, msgs=[(tipo, (d or {}).get("turn_id")) for tipo, d in lig.F.mensagens],
            chamadas_evitadas=len(CHAMADAS_EVITADAS),
            travado=s.doa_trava.travado,
            graus=None if not s.doa_trava.travado else math.degrees(s.doa_trava.theta_a) % 360,
            motivos=motivos, ligou=ligou, coerente=coerente, marcas=cena.marcas,
            escritas_fim=len(placa.escritas), falhas=placa.falhas_leitura,
            wake=de("wake_direction"), turnos=de("turn_direction"), modos=de("two_beam_mode"),
            resumos=de("two_beam_summary"),
            campos=set(de("wake_direction")[0].keys()) if de("wake_direction") else set(),
            turnos_inicio=len([1 for tipo, _ in lig.F.mensagens if tipo == "speech_started"]),
            conexoes=len(lig.F.conexoes), conexao_aberta=s.conexao is not None,
            leituras_energia=placa.leituras_energia, duracao_s=fim - INICIO,
            linhas=linhas)

    async def _executar(self, num):
        spec = CENARIOS[num - 1]
        rs = [await self._rodar(m) for m in spec.montar]
        self.leituras_por_s = rs[0].leituras_energia / rs[0].duracao_s
        self.obtido = " | ".join(r.resumo() for r in rs)
        self.assertTrue(all(r.coerente for r in rs), f"placa incoerente: {self.obtido}")
        self.assertTrue(spec.ok(rs), f"esperado {spec.esperado}; obtido {self.obtido}")


def _cria_testes():
    for spec in CENARIOS:
        async def teste(self, _num=spec.num):
            await self._executar(_num)
        teste.__name__ = f"test_{spec.num:02d}_{spec.nome}"
        setattr(BancoDeMesa, teste.__name__, teste)


_cria_testes()


def _tabela():
    """`python3 test_doa_bench.py`: o cenário, o esperado, o obtido e se bateu, um por linha."""
    print("scenario | expected | got | ok")
    falhas, taxa = 0, None
    for spec in CENARIOS:
        t = BancoDeMesa(f"test_{spec.num:02d}_{spec.nome}")
        res = unittest.TestResult()
        t.run(res)
        ok = res.wasSuccessful()
        falhas += 0 if ok else 1
        if taxa is None and t.leituras_por_s is not None:
            taxa = t.leituras_por_s
        print(f"{spec.num:02d} {spec.nome} | {spec.esperado} | {t.obtido} | {'OK' if ok else 'FAIL'}")
    print(f"{len(CENARIOS) - falhas}/{len(CENARIOS)} OK")
    if taxa is not None:
        print(f"leituras de energia por segundo simulado (cenário 1): {taxa:.2f}")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(_tabela())
