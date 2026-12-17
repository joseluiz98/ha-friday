"""Clips and labels for the labelling page (plan 2026-12-14, Task 16a). Folders are temp dirs; no household audio."""
import json
import os
import sys
import time
import wave
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_server_agent import labels as lb  # noqa: E402

SAT = "sat-aaaaaa"
TOKEN = "integration-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ANSWERS = {"who": "owner", "for_her": "yes", "wake_said": "yes", "whole": "whole", "by": "someone"}


def _wav(path: Path, seconds: float = 1.0, rate: int = 16000, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(rate * seconds))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _roots(tmp_path):
    return lb.Roots(incoming=str(tmp_path / "incoming"), gate=str(tmp_path / "gate"),
                    sessions=str(tmp_path / "sessions"), labels=str(tmp_path / "labels"))


async def _client(aiohttp_client, tmp_path):
    app = web.Application()
    lb.add_routes(app, lambda: TOKEN, _roots(tmp_path))
    return await aiohttp_client(app)


def _acts(tmp_path) -> Path:
    return tmp_path / "incoming" / SAT / "gravacoes" / "ativacoes"


async def test_lists_activation_clips(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    _wav(folder / "20261201_101500.wav", 2.0)
    _wav(folder / "quase_20261201_101600.wav", 1.5)
    _wav(folder / "barrada_20261201_101700.wav", 1.0)
    _wav(folder / "sombra_friday_20261201_101800.wav", 1.0)
    _wav(folder / "contexto_20261201_101500.wav", 30.0)         # the 30 s context is not a clip around an event
    (folder / "notes.txt").write_text("x")
    _wav(tmp_path / "gate" / "2026-12-01" / "sess1_t2_dropped.wav", 3.0)
    _wav(tmp_path / "sessions" / "guided-1" / "a.wav", 4.0)
    c = await _client(aiohttp_client, tmp_path)
    r = await c.get("/v1/labels/clips", headers=AUTH)
    assert r.status == 200
    clips = await r.json()
    assert sorted(x["kind"] for x in clips) == ["activation", "barred", "barred", "gate", "near_miss", "session"]
    act = next(x for x in clips if x["kind"] == "activation")
    assert set(act) == {"id", "kind", "sat", "at", "seconds", "labelled", "has_context"}
    assert act["sat"] == SAT and act["seconds"] == 2.0 and act["at"].startswith("2026-12-01T10:15:00")
    assert next(x for x in clips if x["kind"] == "gate")["sat"] is None
    only = await (await c.get("/v1/labels/clips?kind=near_miss", headers=AUTH)).json()
    assert [x["kind"] for x in only] == ["near_miss"]


async def test_since_filters_and_bad_query_is_400(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    _wav(_acts(tmp_path) / "20261203_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    got = await (await c.get("/v1/labels/clips?since=2026-12-02T00:00:00", headers=AUTH)).json()
    assert [x["at"][:10] for x in got] == ["2026-12-03"]
    assert (await c.get("/v1/labels/clips?since=yesterday", headers=AUTH)).status == 400
    assert (await c.get("/v1/labels/clips?kind=everything", headers=AUTH)).status == 400


async def test_audio_is_served_as_the_file_it_is(aiohttp_client, tmp_path):
    f = _wav(_acts(tmp_path) / "20261201_101500.wav", 1.0)
    c = await _client(aiohttp_client, tmp_path)
    clip = (await (await c.get("/v1/labels/clips", headers=AUTH)).json())[0]
    r = await c.get(f"/v1/labels/clips/{clip['id']}/audio", headers=AUTH)
    assert r.status == 200 and r.headers["Content-Type"] == "audio/wav"
    assert await r.read() == f.read_bytes()


async def test_audio_route_refuses_path_escape(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    secret = tmp_path / "outside.wav"
    _wav(secret)
    (_acts(tmp_path) / "link.wav").symlink_to(secret)          # a link out of the folder is never listed
    (tmp_path / "gate").mkdir()
    (tmp_path / "gate" / "2026-12-02").symlink_to(tmp_path / "incoming", target_is_directory=True)
    c = await _client(aiohttp_client, tmp_path)
    clips = await (await c.get("/v1/labels/clips", headers=AUTH)).json()
    assert len(clips) == 1
    for bad in ("../../outside.wav", "..%2F..%2Foutside.wav", "%2Fetc%2Fpasswd", str(secret),
                "20261201_101500.wav", "0" * 24, "A" * 24, "x" * 500):
        r = await c.get(f"/v1/labels/clips/{bad}/audio", headers=AUTH)
        assert r.status in (400, 404), bad
    assert (await c.get("/v1/labels/clips/../../outside.wav/audio", headers=AUTH)).status in (400, 404)


async def test_label_appends_one_line(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    clip = (await (await c.get("/v1/labels/clips", headers=AUTH)).json())[0]
    store = tmp_path / "labels" / "labels.ndjson"
    r = await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS}, headers=AUTH)
    assert r.status == 200 and (await r.json())["ok"] is True
    lines = store.read_text().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["clip"] == clip["id"] and row["who"] == "owner" and row["by"] == "someone"
    assert row["at"] and set(row) == {"clip", "who", "for_her", "wake_said", "whole", "by", "at"}
    await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS, "who": "tv"}, headers=AUTH)
    lines = store.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["who"] == "tv" and json.loads(lines[0])["who"] == "owner"   # appended, never rewritten
    assert oct(store.stat().st_mode & 0o777) == "0o600"


async def test_label_rejects_unknown_answer(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    clip = (await (await c.get("/v1/labels/clips", headers=AUTH)).json())[0]
    store = tmp_path / "labels" / "labels.ndjson"
    bad_bodies = [
        {**ANSWERS, "who": "mother"}, {**ANSWERS, "for_her": "maybe"}, {**ANSWERS, "wake_said": True},
        {**ANSWERS, "whole": "half"}, {**ANSWERS, "by": ""}, {**ANSWERS, "by": 7},
        {k: v for k, v in ANSWERS.items() if k != "who"},
        {**ANSWERS, "extra": 1},
    ]
    for body in bad_bodies:
        r = await c.post("/v1/labels", json={"clip": clip["id"], **body}, headers=AUTH)
        assert r.status == 400, body
    r = await c.post("/v1/labels", json={"clip": "f" * 24, **ANSWERS}, headers=AUTH)
    assert r.status == 404                                        # a clip the server does not hold
    r = await c.post("/v1/labels", data=b"not json", headers=AUTH)
    assert r.status == 400
    assert not store.exists()


async def test_every_documented_answer_is_accepted(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    clip = (await (await c.get("/v1/labels/clips", headers=AUTH)).json())[0]
    for who in ("owner", "resident2", "visitor", "tv", "nobody", "unknown"):
        assert (await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS, "who": who}, headers=AUTH)).status == 200
    for whole in ("whole", "cut_start", "cut_end", "tv_attached", "unknown"):
        assert (await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS, "whole": whole}, headers=AUTH)).status == 200
    for v in ("yes", "no", "unknown"):
        body = {"clip": clip["id"], **ANSWERS, "for_her": v, "wake_said": v}
        assert (await c.post("/v1/labels", json=body, headers=AUTH)).status == 200


