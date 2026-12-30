"""The Advanced step in each satellite's settings: per-satellite engineering values, sent only when changed."""

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.config_entries import ConfigSubentryData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.friday.const import DOMAIN

from .test_connection import FakeAgent, fast_backoff, hello_msg, wait_for  # noqa: F401

CAPS = [
    {"key": "ducking", "platform": "switch", "name": "D", "category": "config"},
    {"key": "ducking_level", "platform": "number", "name": "L", "min": 1, "max": 25, "step": 1, "category": "config"},
    {"key": "ducking_restore", "platform": "number", "name": "R", "min": 0, "max": 10, "step": 0.5, "hidden": True},
    {"key": "continuous_speech_limit", "platform": "number", "name": "C", "min": 0, "max": 120, "step": 5,
     "hidden": True},
    {"key": "wakeword_friday_mode", "platform": "select", "name": "M", "options": ["active", "shadow", "off"],
     "hidden": True},
    {"key": "wakeword_friday_threshold", "platform": "number", "name": "T", "min": 0.05, "max": 0.99,
     "step": 0.01, "hidden": True},
    {"key": "wakeword_sexta_feira_mode", "platform": "select", "name": "M", "options": ["active", "shadow", "off"],
     "hidden": True},
    # a satellite older than 0.6.0 still announces the old name
    {"key": "wakeword_sexta_feira_sensitivity", "platform": "number", "name": "T", "min": 0.05, "max": 0.99,
     "step": 0.01, "hidden": True},
    {"key": "ota_channel", "platform": "select", "name": "Update channel", "options": ["stable", "alpha"],
     "category": "config", "hidden": True},
    {"key": "record_ambient", "platform": "switch", "name": "Record ambient audio", "category": "config",
     "hidden": True},
    {"key": "record_activations", "platform": "switch", "name": "Record activations", "category": "config",
     "hidden": True},
    {"key": "two_beam_listening", "platform": "switch", "name": "Two-beam listening", "hidden": True},
    {"key": "tv_azimuth", "platform": "number", "name": "TV direction", "min": -1, "max": 359, "step": 1,
     "hidden": True},
    {"key": "tv_elevation", "platform": "number", "name": "TV elevation", "min": 0, "max": 80, "step": 1,
     "hidden": True},
    {"key": "caller_margin", "platform": "number", "name": "Caller margin", "min": 0, "max": 20, "step": 0.5,
     "hidden": True},
    {"key": "tv_margin", "platform": "number", "name": "TV margin", "min": 0, "max": 20, "step": 0.5,
     "hidden": True},
    {"key": "caller_silence", "platform": "number", "name": "Caller silence", "min": 0.5, "max": 5, "step": 0.1,
     "hidden": True},
    {"key": "turn_ceiling", "platform": "number", "name": "Turn ceiling", "min": 10, "max": 300, "step": 10,
     "hidden": True},
    {"key": "vol", "platform": "number", "name": "Volume", "min": 0, "max": 10, "step": 1},
]
STATE = {"ducking_restore": 1.0, "continuous_speech_limit": 0,
         "wakeword_friday_mode": "off", "wakeword_friday_threshold": 0.5,
         "wakeword_sexta_feira_mode": "active", "wakeword_sexta_feira_sensitivity": 0.35,
         "ota_channel": "stable", "record_ambient": True, "record_activations": False,
         "two_beam_listening": False, "tv_azimuth": -1, "tv_elevation": 20, "caller_margin": 6,
         "tv_margin": 6, "caller_silence": 1.5, "turn_ceiling": 60}


def make_sat(got, state=None, answer=None):
    h = hello_msg()
    h["device"] = {"id": "sat1", "kind": "satellite", "name": "sat1"}
    h["capabilities"] = CAPS
    h["state"] = dict(STATE if state is None else state)

    async def on_command(ws, cmd):
        got.append((cmd["key"], cmd["value"]))
        await ws.send_json({"type": "result", "id": cmd["id"], **(answer or {"ok": True})})

    return FakeAgent(h, on_command)


