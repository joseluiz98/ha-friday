"""Server agent: calibration route, fail-open route, notice drain, notice event descriptor (TV-proof spec, Task 5)."""
import asyncio
import base64
import io
import json
import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from aiohttp.web_request import BaseRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_agent_core.notices import KINDS, Outbox  # noqa: E402
from friday_server_agent import __main__ as m  # noqa: E402
from friday_server_agent import collectors as c  # noqa: E402
from friday_server_agent import speaker_gate as sg  # noqa: E402
from friday_server_agent.ota import notify as nt  # noqa: E402

SAT = "sat-aaaaaa"
NOW = 1_000_000.0
H = int(sg.HOP_S * 16000)
W = int(sg.WIN_S * 16000)


class FakeCore:
    def __init__(self, connected=True):
        self._connected = connected
        self.events = []

    def connected(self):
        return self._connected

    async def push_event(self, key, event_type, data):
        self.events.append((key, event_type, data))


def _score_fake(model):
    return lambda s: [s[0], math.sqrt(max(0.0, 1 - s[0] ** 2))]


def _cal_wav(scores, rest=0.1):
    arr = [rest] * ((len(scores) - 1) * H + W)
    for k, s in enumerate(scores):
        arr[k * H] = s
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(struct.pack("<%dh" % len(arr), *[max(-32768, min(32767, round(x * 32768))) for x in arr]))
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "MODEL", str(tmp_path / "m.onnx"))
    monkeypatch.setattr(sg, "ENROLL_DIR", str(tmp_path / "enroll"))
    monkeypatch.setattr(sg, "THRESH_DIR", str(tmp_path / "thresholds"))
    monkeypatch.setattr(sg, "MARKER", str(tmp_path / "model.json"))
    (tmp_path / "model.json").write_text('{"model": "ecapa"}')  # v0.5.0: ECAPA is the model
    (tmp_path / "m.onnx").write_bytes(b"x")
    d = tmp_path / "enroll" / SAT
    d.mkdir(parents=True)
    (d / "ana.json").write_text(json.dumps({"dim": 2, "vector": [1.0, 0.0], "online": {"mean": None, "n": 0}, "source_mtime": 0}))
    return tmp_path


def _app(env, check=lambda s, t: s == SAT and t == "good"):
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    app = web.Application()
    sg.add_routes(app, sg.SpeakerGate(_score_fake), outbox=outbox, check=check)
    return app, outbox


def test_notice_event_descriptor_lists_every_kind():
    caps = {d["key"]: d for d in c.capabilities(False)}
    assert caps["notice"]["platform"] == "event"
    assert caps["notice"]["event_types"] == list(KINDS)


async def test_fail_open_route_adds_notice_and_is_loopback_only(env, monkeypatch):
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        r = await cl.post("/v1/speaker_gate/fail_open", json={"sat_id": SAT, "state": "start", "since": "21:10", "reason": "x"})
        assert r.status == 200
        items = outbox.due(NOW)
        assert [i["kind"] for i in items] == ["voice_gate_fail_open"]
        assert "21:10" in items[0]["message"]
        assert (await cl.post("/v1/speaker_gate/fail_open", json={"sat_id": SAT, "state": "maybe"})).status == 400
        monkeypatch.setattr(BaseRequest, "remote", property(lambda self: "192.0.2.7"))
        assert (await cl.post("/v1/speaker_gate/fail_open", json={"sat_id": SAT, "state": "end"})).status == 403
    assert outbox.due(NOW)[0]["count"] == 1  # the refused call added nothing


async def test_calibrate_route_stores_and_notifies(env):
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        url = f"/v1/speaker_gate/calibrate?sat_id={SAT}"
        ok = await cl.post(url, data=_cal_wav([0.2 + 0.005 * i for i in range(39)]),
                           headers={"Authorization": "Bearer good", "Content-Type": "audio/wav"})
        body = await ok.json()
        assert ok.status == 200 and body["result"] == "stored" and body["windows"] == 39
        [first] = outbox.due(NOW)
        assert first["kind"] == "threshold_calibrated"
        assert first["data"]["device"] == SAT  # no room sent (an old Pi): the notice names the satellite id
        assert SAT in first["message"] and "satélite ajustou" not in first["message"]
        short = await cl.post(url, data=_cal_wav([0.5] * 5), headers={"Authorization": "Bearer good"})
        assert (await short.json())["reason"] == "too_few_speech_windows"
        kinds = {i["kind"] for i in outbox.due(NOW)}
        assert kinds == {"threshold_calibrated", "calibration_refused"}


async def test_calibration_notices_name_the_room_the_pi_sent(env):
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        auth = {"Authorization": "Bearer good", "Content-Type": "audio/wav"}
        stored = await cl.post(f"/v1/speaker_gate/calibrate?sat_id={SAT}&device=sala+de+teste",
                               data=_cal_wav([0.2 + 0.005 * i for i in range(39)]), headers=auth)
        assert (await stored.json())["result"] == "stored"
        refused = await cl.post(f"/v1/speaker_gate/calibrate?sat_id={SAT}&device=sala+de+teste",
                                data=_cal_wav([0.5] * 5), headers=auth)
        assert (await refused.json())["result"] == "refused"
        items = {i["kind"]: i for i in outbox.due(NOW)}
        for kind in ("threshold_calibrated", "calibration_refused"):
            assert items[kind]["data"]["device"] == "sala de teste"
            assert items[kind]["message"].startswith("O sala de teste ")
            assert SAT not in items[kind]["message"]


