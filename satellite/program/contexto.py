"""Context audio next to an activation clip: `contexto_<clip>.wav`, the ~30 s that came before (and around) it.

An activated clip always gets one (written at detection). Every other clip that keeps a recording (rejected by the
verifier, no voice, patience, shadow, extra words) gets one too, under the same `gravar_ativacoes` switch, but only
while the non-activated context files stay under CAP_BYTES. Near-misses ("quase") never get one: the activations
card does not show them and they are the most frequent clip."""
import os
import time

PREFIXO = "contexto_"
TAMANHO_ESTIMADO = 960044  # one 30 s clip
RESCAN_S = 300  # the folder is scanned at most this often; approvals in between add an estimate
CAP_BYTES = 500 * 1024 * 1024  # ~520 clips of 30 s; the 90 d tmpfiles age rule on the folder prunes the old ones


def nome_contexto(nome: str) -> str:
    """Path of the context file of a clip path."""
    return os.path.join(os.path.dirname(nome), PREFIXO + os.path.basename(nome))


def _ativada(base: str) -> bool:
    """A plain activation clip is named `AAAAMMDD_HHMMSS.wav` (no word prefix)."""
    return base[:1].isdigit()


_cache = {}  # folder -> [scanned_at, bytes used by non-activated context files]


def _usado(pasta: str, agora: float):
    c = _cache.get(pasta)
    if c is not None and agora - c[0] < RESCAN_S:
        return c
    usado = 0
    try:
        with os.scandir(pasta) as it:
            for e in it:
                if e.name.startswith(PREFIXO) and not _ativada(e.name[len(PREFIXO):]):
                    try:
                        usado += e.stat().st_size
                    except OSError:
                        pass
    except OSError:
        return None
    c = _cache[pasta] = [agora, usado]
    return c


def pode_gravar(nome: str, cap_bytes: int = CAP_BYTES, agora=None) -> bool:
    """True when `nome` should get a context file now (it has none yet, and the extras are under the cap)."""
    base = os.path.basename(nome)
    if base.startswith(PREFIXO) or "quase_" in base:
        return False
    if os.path.exists(nome_contexto(nome)):
        return False
    if _ativada(base):
        return True
    c = _usado(os.path.dirname(nome), time.monotonic() if agora is None else agora)
    if c is None or c[1] >= cap_bytes:
        return False
    c[1] += TAMANHO_ESTIMADO
    return True
