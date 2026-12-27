"""Room wake rates for the voice learning (Task 11b, owner 15/12): every night the VM scores a satellite's synced
ambient with the verifier of its last learning, judges each fire with the local Whisper (keyword score), counts the
fires per hour WITHOUT the wake word and the calls woken, by word threshold, and proposes the threshold (owner rule)."""
import hashlib
import json
import sys
from pathlib import Path

from aiohttp import FormData

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_server_agent import wake_rates as wr  # noqa: E402
from friday_server_agent import voice_decisions as vd  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _decisions_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(vd, "DIR", str(tmp_path / "decisions"))

F = "ambiente_20261205_150000.wav"


def test_a_call_is_a_validated_word_at_or_above_its_cut():
    assert wr.CUTS == {"friday": -8.41}
    assert wr.is_call({"friday": -8.41}, ["friday"]) and wr.is_call({"friday": -3.0}, ["friday", "sexta_feira"])
    assert not wr.is_call({"friday": -8.42}, ["friday"])
    assert not wr.is_call({"sexta_feira": -1.0}, ["friday", "sexta_feira"])  # no cut: never a call (unvalidated)
    assert not wr.is_call(None, ["friday"]) and not wr.is_call({"friday": True}, ["friday"])


def test_events_merge_fires_within_six_seconds_across_thresholds():
    fires = [{"L": 0.2, "f": F, "t": 10.0}, {"L": 0.3, "f": F, "t": 12.0}, {"L": 0.2, "f": F, "t": 30.0}]
    assert wr.events(fires) == [(F, 10.0), (F, 30.0)]


CALL, TV = {"friday": -2.0}, {"friday": -12.0}


def test_rates_count_no_word_fires_and_calls_woken():
    fires = [{"L": 0.2, "f": F, "t": 10.0}, {"L": 0.2, "f": F, "t": 30.0}, {"L": 0.2, "f": F, "t": 31.0},
             {"L": 0.3, "f": F, "t": 10.5}, {"L": 0.2, "f": F, "t": 60.0}]
    scores = {wr.key(F, 10.0): CALL, wr.key(F, 30.0): TV, wr.key(F, 60.0): CALL}
    r = wr.rates(fires, scores, ["friday"], hours=100.0, thresholds=(0.2, 0.3))
    assert r["rates"] == {"0.2": 0.01, "0.3": 0.0}
    assert r["no_word"] == {"0.2": 1, "0.3": 0} and r["fires"] == {"0.2": 3, "0.3": 1}
    assert r["calls"] == 2 and r["woken"] == {"0.2": 2, "0.3": 1}


def test_rates_without_a_score_count_as_no_word():
    r = wr.rates([{"L": 0.2, "f": F, "t": 10.0}], {}, ["friday"], hours=50.0, thresholds=(0.2,))
    assert r["no_word"] == {"0.2": 1} and r["calls"] == 0


def _r(rates, woken, calls=10, hours=100.0):
    return {"hours": hours, "calls": calls, "rates": {f"{k:g}": v for k, v in rates.items()},
            "woken": {f"{k:g}": v for k, v in woken.items()}}


def test_choose_rises_only_as_far_as_needed():
    r = _r({0.2: 0.1, 0.25: 0.05, 0.3: 0.02, 0.35: 0.0}, {0.2: 10, 0.25: 10, 0.3: 10, 0.35: 9})
    p = wr.choose(r, "friday", thresholds=(0.2, 0.25, 0.3, 0.35))
    assert (p["threshold"], p["reason"], p["braked"], p["rate"], p["woken"]) == (0.3, "ceiling", False, 0.02, 10)
    p = wr.choose(_r({0.2: 0.0, 0.3: 0.0}, {0.2: 10, 0.3: 10}), "friday", thresholds=(0.2, 0.3))
    assert p["threshold"] == 0.2


