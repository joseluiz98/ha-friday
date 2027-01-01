"""Skill criar-lembrete: a reminder job has a fixed delivery shape (Telegram + webhook to the satellite)."""
import importlib.util
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL = ROOT / "brain/skills/criar-lembrete"
sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder (install renders every file there)
spec = importlib.util.spec_from_file_location("criar", SKILL / "criar.py")
criar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(criar)

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
WEBHOOK = "http://127.0.0.1:7860/reminder"


def _job(**kw):
    args = dict(name="Mamão", message="comprar mamão", at="2026-12-10T09:00:00", cron=None,
                telegram_chat="123", now=NOW, origin="telegram")
    args.update(kw)
    return criar.build_job(**args)


def test_one_shot_shape():
    job = _job()
    assert job["schedule"] == {"kind": "at", "at": "2026-12-10T12:00:00Z"}
    assert job["deleteAfterRun"] is True
    assert job["sessionTarget"] == "isolated"
    assert job["delivery"] == {"mode": "announce", "channel": "telegram", "to": "123",
                               "completionDestination": {"mode": "webhook", "to": WEBHOOK}}
    assert job["payload"] == {"kind": "command", "argv": ["printf", "%s", "comprar mamão"]}
    assert job["failureAlert"] is False


def test_work_makes_a_job_that_the_brain_runs():
    payload = _job(work="ver o preço")["payload"]
    assert payload == {"kind": "agentTurn", "toolsAllow": criar.REMINDER_TOOLS,
                       "message": f"{criar.PREAMBLE}\n\ncomprar mamão\n\n{criar.WORK_OPENING}ver o preço"}


def test_tools_and_thinking_without_work_are_refused():
    for extra in ({"tools_extra": ["exec"]}, {"thinking": "low"}):
        with pytest.raises(ValueError, match="--work"):
            _job(**extra)


def test_business_day_shape():
    job = _job(at=None, day=20, clock="9:05", months="1,7")
    assert job["schedule"]["expr"] == "5 9 14-20 1,7 *"
    argv = job["payload"]["argv"]
    assert argv[0] == "python3" and pathlib.Path(argv[1]) == SKILL / "business_day.py"
    assert argv[2:5] == ["20", "previous", "1,7"] and argv[6] == "comprar mamão"
    assert argv[5] != _job(at=None, day=20, clock="9:05", months="1,7")["payload"]["argv"][5]


@pytest.mark.parametrize("extra", [{"clock": "09:00"}, {"move": "next"}, {"months": "1,7"}])
def test_business_day_options_alone_are_refused(extra):
    with pytest.raises(ValueError, match="--business-day"):
        _job(**extra)


@pytest.mark.parametrize("bad", [{"clock": None}, {"clock": "25:00"}, {"day": 32}, {"months": "13"}, {"work": "x"}, {"cron": "0 9 * * *"}])
def test_business_day_refusals(bad):
    with pytest.raises(ValueError):
        _job(**{"at": None, "day": 20, "clock": "09:00", **bad})


def test_list_shows_the_right_day_of_a_business_day_reminder(capsys):
    job = {"id": "r1", **_job(at=None, day=20, clock="09:00"), "state": {
        "nextRunAtMs": datetime(2027, 6, 14, 12, tzinfo=timezone.utc).timestamp() * 1000}}
    assert criar.main(["list"], call=lambda m, p: {"jobs": [job]}) == 0
    assert "2027-06-18T12:00:00Z" in capsys.readouterr().out


def test_reminder_carries_the_satellite_that_was_asked():
    hook = _job(origin="sat-0a1b2c")["delivery"]["completionDestination"]
    assert hook == {"mode": "webhook", "to": "http://127.0.0.1:7860/reminder?satellite=sat-0a1b2c"}


def test_reminder_with_a_satellite_is_still_listed_as_a_reminder():
    assert criar._is_reminder(_job(origin="sat-0a1b2c"))


def test_the_bot_reads_the_parameter_the_job_carries():
    """The skill and the bot ship as two components: the name of the parameter must be the same in both."""
    url = urlsplit(_job(origin="sat-0a1b2c")["delivery"]["completionDestination"]["to"])
    (param,) = parse_qs(url.query)
    bot = (ROOT / "voice_gateway/bot.py").read_text(encoding="utf-8")
    route = bot.split(f'@app.post("{url.path}")', 1)[1].split("@app.", 1)[0]
    assert f'asked_on=request.query_params.get("{param}")' in route


