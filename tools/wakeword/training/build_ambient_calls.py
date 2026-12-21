"""Cria raw/<data>_ambient_calls (treino/ + manifesto.json) das candidatas rotuladas pelo dono. Roda NA VM em
wakeword-trainer:1:  build_ambient_calls.py <gravacoes> <saida_do_scan> <rotulos.json> <destino>
Escreve <destino>/<palavra>/. Só o recorte da palavra sai daqui: nenhum texto nem áudio de contexto."""
import datetime, json, os, sys, wave

import numpy as np

import ambient_calls_lib as lib
import scan_missed as sm
import scan_missed_lib as base


def rms(a):
    return float(np.sqrt(np.mean(a.astype(np.float64) ** 2))) if len(a) else 0.0


def main(grav, scan, rotulos, destino):
    blocos = sm.blocos_de(grav)
    todos = json.load(open(rotulos))
    candidatas = json.load(open(os.path.join(scan, "candidatas.json")))
    vistos = {(x["t"], x["audio_i"]) for x in todos}
    gemeas = {x["clipe"] for x in todos}  # 2ª ocorrência que dividia o arquivo de um clipe ouvido: fica fora
    todos += [dict(x, rotulo="citacao") for x in candidatas
              if x["clipe"] in gemeas and (x["t"], x["audio_i"]) not in vistos]
    for x in todos:
        h = datetime.datetime.fromtimestamp(x["t"]).isoformat(timespec="seconds")
        x.update(hora_iso=h, dia=h[:10].replace("-", ""), pessoa=x.get("pessoa", "dono"))
    for palavra in ("friday", "sexta_feira"):
        itens = sorted((x for x in todos if x["palavra"] == palavra), key=lambda x: x["t"])
        lado = lib.lados([x for x in itens if lib.rotulo(x) == "chamada"])
        pasta = os.path.join(destino, palavra)
        os.makedirs(os.path.join(pasta, "treino"), exist_ok=True)
        manifesto, suspeitos = [], []
        for x, nome in zip(itens, lib.nomes(itens)):
            audio, _ = sm.montar(x["janela"], blocos)
            b0 = max(0.0, x["audio_i"] - lib.CORTE_PRE_S)
            b1 = x["audio_f"] + lib.CORTE_POS_S
            corte = audio[int(b0 * base.TAXA):int(b1 * base.TAXA)]
            ok = lib.rotulo(x) == "chamada"
            item = {"nome": nome, "dia": x["dia"], "hora": x["hora_iso"][11:19], "episodio": f"{x['episodio']:03d}",
                    "pessoa": x["pessoa"], "n_pagina": x.get("n"), "dur": round(len(corte) / base.TAXA, 2),
                    "status": "ok" if ok else "excluida", "lado": lado[(x["dia"], x["episodio"])] if ok else None,
                    "desfecho": "perdida" if ok else "fora", "nota_base": x["nota"],
                    "captura": "corrigida" if x["hora_iso"] >= lib.CAPTURA_CORRIGIDA else "antes_do_pr73"}
            if not ok:
                item["nota"] = lib.NOTAS[lib.rotulo(x)]
            else:
                with wave.open(os.path.join(pasta, "treino", nome + ".wav"), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(base.TAXA)
                    w.writeframes(corte.tobytes())
                n = int(0.02 * base.TAXA)
                pico = max((rms(corte[i:i + n]) for i in range(0, len(corte) - n, n)), default=0.0)
                for ponta, trecho in (("inicio", corte[:n * 3]), ("fim", corte[-n * 3:])):
                    if rms(trecho) > pico * 0.5:  # a menos de 6 dB do pico: a palavra pode continuar fora do recorte
                        suspeitos.append((x.get("n"), nome, ponta))
            manifesto.append(item)
        json.dump({"_leia": "Chamadas achadas no ambiente por scan_missed e ouvidas pelo dono. "
                            "Só status ok entra; excluida nem treino nem prova (protege_chamadas usa a hora de todas).",
                   "itens": manifesto}, open(os.path.join(pasta, "manifesto.json"), "w"), ensure_ascii=False, indent=1)
        bons = [i for i in manifesto if i["status"] == "ok"]
        conta = {}
        for i in bons:
            k = f"{i['lado']}/{i['pessoa']}/{i['captura']}"
            conta[k] = conta.get(k, 0) + 1
        por_ep = {}
        for i in bons:
            if i["lado"] == "train":
                por_ep[(i["dia"], i["episodio"])] = por_ep.get((i["dia"], i["episodio"]), 0) + 1
        d = sorted(i["dur"] for i in bons)
        print(palavra, "ok", len(bons), "fora", len(manifesto) - len(bons), json.dumps(conta, sort_keys=True))
        print("  dur", d[:1], d[-1:], "maior episódio no treino", max(por_ep.values(), default=0))
        print("  pontas suspeitas", suspeitos)


if __name__ == "__main__":
    main(*sys.argv[1:5])