def test_choose_never_passes_the_brake_and_says_so():
    """Owner 15/12: never above the highest threshold that still wakes 90% of the calls found that night."""
    assert wr.MIN_RECALL == 0.95  # owner 16/12 (90% on 15/12)
    r = _r({0.2: 0.1, 0.25: 0.08, 0.3: 0.02}, {0.2: 20, 0.25: 19, 0.3: 18}, calls=20)
    p = wr.choose(r, "friday", thresholds=(0.2, 0.25, 0.3))
    assert (p["threshold"], p["reason"], p["braked"], p["rate"]) == (0.25, "brake", True, 0.08)
    p = wr.choose(dict(r, woken={"0.2": 20, "0.25": 18, "0.3": 18}), "friday", thresholds=(0.2, 0.25, 0.3))
    assert p["threshold"] == 0.2  # 90% is no longer enough
    p = wr.choose(_r({0.2: 0.1, 0.3: 0.1}, {0.2: 10, 0.3: 10}), "friday", thresholds=(0.2, 0.3))
    assert (p["threshold"], p["braked"]) == (0.3, True)  # target never reached: stop at the brake


def test_choose_keeps_the_value_without_a_judge_audio_or_calls():
    ok = _r({0.2: 0.0}, {0.2: 10})
    assert wr.choose(ok, "sexta_feira", thresholds=(0.2,))["reason"] == "not_judged"
    assert wr.choose(dict(ok, hours=33.9), "friday", thresholds=(0.2,))["reason"] == "room_audio"
    assert wr.choose(dict(ok, calls=0), "friday", thresholds=(0.2,))["reason"] == "no_calls"
    for p in (wr.choose(ok, "sexta_feira"), wr.choose(dict(ok, calls=0), "friday")):
        assert p["threshold"] is None and p["braked"] is False


async def _client(aiohttp_client, tmp_path, hours=100.0, check=lambda s, t: t == "tok"):
    from aiohttp import web
    app = web.Application()  # default 1 MB body limit, as the agent's app
    wr.add_routes(app, check, queue=str(tmp_path / "q"), results=str(tmp_path / "r"), hours_of=lambda sat: hours)
    return await aiohttp_client(app)


def _form(meta=None, model=b"onnx", verifier=b"pkl"):
    f = FormData()
    f.add_field("meta", json.dumps(meta or {"word": "friday", "words": ["friday"], "voice_threshold": 0.6}))
    f.add_field("model", model, filename="m.onnx")
    f.add_field("verifier", verifier, filename="v.pkl")
    return f


H = {"Authorization": "Bearer tok"}
URL = "/v1/training/wake_rates?sat_id=sat-aaaaaa"


async def test_routes_need_the_satellite_bearer(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)
    assert (await c.post(URL, data=_form(), headers={"Authorization": "Bearer no"})).status == 401
    assert (await c.post("/v1/training/wake_rates?sat_id=bad", data=_form(), headers=H)).status == 401
    assert (await c.get(URL + "&word=friday", headers={"Authorization": "Bearer no"})).status == 401


async def test_upload_queues_for_the_night_and_answers_at_once(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path, hours=120.0)
    r = await c.post(URL, data=_form(model=b"x" * (3 << 20)), headers=H)   # larger than the app's 1 MB limit
    assert r.status == 200 and await r.json() == {"ok": True, "queued": True, "hours": 120.0, "min_hours": 34}
    d = tmp_path / "q" / "sat-aaaaaa__friday"
    assert (d / "verifier.pkl").read_bytes() == b"pkl" and len((d / "model.onnx").read_bytes()) == 3 << 20


async def test_new_upload_replaces_the_slot_and_drops_the_old_result(aiohttp_client, tmp_path):
    (tmp_path / "r").mkdir()
    (tmp_path / "r" / "sat-aaaaaa__friday.json").write_text('{"ok": true}')
    c = await _client(aiohttp_client, tmp_path, hours=20.0)
    r = await c.post(URL, data=_form(), headers=H)
    assert await r.json() == {"ok": True, "queued": True, "hours": 20.0, "min_hours": 34}
    assert (tmp_path / "q" / "sat-aaaaaa__friday" / "verifier.pkl").exists()
    assert not (tmp_path / "r" / "sat-aaaaaa__friday.json").exists()


async def test_route_refuses_a_bad_form(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)
    assert (await c.post(URL, data=_form(meta={"word": "../x"}), headers=H)).status == 400


GOOD = {"ok": True, "hours": 100.0, "calls": 10, "rates": {"0.2": 0.1, "0.3": 0.01},
        "woken": {"0.2": 10, "0.3": 10}}


