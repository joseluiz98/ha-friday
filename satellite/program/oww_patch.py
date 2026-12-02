"""Corte só da cauda no melspectrograma do openWakeWord (spec 2026-12-01-satellite-capture-realtime, Task 1).
O upstream 0.6.0 copia a deque inteira (160 000 amostras) para usar ~3 000: `list(self.raw_data_buffer)[-n-480:]`
(utils.py:397), 39% da captura no MK2 (py-spy, 01/12). Aqui o corte é só da cauda, O(k): o resultado é o mesmo.
Só a versão 0.6.0 é trocada; outra versão (ou biblioteca ausente): avisa e segue como está, nunca levanta."""
import itertools

VERSAO = "0.6.0"
JANELA_EXTRA = 160 * 3  # igual ao upstream: n_samples + 160*3 (mesmo corte de hoje)


def tail(buf, k):
    """Os últimos k itens de `buf` como lista: igual a `list(buf)[-k:]` (k >= 1), sem copiar a deque inteira."""
    return list(reversed(list(itertools.islice(reversed(buf), k))))


def _streaming_melspectrogram_cauda(self, n_samples):
    """Mesmo corpo de openwakeword 0.6.0 `AudioFeatures._streaming_melspectrogram`, só com o corte pela cauda."""
    if len(self.raw_data_buffer) < 400:
        raise ValueError("The number of input frames must be at least 400 samples @ 16khz (25 ms)!")

    import numpy as np  # importado aqui: o teste do corte roda sem numpy

    self.melspectrogram_buffer = np.vstack(
        (self.melspectrogram_buffer, self._get_melspectrogram(tail(self.raw_data_buffer, n_samples + JANELA_EXTRA)))
    )

    if self.melspectrogram_buffer.shape[0] > self.melspectrogram_max_len:
        self.melspectrogram_buffer = self.melspectrogram_buffer[-self.melspectrogram_max_len:, :]


def aplicar(classe=None, versao=None, avisar=print):
    """Troca `_streaming_melspectrogram` na classe do openWakeWord, só na versão pinada (0.6.0).
    Devolve True se trocou; False (com um aviso) em qualquer outro caso. Nunca levanta."""
    try:
        if versao is None:
            from importlib.metadata import version
            versao = version("openwakeword")
        if versao != VERSAO:
            avisar(f"oww_patch: versão {versao} não é {VERSAO}; segue o método original")
            return False
        if classe is None:
            from openwakeword.utils import AudioFeatures as classe
        classe._streaming_melspectrogram = _streaming_melspectrogram_cauda
        return True
    except Exception as e:
        avisar(f"oww_patch: não aplicou ({type(e).__name__}: {e}); segue o método original")
        return False
