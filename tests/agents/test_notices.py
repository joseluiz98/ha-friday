"""Tests for the persisted owner-notice outbox (shared agent core)."""

import json
import logging
import re
import time

import pytest

from friday_agent_core.notices import KINDS, Outbox, texto

DAY = 86400

SAMPLE = {
    "listen_beam_learned": {"device": "satélite da sala", "deg": 120},
    "listen_beam_moved": {"device": "satélite da sala", "from_deg": 120, "to_deg": 90},
    "listen_beam_guard": {"device": "satélite da sala", "state": "on", "reason": "x", "retry_at": "23:00"},
    "routing_fallback": {"device": "satélite da sala"},
    "profiles_changed": {"people": ["ana", "bia"]},
    "threshold_calibrated": {"old": 0.5, "new": 0.6, "windows": 12},
    "calibration_refused": {"reason": "pouca fala", "windows": 3},
    "voice_gate_fail_open": {"device": "satélite da sala", "state": "start", "since": "21:10", "reason": "y"},
    "voice_gate_switched": {"device": "satélite da sala", "on": False, "origin": "painel"},
    "voice_process_stale": {"process": "profile_growth", "days": 4},
    "wake_threshold_changed": {"device": "satélite da sala", "word": "Friday", "old": 0.55, "new": 0.3, "rate": 0.012},
    "wake_threshold_no_room_audio": {"device": "satélite da sala", "word": "Friday", "hours": 20.4, "min_hours": 34},
    "wake_threshold_braked": {"word": "Friday", "threshold": 0.2, "rate": 0.105},
    "wake_threshold_not_judged": {"word": "Sexta-feira"},
    "voice_learned": {"device": "Living Room", "name": "voz_2", "windows": 6, "conversations": 3, "from": "12/12",
                      "to": "14/12"},
    "voice_merged": {"name": "voz_2", "person": "Ana"},
    "voice_pending": {"device": "Living Room", "windows": 4, "conversations": 2, "since": "10/12"},
    "update_urgent": {"text": "F.R.I.D.A.Y.: a cozinha não respondeu depois da atualização do sistema."},
}


def _clock(start=1_000_000.0):
    t = [start]
    return t, (lambda: t[0])


def test_kinds_match_spec():
    assert KINDS == (
        "listen_beam_learned", "listen_beam_moved", "listen_beam_guard", "routing_fallback",
        "profiles_changed", "threshold_calibrated", "calibration_refused",
        "voice_gate_fail_open", "voice_gate_switched", "voice_process_stale",
        "wake_threshold_changed", "wake_threshold_no_room_audio", "wake_threshold_braked", "wake_threshold_not_judged",
        "voice_learned", "voice_merged", "voice_pending", "update_urgent",
    )


