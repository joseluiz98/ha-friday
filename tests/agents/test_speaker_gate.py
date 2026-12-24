"""Speaker gate backend (spec 2026-11-26-two-beam-listening D7; CAM++ and profiles from the TV-proof spec).

The extractor is always a fake, so the tests never load the real model.
"""
import base64
import json
import math
import struct
import sys
import wave
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_server_agent import speaker_gate as sg  # noqa: E402

SAT = "sat-aaaaaa"


def _wav(path: Path, marker: int, seconds: float = 1.5):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * 16000)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        # the marker is the first sample (the fake extractor reads it); the rest is voice-level (-20 dBFS), not silence
        w.writeframes(struct.pack("<%dh" % n, *([marker] + [3277] * (n - 1))))


def _fake(model):
    table = {1: [1.0, 0.0], 2: [0.0, 1.0], 9: [0.0, 5.0]}
    return lambda samples: table[round(samples[0] * 32768)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "BASE", str(tmp_path))
    monkeypatch.setattr(sg, "MODEL", str(tmp_path / "m.onnx"))
    monkeypatch.setattr(sg, "CAMPP_MODEL", str(tmp_path / "campp.onnx"))
    monkeypatch.setattr(sg, "MARKER", str(tmp_path / "model.json"))
    monkeypatch.setattr(sg, "STAMP_FILE", str(tmp_path / "enroll_state.json"))
    monkeypatch.setattr(sg, "ENROLL_DIR", str(tmp_path / "enroll"))
    monkeypatch.setattr(sg, "THRESH_DIR", str(tmp_path / "thresholds"))
    monkeypatch.setattr(sg, "CAL_DIR", str(tmp_path / "calibration"))
    from friday_server_agent import voice_decisions  # noqa: PLC0415
    monkeypatch.setattr(voice_decisions, "DIR", str(tmp_path / "voice-decisions"))
    (tmp_path / "model.json").write_text('{"model": "ecapa"}')  # migrated: ECAPA is the model of these tests
    return tmp_path


def _pcm(marker, seconds=1.5):
    n = int(seconds * 16000)
    return struct.pack("<%dh" % n, *([marker] + [0] * (n - 1)))


def _profile(env, person, vector, online=None):
    d = env / "enroll" / SAT
    d.mkdir(parents=True, exist_ok=True)
    data = {"dim": len(vector), "vector": vector, "online": online or {"mean": None, "n": 0}, "source_mtime": 0}
    (d / (person + ".json")).write_text(json.dumps(data))
    return d / (person + ".json")


def test_score_unavailable_without_model(env):
    assert sg.SpeakerGate(_fake).score(SAT, _pcm(1)) == {"available": False}


