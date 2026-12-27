"""wake_rates_score.py (Task 11b): which nightly caches it scores and the composite score the satellite sees."""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("wrs", ROOT / "tools/wakeword/training/wake_rates_score.py")
wrs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrs)


def test_only_whole_day_caches_of_this_satellite():
    names = ["amb20261208_sat-0a1b2c.json", "amb20261213p0_sat-0a1b2c.json", "amb20261208_sat-1d2e3f.json",
             "ev20261213.json", "amb20261209_sat-0a1b2c.json"]
    assert wrs.day_caches(names, "sat-0a1b2c") == ["amb20261208_sat-0a1b2c.json", "amb20261209_sat-0a1b2c.json"]


def test_verifier_replaces_the_base_score_from_the_fixed_entry():
    assert wrs.composite([0.1, 0.2, 0.9], {1: 0.05, 2: 0.7}) == [0.1, 0.05, 0.7]
    assert wrs.ENTRY == 0.2


def test_fires_follow_the_satellite_detector():
    # one fire per crossing; re-arms only after the score drops below 0.2; needs voice >= the voice threshold
    scores = [0.1, 0.5, 0.6, 0.3, 0.1, 0.5, 0.9]
    voice = [0.9, 0.9, 0.9, 0.9, 0.9, 0.1, 0.9]
    assert wrs.fire_times(scores, voice, 0.4, 0.6) == [0.08, 0.48]


def test_hours_by_day_sums_to_hours(tmp_path, monkeypatch):
    """main() with the model and the nightly cache faked: the day comes from the ambient file name."""
    import json
    import pickle
    import sys
    import types

    np = __import__("pytest").importorskip("numpy")
    job, g, fc = tmp_path / "job", tmp_path / "g", tmp_path / "fc"
    for d in (job, g, fc):
        d.mkdir()
    (job / "meta.json").write_text(json.dumps({"thresholds": [0.3]}))
    (job / "verifier.pkl").write_bytes(pickle.dumps(None))
    days = {"amb20261204_sat-0a1b2c": [("ambiente_20261204_122812.wav", 1800.0), ("ambiente_20261204_130000.wav", 900.0)],
            "amb20261205_sat-0a1b2c": [("ambiente_20261205_080000.wav", 3600.0), ("ambiente_20261205_090000.wav", 60.0)]}
    for stem, items in days.items():
        arquivos = [{"nome": n, "dur": d, "passos": 2, "linha0": 0, "vad0": 0} for n, d in items]
        (fc / f"{stem}.json").write_text(json.dumps({"arquivos": arquivos}))
        np.save(fc / f"{stem}.emb.npy", np.zeros((2, 1)))
        np.save(fc / f"{stem}.vad.npy", np.zeros(2))
        for n, _ in items:
            if n != "ambiente_20261205_090000.wav":  # its wav is gone: neither total counts it
                (g / n).write_bytes(b"")

    class Session:
        def __init__(self, *a, **k):
            pass

        def get_inputs(self):
            return [types.SimpleNamespace(name="x")]

        def run(self, _, feed):
            return [np.zeros(len(feed["x"]))]

    ort = types.SimpleNamespace(InferenceSession=Session, SessionOptions=types.SimpleNamespace)
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setitem(sys.modules, "featcache", types.SimpleNamespace(janelas=lambda emb, i, n: emb[i:i + n]))
    monkeypatch.setattr(sys, "path", list(sys.path))
    wrs.main("sat-0a1b2c", 0.6, job=str(job), audio=str(g), cache_dir=str(fc))
    out = json.loads((job / "fires.json").read_text())
    assert out["hours_by_day"] == {"20261204": 0.75, "20261205": 1.0}
    assert sum(out["hours_by_day"].values()) == out["hours"] and out["fires"] == []