def test_first_notice_due_immediately(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("listen_beam_guard", {"state": "off"})
    [n] = o.due(t[0])
    assert n["kind"] == "listen_beam_guard"
    assert n["count"] == 1
    assert n["data"] == {"state": "off"}
    assert n["first_at"] == t[0]
    assert isinstance(n["id"], str) and n["id"]
    assert n["message"] == texto("listen_beam_guard", {"state": "off"})


def test_an_urgent_message_of_an_update_does_not_wait_for_the_hour(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("update_urgent", {"text": "A cozinha parou."})
    [n] = o.due(t[0])
    assert n["message"] == "A cozinha parou."
    o.sent([n["id"]])
    t[0] += 60
    o.add("update_urgent", {"text": "A sala parou."})
    o.add("update_urgent", {"text": "Ela parou."})        # two messages, not one with the last text
    [n] = o.due(t[0])
    assert n["message"] == "A sala parou. Ela parou." and n["subjects"] == 2


def test_second_same_kind_within_hour_is_merged_and_waits(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("listen_beam_guard", {"state": "off"})
    o.sent([n["id"] for n in o.due(t[0])])
    t[0] += 600
    o.add("listen_beam_guard", {"state": "on"})
    o.add("listen_beam_guard", {"state": "off"})
    assert o.due(t[0]) == []
    t[0] += 3001
    [n] = o.due(t[0])
    assert n["count"] == 2
    assert n["data"] == {"state": "off"}


def test_gap_is_per_kind(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("listen_beam_guard", {"state": "off"})
    o.sent([n["id"] for n in o.due(t[0])])
    t[0] += 60
    o.add("routing_fallback", {})
    [n] = o.due(t[0])
    assert n["kind"] == "routing_fallback"


def test_never_sent_kind_adds_merge_into_one_pending(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("profiles_changed", {"people": ["ana"]})
    t[0] += 30
    o.add("profiles_changed", {"people": ["ana", "bia"]})
    t[0] += 30
    o.add("profiles_changed", {"people": ["bia"]})
    [n] = o.due(t[0])
    assert n["count"] == 3
    assert n["data"] == {"people": ["bia"]}
    assert n["first_at"] == 1_000_000.0


def test_survives_restart(tmp_path):
    path = str(tmp_path / "o.json")
    t, clock = _clock()
    Outbox(path, clock=clock).add("threshold_calibrated", {"old": 0.5, "new": 0.6, "windows": 12})
    [n] = Outbox(path, clock=clock).due(t[0])
    assert n["kind"] == "threshold_calibrated"
    assert n["data"] == {"old": 0.5, "new": 0.6, "windows": 12}


def test_replay_after_reconnect(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("routing_fallback", {})
    o.add("voice_gate_switched", {"on": True, "origin": "painel"})
    # Disconnected: nothing is marked sent. Hours later, on reconnect, everything is still due.
    t[0] += 5 * 3600
    kinds = sorted(n["kind"] for n in o.due(t[0]))
    assert kinds == ["routing_fallback", "voice_gate_switched"]


def test_sent_marks_only_listed_ids(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("routing_fallback", {})
    o.add("profiles_changed", {"people": ["ana"]})
    a, b = o.due(t[0])
    o.sent([a["id"]])
    assert [n["id"] for n in o.due(t[0])] == [b["id"]]


def test_older_than_7_days_dropped(tmp_path):
    path = str(tmp_path / "o.json")
    t, clock = _clock()
    o = Outbox(path, clock=clock)
    o.add("routing_fallback", {})
    t[0] += 7 * DAY + 1
    assert o.due(t[0]) == []
    assert Outbox(path, clock=clock).due(t[0]) == []


def test_add_persists_without_tmp_leftover(tmp_path):
    path = tmp_path / "o.json"
    t, clock = _clock()
    Outbox(str(path), clock=clock).add("routing_fallback", {})
    assert path.exists()
    assert not (tmp_path / "o.json.tmp").exists()
    assert json.loads(path.read_text(encoding="utf-8"))  # valid JSON on disk


def test_corrupt_file_renamed_bad_logged_once_never_raises(tmp_path, caplog):
    path = tmp_path / "o.json"
    path.write_text("{não é json", encoding="utf-8")
    t, clock = _clock()
    with caplog.at_level(logging.WARNING):
        o = Outbox(str(path), clock=clock)
        assert o.due(t[0]) == []
        o.add("routing_fallback", {})
        o.due(t[0])
    assert (tmp_path / "o.json.bad").exists()
    assert not path.exists() or json.loads(path.read_text(encoding="utf-8"))
    corrupt_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(corrupt_logs) == 1


def test_unknown_kind_rejected(tmp_path):
    o = Outbox(str(tmp_path / "o.json"))
    with pytest.raises(ValueError):
        o.add("nao_existe", {})


def test_texto_never_names_internals():
    for kind in KINDS:
        assert kind in SAMPLE, kind
        msg = texto(kind, SAMPLE[kind])
        assert msg.strip(), kind
        assert not re.search(r"XVF|agente|servidor|modelo|feixe|θ", msg, re.I), (kind, msg)


def test_texto_is_one_sentence_per_kind():
    for kind in KINDS:
        msg = texto(kind, SAMPLE[kind])
        assert msg.count(". ") == 0 and msg.endswith("."), (kind, msg)


def test_texto_calibration_cancelled_by_a_conversation_gives_the_reason():
    assert texto("calibration_refused", {"device": "satélite da sala", "reason": "conversation"}) == (
        "O satélite da sala não mudou a sensibilidade: uma conversa começou durante a gravação, "
        "então aperte o botão de novo."
    )


def test_texto_uses_device_name_else_generic():
    assert texto("routing_fallback", {"device": "satélite da sala"}).startswith("O satélite da sala")
    assert texto("routing_fallback", {}).startswith("O satélite ")


def test_texto_listen_beam_exact_sentences_from_feixe_payloads():
    # Field names are the ones feixe_escuta.py emits (deg; from_deg/to_deg; state/reason/retry_at).
    sala = {"device": "satélite da sala"}
    assert texto("listen_beam_learned", {**sala, "deg": 120}) == (
        "O satélite da sala aprendeu de onde você costuma falar (120 graus)."
    )
    assert texto("listen_beam_moved", {**sala, "from_deg": 120, "to_deg": 90}) == (
        "O satélite da sala mudou o lado de onde escuta, de 120 graus para 90 graus."
    )
    epoch = 1_700_000_000
    hora = time.strftime("%H:%M", time.localtime(epoch))
    assert texto("listen_beam_guard", {**sala, "state": "off", "reason": "overload_rate", "retry_at": epoch}) == (
        "O satélite da sala pausou os ajustes automáticos do lado de escuta, "
        f"porque não estava conseguindo acompanhar o som, até {hora}."
    )
    assert texto("listen_beam_guard", {**sala, "state": "on"}) == (
        "O satélite da sala voltou a ajustar sozinho o lado de escuta."
    )


def test_texto_guard_off_without_retry_at_has_no_time():
    assert texto("listen_beam_guard", {"state": "off", "reason": "worker_dead"}) == (
        "O satélite pausou os ajustes automáticos do lado de escuta, porque a leitura da direção parou."
    )


def test_texto_guard_with_pause_count():
    sala = {"device": "satélite da sala", "state": "off", "reason": "overload_rate", "pauses": 3}
    epoch = 1_700_000_000
    hora = time.strftime("%H:%M", time.localtime(epoch))
    assert texto("listen_beam_guard", {**sala, "retry_at": epoch}) == (
        "O satélite da sala pausou 3 vezes na última hora os ajustes automáticos do lado de escuta, "
        f"porque não estava conseguindo acompanhar o som; tenta de novo às {hora}."
    )
    assert texto("listen_beam_guard", sala) == (
        "O satélite da sala pausou 3 vezes na última hora os ajustes automáticos do lado de escuta, "
        "porque não estava conseguindo acompanhar o som."
    )


def test_texto_unknown_kind_raises():
    with pytest.raises(ValueError):
        texto("nao_existe", {})


def test_add_during_in_flight_starts_new_notice(tmp_path):
    # due() hands X out; while its push is awaited, a same-kind event arrives. It must not merge into X,
    # or sent([X.id]) would drop the new notice with X.
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("listen_beam_guard", {"state": "on"})
    [x] = o.due(t[0])
    t[0] += 5
    o.add("listen_beam_guard", {"state": "off"})
    o.sent([x["id"]])
    assert o.due(t[0]) == []  # the new one follows the per-kind gap after the send
    t[0] += 3601
    [n] = o.due(t[0])
    assert n["id"] != x["id"]
    assert n["count"] == 1
    assert n["data"] == {"state": "off"}


def test_unacked_handed_out_item_is_replayed_and_survives_restart(tmp_path):
    path = str(tmp_path / "o.json")
    t, clock = _clock()
    o = Outbox(path, clock=clock)
    o.add("listen_beam_guard", {"state": "on"})
    [x] = o.due(t[0])
    # Never acknowledged (link dropped): a restart still sees it, and it is handed out again.
    o2 = Outbox(path, clock=clock)
    [again] = o2.due(t[0])
    assert again["id"] == x["id"]
    # An event after the restart, while X is still unacknowledged, must not merge into X.
    o2.add("listen_beam_guard", {"state": "off"})
    o2.sent([x["id"]])
    t[0] += 3601
    [n] = o2.due(t[0])
    assert n["id"] != x["id"] and n["count"] == 1


async def test_two_concurrent_drains_push_each_notice_exactly_once(tmp_path):
    import asyncio
    from friday_agent_core import notices as nt

    class SlowCore:
        def __init__(self):
            self.pushed = []

        def connected(self):
            return True

        async def push_event(self, key, kind, data):
            await asyncio.sleep(0.01)  # a real push yields: the second drain runs inside this await
            self.pushed.append((kind, data["count"]))

    t = [1_000_000.0]
    ob = Outbox(str(tmp_path / "n.json"), clock=lambda: t[0])
    ob.add("listen_beam_learned", {"deg": 90.0})
    ob.add("routing_fallback", {"device": "sala"})
    core = SlowCore()
    a, b = await asyncio.gather(nt.drain(core, ob), nt.drain(core, ob))
    assert sorted(kind for kind, _ in core.pushed) == ["listen_beam_learned", "routing_fallback"]
    assert a + b == 2


async def test_the_push_counts_repeats_and_not_subjects(tmp_path):
    from friday_agent_core import notices as nt

    class Core:
        pushed = []

        def connected(self):
            return True

        async def push_event(self, key, kind, data):
            self.pushed.append((kind, data["count"]))

    ob = Outbox(str(tmp_path / "n.json"), clock=lambda: 1_000_000.0)
    for word in ("Alfa", "Beta"):
        ob.add("wake_threshold_changed", {"word": word, "old": 0.3, "new": 0.4})
    for _ in range(2):
        ob.add("routing_fallback", {"device": "Estúdio"})
    await nt.drain(Core(), ob)
    assert sorted(Core.pushed) == [("routing_fallback", 2), ("wake_threshold_changed", 1)]


def test_voice_process_stale_text_is_plain_first_person():
    t = texto("voice_process_stale", {"process": "profile_growth", "days": 4})
    assert t == "Há 4 dias não registro o aprendizado das vozes que já conheço; acho que algo parou."
    assert "modelo" not in t and "servidor" not in t


def test_texto_wake_threshold_sentences():
    """Task 11b (owner 15/12): plain Portuguese, decimal comma, no internals."""
    assert texto("wake_threshold_changed", SAMPLE["wake_threshold_changed"]) == (
        "O satélite da sala mudou sozinho o limiar da palavra Friday de 0,55 para 0,3; no som gravado da sala, "
        "ela acordaria sem ninguém chamar 0,012 vez por hora.")
    assert texto("wake_threshold_changed", {"word": "Friday", "old": 0.55, "new": 0.3}) == (
        "O satélite mudou sozinho o limiar da palavra Friday de 0,55 para 0,3.")
    assert texto("wake_threshold_no_room_audio", SAMPLE["wake_threshold_no_room_audio"]) == (
        "O satélite da sala não mudou o limiar da palavra Friday: tem 20 horas de som gravado da sala e "
        "precisa de 34.")


def test_texto_wake_threshold_brake_and_not_judged():
    """Task 11b (owner 15/12): the night job's two notices, plain Portuguese, no internals."""
    assert texto("wake_threshold_braked", SAMPLE["wake_threshold_braked"]) == (
        "O satélite ainda acorda com a TV mais do que o combinado na palavra Friday (0,105 vez por hora); subir mais "
        "o limiar faria perder chamadas: o mais alto que o som da sala permite é 0,2.")
    assert texto("wake_threshold_not_judged", SAMPLE["wake_threshold_not_judged"]) == (
        "O satélite não ajusta sozinho o limiar da palavra Sexta-feira: ainda não sei reconhecer essa palavra no som "
        "da sala, então o limiar fica como está.")


def test_two_subjects_of_a_kind_are_both_said(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    growth, wake = {"process": "profile_growth", "days": 4}, {"process": "wake_threshold", "days": 5}
    o.add("voice_process_stale", growth)
    o.add("voice_process_stale", wake)
    [n] = o.due(t[0])
    assert n["message"] == texto("voice_process_stale", growth) + " " + texto("voice_process_stale", wake)
    assert n["count"] == 2 and n["subjects"] == 2 and n["data"] == wake
    o.sent([n["id"]])
    t[0] += 3601
    assert o.due(t[0]) == []


def test_two_words_of_one_satellite_are_both_said_and_the_same_one_is_summed(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    base = {"device": "satélite do estúdio", "old": 0.5}
    o.add("wake_threshold_changed", {**base, "word": "Alfa", "new": 0.4})
    o.add("wake_threshold_changed", {**base, "word": "Beta", "new": 0.3})
    t[0] += 1
    o.add("wake_threshold_changed", {**base, "word": "Alfa", "new": 0.2})
    [n] = o.due(t[0])
    assert n["count"] == 3 and n["subjects"] == 2
    assert n["message"].count("palavra Alfa de 0,5 para 0,2") == 1 and "palavra Beta" in n["message"]
    assert n["data"]["word"] == "Alfa"  # the latest occurrence


def test_a_joined_notice_that_was_not_acknowledged_comes_back_whole(tmp_path):
    path = str(tmp_path / "o.json")
    t, clock = _clock()
    o = Outbox(path, clock=clock)
    o.add("voice_merged", {"name": "voz_1", "person": "Ana"})
    o.add("voice_merged", {"name": "voz_2", "person": "Bia"})
    [x] = o.due(t[0])
    again = Outbox(path, clock=clock)
    [y] = again.due(t[0])
    assert (y["id"], y["message"]) == (x["id"], x["message"])
    again.sent([y["id"]])
    t[0] += 3601
    assert Outbox(path, clock=clock).due(t[0]) == []


def test_a_merged_notice_lives_from_its_last_occurrence(tmp_path):
    t, clock = _clock()
    o = Outbox(str(tmp_path / "o.json"), clock=clock)
    o.add("routing_fallback", {})
    first = t[0]
    t[0] += 6.9 * DAY
    o.add("routing_fallback", {})
    t[0] += 0.2 * DAY
    [n] = o.due(t[0])
    assert n["count"] == 2 and n["first_at"] == first


def test_texto_profiles_changed_names_the_room():
    assert texto("profiles_changed", {"people": ["Ana"], "device": "Estúdio"}) == (
        "Atualizei o reconhecimento de voz de Ana em Estúdio.")
    assert texto("profiles_changed", {"people": [], "device": "Estúdio"}) == (
        "Atualizei o reconhecimento de voz em Estúdio.")
    assert texto("profiles_changed", {"people": ["Ana"]}) == "Atualizei o reconhecimento de voz de Ana."


@pytest.mark.parametrize("reason, why", [
    ("overload_rate", ", porque não estava conseguindo acompanhar o som"),
    ("overload_queue", ", porque estava demorando demais para processar o som"),
    ("worker_dead", ", porque a leitura da direção parou"),
    ("something_new", ""),
])
def test_texto_pause_says_why(reason, why):
    data = {"device": "satélite do estúdio", "state": "off", "reason": reason, "pauses": 3}
    assert texto("listen_beam_guard", data) == (
        f"O satélite do estúdio pausou 3 vezes na última hora os ajustes automáticos do lado de escuta{why}.")
