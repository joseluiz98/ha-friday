"""The "Rótulos de voz" panel: admin-only page and the websocket commands that proxy the server agent's label routes
(plan 2026-12-14, Task 16b). The agent here is a fake aiohttp server; no household audio."""
import base64
import itertools

import pytest
from aiohttp import web
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component

from custom_components.friday import labels_panel
from custom_components.friday.const import DOMAIN

from .test_connection import FakeAgent, fast_backoff, hello_msg, wait_for  # noqa: F401
from .test_setup import setup

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "
CLIPS = [{"id": "a" * 24, "kind": "activation", "sat": "sat-aaaaaa", "at": "2026-12-01T10:15:00-03:00",
          "seconds": 2.0, "labelled": False}]
ANSWERS = {"who": "owner", "for_her": "yes", "wake_said": "no", "whole": "cut_end"}


class LabelAgent(FakeAgent):
    def __init__(self):
        h = hello_msg()
        h["device"] = {"id": "srv1", "kind": "server", "name": "Server"}
        super().__init__(h)
        self.queries = []
        self.posted = []
        self.auth_seen = []
        self.audio_status = 200
        self.context_status = 200

    async def start(self):
        app = web.Application()
        app.router.add_get("/v1/ws", self.handle)
        app.router.add_get("/v1/labels/clips", self.clips)
        app.router.add_get("/v1/labels/clips/{id}/audio", self.audio)
        app.router.add_get("/v1/labels/clips/{id}/context", self.context)
        app.router.add_post("/v1/labels", self.label)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port or 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def clips(self, request):
        self.auth_seen.append(request.headers.get("Authorization"))
        self.queries.append(dict(request.query))
        return web.json_response(CLIPS)

    async def audio(self, request):
        self.auth_seen.append(request.headers.get("Authorization"))
        if self.audio_status != 200:
            return web.Response(status=self.audio_status)
        return web.Response(body=WAV, content_type="audio/wav")

    async def context(self, request):
        self.auth_seen.append(request.headers.get("Authorization"))
        self.queries.append({"context": request.match_info["id"], **request.query})
        if self.context_status != 200:
            return web.Response(status=self.context_status)
        return web.Response(body=WAV + b"ctx", content_type="audio/wav")

    async def label(self, request):
        self.auth_seen.append(request.headers.get("Authorization"))
        self.posted.append(await request.json())
        return web.json_response({"ok": True, "at": "2026-12-01T10:20:00-03:00"})


async def _ready(hass):
    agent = LabelAgent()
    entry = await setup(hass, agent)
    conn = next(iter(entry.runtime_data.values()))
    await wait_for(lambda: conn.connected)
    return agent, entry


async def _stop(hass, entry, agent):
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()


_ids = itertools.count(1)


async def _call(ws, msg_type, **fields):
    await ws.send_json({"id": next(_ids), "type": msg_type, **fields})
    return await ws.receive_json()


