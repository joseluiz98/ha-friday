"""Speaker gate backend (spec 2026-11-26-two-beam-listening D7; CAM++ and profiles from the TV-proof spec).

The extractor is always a fake, so the tests never load the real model.
"""
import base64
import json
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
        w.writeframes(struct.pack("<%dh" % n, *([marker] + [0] * (n - 1))))


def _fake(model):
    table = {1: [1.0, 0.0], 2: [0.0, 1.0], 9: [0.0, 5.0]}
    return lambda samples: table[round(samples[0] * 32768)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "MODEL", str(tmp_path / "m.onnx"))
    monkeypatch.setattr(sg, "ENROLL_DIR", str(tmp_path / "enroll"))
    monkeypatch.setattr(sg, "THRESH_DIR", str(tmp_path / "thresholds"))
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


def test_score_returns_threshold_default_047(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    assert sg.SpeakerGate(_fake).score(SAT, _pcm(1, 3.0))["threshold"] == 0.47


def test_threshold_reads_per_satellite_file(env):
    d = env / "thresholds"
    d.mkdir()
    (d / (SAT + ".json")).write_text(json.dumps({"threshold": 0.6, "calibrated_at": "x", "windows": 10}))
    gate = sg.SpeakerGate(_fake)
    assert gate.threshold(SAT) == 0.6
    assert gate.threshold("sat-bbbbbb") == 0.47


def test_refine_ignores_window_below_threshold_plus_005(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    assert sg.SpeakerGate(_fake).refine(SAT, "ana", _pcm(2)) is False  # cos 0.0 < 0.52
    assert json.loads(path.read_text())["online"]["n"] == 0


def test_refine_moves_profile_but_keeps_enroll_anchor(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0])
    gate = sg.SpeakerGate(_fake)
    assert gate.refine(SAT, "ana", _pcm(1)) is True  # cos 1.0 >= 0.52
    data = json.loads(path.read_text())
    assert data["vector"] == pytest.approx([1.0, 0.0])
    assert data["online"]["n"] == 1
    assert data["online"]["mean"] == pytest.approx([1.0, 0.0])
    assert gate.score(SAT, _pcm(1))["scores"]["ana"] == pytest.approx(1.0)


def test_refine_running_mean_and_cap(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0], online={"mean": [1.0, 0.0], "n": 199})
    gate = sg.SpeakerGate(_fake)
    # online mean [1,0] n=199 + window [1,0] (score 1.0): n goes to the cap of 200, mean stays [1,0]
    assert gate.refine(SAT, "ana", _pcm(1)) is True
    data = json.loads(path.read_text())
    assert data["online"]["n"] == 200
    assert data["online"]["mean"] == pytest.approx([1.0, 0.0])
    # at the cap the update is exponential (alpha 1/200): n stays 200
    assert gate.refine(SAT, "ana", _pcm(1)) is True
    assert json.loads(path.read_text())["online"]["n"] == 200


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


async def test_refine_route(env):
    _profile(env, "ana", [1.0, 0.0])
    async with await _client(env) as c:
        ok = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "ana", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert ok.status == 200 and (await ok.json())["updated"] is True
        bad = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "../x", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert bad.status == 400
        dots = await c.post("/v1/speaker_gate/refine", json={"sat_id": SAT, "person": "..", "pcm16_b64": base64.b64encode(_pcm(1)).decode()})
        assert dots.status == 400


def test_score_uses_online_mean_when_it_differs_from_enroll(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0], online={"mean": [0.0, 1.0], "n": 1})
    # effective vector = norm([1,0] + [0,1]) = [0.707, 0.707]; window [0,1] -> cos 0.707
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(2))
    assert r["scores"]["ana"] == pytest.approx(0.5 ** 0.5)


def test_refine_running_mean_is_exact_below_cap(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0], online={"mean": [0.0, 1.0], "n": 1})
    # window [1,0] scores 0.707 vs the effective vector (>= 0.52): running mean (1*[0,1] + [1,0]) / 2
    assert sg.SpeakerGate(_fake).refine(SAT, "ana", _pcm(1)) is True
    data = json.loads(path.read_text())
    assert data["online"]["n"] == 2
    assert data["online"]["mean"] == pytest.approx([0.5, 0.5])
    assert data["vector"] == pytest.approx([1.0, 0.0])


def test_refine_exponential_value_at_cap(env):
    (env / "m.onnx").write_bytes(b"x")
    path = _profile(env, "ana", [1.0, 0.0], online={"mean": [0.0, 1.0], "n": 200})
    assert sg.SpeakerGate(_fake).refine(SAT, "ana", _pcm(1)) is True
    data = json.loads(path.read_text())
    # alpha = 1/200: [0,1]*(199/200) + [1,0]*(1/200) = [0.005, 0.995]
    assert data["online"]["n"] == 200
    assert data["online"]["mean"] == pytest.approx([0.005, 0.995])


def test_score_scores_a_short_turn_between_1_5_and_3_s(env):
    (env / "m.onnx").write_bytes(b"x")
    _profile(env, "ana", [1.0, 0.0])
    r = sg.SpeakerGate(_fake).score(SAT, _pcm(1, 2.0))
    assert r["available"] is True and r["best"] == "ana"
    assert r["scores"]["ana"] == pytest.approx(1.0)
    assert len(sg._windows(sg._pcm_to_floats(_pcm(1, 2.0)))) == 1
