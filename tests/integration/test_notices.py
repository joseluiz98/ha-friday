"""Owner notices from the agents become a `friday_notice` bus event (TV-proof spec, Task 15)."""

import asyncio

from .test_connection import wait_for
from .test_setup import CAPS, STATE, FakeAgent, entities, hello, setup

NOTICE_CAPS = CAPS + [
    {"key": "notice", "platform": "event", "name": "Owner notice", "event_types": ["listen_beam_learned"]},
]


async def test_notice_event_fires_friday_notice(hass):
    fired = []
    hass.bus.async_listen("friday_notice", lambda ev: fired.append(dict(ev.data)))
    agent = FakeAgent(hello(NOTICE_CAPS, STATE))
    entry = await setup(hass, agent)
    await entities(hass, 4)
    await agent.sockets[0].send_json({
        "type": "event", "key": "notice", "event_type": "listen_beam_learned",
        "data": {"deg": 90.0, "message": "O Friday aprendeu de onde você fala (90 graus).", "count": 1}})
    await wait_for(lambda: fired)
    assert fired == [{
        "device_id": "dev1", "device_name": "Friday", "kind": "listen_beam_learned",
        "message": "O Friday aprendeu de onde você fala (90 graus).", "count": 1,
        "data": {"deg": 90.0}}]
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()


async def test_an_urgent_message_of_an_update_fires_friday_notice(hass):
    """The server agent sends it this way when the voice container cannot send it to Telegram."""
    fired = []
    hass.bus.async_listen("friday_notice", lambda ev: fired.append(dict(ev.data)))
    caps = CAPS + [{"key": "notice", "platform": "event", "name": "Owner notice", "event_types": ["update_urgent"]}]
    agent = FakeAgent(hello(caps, STATE))
    entry = await setup(hass, agent)
    await entities(hass, 4)
    text = "F.R.I.D.A.Y.: o servidor pode estar fora do ar."
    await agent.sockets[0].send_json({"type": "event", "key": "notice", "event_type": "update_urgent",
                                      "data": {"text": text, "message": text, "count": 1}})
    await wait_for(lambda: fired)
    assert (fired[0]["kind"], fired[0]["message"], fired[0]["count"]) == ("update_urgent", text, 1)
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()


async def test_other_events_fire_no_friday_notice(hass):
    fired = []
    hass.bus.async_listen("friday_notice", lambda ev: fired.append(ev))
    agent = FakeAgent(hello(NOTICE_CAPS, STATE))
    entry = await setup(hass, agent)
    await entities(hass, 4)
    await agent.sockets[0].send_json({
        "type": "event", "key": "other", "event_type": "listen_beam_learned", "data": {"message": "x"}})
    await asyncio.sleep(0.2)
    assert fired == []
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()


async def test_missing_count_defaults_to_one(hass):
    fired = []
    hass.bus.async_listen("friday_notice", lambda ev: fired.append(dict(ev.data)))
    agent = FakeAgent(hello(NOTICE_CAPS, STATE))
    entry = await setup(hass, agent)
    await entities(hass, 4)
    await agent.sockets[0].send_json({
        "type": "event", "key": "notice", "event_type": "listen_beam_learned",
        "data": {"message": "m"}})
    await wait_for(lambda: fired)
    assert fired[0]["count"] == 1 and fired[0]["data"] == {}
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()