async def test_result_waits_for_the_night_and_the_slot_runs_once_per_night(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)
    assert (await c.get(URL + "&word=friday", headers=H)).status == 404
    await c.post(URL, data=_form(meta={"word": "friday", "words": ["friday"], "previous": 0.55}), headers=H)
    seen = []
    q, res = str(tmp_path / "q"), str(tmp_path / "r")
    run = lambda sat, meta, m, v: seen.append((sat, meta["word"], m, v)) or dict(GOOD)  # noqa: E731
    night = 1797150000.0
    assert wr.run_queued(run, queue=q, results=res, now=lambda: night) == ["sat-aaaaaa__friday"]
    assert seen == [("sat-aaaaaa", "friday", b"onnx", b"pkl")]
    assert (tmp_path / "q" / "sat-aaaaaa__friday").exists()  # the slot stays: it runs again every night
    assert wr.run_queued(run, queue=q, results=res, now=lambda: night + 600) == []  # once per night
    r = await (await c.get(URL + "&word=friday", headers=H)).json()
    assert r["computed_at"] == night and r["proposal"]["threshold"] == 0.3 and r["proposal"]["reason"] == "ceiling"
    assert wr.run_queued(run, queue=q, results=res, now=lambda: night + 86400) == ["sat-aaaaaa__friday"]
    lines = [json.loads(x) for x in (tmp_path / "decisions" / "decisions.ndjson").read_text().splitlines()]
    assert len(lines) == 2 and lines[0]["process"] == "wake_threshold" and lines[0]["sat"] == "sat-aaaaaa"
    assert (lines[0]["old"], lines[0]["new"], lines[0]["applied"]) == (0.55, 0.3, False)
    assert lines[0]["measures"]["calls"] == 10 and "the satellite applies it in the morning" in lines[0]["reason"]


class _Box:
    def __init__(self):
        self.sent = []

    def add(self, kind, data):
        self.sent.append((kind, data))


def test_brake_notice_once_per_episode(tmp_path):
    box, q, res = _Box(), str(tmp_path / "q"), str(tmp_path / "r")
    wr.queue_job("sat-aaaaaa", {"word": "friday", "words": ["friday"]}, b"m", b"v", 100.0, q, res)
    braked = dict(GOOD, rates={"0.2": 0.1, "0.3": 0.05}, woken={"0.2": 10, "0.3": 5})
    outs = iter([braked, braked, GOOD, braked])
    for day in range(4):
        wr.run_queued(lambda *a: dict(next(outs)), queue=q, results=res, now=lambda: 1797150000.0 + day * 86400,
                      outbox=box)
    assert box.sent == [("wake_threshold_braked", {"device": "sat-aaaaaa", "word": "Friday", "threshold": 0.2,
                                                   "rate": 0.1})] * 2  # no name sent: the id


def test_unvalidated_word_notified_once_and_keeps_the_value(tmp_path):
    box, q, res = _Box(), str(tmp_path / "q"), str(tmp_path / "r")
    wr.queue_job("sat-aaaaaa", {"word": "sexta_feira", "words": ["friday", "sexta_feira"], "device": "Sala"},
                 b"m", b"v", 100.0, q, res)
    for day in range(3):
        wr.run_queued(lambda *a: dict(GOOD), queue=q, results=res, now=lambda: 1797150000.0 + day * 86400, outbox=box)
    assert box.sent == [("wake_threshold_not_judged", {"device": "Sala", "word": "Sexta-feira"})]  # the Pi's name
    assert wr.result_of("sat-aaaaaa", "sexta_feira", res)["proposal"]["threshold"] is None


def test_result_has_verifier_sha256(tmp_path):
    q, res = str(tmp_path / "q"), str(tmp_path / "r")
    wr.queue_job("sat-aaaaaa", {"word": "friday", "words": ["friday"]}, b"m", b"v1", 100.0, q, res)
    run = lambda *a: {"ok": True, "hours": 40, "rates": {}, "calls": 0}
    assert wr.run_queued(run, queue=q, results=res, now=lambda: 1797150000.0) == ["sat-aaaaaa__friday"]
    assert wr.result_of("sat-aaaaaa", "friday", res)["verifier_sha256"] == hashlib.sha256(b"v1").hexdigest()


