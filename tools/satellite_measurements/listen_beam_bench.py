"""Bench check: does the fixed listening beam change channel 1? (TV-proof listening, plan Task 1.)

Runs on the Pi with the satellite program STOPPED. It alternates two routings and records what channel 1 hears
(the `xvf_dois` capture, odd samples) and which azimuth the board auto-selects for channel 1:

- A, today's routing: fixed beams off, channel 1 auto-select (`OP_R 7 3`), channel 0 processed (`OP_L 8 0`).
- B, the listening routing: fixed beam aimed at theta, fixed beams on, channel 1 still auto-select, channel 0 fed by the
  fixed beam (`OP_L 6 0`).

If channel 1 is the same in both, the wake scores on channel 1 are the same by construction. The pass rule is in
`comparar`. The module always restores today's routing on exit.

    sudo systemctl stop friday-satelite
    cd /home/jose/ha-friday/satellite/program && python3 ../../tools/satellite_measurements/listen_beam_bench.py --theta 178
    sudo systemctl start friday-satelite
"""
import argparse
import array
import json
import math
import os
import subprocess
import sys
import threading
import time

PERCENTIS = (("rms_db_p20", 0.20), ("rms_db_p50", 0.50), ("rms_db_p80", 0.80))
TOLERANCIA_DB = 1.0
SOBREPOSICAO_MIN = 0.80
SETORES = 12  # 30-degree sectors for the selected azimuth
BLOCO_S = 0.5
PAUSA_S = 2.0  # espera depois de cada troca de roteamento, para o transitório não entrar no bloco


def estados(theta_deg: float) -> tuple[dict, dict]:
    """The two routings. Each `escritas` item is (register, values), written in this order."""
    rad = math.radians(theta_deg % 360)
    a = {"nome": "A", "escritas": [
        ("AEC_FIXEDBEAMSONOFF", [0]),
        ("AUDIO_MGR_OP_R", [7, 3]),
        ("AUDIO_MGR_OP_L", [8, 0]),
    ]}
    b = {"nome": "B", "escritas": [
        ("AEC_FIXEDBEAMSAZIMUTH_VALUES", [rad, rad]),
        ("AEC_FIXEDBEAMSONOFF", [1]),
        ("AUDIO_MGR_OP_R", [7, 3]),
        ("AUDIO_MGR_OP_L", [6, 0]),
    ]}
    return a, b


def _percentil(valores: list, p: float) -> float:
    ordenados = sorted(valores)
    return ordenados[max(0, math.ceil(p * len(ordenados)) - 1)]