async def test_calibration_without_a_room_names_the_device_the_owner_gave(env, monkeypatch):
    cache = env / "satellites.cache.json"
    cache.write_text(json.dumps({SAT: {"senha": "s" * 40, "ip": "192.0.2.9", "name_by_user": "Teste 1"}}))
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", str(cache))
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        r = await cl.post(f"/v1/speaker_gate/calibrate?sat_id={SAT}", data=_cal_wav([0.5] * 5),
                          headers={"Authorization": "Bearer good", "Content-Type": "audio/wav"})
        assert r.status == 200
        [item] = outbox.due(NOW)
        assert item["data"]["device"] == "Teste 1" and item["message"].startswith("O Teste 1 ")
        # the room, when the Pi sends it, still comes first
        await cl.post(f"/v1/speaker_gate/calibrate?sat_id={SAT}&device=sala+de+teste", data=_cal_wav([0.5] * 5),
                      headers={"Authorization": "Bearer good", "Content-Type": "audio/wav"})
        assert outbox.due(NOW)[-1]["data"]["device"] == "sala de teste"


async def test_fail_open_notice_names_the_satellite(env, monkeypatch):
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        await cl.post("/v1/speaker_gate/fail_open", json={"sat_id": SAT, "state": "start", "since": "21:10"})
        assert outbox.due(NOW)[-1]["data"]["device"] == SAT  # neither room nor name known: the id
    cache = env / "satellites.cache.json"
    cache.write_text(json.dumps({SAT: {"name_by_user": "Teste 1"}}))
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", str(cache))
    async with TestClient(TestServer(app)) as cl:
        await cl.post("/v1/speaker_gate/fail_open", json={"sat_id": SAT, "state": "end"})
        assert outbox.due(NOW)[-1]["data"]["device"] == "Teste 1"


async def test_calibration_room_that_is_not_text_falls_back_to_the_id(env):
    app, outbox = _app(env)
    async with TestClient(TestServer(app)) as cl:
        for device in ("", "%20%20", "x" * 41, "a%0Ab"):
            r = await cl.post(f"/v1/speaker_gate/calibrate?sat_id={SAT}&device={device}", data=_cal_wav([0.5] * 5),
                              headers={"Authorization": "Bearer good", "Content-Type": "audio/wav"})
            assert r.status == 200, device
            assert outbox.due(NOW)[-1]["data"]["device"] == SAT, device


async def test_calibrate_route_auth(env):
    app, _ = _app(env)
    async with TestClient(TestServer(app)) as cl:
        url = f"/v1/speaker_gate/calibrate?sat_id={SAT}"
        assert (await cl.post(url, data=_cal_wav([0.5] * 39))).status == 401
        assert (await cl.post(url, data=_cal_wav([0.5] * 39), headers={"Authorization": "Bearer bad"})).status == 403
        assert (await cl.post(f"/v1/speaker_gate/calibrate?sat_id=../x", data=b"", headers={"Authorization": "Bearer good"})).status == 400
        assert (await cl.post(url, data=b"not a wav", headers={"Authorization": "Bearer good"})).status == 400


async def test_notice_not_marked_sent_without_client(env):
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    outbox.add("routing_fallback", {"device": "x"})
    core = FakeCore(connected=False)
    assert await m.drain_notices(core, outbox) == 0
    assert core.events == []
    assert [i["kind"] for i in outbox.due(NOW)] == ["routing_fallback"]  # still pending


async def test_drain_pushes_then_marks_sent(env):
    outbox = Outbox(str(env / "notices.json"), clock=lambda: NOW)
    outbox.add("voice_gate_fail_open", {"state": "start", "since": "21:10"})
    core = FakeCore(connected=True)
    assert await m.drain_notices(core, outbox) == 1
    key, event_type, data = core.events[0]
    assert (key, event_type) == ("notice", "voice_gate_fail_open")
    assert data["state"] == "start" and data["count"] == 1 and "21:10" in data["message"]
    assert outbox.due(NOW + 7 * 3600) == []  # acknowledged: nothing left to send


async def test_an_urgent_message_of_an_update_reaches_home_assistant_with_the_voice_container_down(tmp_path):
    """The queue is sent from a thread; the outbox belongs to the event loop."""
    core, outbox = FakeCore(), Outbox(str(tmp_path / "notices.json"))
    text = nt.format_system_server_broken("2026.01.05", "x")
    notifier = nt.notifier_for("123", unsent=m.by_notice(outbox))
    notifier._run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1)
    pushes = []
    notifier.queue(text, pushes, urgent=True)
    for _ in range(2):
        await asyncio.to_thread(notifier.flush, pushes)
        await asyncio.sleep(0)      # a thread that ends at once gives the loop no turn; in the house the drain comes again in 5 s
        await m.drain_notices(core, outbox)
    assert [(key, kind, data["message"]) for key, kind, data in core.events] == [("notice", "update_urgent", text)]
    assert len(pushes) == 1             # Telegram gets it when she works again
