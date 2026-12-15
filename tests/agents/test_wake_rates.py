"""Room wake rates for the voice learning (Task 11b, owner 15/12): the VM scores a satellite's synced ambient with the
verifier it just trained, transcribes each fire with the local Whisper and answers the fires per hour WITHOUT the wake
word, by word threshold."""
import json
import sys
from pathlib import Path

from aiohttp import FormData

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_server_agent import wake_rates as wr  # noqa: E402

F = "ambiente_20261205_150000.wav"


def test_wake_word_in_transcript_counts_spoken_variants():
    assert wr.has_wake_word("Friday, ligar a TV", ["friday"])
    assert wr.has_wake_word("Fraide, ligar a TV.", ["friday"])
    assert not wr.has_wake_word("Fredy, ligar a TV.", ["friday"])  # not widened by hand (owner 15/12)
    assert wr.has_wake_word("Sexta-feira.", ["friday", "sexta_feira"])
    assert not wr.has_wake_word("Sexta-feira.", ["friday"])
    assert not wr.has_wake_word("Muito obrigada.", ["friday", "sexta_feira"])
    assert not wr.has_wake_word("", ["friday"])


def test_events_merge_fires_within_six_seconds_across_thresholds():
    fires = [{"L": 0.2, "f": F, "t": 10.0}, {"L": 0.3, "f": F, "t": 12.0}, {"L": 0.2, "f": F, "t": 30.0}]
    assert wr.events(fires) == [(F, 10.0), (F, 30.0)]


def test_rates_count_only_fires_without_the_wake_word():
    fires = [{"L": 0.2, "f": F, "t": 10.0}, {"L": 0.2, "f": F, "t": 30.0}, {"L": 0.2, "f": F, "t": 31.0},
             {"L": 0.3, "f": F, "t": 10.5}]
    transcripts = {wr.key(F, 10.0): "Friday, que horas são", wr.key(F, 30.0): "o príncipe que gasta"}
    r = wr.rates(fires, transcripts, ["friday"], hours=100.0, thresholds=(0.2, 0.3))
    assert r["rates"] == {"0.2": 0.01, "0.3": 0.0}
    assert r["no_word"] == {"0.2": 1, "0.3": 0} and r["fires"] == {"0.2": 2, "0.3": 1}


def test_rates_without_a_transcript_count_as_no_word():
    r = wr.rates([{"L": 0.2, "f": F, "t": 10.0}], {}, ["friday"], hours=50.0, thresholds=(0.2,))
    assert r["no_word"] == {"0.2": 1}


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


async def test_too_little_ambient_is_not_queued_and_drops_the_old_result(aiohttp_client, tmp_path):
    (tmp_path / "r").mkdir()
    (tmp_path / "r" / "sat-aaaaaa__friday.json").write_text('{"ok": true}')
    c = await _client(aiohttp_client, tmp_path, hours=20.0)
    r = await c.post(URL, data=_form(), headers=H)
    assert (await r.json())["queued"] is False and not (tmp_path / "q").exists()
    assert not (tmp_path / "r" / "sat-aaaaaa__friday.json").exists()


async def test_route_refuses_a_bad_form(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)
    assert (await c.post(URL, data=_form(meta={"word": "../x"}), headers=H)).status == 400


async def test_result_waits_for_the_night(aiohttp_client, tmp_path):
    c = await _client(aiohttp_client, tmp_path)
    assert (await c.get(URL + "&word=friday", headers=H)).status == 404
    await c.post(URL, data=_form(), headers=H)
    seen = []
    done = wr.run_queued(lambda sat, meta, m, v: seen.append((sat, meta["word"], m, v)) or
                         {"ok": True, "hours": 100.0, "rates": {"0.3": 0.01}},
                         queue=str(tmp_path / "q"), results=str(tmp_path / "r"), now=lambda: 5.0)
    assert done == ["sat-aaaaaa__friday"] and seen == [("sat-aaaaaa", "friday", b"onnx", b"pkl")]
    assert not (tmp_path / "q" / "sat-aaaaaa__friday").exists()
    r = await c.get(URL + "&word=friday", headers=H)
    assert r.status == 200 and (await r.json())["rates"] == {"0.3": 0.01} and (await r.json())["computed_at"] == 5.0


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
    monkeypatch.setattr(wr, "run_queued", lambda runner=None: calls.append(1) or [])
    task = asyncio.ensure_future(wr.night_loop(0.01, hour=lambda: next(hours, 14)))
    await asyncio.sleep(0.1)
    task.cancel()
    assert calls == [1]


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


def test_transcription_uses_medium_without_prompt():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "server/asr/transcribe_fires.py").read_text()
    assert 'WhisperModel("medium"' in src and "initial_prompt=" not in src and "hotwords=" not in src


def test_partial_transcripts_are_kept_and_a_cut_line_is_skipped(tmp_path):
    p = tmp_path / "asr.ndjson"
    p.write_text('{"f": "a.wav", "t": 1.0, "txt": "Friday"}\n{"f": "b.wav", "t": 2.0, "tx')
    assert wr.read_ndjson(str(p)) == [{"f": "a.wav", "t": 1.0, "txt": "Friday"}]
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
