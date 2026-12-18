"""The "Rótulos de voz" page: an admin-only panel to label short clips around voice events.

The page lists the clips the server agent keeps (activations, near misses, refused wake words, voice-gate audio,
guided sessions), plays them and stores four answers per clip. Everything goes through admin-only websocket commands
that proxy the server agent's label routes (`/v1/labels/...`, plan 2026-12-14 Task 16a); the agent's token never
leaves Home Assistant. The audio travels inside the websocket (base64 WAV), never behind a URL: the browser plays it
from a blob it builds itself, so there is no address anyone could open without the login.
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path

import aiohttp
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DEVICE_KIND_SERVER, DOMAIN

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "friday-labels"
PANEL_WEBCOMPONENT = "friday-labels"
PANEL_TITLE = "Rótulos de voz"
PANEL_ICON = "mdi:tag-text-outline"
STATIC_URL = "/friday_frontend"  # the same folder the dashboard cards are served from

KINDS = ("activation", "near_miss", "barred", "gate", "session")
WHO = ("owner", "resident2", "visitor", "tv", "nobody", "unknown")
YES_NO = ("yes", "no", "unknown")
WHOLE = ("whole", "cut_start", "cut_end", "tv_attached", "unknown")
MAX_LIMIT = 1000
MAX_SAMPLE = 50
MAX_CONTEXT_S = 30
MAX_AUDIO_BYTES = 12 * 1024 * 1024  # a websocket message carries the clip: refuse what a page should not hold
BY_MAX = 64


def server_connection(hass: HomeAssistant):
    """The connected connection of the server agent, or None."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        for conn in (getattr(entry, "runtime_data", None) or {}).values():
            if conn.connected and conn.hello is not None and conn.hello.device.get("kind") == DEVICE_KIND_SERVER:
                return conn
    return None


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_audio)
    websocket_api.async_register_command(hass, ws_context)
    websocket_api.async_register_command(hass, ws_label)


async def async_register_panel(hass: HomeAssistant, version: str) -> None:
    """The sidebar entry, admin only. Skipped when the frontend is not there (headless installs)."""
    from homeassistant.components import panel_custom

    if PANEL_URL_PATH in hass.data.get("frontend_panels", {}):
        return
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_WEBCOMPONENT,
        module_url=f"{STATIC_URL}/friday-labels.js?v={version}",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        require_admin=True,
    )


async def _agent(hass, connection, msg, call):
    """Run `call(conn)` against the server agent and answer the websocket message; None when it already answered."""
    conn = server_connection(hass)
    if conn is None:
        connection.send_error(msg["id"], "not_connected", "the server is not connected")
        return None
    try:
        status, body, ctype = await call(conn)
    except (aiohttp.ClientError, TimeoutError) as err:
        _LOGGER.warning("Label route unavailable: %s", type(err).__name__)
        connection.send_error(msg["id"], "agent_unreachable", "the server did not answer")
        return None
    if status == 200:
        return body, ctype
    if status in (400, 404):
        code = "not_found" if status == 404 else "invalid_format"
        connection.send_error(msg["id"], code, f"the server answered {status}")
    elif status in (401, 403):
        _LOGGER.warning("The server refused the label route (%s)", status)
        connection.send_error(msg["id"], "agent_refused", "the server refused the request")
    else:
        connection.send_error(msg["id"], "agent_error", f"the server answered {status}")
    return None


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "friday/labels/list",
    vol.Optional("kind"): vol.In(KINDS),
    vol.Optional("limit"): vol.All(int, vol.Range(min=1, max=MAX_LIMIT)),
    vol.Optional("sample"): vol.All(int, vol.Range(min=1, max=MAX_SAMPLE)),
})
@websocket_api.async_response
async def ws_list(hass, connection, msg) -> None:
    """The clips the server holds, newest first: [{id, kind, sat, at, seconds, labelled}]. With `sample` (1-50): that
    many clips with no label, drawn at random by the server (the "Escute e pontue" mode)."""
    params = {k: str(msg[k]) for k in ("kind", "limit", "sample") if k in msg}
    got = await _agent(hass, connection, msg, lambda c: c.agent_get("/v1/labels/clips", params or None))
    if got is None:
        return
    try:
        clips = json.loads(got[0])
    except ValueError:
        connection.send_error(msg["id"], "agent_error", "the server's list was not readable")
        return
    connection.send_result(msg["id"], clips)


def _send_audio(connection, msg, got) -> None:
    body, ctype = got
    if len(body) > MAX_AUDIO_BYTES:
        connection.send_error(msg["id"], "too_large", "the clip is too long to play here")
        return
    connection.send_result(msg["id"], {
        "content_type": ctype or "audio/wav", "wav_base64": base64.b64encode(body).decode("ascii")})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "friday/labels/audio",
    vol.Required("clip"): vol.Match(r"^[0-9a-f]{24}$"),
})
@websocket_api.async_response
async def ws_audio(hass, connection, msg) -> None:
    """One clip's WAV, as it is on the server (any rate or channel count; the browser plays it as it is)."""
    got = await _agent(hass, connection, msg, lambda c: c.agent_get(f"/v1/labels/clips/{msg['clip']}/audio"))
    if got is not None:
        _send_audio(connection, msg, got)


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "friday/labels/context",
    vol.Required("clip"): vol.Match(r"^[0-9a-f]{24}$"),
    vol.Optional("seconds"): vol.All(int, vol.Range(min=1, max=MAX_CONTEXT_S)),
})
@websocket_api.async_response
async def ws_context(hass, connection, msg) -> None:
    """The ~30 s of audio kept next to a clip (or only its last `seconds`). The page names the clip, never a file."""
    params = {"seconds": str(msg["seconds"])} if "seconds" in msg else None
    got = await _agent(hass, connection, msg,
                       lambda c: c.agent_get(f"/v1/labels/clips/{msg['clip']}/context", params))
    if got is not None:
        _send_audio(connection, msg, got)


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "friday/labels/label",
    vol.Required("clip"): vol.Match(r"^[0-9a-f]{24}$"),
    vol.Required("who"): vol.In(WHO),
    vol.Required("for_her"): vol.In(YES_NO),
    vol.Required("wake_said"): vol.In(YES_NO),
    vol.Required("whole"): vol.In(WHOLE),
})
@websocket_api.async_response
async def ws_label(hass, connection, msg) -> None:
    """Stores the four answers of a clip. `by` is the signed-in administrator, never taken from the page."""
    by = (connection.user.name or "").strip()[:BY_MAX] or "admin"
    body = {k: msg[k] for k in ("clip", "who", "for_her", "wake_said", "whole")} | {"by": by}
    got = await _agent(hass, connection, msg, lambda c: c.agent_post_json("/v1/labels", body))
    if got is None:
        return
    try:
        result = json.loads(got[0])
    except ValueError:
        result = {"ok": True}
    connection.send_result(msg["id"], result)
