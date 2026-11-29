"""Context audio next to an activation clip: `contexto_<clip>.wav`, the ~30 s that came before (and around) it.

A Friday-word activation gets one at detection (friday_satelite.py, uncapped). Every other kept clip gets one when it
is saved, under the same `gravar_ativacoes` switch:
- extra-word activations: always (they are activations; uncapped, no floor);
- rejected / shadow clips ("non-activated"): a rolling cap, the oldest non-activated context files are deleted to make
  room, and nothing is written while the filesystem has less than MIN_LIVRE free;
- near-misses ("quase") never: the activations card does not show them and they are the most frequent clip.
Activated contexts and the clips themselves are never deleted here."""
import os
import shutil

PREFIXO = "contexto_"
TAMANHO_ESTIMADO = 960044  # one 30 s clip
CAP_BYTES = 2 * 1024 ** 3  # rolling cap of the non-activated context files
MIN_LIVRE = 3 * 1024 ** 3  # no non-activated context while the filesystem has less free than this


def nome_contexto(nome: str) -> str:
    """Path of the context file of a clip path."""
    return os.path.join(os.path.dirname(nome), PREFIXO + os.path.basename(nome))


def _friday(base: str) -> bool:
    """A plain Friday activation clip is named `AAAAMMDD_HHMMSS.wav` (no word prefix)."""
    return base[:1].isdigit()


def _nao_ativada(base: str) -> bool:
    return base.startswith(("sombra_", "barrada_", "sem_voz_")) or "_paciencia_" in base or "_sem_voz_" in base



def _stamp(nome: str) -> str:
    return nome[-19:]  # AAAAMMDD_HHMMSS.wav


def _contextos_nao_ativados(pasta: str):
    """[(stamp, name, size)] of the non-activated context files, oldest first; None when the folder is unreadable."""
    out = []
    try:
        with os.scandir(pasta) as it:
            for e in it:
                if e.name.startswith(PREFIXO) and _nao_ativada(e.name[len(PREFIXO):]):
                    try:
                        out.append((_stamp(e.name), e.name, e.stat().st_size))
                    except OSError:
                        pass
    except OSError:
        return None
    return sorted(out)


def pode_gravar(nome: str, cap_bytes: int = CAP_BYTES, minimo_livre: int = MIN_LIVRE, livre=None) -> bool:
    """True when `nome` should get a context file now. For a non-activated clip this may delete the oldest
    non-activated context files to stay under the cap."""
    base = os.path.basename(nome)
    if base.startswith(PREFIXO) or "quase_" in base or _friday(base):
        return False
    if os.path.exists(nome_contexto(nome)):
        return False
    if not _nao_ativada(base):  # extra-word activation
        return True
    pasta = os.path.dirname(nome)
    try:
        sobra = (livre or (lambda p: shutil.disk_usage(p).free))(pasta)
    except OSError:
        return False
    if sobra < minimo_livre:
        return False
    arquivos = _contextos_nao_ativados(pasta)
    if arquivos is None:
        return False
    usado = sum(z for _, _, z in arquivos)
    for _, n, z in arquivos:
        if usado + TAMANHO_ESTIMADO <= cap_bytes:
            break
        try:
            os.remove(os.path.join(pasta, n))
            usado -= z
        except OSError:
            return False
    return usado + TAMANHO_ESTIMADO <= cap_bytes
