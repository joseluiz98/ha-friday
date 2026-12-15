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
