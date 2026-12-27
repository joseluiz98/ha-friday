"""The "System OTA" page: admin only, and the two websocket commands that proxy the server agent (spec 2026-12-23 §13.1).
The agent here is a fake aiohttp server; all data is invented."""
import itertools

import pytest
from aiohttp import web
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component

from custom_components.friday import page_titles, system_ota_panel
from custom_components.friday.const import DOMAIN

from .test_connection import FakeAgent, fast_backoff, hello_msg, wait_for  # noqa: F401
from .test_setup import setup

VIEW = {"targets": [], "sets": [], "history": [], "audit": {}, "notices": []}
ACTION = "friday/system_ota/action"
SHOW = "friday/system_ota/view"
_ids = itertools.count(1)


class SystemAgent(FakeAgent):
    def __init__(self):
        h = hello_msg()
        h["device"] = {"id": "srv1", "kind": "server", "name": "Server"}
        super().__init__(h)
        self.requests = []
        self.answer = lambda: web.json_response({"ok": True})

    async def start(self):
        app = web.Application()
        app.router.add_get("/v1/ws", self.handle)
        app.router.add_get("/v1/system/view", self.view)
        app.router.add_post("/v1/system/action", self.action)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port or 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def view(self, request):
        self.requests.append(("view", request.headers.get("Authorization")))
        return web.json_response(VIEW)

    async def action(self, request):
        self.requests.append(("action", await request.json()))
        return self.answer()


@pytest.fixture
async def house(hass):
    agent = SystemAgent()
    entry = await setup(hass, agent)
    conn = next(iter(entry.runtime_data.values()))
    await wait_for(lambda: conn.connected)
    yield agent
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()


async def _call(ws, msg_type, **fields):
    await ws.send_json({"id": next(_ids), "type": msg_type, **fields})
    return await ws.receive_json()


@pytest.mark.parametrize("language", ["en", "pt-BR"])
async def test_the_page_is_for_administrators(hass, language):
    hass.config.language = language
    assert await async_setup_component(hass, DOMAIN, {})
    panel = hass.data["frontend_panels"]["friday-system-ota"]
    version = (await async_get_integration(hass, DOMAIN)).version
    assert panel.require_admin is True
    assert panel.sidebar_title == "System OTA"
    assert panel.sidebar_icon == "mdi:package-up"
    assert panel.config["_panel_custom"]["name"] == "friday-system-ota"
    assert panel.config["_panel_custom"]["module_url"] == f"/friday_frontend/{version}/friday-system-ota.js"


def test_the_title_is_a_product_name():
    assert page_titles.TITLES["system_ota"] == {"en": "System OTA", "pt-BR": "System OTA"}


async def test_only_an_administrator_reaches_the_agent(hass, hass_ws_client, hass_read_only_access_token, house):
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    for name, extra in ((SHOW, {}), (ACTION, {"action": "promote", "set": "2027.01.06"})):
        msg = await _call(reader, name, **extra)
        assert msg["success"] is False and msg["error"]["code"] == "unauthorized"
    assert house.requests == []


async def test_the_view_comes_from_the_agent(hass, hass_ws_client, house):
    msg = await _call(await hass_ws_client(hass), SHOW)
    assert msg["success"] and msg["result"] == VIEW
    assert house.requests == [("view", "Bearer t")]


async def test_an_action_goes_as_it_is(hass, hass_ws_client, house):
    ws = await hass_ws_client(hass)
    msg = await _call(ws, ACTION, action="promote", set="2027.01.06")
    assert msg["success"] and msg["result"] == {"ok": True}
    await _call(ws, ACTION, action="go_back", set="2027.01.06.1", sat_id="sat-aaaaaa")
    assert house.requests == [
        ("action", {"action": "promote", "set": "2027.01.06"}),
        ("action", {"action": "go_back", "set": "2027.01.06.1", "sat_id": "sat-aaaaaa"})]


@pytest.mark.parametrize("bad", [
    {"action": "erase", "set": "2027.01.06"}, {"action": "promote"}, {"action": "promote", "set": "../../x"},
    {"action": "promote", "set": "2027.01.06\n"}, {"action": "go_back", "set": "2027.01.06", "sat_id": "a/b"}])
async def test_a_bad_action_stops_before_the_agent(hass, hass_ws_client, house, bad):
    msg = await _call(await hass_ws_client(hass), ACTION, **bad)
    assert msg["success"] is False and msg["error"]["code"] == "invalid_format"
    assert house.requests == []


async def test_a_refusal_of_the_agent_reaches_the_page(hass, hass_ws_client, house):
    house.answer = lambda: web.json_response({"ok": False, "error": "cannot_go_back"})
    msg = await _call(await hass_ws_client(hass), ACTION, action="go_back", set="2027.01.06", sat_id="sat-aaaaaa")
    assert msg["success"] and msg["result"] == {"ok": False, "error": "cannot_go_back"}


@pytest.mark.parametrize("answer", ["not json", "[]"])
async def test_an_answer_that_nobody_can_read_is_an_error(hass, hass_ws_client, house, answer):
    house.answer = lambda: web.Response(text=answer)
    msg = await _call(await hass_ws_client(hass), ACTION, action="stop", set="2027.01.06")
    assert msg["success"] is False and msg["error"]["code"] == "agent_error"


async def test_the_agent_away_is_not_connected(hass, hass_ws_client):
    assert await async_setup_component(hass, DOMAIN, {})
    ws = await hass_ws_client(hass)
    for name, extra in ((SHOW, {}), (ACTION, {"action": "stop", "set": "2027.01.06"})):
        msg = await _call(ws, name, **extra)
        assert msg["success"] is False and msg["error"]["code"] == "not_connected"


@pytest.mark.parametrize("body", ["not json", "[]", '{"error": "bad_request"}'])
async def test_a_bad_request_is_an_error_and_not_an_answer(hass, hass_ws_client, house, body):
    """A refusal comes with 200 and `ok: false`; a 400 means that the request itself was wrong."""
    house.answer = lambda: web.Response(text=body, status=400)
    msg = await _call(await hass_ws_client(hass), ACTION, action="stop", set="2027.01.06")
    assert msg["success"] is False and msg["error"]["code"] == "invalid_format"


async def test_the_server_as_a_target_passes_through(hass, hass_ws_client, house, monkeypatch):
    """A server with more parts than this integration knows: nothing here reads the view, and an action needs no part."""
    target = {"sat_id": "server", "name": "server", "room": None, "set": "2027.01.06", "state": "waiting",
              "reason": "heavy_idle", "parts": [{"part": "server", "set": "2027.01.06"}]}
    monkeypatch.setitem(VIEW, "targets", [target])
    ws = await hass_ws_client(hass)
    msg = await _call(ws, SHOW)
    assert msg["success"] and msg["result"]["targets"] == [target]
    msg = await _call(ws, ACTION, action="go_back", set="2027.01.06", sat_id="server")
    assert msg["success"]
    assert house.requests[-1] == ("action", {"action": "go_back", "set": "2027.01.06", "sat_id": "server"})
