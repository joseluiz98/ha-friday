#!/usr/bin/env python3
"""Export SpeechBrain ECAPA (spkrec-ecapa-voxceleb) to ONNX for the speaker gate, and check it against SpeechBrain.

Only the ECAPA-TDNN network goes into the graph; the filterbanks stay outside, in numpy
(`agents/server/friday_server_agent/ecapa.py`). Needs torch and speechbrain (1.1.x), so run it in a throwaway Python
environment, never in the server agent's venv:

    python3 export_ecapa.py --ckpt embedding_model.ckpt --out ecapa_voxceleb.onnx [--wav a.wav ...]

`embedding_model.ckpt` is the file of https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb (Apache-2.0).
The check compares, on synthetic noise and on every given wav (16 kHz mono, cut in 3 s windows), the vector of
SpeechBrain's own Fbank + ECAPA_TDNN with the vector of numpy filterbanks + ONNX, and exits 1 below cosine 0.999.
"""
from __future__ import annotations

import argparse
import os
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "agents", "server"))

MIN_COS = 0.999


def _speechbrain(ckpt: str):
    import torch  # noqa: PLC0415
    from speechbrain.lobes.features import Fbank  # noqa: PLC0415
    from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN  # noqa: PLC0415

    model = ECAPA_TDNN(80, channels=[1024] * 4 + [3072], kernel_sizes=[5, 3, 3, 3, 1], dilations=[1, 2, 3, 4, 1],
                       attention_channels=128, lin_neurons=192)
    model.load_state_dict(torch.load(ckpt, map_location="cpu"))
    model.eval()
    return Fbank(n_mels=80), model


def export(ckpt: str, out: str) -> None:
    import torch  # noqa: PLC0415

    _, model = _speechbrain(ckpt)
    dummy = torch.randn(1, 300, 80)
    torch.onnx.export(model, (dummy,), out, input_names=["feats"], output_names=["embedding"],
                      dynamic_axes={"feats": {1: "frames"}}, opset_version=17, dynamo=False)


def _windows(x, rate=16000):
    w, h = 3 * rate, rate * 3 // 2
    if len(x) <= w:
        return [x]
    return [x[i:i + w] for i in range(0, len(x) - w + 1, h)]


def _read(path: str):
    import numpy as np  # noqa: PLC0415

    with wave.open(path) as w:
        if w.getframerate() != 16000 or w.getsampwidth() != 2:
            raise ValueError("%s: not 16 kHz int16" % path)
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        return x.reshape(-1, w.getnchannels()).mean(1)


def check(ckpt: str, onnx_path: str, wavs: list[str]) -> float:
    import numpy as np  # noqa: PLC0415
    import torch  # noqa: PLC0415

    from friday_server_agent import ecapa  # noqa: PLC0415

    fb, model = _speechbrain(ckpt)
    run = ecapa.extractor(onnx_path)

    def ref(x):
        with torch.no_grad():
            z = fb(torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32))[None])
            return model(z - z.mean(1, keepdim=True))[0, 0].numpy()

    rng = np.random.default_rng(0)
    clips = [rng.standard_normal(n).astype(np.float32) * 0.1 for n in (16000, 24000, 48000)]
    for p in wavs:
        clips.extend(_windows(_read(p)))
    worst = 1.0
    for x in clips:
        a, b = ref(x), np.asarray(run(x))
        worst = min(worst, float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
    print("clips %d, lowest cosine %.6f" % (len(clips), worst))
    return worst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--wav", action="append", default=[])
    args = ap.parse_args()
    export(args.ckpt, args.out)
    return 0 if check(args.ckpt, args.out, args.wav) >= MIN_COS else 1


if __name__ == "__main__":
    sys.exit(main())
