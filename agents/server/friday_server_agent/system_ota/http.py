"""Routes of the System OTA (docs/protocol.md, "System OTA"): the satellites with their OTA token, on the OTA's HTTPS
port, and the page of Home Assistant with the agent token. A route answers 503 without a System OTA or when it is busy:
the caller asks again later.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
from typing import Callable

from aiohttp import web

from friday_agent_core.system_ota import PARTS

from ..ota.http import SAT_ID, _bearer
from . import packages as pk
from . import service as sv

LOG = logging.getLogger("friday_server_agent.system_ota")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _error(status: int, error: str) -> web.Response:
    return web.json_response({"ok": False, "error": error}, status=status)


async def _json(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return None
    return body if isinstance(body, dict) else None


def add_routes(app: web.Application, service: sv.Service, sat_token_ok: Callable[[str, str], bool],
               agent_token: Callable[[], str]) -> None:
    def sat_ok(request: web.Request, sat_id) -> bool:
        return isinstance(sat_id, str) and bool(SAT_ID.match(sat_id)) and sat_token_ok(sat_id, _bearer(request))

    def page_ok(request: web.Request) -> bool:
        want, got = agent_token() or "", _bearer(request)
        return bool(want) and hmac.compare_digest(got.encode(), want.encode())

    async def ask(fn, *args, timeout=None) -> web.Response:
        try:
            out = await service.call(fn, *args, timeout=timeout)
        except asyncio.TimeoutError:
            return _error(503, "busy")
        except ValueError as err:
            return _error(400, str(err))
        except Exception as err:  # noqa: BLE001 - a fault here never reaches the rest of the agent
            LOG.warning("System OTA request failed: %s", type(err).__name__)
            return _error(500, "internal")
        return web.json_response(out)

    async def from_satellite(request: web.Request, method: str) -> web.Response:
        if not _bearer(request):
            return web.Response(status=401)
        body = await _json(request)
        if body is None:
            return _error(400, "json")
        if not sat_ok(request, body.get("sat_id")):
            return web.Response(status=401)
        if service.system is None:
            return _error(503, "unavailable")
        return await ask(getattr(service.system, method), body, timeout=sv.ANSWER_S)

    async def status(request: web.Request) -> web.Response:
        return await from_satellite(request, "status")

    async def report(request: web.Request) -> web.Response:
        return await from_satellite(request, "report")

    async def packages(request: web.Request) -> web.Response:
        sat_id = request.query.get("sat_id")
        if not sat_ok(request, sat_id):
            return web.Response(status=401)
        if service.system is None:
            return _error(503, "unavailable")
        if (request.content_length or 0) > pk.PACKED_MAX:
            return _error(413, "too_big")
        raw = bytearray()
        async for chunk in request.content.iter_chunked(65536):
            raw += chunk
            if len(raw) > pk.PACKED_MAX:     # a chunked body says no length
                return _error(413, "too_big")

        part = request.query.get("part", PARTS[0])

        def put() -> dict:
            service.system.put_packages(sat_id, bytes(raw), part)
            return {"ok": True}
        return await ask(put, timeout=sv.ANSWER_S)

    async def package_file(request: web.Request) -> web.StreamResponse:
        sat_id, sha = request.query.get("sat_id"), request.match_info["sha256"]
        if not sat_ok(request, sat_id):
            return web.Response(status=401)
        if service.system is None:
            return _error(503, "unavailable")
        path = None
        if _SHA256.fullmatch(sha):
            try:
                path = await service.call(service.system.package_file, sat_id, sha, timeout=sv.ANSWER_S)
            except asyncio.TimeoutError:
                return _error(503, "busy")
        return web.FileResponse(path) if path else web.Response(status=404)

    async def view(request: web.Request) -> web.Response:
        if not page_ok(request):
            return web.Response(status=401)
        if service.system is None:
            return _error(503, "unavailable")
        return await ask(service.system.view)

    async def action(request: web.Request) -> web.Response:
        if not page_ok(request):
            return web.Response(status=401)
        if service.system is None:
            return _error(503, "unavailable")
        body = await _json(request) or {}
        name, number, sat_id, part = body.get("action"), body.get("set"), body.get("sat_id"), body.get("part")
        if not isinstance(name, str) or not all(v is None or isinstance(v, str) for v in (number, sat_id, part)):
            return _error(400, "bad_request")
        try:
            out = await service.call(service.system.action, name, number, sat_id, part)
        except Exception as err:  # noqa: BLE001
            LOG.warning("System OTA action failed: %s", type(err).__name__)
            return _error(500, "internal")
        service.publish_soon()
        # a refusal is an answer (200): the page loses the reason of a 4xx, which is only for a request it cannot make
        return web.json_response(out, status=400 if out.get("error") == "unknown_action" else 200)

    app.router.add_get("/v1/system/view", view)
    app.router.add_post("/v1/system/action", action)
    app.router.add_post("/v1/system/status", status)
    app.router.add_put("/v1/system/packages", packages)
    app.router.add_get("/v1/system/file/{sha256}", package_file)
    app.router.add_post("/v1/system/report", report)
