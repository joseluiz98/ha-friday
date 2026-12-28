"""Links each satellite to its own Music Assistant player (spec 2026-11-29-satellite-music-link).

The voice reads `player` from the satellite catalog; without it the model invents player ids. Sendspin's client id is
the MAC of whichever interface it picks, and only the Music Assistant client inside Home Assistant knows it (the
`up…` id of the HA device is random), so the satellite reports its MACs and they are matched here. A working recorded
player is never replaced or touched, unless it is the player of another satellite of the house (the SD cards or the
boards changed places) and this one has its own. Nothing here is a provisioning step and no failure leaves this module.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging

from homeassistant.components import persistent_notification
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import slugify

from . import music_settings as ms, provisioning
from .const import DEVICE_KIND_SATELLITE, DOMAIN
from .entity import SETTINGS_AREA

_LOGGER = logging.getLogger(__name__)

MA_DOMAIN = "music_assistant"
SATELLITE_PLAYER_MODEL = "sendspin-cli"
ENTITY_PREFIX = "media_player.friday_"
PASS_EVERY = timedelta(minutes=10)
NEW_PLAYER_SETTLE_S = 10  # a new entity has no state yet, and Music Assistant is still linking its protocols
FIRST_PASS_S = 60  # after a restart Music Assistant may load after us, without creating any entity


def _read_catalog() -> dict:
    try:
        with open(provisioning.SATELLITES_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def _catalog_entry(hass: HomeAssistant, sat_id: str) -> dict | None:
    entry = (await hass.async_add_executor_job(_read_catalog)).get(sat_id)
    return entry if isinstance(entry, dict) else None


async def _record(hass: HomeAssistant, sat_id: str, entity_id: str) -> None:
    await hass.async_add_executor_job(
        provisioning.set_registry_player, provisioning.SATELLITES_JSON, sat_id, entity_id)


def _mac(value) -> str:
    return str(value).strip().lower().replace("-", ":")


def _mass(hass: HomeAssistant):
    """The Music Assistant client of the first loaded entry (not a public contract: None when its shape changed)."""
    entries = hass.config_entries.async_loaded_entries(MA_DOMAIN)
    try:
        return entries[0].runtime_data.mass if entries else None
    except AttributeError:
        return None


def _sendspin_macs(player) -> set[str]:
    """The MACs a player's Sendspin side goes by. Music Assistant 2.11 reports the output id as the word `native` and
    keeps the MAC in the device identifiers; older versions had the MAC as the output id. A player with no Sendspin
    output has none."""
    outputs = [o for o in player.output_protocols if o.protocol_domain == "sendspin"]
    if not outputs:
        return set()
    macs = {_mac(o.output_protocol_id) for o in outputs}
    identifiers = getattr(getattr(player, "device_info", None), "identifiers", None) or {}
    for key, value in identifiers.items():
        if getattr(key, "value", key) == "mac_address":
            macs.add(_mac(value))
    return macs


def _matching_player_ids(hass: HomeAssistant, macs: set[str]) -> list[str] | None:
    """Music Assistant players whose Sendspin side is one of `macs`; None without a usable Music Assistant."""
    mass = _mass(hass)
    if mass is None:
        return None
    try:  # a change in the client only stops the linking
        return sorted(player.player_id for player in mass.players if _sendspin_macs(player) & macs)
    except (AttributeError, TypeError) as err:
        _LOGGER.warning("Music Assistant players cannot be read (%s): satellite players are not linked", err)
        return None


def _player_macs(hass: HomeAssistant, entity_id: str) -> set[str]:
    """The Sendspin MACs behind a Music Assistant entity; empty for any other entity or without Music Assistant."""
    entity, mass = er.async_get(hass).async_get(entity_id), _mass(hass)
    if entity is None or entity.platform != MA_DOMAIN or mass is None:
        return set()
    try:
        return next((_sendspin_macs(p) for p in mass.players if p.player_id == entity.unique_id), set())
    except (AttributeError, TypeError):
        return set()


def _usable(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state != STATE_UNAVAILABLE


def _satellite_area(hass: HomeAssistant, entry, sat_id: str):
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if provisioning.satellite_id(device) == sat_id:
            area = ar.async_get(hass).async_get_area(device.area_id) if device.area_id else None
            return area if area is not None and area.name != SETTINGS_AREA else None
    return None


def _connection(entry, sat_id: str):
    for connection in entry.runtime_data.values():
        hello = connection.hello
        if (connection.connected and hello is not None and hello.device.get("kind") == DEVICE_KIND_SATELLITE
                and hello.device.get("id") == sat_id):
            return connection
    return None


async def _satellite_macs(entry, sat_id: str) -> set[str] | None:
    """The MACs the satellite reports; None when it does not answer, empty from an agent older than this."""
    connection = _connection(entry, sat_id)
    if connection is None:
        return None
    try:
        info = await connection.send("provision_info", timeout=15)
    except HomeAssistantError:
        return None
    return {_mac(m) for m in (info or {}).get("macs") or []}


async def _is_of_another_satellite(hass: HomeAssistant, entry, sat_id: str, entity_id: str) -> bool:
    """The recorded player runs on the board of another satellite that is connected now (28/12: SD cards changed
    between two boards and back). A player of no satellite is a person's choice."""
    others = [other for other in _satellite_ids(hass, entry) if other != sat_id]
    player = _player_macs(hass, entity_id) if others else set()
    if not player:
        return False
    own = await _satellite_macs(entry, sat_id)
    if not own or own & player:
        return False
    for other in others:
        if (await _satellite_macs(entry, other) or set()) & player:
            return True
    return False


