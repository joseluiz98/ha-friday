"""Núcleo puro de decisão do portão de voz (um turno por instância).

Sem asyncio e sem I/O: recebe áudio e notas de voz, devolve ações. A camada de
frames (Tarefa 7) traduz as ações. Semântica: spec 2026-12-04-tv-proof-listening,
Parte 3 (segurar, pontuar, aceitar, cortar, fail open) e o brief da Tarefa 6.

Janelas: a i-ésima cobre [1.5*i, 1.5*i + 3.0) s do turno, 16 kHz, 16 bit mono.
"""
import time

SEGURANDO = "segurando"   # nada enviado ainda; aguarda o primeiro veredito
ACEITO = "aceito"         # iniciar emitido; transmitindo ao vivo, com corte
FALHA = "falha_aberta"    # fail open: transmite tudo, sem corte nem descarte
CORTADO = "cortado"       # parar emitido; o resto do turno é descartado


class DecisorTurno:
    def __init__(self, primeiro, limiar, rate=16000, relogio=time.monotonic):
        self._primeiro = primeiro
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
        self._acao = None
        self._corte_s = None
        self._held_ms = None
        self._latencia_ms = None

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
        elif self._estado == FALHA:
            self._enviar(acoes, pcm)
            self._enviado = len(self._buf)
        return acoes

    def nota(self, indice, score, pessoa):
        if self._fechado or self._estado == FALHA or indice not in self._pendentes:
            return []
        if score is None:
            return self._falha_aberta()
        self._pendentes.discard(indice)
        self._veredictos.append({"i": indice, "t0": 1.5 * indice,
                                 "score": float(score), "person": pessoa})
        aceita = score >= self._limiar
        acoes = []
        if self._estado == SEGURANDO:
            if aceita:
                self._aceitar(acoes, indice)
                if self._fim:
                    acoes.append(("parar",))
                    self._fechado = True
                else:
                    self._avancar(acoes)
            elif self._fim and not self._pendentes:
                self._decidir_sem_aceite(acoes)
        elif self._estado == ACEITO:
            if aceita and indice > self._ultima:
                self._ultima = indice
            self._avancar(acoes)
        return acoes

    def prazo(self, indice):
        if self._fechado or indice not in self._pendentes:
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
        if self._estado == FALHA:
            acoes.append(("parar",))
            self._fechado = True
            return acoes
        # SEGURANDO: nenhuma janela aceita ainda.
        if not self._primeiro and total < self._hop:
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
        inicio = 0 if (self._primeiro or i == 0) else max(0, i * self._hop - self._recuo)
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
        if self._primeiro:
            # O primeiro turno nunca é cortado.
            self._enviar(acoes, self._buf[self._enviado:total])
            self._enviado = total
            return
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
        if self._fechado or self._estado == FALHA:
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
