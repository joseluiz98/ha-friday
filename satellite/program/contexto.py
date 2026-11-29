"""Context audio next to an activation clip: `contexto_<clip>.wav`, the ~30 s that came before (and around) it.

An activated clip always gets one (written at detection). Every other clip that keeps a recording (rejected by the
verifier, no voice, patience, shadow, extra words) gets one too, under the same `gravar_ativacoes` switch, but only
while the non-activated context files stay under CAP_BYTES. Near-misses ("quase") never get one: the activations
card does not show them and they are the most frequent clip."""
import os

PREFIXO = "contexto_"
CAP_BYTES = 500 * 1024 * 1024  # ~520 clips of 30 s; the 90 d tmpfiles age rule on the folder prunes the old ones


def nome_contexto(nome: str) -> str:
    """Path of the context file of a clip path."""
    return os.path.join(os.path.dirname(nome), PREFIXO + os.path.basename(nome))


def _ativada(base: str) -> bool:
    """A plain activation clip is named `AAAAMMDD_HHMMSS.wav` (no word prefix)."""
    return base[:1].isdigit()


def pode_gravar(nome: str, cap_bytes: int = CAP_BYTES) -> bool:
    """True when `nome` should get a context file now (it has none yet, and the extras are under the cap)."""
    base = os.path.basename(nome)
    if base.startswith(PREFIXO) or "quase_" in base:
        return False
    if os.path.exists(nome_contexto(nome)):
        return False
    if _ativada(base):
        return True
    usado = 0
    try:
        with os.scandir(os.path.dirname(nome)) as it:
            for e in it:
                if e.name.startswith(PREFIXO) and not _ativada(e.name[len(PREFIXO):]):
                    try:
                        usado += e.stat().st_size
                    except OSError:
                        pass
    except OSError:
        return False
    return usado < cap_bytes