async def test_routes_need_the_integration_token(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    clip = (await (await c.get("/v1/labels/clips", headers=AUTH)).json())[0]
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}, {"Authorization": "Bearer "}):
        assert (await c.get("/v1/labels/clips", headers=headers)).status == 401
        assert (await c.get(f"/v1/labels/clips/{clip['id']}/audio", headers=headers)).status == 401
        assert (await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS}, headers=headers)).status == 401
    assert not (tmp_path / "labels" / "labels.ndjson").exists()


async def test_empty_token_refuses_everything(aiohttp_client, tmp_path):
    app = web.Application()
    lb.add_routes(app, lambda: "", _roots(tmp_path))
    c = await aiohttp_client(app)
    assert (await c.get("/v1/labels/clips", headers={"Authorization": "Bearer "})).status == 401


async def test_missing_source_folders_give_an_empty_list(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)                     # nothing exists: not even the roots
    r = await c.get("/v1/labels/clips", headers=AUTH)
    assert r.status == 200 and await r.json() == []
    (tmp_path / "sessions").mkdir()                                  # created empty by the install
    (tmp_path / "incoming" / SAT).mkdir(parents=True)                # a satellite with no recordings yet
    assert await (await c.get("/v1/labels/clips", headers=AUTH)).json() == []


async def test_unreadable_or_odd_files_are_skipped(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    folder.mkdir(parents=True)
    (folder / "20261201_101500.wav").write_bytes(b"not a wav")
    (folder / "20261201_101501.wav").write_bytes(b"")
    _wav(folder / "20261201_101502.wav")
    (tmp_path / "incoming" / "not-a-satellite" / "gravacoes" / "ativacoes").mkdir(parents=True)
    _wav(tmp_path / "incoming" / "not-a-satellite" / "gravacoes" / "ativacoes" / "20261201_101503.wav")
    c = await _client(aiohttp_client, tmp_path)
    got = await (await c.get("/v1/labels/clips", headers=AUTH)).json()
    assert [x["at"][11:19] for x in got] == ["10:15:02"]


def test_clip_ids_are_stable_opaque_and_distinct(tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    _wav(tmp_path / "gate" / "2026-12-01" / "20261201_101500.wav")
    roots = _roots(tmp_path)
    first = [c["id"] for c in lb.list_clips(roots)]
    again = [c["id"] for c in lb.list_clips(roots)]
    assert first == again and len(set(first)) == 2
    assert all(lb.ID.fullmatch(i) for i in first)
    assert not any("wav" in i or "/" in i or SAT in i for i in first)


async def test_labelled_flag_follows_the_label_file(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    _wav(_acts(tmp_path) / "20261201_101600.wav")
    c = await _client(aiohttp_client, tmp_path)
    clips = await (await c.get("/v1/labels/clips", headers=AUTH)).json()
    assert [x["labelled"] for x in clips] == [False, False]
    assert (await c.post("/v1/labels", json={"clip": clips[1]["id"], **ANSWERS}, headers=AUTH)).status == 200
    clips = await (await c.get("/v1/labels/clips", headers=AUTH)).json()
    assert {x["id"]: x["labelled"] for x in clips} == {clips[0]["id"]: False, clips[1]["id"]: True}
    # a damaged or foreign line in the file never hides a clip or breaks the list
    with open(tmp_path / "labels" / "labels.ndjson", "a") as f:
        f.write("not json\n[1]\n" + json.dumps({"clip": 7}) + "\n")
    again = await (await c.get("/v1/labels/clips", headers=AUTH)).json()
    assert {x["id"]: x["labelled"] for x in again} == {clips[0]["id"]: False, clips[1]["id"]: True}


async def test_limit_keeps_the_newest_and_has_bounds(aiohttp_client, tmp_path):
    for minute in range(10, 15):
        _wav(_acts(tmp_path) / f"20261201_10{minute}00.wav")
    c = await _client(aiohttp_client, tmp_path)
    got = await (await c.get("/v1/labels/clips?limit=2", headers=AUTH)).json()
    assert [x["at"][11:16] for x in got] == ["10:14", "10:13"]               # newest first, cut after sorting
    assert len(await (await c.get("/v1/labels/clips", headers=AUTH)).json()) == 5   # default is 200
    assert len(await (await c.get("/v1/labels/clips?limit=1000", headers=AUTH)).json()) == 5
    for bad in ("0", "-3", "many", "1.5", ""):
        assert (await c.get(f"/v1/labels/clips?limit={bad}", headers=AUTH)).status == 400, bad
    assert lb.DEFAULT_LIMIT == 200 and lb.MAX_LIMIT == 1000


def test_limit_is_capped_at_the_maximum(tmp_path):
    for second in range(5):
        _wav(_acts(tmp_path) / f"20261201_1015{second:02d}.wav")
    roots = _roots(tmp_path)
    assert len(lb.list_clips(roots, limit=lb.MAX_LIMIT + 5000)) == 5
    assert len(lb.list_clips(roots)) == 5
    assert len(lb.list_clips(roots, limit=3)) == 3
    # the cap applies after the kind filter, not to the whole list first
    _wav(_acts(tmp_path) / "barrada_20261201_101000.wav")
    assert [c["kind"] for c in lb.list_clips(roots, kind="barred", limit=3)] == ["barred"]


async def test_sample_returns_random_unlabelled_clips_without_repeats(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    for n in range(30):
        _wav(folder / f"20261201_10{n:02d}00.wav")
    c = await _client(aiohttp_client, tmp_path)
    everything = await (await c.get("/v1/labels/clips?limit=1000", headers=AUTH)).json()
    for clip in everything[:12]:                                   # twelve of the thirty already have a label
        assert (await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS}, headers=AUTH)).status == 200
    open_ids = {x["id"] for x in everything if x["id"] not in {y["id"] for y in everything[:12]}}
    seen = set()
    for _ in range(6):
        got = await (await c.get("/v1/labels/clips?sample=10", headers=AUTH)).json()
        ids = [x["id"] for x in got]
        assert len(got) == 10 and len(set(ids)) == 10               # the count asked for, no repeat in one batch
        assert set(ids) <= open_ids and not any(x["labelled"] for x in got)
        seen |= set(ids)
    assert len(seen) > 10                                            # a draw, not always the same ten


async def test_sample_is_short_when_few_are_open_and_honours_kind(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    for n in range(3):
        _wav(folder / f"20261201_10{n:02d}00.wav")
    _wav(folder / "barrada_20261201_101000.wav")
    _wav(folder / "quase_20261201_101100.wav")
    c = await _client(aiohttp_client, tmp_path)
    got = await (await c.get("/v1/labels/clips?sample=10", headers=AUTH)).json()
    assert len(got) == 5 and {x["kind"] for x in got} == {"activation", "barred", "near_miss"}   # kinds mixed
    only = await (await c.get("/v1/labels/clips?sample=10&kind=barred", headers=AUTH)).json()
    assert [x["kind"] for x in only] == ["barred"]
    for clip in got:
        await c.post("/v1/labels", json={"clip": clip["id"], **ANSWERS}, headers=AUTH)
    assert await (await c.get("/v1/labels/clips?sample=10", headers=AUTH)).json() == []


async def test_sample_bounds(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    assert len(await (await c.get("/v1/labels/clips?sample=50", headers=AUTH)).json()) == 1
    for bad in ("0", "51", "-1", "ten", "", "2.5"):
        assert (await c.get(f"/v1/labels/clips?sample={bad}", headers=AUTH)).status == 400, bad


def _ramp(path: Path, seconds: int = 30, rate: int = 16000) -> Path:
    """A WAV whose sample value is the whole second it sits in: a crop's position can be read from its first sample."""
    import struct
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        for s in range(seconds):
            w.writeframes(struct.pack("<h", s + 1) * rate)
    return path


def _first_sample(body: bytes) -> int:
    import io
    import struct
    with wave.open(io.BytesIO(body), "rb") as w:
        return struct.unpack("<h", w.readframes(1))[0]


def _frames(body: bytes) -> tuple[int, int]:
    import io
    with wave.open(io.BytesIO(body), "rb") as w:
        return w.getnframes(), w.getframerate()


async def _ids(c, **query):
    q = "&".join(f"{k}={v}" for k, v in query.items())
    return await (await c.get(f"/v1/labels/clips?{q}", headers=AUTH)).json()


async def test_context_is_not_listed_but_flagged_on_its_clip(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    _wav(folder / "20261201_101500.wav", 3.5)
    _ramp(folder / "contexto_20261201_101500.wav")
    _wav(folder / "barrada_20261201_101600.wav", 3.5)                   # a rejected clip whose context was evicted
    _wav(folder / "quase_20261201_101700.wav", 3.5)                     # near misses never get one
    _wav(tmp_path / "gate" / "2026-12-01" / "s_t1_dropped.wav", 1.0)
    c = await _client(aiohttp_client, tmp_path)
    clips = await _ids(c)
    assert len(clips) == 4 and not any("contexto" in json.dumps(x) for x in clips)
    assert {x["kind"]: x["has_context"] for x in clips} == {
        "activation": True, "barred": False, "near_miss": False, "gate": False}
    assert [x["has_context"] for x in await _ids(c, sample=10) if x["kind"] == "activation"] == [True]


async def test_context_crop_has_the_asked_length_and_is_the_tail(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    clip_file = _wav(folder / "20261201_101500.wav", 3.5)
    ctx_file = _ramp(folder / "contexto_20261201_101500.wav", 30)
    c = await _client(aiohttp_client, tmp_path)
    clip = (await _ids(c))[0]
    r = await c.get(f"/v1/labels/clips/{clip['id']}/context?seconds=15", headers=AUTH)
    assert r.status == 200 and r.headers["Content-Type"] == "audio/wav"
    body = await r.read()
    assert _frames(body) == (15 * 16000, 16000)
    assert _first_sample(body) == 16                      # starts at second 15 of 30: the last 15 s, where the word sits
    full = await c.get(f"/v1/labels/clips/{clip['id']}/context", headers=AUTH)
    assert full.status == 200 and await full.read() == ctx_file.read_bytes()   # the whole 30 s as it is on disk
    assert (await c.get(f"/v1/labels/clips/{clip['id']}/audio", headers=AUTH)).status == 200
    assert (await (await c.get(f"/v1/labels/clips/{clip['id']}/audio", headers=AUTH)).read()) == clip_file.read_bytes()
    longer = await c.get(f"/v1/labels/clips/{clip['id']}/context?seconds=30", headers=AUTH)
    assert _frames(await longer.read())[0] == 30 * 16000


async def test_context_shorter_than_the_window_is_served_whole(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    _wav(folder / "20261201_101500.wav", 3.5)
    ctx = _ramp(folder / "contexto_20261201_101500.wav", 8)          # the program had just started: a short buffer
    c = await _client(aiohttp_client, tmp_path)
    clip = (await _ids(c))[0]
    r = await c.get(f"/v1/labels/clips/{clip['id']}/context?seconds=15", headers=AUTH)
    assert r.status == 200 and await r.read() == ctx.read_bytes()


async def test_context_crop_keeps_other_formats(aiohttp_client, tmp_path):
    folder = _acts(tmp_path)
    _wav(folder / "20261201_101500.wav", 3.5)
    path = folder / "contexto_20261201_101500.wav"
    with wave.open(str(path), "wb") as w:                              # 48 kHz stereo: the crop keeps the format
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(b"\x01\x00\x02\x00" * 48000 * 20)
    c = await _client(aiohttp_client, tmp_path)
    clip = (await _ids(c))[0]
    body = await (await c.get(f"/v1/labels/clips/{clip['id']}/context?seconds=15", headers=AUTH)).read()
    with wave.open(__import__("io").BytesIO(body), "rb") as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, 48000, 15 * 48000)
    path.write_bytes(b"not a wav at all")                              # unreadable as a WAV: served as it is
    r = await c.get(f"/v1/labels/clips/{clip['id']}/context?seconds=15", headers=AUTH)
    assert r.status == 200 and await r.read() == b"not a wav at all"


async def test_context_missing_is_404_and_clients_cannot_name_a_path(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")                      # no context file
    _wav(tmp_path / "gate" / "2026-12-01" / "s_t1_dropped.wav", 1.0)
    _wav(tmp_path / "sessions" / "a.wav", 4.0)
    secret = _ramp(tmp_path / "outside.wav")
    (_acts(tmp_path) / "contexto_20261201_101500.wav").symlink_to(secret)   # a link out of the folder is never served
    c = await _client(aiohttp_client, tmp_path)
    for clip in await _ids(c):
        r = await c.get(f"/v1/labels/clips/{clip['id']}/context", headers=AUTH)
        assert r.status == 404, clip["kind"]                           # missing, a link, a gate clip, a session
        assert clip["has_context"] is False
    for bad in ("contexto_20261201_101500.wav", "../../outside.wav", "..%2Foutside.wav", str(secret), "0" * 24, "x" * 300):
        r = await c.get(f"/v1/labels/clips/{bad}/context", headers=AUTH)
        assert r.status in (400, 404), bad
    for bad in ("0", "31", "-1", "x", "", "1.5"):
        assert (await c.get(f"/v1/labels/clips/{'a' * 24}/context?seconds={bad}", headers=AUTH)).status in (400, 404)
    assert [x["kind"] for x in await _ids(c)].count("activation") == 1   # the context never appears as a clip


async def test_context_needs_the_integration_token(aiohttp_client, tmp_path):
    _wav(_acts(tmp_path) / "20261201_101500.wav")
    _ramp(_acts(tmp_path) / "contexto_20261201_101500.wav")
    c = await _client(aiohttp_client, tmp_path)
    clip = (await _ids(c))[0]
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert (await c.get(f"/v1/labels/clips/{clip['id']}/context", headers=headers)).status == 401


async def test_draw_ignores_duration(aiohttp_client, tmp_path):
    """Clips are never stretched, padded, trimmed or weighted by length: the draw is uniform over the unlabelled."""
    for n in range(20):
        _wav(_acts(tmp_path) / f"20261201_10{n:02d}00.wav", 3.5)
        _wav(tmp_path / "gate" / "2026-12-01" / f"s{n}_t1_dropped.wav", 1.0)
    c = await _client(aiohttp_client, tmp_path)
    lengths = []
    for _ in range(40):
        lengths += [x["seconds"] for x in await _ids(c, sample=10)]
    assert set(lengths) == {1.0, 3.5}
    share = lengths.count(1.0) / len(lengths)
    assert 0.4 < share < 0.6                                             # 20 of 40 clips are short: about half the draws
