"""Cost of the wake word on the satellite, on the real Pi, with the production venv (plan 2026-12-26-pi3-hardware-use).

  cost    ms of CPU for each part of one 80 ms frame, onnxruntime against LiteRT for the feature models
  memory  private memory after each step of the start of a listening process
  scores  the same real activation clips through both engines: the largest score difference and the fired clips

One job at a time on a Pi 3, never on a satellite with an open conversation, and always with this wrapper:
  sudo systemd-run --scope --uid=jose -p CPUQuota=100% nice -n 19 timeout 90 \
    /opt/friday/current/venv/bin/python pi_inference_bench.py cost [--site DIR]
`--site DIR`: a folder with an unpacked ai-edge-litert wheel, for a venv that does not have it yet. Reads the clips on the
satellite and prints numbers only: no audio and no file name leaves the Pi."""
import argparse
import glob
import os
import sys
import time
import wave

PROGRAM = "/opt/friday/current/program"
WORDS = sorted(p for p in glob.glob("/home/jose/modelos/*.onnx") if not p.endswith("_candidate.onnx"))
CLIPS = "/home/jose/gravacoes/ativacoes/[0-9]*.wav"  # activations of the main word: the name starts with the date
FRAME = 1280


def light_imports():
    """The production import path: without scikit-learn once the program has `oww_light` (Task 3 of the plan)."""
    try:
        import oww_light
        oww_light.install()
    except ImportError:
        pass


def features_dir():
    import openwakeword
    return os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models")


def litert(name, shape):
    from ai_edge_litert.interpreter import Interpreter
    it = Interpreter(model_path=os.path.join(features_dir(), name), num_threads=1)
    i, o = it.get_input_details()[0]["index"], it.get_output_details()[0]["index"]
    it.resize_tensor_input(i, shape, strict=True)
    it.allocate_tensors()

    def run(x):
        it.set_tensor(i, x)
        it.invoke()
        return it.get_tensor(o)
    return run


def new_model():
    import oww_patch
    oww_patch.aplicar(avisar=lambda *_: None)
    from openwakeword.model import Model
    return Model(wakeword_models=WORDS, inference_framework="onnx")


def use_litert(model):
    import numpy as np
    pre = model.preprocessor
    mel, emb = litert("melspectrogram.tflite", [1, FRAME + 480]), litert("embedding_model.tflite", [1, 76, 32, 1])
    old_mel, old_emb = pre.melspec_model_predict, pre.embedding_model_predict
    pre.melspec_model_predict = lambda x: mel(x) if x.shape == (1, FRAME + 480) else old_mel(x)
    pre.embedding_model_predict = lambda x: emb(x.astype(np.float32)).squeeze() if x.shape[0] == 1 else old_emb(x)
    return model


def cost():
    import numpy as np

    def ms(name, f, budget=1.5):
        for _ in range(3):
            f()
        n, c0, w0 = 0, time.thread_time(), time.monotonic()
        while time.monotonic() - w0 < budget:
            f()
            n += 1
        print(f"{name:40s} {(time.thread_time() - c0) / n * 1000:7.2f} ms", flush=True)
    pcm = (np.random.default_rng(0).normal(size=FRAME) * 800).astype(np.int16)
    raw = pcm.tobytes()
    a = new_model()
    ms("predict, onnxruntime", lambda: a.predict(pcm), 3)
    try:
        b = use_litert(new_model())
        ms("predict, LiteRT", lambda: b.predict(pcm), 3)
    except ImportError:
        print("LiteRT is not in this venv (use --site)")
    from openwakeword.vad import VAD
    vad = VAD()
    ms("speech detector of the wake word", lambda: vad.predict(pcm, frame_size=640))
    import end_vad
    end = end_vad.create(VAD, lambda m: None)
    ms("speech detector of the end of speech", lambda: end.predict(pcm))
    import ouvinte
    ms("gain of the listening beam", lambda: ouvinte.aplicar_ganho(raw, 11.0), .5)
    from room_floor import RoomFloor
    floor = RoomFloor()
    ms("noise floor of the room", lambda: floor.feed(raw), .5)


def memory():
    def step(name):
        kb = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/self/smaps_rollup") if l.endswith("kB\n")}
        print(f"{name:40s} {kb['Private_Dirty'] / 1024:6.0f} MB", flush=True)
    step("python")
    import numpy as np
    import onnxruntime  # noqa: F401
    step("numpy and onnxruntime")
    light_imports()
    import openwakeword  # noqa: F401
    step("openwakeword")
    m = new_model()
    step("model ready")
    for _ in range(20):
        m.predict(np.zeros(FRAME, dtype=np.int16))
    step("after 20 frames")


def scores(budget=50):
    import numpy as np
    a, b = new_model(), use_litert(new_model())
    b.preprocessor.feature_buffer = b.preprocessor._initial_feature_buffer = a.preprocessor._initial_feature_buffer.copy()
    clips = [p for p in sorted(glob.glob(CLIPS), reverse=True) if os.path.getsize(p) < 400_000]
    t0, done, frames, worst, sides, fired, ms_a, ms_b = time.monotonic(), 0, 0, 0.0, 0, 0, 0.0, 0.0
    for path in clips:
        if time.monotonic() - t0 > budget:
            break
        with wave.open(path) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        a.reset()
        b.reset()
        peak = 0.0
        for i in range(0, len(x) - FRAME + 1, FRAME):
            t1 = time.thread_time()
            ra = a.predict(x[i:i + FRAME])
            t2 = time.thread_time()
            rb = b.predict(x[i:i + FRAME])
            ms_a, ms_b, frames = ms_a + t2 - t1, ms_b + time.thread_time() - t2, frames + 1
            for word in ra:
                worst = max(worst, abs(float(ra[word]) - float(rb[word])))
                sides += (ra[word] >= .2) != (rb[word] >= .2) or (ra[word] >= .5) != (rb[word] >= .5)
                peak = max(peak, float(ra[word]))
        done, fired = done + 1, fired + (peak >= .5)
    print(f"clips {done}, with a peak >= 0.5: {fired}, frames {frames}, largest difference {worst:.6f}, "
          f"frames on another side of 0.2 or 0.5: {sides}, onnxruntime {ms_a / frames * 1000:.1f} ms, "
          f"LiteRT {ms_b / frames * 1000:.1f} ms")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("cost", "memory", "scores"))
    ap.add_argument("--site")
    ap.add_argument("--program", default=PROGRAM, help="folder of the satellite program to measure")
    args = ap.parse_args()
    sys.path.insert(0, args.program)
    if args.site:
        sys.path.append(args.site)
    {"cost": cost, "memory": memory, "scores": scores}[args.what]()
