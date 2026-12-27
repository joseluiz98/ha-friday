"""Ganho e nível sobre PCM int16 mono, amostra por amostra em Python ou em blocos no numpy (Pi e VM).

Os dois dão os mesmos bytes: a soma dos quadrados de um quadro é um inteiro abaixo de 2**53, então float64 é exato.
Sem numpy (host de teste) vale a versão Python. O numpy é escolhido uma vez, no import; nada é importado na chamada."""
import array

try:
    import numpy as _np
except ImportError:  # host sem numpy: a versão Python é a mesma
    _np = None

HAS_NUMPY = _np is not None


def _gain_python(pcm, db: float) -> bytes:
    fator = 10.0 ** (db / 20.0)
    a = array.array("h")
    a.frombytes(pcm)  # frombytes aceita bytes, bytearray e memoryview; array("h", mv) leria byte a byte
    return array.array("h", (max(-32768, min(32767, int(v * fator))) for v in a)).tobytes()


def _gain_numpy(pcm, db: float) -> bytes:
    if not len(pcm):
        return b""
    fator = 10.0 ** (db / 20.0)
    x = _np.frombuffer(pcm, dtype=_np.int16).astype(_np.float64)
    # trunc antes do clip: int() em Python também corta para zero
    return _np.clip(_np.trunc(x * fator), -32768, 32767).astype(_np.int16).tobytes()


def _mean_square_python(pcm) -> float:
    if not len(pcm):
        return 0.0
    a = array.array("h")
    a.frombytes(pcm)
    return sum(v * v for v in a) / len(a)


def _mean_square_numpy(pcm) -> float:
    if not len(pcm):
        return 0.0
    x = _np.frombuffer(pcm, dtype=_np.int16).astype(_np.float64)
    return float(_np.dot(x, x) / x.size)


gain = _gain_numpy if HAS_NUMPY else _gain_python
mean_square = _mean_square_numpy if HAS_NUMPY else _mean_square_python