def _free_entity_id(hass: HomeAssistant, wanted: str) -> str:
    registry, candidate, n = er.async_get(hass), wanted, 1
    while registry.async_get(candidate) is not None or hass.states.get(candidate) is not None:
        n += 1
        candidate = f"{wanted}_{n}"
    return candidate


def _adopt(hass: HomeAssistant, entity_id: str, area, *, rename: bool = True) -> str:
    """Name, place and expose a player that is being linked. Returns its (possibly new) entity id. `rename` False: the
    names stay (two satellites changed players: dashboards and the brain know each one by its name)."""
    registry, devices = er.async_get(hass), dr.async_get(hass)
    entity = registry.async_get(entity_id)
    device = devices.async_get(entity.device_id) if entity.device_id else None
    named_by_a_person = device is not None and bool(device.name_by_user)
    if rename and not entity_id.startswith(ENTITY_PREFIX) and not named_by_a_person:
        new_id = _free_entity_id(hass, f"{ENTITY_PREFIX}{slugify(area.name)}")
        registry.async_update_entity(entity_id, new_entity_id=new_id)
        entity_id = new_id
    if device is not None:
        changes = {"area_id": area.id}
        if rename and not named_by_a_person:
            changes["name_by_user"] = f"F.R.I.D.A.Y. {area.name}"
        devices.async_update_device(device.id, **changes)
    async_expose_entity(hass, "conversation", entity_id, True)
    return entity_id


def _notify(hass: HomeAssistant, sat_id: str, message: str) -> None:
    persistent_notification.async_create(
        hass, f"Satellite {sat_id}: {message}", title="F.R.I.D.A.Y. satellite music",
        notification_id=f"friday_music_{sat_id}")


