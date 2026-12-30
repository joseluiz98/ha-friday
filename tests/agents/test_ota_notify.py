from zoneinfo import ZoneInfo
import datetime as dt
import json
import pytest
from friday_server_agent.ota import notify as n
SP = ZoneInfo("America/Sao_Paulo")
at = lambda h: dt.datetime(2026, 11, 10, h, 0, tzinfo=SP).timestamp()

def test_text():
    assert n.format_exhausted("Mark da sala", "v0.3.0", "health", "no_program", "v0.2.1") == \
        "F.R.I.D.A.Y.: a atualização v0.3.0 de Mark da sala falhou em health (no_program) depois de 5 tentativas. Segue na versão v0.2.1."

def test_text_without_previous_version():
    assert n.format_exhausted("d", "v0.3.0", "s", "e", None).endswith("Segue na versão anterior.")

def test_night_push_waits_until_morning():
    sent, pushes = [], []
    run = lambda cmd, **kw: (sent.append(cmd), type("R", (), {"returncode": 0})())[1]
    nt = n.Notifier("123", run=run, clock=lambda: at(23), tz=SP)
    nt.queue("x", pushes)
    assert nt.flush(pushes) == 0 and sent == [] and len(pushes) == 1
    nt2 = n.Notifier("123", run=run, clock=lambda: at(23) + 9 * 3600, tz=SP)
    assert nt2.flush(pushes) == 1 and pushes == [] and sent[0][-2:] == ["-m", "x"]
    assert sent[0] == ["oc", "message", "send", "--channel", "telegram", "--target", "123", "-m", "x"]

def test_failed_send_is_kept():
    pushes = [{"at": 0, "text": "x"}]
    run = lambda cmd, **kw: type("R", (), {"returncode": 1})()
    assert n.Notifier("123", run=run, clock=lambda: 1).flush(pushes) == 0 and len(pushes) == 1

def test_an_urgent_message_that_telegram_does_not_take_goes_the_other_way_once():
    """The send goes through the container of the voice, which is what can be down."""
    now, works, other, pushes = [at(12)], [False], [], []
    run = lambda cmd, **kw: type("R", (), {"returncode": 0 if works[0] else 1})()
    nt = n.Notifier("123", run=run, clock=lambda: now[0], tz=SP, unsent=other.append)
    nt.queue("normal", pushes)
    nt.queue("urgent", pushes, urgent=True)
    nt.flush(pushes)
    saved = json.loads(json.dumps(pushes))      # the agent starts again
    assert nt.flush(saved) == 0 and other == ["urgent"] and [p["text"] for p in saved] == ["normal", "urgent"]
    works[0] = True
    assert nt.flush(saved) == 2 and other == ["urgent"]
    nt.queue("again", saved, urgent=True)
    assert nt.flush(saved) == 1 and other == ["urgent"]     # Telegram took it: no second push


def test_with_no_telegram_chat_only_an_urgent_message_goes_the_other_way():
    other, pushes = [], []
    nt = n.notifier_for("", unsent=other.append)
    nt.queue("normal", pushes)
    nt.queue("urgent", pushes, urgent=True)
    nt.flush(pushes)
    saved = json.loads(json.dumps(pushes))      # the agent starts again
    assert nt.flush(saved) == 0 and other == ["urgent"] and [p["text"] for p in saved] == ["normal", "urgent"]


def test_empty_chat_rejected():
    with pytest.raises(ValueError):
        n.Notifier("")


def test_withdrawn_message():
    m = n.format_withdrawn("sat-1", "v0.4.0", "health", "program not answering", "v0.3.0")
    assert "v0.4.0" in m and "sat-1" in m and "program not answering" in m and "v0.3.0" in m and "alpha" in m


def test_format_promoted():
    assert n.format_promoted("v0.3.7") == \
        "F.R.I.D.A.Y. v0.3.7 passou na prova do alpha e agora é a versão stable."


def test_format_block_too_late():
    text = n.format_block_too_late("v0.4.3")
    assert "v0.4.3" in text and "tarde demais" in text


def test_format_blocked_is_plain_and_names_the_cause():
    msg = n.format_blocked("v0.4.9", "snapshot_unsupported", [])
    assert "v0.4.9" in msg and "não poderia ser desfeita" in msg
    msg = n.format_blocked("v0.4.9", "missing_privileges", ["VM.PowerMgmt"])
    assert "VM.PowerMgmt" in msg


def test_format_first_failure():
    msg = n.format_first_failure("v0.4.9", "snapshot", "boom", 1900.0, 1000.0, "v0.4.8")
    assert "v0.4.9" in msg and "snapshot" in msg and "~15 min" in msg and "v0.4.8" in msg
    msg = n.format_first_failure("v0.4.9", "snapshot", "boom", None, 1000.0, None)
    assert "aguarda você" in msg and "versão anterior" in msg
