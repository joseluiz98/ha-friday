"""The two feature models of openWakeWord run in LiteRT on the satellite (plan 2026-12-26-pi3-hardware-use, Task 1).

openWakeWord computes the features of each 80 ms frame with two onnx models. LiteRT runs the same two networks in
about 40% less time on the Pi 3 (tools/satellite_measurements/pi_inference_bench.py). attach() swaps the two functions of
the preprocessor for LiteRT runners, only for the streaming shapes, and only after one fixed input gives the same
numbers in both engines. Anything else keeps the onnx path. attach() never raises."""
import json
import os

MEL_SHAPE = (1, 1760)  # 1280 samples of a frame plus 480 of the window before it
EMBEDDING_SHAPE = (1, 76, 32, 1)
MAX_DIFFERENCE = 1e-3  # the wake decision must not move: same scores up to this


def _fixed_inputs():
    import numpy as np
    mel = (np.arange(1760) % 2000 - 1000).astype(np.float32).reshape(MEL_SHAPE)
    emb = np.linspace(0, 4, 2432).astype(np.float32).reshape(EMBEDDING_SHAPE)
    return mel, emb


def _difference(a, b):
    """Largest absolute gap between what openWakeWord reads: the first item of a list, squeezed on both sides."""
    import numpy as np
    a, b = np.squeeze(a[0] if isinstance(a, list) else a), np.squeeze(b[0] if isinstance(b, list) else b)
    if a.shape != b.shape:
        return float("inf")
    return float(np.max(np.abs(a - b)))


def _litert(nome, shape):
    """One runner: fixed shape, one thread, the same code as pi_inference_bench.py."""
    import numpy as np
    import openwakeword
    from ai_edge_litert.interpreter import Interpreter
    it = Interpreter(model_path=os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models", nome),
                     num_threads=1)
    i, o = it.get_input_details()[0]["index"], it.get_output_details()[0]["index"]
    it.resize_tensor_input(i, list(shape), strict=True)
    it.allocate_tensors()

    def run(x):
        it.set_tensor(i, x.astype(np.float32))
        it.invoke()
        return it.get_tensor(o)  # a copy
    return run


def _squeezed(run):
    # openWakeWord squeezes the embedding before it uses it
    return lambda x: run(x).squeeze()


def _listed(run):
    # openWakeWord's mel function answers a list with one array (`run(None, ...)[0]` is what it reads)
    return lambda x: [run(x)]


def _route(shape, run, antigo, falhou):
    """The streaming shape goes to run. Any other shape, or a failure of run, goes to the onnx function. A failure
    calls falhou once, and the call that failed still gets the onnx answer."""
    def f(x):
        if x.shape != shape:
            return antigo(x)
        try:
            return run(x)
        except Exception as e:
            falhou(e)
            return antigo(x)
    return f


def attach(model, warn, load=None):
    """Returns "litert" when both feature functions now run in LiteRT, "onnx" otherwise. `warn` gets one JSON line for
    each failure. `load(file_name, shape)` builds one runner (tests pass a fake)."""
    pre = getattr(model, "preprocessor", None)
    if pre is None:
        return "onnx"
    try:
        antigo_mel, antigo_emb = pre.melspec_model_predict, pre.embedding_model_predict
        load = load or _litert
        mel = _listed(load("melspectrogram.tflite", MEL_SHAPE))
        emb = _squeezed(load("embedding_model.tflite", EMBEDDING_SHAPE))
        entrada_mel, entrada_emb = _fixed_inputs()
        # `not (x <= limit)` also refuses NaN
        d_mel = _difference(antigo_mel(entrada_mel), mel(entrada_mel))
        d_emb = _difference(antigo_emb(entrada_emb), emb(entrada_emb))
        if not (d_mel <= MAX_DIFFERENCE and d_emb <= MAX_DIFFERENCE):
            raise ValueError(f"difference mel {d_mel}, embedding {d_emb}, limit {MAX_DIFFERENCE}")
    except Exception as e:
        warn(json.dumps({"wake_engine": "onnx", "motivo": f"{type(e).__name__}: {e}"}))
        return "onnx"

    def falhou(e):
        # back to onnx for good: both functions, one warning
        pre.melspec_model_predict, pre.embedding_model_predict = antigo_mel, antigo_emb
        warn(json.dumps({"wake_engine": "onnx", "motivo": f"{type(e).__name__}: {e}"}))
    pre.melspec_model_predict = _route(MEL_SHAPE, mel, antigo_mel, falhou)
    pre.embedding_model_predict = _route(EMBEDDING_SHAPE, emb, antigo_emb, falhou)
    return "litert"