def resumir(rms_db: list, az_rad: list) -> dict:
    """Per-state summary: RMS percentiles of channel 1 (dB) and the 12-sector histogram of its selected azimuth.
    Non-finite azimuths (NaN when no beam has speech) are not counted."""
    if not rms_db:
        raise ValueError("sem blocos de RMS neste estado: o arecord não gravou nada (ver o log do Pi)")
    hist = [0] * SETORES
    for rad in az_rad:
        if not math.isfinite(rad):
            continue
        graus = math.degrees(rad) % 360
        hist[min(SETORES - 1, int(graus // (360 / SETORES)))] += 1
    out = {nome: round(_percentil(rms_db, p), 2) for nome, p in PERCENTIS}
    out["az_selecionado_hist"] = hist
    return out


def comparar(a: dict, b: dict) -> dict:
    """Pass when every channel-1 RMS percentile differs by at most 1.0 dB and the selected-azimuth histograms overlap
    by at least 80% (sum of the minimums over the sum of A)."""
    for nome, _ in PERCENTIS:
        diff = abs(a[nome] - b[nome])
        if diff > TOLERANCIA_DB:
            return {"canal1_igual": False, "motivo": f"{nome} difere {diff:.2f} dB (limite {TOLERANCIA_DB} dB)"}
    soma_a = sum(a["az_selecionado_hist"])
    if soma_a == 0:
        return {"canal1_igual": False, "motivo": "sem amostras de azimute no estado A"}
    comum = sum(min(x, y) for x, y in zip(a["az_selecionado_hist"], b["az_selecionado_hist"]))
    sobreposicao = comum / soma_a
    if sobreposicao < SOBREPOSICAO_MIN:
        return {"canal1_igual": False,
                "motivo": f"setor do azimute selecionado sobrepõe {sobreposicao:.0%} (mínimo {SOBREPOSICAO_MIN:.0%})"}
    return {"canal1_igual": True, "motivo": f"RMS dentro de {TOLERANCIA_DB} dB e setores sobrepõem {sobreposicao:.0%}"}


def _escrever(link, estado: dict) -> None:
    for registro, valores in estado["escritas"]:
        if not link.write(registro, valores):
            raise RuntimeError(f"escrita recusada: {registro} no estado {estado['nome']}")


def _canal1_rms_db(dados: bytes) -> list:
    """RMS in dB of channel 1 (odd samples of the interleaved stereo int16), one value per 0.5 s block."""
    amostras = array.array("h")
    amostras.frombytes(dados[: len(dados) - len(dados) % 4])
    canal1 = amostras[1::2]
    bloco = int(16000 * BLOCO_S)
    out = []
    for i in range(0, len(canal1) - bloco + 1, bloco):
        pedaco = canal1[i:i + bloco]
        quad = sum(v * v for v in pedaco) / len(pedaco)
        out.append(20 * math.log10(math.sqrt(quad) / 32768 + 1e-12))
    return out


def _gravar_bloco(link, segundos: float) -> tuple[list, list]:
    """Records `segundos` of the xvf_dois capture while polling the channel-1 selected azimuth at 4 Hz."""
    arec = subprocess.Popen(["arecord", "-q", "-D", "xvf_dois", "-f", "S16_LE", "-r", "16000", "-c", "2",
                             "-t", "raw", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf = bytearray()

    def ler():
        while True:
            pedaco = arec.stdout.read(4096)
            if not pedaco:
                return
            buf.extend(pedaco)

    leitor = threading.Thread(target=ler, daemon=True)
    leitor.start()
    az = []
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        sel = link.read("AUDIO_MGR_SELECTED_AZIMUTHS")
        if sel and len(sel) >= 2 and sel[1] is not None and math.isfinite(float(sel[1])):
            az.append(float(sel[1]))
        time.sleep(0.25)
    arec.terminate()
    leitor.join(timeout=5)
    return _canal1_rms_db(bytes(buf)), az


def _salvar_bruto(saida: str, theta: float, rms: dict, az: dict) -> None:
    """The raw per-block data, written after every block: a late failure keeps what was already measured."""
    os.makedirs(saida, exist_ok=True)
    bruto = {"theta_deg": theta, **{nome: {"rms_db": rms[nome], "az_rad": az[nome]} for nome in rms}}
    with open(os.path.join(saida, "dados_brutos.json"), "w") as f:
        json.dump(bruto, f)


def medir(link, rotear, theta: float, ciclos: int, segundos: float, saida: str, pausa_s: float = PAUSA_S,
          gravar=_gravar_bloco) -> dict:
    """Runs the A/B blocks. A is written here; B goes through `rotear` (the satellite's own `rotear_ocioso`, which
    confirms the routing on the board). Restores today's routing at the end, even on failure."""
    a, _ = estados(theta)
    rms = {"A": [], "B": []}
    az = {"A": [], "B": []}
    try:
        for _ in range(ciclos):
            for estado in ("A", "B"):
                if estado == "A":
                    _escrever(link, a)
                elif not rotear(link, theta):
                    raise RuntimeError("roteamento B recusado pela placa: o feixe de escuta não foi confirmado")
                time.sleep(pausa_s)
                r, s = gravar(link, segundos)
                rms[estado].extend(r)
                az[estado].extend(s)
                _salvar_bruto(saida, theta, rms, az)
                if not r:  # arecord morto: para no bloco, não no fim do ciclo de 6 minutos
                    raise ValueError(f"bloco {estado} sem RMS: o arecord não gravou nada (ver o log do Pi)")
    finally:
        rotear(link, None)  # always back to today's routing
    return {"A": resumir(rms["A"], az["A"]), "B": resumir(rms["B"], az["B"])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--theta", type=float, default=178.0, help="listening beam azimuth in degrees")
    ap.add_argument("--ciclos", type=int, default=6)
    ap.add_argument("--segundos", type=float, default=30.0)
    ap.add_argument("--pausa", type=float, default=PAUSA_S, help="settle delay after each routing switch (s)")
    ap.add_argument("--saida", required=True, help="folder for resultado.json and dados_brutos.json")
    args = ap.parse_args(argv)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "satellite", "program"))
    import xvf_link  # noqa: E402  (the satellite's own board link: one lock, never raises)

    link = xvf_link.XvfLink()
    rotear = lambda lk, theta: xvf_link.rotear_ocioso(lk, theta)  # noqa: E731  (B = o feixe de escuta, confirmado)
    resumos = medir(link, rotear, args.theta, args.ciclos, args.segundos, args.saida, args.pausa)
    veredito = comparar(resumos["A"], resumos["B"])
    resultado = {"theta_deg": args.theta, **resumos, **veredito}
    os.makedirs(args.saida, exist_ok=True)
    with open(os.path.join(args.saida, "resultado.json"), "w") as f:
        json.dump(resultado, f, indent=2)
    print(json.dumps(resultado, ensure_ascii=False))
    return 0 if veredito["canal1_igual"] else 1


if __name__ == "__main__":
    sys.exit(main())