def test_enroll_reads_only_own_atual(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    _wav(root / SAT / "vozes" / "ana" / "jabra-speak-410" / "atual" / "b.wav", 9)
    _wav(root / SAT / "vozes" / "ana" / "reprovado" / "c.wav", 9)
    _wav(root / SAT / "vozes" / "ana" / "novo_x" / "d.wav", 9)
    _wav(root / SAT / "vozes" / "ana" / "mic" / "e.wav", 9)
    res = sg.SpeakerGate(_fake).enroll(SAT, str(root))
    assert res == {"ana": 1}
    data = json.loads((env / "enroll" / SAT / "ana.json").read_text())
    assert data["dim"] == 2 and data["vector"] == pytest.approx([1.0, 0.0])
    assert data["online"] == {"mean": None, "n": 0}
    assert "source_mtime" in data


def test_enroll_writes_mean_of_windows(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    _wav(root / SAT / "vozes" / "ana" / "atual" / "b.wav", 2)
    res = sg.SpeakerGate(_fake).enroll(SAT, str(root))
    assert res == {"ana": 2}
    vec = json.loads((env / "enroll" / SAT / "ana.json").read_text())["vector"]
    assert vec == pytest.approx([0.5, 0.5])


def test_enroll_removes_departed_person(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    _profile(env, "resident2", [0.0, 1.0])
    sg.SpeakerGate(_fake).enroll(SAT, str(root))
    assert (env / "enroll" / SAT / "ana.json").exists()
    assert not (env / "enroll" / SAT / "resident2.json").exists()


def test_enroll_keeps_profiles_when_root_missing(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    assert sg.SpeakerGate(_fake).enroll(SAT, str(env / "no-such-root")) == {}
    assert (env / "enroll" / SAT / "ana.json").exists()


def _recording(seen):
    """Fake extractor that records the marker (first sample) of every window it is asked to embed."""
    def factory(model):
        def ext(samples):
            seen.append(round(samples[0] * 32768))
            return [1.0, 0.0]
        return ext
    return factory


def test_enroll_uses_only_sessao_and_fala_livre_when_present(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    _wav(atual / "sessao_01.wav", 1)
    _wav(atual / "Fala_Livre.wav", 2)
    _wav(atual / "tentativa_01.wav", 9)
    _wav(atual / "friday__tentativa_02.wav", 9)
    seen: list = []
    res = sg.SpeakerGate(_recording(seen)).enroll(SAT, str(root))
    assert res == {"ana": 2}
    assert sorted(seen) == [1, 2]


def test_enroll_uses_tentativas_when_no_sessao_or_fala_livre(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    _wav(atual / "tentativa_01.wav", 9)
    _wav(atual / "friday__tentativa_02.wav", 9)
    seen: list = []
    assert sg.SpeakerGate(_recording(seen)).enroll(SAT, str(root)) == {"ana": 2}
    assert sorted(seen) == [9, 9]


def test_enroll_uses_fala_livre_alone(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "bia" / "atual" / "fala_livre.wav", 2)
    seen: list = []
    assert sg.SpeakerGate(_recording(seen)).enroll(SAT, str(root)) == {"bia": 1}
    assert seen == [2]


def test_enroll_skips_program_folders(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    _wav(root / SAT / "vozes" / "_negativos" / "atual" / "n.wav", 9)
    _wav(root / SAT / "vozes" / "_cache" / "atual" / "c.wav", 9)
    assert sg.SpeakerGate(_fake).enroll(SAT, str(root)) == {"ana": 1}


def test_score_picks_best_person(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    _profile(env, "bia", [0.0, 1.0])
    gate = sg.SpeakerGate(_fake)
    r = gate.score(SAT, _pcm(1))
    assert r["available"]
    assert r["best"] == "ana" and r["score"] == pytest.approx(1.0) and r["scores"]["bia"] == pytest.approx(0.0)
    assert gate.score("sat-bbbbbb", _pcm(1))["best"] is None


def _fake_ref(model):
    table = {1: [1.0, 0.0], 2: [0.0, 1.0], 3: [0.6, 0.8], 9: [0.0, 5.0]}
    return lambda samples: table[round(samples[0] * 32768)]


def test_score_returns_the_window_vector(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0))
    assert r["vector"] == pytest.approx([0.0, 1.0])  # unit length, plain floats (json)
    assert all(type(x) is float for x in r["vector"])
    assert sg.SpeakerGate(_fake).score("sat-bbbbbb", _pcm(9, 3.0))["vector"] is None  # no profile: nothing embedded


def test_reference_accepts_the_conversation_caller_below_the_profile(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0), reference=[0.0, 1.0], reference_threshold=0.42)
    assert r["person"] == "conversation" and r["reference_score"] == pytest.approx(1.0)
    assert r["best"] == "ana" and r["score"] == pytest.approx(0.0)  # the profile's own numbers stay true


def test_reference_does_not_replace_a_profile_that_accepts(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(1, 3.0), reference=[1.0, 0.0], reference_threshold=0.42)
    assert r["person"] == "ana"


def test_reference_below_its_threshold_is_not_accepted(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_fake_ref)
    r = gate.score(SAT, _pcm(3, 3.0), reference=[0.0, 1.0], reference_threshold=0.9)  # cos 0.8 < 0.9
    assert r["person"] == "ana" and r["reference_score"] == pytest.approx(0.8)
    assert gate.score(SAT, _pcm(3, 3.0))["person"] == "ana" and "reference_score" not in gate.score(SAT, _pcm(3, 3.0))


def test_reference_threshold_is_never_below_the_gate_threshold(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_fake)
    ref = [0.866025, 0.5]  # cosine 0.5 with the window [0, 1]
    assert gate.score(SAT, _pcm(2, 3.0), reference=ref, reference_threshold=0.42)["person"] == "conversation"
    d = env / "thresholds"
    d.mkdir()
    (d / (SAT + ".json")).write_text(json.dumps({"threshold": 0.6, "calibrated_at": "x", "windows": 10}))
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(2, 3.0), reference=ref, reference_threshold=0.42)
    assert r["person"] != "conversation" and r["reference_score"] == pytest.approx(0.5, abs=1e-4)  # judged at 0.6


def test_reference_of_another_dimension_is_ignored(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0), reference=[0.0, 1.0, 0.0], reference_threshold=0.42)
    assert r["person"] == "ana" and "reference_score" not in r


def test_reference_without_profiles_is_ignored(env):
    (env / "m.onnx").write_bytes(b"x")
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0), reference=[0.0, 1.0], reference_threshold=0.42)
    assert r["best"] is None and r["score"] is None and r.get("person") is None


def test_threshold_defaults_to_fitted_ecapa_value(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    assert sg.SpeakerGate(_fake).score(SAT, _pcm(1, 3.0))["threshold"] == 0.25


def test_threshold_reads_per_satellite_file(env):
    d = env / "thresholds"
    d.mkdir()
    (d / (SAT + ".json")).write_text(json.dumps({"threshold": 0.6, "calibrated_at": "x", "windows": 10}))
    gate = sg.SpeakerGate(_fake)
    assert gate.threshold(SAT) == 0.6
    assert gate.threshold("sat-bbbbbb") == 0.25


def test_refine_ignores_window_below_threshold_plus_005(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    assert sg.SpeakerGate(_fake).refine(SAT, "ana", _pcm(2)) is False  # cos 0.0 < 0.30
    assert json.loads(path.read_text())["online"]["n"] == 0


def test_refine_unknown_person_is_false(env):
    (env / "m.onnx").write_bytes(b"x")
    assert sg.SpeakerGate(_fake).refine(SAT, "nobody", _pcm(1)) is False


async def _client(env):
    (env / "m.onnx").write_bytes(b"x")
    app = web.Application()
    sg.add_routes(app, sg.SpeakerGate(_fake))
    return TestClient(TestServer(app))


def _body(sat=SAT, pcm=None):
    return {"sat_id": sat, "pcm16_b64": base64.b64encode(pcm if pcm is not None else _pcm(1)).decode()}


async def test_route_refuses_non_localhost(env, monkeypatch):
    async with await _client(env) as c:
        r = await c.post("/v1/speaker_gate/score", json=_body())
        assert r.status == 200  # the test server connects from 127.0.0.1
    app = web.Application()
    sg.add_routes(app, sg.SpeakerGate(_fake))
    async with TestClient(TestServer(app)) as c:
        from aiohttp.web_request import BaseRequest
        monkeypatch.setattr(BaseRequest, "remote", property(lambda self: "192.0.2.7"))
        r = await c.post("/v1/speaker_gate/score", json=_body())
        assert r.status == 403


async def test_route_rejects_bad_sat_id_and_length(env):
    async with await _client(env) as c:
        assert (await c.post("/v1/speaker_gate/score", json=_body(sat="../x"))).status == 400
        assert (await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(1, 0.2)))).status == 400
        assert (await c.post("/v1/speaker_gate/score", json={"sat_id": SAT, "pcm16_b64": "!!"})).status == 400


async def test_score_route_rejects_more_than_3s(env):
    async with await _client(env) as c:
        r = await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(1, 3.5)))
        assert r.status == 400
        assert (await r.json())["error"] == "length"
        assert (await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(1, 3.0)))).status == 200


async def test_score_route_takes_the_reference_and_returns_the_vector(env):
    _profile(env, "ana", [1.0, 0.0])
    async with await _client(env) as c:
        body = _body(pcm=_pcm(9, 3.0)) | {"reference": [0.0, 1.0], "reference_threshold": 0.42}
        r = await c.post("/v1/speaker_gate/score", json=body)
        data = await r.json()
        assert r.status == 200 and data["person"] == "conversation" and data["vector"] == pytest.approx([0.0, 1.0])
        plain = await (await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(9, 3.0)))).json()
        assert plain["person"] == "ana" and "reference_score" not in plain


@pytest.mark.parametrize("bad", [
    {"reference": [0.0, 1.0]},                                    # no threshold
    {"reference": [0.0, 1.0], "reference_threshold": "x"},
    {"reference": [0.0, 1.0], "reference_threshold": 1.5},
    {"reference": [0.0, 1.0], "reference_threshold": float("nan")},
    {"reference": "abc", "reference_threshold": 0.42},
    {"reference": [0.0, "a"], "reference_threshold": 0.42},
    {"reference": [0.0] * 5000, "reference_threshold": 0.42},
    {"reference": [True, False], "reference_threshold": 0.42},
])
async def test_score_route_rejects_a_malformed_reference(env, bad):
    _profile(env, "ana", [1.0, 0.0])
    async with await _client(env) as c:
        r = await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(9, 3.0)) | bad)
        assert r.status == 400 and (await r.json())["error"] == "reference"


async def test_refine_route(env):
    _profile(env, "ana", [1.0, 0.0])
    async with await _client(env) as c:
        ok = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "ana", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert ok.status == 200 and (await ok.json())["updated"] is True
        bad = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "../x", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert bad.status == 400
        dots = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "..", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert dots.status == 400