def test_failed_job_stays_queued(tmp_path):
    wr.queue_job("sat-aaaaaa", {"word": "friday", "words": ["friday"]}, b"m", b"v", 100.0,
                 str(tmp_path / "q"), str(tmp_path / "r"))
    def boom(*a):
        raise RuntimeError("x")
    assert wr.run_queued(boom, queue=str(tmp_path / "q"), results=str(tmp_path / "r")) == []
    assert (tmp_path / "q" / "sat-aaaaaa__friday" / "verifier.pkl").exists()


async def test_night_loop_runs_only_at_night(monkeypatch):
    import asyncio
    calls = []
    hours = iter([14, 3])
    monkeypatch.setattr(wr, "run_queued", lambda runner=None, outbox=None: calls.append(outbox) or [])
    task = asyncio.ensure_future(wr.night_loop("box", 0.01, hour=lambda: next(hours, 14)))
    await asyncio.sleep(0.1)
    task.cancel()
    assert calls == ["box"]


def test_ambient_hours_counts_cached_days_with_audio(tmp_path):
    fc, inc = tmp_path / "fc", tmp_path / "in"
    (inc / "sat-aaaaaa" / "gravacoes" / "ambiente").mkdir(parents=True)
    fc.mkdir()
    (inc / "sat-aaaaaa" / "gravacoes" / "ambiente" / F).write_bytes(b"")
    (fc / "amb20261205_sat-aaaaaa.json").write_text(json.dumps({"arquivos": [
        {"nome": F, "dur": 1800.0, "passos": 10}, {"nome": "ambiente_20261205_160000.wav", "dur": 1800.0, "passos": 10}]}))
    (fc / "amb20261205p0_sat-aaaaaa.json").write_text(json.dumps({"arquivos": [{"nome": F, "dur": 1800.0, "passos": 1}]}))
    assert wr.ambient_hours("sat-aaaaaa", str(fc), str(inc)) == 0.5


def test_docker_commands_are_isolated_and_low_priority(tmp_path):
    cmd = wr.score_command(str(tmp_path / "job"), "sat-aaaaaa", 0.6)
    s = " ".join(cmd)
    # nice inside the container: a nice on the docker client does not reach the container's processes
    assert "--entrypoint nice" in s and "wakeword-trainer:1 -n 15 python" in s
    assert "--network none" in s and "--cpu-shares 128" in s and "--read-only" in s
    cmd = wr.asr_command(str(tmp_path / "job"), "sat-aaaaaa")
    s = " ".join(cmd)
    assert "--network none" in s and "friday-asr:1 -n 15 python" in s and "/models:ro" in s


def test_judge_uses_medium_without_prompt_on_a_short_crop():
    src = (Path(__file__).resolve().parents[2] / "server/asr/judge_fires.py").read_text()
    assert 'WhisperModel("medium"' in src and "initial_prompt=" not in src and "hotwords=" not in src
    assert "RATE, BEFORE, AFTER = 16000, 1.5, 0.5" in src
    assert "return_logits_vocab=True" in src and "txt" not in src  # scores only: no text is written
    assert not (Path(__file__).resolve().parents[2] / "server/asr/transcribe_fires.py").exists()


def test_partial_judge_lines_are_kept_and_a_cut_line_is_skipped(tmp_path):
    p = tmp_path / "judge.ndjson"
    p.write_text('{"f": "a.wav", "t": 1.0, "scores": {"friday": -2.0}}\n{"f": "b.wav", "t": 2.0, "sc')
    assert wr.read_ndjson(str(p)) == [{"f": "a.wav", "t": 1.0, "scores": {"friday": -2.0}}]
    assert wr.read_ndjson(str(tmp_path / "none")) == []


def test_timeout_stops_the_container(monkeypatch, tmp_path):
    import subprocess
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(wr.subprocess, "run", fake)
    job = str(tmp_path / "sat-aaaaaa-x1")
    import pytest
    with pytest.raises(subprocess.TimeoutExpired):
        wr._run(wr.asr_command(job, "sat-aaaaaa"), job, 1)
    assert calls[-1] == ["docker", "kill", "friday-wake-rates-sat-aaaaaa-x1"]
    assert "--name" in calls[0] and "friday-wake-rates-sat-aaaaaa-x1" in calls[0]


