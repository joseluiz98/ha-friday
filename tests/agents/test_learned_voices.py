"""Learned voices (Task 13, AutoVoice Learning; spec 2026-12-14 Part 6; owner decisions of 17/12).

Vectors are small hand-made unit vectors; the extractor is a fake. No audio is ever stored.
"""
import asyncio
import base64
import json
import math
import os
import struct
import sys
import threading
import time
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_agent_core.notices import Outbox, texto  # noqa: E402
from friday_server_agent import learned_voices as lv  # noqa: E402
from friday_server_agent import speaker_gate as sg  # noqa: E402
from friday_server_agent import voice_decisions  # noqa: E402

SAT = "sat-aaaaaa"
THR = 0.25
DAY0 = "2026-12-01"


def _day(n):
    return time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(DAY0, "%Y-%m-%d")) + n * 86400 + 3600))


def _now(n):
    return time.mktime(time.strptime(_day(n), "%Y-%m-%d")) + 3 * 3600  # 03:00 of that day


def _u(*v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


A = _u(1, 0, 0, 0)          # a visitor's voice
A2 = _u(0.97, 0.243, 0, 0)  # the same visitor, another window (cos ~0.97)
B = _u(0, 0, 1, 0)          # another visitor
OWNER = _u(0, 1, 0, 0)      # the enrolled owner
NEAR_OWNER = _u(0.6, 0.8, 0, 0)  # cos 0.8 to OWNER


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "BASE", str(tmp_path))
    monkeypatch.setattr(sg, "MODEL", str(tmp_path / "m.onnx"))
    monkeypatch.setattr(sg, "MARKER", str(tmp_path / "model.json"))
    monkeypatch.setattr(sg, "ENROLL_DIR", str(tmp_path / "enroll"))
    monkeypatch.setattr(sg, "THRESH_DIR", str(tmp_path / "thresholds"))
    monkeypatch.setattr(sg, "CAL_DIR", str(tmp_path / "calibration"))
    monkeypatch.setattr(sg, "STAMP_FILE", str(tmp_path / "enroll_state.json"))
    monkeypatch.setattr(voice_decisions, "DIR", str(tmp_path / "voice-decisions"))
    (tmp_path / "model.json").write_text('{"model": "ecapa"}')
    (tmp_path / "m.onnx").write_bytes(b"x")
    return tmp_path


def _collect(conv, day, vectors, enrolled=(), room=None):
    return lv.collect_turn(SAT, conv, day, vectors, THR, list(enrolled), room)


def _feed_voice(vec, convs=3, days=2, per_conv=2, start=0):
    """per_conv windows in each of `convs` conversations, spread over `days` days."""
    for c in range(convs):
        _collect("c%d-%d" % (start, c), _day(start + c % days), [vec] * per_conv)


def _group(n, enrolled=()):
    return lv.group(SAT, _now(n), THR, list(enrolled))


def _profile_file(env, person, vector):
    d = env / "enroll" / SAT
    d.mkdir(parents=True, exist_ok=True)
    (d / (person + ".json")).write_text(json.dumps({"dim": len(vector), "vector": vector,
                                                     "online": {"mean": None, "n": 0}, "source_mtime": 0}))


def test_profile_needs_six_windows_three_conversations_two_days(env):
    _feed_voice(A, convs=3, days=1, per_conv=2)          # 6 windows, 3 conversations, ONE day
    assert _group(1)["notices"] == [] and lv.profiles(SAT) == {}
    _collect("x1", _day(1), [A, A2])
    _collect("x2", _day(1), [A, A])
    res = _group(1)                                      # now 10 windows, 5 conversations, 2 days
    assert [k for k, _ in res["notices"]] == ["voice_learned"]
    assert list(lv.profiles(SAT)) == ["voz_1"]


def test_profile_needs_three_conversations(env):
    _collect("c1", _day(0), [A] * 4)
    _collect("c2", _day(1), [A] * 4)                     # 8 windows, 2 days, only 2 conversations
    assert lv.profiles(SAT) == {} and _group(1)["notices"] == []


def test_learned_voice_rebuilt_nightly_from_quiet_windows_only(env):
    # only what the gateway posts (quiet turns) is stored; the profile is the centre of the last 30 days' windows
    _feed_voice(A, convs=3, days=2)
    _group(2)
    first = lv.profiles(SAT)["voz_1"]["vector"]
    for i in range(6):
        _collect("d%d" % i, _day(3 + i % 2), [A2])
    _group(5)
    second = lv.profiles(SAT)["voz_1"]["vector"]
    assert second != first                                # rebuilt from all its windows, the new ones included
    assert lv.profiles(SAT)["voz_1"]["windows"] == 12
    assert list(lv.profiles(SAT)) == ["voz_1"]            # the same voice keeps its name