async def _sync_locked(hass: HomeAssistant, entry, sat_id: str, *, person_changed: bool = False):
    """Follows or restores the settings of the satellite's recorded player (spec 2026-12-21 §3). The caller holds the
    satellite's lock. None when there is nothing safe to do: not running yet, no recorded player, a player that is not
    a satellite's (a catalog pointed by hand at the TV is never read nor written), unavailable, or no room."""
    if hass.state is not CoreState.running:
        return None
    catalog = await _catalog_entry(hass, sat_id)
    entity_id = (catalog or {}).get("player")
    if not entity_id or not _usable(hass, entity_id):
        return None
    entity = er.async_get(hass).async_get(entity_id)
    device = dr.async_get(hass).async_get(entity.device_id) if entity and entity.device_id else None
    if entity is None or entity.platform != MA_DOMAIN or device is None or device.model != SATELLITE_PLAYER_MODEL:
        return None
    area, mass = _satellite_area(hass, entry, sat_id), _mass(hass)
    if area is None or mass is None:
        return None
    known = set(await hass.async_add_executor_job(_read_catalog))
    return await ms.async_sync(hass, mass, sat_id, entity.unique_id, area.name, known, person_changed=person_changed)


async def _try_sync(hass: HomeAssistant, entry, sat_id: str, **kw):
    try:
        return await _sync_locked(hass, entry, sat_id, **kw)
    except Exception:  # noqa: BLE001 - the link never fails because of the settings
        _LOGGER.exception("Satellite %s: music settings not synced", sat_id)
        return None


async def async_sync_settings(hass: HomeAssistant, entry, sat_id: str, *, person_changed: bool = False):
    async with _lock(hass, sat_id):
        return await _try_sync(hass, entry, sat_id, person_changed=person_changed)


async def _name_player(hass: HomeAssistant, entity_id: str, area) -> None:
    """A player nobody named is named after the room in Music Assistant too (decided 21/12; names do not follow a
    later room change)."""
    entity, mass = er.async_get(hass).async_get(entity_id), _mass(hass)
    device = dr.async_get(hass).async_get(entity.device_id) if entity and entity.device_id else None
    if entity is not None and mass is not None and device is not None and device.model == SATELLITE_PLAYER_MODEL:
        await ms.async_name_if_unnamed(mass, entity.unique_id, f"F.R.I.D.A.Y. {area.name}")


def _link_notice(entity_id: str, result) -> str:
    text = f"music now plays on {entity_id}."
    if result.restored:
        text += f" Settings restored: {', '.join(result.restored)}."
    if result.pending:
        text += f" Still to restore: {', '.join(result.pending)} (tried again every 10 minutes)."
    if not result.has_volume_control and not result.pending:
        text += (" One step is manual: in Music Assistant, open this player's settings and set Volume control to the "
                 "satellite's volume number (or to the house mirror of it).")
    return text


def _lock(hass: HomeAssistant, sat_id: str) -> asyncio.Lock:
    return hass.data.setdefault(DOMAIN, {}).setdefault("music_locks", {}).setdefault(sat_id, asyncio.Lock())


