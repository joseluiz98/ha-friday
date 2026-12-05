"""Direção aprendida do feixe de escuta (spec tv-proof, Tarefa 8).

Cada wake word (e cada fala de um feixe de escuta) grava uma linha NDJSON {"t", "deg", "beam"}. `aprender` lê a
última semana e devolve a direção onde o morador costuma falar, o segundo cluster (outro cômodo/pessoa) e a
distribuição por setor. Só stdlib. Testes: python3 -m unittest -q test_escuta
"""
import json
import math
import os

HISTORICO_S = 7 * 86400.0
ARQUIVO = "~/satelite/estado/escuta_direcoes.ndjson"
BINS = 36            # 36 faixas de 10 graus
BIN_GRAUS = 10
SETORES = 12         # 12 setores de 30 graus
MIN_AMOSTRAS = 10
SEGUNDO_DIST_MIN = 60.0
SEGUNDO_FRACAO_MIN = 0.25
MOVEU_GRAUS = 20.0
TOLERANCIA_CENTRO = 10.0   # centro da faixa precisa estar a 10 graus da média circular das amostras
BEAMS = ("auto", "listen")


def _dif(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return min(d, 360 - d)


def _media_circular(graus) -> float:
    s = sum(math.sin(math.radians(g)) for g in graus)
    c = sum(math.cos(math.radians(g)) for g in graus)
    return math.degrees(math.atan2(s, c)) % 360


def _faixa(graus: float) -> int:
    return int((graus % 360) // BIN_GRAUS)


def _span(k: int) -> set:
    return {(k - 1) % BINS, k, (k + 1) % BINS}


def _ler(caminho: str) -> list:
    try:
        with open(os.path.expanduser(caminho)) as f:
            linhas = f.read().splitlines()
    except OSError:
        return []
    out = []
    for ln in linhas:
        try:
            r = json.loads(ln)
            t, deg = float(r["t"]), float(r["deg"])
        except (ValueError, KeyError, TypeError):
            continue
        if not (math.isfinite(t) and math.isfinite(deg)):
            continue  # NaN/Infinity no arquivo: linha descartada, nunca levanta
        out.append({"t": t, "deg": deg % 360, "beam": str(r.get("beam", ""))})
    return out


def registrar(caminho: str, graus: float, feixe: str, agora: float) -> None:
    """Acrescenta uma direção (graus) e poda o que tem mais de 7 dias. Escrita atômica (como doa.registrar_direcao).
    Valor não finito (NaN/inf) é ignorado sem levantar exceção. Cria a pasta do arquivo se faltar."""
    if not (math.isfinite(graus) and math.isfinite(agora)):
        return
    caminho = os.path.expanduser(caminho)
    mantidas = [r for r in _ler(caminho) if r["t"] >= agora - HISTORICO_S]
    mantidas.append({"t": agora, "deg": round(graus % 360, 1), "beam": feixe})
    pasta = os.path.dirname(caminho)
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w") as f:
        f.write("".join(json.dumps(r) + "\n" for r in mantidas))
    os.replace(tmp, caminho)


def aprender(caminho: str, agora: float) -> dict:
    """Direção aprendida na última semana.

    theta_deg: centro (10k+5) da faixa de maior soma das 3 faixas vizinhas (k-1, k, k+1, circular). Empate: a faixa
      com mais amostras próprias, depois a de menor índice. Se o centro estiver a mais de 10 graus da média circular
      das amostras dessa janela de 3 faixas (caso típico: a janela cruza 0 graus), usa a própria média circular.
    second_cluster_deg: média circular da melhor janela de 3 faixas cujo centro está a 60 graus ou mais de theta e
      que reúne 25% ou mais das amostras; None se não houver.
    None em theta/second com menos de 10 amostras.
    """
    janela = [r for r in _ler(caminho) if abs(agora - r["t"]) <= HISTORICO_S]
    graus = [r["deg"] for r in janela]
    n = len(graus)
    by_beam = {b: sum(1 for r in janela if r["beam"] == b) for b in BEAMS}
    sectors = [0] * SETORES
    for g in graus:
        sectors[int(g // (360 / SETORES)) % SETORES] += 1
    out = {"theta_deg": None, "samples": n, "by_beam": by_beam, "sectors": sectors, "second_cluster_deg": None}
    if n < MIN_AMOSTRAS:
        return out

    own = [0] * BINS
    for g in graus:
        own[_faixa(g)] += 1

    def soma(k):
        return sum(own[b] for b in _span(k))

    k = max(range(BINS), key=lambda i: (soma(i), own[i], -i))
    amostras = [g for g in graus if _faixa(g) in _span(k)]
    centro = BIN_GRAUS * k + BIN_GRAUS / 2
    media = _media_circular(amostras)
    theta = centro if _dif(centro, media) <= TOLERANCIA_CENTRO else media
    out["theta_deg"] = round(theta, 1)

    melhor = None
    for k2 in range(BINS):
        if _dif(BIN_GRAUS * k2 + BIN_GRAUS / 2, theta) < SEGUNDO_DIST_MIN:
            continue
        s2 = soma(k2)
        if s2 == 0 or s2 < SEGUNDO_FRACAO_MIN * n:
            continue
        if melhor is None or (s2, -k2) > (melhor[0], -melhor[1]):
            melhor = (s2, k2)
    if melhor is not None:
        amostras2 = [g for g in graus if _faixa(g) in _span(melhor[1])]
        out["second_cluster_deg"] = round(_media_circular(amostras2), 1)
    return out


def moveu(antes_deg: float, depois_deg: float) -> bool:
    """True se a direção andou mais de 20 graus (distância circular)."""
    return _dif(antes_deg, depois_deg) > MOVEU_GRAUS