def test_score_scores_a_short_turn_between_1_5_and_3_s(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(1, 2.0))
    assert r["available"] is True and r["best"] == "ana"
    assert r["scores"]["ana"] == pytest.approx(1.0)
    assert len(sg._windows(sg._pcm_to_floats(_pcm(1, 2.0)))) == 1


# ---- Task 5: calibration, enrollment loop, drift ----

import asyncio  # noqa: E402
import math  # noqa: E402
import logging  # noqa: E402
from friday_agent_core.notices import Outbox  # noqa: E402

H = int(sg.HOP_S * 16000)
W = int(sg.WIN_S * 16000)
NOW = 1_000_000.0


def _score_fake(model):
    # the first sample of a window is its score against the profile [1, 0]: cos = score
    return lambda s: [s[0], math.sqrt(max(0.0, 1 - s[0] ** 2))]


def _cal_samples(scores, rest=0.1):
    """Window k starts at k*HOP and its first sample is scores[k]; the rest is speech-level noise."""
    arr = [rest] * ((len(scores) - 1) * H + W)
    for k, s in enumerate(scores):
        arr[k * H] = s
    return arr


def _nearest(values, p):
    s = sorted(values)
    return s[math.ceil(p * len(s)) - 1]


def test_speech_window_is_rms_at_least_minus_50_dbfs():
    v = 10 ** (-50 / 20)
    assert sg._is_speech([v * 1.01] * 100) is True
    assert sg._is_speech([v * 0.99] * 100) is False
    assert sg._is_speech([0.0] * 100) is False
    assert sg._is_speech([]) is False


def test_nearest_rank_percentile():
    vals = [i / 100 for i in range(39)]
    assert sg._nearest_rank(vals, 0.95) == _nearest(vals, 0.95) == vals[37]