def test_notice_names_the_room_else_the_owners_name_else_the_id(tmp_path, monkeypatch):
    cache = tmp_path / "satellites.cache.json"
    cache.write_text(json.dumps({"sat-aaaaaa": {"name_by_user": "Teste 1"}}))
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", str(cache))
    assert wr._device("sat-aaaaaa", {"device": "Sala de teste"}) == "Sala de teste"
    assert wr._device("sat-aaaaaa", {}) == "Teste 1"  # an old Pi, no room
    assert wr._device("sat-bbbbbb", {"device": "  "}) == "sat-bbbbbb"


# -- how firmly the data support the choice (26/12): the days, resampled -----------------------------------------
def _day_name(d, hour=15):
    return f"ambiente_202612{d:02d}_{hour:02d}0000.wav"


def _room(days):
    """`days`: one (calls, calls woken at 0.5, no-word fires that stop at 0.4) per day. A woken call fires at every
    threshold up to 0.5, a missed one only up to 0.4; a TV fire reaches 0.4 and not 0.5."""
    fires, scores = [], {}

    def event(f, t, top, score):
        scores[wr.key(f, t)] = {"friday": score}
        fires.extend({"L": lp, "f": f, "t": t} for lp in wr.THRESHOLDS if lp <= top)

    for d, (calls, woken, tv) in enumerate(days, 1):
        for i in range(calls):
            event(_day_name(d), 100.0 * i + 10, 0.5 if i < woken else 0.4, -2.0)
        for i in range(tv):
            event(_day_name(d, 20), 100.0 * i + 10, 0.4, -12.0)
    return fires, scores, {f"202612{d:02d}": 4.0 for d in range(1, len(days) + 1)}


def _measure(days):
    fires, scores, by_day = _room(days)
    return wr.rates(fires, scores, ["friday"], sum(by_day.values()), hours_by_day=by_day)


# 20 days, 100 calls: 0.5 wakes exactly the 95 that the brake needs, and only 0.5 is under the ceiling
BORDERLINE = [(5, 5, 1)] * 15 + [(5, 4, 1)] * 5


def test_per_day_counts_add_up_to_the_totals():
    r = _measure(BORDERLINE)
    days = r["by_day"].values()
    assert len(r["by_day"]) == 20 and sum(d["hours"] for d in days) == r["hours"]
    assert sum(d["calls"] for d in days) == r["calls"] == 100
    for k in ("0.3", "0.4", "0.5"):
        assert sum(d["woken"].get(k, 0) for d in days) == r["woken"][k]
        assert sum(d["no_word"].get(k, 0) for d in days) == r["no_word"][k]


def test_a_repeated_threshold_does_not_count_twice_per_day():
    """`run_job` adds the threshold in use to the list; on 26/12 it was already one of THRESHOLDS on a real satellite."""
    fires, scores, by_day = _room(BORDERLINE)
    twice = wr.rates(fires, scores, ["friday"], sum(by_day.values()), list(wr.THRESHOLDS) + [0.5], hours_by_day=by_day)
    assert twice == _measure(BORDERLINE)
    assert wr.choose(twice, "friday")["support"]["0.4"] > 0.1  # the borderline stays a borderline


def test_the_threshold_in_use_goes_once_to_the_scoring_script(tmp_path, monkeypatch):
    for name in ("WORK", "STATE", "INCOMING"):
        monkeypatch.setattr(wr, name, str(tmp_path / name))
    (tmp_path / "INCOMING" / "sat-aaaaaa" / "gravacoes" / "ambiente").mkdir(parents=True)
    asked = []

    def fake_run(cmd, job, timeout):
        asked.append(json.loads(Path(job, "meta.json").read_text())["thresholds"])
        Path(job, "fires.json").write_text(json.dumps({"hours": 40.0, "fires": []}))

    monkeypatch.setattr(wr, "_run", fake_run)
    for previous in (0.5, 0.42):
        wr.run_job("sat-aaaaaa", {"word": "friday", "previous": previous}, b"m", b"v")
    assert asked == [list(wr.THRESHOLDS), list(wr.THRESHOLDS) + [0.42]]


