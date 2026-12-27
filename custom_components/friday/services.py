"""friday.set_wifi: route a Wi-Fi change to the satellite behind a Home Assistant device."""

from __future__ import annotations

import re

import voluptuous as vol

from homeassistant.components.logbook import async_log_entry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .const import DEVICE_KIND_SATELLITE, DEVICE_KIND_SERVER, DOMAIN, OPTIONS_GENERAL
from .general import SCOPE_ADVANCED, SCOPE_GENERAL, async_apply_general_all, log_settings_change
from .settings import (
    GENERAL_KEYS, SettingError, check_wakewords, validate_advanced, validate_general,
)
from .wifi import async_set_wifi

SERVICE_SET_WIFI = "set_wifi"
SCHEMA = vol.Schema({
    vol.Required("device_id"): cv.string,
    vol.Required("ssid"): vol.All(cv.string, vol.Length(min=1, max=32)),
    vol.Required("password"): vol.All(cv.string, vol.Length(min=8, max=63)),
})


def find_satellite(hass: HomeAssistant, device_id: str):
    """The satellite connection that owns the HA device, or a ServiceValidationError."""
    device = dr.async_get(hass).async_get(device_id)
    friday_id = next((i[1] for i in device.identifiers if i[0] == DOMAIN), None) if device else None
    if friday_id is None:
        raise ServiceValidationError("Not a F.R.I.D.A.Y. device.")
    for entry in hass.config_entries.async_entries(DOMAIN):
        for connection in getattr(entry, "runtime_data", {}).values():
            hello = connection.hello
            if hello is not None and hello.device.get("id") == friday_id:
                if hello.device.get("kind") != DEVICE_KIND_SATELLITE:
                    raise ServiceValidationError("Only satellites have this setting.")
                return connection
    raise ServiceValidationError("The satellite is not connected.")


find_connection = find_satellite


async def _set_wifi(call: ServiceCall) -> None:
    connection = find_connection(call.hass, call.data["device_id"])
    await async_set_wifi(connection, call.data["ssid"], call.data["password"])


SERVICE_SET_SETTING = "set_setting"
SET_SETTING_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("key"): cv.string,
    vol.Required("value"): vol.Any(bool, int, float, str),
})


def _refuse(key: str, err: SettingError) -> ServiceValidationError:
    return ServiceValidationError(f"{key}: {err.code}")


async def _set_setting(call: ServiceCall) -> None:
    """Change a setting that lives in a form (general or per satellite), validated like the form."""
    hass = call.hass
    key, value, device_id = call.data["key"], call.data["value"], call.data.get("device_id")
    if key in GENERAL_KEYS:
        if device_id:
            raise ServiceValidationError("General settings apply to every satellite; leave the device empty.")
        try:
            value = validate_general(key, value)
        except SettingError as err:
            raise _refuse(key, err) from err
        entries = hass.config_entries.async_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("F.R.I.D.A.Y. is not set up.")
        entry = entries[0]
        general = dict(entry.options.get(OPTIONS_GENERAL) or {})
        old = general.get(key, "unset")
        general[key] = value
        hass.config_entries.async_update_entry(entry, options={**entry.options, OPTIONS_GENERAL: general})
        if old != value:
            log_settings_change(hass, None, SCOPE_GENERAL, {key: (old, value)})
        await async_apply_general_all(hass, entry)
        return
    if not device_id:
        raise ServiceValidationError(f"{key}: choose the satellite device.")
    connection = find_satellite(hass, device_id)
    if not connection.connected:
        raise ServiceValidationError("The satellite is not connected.")
    caps = connection.hello.capabilities
    try:
        value = validate_advanced(caps, key, value)
    except SettingError as err:
        raise _refuse(key, err) from err
    state = connection.state
    if key.startswith("wakeword_") and key.endswith("_mode"):
        modes = {d.key: state.get(d.key) for d in caps if d.key.startswith("wakeword_") and d.key.endswith("_mode")}
        modes[key] = value
        try:
            check_wakewords(modes)
        except SettingError as err:
            raise _refuse(key, err) from err
    try:
        await connection.send("set", key=key, value=value)
    except HomeAssistantError as err:
        raise ServiceValidationError(f"The satellite refused the change ({err}).") from err
    log_settings_change(hass, connection, SCOPE_ADVANCED, {key: (state.get(key), value)})


