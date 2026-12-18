"""SpeechBrain ECAPA (spkrec-ecapa-voxceleb) for the speaker gate: features in numpy, the network in ONNX.

The ONNX file (made by `tools/speaker_gate/export_ecapa.py`) holds only the ECAPA-TDNN network: input `feats`
(1, frames, 80) float32, output `embedding` (1, 1, 192). The 80 log-mel filterbanks are computed here exactly as
SpeechBrain 1.1's `Fbank(n_mels=80)` does (25 ms Hamming window, 10 ms hop, centred STFT with zero padding, power
spectrum, triangular mel filters, 10*log10 with amin 1e-10 and an 80 dB floor below the utterance peak), then each
coefficient's mean over time is removed (the recipe's sentence mean normalisation). numpy and onnxruntime are imported
only when a model is loaded.
"""
from __future__ import annotations

import math

RATE = 16000
N_FFT = 400
HOP = 160
N_MELS = 80
AMIN = 1e-10
TOP_DB = 80.0
DIM = 192

_FILTERS = None
_WINDOW = None


def _mel_filters():
    import numpy as np  # noqa: PLC0415

    to_mel = lambda hz: 2595 * math.log10(1 + hz / 700)  # noqa: E731
    mel = np.linspace(to_mel(0), to_mel(RATE // 2), N_MELS + 2)
    hz = 700 * (10 ** (mel / 2595) - 1)
    band = (hz[1:] - hz[:-1])[:-1]
    central = hz[1:-1]
    freqs = np.linspace(0, RATE // 2, N_FFT // 2 + 1)
    slope = (freqs[None, :] - central[:, None]) / band[:, None]
    return np.maximum(0.0, np.minimum(slope + 1.0, 1.0 - slope)).T  # (201, 80)


def fbank(samples):
    """(frames, 80) mean-normalised log-mel features of a mono 16 kHz float waveform."""
    import numpy as np  # noqa: PLC0415

    global _FILTERS, _WINDOW
    if _FILTERS is None:
        _FILTERS = _mel_filters()
        n = np.arange(N_FFT)
        _WINDOW = 0.54 - 0.46 * np.cos(2 * np.pi * n / N_FFT)  # torch.hamming_window(400), periodic
    x = np.asarray(samples, dtype=np.float64)
    x = np.pad(x, (N_FFT // 2, N_FFT // 2))
    frames = 1 + (len(x) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(frames)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * _WINDOW, n=N_FFT)) ** 2
    db = 10 * np.log10(np.maximum(spec @ _FILTERS, AMIN))
    db = np.maximum(db, db.max() - TOP_DB)
    return (db - db.mean(axis=0, keepdims=True)).astype(np.float32)


def extractor(model: str, threads: int = 1):
    """A callable: waveform (list or array of floats) -> 192 floats."""
    import numpy as np  # noqa: PLC0415
    import onnxruntime as ort  # noqa: PLC0415

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
    name = sess.get_inputs()[0].name

    def run(samples) -> list:
        feats = fbank(np.asarray(samples, dtype=np.float32))[None]
        return [float(v) for v in sess.run(None, {name: feats})[0].reshape(-1)]

    return run