def test_reminder_from_telegram_carries_no_satellite():
    assert _job(origin="telegram")["delivery"]["completionDestination"]["to"] == WEBHOOK


@pytest.mark.parametrize("origin", ["", "sala", "sat-", "sat-0a1b2c\n", "sat-0a1b2c&x=1", "SAT-0A1B2C", None])
def test_unknown_origin_refused(origin):
    with pytest.raises(ValueError, match="--from"):
        _job(origin=origin)


def test_main_create_without_origin_makes_no_job(capsys):
    def fake(method, params):
        raise AssertionError("must not call the gateway")

    argv = ["create", "--name", "x", "--at", "2031-01-01T10:00:00", "--message", "m"]
    assert criar.main(argv, call=fake, telegram_chat="123") == 2
    err = capsys.readouterr().err
    assert "error:" in err and "--from" in err and "telegram" in err and "satélite de voz sat-" in err


def test_cron_shape():
    job = _job(at=None, cron="0 9 14-20 * *")
    assert job["schedule"] == {"kind": "cron", "expr": "0 9 14-20 * *", "tz": "America/Sao_Paulo"}
    assert "deleteAfterRun" not in job


def test_at_with_offset_is_converted_to_utc():
    assert _job(at="2026-12-10T09:00:00-03:00")["schedule"]["at"] == "2026-12-10T12:00:00Z"


def test_empty_message_refused():
    with pytest.raises(ValueError):
        _job(message="   ")


def test_past_time_refused():
    with pytest.raises(ValueError):
        _job(at="2026-12-01T09:00:00")


def test_exactly_one_of_at_or_cron():
    with pytest.raises(ValueError):
        _job(cron="0 9 * * *")  # both
    with pytest.raises(ValueError):
        _job(at=None, cron=None)  # neither


@pytest.mark.parametrize("tool", sorted(criar.FORBIDDEN_TOOLS))
def test_forbidden_extra_tools_refused(tool):
    with pytest.raises(ValueError):
        _job(tools_extra=[tool], work="x")


def test_extra_tool_is_appended():
    assert _job(tools_extra=["exec"], work="x")["payload"]["toolsAllow"] == criar.REMINDER_TOOLS + ["exec"]


def test_no_forbidden_tool_in_default_list():
    assert set(criar.REMINDER_TOOLS).isdisjoint(criar.FORBIDDEN_TOOLS)


def test_thinking_only_when_given():
    assert "thinking" not in _job(work="x")["payload"]
    assert _job(thinking="low", work="x")["payload"]["thinking"] == "low"


def test_main_create_calls_cron_add_once(capsys):
    calls = []

    def fake(method, params):
        calls.append((method, params))
        return {"id": "abc"}

    rc = criar.main(["create", "--name", "x", "--at", "2031-01-01T10:00:00", "--message", "m",
                     "--from", "sat-0a1b2c"], call=fake, telegram_chat="123")
    assert rc == 0
    assert len(calls) == 1 and calls[0][0] == "cron.add"
    assert calls[0][1]["delivery"]["to"] == "123"
    assert calls[0][1]["delivery"]["completionDestination"]["to"].endswith("/reminder?satellite=sat-0a1b2c")
    assert capsys.readouterr().out.splitlines()[0] == "created abc"


@pytest.mark.parametrize("argv", [
    ["create", "--name", "x", "--at", "2020-01-01T10:00:00", "--message", "m", "--from", "telegram"],
    ["create", "--name", "x", "--at", "2031-01-01T10:00:00", "--message", "m", "--from", "telegram",
     "--work", "w", "--tools-extra", "message"],
])
def test_main_refusal_makes_no_gateway_call(argv, capsys):
    calls = []

    def fake(method, params):
        calls.append((method, params))
        return {"id": "abc"}

    assert criar.main(argv, call=fake, telegram_chat="123") == 2
    assert calls == []
    assert "error:" in capsys.readouterr().err