async def async_link(hass: HomeAssistant, entry, sat_id: str) -> str:
    """Makes the catalog's `player` point to this satellite's player when it points to nothing that works, or to the
    player of another satellite."""
    async with _lock(hass, sat_id):
        catalog = await _catalog_entry(hass, sat_id)
        if catalog is None:
            return "no_registry"
        current = catalog.get("player")
        # while Home Assistant starts, a player that has not loaded yet looks exactly like one that is gone
        works = current and (hass.state is not CoreState.running or _usable(hass, current))
        swapped = works and hass.state is CoreState.running and await _is_of_another_satellite(hass, entry, sat_id, current)
        if works and not swapped:
            await _try_sync(hass, entry, sat_id)  # the copy follows the player a person keeps tuning
            area = _satellite_area(hass, entry, sat_id)
            if area is not None and (eid := current):
                try:  # the old fixed name is gone from the Pi: a player that only had that name needs one
                    await _name_player(hass, eid, area)
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Satellite %s: its music player was not named", sat_id)
            return "kept"
        if not hass.config_entries.async_loaded_entries(MA_DOMAIN):
            return "no_ma"
        area = _satellite_area(hass, entry, sat_id)
        if area is None:
            return "no_area"  # the names come from the room: the area change starts another try
        macs = await _satellite_macs(entry, sat_id)
        if macs is None:
            return "offline"
        if not macs:
            return "no_macs"  # an agent older than this
        player_ids = _matching_player_ids(hass, macs)
        if player_ids is None:
            return "no_ma"
        registry = er.async_get(hass)
        found = [eid for pid in player_ids
                 if (eid := registry.async_get_entity_id("media_player", MA_DOMAIN, pid)) and _usable(hass, eid)]
        if not found:
            told = hass.data[DOMAIN].setdefault("music_not_found", set())
            if not current and sat_id not in told:
                told.add(sat_id)
                _notify(hass, sat_id, "its Music Assistant player was not found yet (is the speaker plugged in and "
                                      "Music Assistant running?). It is linked as soon as it shows up.")
            return "not_found"
        catalogs = await hass.async_add_executor_job(_read_catalog)
        in_use = any(other != sat_id and isinstance(c, dict) and c.get("player") == found[0]
                     for other, c in catalogs.items())
        entity_id = _adopt(hass, found[0], area, rename=not (swapped or in_use))
        if swapped or in_use:
            await ms.async_forget(hass, sat_id)
        await _record(hass, sat_id, entity_id)
        _LOGGER.info("Satellite %s plays music on %s", sat_id, entity_id)
        result = await _try_sync(hass, entry, sat_id) or ms.SyncResult()
        try:
            await _name_player(hass, entity_id, area)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Satellite %s: its music player was not named", sat_id)
        if swapped:  # the player left behind was moved to this room: it goes back to the room of its satellite
            for other, c in catalogs.items():
                if other != sat_id and isinstance(c, dict) and c.get("player") == current:
                    await async_follow_area(hass, entry, other)
        _notify(hass, sat_id, _link_notice(entity_id, result))
        return "linked"


async def async_follow_area(hass: HomeAssistant, entry, sat_id: str) -> None:
    """The satellite changed area: its player goes along. Names and entity ids stay."""
    catalog = await _catalog_entry(hass, sat_id)
    entity = er.async_get(hass).async_get((catalog or {}).get("player") or "")
    if entity is None or entity.platform != MA_DOMAIN or not entity.device_id:
        return
    devices = dr.async_get(hass)
    player = devices.async_get(entity.device_id)
    area = _satellite_area(hass, entry, sat_id)
    # a catalog pointed by hand at the TV (or any other player) must not move that device around
    if area is not None and player is not None and player.model == SATELLITE_PLAYER_MODEL:
        devices.async_update_device(player.id, area_id=area.id)


async def async_player_renamed(hass: HomeAssistant, old: str, new: str) -> None:
    """The recorded player was renamed in Home Assistant: the catalog keeps the person's choice."""
    for sat_id, catalog in (await hass.async_add_executor_job(_read_catalog)).items():
        if isinstance(catalog, dict) and catalog.get("player") == old:
            await _record(hass, sat_id, new)


def _satellite_ids(hass: HomeAssistant, entry) -> list[str]:
    return [sat_id for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
            if (sat_id := provisioning.satellite_id(device))]


async def _safely(coro, what: str) -> None:
    try:
        await coro
    except Exception:  # noqa: BLE001 - music is optional: nothing here may reach the rest of the integration
        _LOGGER.exception("Satellite music link failed: %s", what)


async def async_link_all(hass: HomeAssistant, entry) -> None:
    for sat_id in _satellite_ids(hass, entry):
        await _safely(async_link(hass, entry, sat_id), sat_id)


