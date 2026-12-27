"""Satellite agent: control mapping, program-down state, local event route."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))

from friday_satellite_agent import capabilities as cap  # noqa: E402
from friday_satellite_agent import local  # noqa: E402

CFG = {"volume": 6, "nao_perturbe": False, "volume_alertas": 6, "alarm_ramp_s": 0, "volume_sons": -12,
       "whisper_min_ratio_db": 5.5, "espera_resposta_s": 8, "continuacao_s": 5, "music_duck_percent": 15, "music_restore_s": 1.0,
       "limiar_palavra": 0.5, "modo_friday": "ativa",
       "palavras_extras": [{"nome": "sexta_feira", "modo": "sombra", "limiar": 0.35}]}
WW = [{"nome": "friday", "modo": "ativa", "limiar": 0.5, "principal": True, "treinada": True},
      {"nome": "sexta_feira", "modo": "sombra", "limiar": 0.35, "principal": False, "treinada": True}]


def test_volume_state_is_the_exact_percent():
    cfg = dict(CFG, volume=8, volume_pct=70)
    assert cap.Mapper().state(cfg, WW, None)["volume"] == 70
    assert cap.Mapper().state(cfg, WW, {"estado": "parada", "volume_pct": 75})["volume"] == 75  # live wins
    assert cap.Mapper().state(dict(CFG, volume=8), WW, None)["volume"] == 73  # old program
    assert cap.Mapper().state(dict(CFG, volume=None), WW, {"estado": "parada", "volume": 11})["volume"] == 100


def test_ha_volume_echo_with_both_keys_is_ha():
    t = cap.Tracker(clock=lambda: 100.0)
    t.mark_ha({"volume_pct": 70})
    echo = {"mudancas": {"volume_pct": 70, "volume": 8}, "origem": "porta"}
    assert t.on_event("config", echo)["origin"] == "ha"


async def test_serialized_never_lets_a_slow_older_run_finish_last():
    seen = []

    async def work(delay, value):
        await asyncio.sleep(delay)
        seen.append(value)

    run = cap.serialized(work)
    await asyncio.gather(run(0.05, "old"), run(0, "new"))
    assert seen == ["old", "new"]


def _nums(c):
    return {k: v for k, v in c.items() if not k.endswith("_attributes")}


def test_controls_cover_existing_settings():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    for k in ("volume", "do_not_disturb", "alarm_volume", "alarm_ramp", "whisper_mode",
              "reply_wait", "ducking", "ducking_level", "ducking_restore", "wakeword_friday_mode",
              "wakeword_sexta_feira_threshold", "program_state", "activations_today", "rejected_today",
              "last_activation", "sw_version", "activation"):
        assert k in keys, k
    assert keys["volume"].get("category") is None and keys["do_not_disturb"].get("category") is None
    assert keys["reply_wait"]["category"] == "config" and keys["reply_wait"]["hidden"] is True
    assert "sounds_volume" not in keys  # 10/11: the program never applied volume_sons; the control left the page
    assert keys["activation"]["event_types"] == ["conversation", "rejected", "shadow"]
    assert keys["sw_version"]["hidden"] is True  # 14/11: the update entity "Software" shows the version
    assert keys["wakeword_friday_mode"]["options"] == ["active", "shadow", "off"]


def test_wakeword_mode_mapping():
    m = cap.Mapper()
    st = m.state(CFG, WW, None)
    assert st["wakeword_friday_mode"] == "active"
    assert st["wakeword_sexta_feira_mode"] == "shadow"
    assert st["wakeword_sexta_feira_threshold"] == 0.35
    assert m.to_program(CFG, "wakeword_sexta_feira_mode", "off") == {"wakeword": ("sexta_feira", "desligada")}
    assert m.to_program(CFG, "wakeword_friday_mode", "active") == {"wakeword": ("friday", "ativa")}
    assert m.to_program(CFG, "wakeword_friday_sensitivity", 0.4) is None  # the old name is gone
    # Task 11b: a threshold set by hand is the owner's; voice learning never changes it
    assert m.to_program(CFG, "wakeword_friday_threshold", 0.4) == {
        "config": {"limiar_palavra": 0.4, "limiar_palavra_manual": True}}
    r = m.to_program(CFG, "wakeword_sexta_feira_threshold", 0.2)["config"]["palavras_extras"]
    assert r == [{"nome": "sexta_feira", "modo": "sombra", "limiar": 0.2, "limiar_manual": True}]


def test_threshold_zero_gives_the_threshold_back_to_the_voice_learning():
    # owner 15/12: release = set the existing threshold setting to 0 ("automatic"); the value in use stays
    m = cap.Mapper()
    assert m.to_program(CFG, "wakeword_friday_threshold", 0) == {"config": {"limiar_palavra_manual": False}}
    r = m.to_program(CFG, "wakeword_sexta_feira_threshold", 0.0)["config"]["palavras_extras"]
    assert r == [{"nome": "sexta_feira", "modo": "sombra", "limiar": 0.35, "limiar_manual": False}]
    d = {x["key"]: x for x in cap.controls_from_config({}, [{"nome": "friday"}])}["wakeword_friday_threshold"]
    assert d["min"] == 0 and "automatic" in d["name"].lower()


def test_whisper_off_is_null():
    m = cap.Mapper()
    assert m.state(dict(CFG, whisper_min_ratio_db=None), WW, None)["whisper_mode"] is False
    assert m.state(CFG, WW, None)["whisper_mode"] is True
    assert m.to_program(CFG, "whisper_mode", False) == {"config": {"whisper_min_ratio_db": None}}
    assert m.to_program(CFG, "whisper_mode", True) == {"config": {"whisper_min_ratio_db": 5.5}}


def test_ducking_switch_restores_last_level():
    m = cap.Mapper()
    m.state(dict(CFG, music_duck_percent=20), WW, None)
    assert m.to_program(CFG, "ducking", False) == {"config": {"music_duck_percent": 0}}
    m.state(dict(CFG, music_duck_percent=0), WW, None)
    assert m.state(dict(CFG, music_duck_percent=0), WW, None)["ducking"] is False
    assert m.to_program(CFG, "ducking", True) == {"config": {"music_duck_percent": 20}}
    assert cap.Mapper().to_program(CFG, "ducking", True) == {"config": {"music_duck_percent": 15}}


def test_volume_set_and_unknown():
    m = cap.Mapper()
    assert m.to_program(CFG, "volume", 70.0) == {"config": {"volume_pct": 70}}
    assert m.to_program(CFG, "do_not_disturb", True) == {"config": {"nao_perturbe": True}}
    assert m.to_program(CFG, "bogus", 1) is None


def test_program_down_sets_state_off():
    m = cap.Mapper()
    assert m.state(None, [], None)["program_state"] == "off"
    st = m.state(CFG, WW, {"estado": "parada"})
    assert st["program_state"] == "idle"


def test_activation_events_idempotent_conversation_state():
    t = cap.Tracker()
    ev = t.on_event("ativacao", {"palavra": "friday", "nota": 0.8, "resultado": "conversa", "duracao_s": None})
    assert ev["event"] == ("activation", "conversation", {"word": "friday", "score": 0.8, "duration_s": None})
    assert ev["state"]["activations_today"] == 1 and ev["state"]["last_activation"]
    ev = t.on_event("ativacao", {"palavra": "friday", "nota": 0.3, "resultado": "barrada", "duracao_s": None})
    assert ev["state"]["rejected_today"] == 1 and ev["event"][1] == "rejected"
    assert t.on_event("ativacao", {"palavra": "x", "resultado": "sombra"})["event"][1] == "shadow"
    assert t.on_event("conversa", {"estado": "fechada"})["state"]["program_state"] == "idle"  # unpaired close
    assert t.on_event("conversa", {"estado": "aberta"})["state"]["program_state"] == "conversation"
    assert t.on_event("conversa", {"estado": "aberta"})["state"]["program_state"] == "conversation"
    cfg_ev = t.on_event("config", {"mudancas": {"volume": 11, "nao_perturbe": True}, "origem": "voz"})
    assert cfg_ev["origin"] == "voice" and cfg_ev["config"] == {"volume": 11, "nao_perturbe": True}
    assert t.on_event("config", {"mudancas": {}, "origem": "botao"})["origin"] == "button"
    assert t.on_event("config", {"mudancas": {}, "origem": "porta"})["origin"] == "agent"
    assert t.on_event("config", {"mudancas": {"volume": 3}, "origem": "porta"})["origin"] == "agent"
    t.reset_day()
    assert _nums(t.counters()) == {"activations_today": 0, "rejected_today": 0}


async def test_local_event_requires_localhost_and_token(aiohttp_client):
    got = []

    async def on_event(tipo, dados):
        got.append((tipo, dados))

    client = await aiohttp_client(local.make_app("sekret", on_event))
    body = {"tipo": "conversa", "dados": {"estado": "aberta"}}
    assert (await client.post("/v1/local/event", json=body)).status == 401
    assert (await client.post("/v1/local/event", json=body, headers={"Authorization": "Bearer no"})).status == 401
    ok = await client.post("/v1/local/event", json=body, headers={"Authorization": "Bearer sekret"})
    assert ok.status == 204 and got == [("conversa", {"estado": "aberta"})]
    bad = await client.post("/v1/local/event", data="x", headers={"Authorization": "Bearer sekret"})
    assert bad.status == 400
    assert local.is_loopback("127.0.0.1") and local.is_loopback("::1")
    assert not local.is_loopback("192.0.2.10") and not local.is_loopback(None)


def test_porta_echo_after_agent_set_is_ha():
    now = [100.0]
    t = cap.Tracker(clock=lambda: now[0])
    t.mark_ha({"volume": 6})
    echo = {"mudancas": {"volume": 6}, "origem": "porta"}
    assert t.on_event("config", echo)["origin"] == "ha"
    assert t.on_event("config", {"mudancas": {"nao_perturbe": True}, "origem": "porta"})["origin"] == "agent"
    now[0] += 6
    assert t.on_event("config", echo)["origin"] == "agent"  # marker expired


async def test_announce_failure_does_not_raise(monkeypatch):
    from friday_satellite_agent import announce as an

    def boom():
        raise OSError("no network")

    monkeypatch.setattr(an, "lan_ip", boom)
    assert an.announce("sat-1", 8701) is None


def test_daily_counters_survive_agent_restart_and_reset_on_new_day(tmp_path):
    path, day = str(tmp_path / "counters.json"), ["2026-10-30"]
    t = cap.Tracker(path=path, today=lambda: day[0])
    t.on_event("ativacao", {"palavra": "friday", "resultado": "conversa"})
    t.on_event("ativacao", {"palavra": "friday", "resultado": "barrada"})
    t.on_event("ativacao", {"palavra": "friday", "resultado": "barrada"})
    again = cap.Tracker(path=path, today=lambda: day[0])  # agent restart, same day
    assert _nums(again.counters()) == {"activations_today": 1, "rejected_today": 2}
    day[0] = "2026-10-31"
    assert _nums(cap.Tracker(path=path, today=lambda: day[0]).counters()) == {"activations_today": 0, "rejected_today": 0}
    again.reset_day()
    day[0] = "2026-10-30"
    assert _nums(cap.Tracker(path=path, today=lambda: day[0]).counters()) == {"activations_today": 0, "rejected_today": 0}


def test_daily_counters_corrupt_file_is_ignored(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("not json")
    assert _nums(cap.Tracker(path=str(p)).counters()) == {"activations_today": 0, "rejected_today": 0}


def test_daily_counters_have_no_state_class():
    d = {x["key"]: x for x in cap.controls_from_config({}, [])}
    assert "state_class" not in d["activations_today"] and "state_class" not in d["rejected_today"]


def test_ducking_level_float_from_ha_becomes_int():
    m = cap.Mapper()
    assert m.to_program({}, "ducking_level", 20.0) == {"config": {"music_duck_percent": 20}}
    assert m.to_program({}, "alarm_volume", 7.0) == {"config": {"volume_alertas": 7}}


def test_mute_reflects_the_jabra_button():
    m = cap.Mapper()
    assert m.state({"mudo": False}, [], {"estado": "ocioso", "mudo": True})["mute"] is True
    assert m.state({"mudo": False}, [], {"estado": "ocioso", "mudo": False})["mute"] is False
    assert m.state({"mudo": True}, [], {"estado": "ocioso", "mudo": None})["mute"] is True


def test_timers_state_next_and_empty():
    st = cap.timers_state([{"id": "tb", "nome": None, "duracao_s": 600, "termino": 2000.0},
                           {"id": "ta", "nome": "pizza", "duracao_s": 60, "termino": 1000.0}])
    assert st["next_timer"] == "1970-01-01T00:16:40+00:00"
    assert st["next_timer_attributes"] == {"name": "pizza", "id": "ta", "duration_s": 60, "total_active": 2}
    assert cap.timers_state([]) == {"next_timer": None, "next_timer_attributes": {"total_active": 0}}
    assert cap.timers_state("junk")["next_timer"] is None


def test_timer_finished_becomes_event():
    t = cap.Tracker()
    out = t.on_event("timer", {"id": "ta", "nome": "pizza", "duracao_s": 60})
    assert out == {"event": ("timer", "finished", {"name": "pizza", "id": "ta", "duration_s": 60})}


def test_activation_data_full_mapping():
    d = cap.activation_data({"palavra": "friday", "nota": 0.86, "resultado": "barrada", "duracao_s": None, "modo": "ativa",
        "limiar": 0.35, "limiar_voz": 0.6, "voz": 0.52, "causa": "sem_voz", "nota_verificador": 0.86,
        "limiar_verificador": 0.3, "razao_sussurro_db": -11.6, "sussurro": False, "paciencia": 2,
        "gravacao": "sem_voz_20261103_094322.wav", "extra": 1})
    assert d == {"word": "friday", "score": 0.86, "duration_s": None, "mode": "active", "threshold": 0.35,
                 "voice_threshold": 0.6, "voice": 0.52, "cause": "no_voice", "verifier_score": 0.86,
                 "verifier_threshold": 0.3, "whisper_ratio_db": -11.6, "whisper": False, "patience": 2,
                 "recording": "sem_voz_20261103_094322.wav"}


def test_activation_data_old_program_payload():
    assert cap.activation_data({"palavra": "friday", "nota": 0.8, "resultado": "conversa", "duracao_s": None}) == \
        {"word": "friday", "score": 0.8, "duration_s": None}


def test_activation_data_drops_bad_values():
    d = cap.activation_data({"palavra": "friday", "nota": 0.5, "causa": "x", "modo": "y", "gravacao": "../a.wav"})
    assert "cause" not in d and "mode" not in d and "recording" not in d


def test_rejected_event_carries_cause_and_counts():
    t = cap.Tracker()
    ev = t.on_event("ativacao", {"palavra": "friday", "nota": 0.86, "resultado": "barrada", "causa": "sem_voz"})
    assert ev["event"][1] == "rejected" and ev["event"][2]["cause"] == "no_voice" and ev["state"]["rejected_today"] == 1


def test_close_mic_awaiting_reply_protocol_only():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    assert "close_mic_awaiting_reply" not in keys  # 10/11: left the page; protocol access only
    m = cap.Mapper()
    assert m.state(CFG, WW, None)["close_mic_awaiting_reply"] is False  # absent = off (program default)
    assert m.state(dict(CFG, close_mic_awaiting_reply=True), WW, None)["close_mic_awaiting_reply"] is True
    assert m.to_program(CFG, "close_mic_awaiting_reply", True) == {"config": {"close_mic_awaiting_reply": True}}


def test_follow_up_entities_names_and_mapping():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    assert "follow_up" not in keys
    spec = {
        "reply_wait": ("number", "Close if no reply starts within", (2, 30, 1)),
        "follow_up_window": ("number", "Follow-up window", (0, 30, 1)),
        "no_follow_up_while_music": ("switch", "No follow-up while music plays", None),
        "no_follow_up_after_home_commands": ("switch", "No follow-up after home commands", None),
        "only_wake_word_interrupts": ("switch", "Only the wake word interrupts", None),
        "end_of_speech_pause": ("number", "End-of-speech pause", (0.5, 2.0, 0.1)),
    }
    for k, (plat, name, rng) in spec.items():
        assert keys[k]["platform"] == plat and keys[k]["name"] == name, k
        assert keys[k]["category"] == "config" and keys[k]["hidden"] is True, k
        if rng:
            assert (keys[k]["min"], keys[k]["max"], keys[k]["step"]) == rng, k
    m = cap.Mapper()
    st = m.state(dict(CFG, no_follow_up_while_music=False, no_follow_up_after_home_commands=False,
                      end_of_speech_pause_s=1.2), WW, None)
    assert (st["reply_wait"], st["follow_up_window"]) == (8, 5)
    assert st["no_follow_up_while_music"] is False and st["no_follow_up_after_home_commands"] is False
    assert st["end_of_speech_pause"] == 1.2
    st = m.state(CFG, WW, None)  # absent = defaults
    assert st["no_follow_up_while_music"] is True and st["no_follow_up_after_home_commands"] is True
    assert st["only_wake_word_interrupts"] is True
    assert m.state(dict(CFG, only_wake_word_interrupts=False), WW, None)["only_wake_word_interrupts"] is False
    assert st["end_of_speech_pause"] == 0.8
    assert m.to_program(CFG, "reply_wait", 9) == {"config": {"espera_resposta_s": 9}}
    assert m.to_program(CFG, "follow_up_window", 7.0) == {"config": {"continuacao_s": 7}}
    assert isinstance(m.to_program(CFG, "follow_up_window", 7.0)["config"]["continuacao_s"], int)
    assert m.to_program(CFG, "no_follow_up_while_music", False) == {"config": {"no_follow_up_while_music": False}}
    assert m.to_program(CFG, "no_follow_up_after_home_commands", True) == {
        "config": {"no_follow_up_after_home_commands": True}}
    assert m.to_program(CFG, "only_wake_word_interrupts", False) == {"config": {"only_wake_word_interrupts": False}}
    assert m.to_program(CFG, "end_of_speech_pause", 1.2) == {"config": {"end_of_speech_pause_s": 1.2}}
    assert m.to_program(CFG, "follow_up", 9) is None


def test_last_wake_word_from_conversation():
    t = cap.Tracker()
    ev = t.on_event("ativacao", {"palavra": "sexta_feira", "nota": 0.8, "resultado": "conversa"})
    assert ev["state"]["last_wake_word"] == "sexta_feira"
    attrs = ev["state"]["last_wake_word_attributes"]
    assert attrs["score"] == 0.8 and attrs["at"]
    d = {x["key"]: x for x in cap.controls_from_config({}, [])}
    assert d["last_wake_word"]["platform"] == "sensor" and d["last_wake_word"]["category"] == "diagnostic"


def test_rejected_does_not_change_last_word():
    t = cap.Tracker()
    t.on_event("ativacao", {"palavra": "friday", "nota": 0.8, "resultado": "conversa"})
    ev = t.on_event("ativacao", {"palavra": "sexta_feira", "nota": 0.3, "resultado": "barrada"})
    assert "last_wake_word" not in ev["state"]
    ev = t.on_event("ativacao", {"palavra": "sexta_feira", "resultado": "sombra"})
    assert "last_wake_word" not in (ev.get("state") or {})


def test_counts_by_word_and_reset_day():
    t = cap.Tracker()
    for w in ("friday", "friday", "sexta_feira"):
        t.on_event("ativacao", {"palavra": w, "resultado": "conversa"})
    assert t.counters()["activations_today_attributes"] == {"by_word": {"friday": 2, "sexta_feira": 1}}
    t.reset_day()
    assert t.counters()["activations_today_attributes"] == {"by_word": {}}


def test_counts_by_word_survive_restart(tmp_path):
    path, day = str(tmp_path / "c.json"), ["2026-11-05"]
    t = cap.Tracker(path=path, today=lambda: day[0])
    t.on_event("ativacao", {"palavra": "friday", "resultado": "conversa"})
    again = cap.Tracker(path=path, today=lambda: day[0])
    assert again.counters()["activations_today_attributes"] == {"by_word": {"friday": 1}}
    day[0] = "2026-11-06"
    assert cap.Tracker(path=path, today=lambda: day[0]).counters()["activations_today_attributes"] == {"by_word": {}}
    # old file format without the new key still loads
    import json
    (tmp_path / "old.json").write_text(json.dumps({"date": "2026-11-05", "act": 3, "rej": 1}))
    old = cap.Tracker(path=str(tmp_path / "old.json"), today=lambda: "2026-11-05")
    assert _nums(old.counters()) == {"activations_today": 3, "rejected_today": 1}
    assert old.counters()["activations_today_attributes"] == {"by_word": {}}


class _Zc:
    def __init__(self): self.closed = False
    def close(self): self.closed = True


async def test_keeper_waits_for_the_network_then_announces_and_follows_the_address():
    from friday_satellite_agent import announce as an
    ips = [OSError("unreachable"), "127.0.0.1", "192.0.2.34", "192.0.2.34", "192.0.2.35"]
    made = []

    def ip_fn():
        v = ips.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    def fake(sat_id, port, state, addrs):
        made.append((sat_id, port, state, _Zc()))
        return made[-1][3]

    box = []
    k = an.Keeper("sat-1", 8701, "pairable", box, announce_fn=fake, ip_fn=ip_fn, addr_fn=dict)
    await k.step(); await k.step()
    assert made == [] and box == []  # no route, then only loopback: nothing announced
    await k.step()
    assert len(made) == 1 and made[0][:3] == ("sat-1", 8701, "pairable") and box == [made[0][3]]
    await k.step()
    assert len(made) == 1  # same address: nothing to do
    await k.step()
    assert len(made) == 2 and made[0][3].closed and box == [made[1][3]]


async def test_keeper_tries_again_when_the_announcement_fails():
    from friday_satellite_agent import announce as an
    box, results = [], [None, _Zc()]
    k = an.Keeper("sat-1", 8701, "paired", box, announce_fn=lambda *a: results.pop(0), ip_fn=lambda: "192.0.2.34",
                  addr_fn=dict)
    await k.step()
    assert box == [] and len(results) == 1
    await k.step()
    assert len(box) == 1 and results == []
    k.close()
    assert box == []


def test_continuous_speech_limit_number():
    """10/11: speech_max_s (R13) on the satellite page; 0 turns the ceiling off. Step 5 keeps HA off 1..4 s,
    which the program refuses."""
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    d = keys["continuous_speech_limit"]
    assert d["hidden"] is True
    assert (d["platform"], d["name"], d["category"]) == ("number", "Continuous sound cutoff", "config")
    assert (d["min"], d["max"], d["step"], d["unit"]) == (0, 120, 5, "s")
    m = cap.Mapper()
    assert m.state(CFG, WW, None)["continuous_speech_limit"] == 15  # absent = program default
    assert m.state(dict(CFG, speech_max_s=0), WW, None)["continuous_speech_limit"] == 0
    assert m.to_program(CFG, "continuous_speech_limit", 0.0) == {"config": {"speech_max_s": 0}}
    assert isinstance(m.to_program(CFG, "continuous_speech_limit", 30.0)["config"]["speech_max_s"], int)


def test_continue_listening_while_speaking_switch():
    """10/11: with the brain pending, someone speaking keeps the mic open; absent = on."""
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    assert "continue_listening_while_speaking" not in keys  # 10/11: left the page; protocol access only
    m = cap.Mapper()
    assert m.state(CFG, WW, None)["continue_listening_while_speaking"] is True
    assert m.state(dict(CFG, keep_listening_while_speaking=False), WW, None)[
        "continue_listening_while_speaking"] is False
    assert m.to_program(CFG, "continue_listening_while_speaking", False) == {
        "config": {"keep_listening_while_speaking": False}}


USER_PAGE = {"volume", "do_not_disturb", "mute", "whisper_mode", "turn_sounds", "alarm_volume", "alarm_ramp",
             "ducking", "ducking_level",
             "follow_up_mode", "voice_enabled", "reboot", "reset_network", "reset_home", "ring_preview"}


def test_page_has_only_user_controls():
    ctrl = [c for c in cap.controls_from_config(CFG, WW)
            if c["platform"] in ("switch", "number", "select", "button") and not c.get("hidden")]
    assert {c["key"] for c in ctrl} == USER_PAGE
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    assert keys["voice_enabled"]["category"] == "config"
    assert keys["follow_up_mode"]["platform"] == "switch" and keys["follow_up_mode"]["name"] == "Follow-up mode"
    assert keys["follow_up_mode"]["category"] == "config"


def test_engineering_keys_hidden_with_ranges():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    for k in ("reply_wait", "follow_up_window", "no_follow_up_while_music", "no_follow_up_after_home_commands",
              "only_wake_word_interrupts", "end_of_speech_pause", "continuous_speech_limit", "ducking_restore",
              "wakeword_friday_mode", "wakeword_friday_threshold"):
        assert keys[k].get("hidden") is True, k
    assert (keys["continuous_speech_limit"]["min"], keys["continuous_speech_limit"]["max"],
            keys["continuous_speech_limit"]["step"]) == (0, 120, 5)
    assert keys["wakeword_friday_mode"]["options"] == ["active", "shadow", "off"]
    assert "close_mic_awaiting_reply" not in keys and "continue_listening_while_speaking" not in keys


def test_follow_up_mode_mapping():
    m = cap.Mapper()
    assert m.state(dict(CFG, continuacao_s=5), WW, None)["follow_up_mode"] is True
    assert m.state(dict(CFG, continuacao_s=0), WW, None)["follow_up_mode"] is False
    assert m.to_program(CFG, "follow_up_mode", False) == {"config": {"continuacao_s": 0}}
    m.state(dict(CFG, continuacao_s=9), WW, None)
    assert m.to_program(CFG, "follow_up_mode", True) == {"config": {"continuacao_s": 9}}
    assert cap.Mapper().to_program(CFG, "follow_up_mode", True) == {"config": {"continuacao_s": 5}}


# 18/11: per-satellite recordings (spec 2026-11-18-per-satellite-recordings)
def test_recording_controls_are_hidden_config_switches():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    for key, name, icon in (("record_ambient", "Record ambient audio", "mdi:waveform"),
                            ("record_activations", "Record activations", "mdi:record-rec")):
        d = keys[key]
        assert (d["platform"], d["name"], d["icon"]) == ("switch", name, icon)
        assert d["hidden"] is True and d["category"] == "config"
    s = keys["recordings_sync_last_ok"]
    assert s["platform"] == "sensor" and s["name"] == "Recordings sync last OK"
    assert s["device_class"] == "timestamp" and s["category"] == "diagnostic"


def test_record_ambient_state_follows_the_window():
    m = cap.Mapper()
    assert m.state({**CFG, "gravar_ambiente_janela": "08:00-22:00"}, WW, None)["record_ambient"] is True
    assert m.state({**CFG, "gravar_ambiente_janela": "09:00-18:00"}, WW, None)["record_ambient"] is True
    assert m.state({**CFG, "gravar_ambiente_janela": None}, WW, None)["record_ambient"] is False
    assert m.state(CFG, WW, None)["record_ambient"] is False  # an old program without the key


def test_record_activations_state():
    m = cap.Mapper()
    assert m.state({**CFG, "gravar_ativacoes": True}, WW, None)["record_activations"] is True
    assert m.state({**CFG, "gravar_ativacoes": False}, WW, None)["record_activations"] is False
    assert m.state(CFG, WW, None)["record_activations"] is False


def test_record_ambient_to_program():
    m = cap.Mapper()
    assert m.to_program({**CFG, "gravar_ambiente_janela": None}, "record_ambient", True) == {
        "config": {"gravar_ambiente_janela": "08:00-22:00"}}
    # a custom window is kept: turning the switch on again must not overwrite it
    assert m.to_program({**CFG, "gravar_ambiente_janela": "09:00-18:00"}, "record_ambient", True) == {"config": {}}
    assert m.to_program(CFG, "record_ambient", False) == {
        "config": {"gravar_ambiente_janela": None, "gravar_ambiente_ate": None}}
    assert m.to_program(CFG, "record_activations", True) == {"config": {"gravar_ativacoes": True}}
    assert m.to_program(CFG, "record_activations", False) == {"config": {"gravar_ativacoes": False}}


def test_sync_sensor_with_a_key_on_and_a_stamp():
    st = cap.Mapper().state({**CFG, "gravar_ativacoes": True}, WW, None, sync_ok_mtime=1763500000)
    assert st["recordings_sync_last_ok"] == "2025-11-18T21:06:40+00:00"
    assert st["recordings_sync_last_ok_attributes"] == {"record_ambient": False, "record_activations": True}


def test_sync_sensor_none_when_both_keys_are_off():
    st = cap.Mapper().state(CFG, WW, None, sync_ok_mtime=1763500000)
    assert st["recordings_sync_last_ok"] is None
    assert st["recordings_sync_last_ok_attributes"] == {"record_ambient": False, "record_activations": False}


def test_sync_sensor_none_without_a_stamp():
    st = cap.Mapper().state({**CFG, "gravar_ambiente_janela": "08:00-22:00"}, WW, None)
    assert st["recordings_sync_last_ok"] is None
    assert st["recordings_sync_last_ok_attributes"] == {"record_ambient": True, "record_activations": False}


def test_down_state_clears_the_recording_keys():
    m = cap.Mapper()
    m.state({**CFG, "gravar_ativacoes": True}, WW, None, sync_ok_mtime=1763500000)
    down = m.down_state()
    assert down["record_ambient"] is None and down["record_activations"] is None
    assert down["recordings_sync_last_ok"] is None


def _two_beam(board):
    return {c["key"]: c for c in cap.controls_from_config(CFG, WW, board=board)}


def test_two_beam_descriptors_only_on_xvf3800():
    keys = ("two_beam_listening", "tv_azimuth", "tv_elevation", "caller_margin", "tv_margin", "caller_silence",
            "turn_ceiling", "learn_tv_direction", "tv_direction_learn")
    xvf = _two_beam("xvf3800")
    for k in keys:
        assert k in xvf, k
        assert k not in _two_beam("jabra") and k not in _two_beam(None)
    assert xvf["tv_azimuth"]["min"] == -1 and xvf["tv_azimuth"]["max"] == 359 and xvf["tv_azimuth"]["hidden"]
    assert xvf["learn_tv_direction"]["platform"] == "button" and not xvf["learn_tv_direction"].get("hidden")
    ev = xvf["tv_direction_learn"]
    assert ev["platform"] == "event" and ev["event_types"] == ["stored", "refused"] and ev["category"] == "diagnostic"


def test_two_beam_mapping_roundtrip():
    m = cap.Mapper(board="xvf3800")
    st = m.state({}, [], None)
    assert (st["two_beam_listening"], st["tv_azimuth"], st["tv_elevation"], st["caller_margin"], st["tv_margin"],
            st["caller_silence"], st["turn_ceiling"]) == (True, -1, 0, 3.0, 6.0, 1.5, 60)
    assert m.state({"tv_azimuth_deg": 120.0}, [], None)["tv_azimuth"] == 120.0
    assert m.to_program({}, "tv_azimuth", -1.0) == {"config": {"tv_azimuth_deg": None}}
    p = m.to_program({}, "tv_azimuth", 90.0)
    assert p == {"config": {"tv_azimuth_deg": 90}} and isinstance(p["config"]["tv_azimuth_deg"], int)
    assert m.to_program({}, "tv_elevation", 20.0) == {"config": {"tv_elevation_deg": 20}}
    assert m.to_program({}, "turn_ceiling", 90.0) == {"config": {"turn_max_s": 90}}
    assert m.to_program({}, "caller_margin", 2.5) == {"config": {"caller_margin_db": 2.5}}
    assert m.to_program({}, "tv_margin", 7.0) == {"config": {"tv_margin_db": 7.0}}
    assert m.to_program({}, "caller_silence", 2.0) == {"config": {"caller_silence_s": 2.0}}
    assert m.to_program({}, "two_beam_listening", False) == {"config": {"two_beam_listening": False}}


def test_tv_direction_event_becomes_ha_event():
    t = cap.Tracker()
    data = {"result": "stored", "reason": None, "azimuth_deg": 100.0, "elevation_deg": 10, "spread_deg": 5.0,
            "frames": 40, "energy_by_elevation": [0.1, 0.2]}
    assert t.on_event("tv_direction", data)["event"] == (
        "tv_direction_learn", "stored", {k: v for k, v in data.items() if k != "result"})
    assert t.on_event("tv_direction", dict(data, result="refused", reason="not_idle"))["event"][1] == "refused"
    assert t.on_event("tv_direction", {"result": "bogus"}) is None


def test_learn_tv_direction_press_forwards_command():
    src = (Path(__file__).resolve().parents[2] / "agents/satellite/friday_satellite_agent/__main__.py").read_text()
    assert 'key == "learn_tv_direction"' in src
    assert 'program.command({"acao": "learn_tv_direction"})' in src


# 27/11: music-tolerant wake word (satellite/program/music_wake.py)
def test_music_tolerant_wake_is_a_hidden_config_switch():
    keys = {c["key"]: c for c in cap.controls_from_config(CFG, WW)}
    d = keys["music_tolerant_wake"]
    assert (d["platform"], d["name"], d["category"], d["hidden"]) == (
        "switch", "Wake word tolerant to music", "config", True)


def test_music_tolerant_wake_state_follows_the_board_when_auto():
    assert cap.Mapper(board="jabra").state(dict(CFG), WW, None)["music_tolerant_wake"] is True
    assert cap.Mapper().state(dict(CFG), WW, None)["music_tolerant_wake"] is True
    assert cap.Mapper(board="xvf3800").state(dict(CFG), WW, None)["music_tolerant_wake"] is True
    assert cap.Mapper(board="xvf3800").state(dict(CFG, music_relaxed_wake=False), WW, None)["music_tolerant_wake"] is False
    assert cap.Mapper(board="xvf3800").state(dict(CFG, music_relaxed_wake=True), WW, None)["music_tolerant_wake"] is True
    assert cap.Mapper(board="jabra").state(dict(CFG, music_relaxed_wake=False), WW, None)["music_tolerant_wake"] is False


def test_music_tolerant_wake_to_program():
    m = cap.Mapper(board="jabra")
    assert m.to_program(CFG, "music_tolerant_wake", False) == {"config": {"music_relaxed_wake": False}}
    assert m.to_program(CFG, "music_tolerant_wake", True) == {"config": {"music_relaxed_wake": True}}


def test_activation_data_carries_music_relaxed():
    assert cap.activation_data({"palavra": "friday", "nota": 0.6, "music_relaxed": True})["music_relaxed"] is True
    assert "music_relaxed" not in cap.activation_data({"palavra": "friday", "nota": 0.6})


def test_pi_turns_without_lock_is_a_hidden_xvf_only_switch():
    xvf = _two_beam("xvf3800")
    d = xvf["pi_turns_without_lock"]
    assert d["platform"] == "switch" and d["name"] == "Satellite turns without beam lock" and d["hidden"] is True
    assert "pi_turns_without_lock" not in _two_beam("jabra") and "pi_turns_without_lock" not in _two_beam(None)


def test_pi_turns_without_lock_mapping_roundtrip():
    m = cap.Mapper(board="xvf3800")
    assert m.state({}, [], None)["pi_turns_without_lock"] is True  # padrão do programa
    assert m.state({"pi_turns_without_lock": False}, [], None)["pi_turns_without_lock"] is False
    assert m.to_program({}, "pi_turns_without_lock", False) == {"config": {"pi_turns_without_lock": False}}


def test_voice_check_beam_direction_calibration_and_notice_only_on_xvf3800():
    from friday_agent_core.notices import KINDS
    xvf = _two_beam("xvf3800")
    vc = xvf["voice_gate"]
    assert vc["platform"] == "switch" and vc["name"] == "Voice check" and vc["icon"] == "mdi:account-check"
    assert not vc.get("hidden")
    lb = xvf["listen_beam"]
    assert lb["platform"] == "switch" and lb["name"] == "Listening beam" and lb["hidden"] is True
    ld = xvf["listening_direction"]
    assert ld["platform"] == "sensor" and ld["unit"] == "°" and ld["category"] == "diagnostic"
    cal = xvf["calibrate_voice_check"]
    assert cal["platform"] == "button" and cal["name"] == "Calibrate voice check"
    nt = xvf["notice"]
    assert nt["platform"] == "event" and nt["event_types"] == list(KINDS) and nt["category"] == "diagnostic"
    for k in ("voice_gate", "listen_beam", "listening_direction", "calibrate_voice_check", "notice"):
        assert k not in _two_beam("jabra") and k not in _two_beam(None), k


def test_voice_gate_and_beam_mapping_roundtrip():
    m = cap.Mapper(board="xvf3800")
    st = m.state({}, [], None)
    assert st["voice_gate"] is True and st["listen_beam"] is True  # padrão do programa
    assert m.state({"voice_gate": False, "listen_beam": False}, [], None)["voice_gate"] is False
    assert m.to_program({}, "voice_gate", False) == {"config": {"voice_gate": False}}
    assert m.to_program({}, "listen_beam", False) == {"config": {"listen_beam": False}}


def test_listening_direction_state_and_attributes_from_status():
    status = {"listen_direction": {"deg": 120.0, "samples": 40, "by_beam": {"a": 1}, "second_cluster_deg": None,
                                   "on": True, "off_reason": None}}
    st = cap.Mapper(board="xvf3800").state(dict(CFG), WW, status)
    assert st["listening_direction"] == 120.0
    assert st["listening_direction_attributes"] == {"samples": 40, "by_beam": {"a": 1}, "second_cluster_deg": None}
    none = cap.Mapper(board="xvf3800").state(dict(CFG), WW, {"listen_direction": {"deg": None, "samples": 0}})
    assert none["listening_direction"] is None
    assert "listening_direction" not in cap.Mapper(board="jabra").state(dict(CFG), WW, status)


def test_aviso_is_persisted_as_a_notice_and_unknown_kinds_are_ignored(tmp_path):
    from friday_agent_core.notices import Outbox
    ob = Outbox(str(tmp_path / "notices.json"), clock=lambda: 1000.0)
    tr = cap.Tracker(path=None, outbox=ob)
    out = tr.on_event("aviso", {"aviso": "listen_beam_learned", "deg": 120.0, "t": 1.0, "device": "sala"})
    assert out == {"notice": "listen_beam_learned"}
    due = ob.due(1000.0)
    assert [i["kind"] for i in due] == ["listen_beam_learned"]
    assert due[0]["data"] == {"deg": 120.0, "device": "sala"} and "120 graus" in due[0]["message"]
    assert tr.on_event("aviso", {"aviso": "nao_existe"}) is None
    assert tr.on_event("aviso", {"deg": 1}) is None
    assert cap.Tracker(path=None).on_event("aviso", {"aviso": "listen_beam_learned", "deg": 1}) is None
    assert len(Outbox(str(tmp_path / "notices.json"), clock=lambda: 1000.0).due(1000.0)) == 1
    tr.on_event("aviso", {"aviso": "calibration_refused", "reason": "conversation"})
    assert ob.due(1000.0)[-1]["data"] == {"reason": "conversation"}  # the text is chosen by the reason


def test_ducking_level_cap_is_the_programs_cap():
    """17/12: the number's maximum (50) is the Pi clamp's: HA must not offer a value the program refuses."""
    import re

    src = (Path(__file__).resolve().parents[2] / "satellite" / "program" / "configuracao.py").read_text()
    program_cap = int(re.search(r"^MUSIC_DUCK_MAX\s*=\s*(\d+)", src, re.M).group(1))
    ctl = {d["key"]: d for d in cap.controls_from_config(CFG, WW)}
    assert ctl["ducking_level"]["max"] == program_cap == cap.DUCK_MAX == 50 and ctl["ducking_level"]["min"] == 1
    # siblings on the device page: same device, both settings, neither hidden
    assert ctl["ducking"]["category"] == ctl["ducking_level"]["category"] == "config"
    assert not ctl["ducking"].get("hidden") and not ctl["ducking_level"].get("hidden")


def test_moving_the_level_with_the_switch_off_shows_the_switch_on():
    """The level number and the switch are on the same device page. Moving the level while ducking is off turns it
    on in the program, and the state the agent publishes next says so (true state, not the intent)."""
    m = cap.Mapper()
    cfg = dict(CFG, music_duck_percent=0)
    assert m.state(cfg, WW, None)["ducking"] is False
    plan = m.to_program(cfg, "ducking_level", 40.0)
    assert plan == {"config": {"music_duck_percent": 40}}
    cfg = dict(cfg, **plan["config"])  # what the program stores after the PUT; the agent then refreshes
    st = m.state(cfg, WW, None)
    assert st["ducking"] is True and st["ducking_level"] == 40