async def setup(hass, sat):
    await sat.start()
    sub = ConfigSubentryData(data={"host": "127.0.0.1", "port": sat.port, "token": "t"},
                             subentry_type="satellite", title="s", unique_id=None, subentry_id="s0")
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="F", subentries_data=[sub])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for(lambda: entry.runtime_data["s0"].connected)
    return entry


async def open_advanced(hass, entry):
    r = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "satellite"), context={"source": "reconfigure", "subentry_id": "s0"})
    assert r["type"] == FlowResultType.MENU
    return await hass.config_entries.subentries.async_configure(r["flow_id"], {"next_step_id": "advanced"})


def form_values(**changes):
    return {**STATE, **changes}


async def test_menu_has_advanced(hass):
    sat = make_sat([])
    entry = await setup(hass, sat)
    r = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "satellite"), context={"source": "reconfigure", "subentry_id": "s0"})
    assert r["menu_options"] == ["connection", "wifi", "room_sensors", "advanced"]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_form_shows_current_values(hass):
    sat = make_sat([])
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    assert r["type"] == FlowResultType.FORM and r["step_id"] == "advanced"
    suggested = {str(k): k.description["suggested_value"] for k in r["data_schema"].schema
                 if k.description and "suggested_value" in k.description}
    assert suggested == STATE
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_sends_only_changes_and_logs(hass):
    seen = []
    hass.bus.async_listen("logbook_entry", lambda e: seen.append(e.data.get("message", "")))
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(
        r["flow_id"], form_values(wakeword_friday_mode="shadow", ducking_restore=2.0))
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "advanced_saved"
    assert sorted(got) == [("ducking_restore", 2.0), ("wakeword_friday_mode", "shadow")]
    await hass.async_block_till_done()  # the logbook event reaches the listener on a later loop turn (flaky on CI, 15/11)
    assert any("wakeword_friday_mode off → shadow" in m and m.startswith("Advanced settings") for m in seen)
    assert dict(entry.subentries["s0"].data) == {"host": "127.0.0.1", "port": sat.port, "token": "t"}
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_needs_one_active_word(hass):
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(
        r["flow_id"], form_values(wakeword_sexta_feira_mode="off"))
    assert r["type"] == FlowResultType.FORM and r["errors"] == {"base": "one_active_word"}
    assert got == []
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_aborts_when_disconnected(hass):
    sat = make_sat([])
    entry = await setup(hass, sat)
    await sat.stop()
    await wait_for(lambda: not entry.runtime_data["s0"].connected)
    r = await open_advanced(hass, entry)
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "satellite_unavailable"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_advanced_has_no_ducking_and_word_modes_are_dropdowns(hass):
    """11/11: ducking and its level live on the device page; the word modes are dropdowns."""
    sat = make_sat([])
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    fields = {str(k): v for k, v in r["data_schema"].schema.items()}
    assert "ducking" not in fields and "ducking_level" not in fields and "ducking_restore" in fields
    assert fields["wakeword_friday_mode"].config["mode"] == "dropdown"
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_apply_failure_shows_error(hass):
    sat = make_sat([], answer={"ok": False, "error": "rejected"})
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(ducking_restore=2.0))
    assert r["type"] == FlowResultType.FORM and r["errors"] == {"base": "apply_failed"}
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_without_changes_sends_nothing(hass):
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values())
    assert r["type"] == FlowResultType.ABORT and got == []
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_swapping_the_active_word_activates_first(hass):
    """Turning friday on and sexta_feira off in one submit never leaves the Pi without an active word."""
    got = []
    sat = make_sat(got, state=dict(STATE, wakeword_friday_mode="active", wakeword_sexta_feira_mode="off"))
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(
        wakeword_friday_mode="off", wakeword_sexta_feira_mode="active"))
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "advanced_saved"
    assert got == [("wakeword_sexta_feira_mode", "active"), ("wakeword_friday_mode", "off")]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_refuses_when_program_values_unknown(hass):
    """Program off: the agent reports no settings, so the form must not offer (and send) blank defaults."""
    got = []
    sat = make_sat(got, state={"program_state": "off"})
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "satellite_values_unknown"
    assert got == []
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_has_the_update_channel(hass):
    """14/11: the update channel is a dropdown in the Advanced step with its own option labels, and is sent as set."""
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    fields = {str(k): v for k, v in r["data_schema"].schema.items()}
    assert fields["ota_channel"].config["mode"] == "dropdown"
    assert fields["ota_channel"].config["translation_key"] == "ota_channel"
    assert fields["wakeword_friday_mode"].config["translation_key"] == "wakeword_mode"
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(ota_channel="alpha"))
    assert r["type"] == FlowResultType.ABORT and got == [("ota_channel", "alpha")]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_recording_switches_are_sent_when_changed(hass):
    """18/11: the recording switches are booleans in the Advanced step; unchanged ones send nothing."""
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    fields = {str(k): v for k, v in r["data_schema"].schema.items()}
    assert "record_ambient" in fields and "record_activations" in fields
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(record_activations=True))
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "advanced_saved"
    assert got == [("record_activations", True)]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_two_beam_keys_are_shown_and_sent(hass):
    """26/11: the two-beam settings are in the Advanced step; only changed ones are sent."""
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    fields = {str(k) for k in r["data_schema"].schema}
    assert {"two_beam_listening", "tv_azimuth", "tv_elevation", "caller_margin", "tv_margin",
            "caller_silence", "turn_ceiling"} <= fields
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(tv_azimuth=120))
    assert r["type"] == FlowResultType.ABORT and got == [("tv_azimuth", 120)]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_other_field_sends_no_wake_threshold(hass):
    """Owner 16/12: saving Advanced with another field changed must not send a wake word threshold (it would become
    the owner's: manual mark), even when the stored value has float noise the form rounds to the field's step."""
    got = []
    sat = make_sat(got, state=dict(STATE, wakeword_friday_threshold=0.1 + 0.2))
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    r = await hass.config_entries.subentries.async_configure(
        r["flow_id"], form_values(wakeword_friday_threshold=0.3, ducking_restore=2.0))
    assert r["type"] == FlowResultType.ABORT and got == [("ducking_restore", 2.0)]
    assert not any(k.endswith(("_threshold", "_sensitivity")) for k, _ in got)
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_retyping_the_same_threshold_sends_nothing(hass):
    """Owner 16/12: only a different value sets the manual mark; within 0.005 of the current value is the same."""
    got = []
    sat = make_sat(got, state=dict(STATE, wakeword_sexta_feira_sensitivity=0.1 + 0.2))
    entry = await setup(hass, sat)
    for key, typed in (("wakeword_friday_threshold", 0.5), ("wakeword_sexta_feira_sensitivity", 0.3)):
        r = await open_advanced(hass, entry)
        r = await hass.config_entries.subentries.async_configure(
            r["flow_id"], form_values(**{"wakeword_sexta_feira_sensitivity": 0.3, key: typed}))
        assert r["type"] == FlowResultType.ABORT
    assert got == []
    r = await open_advanced(hass, entry)
    await hass.config_entries.subentries.async_configure(
        r["flow_id"], form_values(wakeword_friday_threshold=0.51, wakeword_sexta_feira_sensitivity=0.3))
    assert got == [("wakeword_friday_threshold", 0.51)]  # a different value is sent (and becomes the owner's)
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def test_advanced_sends_both_threshold_names_through_the_flow(hass):
    """The new `_threshold` name (a v0.6 satellite) and the old `_sensitivity` name (older than 0.6.0) both reach the
    satellite as the key the satellite announced, and only the changed one is sent."""
    got = []
    sat = make_sat(got)
    entry = await setup(hass, sat)
    r = await open_advanced(hass, entry)
    fields = {str(k) for k in r["data_schema"].schema}
    assert {"wakeword_friday_threshold", "wakeword_sexta_feira_sensitivity"} <= fields
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], form_values(
        wakeword_friday_threshold=0.4, wakeword_sexta_feira_sensitivity=0.3))
    assert r["type"] == FlowResultType.ABORT and r["reason"] == "advanced_saved"
    assert sorted(got) == [("wakeword_friday_threshold", 0.4), ("wakeword_sexta_feira_sensitivity", 0.3)]
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()