def test_a_fire_merged_across_midnight_is_counted_once_on_its_own_day():
    a, b = "ambiente_20261204_235958.wav", "ambiente_20261205_000001.wav"
    fires = [{"L": 0.3, "f": a, "t": 0.0}, {"L": 0.3, "f": b, "t": 0.0}, {"L": 0.4, "f": b, "t": 0.0}]
    r = wr.rates(fires, {wr.key(a, 0.0): CALL}, ["friday"], 40.0, (0.3, 0.4),
                 hours_by_day={"20261204": 20.0, "20261205": 20.0})
    assert r["calls"] == 1 and r["by_day"]["20261204"]["calls"] == 1 and r["by_day"]["20261205"]["calls"] == 0
    assert r["by_day"]["20261204"]["woken"] == {"0.3": 1, "0.4": 1}  # the call belongs to the day of its event


def test_support_splits_when_the_brake_passes_by_one_call():
    r = _measure(BORDERLINE)
    p = wr.choose(r, "friday")
    assert (p["threshold"], p["braked"], p["woken"]) == (0.5, False, 95)
    sup = p["support"]
    assert set(sup) == {"0.4", "0.5"} and abs(sum(sup.values()) - 1) <= 0.002
    assert 0.3 < sup["0.4"] < 0.7 and 0.3 < sup["0.5"] < 0.7
    assert wr.choose(_measure(BORDERLINE), "friday")["support"] == sup  # same data, same answer


def test_support_of_a_clear_case_goes_to_one_threshold():
    p = wr.choose(_measure([(5, 5, 1)] * 20), "friday")
    assert p["threshold"] == 0.5 and p["support"] == {"0.5": 1.0}


def test_support_leaves_out_resamples_with_no_calls():
    p = wr.choose(_measure([(10, 10, 0)] + [(0, 0, 0)] * 9), "friday")
    assert p["support"] == {"0.2": 1.0}  # about a third of the resamples have no call at all


def test_no_support_without_hours_by_day_or_without_a_threshold():
    fires, scores, by_day = _room(BORDERLINE)
    old = wr.rates(fires, scores, ["friday"], 80.0)  # an older scoring script
    assert "by_day" not in old and "support" not in wr.choose(old, "friday")
    r = _measure(BORDERLINE)
    assert "support" not in wr.choose(r, "sexta_feira")  # not_judged
    assert "support" not in wr.choose(dict(r, hours=33.0), "friday")  # room_audio
    assert "support" not in wr.choose(dict(r, calls=0), "friday")  # no_calls


def test_the_decision_log_has_the_support_of_every_threshold(tmp_path):
    q, res = str(tmp_path / "q"), str(tmp_path / "r")
    wr.queue_job("sat-aaaaaa", {"word": "friday", "words": ["friday"]}, b"m", b"v", 100.0, q, res)
    outs = iter([_measure(BORDERLINE), dict(GOOD)])
    for day in range(2):
        wr.run_queued(lambda *a: dict(next(outs), ok=True), queue=q, results=res,
                      now=lambda: 1797150000.0 + day * 86400)
    first, second = [json.loads(x) for x in (tmp_path / "decisions" / "decisions.ndjson").read_text().splitlines()]
    shares = wr.choose(_measure(BORDERLINE), "friday")["support"]
    assert first["measures"]["support"] == " ".join(f"{k}:{v}" for k, v in shares.items()) and len(shares) > 1
    assert second["measures"]["support"] is None


def test_the_job_takes_the_days_from_the_scoring_script(tmp_path, monkeypatch):
    monkeypatch.setattr(wr, "WORK", str(tmp_path / "work"))
    monkeypatch.setattr(wr, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(wr, "INCOMING", str(tmp_path / "in"))
    (tmp_path / "in" / "sat-aaaaaa" / "gravacoes" / "ambiente").mkdir(parents=True)

    def fake_run(cmd, job, timeout):
        Path(job, "fires.json").write_text(json.dumps({"hours": 40.0, "fires": [], "hours_by_day": {"20261204": 40.0}}))

    monkeypatch.setattr(wr, "_run", fake_run)
    out = wr.run_job("sat-aaaaaa", {"word": "friday"}, b"m", b"v")
    assert out["by_day"] == {"20261204": {"hours": 40.0, "calls": 0, "woken": {}, "no_word": {}}}
