"""Fusão das duas fontes da palavra no decisor único (spec tv-proof, Tarefa 12).

O feixe automático (canal 1, o da palavra de sempre) e o feixe de escuta (canal 0, apontado para a direção aprendida)
são pontuados pelo mesmo modelo, em processos/quadros diferentes. `ouvir` guarda os resultados do feixe de escuta por
número de quadro (`seq`); `fundir` junta, palavra a palavra, a maior nota das duas fontes e diz quem liderou. Não há
ramo por nome de palavra: toda palavra passa pela mesma regra. Sem resultado do feixe de escuta na janela, devolve o
automático intacto.

Só stdlib. Testes: python3 -m unittest -q test_fusao
"""
import collections
import time

JANELA_PICO_S = 1.0       # picos(agora) olham ±1 s em volta do instante pedido
ATRASO_MAX_SEQ = 2        # um resultado do feixe de escuta vale para os quadros seq..seq+2 (ver `fundir`)
AMOSTRAS = 64             # ~5 s de quadros de 80 ms em cada fonte; o resto sai pelo maxlen


class Fusao:
    def __init__(self, janela_pico_s: float = JANELA_PICO_S, relogio=time.monotonic):
        self._janela, self._relogio = janela_pico_s, relogio
        self._escuta = collections.deque(maxlen=8)          # (seq, {palavra: nota}, voz), ordem de chegada
        self._hist_auto = collections.deque(maxlen=AMOSTRAS)    # (t, {palavra: nota})
        self._hist_escuta = collections.deque(maxlen=AMOSTRAS)  # (t, {palavra: nota})
        self._ultimo = {}  # palavra -> (nota do automático, nota do feixe de escuta ou None), do último `fundir`
        self._erros = []   # textos dos ("erro", texto) do worker, até o programa pegar com `drenar_erros`

    def ouvir(self, resultados) -> None:
        """Guarda o que o feixe de escuta devolveu. Itens ("erro", texto) e formas inesperadas são ignorados aqui
        (quem trata o erro é o programa)."""
        agora = self._relogio()
        for r in resultados:
            if r and r[0] == "erro":
                self._erros.append(str(r[1]) if len(r) > 1 else "")
                continue
            if not r or not isinstance(r[0], int) or len(r) != 3:
                continue
            seq, notas, voz = r
            self._escuta.append((seq, notas, voz))
            self._hist_escuta.append((agora, notas))

    def drenar_erros(self) -> list:
        """Textos dos erros do worker desde a última chamada (o programa loga cada um e trata como worker morto)."""
        out, self._erros = self._erros, []
        return out

    def fundir(self, seq: int, pred_auto: dict, voz_auto: float):
        """(pred, voz, lider): a maior nota por palavra entre o automático e o feixe de escuta mais novo com seq em
        [seq-2, seq]; empate fica com o automático. `lider[w]` é "auto" ou "listen". Sem resultado na janela, devolve o
        automático intacto (cópia) e todo líder é "auto"."""
        self._hist_auto.append((self._relogio(), dict(pred_auto)))
        candidatos = [r for r in self._escuta if seq - ATRASO_MAX_SEQ <= r[0] <= seq]
        notas_escuta, voz_escuta = None, None
        if candidatos:
            _, notas_escuta, voz_escuta = max(candidatos, key=lambda r: r[0])
        pred, lider, ultimo = {}, {}, {}
        for w, a in pred_auto.items():
            l = None if notas_escuta is None else notas_escuta.get(w)
            ultimo[w] = (a, l)
            if l is not None and l > a:
                pred[w], lider[w] = l, "listen"
            else:
                pred[w], lider[w] = a, "auto"
        self._ultimo = ultimo
        voz = voz_auto if voz_escuta is None else max(voz_auto, voz_escuta)
        return pred, voz, lider

    def ultimo(self) -> dict:
        """Notas cruas do último `fundir`: palavra -> (automático, feixe de escuta ou None). Cópia."""
        return dict(self._ultimo)

    def picos(self, agora: float) -> dict:
        """Maior nota por palavra em cada fonte, nos últimos ±1 s em volta de `agora` (relógio do construtor)."""
        return {"auto": _pico(self._hist_auto, agora, self._janela),
                "listen": _pico(self._hist_escuta, agora, self._janela)}

    def feixe_do_disparo(self, palavra: str, limiar: float) -> str:
        """"both" se cada feixe, sozinho, chegou ao limiar no último quadro fundido; senão quem chegou ("listen" ou
        "auto"). Sem nenhum dos dois no limiar (quadro sem disparo), vale "auto"."""
        auto, escuta = self._ultimo.get(palavra, (None, None))
        no_auto = auto is not None and auto >= limiar
        na_escuta = escuta is not None and escuta >= limiar
        if no_auto and na_escuta:
            return "both"
        if na_escuta:
            return "listen"
        return "auto"


def _pico(hist, agora: float, janela: float) -> dict:
    out = {}
    for t, notas in hist:
        if abs(t - agora) > janela:
            continue
        for w, n in notas.items():
            if n > out.get(w, float("-inf")):
                out[w] = n
    return out
