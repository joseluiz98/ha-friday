"""Funções puras para virar candidatas rotuladas pelo dono em raw/<data>_ambient_calls (07/12/2026)."""
import hashlib

CORTE_PRE_S, CORTE_POS_S = 0.2, 0.25
CAPTURA_CORRIGIDA = "2026-12-04T12:13"  # PR #73 no MK2; antes disso o áudio tinha buracos
NOTAS = {"cortada": "palavra cortada pela captura: nem positivo nem negativo",
         "citacao": "contém a palavra sem ser chamada (inclusive TV): nem positivo nem negativo",
         "nao_sei": "chamada que uma pessoa sem contexto não entende: nem positivo nem negativo",
         "sem_palavra": "sem a palavra (ouvido pelo dono)", "tv_conversa": "sem a palavra (ouvido pelo dono)"}


def rotulo(x):
    """Rótulo do dono numa linha da página de escuta: `rotulo` ou o nome antigo do campo (`rotulo_<quem>`, 07/12)."""
    return next(v for k, v in x.items() if k == "rotulo" or k.startswith("rotulo_"))


def lados(chamadas):
    """Lado fixo por (dia, episodio). Estratos por pessoa e período: em cada um, 1 de cada 4 episódios (no mínimo 1
    se houver 2 ou mais) vai para a prova, na ordem de um hash estável."""
    estratos = {}
    for c in chamadas:
        k = (c["dia"], c["episodio"])
        e = (c["pessoa"], c["hora_iso"] >= CAPTURA_CORRIGIDA)
        estratos.setdefault(k, set()).add(e)
    grupos = {}
    for k, es in estratos.items():
        grupos.setdefault(max(es), []).append(k)  # episódio com duas pessoas conta no estrato maior
    lado = {}
    for eps in grupos.values():
        eps = sorted(eps, key=lambda k: hashlib.sha1(f"{k[0]}/{k[1]}".encode()).hexdigest())
        n = max(1, round(len(eps) / 4)) if len(eps) > 1 else 0
        for i, k in enumerate(eps):
            lado[k] = "holdout" if i < n else "train"
    return lado


def nomes(itens):
    """HHMMSS_<n>, único mesmo com duas ocorrências no mesmo segundo."""
    vistos, out = {}, []
    for i in itens:
        base = i["hora_iso"][11:19].replace(":", "")
        vistos[(i["dia"], base)] = vistos.get((i["dia"], base), 0) + 1
        out.append(f"{base}_{vistos[(i['dia'], base)]}")
    return out