def test_learned_voice_is_not_refined(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    gate = sg.SpeakerGate(lambda m: (lambda s: A))
    assert gate.refine(SAT, "voz_1", struct.pack("<16000h", *([100] * 16000))) is False
    assert lv.profiles(SAT)["voz_1"]["online"] == {"mean": None, "n": 0}


def test_tv_cluster_never_becomes_a_voice(env):
    # the TV guard of 17/12 is the collection rule itself: a loud or two-voice turn is never posted or kept, and
    # a group that is an enrolled person never becomes voz_N. Two voices in one turn (TV over a person) are refused:
    for i in range(6):
        assert _collect("tv%d" % i, _day(i % 2), [A, B]) == "two_voices"
    assert lv.collected(SAT) == [] and _group(2)["notices"] == []


def test_two_voices_in_a_turn_are_not_collected(env):
    assert _collect("c1", _day(0), [A, A2, B]) == "two_voices"
    assert lv.collected(SAT) == []


def test_window_matching_enrolled_profile_is_never_collected(env):
    # owner 17/12: >= 0.35 to an enrolled person -> that person (it grows his profile, 4.1), never a new voice
    assert _collect("c1", _day(0), [NEAR_OWNER], enrolled=[OWNER]) == "enrolled"
    assert lv.collected(SAT) == []
    just_under = _u(math.sqrt(1 - 0.34 ** 2), 0.34, 0, 0)
    assert _collect("c2", _day(0), [just_under], enrolled=[OWNER]) == "stored"


def test_cluster_matching_enrolled_profile_never_becomes_a_voice(env):
    # windows stored before the person enrolled: at night the group's centre is checked against the profiles
    _feed_voice(NEAR_OWNER, convs=3, days=2)
    res = _group(2, enrolled=[OWNER])
    assert res["notices"] == [] and lv.profiles(SAT) == {}
    assert res["measures"]["blocked_enrolled"] == 1


def test_voice_pending_once_and_rearmed_on_growth(env):
    _collect("c1", _day(0), [A, A])
    _collect("c2", _day(0), [A, A])                      # 4 windows, 2 conversations, 1 day: almost
    assert _group(0)["notices"] == []
    assert _group(6)["notices"] == []                     # 6 days without growth: not yet
    kinds = [k for k, _ in _group(7)["notices"]]
    assert kinds == ["voice_pending"]
    assert _group(8)["notices"] == []                     # once per stall
    _collect("c3", _day(9), [A])                          # grows: 5 windows, 3 conversations (still under 6)
    assert _group(9)["notices"] == [] and lv.profiles(SAT) == {}
    assert _group(15)["notices"] == []
    assert [k for k, _ in _group(16)["notices"]] == ["voice_pending"]   # armed again by the growth


def test_two_pending_voices_of_one_satellite_are_two_subjects(env, tmp_path):
    from friday_agent_core.notices import Outbox
    for c in ("c1", "c2"):
        _collect(c, _day(0), [A, A])
    for c in ("d1", "d2"):
        _collect(c, _day(0), [B, B])
    _group(0)
    notices = _group(7)["notices"]
    assert [k for k, _ in notices] == ["voice_pending"] * 2
    o = Outbox(str(tmp_path / "o.json"), clock=lambda: 1_000_000.0)
    for kind, data in notices:
        o.add(kind, data)
    [n] = o.due()
    assert n["subjects"] == 2


def test_learned_profile_survives_enroll_pass(env, tmp_path):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    root = tmp_path / "voices"
    (root / SAT / "vozes").mkdir(parents=True)
    gate = sg.SpeakerGate(lambda m: (lambda s: OWNER))
    gate.enroll(SAT, str(root))                          # nobody enrolled: the enrol folder is emptied...
    assert list(lv.profiles(SAT)) == ["voz_1"]            # ...the learned folder is untouched


def test_merge_on_enrolment_renames_and_notifies(env, tmp_path):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    assert lv.merge_on_enrolment(SAT, "ana", OWNER, THR) == []            # another voice: stays
    assert lv.merge_on_enrolment(SAT, "ana", A2, THR) == ["voz_1"]        # cos 0.97 >= 0.25 + 0.1
    assert lv.profiles(SAT) == {} and lv.collected(SAT) == []             # her windows are hers now
    # and through the enrolment loop: the notice names the person and the learned voice
    _feed_voice(A, convs=3, days=2)
    _group(2)
    root = tmp_path / "voices"
    wav = root / SAT / "vozes" / "ana" / "atual" / "sessao.wav"
    wav.parent.mkdir(parents=True)
    import wave  # noqa: PLC0415
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(struct.pack("<24000h", *([3277] * 24000)))
    gate = sg.SpeakerGate(lambda m: (lambda s: A2))
    outbox = Outbox(str(env / "notices.json"))
    asyncio.run(sg.enroll_pass(gate, outbox, [SAT], str(root), {}, today="2026-12-05"))
    kinds = {n["kind"]: n["data"] for n in outbox.due()}
    assert kinds["voice_merged"] == {"device": SAT, "name": "voz_2", "person": "ana"}  # numbers are never reused
    assert texto("voice_merged", kinds["voice_merged"]) == "A voz que eu chamava de voz 2 é de ana; juntei as duas."


def test_expiry_after_30_days(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    assert list(lv.profiles(SAT)) == ["voz_1"]
    _group(31)                                            # windows of days 0-1 are now 30+ days old
    assert lv.collected(SAT) == []
    assert list(lv.profiles(SAT)) == ["voz_1"]            # created on day 2: 29 days
    _group(32)
    assert lv.profiles(SAT) == {}                         # never matched since it was created: gone after 30 days


def test_learned_voice_kept_while_it_is_matched(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    lv.touch(SAT, "voz_1", _now(25))
    _group(40)
    assert list(lv.profiles(SAT)) == ["voz_1"]            # matched on day 25: still within 30 days
    _group(56)
    assert lv.profiles(SAT) == {}


def test_learned_voice_judged_at_its_own_threshold(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    cos_030 = _u(0.30, math.sqrt(1 - 0.09), 0, 0)         # 0.30 to the learned voice: above 0.25, under 0.40
    cos_045 = _u(0.45, math.sqrt(1 - 0.2025), 0, 0)
    for vec, accepted in ((cos_030, False), (cos_045, True)):
        gate = sg.SpeakerGate(lambda m, v=vec: (lambda s: v))
        r = gate.score(SAT, struct.pack("<24000h", *([100] * 24000)))
        assert (r["best"] == "voz_1") is accepted
        assert (r["score"] is not None and r["score"] >= r["threshold"]) is accepted
    assert lv.profiles(SAT)["voz_1"]["last_match"] is not None   # the accepted window marked the voice as used


def test_score_never_waits_for_the_night_pass_lock(env):
    """The nightly grouping holds the learned-voices lock for the whole clustering (minutes with many windows). A score
    whose best match is a learned voice must not wait for it: noting the day is best effort and is skipped."""
    _feed_voice(A, convs=3, days=2)
    _group(2)
    gate = sg.SpeakerGate(lambda m: (lambda s: A))
    held, release = threading.Event(), threading.Event()

    def night_pass():  # another thread holds the lock, as the night pass does, for up to 3 s
        with lv._lock:
            held.set()
            release.wait(3)

    th = threading.Thread(target=night_pass)
    th.start()
    assert held.wait(1)
    try:
        t0 = time.monotonic()
        r = gate.score(SAT, struct.pack("<24000h", *([100] * 24000)))
        took = time.monotonic() - t0
    finally:
        release.set()
        th.join()
    assert r["best"] == "voz_1"
    assert took < 0.5
    assert lv.profiles(SAT)["voz_1"]["last_match"] is None   # skipped while the lock was busy


def test_enrolled_threshold_unchanged_by_learned_voices(env):
    _profile_file(env, "jose", OWNER)
    gate = sg.SpeakerGate(lambda m: (lambda s: _u(0.27, math.sqrt(1 - 0.0729), 0, 0)))  # cos 0.96 to OWNER
    r = gate.score(SAT, struct.pack("<24000h", *([100] * 24000)))
    assert r["best"] == "jose" and r["threshold"] == pytest.approx(0.25)


def test_no_audio_written(env):
    async def go():
        gate = sg.SpeakerGate(lambda m: (lambda s: A))
        app = web.Application()
        sg.add_routes(app, gate)
        pcm = struct.pack("<48000h", *([3277] * 48000))  # 3 s, voice level
        async with TestClient(TestServer(app)) as c:
            r = await c.post("/v1/speaker_gate/collect", json={
                "sat_id": SAT, "conversation": "voz-20261216-101010", "day": "2026-12-16", "room": "Living Room",
                "turns": [{"pcm16_b64": base64.b64encode(pcm).decode()}]})
            assert r.status == 200
            assert (await r.json())["turns"] == {"stored": 1}
        return pcm
    pcm = asyncio.run(go())
    probe = pcm[:64]
    for here, _dirs, files in os.walk(env):
        for name in files:
            data = Path(here, name).read_bytes()
            assert probe not in data and not name.endswith((".wav", ".pcm", ".raw"))
    assert lv.device(SAT) == "Living Room"


def test_collect_route_refuses_bad_bodies(env):
    async def go():
        app = web.Application()
        sg.add_routes(app, sg.SpeakerGate(lambda m: (lambda s: A)))
        pcm = base64.b64encode(struct.pack("<48000h", *([3277] * 48000))).decode()
        good = {"sat_id": SAT, "conversation": "c1", "day": "2026-12-16", "turns": [{"pcm16_b64": pcm}]}
        async with TestClient(TestServer(app)) as c:
            for bad in ({**good, "sat_id": "../x"}, {**good, "day": "16/12"}, {**good, "turns": []},
                        {**good, "turns": [{"pcm16_b64": pcm}] * 7}, {**good, "conversation": "a/b"},
                        {**good, "turns": [{"pcm16_b64": base64.b64encode(b"\0" * 16000 * 2 * 16).decode()}]}):
                assert (await c.post("/v1/speaker_gate/collect", json=bad)).status == 400
    asyncio.run(go())


def test_night_pass_logs_learned_voice_and_notifies(env):
    _feed_voice(A, convs=3, days=2)
    gate = sg.SpeakerGate(lambda m: (lambda s: A))
    outbox = Outbox(str(env / "notices.json"))
    assert lv.night_pass(gate, outbox, _now(2)) == [SAT]
    [n] = outbox.due()
    assert n["kind"] == "voice_learned"
    lines = [json.loads(x) for x in (env / "voice-decisions" / "decisions.ndjson").read_text().splitlines()]
    assert [(x["process"], x["sat"], x["new"]) for x in lines] == [("learned_voice", SAT, 1)]
    assert "learned_voice" in voice_decisions.NIGHTLY


def test_notice_texts_portuguese():
    assert texto("voice_learned", {"device": "Living Room", "name": "voz_2", "windows": 6, "conversations": 3,
                                    "from": "12/12", "to": "14/12"}) == \
        "Aprendi uma voz nova em Living Room (voz 2): 6 trechos em 3 conversas, de 12/12 a 14/12."
    assert texto("voice_merged", {"name": "voz_2", "person": "Ana"}) == \
        "A voz que eu chamava de voz 2 é de Ana; juntei as duas."
    assert texto("voice_pending", {"device": "Office", "windows": 4, "conversations": 2, "since": "10/12"}) == \
        "Estou quase aprendendo uma voz nova em Office: 4 trechos em 2 conversas, parada desde 10/12."
    for kind in ("voice_learned", "voice_merged", "voice_pending"):
        t = texto(kind, {})
        assert not any(w in t.lower() for w in ("satélite", "modelo", "servidor"))


def test_forget_drops_the_windows_of_the_voice(env):
    _feed_voice(A, convs=3, days=2)
    _feed_voice(B, convs=2, days=1, start=1)              # another voice, still not enough to be learned
    _group(2)
    assert lv.forget(SAT, "voz_1", THR)
    assert [r["vector"] for r in lv.collected(SAT)] == [B] * 4
    res = _group(3)
    assert res["notices"] == [] and lv.profiles(SAT) == {}


def test_forget_of_an_unknown_voice_touches_nothing(env):
    _feed_voice(A, convs=3, days=2)
    assert not lv.forget(SAT, "voz_9", THR)
    assert len(lv.collected(SAT)) == 6


def test_merge_takes_a_voice_at_035_when_the_gate_threshold_is_higher(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    person = _u(0.37, 0.929, 0, 0)                        # cos 0.37 to the learned voice, under 0.30 + 0.10
    assert lv.merge_on_enrolment(SAT, "ana", person, 0.30) == ["voz_1"]
    assert lv.profiles(SAT) == {} and lv.collected(SAT) == []


def test_no_pending_notice_for_a_voice_already_learned(env):
    _feed_voice(A, convs=3, days=2)
    _group(2)
    for c in range(2):
        _collect("late%d" % c, _day(20), [A, A])
    lv.touch(SAT, "voz_1", now=_now(25))                   # still heard: the profile stays
    res = _group(32)                                       # the first windows expired: 4 left, "almost"
    assert res["measures"]["pending"] == 0 and list(lv.profiles(SAT)) == ["voz_1"]
    assert _group(39)["notices"] == []
