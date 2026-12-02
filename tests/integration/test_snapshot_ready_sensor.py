"""The Snapshot available binary sensor: on/off from the agent, `unavailable` without a value."""
from .test_connection import FakeAgent, fast_backoff, wait_for  # noqa: F401
from .test_switch_state import _hello, _push, _setup, _stop

SNAP = {"key": "snapshot_ready", "platform": "binary_sensor", "name": "Snapshot available",
        "category": "diagnostic", "icon": "mdi:backup-restore"}
ID = "binary_sensor.friday_srv1_snapshot_ready"
OK = {"snapshot_ready": True, "snapshot_ready_attributes": {"reason": "", "missing_privileges": []}}


async def test_snapshot_available_follows_the_agent(hass):
    agent = FakeAgent(_hello("server", "srv1", [SNAP], OK))
    entry = await _setup(hass, agent, "server")
    assert hass.states.get(ID).state == "on"
    await _push(hass, agent, {"snapshot_ready": False, "snapshot_ready_attributes":
                              {"reason": "snapshot_unsupported", "missing_privileges": []}})
    await wait_for(lambda: hass.states.get(ID).state == "off")
    assert hass.states.get(ID).attributes["reason"] == "snapshot_unsupported"
    await _push(hass, agent, {"snapshot_ready": None})
    await wait_for(lambda: hass.states.get(ID).state == "unavailable")
    await _stop(hass, entry, agent)


async def test_snapshot_available_without_a_value_is_unavailable(hass):
    agent = FakeAgent(_hello("server", "srv1", [SNAP]))
    entry = await _setup(hass, agent, "server")
    assert hass.states.get(ID).state == "unavailable"
    await _stop(hass, entry, agent)
