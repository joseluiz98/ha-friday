"""Decisão do verificador pessoal da palavra (spec 2026-10-15 D11, D14, D17): dobras por sessão, simulação do
detector quadro a quadro (igual à captura) e o portão de aprovação. Lógica pura, sem numpy: roda no HA e na Pi
(test_verificador.py). Quem extrai as características e treina é o treino_verificador.py, só na Pi."""
from detectores import DetectorPalavra

# Task 11b (dono, 14–15/12): o aprendizado de voz escolhia o limiar do verificador mais alto e a palavra em 0,5–0,7
# julgando só gravações de cadastro (sala quieta); o MK2 ficou difícil de acordar. Agora a entrada do verificador é fixa
# e o limiar da palavra sai do ambiente da própria sala (taxas medidas na VM, `escolher_limiar`).
ENTRADA_VERIFICADOR = 0.2
LIMIARES_PALAVRA = (0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.7)
TETO_DISPAROS_H = 0.03        # disparos por hora sem a palavra no ambiente da sala (dono, 15/12)
MIN_HORAS_AMBIENTE = 34       # com 33,3 h um único disparo já é 0,03/h: abaixo disso a taxa não diz nada
CORTE_POSITIVO = 0.3                 # D11: positivos a partir de 0,3 (a biblioteca usa 0,5)
CORTE_PALAVRA_NA_FALA_LIVRE = 0.5    # "Friday" dito sem querer na fala livre
VIZINHOS = 12                        # ~1 s em volta dele sai dos negativos
JANELA_VOZ = 6                       # igual à captura: maior voz dos últimos 6 pedaços de 80 ms
DOBRAS = 5
# D17 (revisado em 15/10 depois da avaliação prévia e de uma revisão independente): a referência é o detector de hoje
# (só a base, mesma nota e porta de voz) nos MESMOS clipes. O "50/60" do spec era uma contagem ao vivo que o replay
# offline não reproduz (o modelo base sozinho dá 30/60), e o verificador nunca passa do teto que o limiar permite.
REFERENCIA_PALAVRA = 0.5             # limiar da palavra de hoje: toda comparação "não piorar" é contra a produção
MIN_NOVA = 0.8                       # tentativas da pessoa nova aceitas (decisão de produto: 8 de 10)
FALSAS_PASSAM_MAX = 0.2              # das falsas que a base aceita, no máximo esta fração pode sobrar (decisão de produto)
TOLERANCIA_VERDADEIRAS = 3           # ativações verdadeiras que o verificador pode perder em relação à base (produto)
OUVIU_MAL_MAX = 2                    # mais que isto sem nenhum quadro >= 0,3: não dá para chegar a 8 de 10


def dobras(grupos, k=DOBRAS):
    return {g: i % k for i, g in enumerate(sorted(set(grupos)))}


def quadros_positivos(base, corte=CORTE_POSITIVO):
    return [i for i, b in enumerate(base) if b >= corte]


def quadros_fala_livre(base):
    perto = set()
    for i, b in enumerate(base):
        if b >= CORTE_PALAVRA_NA_FALA_LIVRE:
            perto.update(range(i - VIZINHOS, i + VIZINHOS + 1))
    return [i for i in range(len(base)) if i not in perto]


def aceita(base, notas, vad, lv, limiar, limiar_voz):
    """O que a captura faria: nota do verificador quando a base >= lv, porta de voz e DetectorPalavra."""
    d = DetectorPalavra(limiar, limiar_voz)
    for i, b in enumerate(base):
        s = notas[i] if b >= lv else b
        if d.alimentar(s, max(vad[max(0, i - JANELA_VOZ + 1): i + 1])):
            return True
    return False


def avaliar(clipes, treinar, notas_de, limiar_voz, k=DOBRAS, limiares_palavra=LIMIARES_PALAVRA):
    """Validação cruzada por grupo (sessão): cada clipe é avaliado só pelo modelo que não viu o grupo dele.
    clipes: dicts com "cat", "grupo", "base", "vad", "rotulo" e "quadros". treinar(lista) → modelo;
    notas_de(modelo, clipe) → nota do verificador por quadro. Devolve {(lv, limiar): {cat: [aceitos, total]}} e,
    por limiar da palavra, a referência {("base", limiar): {cat: [aceitos, total]}} (só a base, sem treinar).
    A entrada do verificador é sempre ENTRADA_VERIFICADOR; `limiares_palavra` pode trazer o limiar em uso (ex. 0,42)."""
    d = dobras([c["grupo"] for c in clipes], k)
    lps = sorted(set(limiares_palavra) | {REFERENCIA_PALAVRA})
    tabela = {(ENTRADA_VERIFICADOR, lp): {} for lp in lps}
    for lp in lps:
        cats = tabela.setdefault(("base", lp), {})
        for c in clipes:
            par = cats.setdefault(c["cat"], [0, 0])
            par[0] += aceita(c["base"], c["base"], c["vad"], 2.0, lp, limiar_voz)  # lv > 1: nunca usa o verificador
            par[1] += 1
    for f in range(k):
        fora = [c for c in clipes if d[c["grupo"]] == f]
        if not fora:
            continue
        modelo = treinar([c for c in clipes if d[c["grupo"]] != f])
        for c in fora:
            notas = notas_de(modelo, c)
            for (lv, lp), cats in tabela.items():
                if lv == "base":
                    continue
                par = cats.setdefault(c["cat"], [0, 0])
                par[0] += aceita(c["base"], notas, c["vad"], lv, lp, limiar_voz)
                par[1] += 1
    return tabela


