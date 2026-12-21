"""Busca chamadas perdidas no áudio de ambiente perto das ativações (06/12/2026). Roda NA VM, em contêineres.

  scan_missed.py transcribe <gravacoes> <saida> [--since AAAAMMDD]   (imagem friday-asr; Whisper medium;
                                                                   sem --since: todo o ambiente que há na VM)
  scan_missed.py score      <gravacoes> <saida> <modelos>            (imagem wakeword-trainer)
  scan_missed.py report     <gravacoes> <saida> <sat_id>             (qualquer das duas)

Retomável: cada janela transcrita é uma linha de <saida>/transcricoes.ndjson e não é refeita. O áudio é montado em
memória, nunca copiado. A saída tem texto de conversas da casa: fica fora do backup (/srv/nobackup)."""
import datetime, glob, json, os, sys, wave

import numpy as np

import scan_missed_lib as lib

NOMES = ("friday", "sexta_feira")


def linhas(caminho):
    out = []
    with open(caminho, encoding="utf-8", errors="ignore") as f:
        for l in f:
            try:
                out.append(json.loads(l))
            except ValueError:
                pass
    return out


def blocos_de(grav):
    out = []
    for p in glob.glob(os.path.join(grav, "ambiente", "ambiente_*.wav")):
        try:
            with wave.open(p) as w:
                out.append((p, w.getnframes()))
        except (wave.Error, EOFError):
            print("bloco ilegível:", os.path.basename(p), flush=True)
    return lib.blocos_com_tempo(out)


def montar(janela, blocos):
    """Áudio int16 da janela e o mapa posição → hora."""
    partes, mapa, pos = [], [], 0.0
    for bl, i, f in lib.recortes(janela, blocos):
        with wave.open(bl["nome"]) as w:
            w.setpos(min(i, w.getnframes()))
            a = np.frombuffer(w.readframes(f - i), dtype=np.int16)
        if not len(a):
            continue
        escala = (bl["fim"] - bl["ini"]) / bl["dur"]
        d = len(a) / lib.TAXA
        t = bl["ini"] + i / lib.TAXA * escala
        mapa.append((pos, pos + d, t, t + d * escala))
        partes.append(a)
        pos += d
    return (np.concatenate(partes) if partes else np.zeros(0, np.int16)), mapa


def janelas_de(grav, since):
    ev = linhas(os.path.join(grav, "eventos_palavra.ndjson"))
    corte = f"{since[:4]}-{since[4:6]}-{since[6:]}" if since else ""
    return lib.janelas([lib.ts(e["ts"]) for e in ev if e.get("tipo") in lib.ANCORAS and e.get("ts", "") >= corte])


def transcribe(grav, saida, since):
    from faster_whisper import WhisperModel
    os.makedirs(saida, exist_ok=True)
    arq = os.path.join(saida, "transcricoes.ndjson")
    feitas = {tuple(x["janela"]) for x in linhas(arq)} if os.path.exists(arq) else set()
    atual = os.path.join(saida, "em_andamento.json")
    if os.path.exists(atual):  # o processo morreu nessa janela (memória): registra e não tenta de novo
        j = json.load(open(atual))
        if tuple(j) not in feitas:
            with open(arq, "a", encoding="utf-8") as out:
                out.write(json.dumps({"janela": j, "audio_s": 0, "falhas": -1, "palavras": []}) + "\n")
            feitas.add(tuple(j))
            print("janela pulada:", j, flush=True)
        os.remove(atual)
    blocos = blocos_de(grav)
    print(f"{len(blocos)} blocos, {sum(b['curto'] for b in blocos)} curtos", flush=True)
    todas = janelas_de(grav, since)
    model = WhisperModel("medium", device="cpu", compute_type="int8", cpu_threads=2, download_root="/models")
    with open(arq, "a", encoding="utf-8") as out:
        for n, j in enumerate(todas, 1):
            if tuple(j) in feitas:
                continue
            with open(atual, "w") as f:
                json.dump(j, f)
            audio, _ = montar(j, blocos)
            palavras, falhas = [], 0
            for ini, fim, de, ate in lib.pedacos(len(audio) / lib.TAXA) if len(audio) else []:
                a = audio[int(ini * lib.TAXA):int(fim * lib.TAXA)].astype(np.float32) / 32768
                try:
                    segs, _info = model.transcribe(a, language="pt", word_timestamps=True, vad_filter=True,
                                                   beam_size=5)
                    for s in segs:
                        for w in s.words or []:
                            if de <= w.start + ini < ate:
                                palavras.append({"w": w.word, "i": round(w.start + ini, 2),
                                                 "f": round(w.end + ini, 2), "p": round(w.probability, 2)})
                except IndexError:  # bug do alinhamento do faster-whisper 1.2.1
                    falhas += 1
            out.write(json.dumps({"janela": j, "audio_s": round(len(audio) / lib.TAXA, 1), "falhas": falhas,
                                  "palavras": palavras}, ensure_ascii=False) + "\n")
            out.flush()
            os.remove(atual)
            print(f"{n}/{len(todas)} {len(audio) / lib.TAXA:.0f}s", flush=True)