SERVICE_RETRY = "retry_provisioning"
RETRY_SCHEMA = vol.Schema({vol.Required("device_id"): cv.string})


async def _retry_provisioning(call: ServiceCall) -> None:
    """Redo the provisioning steps that failed for the satellite behind the device."""
    from . import orchestrator_for

    hass = call.hass
    connection = find_connection(hass, call.data["device_id"])
    sat_id = connection.hello.device["id"]
    for entry in hass.config_entries.async_entries(DOMAIN):
        for subentry_id, sub in entry.subentries.items():
            if sub.unique_id == sat_id and "provisioned" in sub.data:  # the legacy satellite has no such key
                hass.async_create_background_task(
                    orchestrator_for(hass, subentry_id, sat_id).run(retry=True), f"friday retry {sat_id}")
                return
    raise ServiceValidationError("This satellite is not managed by the provisioning flow.")


SERVICE_BUILD_IMAGE = "build_image"
BUILD_IMAGE_SCHEMA = vol.Schema({vol.Optional("version"): cv.string})
VERSION = re.compile(r"^[vV]?(\d+\.\d+\.\d+)$")
IMAGE_ERRORS = {
    "no_stable_release": "There is no stable release to build.",
    "package_missing": "The server has no OTA package for this version (unknown release, or not downloaded yet).",
    "server_busy": "The server is installing an update; try again when it finishes.",
    "busy": "An image build is already running.",
    "tag": "Invalid version.",
    "unavailable": "The server cannot build images.",
}


def normalize_version(raw: str | None) -> str | None:
    """'0.3.8' or 'v0.3.8' -> 'v0.3.8'; empty -> None (the stable release); anything else is refused."""
    text = (raw or "").strip()
    if not text:
        return None
    m = VERSION.match(text)
    if m is None:
        raise ServiceValidationError(f"Invalid version '{text}': use 0.3.8 or v0.3.8.")
    return "v" + m.group(1)


def find_server(hass: HomeAssistant):
    """The connected server agent, or a ServiceValidationError."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        for connection in getattr(entry, "runtime_data", {}).values():
            hello = connection.hello
            if hello is not None and hello.device.get("kind") == DEVICE_KIND_SERVER:
                if not connection.connected:
                    break
                return connection
    raise ServiceValidationError("The F.R.I.D.A.Y. server is not connected.")


async def _build_image(call: ServiceCall) -> None:
    """Build the satellite provisioning image: the stable release by default, or the version given."""
    tag = normalize_version(call.data.get("version"))
    connection = find_server(call.hass)
    try:
        if tag is None:  # exactly what the button always did (the agent also refreshes the image sensor)
            await connection.send("press", key="image_build")
        else:
            await connection.send("image_build", tag=tag)
    except HomeAssistantError as err:
        code = str(err)
        raise ServiceValidationError(IMAGE_ERRORS.get(code, f"The server refused the build ({code}).")) from err


SERVICE_SET_ALPHA_PROMOTION = "set_alpha_promotion"
SET_ALPHA_PROMOTION_SCHEMA = vol.Schema({vol.Optional("tag"): cv.string, vol.Required("allowed"): cv.boolean})
PROMOTION_ERRORS = {
    "no_alpha": "There is no alpha in soak.",
    "unknown_tag": "Unknown alpha.",
    "failed": "This alpha failed its soak on its own (rollback or exhausted retries); it cannot be allowed.",
    "promoted": "This release is already stable.",
    "superseded": "A newer release replaced this alpha; it will not be promoted.",
    "value": "Invalid value.",
}


async def _set_alpha_promotion(call: ServiceCall) -> None:
    """Block or allow the promotion of an alpha to stable (the tracked alpha unless a tag is given)."""
    tag = normalize_version(call.data.get("tag"))
    connection = find_server(call.hass)
    fields = {"allowed": call.data["allowed"], **({"tag": tag} if tag else {})}
    try:
        await connection.send("alpha_promotion", **fields)
    except HomeAssistantError as err:
        code = str(err)
        raise ServiceValidationError(PROMOTION_ERRORS.get(code, f"The server refused the change ({code}).")) from err


SERVICE_ANNOUNCE = "announce"
MESSAGE_MAX = 500
ANNOUNCE_SCHEMA = vol.Schema({
    vol.Required("message"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=MESSAGE_MAX)),
    vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
})


def _device_name(hass: HomeAssistant, satellite_id: str) -> str:
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, satellite_id)})
    return (device.name_by_user or device.name) if device and (device.name_by_user or device.name) else satellite_id


def _satellite_subentries(hass: HomeAssistant) -> set[tuple[str, str]]:
    return {(entry.entry_id, sub_id) for entry in hass.config_entries.async_entries(DOMAIN)
            for sub_id, sub in entry.subentries.items() if sub.subentry_type == DEVICE_KIND_SATELLITE}


def _friday_id(device) -> str | None:
    return next((i[1] for i in device.identifiers if i[0] == DOMAIN), None) if device else None


def _is_satellite(device, satellite_subs: set[tuple[str, str]]) -> bool:
    """The kind lives in the registry: the device belongs to a `satellite` subentry (no live hello needed)."""
    return any((entry_id, sub_id) in satellite_subs
               for entry_id, sub_ids in device.config_entries_subentries.items() for sub_id in sub_ids)


def announce_targets(hass: HomeAssistant, device_ids: list[str]) -> list[str]:
    """F.R.I.D.A.Y. satellite ids from HA's device registry: the devices given, or every satellite device."""
    registry = dr.async_get(hass)
    satellite_subs = _satellite_subentries(hass)
    if device_ids:
        ids = []
        for dev in device_ids:
            device = registry.async_get(dev)
            friday_id = _friday_id(device)
            if friday_id is None:
                raise ServiceValidationError("Not a F.R.I.D.A.Y. device.")
            if not _is_satellite(device, satellite_subs):
                raise ServiceValidationError("Only satellites can announce.")
            ids.append(friday_id)
        return list(dict.fromkeys(ids))
    ids = sorted({_friday_id(device) for entry in hass.config_entries.async_entries(DOMAIN)
                  for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
                  if _friday_id(device) is not None and _is_satellite(device, satellite_subs)})
    if not ids:
        raise ServiceValidationError("There is no satellite to announce to.")
    return ids


