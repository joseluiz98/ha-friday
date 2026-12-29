"""The voices of one microphone, for the satellite it is plugged into now (spec 2026-12-29-since-boot-diagnostics §5).

Each satellite sends `mic_sets/<board>.tar` in its nightly upload (program/mic_sets.py makes it). `GET
/v1/training/mic_set?sat_id=…&board=…` (the satellite's OTA bearer) answers the newest one that any satellite made with
that board, or 404. The satellite checks every member before it uses the file.
"""
from __future__ import annotations

import asyncio
import os
from typing import Callable

from aiohttp import web

from .negatives import INCOMING, SAT_ID

BOARDS = ("xvf3800", "jabra")


def newest(board: str, incoming: str = INCOMING) -> str | None:
    found = []
    try:
        sats = [s for s in os.listdir(incoming) if SAT_ID.match(s)]
    except OSError:
        return None
    for sat in sats:
        p = os.path.join(incoming, sat, "mic_sets", board + ".tar")
        try:
            if os.path.isfile(p) and not os.path.islink(p):
                found.append((os.stat(p).st_mtime, p))
        except OSError:
            continue
    return max(found)[1] if found else None


def add_routes(app: web.Application, check: Callable[[str, str], bool], incoming: str = INCOMING) -> None:
    async def get(request: web.Request) -> web.StreamResponse:
        sat, h = request.query.get("sat_id", ""), request.headers.get("Authorization", "")
        if not (SAT_ID.match(sat) and check(sat, h[7:] if h.startswith("Bearer ") else "")):
            return web.Response(status=401)
        board = request.query.get("board", "")
        if board not in BOARDS:
            return web.Response(status=400)
        path = await asyncio.to_thread(newest, board, incoming)
        return web.FileResponse(path) if path else web.Response(status=404)

    app.router.add_get("/v1/training/mic_set", get)
