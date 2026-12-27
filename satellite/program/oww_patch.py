"""Two CPU fixes for openWakeWord 0.6.0 on the satellite (Pi 3), applied to `AudioFeatures` before the Model is built.
The two processes that listen live call `aplicar` themselves: friday_satelite and the `spawn`ed ouvinte, which inherits
nothing. Other processes that build a Model (treino_verificador.py, run apart by the program) do not call it and run the
upstream code: same features, more CPU.

1. `_streaming_melspectrogram` (spec 2026-12-01-satellite-capture-realtime, Task 1): upstream copies the whole deque
   (160 000 samples) to use ~3 000, `list(self.raw_data_buffer)[-n-480:]` (utils.py:397), 39% of the capture on the MK2
   (py-spy, 01/12). Here only the tail is copied, O(k): same result.
2. `reset` (v0.4.15): upstream recomputes the embeddings of 4 s of random noise on every reset (utils.py:172-178),
   seconds of CPU after each conversation (36% of a 30 s profile), enough to back up the listening beam queue. Here
   every reset starts from a copy of the features `__init__` already computed, kept per instance (`__init__` is wrapped
   to save them; without a saved value the first reset computes them once).

3. `_get_embeddings` (plan 2026-12-26, Task 3): the windows go to the model one at a time. The batch of 41 windows of
   4 s kept about 26 MB in the onnxruntime arena. The results are the same.

Only 0.6.0 is patched. Another version (or no library) warns and changes nothing; a method that cannot be replaced is
named in a warning and does not stop the others. Never raises."""
import functools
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


def _wrap_init(cls):
    original = cls.__init__
    if getattr(original, "_saves_initial_features", False):
        return  # applied before

    @functools.wraps(original)
    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        try:
            self._initial_feature_buffer = self.feature_buffer.copy()
        except Exception:  # noqa: BLE001 - the Model must still be built; the first reset computes them instead
            pass

    __init__._saves_initial_features = True
    cls.__init__ = __init__


def _reset_with_saved_features(self):
    """openwakeword 0.6.0 `AudioFeatures.reset`, except that `feature_buffer` is a copy of one saved computation."""
    import numpy as np  # imported here: this module loads without numpy

    self.raw_data_buffer.clear()
    self.melspectrogram_buffer = np.ones((76, 32))
    self.accumulated_samples = 0
    self.raw_data_remainder = np.empty(0)
    saved = getattr(self, "_initial_feature_buffer", None)
    if saved is None:
        noise = np.random.randint(-1000, 1000, 16000 * 4).astype(np.int16)
        saved = self._initial_feature_buffer = self._get_embeddings(noise)
    self.feature_buffer = saved.copy()  # streaming never touches the saved one


def _replace_melspectrogram(cls):
    cls._streaming_melspectrogram = _streaming_melspectrogram_cauda


def _replace_reset(cls):
    cls.reset  # a class without it is not the one we know: warn instead of adding it
    cls.reset = _reset_with_saved_features


def _get_embeddings_uma_a_uma(self, x, window_size=76, step_size=8, **kwargs):
    """Mesmo resultado de openwakeword 0.6.0 `AudioFeatures._get_embeddings`, uma janela por chamada ao modelo. O lote
    de 41 janelas de 4 s fazia o onnxruntime guardar ~26 MB de memória (arena) que não voltava. Uma janela sai (96,),
    como no upstream; várias, (n, 96)."""
    import numpy as np  # imported here: this module loads without numpy

    spec = self._get_melspectrogram(x, **kwargs)
    janelas = [spec[i:i + window_size] for i in range(0, spec.shape[0], step_size)
               if len(spec[i:i + window_size]) == window_size]
    if not janelas:  # sem janela o upstream também manda o lote vazio ao modelo
        return self.embedding_model_predict(np.expand_dims(np.array(janelas), axis=-1).astype(np.float32))
    saidas = [self.embedding_model_predict(np.expand_dims(np.array([j]), axis=-1).astype(np.float32)) for j in janelas]
    return saidas[0] if len(saidas) == 1 else np.stack([np.asarray(s).reshape(-1) for s in saidas])


def _replace_get_embeddings(cls):
    cls._get_embeddings  # a class without it is not the one we know: warn instead of adding it
    cls._get_embeddings = _get_embeddings_uma_a_uma


PATCHES = (("_streaming_melspectrogram", _replace_melspectrogram), ("__init__", _wrap_init), ("reset", _replace_reset),
           ("_get_embeddings", _replace_get_embeddings))


def aplicar(classe=None, versao=None, avisar=print):
    """Patches openWakeWord's `AudioFeatures`, only on the pinned version (0.6.0). True if every patch was applied;
    False (with a warning for what was left as upstream) otherwise. Never raises."""
    try:
        if versao is None:
            from importlib.metadata import version
            versao = version("openwakeword")
        if versao != VERSAO:
            avisar(f"oww_patch: versão {versao} não é {VERSAO}; segue o método original")
            return False
        if classe is None:
            from openwakeword.utils import AudioFeatures as classe
    except Exception as e:
        avisar(f"oww_patch: não aplicou ({type(e).__name__}: {e}); segue o método original")
        return False
    applied = True
    for name, patch in PATCHES:
        try:
            patch(classe)
        except Exception as e:
            applied = False
            avisar(f"oww_patch: não aplicou {name} ({type(e).__name__}: {e}); segue o método original")
    return applied
