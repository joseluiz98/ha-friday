"""Reaproveita transcrições entre coletas (08/12/2026): o Whisper é a parte de horas e não depende da palavra.
Roda NA VM (harvest.sh o manda por stdin). Cache por satélite, para todas as palavras: <cache>/<sat>.ndjson, uma linha
{"path","size","modelo","palavras"}; a identidade é o caminho na Pi + tamanho + modelo do Whisper.
Uso: asr_cache.py separar <work> <cache> <modelo>   põe em <work>/novos (hardlinks) o que falta transcrever
     asr_cache.py juntar  <work> <cache> <modelo>   escreve <work>/transcricoes.ndjson e guarda as novas no cache
O cache tem texto de conversa da casa: fica fora de backup (/srv/nobackup), modo 600."""
import json, os, sys


def _linhas(p):
    if not os.path.exists(p):
        return []
    out = []
    with open(p) as f:
        for l in f:
            try:
                out.append(json.loads(l))
            except ValueError:  # linha pela metade de uma rodada que caiu
                pass
    return out


def _fontes(work):
    """nome -> (sat, path na Pi, tamanho) de cada WAV presente na coleta."""
    out = {}
    for s in _linhas(f"{work}/sources.ndjson"):
        p = f"{work}/wav/{s['name']}"
        if os.path.exists(p):
            out[s["name"]] = (s["sat"], s["path"], os.path.getsize(p))
    return out


def _cache(pasta, sats, modelo):
    return {(sat, c["path"], c["size"]): c["palavras"] for sat in sats
            for c in _linhas(f"{pasta}/{sat}.ndjson") if c["modelo"] == modelo}


def separar(work, pasta, modelo):
    fontes = _fontes(work)
    tem = _cache(pasta, {f[0] for f in fontes.values()}, modelo)
    os.makedirs(f"{work}/novos", exist_ok=True)
    novos = [n for n, f in fontes.items() if f not in tem]
    for n in novos:
        os.link(f"{work}/wav/{n}", f"{work}/novos/{n}")
    print(f"   transcrições reaproveitadas: {len(fontes) - len(novos)}; a transcrever: {len(novos)}")


def juntar(work, pasta, modelo):
    fontes = _fontes(work)
    sats = {f[0] for f in fontes.values()}
    tem = _cache(pasta, sats, modelo)
    novas = {t["arq"]: t["palavras"] for t in _linhas(f"{work}/transcricoes_novas.ndjson")}
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    for sat in sats:
        with open(os.open(f"{pasta}/{sat}.ndjson", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a") as f:
            for n, k in fontes.items():
                if k[0] == sat and n in novas and k not in tem:
                    f.write(json.dumps({"path": k[1], "size": k[2], "modelo": modelo, "palavras": novas[n]},
                                       ensure_ascii=False) + "\n")
    with open(f"{work}/transcricoes.ndjson", "w") as f:
        for n, k in sorted(fontes.items()):
            palavras = novas.get(n, tem.get(k))
            if palavras is not None:
                f.write(json.dumps({"arq": n, "palavras": palavras}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"separar": separar, "juntar": juntar}[sys.argv[1]](*sys.argv[2:5])