def test_calibrate_writes_threshold_from_ecapa_scores(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    scores = [0.2 + 0.005 * i for i in range(39)]  # ECAPA scale: the 95th percentile falls inside 0.15-0.60
    gate = sg.SpeakerGate(_score_fake)
    r = gate.calibrate(SAT, _cal_samples(scores))
    assert r["result"] == "stored" and r["reason"] is None
    assert r["old"] == 0.25 and r["windows"] == 39
    assert r["new"] == pytest.approx(_nearest(scores, 0.95))
    assert gate.threshold(SAT) == pytest.approx(_nearest(scores, 0.95))
    data = json.loads((env / "thresholds" / (SAT + ".json")).read_text())
    assert data["threshold"] == pytest.approx(_nearest(scores, 0.95))
    assert data["windows"] == 39 and "calibrated_at" in data


def test_calibrate_refuses_under_20_speech_windows(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_score_fake)
    r = gate.calibrate(SAT, _cal_samples([0.5] * 19))
    assert r["result"] == "refused" and r["reason"] == "too_few_speech_windows" and r["windows"] == 19
    assert gate.threshold(SAT) == 0.25
    assert not (env / "thresholds" / (SAT + ".json")).exists()


def test_calibrate_counts_only_speech_windows(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    # 25 windows in all, but 10 of them are silent (rest 0.0 and score 0.0): 15 speech windows, refused
    scores = [0.5] * 25
    samples = _cal_samples(scores, rest=0.1)
    for k in range(10):
        for i in range(k * H, k * H + W):
            samples[i] = 0.0
    r = sg.SpeakerGate(_score_fake).calibrate(SAT, samples)
    assert r["reason"] == "too_few_speech_windows" and r["windows"] < 20


def test_calibrate_refuses_out_of_range(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_score_fake)
    high = gate.calibrate(SAT, _cal_samples([0.7] * 39))
    low = gate.calibrate(SAT, _cal_samples([0.1] * 39))
    assert high["reason"] == "out_of_range" and low["reason"] == "out_of_range"
    assert gate.threshold(SAT) == 0.25


def test_calibrate_refuses_without_profiles(env):
    (env / "m.onnx").write_bytes(b"x")
    r = sg.SpeakerGate(_score_fake).calibrate(SAT, _cal_samples([0.5] * 39))
    assert r["result"] == "refused" and r["reason"] == "no_profiles"


def test_drift_lines_once_per_day_per_person(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0], online={"sum": [0.0, 200.0], "w": 1.0, "n": 1})
    gate = sg.SpeakerGate(_score_fake)
    state = {}
    lines = sg.drift_lines(gate, SAT, state, "2026-12-05")
    assert len(lines) == 1
    assert lines[0]["person"] == "ana" and lines[0]["online_n"] == 1 and lines[0]["threshold"] == 0.25
    assert lines[0]["cos"] == pytest.approx(0.5 ** 0.5, abs=1e-3)  # enroll [1,0] vs effective [0.707, 0.707]
    assert sg.drift_lines(gate, SAT, state, "2026-12-05") == []
    assert len(sg.drift_lines(gate, SAT, state, "2026-12-06")) == 1


async def test_enroll_loop_notices_only_on_people_change(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    t = [NOW]
    outbox = Outbox(str(env / "notices.json"), clock=lambda: t[0])
    gate = sg.SpeakerGate(_fake)
    state: dict = {}

    def take():
        items = outbox.due(t[0])
        outbox.sent([i["id"] for i in items])
        t[0] += 7200
        return [(i["kind"], i["data"]) for i in items]

    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    assert take() == [("profiles_changed", {"people": ["ana"], "device": SAT})]  # no room, no name: the id
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    assert take() == []  # nothing changed on disk
    _wav(root / SAT / "vozes" / "ana" / "atual" / "b.wav", 1)  # same people, new file: re-enrolled, no notice
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    assert take() == []
    _wav(root / SAT / "vozes" / "bia" / "atual" / "c.wav", 2)
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    assert take() == [("profiles_changed", {"people": ["ana", "bia"], "device": SAT})]


async def test_enroll_pass_skips_satellite_without_root_and_without_model(env):
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    gate = sg.SpeakerGate(_fake)
    await sg.enroll_pass(gate, outbox, [SAT], str(env / "missing"), {}, today="2026-12-05")
    assert outbox.due(NOW) == []
    (env / "m.onnx").write_bytes(b"x")
    _wav(env / "voices" / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    _profile(env, "ana", [1.0, 0.0])  # profile already on disk: no change, no notice
    await sg.enroll_pass(gate, outbox, [SAT], str(env / "voices"), {}, today="2026-12-05")
    assert outbox.due(NOW) == []


async def test_restart_keeps_online_refinement(env, tmp_path):
    """A restart must not re-enroll a satellite whose voices did not change: the profile growth would be wiped."""
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    # a stored vector of another recording, so that the first run is visible: it enrolls and starts the growth again
    _profile(env, "ana", [0.0, 1.0], online={"sum": [0.0, 5.0], "w": 5.0, "n": 5})
    stamp_file = tmp_path / "enroll_state.json"
    outbox = Outbox(str(tmp_path / "notices.json"), clock=lambda: NOW)
    gate = sg.SpeakerGate(_fake)
    # first run of the loop: the stamp is new, so the satellite is enrolled once and the stamp is kept on disk
    task = asyncio.create_task(sg.enroll_loop(gate, outbox, lambda: [SAT], every_s=3600,
                                              voices_root=str(root), stamp_file=str(stamp_file)))
    await asyncio.sleep(0.5)
    task.cancel()
    assert json.loads(stamp_file.read_text())[SAT]
    # the process restarts: same voices, so no re-enrollment and the profile growth survives
    data = json.loads((env / "enroll" / SAT / "ana.json").read_text())
    assert data["online"]["n"] == 0  # the first run did enroll (no online mean yet)
    data["online"] = {"sum": [0.0, 5.0], "w": 5.0, "n": 5}
    (env / "enroll" / SAT / "ana.json").write_text(json.dumps(data))
    task = asyncio.create_task(sg.enroll_loop(gate, outbox, lambda: [SAT], every_s=3600,
                                              voices_root=str(root), stamp_file=str(stamp_file)))
    await asyncio.sleep(0.5)
    task.cancel()
    assert json.loads((env / "enroll" / SAT / "ana.json").read_text())["online"]["n"] == 5


def _wav_parts(path: Path, parts: list):
    """A wav made of consecutive constant-level parts: [(seconds, level), ...]."""
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = []
    for seconds, level in parts:
        samples += [round(level * 32767)] * int(seconds * 16000)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(struct.pack("<%dh" % len(samples), *samples))


def test_enroll_uses_only_voiced_windows(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    # 6 s: 3 s at 0.1 (-20 dBFS) then 3 s of silence. Windows start at 0, 1.5 and 3.0 s; the 3.0 s one is all silence
    # and must be skipped (the 1.5 s one is half loud, about -23 dBFS, and counts).
    _wav_parts(root / SAT / "vozes" / "ana" / "atual" / "a.wav", [(3.0, 0.1), (3.0, 0.0)])
    calls = []
    gate = sg.SpeakerGate(lambda m: (lambda s: calls.append(1) or [1.0, 0.0]))
    assert gate.enroll(SAT, str(root)) == {"ana": 2}
    assert len(calls) == 2


def test_enroll_writes_no_profile_for_all_silence(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav_parts(root / SAT / "vozes" / "ana" / "atual" / "a.wav", [(3.0, 0.0)])
    _wav_parts(root / SAT / "vozes" / "bia" / "atual" / "b.wav", [(3.0, 0.1)])
    gate = sg.SpeakerGate(lambda m: (lambda s: [1.0, 0.0]))
    res = gate.enroll(SAT, str(root))
    assert res == {"bia": 1}  # ana has no voiced window: no result entry, no profile file, no crash
    assert not (env / "enroll" / SAT / "ana.json").exists()
    assert (env / "enroll" / SAT / "bia.json").exists()


@pytest.mark.parametrize("bruto, esperado", [
    (float("nan"), 0.25), (float("inf"), 0.25), (float("-inf"), 0.25),  # M10: NaN/inf = o limiar inicial
    (1.5, 0.60), (-1.0, 0.15), (0.4, 0.4),                              # ECAPA: fora de 0.15-0.60 é limitado
])
def test_clamps_follow_ecapa_range(env, bruto, esperado):
    d = env / "thresholds"
    d.mkdir(parents=True, exist_ok=True)
    (d / (SAT + ".json")).write_text(json.dumps({"threshold": bruto}))  # json grava NaN/Infinity sem reclamar
    assert sg.SpeakerGate(_fake).threshold(SAT) == pytest.approx(esperado)


def test_extractor_is_built_once_under_concurrent_first_use(env):
    # M2: o modelo é carregado uma vez, mesmo com pontuações concorrentes na primeira chamada
    import threading
    import time
    construidos = []

    def fabrica(model):
        construidos.append(model)
        time.sleep(0.05)  # uma carga lenta, como o CAM++ no Pi
        return lambda samples: [1.0, 0.0]

    gate = sg.SpeakerGate(fabrica)
    threads = [threading.Thread(target=gate._ext) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(construidos) == 1


def test_warm_loads_the_model_at_start_and_skips_it_without_the_model(env, monkeypatch):
    Path(sg.MODEL).write_bytes(b"x")  # o modelo existe: o aquecimento deve carregá-lo
    construidos = []

    def fabrica(model):
        construidos.append(model)
        return lambda samples: [1.0, 0.0]

    gate = sg.SpeakerGate(fabrica)
    gate.warm()
    assert len(construidos) == 1
    monkeypatch.setattr(sg, "MODEL", str(env / "sem-modelo.onnx"))
    outro = []
    sg.SpeakerGate(lambda model: outro.append(model) or (lambda s: [1.0, 0.0])).warm()
    assert outro == []


def test_enroll_falls_back_to_all_wavs_when_natural_files_have_no_voice(env):
    # 05/12 fix wave: a sessao file that is all silence must not drop the person when tentativas have voice
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    _wav_parts(atual / "sessao_01.wav", [(1.5, 0.0)])
    _wav(atual / "tentativa_01.wav", 9)
    seen: list = []
    assert sg.SpeakerGate(_recording(seen)).enroll(SAT, str(root)) == {"ana": 1}
    assert seen == [9]


def test_enroll_falls_back_when_natural_files_are_unreadable(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    atual.mkdir(parents=True)
    (atual / "sessao_01.wav").write_bytes(b"isto nao e um wav")
    _wav(atual / "tentativa_01.wav", 9)
    seen: list = []
    assert sg.SpeakerGate(_recording(seen)).enroll(SAT, str(root)) == {"ana": 1}
    assert seen == [9]


def test_enroll_writes_nothing_when_no_file_has_voice(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    _wav_parts(atual / "sessao_01.wav", [(1.5, 0.0)])
    _wav_parts(atual / "tentativa_01.wav", [(1.5, 0.0)])
    assert sg.SpeakerGate(lambda m: (lambda s: [1.0, 0.0])).enroll(SAT, str(root)) == {}
    assert not (env / "enroll" / SAT / "ana.json").exists()


# --- v0.5.0: ECAPA (Task 11) ---------------------------------------------------------------------------------------

def _ecapa_fake(model):
    """192-d vectors: marker 1 -> e0, 2 -> e1."""
    def run(samples):
        v = [0.0] * 192
        v[round(samples[0] * 32768) - 1] = 1.0
        return v
    return run


def test_refine_updates_online_mean_with_ecapa_vectors(env):
    (env / "m.onnx").write_bytes(b"x")
    anchor = [1.0] + [0.0] * 191
    path = _profile(env, "ana", anchor)
    gate = sg.SpeakerGate(_ecapa_fake)
    assert gate.refine(SAT, "ana", _pcm(1)) is True
    data = json.loads(path.read_text())
    assert data["online"]["n"] == 1 and len(data["online"]["sum"]) == 192
    assert gate.refine(SAT, "ana", _pcm(2)) is False  # orthogonal: below 0.25 + 0.05


def test_profile_of_another_model_is_never_compared(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "old", [1.0] * 512)          # a CAM++ leftover
    _profile(env, "ana", [1.0] + [0.0] * 191)
    r = sg.SpeakerGate(_ecapa_fake).score(SAT, _pcm(1))
    assert set(r["scores"]) == {"ana"}


def test_without_marker_campp_model_and_values_stay(env):
    (env / "model.json").unlink()
    (env / "campp.onnx").write_bytes(b"x")
    loaded = []
    gate = sg.SpeakerGate(lambda m: loaded.append(m) or (lambda s: [1.0, 0.0]))
    assert gate.available and gate.threshold(SAT) == 0.47
    gate._ext()
    assert loaded == [str(env / "campp.onnx")]


def _campp_state(env, sha_ok=True, monkeypatch=None):
    """A CAM++ install: model, profiles on two satellites, a threshold, stamps; the ECAPA model with its hash."""
    (env / "model.json").unlink()
    (env / "campp.onnx").write_bytes(b"campp")
    _profile(env, "ana", [1.0, 0.0])
    other = env / "enroll" / "sat-bbbbbb"
    other.mkdir(parents=True)
    (other / "bia.json").write_text(json.dumps({"vector": [0.0, 1.0]}))
    (env / "thresholds").mkdir()
    (env / "thresholds" / (SAT + ".json")).write_text(json.dumps({"threshold": 0.5}))
    (env / "enroll_state.json").write_text(json.dumps({SAT: "x"}))
    (env / "m.onnx").write_bytes(b"ecapa")
    if monkeypatch is not None:
        import hashlib
        monkeypatch.setattr(sg, "MODEL_SHA256", hashlib.sha256(b"ecapa" if sha_ok else b"other").hexdigest())
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "sessao.wav", 1)
    return root


@pytest.fixture
def mig(tmp_path, monkeypatch):
    base = tmp_path / "state" / "speaker-gate"
    base.mkdir(parents=True)
    for name, val in (("BASE", base), ("MODEL", base / "m.onnx"), ("CAMPP_MODEL", base / "campp.onnx"),
                      ("MARKER", base / "model.json"), ("STAMP_FILE", base / "enroll_state.json"),
                      ("ENROLL_DIR", base / "enroll"), ("THRESH_DIR", base / "thresholds")):
        monkeypatch.setattr(sg, name, str(val))
    (base / "model.json").write_text("{}")
    return base


def _migrate(base, **kw):
    return sg.migrate_from_campp([SAT], voices_root=str(base / "voices"), today="20261215",
                                 gate=sg.SpeakerGate(_ecapa_fake, model="ecapa"), **kw)


def test_migration_backs_up_and_verifies_before_changing(mig, monkeypatch):
    _campp_state(mig, monkeypatch=monkeypatch)
    before = {p.relative_to(mig): p.read_bytes() for p in mig.rglob("*") if p.is_file()}
    order = []
    real_copy, real_replace = sg.shutil.copytree, sg.os.replace
    monkeypatch.setattr(sg.shutil, "copytree", lambda *a, **k: order.append("backup") or real_copy(*a, **k))
    monkeypatch.setattr(sg.os, "replace", lambda *a: order.append("change") or real_replace(*a))
    assert _migrate(mig) == "migrated"
    assert order[0] == "backup"
    backup = mig.parent / "speaker-gate-backup-campp-20261215"
    assert {p.relative_to(backup): p.read_bytes() for p in backup.rglob("*") if p.is_file()} == before
    assert json.loads((mig / "model.json").read_text()) == {"model": "ecapa"}
    assert len(json.loads((mig / "enroll" / SAT / "ana.json").read_text())["vector"]) == 192
    assert not (mig / "enroll" / "sat-bbbbbb" / "bia.json").exists()   # every CAM++ profile goes
    assert not (mig / "enroll_state.json").exists()                     # the loop enrols every satellite again


def test_migration_aborts_and_keeps_campp_if_backup_fails(mig, monkeypatch):
    _campp_state(mig, monkeypatch=monkeypatch)
    real_sha = sg._sha_file
    monkeypatch.setattr(sg, "_sha_file", lambda p: "bad" if "backup" in p else real_sha(p))  # a copy that differs
    assert _migrate(mig) == "backup_failed"
    assert (mig / "thresholds" / (SAT + ".json")).exists()
    assert json.loads((mig / "enroll" / SAT / "ana.json").read_text())["vector"] == [1.0, 0.0]
    assert sg.active_model() == "campp"
    assert (mig.parent / "speaker-gate-backup-campp-20261215").is_dir()  # never deleted
    monkeypatch.setattr(sg.shutil, "copytree", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert _migrate(mig) == "backup_failed" and sg.active_model() == "campp"


def test_migration_keeps_campp_without_a_good_ecapa_model(mig, monkeypatch):
    _campp_state(mig, sha_ok=False, monkeypatch=monkeypatch)
    assert _migrate(mig) == "no_model"
    assert not list(mig.parent.glob("speaker-gate-backup-campp-*")) and sg.active_model() == "campp"


def test_migration_moves_campp_thresholds_aside(mig, monkeypatch):
    _campp_state(mig, monkeypatch=monkeypatch)
    _migrate(mig)
    assert not (mig / "thresholds" / (SAT + ".json")).exists()
    assert json.loads((mig / "thresholds" / (SAT + ".campp")).read_text()) == {"threshold": 0.5}
    assert sg.SpeakerGate(_ecapa_fake).threshold(SAT) == 0.25


def test_migration_runs_once(mig, monkeypatch):
    _campp_state(mig, monkeypatch=monkeypatch)
    assert _migrate(mig) == "migrated"
    assert _migrate(mig) == "done"
    assert len(list(mig.parent.glob("speaker-gate-backup-campp-*"))) == 1


async def test_enroll_pass_enrols_again_after_a_migration(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    state = {}
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    gate = sg.SpeakerGate(_fake)
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state)
    (env / "enroll" / SAT / "ana.json").unlink()
    sg._migration_gen[0] += 1
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state)
    assert (env / "enroll" / SAT / "ana.json").exists()


def test_model_hash_matches_the_vault_manifest():
    manifest = json.loads((Path(__file__).resolve().parents[2] / "vault" / "manifest.json").read_text())
    assert manifest["files"]["server/models/ecapa_voxceleb.onnx"]["sha256"] == sg.MODEL_SHA256


# --- v0.5.0: profile growth with a strong anchor (owner, 15/12) ----------------------------------------------------

def _vec_fake(table):
    """marker -> vector, so a test can put any window anywhere."""
    return lambda model: (lambda samples: table[round(samples[0] * 32768)])


def test_refine_adds_weighted_window_to_anchor_200(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [2.0, 0.0])  # a raw enrolment mean: e is its unit vector
    gate = sg.SpeakerGate(_vec_fake({1: [1.0, 0.0]}))
    assert gate.refine(SAT, "ana", _pcm(1)) is True  # score 1.0: weight clip((1 - 0.30) / 0.10) = 1
    on = json.loads(path.read_text())["online"]
    assert on["sum"] == pytest.approx([1.0, 0.0]) and on["w"] == pytest.approx(1.0) and on["n"] == 1
    assert json.loads(path.read_text())["vector"] == pytest.approx([2.0, 0.0])  # the anchor never changes


def test_effective_profile_is_normalised_200_anchor_plus_sum(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [3.0, 0.0], online={"sum": [0.0, 50.0], "w": 50.0, "n": 50})
    r = sg.SpeakerGate(_vec_fake({2: [0.0, 1.0]})).score(SAT, _pcm(2))
    assert r["scores"]["ana"] == pytest.approx(50 / (200 ** 2 + 50 ** 2) ** 0.5)


@pytest.mark.parametrize("score, weight", [(0.30, 0.1), (0.31, 0.1), (0.35, 0.5), (0.40, 1.0), (0.9, 1.0)])
def test_growth_weight_clips_between_01_and_1(score, weight):
    assert sg.growth_weight(score, 0.25) == pytest.approx(weight)


def test_refine_skips_window_below_threshold_plus_005(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    s = 0.29  # threshold 0.25 + 0.05 = 0.30
    gate = sg.SpeakerGate(_vec_fake({1: [s, (1 - s * s) ** 0.5]}))
    assert gate.refine(SAT, "ana", _pcm(1)) is False
    assert json.loads(path.read_text())["online"] == {"mean": None, "n": 0}


def test_refine_skips_window_that_would_take_profile_under_095_of_anchor(env):
    (env / "m.onnx").write_bytes(b"x")
    # profile at the edge: norm(200*[1,0] + [0,65.7]) has cos 0.95007 to the anchor
    path = _profile(env, "ana", [1.0, 0.0], online={"sum": [0.0, 65.7], "w": 65.7, "n": 65})
    gate = sg.SpeakerGate(_vec_fake({2: [0.0, 1.0], 1: [1.0, 0.0]}))
    # [0,1] scores 0.312 (passes the margin, weight 0.12) but would take the profile to cos 0.9499: skipped
    assert gate.refine(SAT, "ana", _pcm(2)) is False
    assert json.loads(path.read_text())["online"]["n"] == 65
    # a window on the anchor pulls the profile back: accepted
    assert gate.refine(SAT, "ana", _pcm(1)) is True
    assert json.loads(path.read_text())["online"]["n"] == 66


def test_effective_profile_never_under_095_of_anchor_after_many_windows(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_vec_fake({1: [0.7, 0.71414]}))  # same off-anchor window, again and again
    for _ in range(400):
        gate.refine(SAT, "ana", _pcm(1))
    prof = json.loads(path.read_text())
    assert sg._cos(prof["vector"], sg._effective(prof)) >= 0.95


@pytest.mark.parametrize("online", [{"mean": None, "n": 0}, {"mean": [0.0, 1.0], "n": 7}, None, {}])
def test_old_online_state_counts_as_empty(env, online):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    data = json.loads(path.read_text())
    data["online"] = online
    path.write_text(json.dumps(data))
    gate = sg.SpeakerGate(_vec_fake({2: [0.0, 1.0], 1: [1.0, 0.0]}))
    assert gate.score(SAT, _pcm(2))["scores"]["ana"] == pytest.approx(0.0, abs=1e-6)  # old mean ignored
    assert gate.refine(SAT, "ana", _pcm(1)) is True
    on = json.loads(path.read_text())["online"]
    assert on["n"] == 1 and on["sum"] == pytest.approx([1.0, 0.0]) and "mean" not in on


# --- v0.5.0: enrolment uses speech only (owner, 15/12) -------------------------------------------------------------

def test_enroll_keeps_only_windows_with_half_speech_when_a_vad_is_given(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "sessao_01.wav", 1, seconds=6.0)  # windows at 0, 1.5, 3.0 s
    fractions = iter([0.5, 0.49, 0.9])
    gate = sg.SpeakerGate(lambda m: (lambda s: [1.0, 0.0]), speech_fraction=lambda w: next(fractions))
    assert gate.enroll(SAT, str(root)) == {"ana": 2}


def test_enroll_fallback_also_needs_half_speech(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    atual = root / SAT / "vozes" / "ana" / "atual"
    _wav(atual / "sessao_01.wav", 1)
    _wav(atual / "tentativa_01.wav", 9)
    seen: list = []
    frac = {1: 0.1, 9: 0.8}
    gate = sg.SpeakerGate(_recording(seen), speech_fraction=lambda w: frac[round(w[0] * 32768)])
    assert gate.enroll(SAT, str(root)) == {"ana": 1}
    assert seen == [9]  # the natural file has no half-speech window: the tentativa enrols ana


def test_enroll_without_vad_keeps_todays_rms_rule(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "sessao_01.wav", 1)
    assert sg.SpeakerGate(_vec_fake({1: [1.0, 0.0]})).enroll(SAT, str(root)) == {"ana": 1}


# --- v0.5.0: calibration keeps the TV vectors (owner, 15/12) -------------------------------------------------------

def _cal_files(env):
    d = env / "calibration" / SAT
    return sorted(d.glob("*.json")) if d.is_dir() else []


def test_calibrate_keeps_tv_vectors_with_date_and_no_audio(env, monkeypatch):
    (env / "m.onnx").write_bytes(b"x")
    monkeypatch.setattr(sg, "CAL_DIR", str(env / "calibration"))
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_score_fake).calibrate(SAT, _cal_samples([0.2] * 30))
    assert r["result"] == "stored"
    files = _cal_files(env)
    assert len(files) == 1
    data = json.loads(files[0].read_text())
    assert data["model"] == "ecapa" and data["dim"] == 2 and len(data["vectors"]) == 30
    assert data["created"] and data["threshold"] == pytest.approx(r["new"])
    assert set(data) == {"created", "model", "dim", "vectors", "threshold", "result"}  # vectors only, never samples
    assert all(isinstance(x, float) for v in data["vectors"] for x in v)


def test_calibrate_keeps_vectors_also_when_out_of_range(env, monkeypatch):
    (env / "m.onnx").write_bytes(b"x")
    monkeypatch.setattr(sg, "CAL_DIR", str(env / "calibration"))
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_score_fake).calibrate(SAT, _cal_samples([0.9] * 30))
    assert r["result"] == "refused" and r["reason"] == "out_of_range"
    data = json.loads(_cal_files(env)[0].read_text())
    assert data["result"] == "out_of_range" and data["threshold"] is None and len(data["vectors"]) == 30


def test_calibrate_keeps_nothing_under_20_speech_windows(env, monkeypatch):
    (env / "m.onnx").write_bytes(b"x")
    monkeypatch.setattr(sg, "CAL_DIR", str(env / "calibration"))
    _profile(env, "ana", [1.0, 0.0])
    sg.SpeakerGate(_score_fake).calibrate(SAT, _cal_samples([0.2] * 10))
    assert _cal_files(env) == []


def test_calibration_vectors_keep_the_last_ten(env, monkeypatch):
    (env / "m.onnx").write_bytes(b"x")
    monkeypatch.setattr(sg, "CAL_DIR", str(env / "calibration"))
    _profile(env, "ana", [1.0, 0.0])
    d = env / "calibration" / SAT
    d.mkdir(parents=True)
    for k in range(12):
        (d / ("2026120%d-0000%02d.json" % (1, k))).write_text("{}")
    sg.SpeakerGate(_score_fake).calibrate(SAT, _cal_samples([0.2] * 30))
    files = _cal_files(env)
    assert len(files) == sg.CAL_KEEP == 10
    assert files[0].name == "20261201-000003.json"  # the oldest are deleted first


# --- v0.5.0: decision log (owner, 15/12) ---------------------------------------------------------------------------

def _decisions(env):
    p = env / "voice-decisions" / "decisions.ndjson"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_calibration_writes_a_decision(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_score_fake)
    r = gate.calibrate(SAT, _cal_samples([0.2] * 30))
    gate.calibrate(SAT, _cal_samples([0.9] * 30))
    rows = _decisions(env)
    assert [(d["process"], d["applied"], d["reason"]) for d in rows] == [
        ("gate_threshold", True, "calibration"), ("gate_threshold", False, "out_of_range")]
    assert rows[0]["old"] == 0.25 and rows[0]["new"] == pytest.approx(r["new"])
    assert rows[0]["measures"] == {"windows": 30, "percentile": 0.95, "profiles": 1}


async def test_enroll_pass_logs_enrolment_and_daily_growth(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    gate = sg.SpeakerGate(_fake)
    state: dict = {}
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-05")
    await sg.enroll_pass(gate, outbox, [SAT], str(root), state, today="2026-12-06")
    rows = _decisions(env)
    assert [d["process"] for d in rows] == ["enrolment", "profile_growth", "profile_growth"]
    assert rows[0]["new"] == 1 and rows[0]["measures"] == {"profiles": 1, "windows": 1}
    g = rows[1]
    assert g["sat"] == SAT and g["new"] == 0 and g["measures"] == {"profiles": 1, "min_cos_to_enrolment": 1.0}
    assert all("vector" not in json.dumps(d) for d in rows)


async def test_enroll_pass_runs_the_watchdog_once_a_day(env, monkeypatch):
    (env / "m.onnx").write_bytes(b"x")
    calls = []
    from friday_server_agent import voice_decisions  # noqa: PLC0415
    monkeypatch.setattr(voice_decisions, "watchdog", lambda outbox, now=None: calls.append(1) or [])
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    state: dict = {}
    for day in ("2026-12-05", "2026-12-05", "2026-12-06"):
        await sg.enroll_pass(sg.SpeakerGate(_fake), outbox, [], str(env / "voices"), state, today=day)
    assert len(calls) == 2


# ---- refine and collect never take the threads that `score` needs (Task 17, 17/12) -------------------------------------
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402


def _slow_on_marker_7(delay):
    def factory(model):
        fast = _fake(model)

        def run(samples):
            if round(samples[0] * 32768) == 7:  # only the windows of the flood are slow
                time.sleep(delay)
                return [1.0, 0.0]
            return fast(samples)
        return run
    return factory


async def _score_time_during(env, flood, n=20, delay=0.15):
    """Seconds a score call takes while `n` `flood` requests are in flight (the slow windows take `delay` s each)."""
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    # the agent's loop has asyncio's default pool: min(32, cpus + 4) = 8 threads on the VM; the test runner's is larger
    # (set_default_executor is blocked by the Home Assistant test loop, so the attribute is assigned)
    asyncio.get_running_loop()._default_executor = ThreadPoolExecutor(max_workers=8)
    app = web.Application()
    gate = sg.SpeakerGate(_slow_on_marker_7(delay))
    sg.add_routes(app, gate)
    async with TestClient(TestServer(app)) as c:
        tasks = [asyncio.ensure_future(flood(c)) for _ in range(n)]
        await asyncio.sleep(0.3)  # the flood has taken whatever threads it can
        t0 = time.monotonic()
        r = await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(1)))
        took = time.monotonic() - t0
        assert r.status == 200 and (await r.json())["best"] == "ana"
        await asyncio.gather(*tasks)
    return took


async def test_score_answers_within_its_deadline_while_refines_flood_the_agent(env):
    body = {"sat_id": SAT, "person": "ana", "pcm16_b64": base64.b64encode(_pcm(7)).decode()}

    async def refine(c):
        return await c.post("/v1/speaker_gate/refine", json=body)

    assert await _score_time_during(env, refine) < 0.5  # PRAZO_S of the gateway is 1.0 s


async def test_score_answers_within_its_deadline_while_collects_flood_the_agent(env, monkeypatch):
    from friday_server_agent import learned_voices  # noqa: PLC0415
    monkeypatch.setattr(learned_voices, "collect_turn", lambda *a, **k: "stored")
    body = {"sat_id": SAT, "conversation": "voz-20261217-101010", "day": "2026-12-17",
            "turns": [{"pcm16_b64": base64.b64encode(
                struct.pack("<24000h", *([7] + [3277] * 23999))).decode()}] * 6}  # voice level: each window is embedded

    async def collect(c):
        return await c.post("/v1/speaker_gate/collect", json=body)

    assert await _score_time_during(env, collect, n=16, delay=0.05) < 0.25  # 16 requests x 6 slow windows


# ---- one identity for the enrolments of the same person (Task 10, owner 22/12) ---------------------------------------

def _at(cos: float) -> list:
    """A unit vector at cosine `cos` from [1, 0]."""
    return [cos, math.sqrt(1 - cos * cos)]


def test_same_person_threshold_is_070():
    assert sg.SAME_PERSON_COS == 0.70


def test_identities_two_enrolments_at_084_are_one_person():
    assert sg.identities({"ana_2": {"vector": [1.0, 0.0]}, "ana": {"vector": _at(0.84)}}) == {"ana": "ana", "ana_2": "ana"}


def test_identities_at_069_are_two_people():
    assert sg.identities({"ana": {"vector": [1.0, 0.0]}, "ana_2": {"vector": _at(0.69)}}) == {"ana": "ana", "ana_2": "ana_2"}


def test_identities_exactly_070_is_one_person():
    assert sg.identities({"ana": {"vector": [1.0, 0.0]}, "ana_2": {"vector": _at(0.70)}}) == {"ana": "ana", "ana_2": "ana"}


def test_identities_join_through_a_common_member():
    # A-C is 0.5 (60 degrees); B is 0.8 from each of them. Not a pair of 0.8: a chain through B.
    a = [1.0, 0.0, 0.0]
    c = [0.5, math.sqrt(3) / 2, 0.0]
    y = (0.8 - 0.5 * 0.8) * 2 / math.sqrt(3)  # B.C = 0.8
    b = [0.8, y, math.sqrt(1 - 0.64 - y * y)]
    ids = sg.identities({"ana": {"vector": a}, "ana_2": {"vector": c}, "bruno": {"vector": b}})
    dot = lambda u, v: sum(x * z for x, z in zip(u, v))
    assert dot(a, c) == pytest.approx(0.5) and dot(a, b) == pytest.approx(0.8) and dot(b, c) == pytest.approx(0.8)
    assert ids == {"ana": "ana", "ana_2": "ana", "bruno": "ana"}


def test_identity_compares_the_enrolment_not_its_growth():
    # Two enrolments at 0.50 are two people. The growth of both moves their effective profiles to 0.87, over 0.70,
    # but the identity compares the enrolment vectors only (owner, 22/12).
    growth = {"sum": [100.0, 100 * math.sqrt(3)], "w": 2.0, "n": 20}
    ana = {"vector": [1.0, 0.0], "online": dict(growth)}
    ana_2 = {"vector": _at(0.50), "online": dict(growth)}
    enrolment = sg._exact_cos(ana["vector"], ana_2["vector"])
    assert enrolment == pytest.approx(0.50) and enrolment < 0.70
    effective = sg._cos(sg._effective(ana), sg._effective(ana_2))
    assert effective == pytest.approx(0.866, abs=1e-3) and effective >= 0.70
    assert sg.identities({"ana": ana, "ana_2": ana_2}) == {"ana": "ana", "ana_2": "ana_2"}


def test_identities_vectors_of_different_length_never_join():
    assert sg.identities({"ana": {"vector": [1.0, 0.0]}, "ana_2": {"vector": [1.0, 0.0, 0.0]}}) == {"ana": "ana", "ana_2": "ana_2"}


def test_identities_one_profile_is_its_own_identity():
    assert sg.identities({"ana_2": {"vector": [1.0, 0.0]}}) == {"ana_2": "ana_2"}


def test_identities_none_is_empty():
    assert sg.identities({}) == {}


def test_identities_never_raise_on_zero_or_invalid_vectors():
    profiles = {"ana": {"vector": [1.0, 0.0]}, "bia": {"vector": [0.0, 0.0]}, "cris": {"vector": None},
                "dani": {"vector": ["x", 1.0]}, "elo": {"vector": [float("nan"), 1.0]}}
    assert sg.identities(profiles) == {"ana": "ana", "bia": "bia", "cris": "cris", "dani": "dani", "elo": "elo"}


def test_score_identity_is_the_group_of_the_second_enrolment(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    _profile(env, "ana_2", _at(0.84))
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(2, 3.0))  # window [0, 1]: ana 0.0, ana_2 0.5426
    assert r["best"] == "ana_2" and r["person"] == "ana_2"
    assert r["score"] == pytest.approx(math.sqrt(1 - 0.84 ** 2)) and r["scores"]["ana"] == pytest.approx(0.0)
    assert r["threshold"] == 0.25 and r["vector"] == pytest.approx([0.0, 1.0])
    assert r["identity"] == "ana" and type(r["identity"]) is str


def test_score_identity_is_none_when_a_learned_voice_wins(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [0.0, 1.0])
    _profile(env, "ana_2", [0.0, 1.0])
    lv_dir = env / "learned" / SAT
    lv_dir.mkdir(parents=True)
    (lv_dir / "voz_1.json").write_text(json.dumps({"vector": [1.0, 0.0]}))
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(1, 3.0))  # window [1, 0]: voz_1 1.0, the enrolments 0.0
    assert r["best"] == "voz_1" and r["person"] == "voz_1" and r["identity"] is None


def test_score_identity_is_none_when_the_reference_accepts(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    _profile(env, "ana_2", [0.84, -math.sqrt(1 - 0.84 ** 2)])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0), reference=[0.0, 1.0], reference_threshold=0.42)
    assert r["best"] == "ana" and r["person"] == "conversation" and r["identity"] is None


def test_score_identity_is_none_without_a_profile_or_a_model(env):
    assert sg.SpeakerGate(_fake).score(SAT, _pcm(1)) == {"available": False}
    (env / "m.onnx").write_bytes(b"x")
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(9, 3.0))
    assert r["best"] is None and r["identity"] is None


async def test_score_route_sends_the_identity(env):
    _profile(env, "ana", [1.0, 0.0])
    _profile(env, "ana_2", _at(0.84))
    async with await _client(env) as c:
        data = await (await c.post("/v1/speaker_gate/score", json=_body(pcm=_pcm(2, 3.0)))).json()
    assert data["person"] == "ana_2" and data["identity"] == "ana"


def test_enroll_keeps_growth_of_a_person_who_did_not_record_again(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    gate = sg.SpeakerGate(_fake)
    gate.enroll(SAT, str(root))
    path = env / "enroll" / SAT / "ana.json"
    data = json.loads(path.read_text())
    data["online"] = {"sum": [0.0, 5.0], "w": 5.0, "n": 5}
    path.write_text(json.dumps(data))
    _wav(root / SAT / "vozes" / "bia" / "atual" / "b.wav", 2)
    gate.enroll(SAT, str(root))
    assert json.loads(path.read_text())["online"] == {"sum": [0.0, 5.0], "w": 5.0, "n": 5}
    assert json.loads((env / "enroll" / SAT / "bia.json").read_text())["online"]["n"] == 0


def test_enroll_starts_growth_again_for_a_new_recording(env):
    (env / "m.onnx").write_bytes(b"x")
    root = env / "voices"
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 1)
    gate = sg.SpeakerGate(_fake)
    gate.enroll(SAT, str(root))
    path = env / "enroll" / SAT / "ana.json"
    data = json.loads(path.read_text())
    data["online"] = {"sum": [0.0, 5.0], "w": 5.0, "n": 5}
    path.write_text(json.dumps(data))
    _wav(root / SAT / "vozes" / "ana" / "atual" / "a.wav", 2)
    gate.enroll(SAT, str(root))
    assert json.loads(path.read_text())["online"] == {"mean": None, "n": 0}
