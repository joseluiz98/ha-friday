"""Runs inside the test container, with one set of libraries: env_scores.py <request.json> <out.json>

request: {"clips": [file names in /clips], "words": [{"word", "model", "verifier"}]}
out: {"scores": {word: {clip: the highest score}}, "engine": of the feature models, "said": why it is not the fast one}

The program of the satellite (in /program) chooses the engine, by its own code: with libraries that LiteRT does not
work with, it goes back to onnx with one line in its log, and the scores stay the same.

The recipe of the retraining (tools/wakeword/training/score.py) and of the satellite (wake_rates_score.composite): 6
chunks of silence first, one score each 80 ms, and from 0.2 up the score of the WakeSense file takes its place. One
thread and a fixed seed, so the same clip gives the same score again."""
import functools
import io
import json
import os
import pickle
import sys

import numpy as np
import scipy.io.wavfile
from openwakeword.model import Model

CHUNK, SILENCE, ENTRY = 1280, 6, 0.2
FEATURES = "/opt/oww"      # the feature models are not in the openWakeWord wheel


def start_again(p, first) -> None:
    """openWakeWord 0.6.0 computes the first features again at each reset: 23 s in the emulator. The same values come
    from a copy, as on the satellite (satellite/program/oww_patch.py)."""
    p.raw_data_buffer.clear()
    p.melspectrogram_buffer = np.ones((76, 32))
    p.accumulated_samples = 0
    p.raw_data_remainder = np.empty(0)
    p.feature_buffer = first.copy()


def scores(model, verifiers: dict, data) -> dict[str, float]:
    """{word: highest score} of one clip; the features are computed once for all words."""
    model.reset()
    base = {key: [] for key in verifiers}
    feats = {key: [] for key in verifiers}
    for i in range(0, len(data) - CHUNK + 1, CHUNK):
        found = model.predict(data[i:i + CHUNK])
        for key in verifiers:
            base[key].append(float(found[key]))
            feats[key].append(model.preprocessor.get_features(model.model_inputs[key])[0])
    out = {}
    for key, verifier in verifiers.items():
        heard = base[key][SILENCE:]
        if heard:
            said = verifier.predict_proba(np.asarray(feats[key][SILENCE:], dtype=np.float16))[:, -1]
            # np.max, not max: one nan makes the score nan, so it does not count as a score
            out[key] = round(float(np.max([v if b >= ENTRY else b for b, v in zip(heard, said)])), 6)
    return out


def attach(model, program: str, warn) -> str:
    if not os.path.isfile(os.path.join(program, "feature_engine.py")):      # a release of before v0.5.3
        return "onnx"
    sys.path.append(program)        # last: a file of the program must not hide a library
    import feature_engine
    return feature_engine.attach(model, warn)


def main(request_path, out_path, clips="/clips", program="/program"):
    with open(request_path, encoding="utf-8") as f:
        request = json.load(f)
    verifiers, words = {}, {}
    for w in request["words"]:
        key = os.path.splitext(os.path.basename(w["model"]))[0]
        words[key] = w["word"]
        with open(w["verifier"], "rb") as f:
            verifiers[key] = pickle.load(f)
    np.random.seed(0)        # openWakeWord fills its first features from random noise
    model = Model(wakeword_models=[w["model"] for w in request["words"]], inference_framework="onnx",
                  melspec_model_path=os.path.join(FEATURES, "melspectrogram.onnx"),
                  embedding_model_path=os.path.join(FEATURES, "embedding_model.onnx"))
    p = model.preprocessor
    p.reset = functools.partial(start_again, p, p.feature_buffer.copy())
    said = []
    engine = attach(model, program, said.append)
    out = {word: {} for word in words.values()}
    for name in request["clips"]:
        with open(os.path.join(clips, name), "rb") as f:      # a file that is not there is a fault of the machine
            raw = io.BytesIO(f.read())
        try:
            rate, data = scipy.io.wavfile.read(raw)
        except Exception:  # noqa: BLE001 - a damaged clip has no score; that is worse only when the other set gives one
            continue
        if rate != 16000 or data.ndim != 1:
            continue
        data = np.concatenate([np.zeros(CHUNK * SILENCE, dtype=np.int16), data.astype(np.int16)])
        for key, value in scores(model, verifiers, data).items():
            out[words[key]][name] = value
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"scores": out, "engine": "onnx" if said else engine, "said": said}, f)


if __name__ == "__main__":
    main(*sys.argv[1:])