def criterios(cats, antes, base=None):
    """(ok, texto) na ordem do D17. `antes`: {id: tentativas aceitas no cadastro anterior}. `base`: as mesmas
    categorias medidas só com o detector de hoje (a referência de "não piorar")."""
    base = base or {}
    r = []
    nova = cats.get("nova")
    if nova:
        r.append((nova[0] >= MIN_NOVA * nova[1], f"tentativas da pessoa nova aceitas: {nova[0]} de {nova[1]}"))
    f, bf = cats.get("falsas"), base.get("falsas")
    if f and bf:
        r.append((f[0] <= FALSAS_PASSAM_MAX * bf[0] + 1e-9,
                  f"disparos falsos que sobraram: {f[0]} de {f[1]} (hoje {bf[0]})"))
    for ident, a in sorted(antes.items()):
        p = cats.get(f"pessoa:{ident}")
        if p and a is not None:
            r.append((p[0] >= a - 1, f"tentativas de {ident} aceitas: {p[0]} (antes {a})"))
    v, bv = cats.get("verdadeiras"), base.get("verdadeiras")
    if v and bv:
        r.append((v[0] >= bv[0] - TOLERANCIA_VERDADEIRAS,
                  f"ativações verdadeiras aceitas: {v[0]} de {v[1]} (hoje {bv[0]})"))
    h, bh = cats.get("historico"), base.get("historico")
    if h and bh:
        r.append((h[0] >= bh[0], f"tentativas antigas do dono aceitas: {h[0]} de {h[1]} (hoje {bh[0]})"))
    fl, bfl = cats.get("fala_livre"), base.get("fala_livre")
    if fl and bfl:
        r.append((fl[0] <= bfl[0], f"disparos na fala livre: {fl[0]} (hoje {bfl[0]})"))
    return r


def escolher(tabela, antes, limiar_palavra):
    """(aprovado, (entrada, limiar), textos, falhou): os critérios do D17 no limiar da palavra já escolhido pela sala
    (`escolher_limiar`). Limiar fora da tabela: reprovado (nunca aprova o que não foi avaliado)."""
    combo = (ENTRADA_VERIFICADOR, limiar_palavra)
    cats = tabela.get(combo)
    if cats is None:
        return False, combo, [], f"o limiar {limiar_palavra} não foi avaliado"
    cs = criterios(cats, antes, tabela.get(("base", REFERENCIA_PALAVRA)))
    return all(ok for ok, _ in cs), combo, [t for _, t in cs], next((t for ok, t in cs if not ok), None)


def _taxa(taxas, lp):
    for k, v in (taxas or {}).items():
        try:
            if abs(float(k) - lp) < 1e-6:
                return float(v)
        except (TypeError, ValueError):
            continue
    return None


def escolher_limiar(taxas, horas, anterior, manual=False):
    """(limiar, motivo). `taxas`: {limiar: disparos/h sem a palavra no ambiente da sala} (a VM mede com o verificador
    novo); `anterior`: o limiar em uso. Manual (posto à mão pelo dono): nunca muda. Sem taxas ou com menos de
    MIN_HORAS_AMBIENTE: fica o em uso. Senão o menor limiar com taxa <= TETO_DISPAROS_H; o em uso entra na disputa,
    então só se sobe acima dele quando ele mesmo passa do teto. Nenhum passa: o mais alto da faixa."""
    if manual and anterior is not None:
        return anterior, "manual"
    atual = REFERENCIA_PALAVRA if anterior is None else anterior
    if not taxas or not horas or horas < MIN_HORAS_AMBIENTE:
        return atual, f"ambiente da sala insuficiente ({round(horas or 0, 1)} h; preciso de {MIN_HORAS_AMBIENTE} h)"
    candidatos = sorted(set(LIMIARES_PALAVRA) | ({anterior} if anterior is not None else set()))
    for lp in candidatos:
        t = _taxa(taxas, lp)
        if t is not None and t <= TETO_DISPAROS_H:
            return lp, None
    return max(LIMIARES_PALAVRA), f"nenhum limiar fica em até {TETO_DISPAROS_H} disparos por hora"


