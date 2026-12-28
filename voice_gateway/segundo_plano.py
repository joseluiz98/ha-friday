"""Modo em segundo plano da voz (01/10): lógica pura, sem Pipecat, testada em test_segundo_plano.py.

O Gemini Live da família 3.x não tem chamada de função não bloqueante (só a 2.5 tem). Então o bot
espera o cérebro por uma janela curta; se ele não responder nela, a voz avisa que vai contar depois e
a conversa segue. Quando a resposta chega, ela é entregue no primeiro silêncio, ou por push ao dono
se a conversa já terminou.
"""

import asyncio
import re
import time

import local_config


async def esperar_com_janela(tarefa, janela):
    """Espera a tarefa por até `janela` segundos, sem cancelá-la. Devolve (pronta, resultado)."""
    try:
        return True, await asyncio.wait_for(asyncio.shield(tarefa), janela)
    except asyncio.TimeoutError:
        return False, None


class EstadoDaConversa:
    """Quem está falando numa conexão de voz e quantos pedidos ao cérebro estão pendentes.

    O Gemini Live não emite "usuário começou/parou de falar"; os sinais disponíveis são o início e o
    fim da fala da voz e a transcrição da fala do dono.
    """

    def __init__(self, relogio=time.monotonic):
        self._relogio = relogio
        self.aberta = True
        self.voz_falando = False
        self.pendentes = 0
        self.ultima_atividade = relogio()
        self.voz_parou_em = None  # when her last speech ended

    def _marca(self):
        self.ultima_atividade = self._relogio()

    def voz_comecou(self):
        self.voz_falando = True
        self._marca()

    def voz_parou(self):
        self.voz_falando = False
        self._marca()
        self.voz_parou_em = self.ultima_atividade

    def jose_falou(self):
        self._marca()

    def silencio(self, minimo):
        return not self.voz_falando and self._relogio() - self.ultima_atividade >= minimo

    def manter_aberta(self):
        """No tempo limite de inatividade: não encerrar enquanto houver resposta a caminho."""
        return self.pendentes > 0


# How long an open turn of the Pi can hold an answer of the brain: TV talk can keep a turn open for a long time.
ESPERA_FALA_S = 8.0


async def esperar_fim_da_fala(falando, prazo=ESPERA_FALA_S, passo=0.1, dormir=asyncio.sleep, relogio=time.monotonic):
    """Waits while the person has an open turn (`falando()`), `prazo` seconds at most. The voice gate holds that audio,
    so neither the model nor the transcript shows it yet."""
    fim = relogio() + prazo
    while falando() and relogio() < fim:
        await dormir(passo)


async def esperar_silencio(estado, minimo=2.0, passo=0.3, dormir=asyncio.sleep, falando=lambda: False,
                           relogio=time.monotonic):
    """True no primeiro silêncio com a conversa aberta; False se ela fechar antes. An open turn of the person
    (`falando()`) counts as activity, ESPERA_FALA_S at most since she last spoke: TV talk with short pauses must
    not hold the answer without end."""
    fim = None
    while estado.aberta:
        if estado.voz_falando:
            fim = None
        if falando():
            fim = relogio() + ESPERA_FALA_S if fim is None else fim
            if relogio() < fim:
                estado.jose_falou()
            elif not estado.voz_falando:
                return True
        if estado.silencio(minimo):
            return True
        await dormir(passo)
    return False


def texto_para_gemini(pedido, resposta):
    return (
        f'[Resposta do cérebro ao pedido "{pedido}"]\n{resposta}\n\n'
        "Conte isso ao " + local_config.owner() + " agora, resumido e com as suas palavras."
    )


def texto_push(pedido, resposta, limite=700):
    sufixo = "… (resposta completa no app da Sexta-feira)"
    limpo = resposta.replace("**", "").replace("`", "")
    limpo = re.sub(r"(?m)^\s*#+\s*", "", limpo)
    limpo = re.sub(r"\s+", " ", limpo).strip()
    texto = f"Sobre “{pedido[:80]}”: {limpo}"
    if len(texto) > limite:
        texto = texto[: limite - len(sufixo)].rstrip() + sufixo
    return texto


class RespostasPeloTelegram:
    """14/11 (árvore de Natal): pedidos ao cérebro cuja resposta vai só pelo Telegram, porque o pedido do canal veio
    depois da chamada ao cérebro. Esses pedidos não seguram a conversa do satélite aberta."""

    def __init__(self):
        self._tarefas, self._marcadas = set(), set()

    def acompanhar(self, tarefa):
        self._tarefas = {t for t in self._tarefas if not t.done()}
        self._tarefas.add(tarefa)

    def marcar(self) -> int:
        abertas = {t for t in self._tarefas if not t.done()}
        self._marcadas |= abertas
        return len(abertas)

    def vai_pelo_telegram(self, tarefa) -> bool:
        return tarefa in self._marcadas

    def segurando(self, pendentes: int) -> int:
        """Dos `pendentes` ainda em curso, quantos seguram a conversa (os marcados para o Telegram não seguram)."""
        return max(0, pendentes - sum(1 for t in self._marcadas if not t.done()))


def texto_telegram(pedido, resposta, limite=3500):
    """A resposta inteira (o Telegram aceita 4096), sem negrito nem código do markdown, com as quebras de linha."""
    sufixo = "… (resposta completa no app da Sexta-feira)"
    limpo = resposta.replace("**", "").replace("`", "")
    limpo = re.sub(r"(?m)^\s*#+\s*", "", limpo).strip()
    texto = f"Sobre “{pedido[:80]}”:\n\n{limpo}"
    if len(texto) > limite:
        texto = texto[: limite - len(sufixo)].rstrip() + sufixo
    return texto
