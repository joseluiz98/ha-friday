"""Provisioning orchestrator: steps, retries, failures, area naming, retry service, legacy satellite ignored."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.friday import provisioning as pv
from custom_components.friday.const import DOMAIN

from .test_connection import FakeAgent, fast_backoff, hello_msg, wait_for  # noqa: F401

SAT = "sat-abc123"
INFO = {"program_password": "pw-from-pi", "sync_pubkey": "ssh-ed25519 AAAA sat-abc123-satsync", "mic": "jabra-speak-410",
        "versions": {"program": "x", "agent": "0.1.0"}, "ip": "192.0.2.60"}
BUNDLE = {"url": "http://vm/v1/bundles/tok", "sha256": "a" * 64, "expires_in": 600, "people": ["Ana"]}


class Conn:
    """A fake FridayConnection: records commands; answers come from `responses` (value, exception or callable)."""

    def __init__(self, kind, responses=None, connected=True):
        self.calls = []
        self.responses = responses or {}
        self.connected = connected
        self.hello = SimpleNamespace(device={"id": SAT if kind == "satellite" else "server", "kind": kind})

    async def send(self, name, timeout=10, **fields):
        self.calls.append((name, fields))
        r = self.responses.get(name, {})
        if isinstance(r, list):  # a sequence of answers, the last one repeats
            r = r.pop(0) if len(r) > 1 else r[0]
        if isinstance(r, Exception):
            raise r
        return r

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def reg(tmp_path, monkeypatch):
    path = tmp_path / "satellites.json"
    path.write_text(json.dumps({"sat-0a1b2c": {"comodo": "Escritório", "senha": "legacy", "ip": "192.0.2.15",
                                               "player": "media_player.escritorio"}}))
    monkeypatch.setattr(pv, "SATELLITES_JSON", str(path))
    return path


@pytest.fixture
def notes():
    with patch.object(pv.persistent_notification, "async_create") as create, \
            patch.object(pv.persistent_notification, "async_dismiss"), \
            patch.object(pv, "async_log_entry") as log:
        yield SimpleNamespace(create=create, log=log)


def make(hass, sat, server, provisioned=False):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="F", subentries_data=[
        ConfigSubentryData(data={"host": "h", "port": 1, "token": "t", "provisioned": provisioned},
                           subentry_type="satellite", title=f"Satellite {SAT}", unique_id=SAT, subentry_id="s1"),
        ConfigSubentryData(data={"host": "h", "port": 2, "token": "t"}, subentry_type="server", title="Server",
                           unique_id=None, subentry_id="s0")])
    entry.add_to_hass(hass)
    entry.runtime_data = {"s0": server, "s1": sat}
    delays = []

    async def sleep(s):
        delays.append(s)

    orch = pv.Orchestrator(hass, SAT, "s1", sleep=sleep)
    return entry, orch, delays


OTA_TOKEN = {"token": "ota-secret", "url": "https://vm:8802", "fingerprint": "ab" * 32}


def ota_status(installed="v0.3.0", target="v0.3.0", report=None, channel="stable"):
    return {"targets": {"stable": target, "alpha": target},
            "devices": {SAT: {"channel": channel, "installed": installed, "last_report": report}}}


def good_server():
    return Conn("server", {"register_sync_key": {}, "prepare_bundle": BUNDLE, "ota_issue_token": OTA_TOKEN,
                           "ota_status": ota_status()})


def good_sat():
    return Conn("satellite", {"provision_info": INFO, "apply_bundle": {}, "start_onboarding": {}, "say": {},
                              "ota_set_credentials": {}, "ota_install": {}})


def said(conn):
    return [c[1]["keys"] for c in conn.calls if c[0] == "say"]


async def test_steps_run_in_order_and_register_the_satellite(hass, reg, notes):
    sat, server = good_sat(), good_server()
    entry, orch, _ = make(hass, sat, server)
    hass.config_entries  # noqa: B018
    area = ar.async_get(hass).async_create("Sala")
    await orch.run()
    assert sat.names() == ["provision_info", "apply_bundle", "ota_set_credentials", "apply_bundle", "start_onboarding"]
    assert server.names() == ["register_sync_key", "prepare_bundle", "ota_issue_token", "ota_status", "prepare_bundle"]
    assert server.calls[0][1] == {"sat_id": SAT, "pubkey": INFO["sync_pubkey"]}
    assert [c[1]["kind"] for c in server.calls if c[0] == "prepare_bundle"] == ["update", "voices"]
    assert sat.calls[1][1] == {"kind": "update", "url": BUNDLE["url"], "sha256": BUNDLE["sha256"]}
    assert sat.calls[2][1] == {"token": "ota-secret", "url": "https://vm:8802", "fingerprint": "ab" * 32}
    facts = sat.calls[4][1]["facts"]
    assert facts == {"areas": [{"id": area.id, "name": "Sala"}], "known_voices": ["Ana"], "failed_steps": []}
    data = json.loads(reg.read_text())
    assert data[SAT] == {"comodo": "", "ip": "192.0.2.60", "senha": "pw-from-pi"}
    assert data["sat-0a1b2c"]["senha"] == "legacy" and data["sat-0a1b2c"]["player"] == "media_player.escritorio"
    assert reg.stat().st_mode & 0o777 == 0o600
    assert list(reg.parent.glob("satellites.json.bak.*"))  # the first change of the day keeps a copy
    assert not notes.create.called
    assert set((await orch.steps_state()).values()) == {"done"}


async def test_finished_steps_are_not_repeated(hass, reg, notes):
    sat, server = good_sat(), good_server()
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    n = len(sat.calls)
    await orch.run()
    assert len(sat.calls) == n


async def test_retry_then_success(hass, reg, notes):
    sat = good_sat()
    sat.responses["provision_info"] = [HomeAssistantError("timeout"), HomeAssistantError("timeout"), INFO]
    _, orch, delays = make(hass, sat, good_server())
    await orch.run()
    assert delays == [5, 30]  # waits before attempts 2 and 3
    assert sat.names().count("provision_info") == 3
    assert not notes.create.called
    assert (await orch.steps_state())["info"] == "done"


async def test_final_failure_notifies_and_is_told_to_the_satellite(hass, reg, notes):
    server = good_server()
    server.responses["register_sync_key"] = HomeAssistantError("io")
    sat = good_sat()
    _, orch, delays = make(hass, sat, server)
    await orch.run()
    assert server.names().count("register_sync_key") == pv.ATTEMPTS
    assert (await orch.steps_state())["sync_key"] == "failed"
    assert notes.create.call_args.kwargs["notification_id"] == f"friday_provisioning_{SAT}_sync_key"
    assert "sync_key" in notes.create.call_args.args[1]
    assert any("sync_key" in c.args[2] for c in notes.log.call_args_list)
    # the other steps still ran, and onboarding got the failed step to say out loud
    assert sat.calls[-1][0] == "start_onboarding" and sat.calls[-1][1]["facts"]["failed_steps"] == ["sync_key"]


async def test_no_voices_on_the_vm_is_not_a_failure(hass, reg, notes):
    server = good_server()
    server.responses["prepare_bundle"] = [BUNDLE, HomeAssistantError("source_missing")]
    sat = good_sat()
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["voices"] == "done"
    assert sat.calls[-1][1]["facts"]["known_voices"] == [] and not notes.create.called


async def test_server_offline_fails_the_steps_that_need_it(hass, reg, notes):
    sat = good_sat()
    server = good_server()
    server.connected = False
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    state = await orch.steps_state()
    assert state["sync_key"] == state["update"] == state["voices"] == "failed"
    assert state["registry"] == "done" and state["onboarding"] == "done"
    assert sat.calls[-1][1]["facts"]["failed_steps"] == ["sync_key", "update", "ota_credentials", "ota_converge", "voices"]


async def test_retry_redoes_only_the_failed_steps(hass, reg, notes):
    server = good_server()
    server.responses["register_sync_key"] = [HomeAssistantError("io")] * 3 + [{}]
    sat = good_sat()
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["sync_key"] == "failed"
    before_sat = len(sat.calls)
    await orch.run(retry=True)
    assert (await orch.steps_state())["sync_key"] == "done"
    assert server.names().count("register_sync_key") == 4
    assert len(sat.calls) == before_sat  # same process: the info is still known
    # a fresh process (HA restarted) has no info: it asks the satellite again, only for the failed step
    server.responses["register_sync_key"] = [HomeAssistantError("io")] * 3 + [{}]
    await orch._save_step("sync_key", "failed", "x")
    orch2 = pv.Orchestrator(hass, SAT, "s1", sleep=orch._sleep)
    await orch2.run(retry=True)
    assert [c[0] for c in sat.calls[before_sat:] if c[0] != "say"] == ["provision_info"]


async def test_factory_reset_removes_the_satellite_from_home_assistant(hass, reg, notes):
    hello = _hello("satellite", SAT)
    hello["capabilities"] = [{"key": "reset_home", "platform": "button", "name": "Forget home"}]
    hello["state"] = {}
    sat = FakeAgent(hello, answering([], {"press": {"forgot_home": True}}))
    server = FakeAgent(_hello("server", "server"))
    entry = await _setup(hass, [("satellite", sat, {"provisioned": True}), ("server", server, {})], [SAT, None])
    button = "button.friday_sat_abc123_reset_home"
    await wait_for(lambda: er.async_get(hass).async_get(button) is not None, timeout=5)
    other = json.loads(reg.read_text())["sat-0a1b2c"]
    pv.write_registry(str(reg), SAT, {"comodo": "Sala"})
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await wait_for(lambda: all(s.unique_id != SAT for s in entry.subentries.values()), timeout=5)
    await hass.async_block_till_done()
    assert dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SAT), entry.entry_id) is None
    assert er.async_get(hass).async_get(button) is None
    data = json.loads(reg.read_text())
    assert SAT not in data and data["sat-0a1b2c"] == other
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()
    await server.stop()


async def test_settings_area_is_not_offered_as_a_room(hass, reg, notes):
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    ar.async_get(hass).async_create("Sala")
    ar.async_get(hass).async_create("Ajustes do Mark")
    await orch.run()
    facts = [c for c in sat.calls if c[0] == "start_onboarding"][0][1]["facts"]
    assert [a["name"] for a in facts["areas"]] == ["Sala"]


async def test_area_selected_sets_area_title_and_registry(hass, reg, notes):
    sat, server = good_sat(), good_server()
    entry, orch, _ = make(hass, sat, server)
    area = ar.async_get(hass).async_create("Sala de estar")
    await orch.run()
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await orch.area_selected(area.id)
    sub = entry.subentries["s1"]
    assert sub.title == "Satellite Sala de estar"
    assert sub.data["area_id"] == area.id and sub.data["provisioned"] is False  # flips when the conversation closes
    data = json.loads(reg.read_text())
    assert data[SAT]["comodo"] == "Sala de estar" and data[SAT]["senha"] == "pw-from-pi"
    assert data["sat-0a1b2c"]["comodo"] == "Escritório"  # others untouched
    device = _device(hass, entry)
    assert device.area_id == area.id


async def test_ready_is_said_once_when_the_conversation_closes_and_marks_provisioned(hass, reg, notes):
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    area = ar.async_get(hass).async_create("Sala")
    await orch.run()
    await orch.conversation_closed()  # before the area: nothing happens
    assert said(sat) == [] and entry.subentries["s1"].data["provisioned"] is False
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await orch.area_selected(area.id)
        assert said(sat) == []  # the conversation is still open
        await orch.conversation_closed()
        await orch.conversation_closed()
    assert said(sat) == [["ready"]]
    assert entry.subentries["s1"].data["provisioned"] is True


async def test_ready_waits_when_the_conversation_reopens_for_voice_enrollment(hass, reg, notes):
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    area = ar.async_get(hass).async_create("Sala")
    await orch.run()
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await orch.area_selected(area.id)
        sat.state = {"program_state": "conversation"}  # the enrollment reopened it during the settle wait
        await orch.conversation_closed()
        assert said(sat) == [] and entry.subentries["s1"].data["provisioned"] is False
        sat.state = {"program_state": "idle"}  # the enrollment ended
        await orch.conversation_closed()
    assert said(sat) == [["ready"]]
    assert entry.subentries["s1"].data["provisioned"] is True


async def test_ready_is_not_said_when_a_step_failed_but_provisioned_flips(hass, reg, notes):
    server = good_server()
    server.responses["register_sync_key"] = HomeAssistantError("io")
    sat = good_sat()
    entry, orch, _ = make(hass, sat, server)
    area = ar.async_get(hass).async_create("Sala")
    await orch.run()
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await orch.area_selected(area.id)
        await orch.conversation_closed()
    assert "ready" not in [k for keys in said(sat) for k in keys]
    assert entry.subentries["s1"].data["provisioned"] is True


async def test_step_failed_is_said_for_each_final_failure_and_offline_is_ignored(hass, reg, notes):
    server = good_server()
    server.responses["register_sync_key"] = HomeAssistantError("io")
    sat = good_sat()
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert said(sat) == [["step_failed"]]
    sat2 = good_sat()
    sat2.connected = False
    _, orch2, _ = make(hass, sat2, good_server())
    await orch2.say(["step_failed"])  # no raise, nothing sent
    assert said(sat2) == []


async def test_unknown_area_changes_nothing(hass, reg, notes):
    entry, orch, _ = make(hass, good_sat(), good_server())
    await orch.area_selected("not_an_area")
    assert entry.subentries["s1"].title == f"Satellite {SAT}" and "area_id" not in entry.subentries["s1"].data


def _device(hass, entry):
    return next(d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
                if (DOMAIN, SAT) in d.identifiers)


def test_write_registry_only_touches_the_given_entry(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"a": {"x": 1}}))
    pv.write_registry(str(p), "b", {"ip": "1"}, {"comodo": ""})
    pv.write_registry(str(p), "b", {"comodo": "Sala"})
    pv.write_registry(str(p), "b", {"ip": "2"}, {"comodo": ""})
    assert json.loads(p.read_text()) == {"a": {"x": 1}, "b": {"comodo": "Sala", "ip": "2"}}


# ---- wiring with real websockets
def _hello(kind, dev_id):
    h = hello_msg()
    h["device"] = {"id": dev_id, "kind": kind, "name": dev_id}
    return h


async def _setup(hass, agents, extra=None):
    subs = []
    for i, (kind, agent, data) in enumerate(agents):
        await agent.start()
        subs.append(ConfigSubentryData(data={"host": "127.0.0.1", "port": agent.port, "token": "t", **data},
                                       subentry_type=kind, title=kind, unique_id=extra[i] if extra else None,
                                       subentry_id=f"s{i}"))
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="F", subentries_data=subs)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for i in range(len(agents)):
        await wait_for(lambda i=i: entry.runtime_data[f"s{i}"].hello is not None)
    await hass.async_block_till_done()
    return entry


def answering(sink, data=None):
    async def on_command(ws, cmd):
        sink.append(cmd["name"])
        await ws.send_json({"type": "result", "id": cmd["id"], "ok": True, "data": (data or {}).get(cmd["name"], {})})
    return on_command


async def test_legacy_satellite_never_enters_the_orchestrator(hass, reg, notes):
    got = []
    sat = FakeAgent(_hello("satellite", "sat-0a1b2c"), answering(got))
    entry = await _setup(hass, [("satellite", sat, {})], ["sat-0a1b2c"])  # no `provisioned` key: legacy
    await hass.async_block_till_done()
    assert got == [] and not hass.data.get(DOMAIN, {}).get("orchestrators")
    with pytest.raises(ServiceValidationError):
        dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "sat-0a1b2c")})
        await hass.services.async_call(DOMAIN, "retry_provisioning", {"device_id": dev.id}, blocking=True)
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()


async def provisioning_finished(hass, sat_got):
    """`start_onboarding` reaches the satellite before run() releases its lock; a retry or an event sent in that gap
    races with the run."""
    await wait_for(lambda: "start_onboarding" in sat_got, timeout=8)
    await wait_for(lambda: not hass.data[DOMAIN]["orchestrators"][SAT]._lock.locked(), timeout=8)


async def test_new_satellite_is_provisioned_on_first_connect_and_area_event_applies(hass, reg, notes):
    sat_got, srv_got = [], []
    area = ar.async_get(hass).async_create("Sala")
    sat = FakeAgent(_hello("satellite", SAT), answering(sat_got, {"provision_info": INFO}))
    server = FakeAgent(_hello("server", "server"), answering(srv_got, {"prepare_bundle": BUNDLE,
                                                                             "ota_issue_token": OTA_TOKEN}))
    entry = await _setup(hass, [("satellite", sat, {"provisioned": False}), ("server", server, {})], [SAT, None])
    await provisioning_finished(hass, sat_got)
    assert sat_got == ["provision_info", "apply_bundle", "ota_set_credentials", "apply_bundle", "start_onboarding"]
    assert srv_got == ["register_sync_key", "prepare_bundle", "ota_issue_token", "ota_status", "prepare_bundle"]
    # the satellite reports the area picked in the presentation
    sockets = len(sat.sockets)
    await sat.sockets[-1].send_json({"type": "event", "key": "onboarding", "event_type": "area_selected",
                                     "data": {"area_id": area.id}})
    await wait_for(lambda: entry.subentries["s0"].title == "Satellite Sala", timeout=5)
    assert entry.subentries["s0"].data.get("provisioned") is False  # the presentation is still going
    # the conversation closes: the satellite is told `ready` and the subentry is provisioned
    # picking the area reloads the entry: an `idle` sent on the connection being replaced would be lost
    await wait_for(lambda: len(sat.sockets) > sockets and not sat.sockets[-1].closed
                   and entry.runtime_data["s0"].connected, timeout=8)
    await hass.async_block_till_done()
    await sat.sockets[-1].send_json({"type": "state", "changes": {"program_state": "idle"}, "origin": "voice"})
    await wait_for(lambda: entry.subentries["s0"].data.get("provisioned") is True, timeout=5)
    assert "say" in sat_got
    assert json.loads(reg.read_text())[SAT]["comodo"] == "Sala"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()
    await server.stop()


async def test_retry_service_redoes_failed_steps(hass, reg, notes):
    sat_got, srv_got = [], []
    sat = FakeAgent(_hello("satellite", SAT), answering(sat_got, {"provision_info": INFO}))
    server = FakeAgent(_hello("server", "server"), answering(srv_got, {"prepare_bundle": BUNDLE,
                                                                             "ota_issue_token": OTA_TOKEN}))
    entry = await _setup(hass, [("satellite", sat, {"provisioned": False}), ("server", server, {})], [SAT, None])
    await provisioning_finished(hass, sat_got)
    orch = hass.data[DOMAIN]["orchestrators"][SAT]
    await orch._save_step("voices", "failed", "boom")
    dev = _device(hass, entry)
    n = srv_got.count("prepare_bundle")
    await hass.services.async_call(DOMAIN, "retry_provisioning", {"device_id": dev.id}, blocking=True)
    await wait_for(lambda: srv_got.count("prepare_bundle") == n + 1)
    await hass.async_block_till_done()
    assert (await orch.steps_state())["voices"] == "done"
    await hass.config_entries.async_unload(entry.entry_id)
    await sat.stop()
    await server.stop()


async def test_converge_installs_the_channel_release_and_waits_for_it(hass, reg, notes):
    sat, server = good_sat(), good_server()
    server.responses["ota_status"] = [ota_status(installed="v0.2.1")] * 3 + [ota_status(installed="v0.3.0")]
    _, orch, delays = make(hass, sat, server)
    await orch.run()
    assert "ota_install" in sat.names() and ["updating"] in said(sat)
    assert (await orch.steps_state())["ota_converge"] == "done" and not notes.create.called
    assert ["update_slow"] not in said(sat)


async def test_converge_says_slow_and_fails_on_a_rollback_then_goes_on(hass, reg, notes):
    sat, server = good_sat(), good_server()
    bad = {"at": 5, "tag": "v0.3.0", "result": "rolled_back", "stage": "health", "error": ""}
    n = pv.OTA_SLOW_S // pv.OTA_POLL_S + 1
    server.responses["ota_status"] = [ota_status(installed="v0.2.1")] * n + [ota_status(installed="v0.2.1", report=bad)]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    state = await orch.steps_state()
    assert state["ota_converge"] == "failed" and state["voices"] == "done" and state["onboarding"] == "done"
    assert sat.names().count("ota_install") == 1  # one attempt: the satellite and the VM retry on their own
    assert ["update_slow"] in said(sat) and ["step_failed"] in said(sat)
    assert "ota_rolled_back" in notes.create.call_args[0][1]


async def test_converge_times_out(hass, reg, notes):
    sat, server = good_sat(), good_server()
    server.responses["ota_status"] = [ota_status(installed="v0.2.1")]
    _, orch, delays = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["ota_converge"] == "failed"
    assert sum(d for d in delays if d == pv.OTA_POLL_S) >= pv.OTA_CONVERGE_TIMEOUT_S


async def test_converge_with_nothing_to_install_is_done_at_once(hass, reg, notes):
    sat, server = good_sat(), good_server()
    server.responses["ota_status"] = [ota_status(installed="v0.3.0", target="v0.3.0")]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert "ota_install" not in sat.names() and ["updating"] not in said(sat)


async def test_provisioned_satellite_without_credential_gets_one_silently_once(hass):
    from custom_components.friday import _issue_missing_ota_credentials
    sat, server = good_sat(), good_server()
    sat.state = {"ota_credentials": False}
    server.state = {}
    entry, _, _ = make(hass, sat, server, provisioned=True)
    _issue_missing_ota_credentials(hass, entry, sat)
    await hass.async_block_till_done()
    _issue_missing_ota_credentials(hass, entry, sat)  # once per start
    await hass.async_block_till_done()
    assert sat.names() == ["ota_set_credentials"] and server.names() == ["ota_issue_token"]
    assert said(sat) == []


async def test_new_satellite_does_not_get_the_silent_credential(hass):
    from custom_components.friday import _issue_missing_ota_credentials
    sat, server = good_sat(), good_server()
    sat.state, server.state = {"ota_credentials": False}, {}
    entry, _, _ = make(hass, sat, server, provisioned=False)
    _issue_missing_ota_credentials(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names() == [] and server.names() == []


async def test_converge_accepts_a_newer_installed_release(hass, reg, notes):
    sat, server = good_sat(), good_server()
    server.responses["ota_status"] = [ota_status(installed="v0.4.0", target="v0.3.0")]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["ota_converge"] == "done" and "ota_install" not in sat.names()


async def test_converge_waits_through_a_transient_failure_and_a_moving_target(hass, reg, notes):
    sat, server = good_sat(), good_server()
    blip = {"at": 5, "tag": "v0.3.0", "result": "failed", "stage": "download", "error": "timeout"}
    server.responses["ota_status"] = [ota_status(installed="v0.2.1"), ota_status(installed="v0.2.1", report=blip),
                                      ota_status(installed="v0.3.0", target="v0.3.1"),
                                      ota_status(installed="v0.3.1", target="v0.3.1")]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["ota_converge"] == "done"
    assert server.names().count("ota_status") == 4


async def test_converge_waits_for_an_install_already_running(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses["ota_install"] = HomeAssistantError("in_progress")
    server.responses["ota_status"] = [ota_status(installed="v0.2.1"), ota_status(installed="v0.3.0")]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["ota_converge"] == "done"


async def test_converge_says_nothing_when_the_satellite_refuses(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses["ota_install"] = HomeAssistantError("no_credentials")
    server.responses["ota_status"] = [ota_status(installed="v0.2.1")]
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert (await orch.steps_state())["ota_converge"] == "failed" and ["updating"] not in said(sat)


async def test_onboarding_tells_the_voice_the_area_chosen_with_the_code(hass, reg, notes):
    """18/11: an area picked in the add-satellite form reaches the presentation conversation, which then does not ask."""
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    area = ar.async_get(hass).async_create("Sala")
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, SAT)})
    dr.async_get(hass).async_update_device(dev.id, area_id=area.id)
    await orch.run()
    facts = [c for c in sat.calls if c[0] == "start_onboarding"][0][1]["facts"]
    assert facts["current_area"] == {"id": area.id, "name": "Sala"}


async def test_device_area_change_updates_the_registry_room(hass, reg, notes):
    """18/11: the device's area in HA is the truth; moving it (form, voice or by hand) rewrites the room the voice
    reads from satellites.json. A satellite not registered yet (no port password) is never created there."""
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    await orch.run()  # registers SAT with comodo ""
    hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, pv.device_area_listener(hass))
    sala = ar.async_get(hass).async_create("Sala")
    devs = dr.async_get(hass)
    dev = devs.async_get_or_create(config_entry_id=entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, SAT)})
    devs.async_update_device(dev.id, area_id=sala.id)
    await hass.async_block_till_done()
    data = json.loads(reg.read_text())
    assert data[SAT]["comodo"] == "Sala" and data[SAT]["senha"] == "pw-from-pi"
    assert data["sat-0a1b2c"]["comodo"] == "Escritório"
    devs.async_update_device(dev.id, area_id=None)
    await hass.async_block_till_done()
    assert json.loads(reg.read_text())[SAT]["comodo"] == ""
    other = devs.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "sat-999999")})
    devs.async_update_device(other.id, area_id=sala.id)
    await hass.async_block_till_done()
    assert "sat-999999" not in json.loads(reg.read_text())



async def test_device_name_given_by_the_owner_reaches_the_registry(hass, reg, notes):
    """The name the owner gave the satellite in HA (`name_by_user`) is mirrored in satellites.json, so the VM can name
    the satellite in its notices when no room is known. The default name ("Satellite sat-...") is never copied."""
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    await orch.run()
    hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, pv.device_area_listener(hass))
    devs = dr.async_get(hass)
    dev = devs.async_get_or_create(config_entry_id=entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, SAT)},
                                   name=f"Satellite {SAT}")
    await hass.async_block_till_done()
    assert "name_by_user" not in json.loads(reg.read_text())[SAT] or json.loads(reg.read_text())[SAT]["name_by_user"] == ""
    devs.async_update_device(dev.id, name_by_user="Teste 1")
    await hass.async_block_till_done()
    data = json.loads(reg.read_text())
    assert data[SAT]["name_by_user"] == "Teste 1" and data[SAT]["senha"] == "pw-from-pi"
    assert data[SAT]["comodo"] == ""  # the room is untouched
    devs.async_update_device(dev.id, name_by_user=None)
    await hass.async_block_till_done()
    assert json.loads(reg.read_text())[SAT]["name_by_user"] == ""


async def test_setup_catches_up_with_names_given_while_the_integration_was_off(hass, reg, notes):
    sat = good_sat()
    entry, orch, _ = make(hass, sat, good_server())
    await orch.run()
    devs = dr.async_get(hass)
    dev = devs.async_get_or_create(config_entry_id=entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, SAT)})
    devs.async_update_device(dev.id, name_by_user="Teste 2")
    pv.sync_registry_rooms(hass, entry)
    await hass.async_block_till_done()
    assert json.loads(reg.read_text())[SAT]["name_by_user"] == "Teste 2"


# ---- the VM host key for the nightly upload (plan 2026-11-18 Task 3)
HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHostHostHostHostHostHostHostHostHostHost12"
INFO_HOST = {**INFO, "sync_host": "vm.test", "sync_host_known": False}


async def test_pairing_pins_the_vm_host_key_on_the_satellite(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses.update({"provision_info": INFO_HOST, "set_sync_host_key": {}})
    server.responses["register_sync_key"] = {"changed": True, "host_key": HOST_KEY}
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert sat.names()[:2] == ["provision_info", "set_sync_host_key"]
    assert sat.calls[1][1] == {"host": "vm.test", "key": HOST_KEY}
    assert set((await orch.steps_state()).values()) == {"done"}


async def test_pairing_without_a_vm_host_key_still_finishes_the_step(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses["provision_info"] = INFO_HOST
    _, orch, _ = make(hass, sat, server)  # register_sync_key answers {} (a server without the key file)
    await orch.run()
    assert "set_sync_host_key" not in sat.names()
    assert (await orch.steps_state())["sync_key"] == "done"


async def test_pairing_an_old_image_tolerates_the_unknown_command(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses.update({"provision_info": INFO_HOST, "set_sync_host_key": HomeAssistantError("unknown_command")})
    server.responses["register_sync_key"] = {"changed": True, "host_key": HOST_KEY}
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert sat.names().count("set_sync_host_key") == 1
    assert (await orch.steps_state())["sync_key"] == "done"


async def test_pairing_fails_the_step_when_the_satellite_refuses_the_key(hass, reg, notes):
    sat, server = good_sat(), good_server()
    sat.responses.update({"provision_info": INFO_HOST, "set_sync_host_key": HomeAssistantError("invalid_key")})
    server.responses["register_sync_key"] = {"changed": True, "host_key": HOST_KEY}
    _, orch, _ = make(hass, sat, server)
    await orch.run()
    assert sat.names().count("set_sync_host_key") == pv.ATTEMPTS
    assert (await orch.steps_state())["sync_key"] == "failed"


def _paired(hass, known, provisioned=True):
    sat, server = good_sat(), good_server()
    sat.responses.update({"provision_info": {**INFO_HOST, "sync_host_known": bool(known)}, "set_sync_host_key": {}})
    server.responses["sync_host_key"] = {"host_key": HOST_KEY}
    sat.state = {} if known is None else {"sync_host_known": known}
    server.state = {}
    entry, orch, _ = make(hass, sat, server, provisioned=provisioned)
    return entry, orch, sat, server


async def test_paired_satellite_without_the_host_key_gets_it_without_redoing_steps(hass, notes):
    from custom_components.friday import _pin_missing_sync_host_key
    entry, orch, sat, server = _paired(hass, known=False)
    await orch._save_step("sync_key", "done")
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names() == ["provision_info", "set_sync_host_key"]
    assert sat.calls[1][1] == {"host": "vm.test", "key": HOST_KEY}
    assert server.names() == ["sync_host_key"]  # read-only: authorized_keys is not rewritten
    assert said(sat) == [] and (await orch.steps_state()) == {"sync_key": "done"}


@pytest.mark.parametrize("known", [True, None])  # pinned already / an agent too old to report it
async def test_satellite_with_the_host_key_or_too_old_is_left_alone(hass, notes, known):
    from custom_components.friday import _pin_missing_sync_host_key
    entry, _, sat, server = _paired(hass, known=known)
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names() == [] and server.names() == []


async def test_host_key_catch_up_waits_for_the_server(hass, notes):
    from custom_components.friday import _pin_missing_sync_host_key
    entry, _, sat, server = _paired(hass, known=False)
    server.connected = False
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names() == [] and server.names() == []
    server.connected = True  # the server joins: tried again
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names() == ["provision_info", "set_sync_host_key"]


async def test_host_key_catch_up_failure_is_retried_on_the_next_connect(hass, notes):
    from custom_components.friday import _pin_missing_sync_host_key
    entry, _, sat, server = _paired(hass, known=False)
    server.responses["sync_host_key"] = [HomeAssistantError("timeout"), {"host_key": HOST_KEY}]
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert "set_sync_host_key" not in sat.names()
    _pin_missing_sync_host_key(hass, entry, sat)
    await hass.async_block_till_done()
    assert sat.names().count("set_sync_host_key") == 1