async def _announce(call: ServiceCall) -> dict:
    """Speak the message on the chosen satellites (all by default); the answer is the bot's, per satellite."""
    hass = call.hass
    connection = find_server(hass)
    ids = announce_targets(hass, call.data.get("device_id") or [])
    try:
        data = await connection.send("announce", timeout=30, text=call.data["message"], satellites=ids)
    except HomeAssistantError as err:
        async_log_entry(hass, "F.R.I.D.A.Y.", f"Announcement failed: {err}", DOMAIN)
        raise ServiceValidationError(f"The announcement failed ({err}).") from err
    if data.get("ok") is False:  # defensive: the agent core turns ok:false into an exception already
        code = data.get("error", "error")
        async_log_entry(hass, "F.R.I.D.A.Y.", f"Announcement failed: {code}", DOMAIN)
        raise ServiceValidationError(f"The announcement failed ({code}).")
    answers = data.get("satelites") or {}
    # the agent and the gateway keep their key; the answer of the action is public, so it is in English
    data = {**{k: v for k, v in data.items() if k != "satelites"}, "satellites": answers}
    names = ", ".join(_device_name(hass, sid) for sid in ids)
    detail = ", ".join(f"{_device_name(hass, sid)} {answer}" for sid, answer in answers.items())
    async_log_entry(hass, "F.R.I.D.A.Y.", f"Announcement sent to {names}" + (f": {detail}" if detail else ""), DOMAIN)
    return data


def async_register_services(hass: HomeAssistant) -> None:
    if not hass.services.has_service(DOMAIN, SERVICE_SET_WIFI):
        hass.services.async_register(DOMAIN, SERVICE_SET_WIFI, _set_wifi, schema=SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_SET_SETTING):
        hass.services.async_register(DOMAIN, SERVICE_SET_SETTING, _set_setting, schema=SET_SETTING_SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_RETRY):
        hass.services.async_register(DOMAIN, SERVICE_RETRY, _retry_provisioning, schema=RETRY_SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_BUILD_IMAGE):
        hass.services.async_register(DOMAIN, SERVICE_BUILD_IMAGE, _build_image, schema=BUILD_IMAGE_SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_SET_ALPHA_PROMOTION):
        hass.services.async_register(DOMAIN, SERVICE_SET_ALPHA_PROMOTION, _set_alpha_promotion,
                                     schema=SET_ALPHA_PROMOTION_SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_ANNOUNCE):
        hass.services.async_register(
            DOMAIN, SERVICE_ANNOUNCE, _announce, schema=ANNOUNCE_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
