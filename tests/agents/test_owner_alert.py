"""Voice notices reach the owner on Telegram too (v0.5.0 Task 14): the sender, the mirror and the drain hook."""

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_agent_core import notices as nt  # noqa: E402
from friday_agent_core.notices import KINDS, Outbox  # noqa: E402
from friday_server_agent import announce as an  # noqa: E402
from friday_server_agent import owner_alert as oa  # noqa: E402

NOW = 1_000_000.0
URL = "http://127.0.0.1:7860/owner_alert"
SERVER_VOICE_KINDS = {
    "profiles_changed", "voice_process_stale", "threshold_calibrated", "calibration_refused",
    "wake_threshold_braked", "wake_threshold_not_judged", "voice_learned", "voice_merged", "voice_pending",
}


class FakeCore:
    def __init__(self, connected=True, fail=False):
        self._connected, self.fail, self.events = connected, fail, []

    def connected(self):
        return self._connected

    async def push_event(self, key, event_type, data):
        if self.fail:
            raise RuntimeError("push failed")
        self.events.append((key, event_type, data))


def make_post(reply=(200, {"enviado": "telegram"}), error=None):
    calls = []

    def post(url, bearer, body):
        calls.append((url, bearer, body))
        if error:
            raise error
        return reply

    return post, calls


def sender(tmp_path, **kw):
    post, calls = make_post(**kw)
    path = str(tmp_path / "announce.token")
    return oa.make_sender(post, path), calls, an.token(path)


# --- the sender -------------------------------------------------------------------------------------------------

def test_sender_posts_the_text_with_the_announce_token(tmp_path):
    send, calls, tok = sender(tmp_path)
    assert asyncio.run(send("Oi")) is True
    assert calls == [(URL, tok, {"text": "Oi"})]


def test_sender_never_raises_and_says_false(tmp_path):
    for kw in ({"error": ConnectionRefusedError()}, {"error": OSError("x")}, {"error": ValueError("json")},
               {"reply": (502, {"enviado": "falhou"})}, {"reply": (401, {})}, {"reply": (400, {"erro": "x"})}):
        send, _, _ = sender(tmp_path, **kw)
        assert asyncio.run(send("Oi")) is False, kw


def test_sender_survives_an_unwritable_token(tmp_path):
    post, calls = make_post()
    send = oa.make_sender(post, str(tmp_path / "no" / "such" / "dir" / "t"))
    assert asyncio.run(send("Oi")) is False and calls == []


def test_sender_never_logs_the_token(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    send, _, tok = sender(tmp_path, error=ConnectionRefusedError())
    asyncio.run(send("Oi"))
    assert tok not in caplog.text


# --- which notices go --------------------------------------------------------------------------------------------

def test_telegram_kinds_are_the_server_voice_notices():
    assert set(oa.TELEGRAM_KINDS) == SERVER_VOICE_KINDS
    assert set(oa.TELEGRAM_KINDS) <= set(KINDS)  # a kind that does not exist is never listed


# --- the mirror and the drain hook ---------------------------------------------------------------------------------

def item(kind="profiles_changed", message="Atualizei o reconhecimento de voz de Ana.", count=1):
    return {"id": "a", "kind": kind, "data": {}, "count": count, "first_at": NOW, "message": message}


def test_mirror_posts_the_same_message_for_a_listed_kind(tmp_path):
    send, calls, _ = sender(tmp_path)
    asyncio.run(oa.make_mirror(send)(item()))
    assert [c[2] for c in calls] == [{"text": "Atualizei o reconhecimento de voz de Ana."}]


def test_mirror_adds_the_count_like_the_phone_push(tmp_path):
    send, calls, _ = sender(tmp_path)
    asyncio.run(oa.make_mirror(send)(item("voice_process_stale", "Há 3 dias não registro algo; acho que algo parou.", 2)))
    assert calls[0][2]["text"].endswith("(2 vezes na última hora)")


def test_mirror_ignores_other_kinds(tmp_path):
    send, calls, _ = sender(tmp_path)
    mirror = oa.make_mirror(send)
    for kind in set(KINDS) - SERVER_VOICE_KINDS:
        asyncio.run(mirror(item(kind)))
    assert calls == []


def _outbox(tmp_path):
    return Outbox(str(tmp_path / "n.json"), clock=lambda: NOW)


def test_voice_notices_also_go_to_telegram(tmp_path):
    ob = _outbox(tmp_path)
    ob.add("profiles_changed", {"people": ["Ana", "Bia"]})
    ob.add("voice_process_stale", {"process": "profile_growth", "days": 3})
    ob.add("threshold_calibrated", {"device": "sat-aaaaaa", "old": 0.25, "new": 0.27, "windows": 40})
    ob.add("routing_fallback", {"device": "sala"})  # not a voice notice: push only
    core, (send, calls, _) = FakeCore(), sender(tmp_path)

    sent = asyncio.run(nt.drain(core, ob, also=oa.make_mirror(send)))

    assert sent == 4 and len(core.events) == 4  # the push goes out for all of them
    texts = [c[2]["text"] for c in calls]
    assert sorted(texts) == sorted(e[2]["message"] for e in core.events if e[1] != "routing_fallback")
    assert len(texts) == 3  # and Telegram gets each voice notice once


def test_a_failing_telegram_never_stops_the_push_or_the_mark(tmp_path):
    ob = _outbox(tmp_path)
    ob.add("profiles_changed", {"people": ["Ana"]})
    ob.add("voice_process_stale", {"process": "wake_threshold", "days": 3})
    core, (send, calls, _) = FakeCore(), sender(tmp_path, error=ConnectionRefusedError())

    assert asyncio.run(nt.drain(core, ob, also=oa.make_mirror(send))) == 2
    assert len(core.events) == 2 and len(calls) == 2
    assert ob.due(NOW + 7200) == []  # both marked sent: nothing comes back


def test_an_also_that_raises_is_swallowed_and_logged(tmp_path, caplog):
    ob = _outbox(tmp_path)
    ob.add("profiles_changed", {"people": ["Ana"]})
    ob.add("voice_process_stale", {"process": "wake_threshold", "days": 3})
    core = FakeCore()

    async def boom(it):
        raise RuntimeError("telegram exploded")

    assert asyncio.run(nt.drain(core, ob, also=boom)) == 2
    assert len(core.events) == 2 and ob.due(NOW + 7200) == []
    assert "RuntimeError" in caplog.text and "telegram exploded" not in caplog.text  # type only, never contents


def test_no_telegram_when_the_push_failed(tmp_path):
    """The notice stays pending and comes again: Telegram goes with the push that works, never twice."""
    ob = _outbox(tmp_path)
    ob.add("profiles_changed", {"people": ["Ana"]})
    core, (send, calls, _) = FakeCore(fail=True), sender(tmp_path)
    try:
        asyncio.run(nt.drain(core, ob, also=oa.make_mirror(send)))
    except RuntimeError:
        pass
    assert calls == []
    ok = FakeCore()
    assert asyncio.run(nt.drain(ok, ob, also=oa.make_mirror(send))) == 1
    assert len(calls) == 1


def test_drain_without_also_is_unchanged(tmp_path):
    ob = _outbox(tmp_path)
    ob.add("profiles_changed", {"people": ["Ana"]})
    assert asyncio.run(nt.drain(FakeCore(), ob)) == 1


async def test_two_subjects_carry_no_times_suffix(tmp_path):
    sent = []

    async def send(text):
        sent.append(text)

    await oa.make_mirror(send)({"kind": "voice_merged", "message": "A. B.", "count": 2, "subjects": 2})
    assert sent == ["A. B."]
