"""Primeiro boot do satélite: só a identidade (spec 2026-11-05 §6.2). Roda uma vez, como root, antes do programa e do
agente (`friday-firstboot.service`). Idempotente: nunca troca id, config, chave de envio nem estado de pareamento
que já existam. Sem rede, sem cérebro, nada pesado."""
import json, os, re, secrets, shutil, subprocess, sys, time

import configuracao

ETC = "etc/friday-satelite"
SSH = "home/jose/.ssh"
DONE = ".firstboot-done"


def serial_id(cpuinfo_text: str) -> str:
    """`sat-` + últimos 6 hex (minúsculos) do Serial da Pi; sem serial (ou só zeros) -> aleatório."""
    m = re.search(r"^Serial\s*:\s*([0-9a-fA-F]+)\s*$", cpuinfo_text or "", re.M)
    if m and int(m.group(1), 16) != 0:
        return "sat-" + m.group(1)[-6:].lower().rjust(6, "0")
    return "sat-" + secrets.token_hex(3)


def mic_from_ring(kind: str) -> str:
    return "xvf3800" if kind == "xvf3800" else "jabra-speak-410"


def gerar_chave(caminho: str, comentario: str):
    """ed25519 sem senha (ssh-keygen)."""
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comentario, "-f", caminho],
                   check=True, stdout=subprocess.DEVNULL)


def _escrever(caminho, texto, modo=0o644):
    with open(caminho, "w") as f:
        f.write(texto)
    os.chmod(caminho, modo)


def _dono_jose(root, caminhos):
    """Em produção (root == "/") o programa roda como `jose` e grava em /etc/friday-satelite."""
    if root != "/":
        return
    try:
        import pwd
        u = pwd.getpwnam("jose")
    except (ImportError, KeyError):
        return
    for c in caminhos:
        for pasta, dirs, arqs in os.walk(c) if os.path.isdir(c) else [(os.path.dirname(c), [], [os.path.basename(c)])]:
            for n in [""] + dirs + arqs:
                try:
                    os.chown(os.path.join(pasta, n) if n else pasta, u.pw_uid, u.pw_gid)
                except OSError:
                    pass


def _mac_de(root: str, placa: str) -> str | None:
    """MAC da placa (minúsculo), ou None se ela não existe ainda ou o endereço é só zeros."""
    try:
        with open(os.path.join(root, "sys/class/net", placa, "address")) as f:
            mac = f.read().strip().lower()
    except OSError:
        return None
    return mac if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) and mac.replace(":", "").strip("0") else None


def fixar_id_musica(root: str, espera_s: float = 15, dormir=time.sleep) -> str | None:
    """21/12 (spec 2026-12-21-satellite-music-identity): grava `id = <MAC>` no `sendspin-cli.conf`, antes de o player
    subir. Sem `id` o player usa o MAC da placa ativa a cada conexão, e o Music Assistant cria outro player quando ela
    muda. A placa de cabo existe em toda Pi 3, mesmo sem cabo: espera até `espera_s` por ela e só então cai no Wi-Fi.
    Devolve o MAC gravado, ou None (sem player instalado, `id` já existente, ou nenhuma placa)."""
    conf = os.path.join(root, "etc/sendspin-cli.conf")
    try:
        with open(conf, encoding="utf-8") as f:
            texto = f.read()
    except OSError:
        return None
    if re.search(r"(?m)^\s*id\s*=", texto):
        return None
    mac, esperado = _mac_de(root, "eth0"), 0.0
    while mac is None and esperado < espera_s:
        dormir(0.5)
        esperado += 0.5
        mac = _mac_de(root, "eth0")
    mac = mac or _mac_de(root, "wlan0")
    if mac is None:
        print("firstboot: sem placa de rede com MAC; o id da música não foi gravado", flush=True)
        return None
    try:
        _escrever(conf, texto + ("" if texto.endswith("\n") or not texto else "\n") + f"id = {mac}\n")
    except OSError as err:
        print(f"firstboot: id da música não gravado ({err})", flush=True)
        return None
    return mac


def run(root: str, cpuinfo_text: str, mic: str, keygen=None, dormir=time.sleep) -> dict:
    etc = os.path.join(root, ETC)
    ssh = os.path.join(root, SSH)
    os.makedirs(etc, exist_ok=True)
    id_path = os.path.join(etc, "id")
    created = []

    if os.path.exists(os.path.join(etc, DONE)):
        with open(id_path) as f:
            return {"id": f.read().strip(), "created": []}

    if not os.path.exists(id_path):
        _escrever(id_path, serial_id(cpuinfo_text) + "\n")
        created.append("id")
    with open(id_path) as f:
        sid = f.read().strip()

    cfg_path = os.path.join(etc, "config.json")
    if not os.path.exists(cfg_path):
        cfg = dict(configuracao.PADROES)
        cfg["senha_porta_local"] = secrets.token_urlsafe(24)
        cfg["comodo"] = None
        configuracao.gravar(cfg_path, cfg)  # 600
        created.append("config.json")

    if not os.path.exists(os.path.join(etc, "ha_token")) and not os.path.exists(os.path.join(etc, "pairable")):
        _escrever(os.path.join(etc, "pairable"), "")
        created.append("pairable")

    if not os.path.exists(os.path.join(etc, "mic")):
        _escrever(os.path.join(etc, "mic"), mic + "\n")
        created.append("mic")

    chave = os.path.join(ssh, "id_satsync")
    if not os.path.exists(chave):
        os.makedirs(ssh, exist_ok=True)
        os.chmod(ssh, 0o700)
        (keygen or gerar_chave)(chave, sid + "-satsync")
        created.append("id_satsync")

    if fixar_id_musica(root, dormir=dormir):
        created.append("music_id")

    _escrever(os.path.join(etc, DONE), "")
    _dono_jose(root, [etc, os.path.join(root, "home/jose/.ssh")])
    return {"id": sid, "created": created}


def main():
    with open("/proc/cpuinfo") as f:
        cpuinfo = f.read()
    import ring
    r = run("/", cpuinfo, mic_from_ring(ring.detect_ring()))
    print(json.dumps(r), flush=True)


if __name__ == "__main__":
    main()
