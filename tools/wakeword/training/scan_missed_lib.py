"""Partes puras da busca de chamadas perdidas no áudio de ambiente (06/12/2026). Sem numpy, Whisper ou openWakeWord."""
import datetime as dt
import re
import unicodedata

TAXA = 16000
# 18/12: abaixo de 0,3 de limiar o "quase" some e a chamada perdida sai como recusa (MK2: 408 "quase" em 13/12, 5 em 15/12)
RECUSAS = ("barrada_verificador", "sem_voz", "paciencia")
ANCORAS = ("ativou", "quase", "sussurro") + RECUSAS
ANTES, DEPOIS = 120, 30
PEDACO_S, SOBRA_S = 50.0, 2.0
LIMIAR = 0.5
EPISODIO_S = 20.0


def ts(texto):
    return dt.datetime.fromisoformat(texto).timestamp()


def inicio_do_bloco(nome):
    m = re.search(r"(\d{8}_\d{6})\.wav$", nome)
    return dt.datetime.strptime(m.group(1), "%Y%m%d_%H%M%S").timestamp() if m else None


def blocos_com_tempo(blocos, bloco_s=300.0):
    """blocos = [(nome, nframes)] → [{nome, ini, fim, curto}]. Antes de 04/12 a captura perdia amostras (bloco com menos
    áudio que o tempo de parede): quando o bloco seguinte é contíguo, `fim` vem do começo dele e o tempo é esticado."""
    itens = sorted((inicio_do_bloco(n), n, f) for n, f in blocos if inicio_do_bloco(n) is not None)
    out = []
    for k, (ini, nome, nframes) in enumerate(itens):
        dur = nframes / TAXA
        span = itens[k + 1][0] - ini if k + 1 < len(itens) else None
        if span is None or not dur <= span <= bloco_s * 1.15:
            span = dur
        out.append({"nome": nome, "ini": ini, "fim": ini + span, "dur": dur, "curto": span - dur > 2.0})
    return out


def janelas(tempos_ancoras, antes=ANTES, depois=DEPOIS):
    out = []
    for t in sorted(tempos_ancoras):
        a, b = t - antes, t + depois
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def recortes(janela, blocos):
    """Pedaços de bloco que cobrem a janela: [(bloco, amostra_ini, amostra_fim)]. Bloco curto ganha margem extra."""
    a, b = janela
    out = []
    for bl in blocos:
        folga = (bl["fim"] - bl["ini"]) - bl["dur"]
        x, y = max(a - folga, bl["ini"]), min(b + folga, bl["fim"])
        if y <= x or bl["dur"] <= 0:
            continue
        escala = bl["dur"] / (bl["fim"] - bl["ini"])  # tempo de parede → posição no arquivo
        i, f = int((x - bl["ini"]) * escala * TAXA), int((y - bl["ini"]) * escala * TAXA)
        if f > i:
            out.append((bl, i, f))
    return out


def tempo_de(mapa, seg):
    """mapa = [(seg_no_audio_ini, seg_no_audio_fim, t_ini, t_fim)] → hora de parede do segundo `seg` do áudio montado."""
    for a, b, ta, tb in mapa:
        if a <= seg <= b:
            return ta + (seg - a) * ((tb - ta) / (b - a) if b > a else 1.0)
    return mapa[-1][3]


def pedacos(total_s, tam=PEDACO_S, sobra=SOBRA_S):
    """Faixas (ini, fim, dono_ini, dono_fim): o Whisper vê [ini, fim]; só valem as palavras que começam no trecho dono,
    para a chamada na emenda não se perder nem contar duas vezes."""
    out, ini = [], 0.0
    while True:
        fim = min(ini + tam, total_s)
        ultimo = fim >= total_s
        out.append((ini, fim, ini + sobra / 2 if ini else 0.0, total_s + 1 if ultimo else fim - sobra / 2))
        if ultimo:
            return out
        ini = fim - sobra


def normalizar(palavra):
    s = unicodedata.normalize("NFD", palavra.lower())
    return re.sub(r"[^a-z]", "", "".join(c for c in s if unicodedata.category(c) != "Mn"))


def ocorrencias(palavras):
    """palavras = [{w, i, f, p}] → [{palavra, i, f, p}] com "friday" ou "sexta-feira" (juntas ou separadas)."""
    out, k = [], 0
    while k < len(palavras):
        x = palavras[k]
        n = normalizar(x["w"])
        prox = normalizar(palavras[k + 1]["w"]) if k + 1 < len(palavras) else ""
        if n in ("friday", "fraiday", "fryday"):
            out.append({"palavra": "friday", "i": x["i"], "f": x["f"], "p": x["p"]})
        elif n == "sextafeira":
            out.append({"palavra": "sexta_feira", "i": x["i"], "f": x["f"], "p": x["p"]})
        elif n == "sexta" and prox == "feira":
            y = palavras[k + 1]
            out.append({"palavra": "sexta_feira", "i": x["i"], "f": y["f"], "p": min(x["p"], y["p"])})
            k += 1
        k += 1
    return out


def escutando(t, falas, margem=1.0):
    """O detector estava ouvindo em `t`? Cada linha de falas tem a hora do FIM do trecho e a duração."""
    return any(fim - dur - margem <= t <= fim + margem for fim, dur in falas)


def candidatas(achados, eventos, falas, limiar=LIMIAR):
    """achados = [{palavra, t, t_fim, p, nota}] → as sem ativação por perto, com estado, episódio e `recusa` (a etapa
    que barrou a palavra, ou None). Nota >= limiar só entra com recusa: aí o modelo ouviu e quem perdeu foi outra etapa."""
    ativou = [ts(e["ts"]) for e in eventos if e.get("tipo") in ("ativou", "sussurro")]
    recusas = [(ts(e["ts"]), e["tipo"], e.get("palavra") or "friday") for e in eventos if e.get("tipo") in RECUSAS]
    out, ult, ep = [], None, 0
    for a in sorted(achados, key=lambda x: x["t"]):
        perto = lambda x: a["t"] - 1.0 <= x <= a["t_fim"] + 3.0
        recusa = next((tipo for x, tipo, palavra in recusas if palavra == a["palavra"] and perto(x)), None)
        if any(map(perto, ativou)) or (a["nota"] >= limiar and recusa is None):
            continue
        if ult is None or a["t"] - ult > EPISODIO_S:
            ep += 1
        ult = a["t"]
        out.append({**a, "recusa": recusa, "episodio": ep, "estado": "escutando" if escutando(a["t"], falas) else "mic_fechado_ou_sem_fala"})
    return out


def nome_livre(base, usados):
    """Nome de clipe único: duas ocorrências no mesmo segundo não dividem o arquivo (07/12: a 2ª apagava a 1ª)."""
    nome, n = f"{base}.wav", 2
    while nome in usados:
        nome, n = f"{base}_{n}.wav", n + 1
    usados.add(nome)
    return nome
