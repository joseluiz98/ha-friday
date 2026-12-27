"""The "System OTA" page: an admin-only panel that shows and controls the automatic updates of the operating system
packages of the satellites (spec 2026-12-23 §13.1).

The server agent has the state and the rules. Two admin-only websocket commands proxy its routes, so its token never
leaves Home Assistant. What the agent answers to an action (`ok`, or why not) goes to the page as it is.
"""

from __future__ import annotations

import json

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .labels_panel import agent_answer

PANEL_URL_PATH = "friday-system-ota"
PANEL_WEBCOMPONENT = "friday-system-ota"
PANEL_ICON = "mdi:package-up"

ACTIONS = ("promote", "stop", "resume", "go_back")


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_view)
    websocket_api.async_register_command(hass, ws_action)


async def _forward(hass, connection, msg, call) -> None:
    """Runs `call` against the agent and sends its JSON object to the page."""
    got = await agent_answer(hass, connection, msg, call)
    if got is None:
        return
    try:
        result = json.loads(got[0])
    except ValueError:
        result = None
    if not isinstance(result, dict):
        connection.send_error(msg["id"], "agent_error", "the server's answer was not readable")
        return
    connection.send_result(msg["id"], result)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "friday/system_ota/view"})
@websocket_api.async_response
async def ws_view(hass, connection, msg) -> None:
    await _forward(hass, connection, msg, lambda c: c.agent_get("/v1/system/view"))


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "friday/system_ota/action",
    vol.Required("action"): vol.In(ACTIONS),
    vol.Required("set"): vol.Match(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?\Z"),
    vol.Optional("sat_id"): vol.Match(r"^[A-Za-z0-9_-]{1,64}\Z"),
})
@websocket_api.async_response
async def ws_action(hass, connection, msg) -> None:
    body = {k: msg[k] for k in ("action", "set", "sat_id") if k in msg}
    await _forward(hass, connection, msg, lambda c: c.agent_post_json("/v1/system/action", body))
