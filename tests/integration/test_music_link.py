"""Satellite <-> Music Assistant player link (spec 2026-11-29-satellite-music-link)."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import time
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.friday import music_link as ml
from custom_components.friday import provisioning as pv
from custom_components.friday.const import DOMAIN

from .test_music_settings import FakeMass
from .test_provisioning import SAT, Conn, good_server, make, notes, reg  # noqa: F401

CABLE, WIFI, OTHER = (":".join(["02", "00", "5e", "00", "00", last]) for last in ("01", "02", "99"))
MACS = {"macs": [CABLE, WIFI]}


class LiveConn(Conn):
    """The availability side of FridayConnection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.listeners = []

    def add_availability_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def up(self):
        for listener in list(self.listeners):
            listener(True)


def ma_player(player_id, mac, native=True, domain="sendspin"):
    """MA 2.11: the output id is the word `native` and the MAC sits in the device identifiers (native=False: before 2.11)."""
    return SimpleNamespace(
        player_id=player_id, provider="universal_player",
        output_protocols=[SimpleNamespace(output_protocol_id="native" if native else mac, protocol_domain=domain)],
        device_info=SimpleNamespace(identifiers={"mac_address": mac.upper()} if native else {}))


class HouseMass(FakeMass):
    """The settings client plus what the link reads: the players, and the event subscription."""

    def __init__(self, players):
        super().__init__()
        self.players = players
        self.calls = []
        self.subscriptions = []

    async def send_command(self, command, **kw):
        self.calls.append((command, kw))
        return await super().send_command(command, **kw)

    def subscribe(self, callback, event_filter=None, id_filter=None):
        entry = (callback, event_filter)
        self.subscriptions.append(entry)
        return lambda: self.subscriptions.remove(entry)


@pytest.fixture
async def house(hass, reg, notes):
    """A paired satellite in the Living Room, registered without a player, and a loaded Music Assistant."""
    assert await async_setup_component(hass, "homeassistant", {})
    data = json.loads(reg.read_text())
    data[SAT] = {"comodo": "Living Room", "senha": "x", "ip": "192.0.2.60"}
    reg.write_text(json.dumps(data))
    sat = LiveConn("satellite", {"provision_info": MACS})
    server = good_server()
    server.__class__ = LiveConn
    server.listeners = []
    entry, _, _ = make(hass, sat, server, provisioned=True)
    area = ar.async_get(hass).async_create("Living Room")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, SAT)})
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    players = []
    ma = MockConfigEntry(domain="music_assistant", title="Music Assistant")
    ma.add_to_hass(hass)
    mass = HouseMass(players)
    ma.runtime_data = SimpleNamespace(mass=mass)
    ma.mock_state(hass, ConfigEntryState.LOADED)

    @callback
    def _move_state(event):  # a real entity takes its state along when renamed
        old = event.data.get("old_entity_id")
        if old and (state := hass.states.get(old)) is not None:
            hass.states.async_remove(old)
            hass.states.async_set(event.data["entity_id"], state.state)

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _move_state)

    def add(player_id, mac, object_id, state="idle", name="Kitchen Pi", **shape):
        players.append(ma_player(player_id, mac, **shape))
        mass.configs.setdefault(player_id, {"name": None, "values": {}})
        dev = dr.async_get(hass).async_get_or_create(
            config_entry_id=ma.entry_id, identifiers={("music_assistant", player_id)}, name=name, model="sendspin-cli")
        ent = er.async_get(hass).async_get_or_create(
            "media_player", "music_assistant", player_id, config_entry=ma, device_id=dev.id,
            suggested_object_id=object_id)
        if state is not None:
            hass.states.async_set(ent.entity_id, state)
        return ent.entity_id, dev.id

    def recorded():
        return json.loads(reg.read_text())[SAT].get("player")

    def record(entity_id):
        d = json.loads(reg.read_text())
        d[SAT]["player"] = entity_id
        reg.write_text(json.dumps(d))

    yield SimpleNamespace(mass=mass, entry=entry, sat=sat, area=area, device=device, ma=ma, add=add, recorded=recorded,
                          record=record, reg=reg, notes=notes)
    ma.mock_state(hass, ConfigEntryState.NOT_LOADED)  # or teardown would import the real Music Assistant client


def exposed_on_purpose(hass, entity_id):
    """An explicit choice in the registry (a test Home Assistant exposes new entities by itself; the house does not)."""
    return er.async_get(hass).async_get(entity_id).options.get("conversation", {}).get("should_expose") is True