def test_main_list_reads_top_level_next_run(capsys):
    job = {"id": "r1", "name": "Mamão", "nextRunAtMs": 1765368000000,  # 2025-12-10T12:00:00Z
           "delivery": {"completionDestination": {"mode": "webhook", "to": WEBHOOK}}, "state": {}}
    assert criar.main(["list"], call=lambda m, p: {"jobs": [job]}) == 0
    assert capsys.readouterr().out.strip() == "r1\t2025-12-10T12:00:00Z\tMamão"


def test_main_list_prints_dash_without_next_run(capsys):
    job = {"id": "r1", "name": "Mamão", "state": {},
           "delivery": {"completionDestination": {"mode": "webhook", "to": WEBHOOK}}}
    assert criar.main(["list"], call=lambda m, p: {"jobs": [job]}) == 0
    assert capsys.readouterr().out.strip() == "r1\t-\tMamão"


def test_main_list_falls_back_to_state_next_run(capsys):
    job = {"id": "r1", "name": "Mamão", "state": {"nextRunAtMs": 1765368000000},
           "delivery": {"completionDestination": {"mode": "webhook", "to": WEBHOOK}}}
    assert criar.main(["list"], call=lambda m, p: {"jobs": [job]}) == 0
    assert capsys.readouterr().out.strip() == "r1\t2025-12-10T12:00:00Z\tMamão"


def test_main_list_filters_reminder_jobs(capsys):
    with_hook = {"id": "r1", "name": "Mamão",
                 "delivery": {"completionDestination": {"mode": "webhook", "to": WEBHOOK}}}
    without = {"id": "o1", "name": "Outro", "delivery": {"mode": "announce"}}

    def fake(method, params):
        assert (method, params) == ("cron.list", {})
        return {"jobs": [with_hook, without]}

    assert criar.main(["list"], call=fake) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1 and lines[0].split("\t")[0] == "r1" and lines[0].endswith("\tMamão")


def test_main_list_and_cancel_a_reminder_made_by_the_voice(capsys):
    job = {"id": "v1", "name": "comprar ração", "payload": {"kind": "command", "argv": ["printf", "%s", "comprar ração"]},
           "delivery": {"completionDestination": {"mode": "webhook", "to": WEBHOOK + "?satellite=sat-0a1b2c"}},
           "state": {"nextRunAtMs": 1765368000000}}
    calls = []

    def fake(method, params):
        calls.append((method, params))
        return {"jobs": [job]}

    assert criar.main(["list"], call=fake) == 0
    assert capsys.readouterr().out.strip() == "v1\t2025-12-10T12:00:00Z\tcomprar ração"
    assert criar.main(["cancel", "v1"], call=fake) == 0
    assert calls[-1] == ("cron.remove", {"id": "v1"})


def test_main_cancel_calls_cron_remove():
    calls = []

    def fake(method, params):
        calls.append((method, params))
        return {}

    assert criar.main(["cancel", "abc"], call=fake) == 0
    assert calls == [("cron.remove", {"id": "abc"})]


def test_main_returns_2_on_refusal(capsys):
    def fake(method, params):
        raise AssertionError("must not call the gateway")

    rc = criar.main(["create", "--name", "x", "--at", "2031-01-01T10:00:00", "--message", "   ", "--from", "telegram"],
                    call=fake, telegram_chat="123")
    assert rc == 2
    assert "error:" in capsys.readouterr().err


def test_install_renders_telegram_chat(tmp_path):
    ws = tmp_path / "ws"
    env_file = tmp_path / "cfg.env"
    env_file.write_text("FRIDAY_OWNER_NAME=Alex\nFRIDAY_OWNER_NOTIFY=notify/x\nFRIDAY_SAT_OFFICE=sat-0a1b2c\n"
                        "FRIDAY_TELEGRAM_CHAT=999\n")
    env = {**os.environ, "FRIDAY_WORKSPACE": str(ws), "FRIDAY_LOCAL_CONFIG": str(env_file),
           "FRIDAY_VERSION_LINE": "v0.2.0 0123456789abcdef0123456789abcdef01234567"}
    r = subprocess.run(["bash", str(ROOT / "brain/skills/install.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    text = (ws / "skills" / "criar-lembrete" / "criar.sh").read_text()
    assert "999" in text and "{TELEGRAM_CHAT}" not in text