async def test_panel_registered_admin_only(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    panel = hass.data["frontend_panels"][labels_panel.PANEL_URL_PATH]
    assert panel.require_admin is True
    assert panel.sidebar_title == "Voice clip labels"
    assert panel.frontend_url_path == "friday-labels"
    assert panel.config["_panel_custom"]["name"] == "friday-labels"
    version = (await async_get_integration(hass, DOMAIN)).version
    assert panel.config["_panel_custom"]["module_url"] == f"/friday_frontend/{version}/friday-labels.js"


async def test_ws_list_requires_admin(hass, hass_ws_client, hass_read_only_access_token):
    agent, entry = await _ready(hass)
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    msg = await _call(reader, "friday/labels/list", kind="activation")
    assert msg["success"] is False and msg["error"]["code"] == "unauthorized"
    assert agent.queries == []  # a non-admin never reaches the agent
    for name, extra in (("friday/labels/audio", {"clip": "a" * 24}),
                        ("friday/labels/label", {"clip": "a" * 24, **ANSWERS})):
        msg = await _call(reader, name, **extra)
        assert msg["success"] is False and msg["error"]["code"] == "unauthorized"
    assert agent.posted == [] and agent.auth_seen == []
    admin = await hass_ws_client(hass)
    msg = await _call(admin, "friday/labels/list", kind="activation", limit=50)
    assert msg["success"] and msg["result"] == CLIPS
    assert agent.queries == [{"kind": "activation", "limit": "50"}]
    assert agent.auth_seen == ["Bearer t"]
    await _stop(hass, entry, agent)


async def test_ws_list_defaults_send_no_filter(hass, hass_ws_client):
    agent, entry = await _ready(hass)
    ws = await hass_ws_client(hass)
    assert (await _call(ws, "friday/labels/list"))["success"]
    assert agent.queries == [{}]
    msg = await _call(ws, "friday/labels/list", kind="everything")
    assert msg["success"] is False and msg["error"]["code"] == "invalid_format"
    await _stop(hass, entry, agent)


async def test_ws_list_sample_is_forwarded_and_bounded(hass, hass_ws_client):
    agent, entry = await _ready(hass)
    ws = await hass_ws_client(hass)
    msg = await _call(ws, "friday/labels/list", sample=10, kind="barred")
    assert msg["success"] and agent.queries == [{"kind": "barred", "sample": "10"}]
    for bad in (0, 51, "ten"):
        msg = await _call(ws, "friday/labels/list", sample=bad)
        assert msg["success"] is False and msg["error"]["code"] == "invalid_format"
    assert len(agent.queries) == 1
    await _stop(hass, entry, agent)


async def test_ws_audio_returns_the_wav_bytes(hass, hass_ws_client):
    agent, entry = await _ready(hass)
    ws = await hass_ws_client(hass)
    msg = await _call(ws, "friday/labels/audio", clip="a" * 24)
    assert msg["success"]
    assert base64.b64decode(msg["result"]["wav_base64"]) == WAV
    assert msg["result"]["content_type"] == "audio/wav"
    agent.audio_status = 404
    msg = await _call(ws, "friday/labels/audio", clip="a" * 24)
    assert msg["success"] is False and msg["error"]["code"] == "not_found"
    msg = await _call(ws, "friday/labels/audio", clip="../etc/passwd")  # an id is 24 hex digits, nothing else
    assert msg["success"] is False and msg["error"]["code"] == "invalid_format"
    await _stop(hass, entry, agent)


async def test_ws_context_is_admin_only_and_forwards_the_window(hass, hass_ws_client, hass_read_only_access_token):
    agent, entry = await _ready(hass)
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    msg = await _call(reader, "friday/labels/context", clip="a" * 24, seconds=15)
    assert msg["success"] is False and msg["error"]["code"] == "unauthorized" and agent.queries == []
    ws = await hass_ws_client(hass)
    msg = await _call(ws, "friday/labels/context", clip="a" * 24, seconds=15)
    assert msg["success"] and base64.b64decode(msg["result"]["wav_base64"]) == WAV + b"ctx"
    msg = await _call(ws, "friday/labels/context", clip="a" * 24)           # the whole context
    assert msg["success"]
    assert agent.queries == [{"context": "a" * 24, "seconds": "15"}, {"context": "a" * 24}]
    agent.context_status = 404
    msg = await _call(ws, "friday/labels/context", clip="a" * 24)
    assert msg["success"] is False and msg["error"]["code"] == "not_found"
    for bad in ({"clip": "../x"}, {"clip": "a" * 24, "seconds": 0}, {"clip": "a" * 24, "seconds": 31},
                {"clip": "contexto_20261201_101500.wav"}):
        msg = await _call(ws, "friday/labels/context", **bad)
        assert msg["success"] is False and msg["error"]["code"] == "invalid_format"
    await _stop(hass, entry, agent)


async def test_ws_label_forwards_answers(hass, hass_ws_client, hass_admin_user):
    agent, entry = await _ready(hass)
    ws = await hass_ws_client(hass)
    msg = await _call(ws, "friday/labels/label", clip="a" * 24, **ANSWERS)
    assert msg["success"] and msg["result"]["ok"] is True
    # `by` is the signed-in admin, set here and never taken from the page
    assert agent.posted == [{"clip": "a" * 24, **ANSWERS, "by": hass_admin_user.name}]
    assert agent.auth_seen == ["Bearer t"]
    bad = await _call(ws, "friday/labels/label", clip="a" * 24, **{**ANSWERS, "who": "the neighbour"})
    assert bad["success"] is False and bad["error"]["code"] == "invalid_format"
    assert len(agent.posted) == 1
    await _stop(hass, entry, agent)


async def test_ws_without_server_says_so(hass, hass_ws_client):
    assert await async_setup_component(hass, DOMAIN, {})
    ws = await hass_ws_client(hass)
    msg = await _call(ws, "friday/labels/list")
    assert msg["success"] is False and msg["error"]["code"] == "not_connected"


async def test_page_modules_load_by_version_and_plain(hass, hass_client):
    """A browser that kept an old module asks for the new one by version; the plain path still serves the cards."""
    assert await async_setup_component(hass, DOMAIN, {})
    version = (await async_get_integration(hass, DOMAIN)).version
    client = await hass_client()
    for path in (f"/friday_frontend/{version}/friday-labels.js", f"/friday_frontend/{version}/labels-format.js",
                 f"/friday_frontend/{version}/i18n.js", "/friday_frontend/labels-format.js",
                 "/friday_frontend/i18n.js", "/friday_frontend/friday-activations-card.js"):
        r = await client.get(path)
        assert r.status == 200, path