def decidir(tabela, antes, taxas, horas, anterior, manual):
    """O resultado do treino de uma palavra: limiar pela sala, aprovação pelos critérios do D17 nesse limiar."""
    lp, motivo_limiar = escolher_limiar(taxas, horas, anterior, manual)
    ok, (lv, lp), textos, falhou = escolher(tabela, antes, lp)
    cats = tabela.get((lv, lp), {})
    n, f = cats.get("nova"), cats.get("falsas")
    numeros = {"nova": f"{n[0]}/{n[1]}" if n else None, "aceitas": n[0] if n else None,
               "falsas_barradas": f"{f[1] - f[0]}/{f[1]}" if f else None, "textos": textos}
    return {"aprovado": ok, "motivo": falhou, "numeros": numeros, "limiar_verificador": lv, "limiar_palavra": lp,
            "limiar_motivo": motivo_limiar, "taxa": _taxa(taxas, lp) if motivo_limiar is None else None}


def avisos_do_limiar(r, palavra, anterior, manual, envio, avisado_pouco):
    """(avisos, avisado_pouco). Task 11b (dono, 15/12): o processo automático mudou o limiar → um aviso com o antigo,
    o novo e a taxa medida; o envio do verificador novo achou menos de MIN_HORAS_AMBIENTE de som da sala → um aviso só,
    rearmado quando um envio achar horas suficientes. Valor igual, reprovado ou limiar do dono: nada."""
    av = []
    novo = r.get("limiar_palavra")
    if r.get("aprovado") and not manual and anterior is not None and novo is not None and abs(novo - anterior) > 1e-9:
        av.append({"aviso": "wake_threshold_changed", "word": palavra, "old": anterior, "new": novo,
                   "rate": r.get("taxa")})
    if isinstance(envio, dict) and envio.get("ok") and isinstance(envio.get("hours"), (int, float)):
        if envio["hours"] < MIN_HORAS_AMBIENTE:
            if not avisado_pouco:
                av.append({"aviso": "wake_threshold_no_room_audio", "word": palavra, "hours": envio["hours"],
                           "min_hours": MIN_HORAS_AMBIENTE})
            avisado_pouco = True
        else:
            avisado_pouco = False
    return av, avisado_pouco


def finalizar(r, antes, anterior, manual, pedir_taxas, apagar):
    """Do resultado do treino (`treino_verificador.executar`) ao resultado da palavra. `pedir_taxas(modelo_tmp)` →
    {"ok", "hours", "rates"} medidas na VM com o verificador novo (não é chamado quando o limiar é do dono);
    reprovado apaga o modelo temporário."""
    if "tabela" not in r:
        return r
    sala = {"ok": False, "skipped": "manual"} if manual else (pedir_taxas(r["modelo_tmp"]) or {"ok": False})
    ok = bool(sala.get("ok"))
    d = decidir(tabela_de_json(r["tabela"]), antes, sala.get("rates") if ok else None, sala.get("hours") if ok else None,
                anterior, manual)
    out = {k: v for k, v in r.items() if k != "tabela"}
    out.update(d, sala={k: v for k, v in sala.items() if k != "rates"})
    if not d["aprovado"]:
        apagar(out.pop("modelo_tmp"))
    return out


def tabela_para_json(tabela):
    """A tabela do `avaliar` (chaves tupla) atravessa o processo do treino como lista."""
    return [[k[0], k[1], v] for k, v in tabela.items()]


def tabela_de_json(linhas):
    return {(a, b): v for a, b, v in linhas}


def ouviu_mal(bases):
    """Quantas tentativas não têm nenhum quadro >= CORTE_POSITIVO no modelo base."""
    return sum(1 for b in bases if not quadros_positivos(b))


def recortes_tentativas(duracao_s, intervalo=6.0, inicio=1.5, pausa_metade=4.9):
    """Janelas (início, fim) das tentativas numa gravação do teste_tentativas.py: 1º bipe 1,5 s depois do começo,
    um a cada 6 s; na metade, tom grave (~0,9 s) + 4 s de pausa. N = 10 nas gravações curtas, 20 nas longas."""
    n = 10 if duracao_s < 90 else 20
    out = []
    for k in range(n):
        t = inicio + k * intervalo + (pausa_metade if k >= n // 2 else 0)
        out.append((round(t + 0.2, 2), round(min(t + intervalo - 0.2, duracao_s), 2)))
    return out