def score(grav, saida, modelos):
    from openwakeword.model import Model
    model = Model(wakeword_models=[os.path.join(modelos, f"{n}.onnx") for n in NOMES], inference_framework="onnx")
    blocos, passo, achados = blocos_de(grav), 1280, []
    for x in linhas(os.path.join(saida, "transcricoes.ndjson")):
        ocs = lib.ocorrencias(x["palavras"])
        if not ocs:
            continue
        audio, mapa = montar(x["janela"], blocos)
        a = np.concatenate([audio, np.zeros(passo * 12, np.int16)])
        model.reset()
        for _ in range(6):
            model.predict(np.zeros(passo, np.int16))
        quadros = []
        for i in range(0, len(a) - passo + 1, passo):
            p = model.predict(a[i:i + passo])
            quadros.append({n: float(p[n]) for n in NOMES})
        seg = passo / lib.TAXA
        for o in ocs:
            trecho = quadros[max(0, int((o["i"] - 0.3) / seg)):int((o["f"] + 1.5) / seg) + 1]
            nota = max((q[o["palavra"]] for q in trecho), default=0.0)
            ctx = "".join(w["w"] for w in x["palavras"] if o["i"] - 4 <= w["i"] <= o["f"] + 4).strip()
            achados.append({"palavra": o["palavra"], "t": lib.tempo_de(mapa, o["i"]), "t_fim": lib.tempo_de(mapa, o["f"]),
                            "p": o["p"], "nota": round(nota, 3), "texto": ctx, "janela": x["janela"],
                            "audio_i": o["i"], "audio_f": o["f"]})
    json.dump(achados, open(os.path.join(saida, "achados.json"), "w"), ensure_ascii=False)
    print(len(achados), "ocorrências pontuadas", flush=True)


def report(grav, saida, sat):
    ev = linhas(os.path.join(grav, "eventos_palavra.ndjson"))
    falas = [(lib.ts(f["ts"]), f.get("duracao_s", 0)) for f in linhas(os.path.join(grav, "falas_palavra.ndjson")) if "ts" in f]
    achados = json.load(open(os.path.join(saida, "achados.json")))
    cands = lib.candidatas(achados, ev, falas)
    blocos = blocos_de(grav)
    pasta = os.path.join(saida, "clipes")
    os.makedirs(pasta, exist_ok=True)
    cache, nomes = (None, None), set()
    for c in cands:
        if cache[0] != tuple(c["janela"]):
            cache = (tuple(c["janela"]), montar(c["janela"], blocos)[0])
        a = cache[1][max(0, int((c["audio_i"] - 2) * lib.TAXA)):int((c["audio_f"] + 2) * lib.TAXA)]
        hora = datetime.datetime.fromtimestamp(c["t"])
        c["hora"] = hora.isoformat(timespec="seconds")
        base = f"{sat}__{c['palavra']}_{hora:%Y%m%d_%H%M%S}_ep{c['episodio']:03d}"
        c["clipe"] = lib.nome_livre(base, nomes)
        with wave.open(os.path.join(pasta, c["clipe"]), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(lib.TAXA)
            w.writeframes(a.tobytes())
    json.dump(cands, open(os.path.join(saida, "candidatas.json"), "w"), ensure_ascii=False, indent=1)
    resumo = {"ocorrencias": len(achados), "candidatas": len(cands), "episodios": len({c["episodio"] for c in cands})}
    for n in NOMES:
        resumo[n] = {"ditas": sum(a["palavra"] == n for a in achados), "candidatas": sum(c["palavra"] == n for c in cands),
                     "recusas": {r: sum(c["palavra"] == n and c["recusa"] == r for c in cands) for r in lib.RECUSAS},
                     "escutando_p>=0.4": sum(c["palavra"] == n and c["estado"] == "escutando" and c["p"] >= 0.4 for c in cands)}
    json.dump(resumo, open(os.path.join(saida, "resumo.json"), "w"), indent=1)
    print(json.dumps(resumo), flush=True)


if __name__ == "__main__":
    cmd, grav, saida = sys.argv[1:4]
    resto = sys.argv[4:]
    if cmd == "transcribe":
        transcribe(grav, saida, resto[1] if resto[:1] == ["--since"] else None)
    elif cmd == "score":
        score(grav, saida, resto[0])
    elif cmd == "report":
        report(grav, saida, resto[0])
    else:
        sys.exit("comando desconhecido")