async def link(hass, house, sat_id=SAT):
    return await ml.async_link(hass, house.entry, sat_id)


async def test_new_satellite_gets_its_player_named_placed_and_exposed(hass, house):
    house.add("upother", OTHER, "office")
    old, ma_dev = house.add("upmine", CABLE, "escritorio_3")
    assert await link(hass, house) == "linked"
    new = "media_player.friday_living_room"
    assert house.recorded() == new
    assert er.async_get(hass).async_get(new).unique_id == "upmine"
    assert er.async_get(hass).async_get(old) is None
    dev = dr.async_get(hass).async_get(ma_dev)
    assert dev.area_id == house.area.id and dev.name_by_user == "F.R.I.D.A.Y. Living Room"
    assert exposed_on_purpose(hass, new)
    assert "Volume control" in house.notes.create.call_args.args[1]
    assert json.loads(house.reg.read_text())["sat-0a1b2c"]["player"] == "media_player.escritorio"


async def test_the_old_music_assistant_shape_still_links(hass, house):
    house.add("upmine", CABLE, "pi", native=False)
    assert await link(hass, house) == "linked"


async def test_a_player_of_another_provider_with_the_same_mac_is_ignored(hass, house):
    house.add("upair", CABLE, "pi", domain="airplay")
    assert await link(hass, house) == "not_found"


async def test_a_player_without_device_info_does_not_hide_the_others(hass, house):
    house.ma.runtime_data.mass.players.append(SimpleNamespace(
        player_id="upbare", provider="universal_player", device_info=None,
        output_protocols=[SimpleNamespace(output_protocol_id="native", protocol_domain="sendspin")]))
    house.add("upmine", CABLE, "pi")
    assert await link(hass, house) == "linked"


async def test_taken_entity_id_gets_a_suffix(hass, house):
    er.async_get(hass).async_get_or_create("media_player", "test", "x", suggested_object_id="friday_living_room")
    house.add("upmine", WIFI, "pi")
    assert await link(hass, house) == "linked"
    assert house.recorded() == "media_player.friday_living_room_2"


async def test_friday_entity_id_is_kept(hass, house):
    house.add("upmine", CABLE, "friday_kitchen")
    assert await link(hass, house) == "linked"
    assert house.recorded() == "media_player.friday_kitchen"


async def test_a_name_given_by_a_person_is_kept(hass, house):
    eid, ma_dev = house.add("upmine", CABLE, "jukebox")
    dr.async_get(hass).async_update_device(ma_dev, name_by_user="Jukebox")
    assert await link(hass, house) == "linked"
    assert house.recorded() == eid
    assert dr.async_get(hass).async_get(ma_dev).name_by_user == "Jukebox"


async def test_working_player_is_never_touched_nor_the_satellite_asked(hass, house):
    eid, _ = house.add("uptv", OTHER, "tv")
    house.add("upmine", CABLE, "pi")
    house.record(eid)
    assert await link(hass, house) == "kept"
    assert house.recorded() == eid and house.sat.calls == []
    assert not exposed_on_purpose(hass, eid) and not house.notes.create.called


@pytest.mark.parametrize("old_state", ["unavailable", None])
async def test_dangling_player_is_replaced_by_the_available_one(hass, house, old_state):
    old, _ = house.add("upold", CABLE, "friday_living_room", state=old_state)
    house.add("upnew", WIFI, "pi")
    house.record(old)
    assert await link(hass, house) == "linked"
    assert house.recorded() == "media_player.friday_living_room_2"


@pytest.mark.parametrize("candidate", [None, "unavailable"])
async def test_dangling_player_without_an_available_candidate_is_left(hass, house, candidate):
    house.record("media_player.gone")
    if candidate:
        house.add("upnew", WIFI, "pi", state=candidate)
    assert await link(hass, house) == "not_found"
    assert house.recorded() == "media_player.gone"
    assert not house.notes.create.called


async def test_offline_satellite_changes_nothing(hass, house):
    house.add("upmine", CABLE, "pi")
    house.sat.connected = False
    assert await link(hass, house) == "offline"
    house.sat.connected = True
    house.sat.responses["provision_info"] = HomeAssistantError("timeout")
    assert await link(hass, house) == "offline"
    assert house.recorded() is None


