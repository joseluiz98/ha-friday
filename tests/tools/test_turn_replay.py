"""Turn replay (plan 2026-12-14 Task 10): synthetic audio only, a fake VAD and a fake turn model."""
import array
import importlib.util
import math
import pathlib

_P = pathlib.Path(__file__).resolve().parents[2] / "tools" / "turn_replay" / "replay.py"
_spec = importlib.util.spec_from_file_location("turn_replay", _P)
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)

SR = 16000


def tone(s, amp=8000):
    n = int(s * SR)
    return array.array("h", [int(amp * math.sin(2 * math.pi * 220 * i / SR)) for i in range(n)])


def silence(s):
    return array.array("h", [0] * int(s * SR))


def clip(*parts):
    out = array.array("h")
    for p in parts:
        out.extend(p)
    return out.tobytes()


class EnergyVad:
    """Stands in for Silero: 1.0 for an 80 ms chunk with energy, 0.0 otherwise."""
    def reset_states(self):
        pass

    def predict(self, chunk):
        a = array.array("h")
        a.frombytes(chunk)
        return 1.0 if a and max(abs(v) for v in a) > 1000 else 0.0


class FakeModel:
    threshold = 0.3074

    def __init__(self, prob, ms=100.0):
        self.prob, self.ms, self.calls = prob, ms, []

    def __call__(self, pcm16):
        self.calls.append(len(pcm16) // 2 / SR)
        return self.prob, self.ms


def run(prob, **kw):
    pcm = clip(tone(1.0), silence(0.9), tone(1.0), silence(3.0))
    model = FakeModel(prob)
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=model, **kw)
    return res, model, replay.score(res, request_start_s=0.0, request_end_s=2.9)


def test_replay_counts_a_split():
    res, model, sc = run(0.1)  # "not finished" at the 0.9 s gap: waits for the 1.2 s guardrail, which the gap never reaches
    assert sc["splits"] == 0 and model.calls
    res, model, sc = run(0.9)  # "finished" at the gap: the request is cut in two
    assert sc["splits"] == 1
    assert [e["source"] for e in res["ends"]][:1] == ["model"]


def test_final_end_delay_counts_the_model_call():
    res, model, sc = run(0.9)
    # the end of the request: first proposal at 0.5 s of silence (+ the Pi's frame grid), then the 100 ms call
    assert 0.55 <= sc["delay_s"] <= 0.75


def test_low_probability_ends_at_the_guardrail():
    res, model, sc = run(0.1, guardrail_s=1.5)
    assert res["ends"][-1]["source"] == "guardrail"
    assert 1.6 <= sc["delay_s"] <= 1.85  # candidates come at 0.48 + k*0.24 s: the first >= 1.5 is 1.68


def test_wake_alone_then_request_stays_one_turn():
    # "Friday" (0.4 s), a 1.2 s breath, the request: the grace holds the pause after the wake word
    pcm = clip(silence(0.5), tone(0.4), silence(1.2), tone(1.5), silence(3.0))
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake")
    sc = replay.score(res, request_start_s=2.1, request_end_s=3.6)
    assert sc["splits"] == 0 and sc["grace_empty"] == 0
    assert [e["source"] for e in res["ends"]] == ["model"]


def test_wake_alone_and_nothing_ends_empty_at_grace():
    pcm = clip(silence(0.5), tone(0.4), silence(4.0))
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake")
    assert [e["source"] for e in res["ends"]] == ["grace_empty"]


def test_today_mode_ends_at_the_fixed_pause():
    res, model, sc = run(0.1, mode="today")
    assert not model.calls
    assert sc["splits"] == 1 and [e["source"] for e in res["ends"]] == ["pause", "pause"]
    assert 0.75 <= sc["delay_s"] <= 0.9


def test_summary_counts_and_percentiles():
    rows = [{"splits": 1, "delay_s": 0.5, "sources": ["model"], "grace_empty": 0},
            {"splits": 0, "delay_s": 1.0, "sources": ["guardrail"], "grace_empty": 0},
            {"splits": 0, "delay_s": 0.7, "sources": ["model"], "grace_empty": 1}]
    s = replay.summarize(rows)
    assert s["n"] == 3 and s["split"] == 1 and s["grace_empty"] == 1
    assert s["median_delay_s"] == 0.7 and s["sources"] == {"model": 2, "guardrail": 1}


def test_exact_guardrail_ends_at_the_guardrail_not_the_grid():
    res, model, sc = run(0.1, guardrail_s=1.5, exact_guardrail=True)
    assert res["ends"][-1]["source"] == "guardrail"
    assert 1.45 <= sc["delay_s"] <= 1.56


def test_lower_guardrail_on_the_grid():
    res, model, sc = run(0.1, guardrail_s=1.2)
    assert res["ends"][-1]["source"] == "guardrail"
    assert 1.15 <= sc["delay_s"] <= 1.3


def test_wake_tail_leaves_grace_unless_the_anchor_moves():
    # "Friday" runs 0.25 s past the detection: with today's anchor its tail counts as speech after the wake word,
    # the model ends the breath (split); counted from 0.3 s later, the grace holds and the request stays one turn
    pcm = clip(silence(0.5), tone(0.65), silence(1.2), tone(1.5), silence(3.0))
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake",
                             anchor_offset_s=0.0)
    assert [e["source"] for e in res["ends"]] == ["model", "model"]
    for kw in ({}, {"anchor_offset_s": 0.0, "grace_frames": 6}):  # {} = as shipped: 0.3 s after the word
        res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake", **kw)
        assert [e["source"] for e in res["ends"]] == ["model"], kw


def test_long_breath_after_the_wake_word_stays_one_turn():
    # owner, 15/12: "Friday", 2.4 s of quiet, the request: the Pi waits up to 3 s in the grace, the arbiter too
    pcm = clip(silence(0.5), tone(0.4), silence(2.4), tone(1.5), silence(4.0))
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake")
    assert [e["source"] for e in res["ends"]] == ["model"]


def test_nothing_after_the_wake_word_ends_empty_at_three_seconds():
    pcm = clip(silence(0.5), tone(0.4), silence(5.0))
    res = replay.replay_clip(pcm, vad=EnergyVad(), model=FakeModel(0.9), open_s=0.8, opened_by="wake")
    assert [e["source"] for e in res["ends"]] == ["grace_empty"]
    assert 3.7 <= res["ends"][0]["t"] <= 3.95  # 3 s after the detection