@callback
def async_setup(hass: HomeAssistant, entry) -> None:
    """Tries again whenever something that was missing may have shown up: no deadline during onboarding."""
    def _task(coro, what: str) -> None:
        entry.async_create_background_task(hass, _safely(coro, what), f"friday music link {what}")

    subscription: dict = {"mass": None, "unsubscribe": None}

    def _unsubscribe() -> None:
        if subscription["unsubscribe"] is not None:
            try:
                subscription["unsubscribe"]()
            except Exception:  # noqa: BLE001 - the client may be gone already
                pass
        subscription.update(mass=None, unsubscribe=None)

    async def _settings_changed(player_id: str) -> None:
        """Music Assistant says a person changed a player's settings: the copy follows, and what was cleared is gone."""
        for sat_id, catalog in (await hass.async_add_executor_job(_read_catalog)).items():
            entity = er.async_get(hass).async_get((catalog or {}).get("player") or "") if isinstance(catalog, dict) else None
            if entity is not None and entity.platform == MA_DOMAIN and entity.unique_id == player_id:
                await async_sync_settings(hass, entry, sat_id, person_changed=True)

    @callback
    def _ensure_subscription() -> None:
        """Listens to the settings changes of the loaded Music Assistant; follows it when the integration reloads."""
        mass = _mass(hass)
        if mass is subscription["mass"]:
            return
        _unsubscribe()
        if mass is None:
            return
        try:
            from music_assistant_models.enums import EventType
            event = EventType.PLAYER_CONFIG_UPDATED
        except ImportError:
            event = "player_config_updated"

        @callback
        def _on_event(event_) -> None:
            if getattr(event_, "object_id", None):
                _task(_settings_changed(event_.object_id), "settings")

        try:
            subscription.update(mass=mass, unsubscribe=mass.subscribe(_on_event, (event,)))
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Music Assistant settings changes cannot be followed")

    @callback
    def _pass(_now=None) -> None:
        _ensure_subscription()
        _task(async_link_all(hass, entry), "pass")

    async def _connected(sat_id: str) -> None:
        await async_link(hass, entry, sat_id)
        for other in _satellite_ids(hass, entry):  # one of them may hold the player of the satellite that came back
            if other != sat_id:
                await _safely(async_link(hass, entry, other), other)

    def _on_connection(connection):
        @callback
        def _on_up(up: bool) -> None:
            hello = connection.hello
            if up and hello is not None and hello.device.get("kind") == DEVICE_KIND_SATELLITE:
                _ensure_subscription()
                _task(_connected(hello.device.get("id")), "connected")
        return _on_up

    for connection in entry.runtime_data.values():
        entry.async_on_unload(connection.add_availability_listener(_on_connection(connection)))

    @callback
    def _on_device(event) -> None:
        if event.data.get("action") != "update" or "area_id" not in (event.data.get("changes") or {}):
            return
        device = dr.async_get(hass).async_get(event.data.get("device_id"))
        sat_id = provisioning.satellite_id(device) if device else None
        if sat_id is None:
            return

        async def _moved() -> None:
            await async_follow_area(hass, entry, sat_id)
            await async_link(hass, entry, sat_id)

        _task(_moved(), "area")

    pending: list = []

    @callback
    def _on_entity(event) -> None:
        action, entity_id = event.data.get("action"), event.data.get("entity_id", "")
        if not entity_id.startswith("media_player."):
            return
        entity = er.async_get(hass).async_get(entity_id)
        if entity is None or entity.platform != MA_DOMAIN:
            return
        if action == "create":
            _cancel_pending()
            pending.append(async_call_later(hass, NEW_PLAYER_SETTLE_S, _pass))
        elif action == "update" and (old := event.data.get("old_entity_id")):
            _task(async_player_renamed(hass, old, entity_id), "renamed")

    @callback
    def _cancel_pending() -> None:
        while pending:
            pending.pop()()

    entry.async_on_unload(hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _on_device))
    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_entity))
    entry.async_on_unload(async_track_time_interval(hass, _pass, PASS_EVERY))
    entry.async_on_unload(_cancel_pending)
    entry.async_on_unload(_unsubscribe)
    _ensure_subscription()
    entry.async_on_unload(async_call_later(hass, FIRST_PASS_S, _pass))
