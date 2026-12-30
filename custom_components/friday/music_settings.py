"""Keeps the Music Assistant settings of each satellite's player, and puts them back when the player is made again
(spec 2026-12-21-satellite-music-identity §3).

Music Assistant is the truth while the satellite keeps the same player: the copy only follows it. When the satellite
is linked to a player with another Music Assistant id, the copy is written to the new player, one value at a time.
Nothing here knows about the Home Assistant registries; `music_link.py` decides when to call it and what to tell the
person. Any failure stays inside this module: a value that cannot be written now is tried again in the next pass.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

VALUE_KEYS = ("icon", "volume_control", "mute_control", "min_volume", "max_volume")
# Music Assistant sends the same event when it resolves a control again by itself (a restart, a reload): a control that
# looks unset then is never read as a person clearing it.
CONTROL_KEYS = ("volume_control", "mute_control")
ALL_KEYS = ("name",) + VALUE_KEYS  # `name` is a root field of the player config; the others are in `values`
STORE_KEY = "friday.music_settings"


@dataclass(frozen=True)
class SyncResult:
    restored: tuple[str, ...] = ()  # keys written to the player in this call
    pending: tuple[str, ...] = ()  # keys still to write
    has_volume_control: bool = False  # the player has a volume control chosen by a person (or restored)


def own_values(config: dict) -> dict:
    """What a person changed on a player: the name, and every value that differs from its default."""
    found = {}
    if config.get("name"):
        found["name"] = config["name"]
    for key in VALUE_KEYS:
        entry = (config.get("values") or {}).get(key)
        if isinstance(entry, dict) and entry.get("value") is not None and entry["value"] != entry.get("default_value"):
            found[key] = entry["value"]
    return found


def _store(hass: HomeAssistant) -> Store:
    domain = hass.data.setdefault(DOMAIN, {})
    if "music_settings_store" not in domain:
        domain["music_settings_store"] = Store(hass, 1, STORE_KEY)
    return domain["music_settings_store"]


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    return hass.data.setdefault(DOMAIN, {}).setdefault("music_settings_lock", asyncio.Lock())


def _take_old_copy(data: dict, sat_id: str, room: str, known_ids: set[str]) -> None:
    """A new Pi in the room of a satellite that is gone takes that satellite's copy (its volume entity follows)."""
    for old_id in sorted(data):
        record = data[old_id]
        if old_id == sat_id or old_id in known_ids or record.get("room") != room:
            continue
        old_slug, new_slug = old_id.replace("-", "_"), sat_id.replace("-", "_")
        for key in ("volume_control", "mute_control"):
            value = record["values"].get(key)
            if isinstance(value, str):
                record["values"][key] = value.replace(old_slug, new_slug)
        data[sat_id] = data.pop(old_id)
        return


async def async_forget(hass: HomeAssistant, sat_id: str) -> None:
    """Two satellites changed players: what the copy holds is about the other player. It starts again from the new one,
    so the volume control of one satellite is never written to the player of the other."""
    async with _lock(hass):
        store = _store(hass)
        data = await store.async_load() or {}
        if data.pop(sat_id, None) is not None:
            await store.async_save(data)


async def async_sync(hass: HomeAssistant, mass, sat_id: str, player_id: str, room: str, known_ids: set[str],
                     *, person_changed: bool = False) -> SyncResult:
    """Follows the player's settings, or restores them when the satellite now has another player.

    `known_ids` are the satellites in the catalog: the copy of one of them is never taken by another.
    `person_changed` = Music Assistant said a person changed the settings: then a value that is gone is gone."""
    async with _lock(hass):
        store = _store(hass)
        data = await store.async_load() or {}
        before = deepcopy(data)
        try:
            config = await mass.send_command("config/players/get", player_id=player_id)
        except Exception as err:  # noqa: BLE001 - Music Assistant away, starting or changed: nothing to do now
            _LOGGER.info("Music player %s settings cannot be read now (%s)", player_id, err)
            return SyncResult()
        mine = own_values(config)
        if sat_id not in data:
            _take_old_copy(data, sat_id, room, known_ids)
        record = data.get(sat_id)
        if record is None:
            data[sat_id] = {"player_id": player_id, "room": room, "values": mine, "pending": []}
            await store.async_save(data)
            return SyncResult(has_volume_control="volume_control" in mine)
        if record["player_id"] != player_id:
            record.update(player_id=player_id, room=room,
                          pending=[k for k in ALL_KEYS if k in record["values"]])
            await store.async_save(data)  # before any write to Music Assistant: a restart in the middle loses nothing
        record["room"] = room
        restored: list[str] = []
        for key in [k for k in ALL_KEYS if k in record["pending"]]:
            if key in mine:  # a person already set it on the new player: that wins
                record["values"][key] = mine[key]
                record["pending"].remove(key)
                continue
            try:
                saved = await mass.send_command("config/players/save", player_id=player_id,
                                                values={key: record["values"][key]})
            except Exception as err:  # noqa: BLE001 - tried again in the next pass
                _LOGGER.info("Music player %s: %s not restored yet (%s)", player_id, key, err)
                continue
            if own_values(saved).get(key) == record["values"][key]:
                restored.append(key)
                record["pending"].remove(key)
                mine[key] = record["values"][key]
            else:
                _LOGGER.info("Music player %s: %s was not kept, tried again in the next pass", player_id, key)
        for key in ALL_KEYS:
            if key in record["pending"]:
                continue  # the copy keeps it until it is written
            if key in mine:
                record["values"][key] = mine[key]
            elif person_changed and key not in restored and key not in CONTROL_KEYS:
                record["values"].pop(key, None)
        if data != before:
            await store.async_save(data)
        return SyncResult(restored=tuple(restored), pending=tuple(k for k in ALL_KEYS if k in record["pending"]),
                          has_volume_control="volume_control" in mine)


async def async_name_if_unnamed(mass, player_id: str, name: str) -> bool:
    """Names a player that nobody named. True when it did."""
    try:
        config = await mass.send_command("config/players/get", player_id=player_id)
        if config.get("name"):
            return False
        await mass.send_command("config/players/save", player_id=player_id, values={"name": name})
    except Exception as err:  # noqa: BLE001
        _LOGGER.info("Music player %s was not named (%s)", player_id, err)
        return False
    return True