async def test_old_agent_no_area_unknown_satellite_and_no_music_assistant(hass, house):
    house.add("upmine", CABLE, "pi")
    house.sat.responses["provision_info"] = {}
    assert await link(hass, house) == "no_macs"
    dr.async_get(hass).async_update_device(house.device.id, area_id=None)
    assert await link(hass, house) == "no_area"
    assert await link(hass, house, "sat-ffffff") == "no_registry"
    assert "sat-ffffff" not in json.loads(house.reg.read_text())
    house.ma.mock_state(hass, ConfigEntryState.NOT_LOADED)
    assert await link(hass, house) == "no_ma"
    assert house.recorded() is None


async def test_changed_music_assistant_internals_fail_soft(hass, house):
    house.ma.runtime_data = SimpleNamespace()
    assert await link(hass, house) == "no_ma"


async def test_not_found_notifies_once(hass, house):
    assert await link(hass, house) == "not_found"
    assert await link(hass, house) == "not_found"
    assert house.notes.create.call_count == 1


async def test_concurrent_triggers_rename_once(hass, house):
    house.add("upmine", CABLE, "pi")

    async def slow_info(*_, **__):
        await asyncio.sleep(0)
        return MACS

    house.sat.send = slow_info
    results = await asyncio.gather(link(hass, house), link(hass, house))
    assert sorted(results) == ["kept", "linked"]
    assert house.recorded() == "media_player.friday_living_room"


async def test_player_follows_the_satellite_area_without_renaming(hass, house):
    eid, ma_dev = house.add("upmine", CABLE, "escritorio")
    house.record(eid)
    office = ar.async_get(hass).async_create("Office")
    dr.async_get(hass).async_update_device(house.device.id, area_id=office.id)
    await ml.async_follow_area(hass, house.entry, SAT)
    assert dr.async_get(hass).async_get(ma_dev).area_id == office.id
    assert house.recorded() == eid and dr.async_get(hass).async_get(ma_dev).name_by_user is None


async def test_follow_area_never_moves_a_player_that_is_not_a_satellite(hass, house):
    eid, ma_dev = house.add("uptv", OTHER, "tv")
    dr.async_get(hass).async_update_device(ma_dev, model="UAU7700")
    dr.async_get(hass).async_get_or_create(
        config_entry_id=house.ma.entry_id, identifiers={("music_assistant", "uptv")}, model="UAU7700")
    house.record(eid)
    await ml.async_follow_area(hass, house.entry, SAT)
    assert dr.async_get(hass).async_get(ma_dev).area_id is None


async def test_setup_follows_renames_new_players_and_area_changes(hass, house):
    ml.async_setup(hass, house.entry)
    _, ma_dev = house.add("upmine", CABLE, "pi")  # the entity-created event starts a delayed pass
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=ml.NEW_PLAYER_SETTLE_S + 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == "media_player.friday_living_room"

    er.async_get(hass).async_update_entity("media_player.friday_living_room", new_entity_id="media_player.sofa")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == "media_player.sofa"

    office = ar.async_get(hass).async_create("Office")
    dr.async_get(hass).async_update_device(house.device.id, area_id=office.id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert dr.async_get(hass).async_get(ma_dev).area_id == office.id
    await house.entry._async_process_on_unload(hass)


async def test_setup_runs_a_periodic_pass(hass, house):
    house.add("upmine", CABLE, "pi")
    ml.async_setup(hass, house.entry)
    async_fire_time_changed(hass, dt_util.utcnow() + ml.PASS_EVERY + timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == "media_player.friday_living_room"
    await house.entry._async_process_on_unload(hass)  # unload leaves no timer behind


def test_concurrent_catalog_writes_lose_nothing(tmp_path, monkeypatch):
    """The area change writes `comodo` and the link writes `player` from two executor threads."""
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({SAT: {}}))
    real_load = json.load

    def slow_load(f):
        data = real_load(f)
        time.sleep(0.02)
        return data

    monkeypatch.setattr(pv.json, "load", slow_load)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: pv.write_registry(str(path), SAT, {f"k{n}": n}), range(8)))
    assert json.loads(path.read_text())[SAT] == {f"k{n}": n for n in range(8)}


async def test_a_reconnecting_satellite_is_linked(hass, house):
    """Onboarding relies on this: the agent restarts after its update and comes back."""
    ml.async_setup(hass, house.entry)
    house.add("upmine", CABLE, "pi")  # its delayed pass never fires: the clock stands still
    house.sat.up()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == "media_player.friday_living_room"
    await house.entry._async_process_on_unload(hass)
    assert house.sat.listeners == []


