"""Tells the room (and the ring) when the F.R.I.D.A.Y. server cannot be reached (spec 2026-11-05, phrase `no_server`).

Every CHECK_S the agent opens a TCP connection to the host:port of `endereco_friday`. After FAILS_NEEDED failures in
a row it speaks once and holds the ring in the server-down state (`server_down` on), re-sent on every failed check so
the light survives a program restart. Each reachable check sends `server_down` off, which clears a stale light.
"""

from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import urlparse

LOG = logging.getLogger("friday_satellite_agent")

CHECK_S = 60
FAILS_NEEDED = 3
CONNECT_TIMEOUT_S = 5


HOUSE = "/etc/friday-satelite/house.json"  # the VM address the image writes at build time


def _address(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("endereco_friday")
    except (OSError, ValueError, AttributeError):
        return None


def server_target(config_path: str, house_path: str = HOUSE) -> tuple[str, int] | None:
    """(host, port) of `endereco_friday`, or None when the key is missing or unusable. config.json wins; a missing or
    null value there (firstboot writes null, 17/11) falls back to house.json, like the program's own loader."""
    url = _address(config_path) or _address(house_path)
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme in ("https", "wss") else 80)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return (host, port) if host else None


async def tcp_reachable(host: str, port: int, timeout: float = CONNECT_TIMEOUT_S) -> bool:
    try:
        _r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    w.close()
    return True


class ServerWatch:
    def __init__(self, config_path: str, program, probe=tcp_reachable, sleep=asyncio.sleep) -> None:
        self._config_path, self._program, self._probe, self._sleep = config_path, program, probe, sleep
        self.fails = 0
        self.told = False
        self.refusal_logged = False
        self.error_logged = False

    async def _send_down(self, on: bool) -> None:
        try:
            reply = await self._program.command({"acao": "server_down", "on": on})
        except Exception as err:  # noqa: BLE001
            if not self.error_logged:  # program port down: once until it answers again
                self.error_logged = True
                LOG.warning("server_down refused: %s", type(err).__name__)
            return
        self.error_logged = False
        # an older program (rollback) answers 200 {"ok": false} for the unknown action, on AND off: say so once, and
        # re-arm only when the program accepts the action again (upgraded), not on every reachable check
        if isinstance(reply, dict) and reply.get("ok") is False:
            if not self.refusal_logged:
                self.refusal_logged = True
                LOG.warning("server_down refused by the program: %s", str(reply.get("erro", ""))[:80])
        elif isinstance(reply, dict) and reply.get("ok") is True:
            self.refusal_logged = False

    async def step(self) -> None:
        target = server_target(self._config_path)
        if target is None:
            return
        if await self._probe(*target):
            self.fails, self.told = 0, False
            await self._send_down(False)
            return
        self.fails += 1
        if self.fails < FAILS_NEEDED:
            return
        if not self.told:
            self.told = True  # the phrase once per outage, even if the program refuses
            try:
                await self._program.command({"acao": "play_phrases", "keys": ["no_server"]})
            except Exception as err:  # noqa: BLE001
                LOG.warning("no_server notice failed: %s", type(err).__name__)
        await self._send_down(True)  # level-triggered: every failed check, so the ring never drops it

    async def run(self) -> None:
        while True:
            try:
                await self.step()
            except Exception as err:  # noqa: BLE001
                LOG.warning("server watch failed: %s", type(err).__name__)
            await self._sleep(CHECK_S)