async def test_setup_runs_a_first_pass_soon(hass, house):
    house.add("upmine", CABLE, "pi")
    ml.async_setup(hass, house.entry)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=ml.FIRST_PASS_S + 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == "media_player.friday_living_room"
    await house.entry._async_process_on_unload(hass)


async def test_a_satellite_removed_during_the_link_stays_removed(hass, house):
    house.add("upmine", CABLE, "pi")

    async def reset_meanwhile(*_, **__):
        pv.remove_from_registry(str(house.reg), SAT)
        return MACS

    house.sat.send = reset_meanwhile
    await link(hass, house)
    assert SAT not in json.loads(house.reg.read_text())


def test_player_is_never_written_for_an_unknown_satellite(tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text("{}")
    pv.set_registry_player(str(path), SAT, "media_player.x")
    pv.set_registry_player(str(tmp_path / "missing.json"), SAT, "media_player.x")
    assert json.loads(path.read_text()) == {} and not (tmp_path / "missing.json").exists()


async def test_a_recorded_player_is_kept_while_home_assistant_starts(hass, house):
    """Another integration's player (an Echo) reads unavailable until it loads: that is not a dangling player."""
    house.add("upmine", CABLE, "pi")
    house.record("media_player.loading_late")
    hass.states.async_set("media_player.loading_late", "unavailable")
    hass.set_state(CoreState.starting)
    assert await link(hass, house) == "kept"
    assert house.recorded() == "media_player.loading_late"
    hass.set_state(CoreState.running)
    assert await link(hass, house) == "linked"


async def test_a_replaced_player_gets_its_settings_back(hass, house, hass_storage):
    house.add("upold", CABLE, "pi")
    house.mass.add("upold", name="Sofa", icon="homepod-mini", volume_control="number.friday_sat_0a1b2c_volume")
    assert await link(hass, house) == "linked"
    hass.states.async_set("media_player.friday_living_room", "unavailable")  # the old player, renamed when it was linked
    house.add("upnew", WIFI, "pi2")
    assert await link(hass, house) == "linked"
    new_config = house.mass.config("upnew")
    assert new_config["name"] == "Sofa" and new_config["values"]["icon"]["value"] == "homepod-mini"
    assert new_config["values"]["volume_control"]["value"] == "number.friday_sat_0a1b2c_volume"


async def test_the_notice_lists_what_was_restored(hass, house):
    house.add("upold", CABLE, "pi")
    house.mass.add("upold", name="Sofa", volume_control="number.friday_sat_0a1b2c_volume")
    await link(hass, house)
    hass.states.async_set("media_player.friday_living_room", "unavailable")
    house.add("upnew", WIFI, "pi2")
    assert await link(hass, house) == "linked"
    text = house.notes.create.call_args.args[1]
    assert "Settings restored: name, volume_control" in text and "Volume control" not in text


async def test_the_manual_step_shows_only_without_a_volume_control(hass, house):
    house.add("upmine", CABLE, "pi")
    await link(hass, house)
    assert "set Volume control" in house.notes.create.call_args.args[1]
    house.mass.configs["upmine"]["values"]["volume_control"] = "number.x"
    house.notes.create.reset_mock()
    await link(hass, house)
    assert not house.notes.create.called  # a kept player is not announced again


async def test_a_new_satellite_is_named_after_the_room_in_music_assistant(hass, house):
    house.add("upmine", CABLE, "pi")
    assert await link(hass, house) == "linked"
    assert house.mass.configs["upmine"]["name"] == "F.R.I.D.A.Y. Living Room"
    house.add("upother", OTHER, "other")
    house.mass.configs["upother"]["name"] = "Jukebox"
    assert house.mass.configs["upother"]["name"] == "Jukebox"


async def test_a_kept_player_is_synced_in_the_pass(hass, house, hass_storage):
    eid, _ = house.add("upmine", CABLE, "friday_living_room")
    house.mass.add("upmine", icon="homepod-mini")
    house.record(eid)
    assert await link(hass, house) == "kept"
    assert hass_storage["friday.music_settings"]["data"][SAT]["values"] == {"icon": "homepod-mini"}


async def test_a_kept_player_nobody_named_is_named(hass, house):
    eid, _ = house.add("upmine", CABLE, "friday_living_room")
    house.record(eid)
    assert await link(hass, house) == "kept"
    assert house.mass.config("upmine")["name"] == "F.R.I.D.A.Y. Living Room"


async def test_a_player_pointed_by_hand_at_the_tv_is_never_read_nor_written(hass, house):
    eid, ma_dev = house.add("uptv", OTHER, "tv")
    dr.async_get(hass).async_update_device(ma_dev, model="UAU7700")
    house.record(eid)
    assert await link(hass, house) == "kept"
    assert house.mass.calls == []


async def test_a_settings_change_in_music_assistant_updates_the_copy(hass, house, hass_storage):
    house.add("upmine", CABLE, "pi")
    await link(hass, house)
    ml.async_setup(hass, house.entry)
    (callback_, event_filter), = house.mass.subscriptions
    assert event_filter and "player_config_updated" in [str(f) for f in event_filter]
    house.mass.configs["upmine"]["values"]["icon"] = "speaker-group"
    callback_(SimpleNamespace(object_id="upmine"))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass_storage["friday.music_settings"]["data"][SAT]["values"]["icon"] == "speaker-group"
    await house.entry._async_process_on_unload(hass)


async def test_the_subscription_follows_a_reloaded_music_assistant(hass, house):
    ml.async_setup(hass, house.entry)
    old = house.mass
    assert len(old.subscriptions) == 1
    new = HouseMass([])
    house.ma.runtime_data = SimpleNamespace(mass=new)
    async_fire_time_changed(hass, dt_util.utcnow() + ml.PASS_EVERY + timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert old.subscriptions == [] and len(new.subscriptions) == 1
    await house.entry._async_process_on_unload(hass)


async def test_unload_removes_the_subscription(hass, house):
    ml.async_setup(hass, house.entry)
    assert len(house.mass.subscriptions) == 1
    await house.entry._async_process_on_unload(hass)
    assert house.mass.subscriptions == []


async def test_a_settings_failure_does_not_stop_the_link(hass, house):
    house.add("upmine", CABLE, "pi")
    house.mass.down = True
    assert await link(hass, house) == "linked"
    assert house.recorded() == "media_player.friday_living_room"


OTHER_SAT = "sat-0a1b2c"


def second_satellite(hass, house, macs=(OTHER,)):
    """A second paired satellite in the Office, connected, with its own board."""
    conn = LiveConn("satellite", {"provision_info": {"macs": list(macs)}})
    conn.hello.device["id"] = OTHER_SAT
    house.entry.runtime_data["other"] = conn
    office = ar.async_get(hass).async_create("Office")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=house.entry.entry_id, config_subentry_id="s1", identifiers={(DOMAIN, OTHER_SAT)})
    dr.async_get(hass).async_update_device(device.id, area_id=office.id)
    return conn, office


def players_in_the_catalog(house):
    return {k: v.get("player") for k, v in json.loads(house.reg.read_text()).items() if k in (SAT, OTHER_SAT)}


async def test_a_satellite_leaves_the_player_of_another_one(hass, house):
    """28/12: the SD cards were changed between two boards and back, and music asked in one room played in the other."""
    second_satellite(hass, house)
    theirs, their_dev = house.add("upother", OTHER, "friday_office")
    mine, _ = house.add("upmine", CABLE, "friday_living_room")
    house.record(theirs)
    assert await link(hass, house) == "linked"
    assert house.recorded() == mine
    assert dr.async_get(hass).async_get(their_dev).area_id is None  # the other player is not touched
    assert await link(hass, house) == "kept"


async def test_the_player_of_another_satellite_is_kept_until_its_own_one_works(hass, house):
    second_satellite(hass, house)
    theirs, _ = house.add("upother", OTHER, "friday_office")
    house.add("upmine", CABLE, "friday_living_room", state="unavailable")
    house.record(theirs)
    assert await link(hass, house) == "not_found"
    assert house.recorded() == theirs and not house.notes.create.called


async def test_a_player_chosen_by_a_person_that_is_of_no_satellite_is_kept(hass, house):
    second_satellite(hass, house, macs=(OTHER.replace("99", "77"),))
    chosen, _ = house.add("upspeaker", OTHER, "kitchen_speaker")
    house.add("upmine", CABLE, "friday_living_room")
    house.record(chosen)
    assert await link(hass, house) == "kept"
    assert house.recorded() == chosen


async def test_nothing_changes_while_the_other_satellite_does_not_answer(hass, house):
    conn, _ = second_satellite(hass, house)
    theirs, _ = house.add("upother", OTHER, "friday_office")
    house.add("upmine", CABLE, "friday_living_room")
    house.record(theirs)
    conn.responses["provision_info"] = HomeAssistantError("timeout")
    assert await link(hass, house) == "kept"
    conn.connected = False
    assert await link(hass, house) == "kept"
    assert house.recorded() == theirs


async def test_boards_changed_and_changed_back_keep_the_names(hass, house):
    """The whole case of 28/12, both satellites: names and entity ids stay, the rooms follow the boards."""
    conn, office = second_satellite(hass, house)
    data = json.loads(house.reg.read_text())
    data[OTHER_SAT] = {"comodo": "Office", "senha": "y", "player": "media_player.escritorio"}
    house.reg.write_text(json.dumps(data))
    escritorio, office_dev = house.add("upother", OTHER, "escritorio")
    mine, room_dev = house.add("upmine", CABLE, "friday_living_room")
    house.record(mine)
    devices = dr.async_get(hass)

    house.sat.responses["provision_info"], conn.responses["provision_info"] = {"macs": [OTHER]}, {"macs": [CABLE]}
    for sat_id in (SAT, OTHER_SAT):
        assert await link(hass, house, sat_id) == "linked"
    assert players_in_the_catalog(house) == {SAT: escritorio, OTHER_SAT: mine}
    assert devices.async_get(office_dev).name_by_user is None
    assert devices.async_get(office_dev).area_id == house.area.id and devices.async_get(room_dev).area_id == office.id

    house.sat.responses["provision_info"], conn.responses["provision_info"] = MACS, {"macs": [OTHER]}
    for sat_id in (SAT, OTHER_SAT):
        assert await link(hass, house, sat_id) == "linked"
    assert players_in_the_catalog(house) == {SAT: mine, OTHER_SAT: escritorio}
    assert devices.async_get(office_dev).area_id == office.id and devices.async_get(room_dev).area_id == house.area.id


async def test_the_player_left_behind_goes_back_to_its_room(hass, house):
    """The state of 28/12: the wrong link had moved the office player to the living room, and the office kept it."""
    _, office = second_satellite(hass, house)
    theirs, their_dev = house.add("upother", OTHER, "friday_office")
    house.add("upmine", CABLE, "friday_living_room")
    data = json.loads(house.reg.read_text())
    data[SAT]["player"] = data[OTHER_SAT]["player"] = theirs
    house.reg.write_text(json.dumps(data))
    dr.async_get(hass).async_update_device(their_dev, area_id=house.area.id)
    assert await link(hass, house, OTHER_SAT) == "kept"
    assert await link(hass, house) == "linked"
    assert dr.async_get(hass).async_get(their_dev).area_id == office.id


async def test_the_settings_of_one_satellite_never_reach_the_player_of_the_other(hass, house):
    conn, _ = second_satellite(hass, house)
    theirs, _ = house.add("upother", OTHER, "friday_office")
    mine, _ = house.add("upmine", CABLE, "friday_living_room")
    house.mass.add("upmine", name="Sofa", volume_control="number.living_room")
    house.mass.add("upother", name="Desk")  # no volume control yet
    data = json.loads(house.reg.read_text())
    data[SAT]["player"], data[OTHER_SAT]["player"] = mine, theirs
    house.reg.write_text(json.dumps(data))
    for sat_id in (SAT, OTHER_SAT):
        assert await link(hass, house, sat_id) == "kept"
    house.sat.responses["provision_info"], conn.responses["provision_info"] = {"macs": [OTHER]}, {"macs": [CABLE]}
    for sat_id in (SAT, OTHER_SAT):
        assert await link(hass, house, sat_id) == "linked"
    house.sat.responses["provision_info"], conn.responses["provision_info"] = MACS, {"macs": [OTHER]}
    for sat_id in (SAT, OTHER_SAT):
        assert await link(hass, house, sat_id) == "linked"
    assert house.mass.configs["upmine"] == {"name": "Sofa", "values": {"volume_control": "number.living_room"}}
    assert house.mass.configs["upother"] == {"name": "Desk", "values": {}}


async def test_a_satellite_that_comes_back_frees_the_player_the_other_one_held(hass, house):
    conn, _ = second_satellite(hass, house)
    theirs, _ = house.add("upother", OTHER, "friday_office")
    mine, _ = house.add("upmine", CABLE, "friday_living_room")
    house.record(theirs)
    ml.async_setup(hass, house.entry)
    conn.up()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert house.recorded() == mine
    await house.entry._async_process_on_unload(hass)
