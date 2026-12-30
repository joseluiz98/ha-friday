"""The microphone changed while the satellite is on (spec 2026-12-29-since-boot-diagnostics §5).

udev already restarts the voice program with the new board, and the program puts that microphone's voices in use
(program/mic_sets.py). This loop does what the program cannot:
- the agent read the board once, at its start: it starts again, so the settings, the sensors and the model shown in
  Home Assistant are those of the new board;
- the program has no voices made with this microphone (it "borrowed" the other one's): ask the VM for the set of
  another satellite, then restart the program, which installs it;
- after a change, send the voices to the VM at once, not at night. When two satellites exchange their microphones each
  one needs the set that the other has just saved, and she knows a person by the voices sent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

LOG = logging.getLogger("friday_satellite_agent.mic_watch")
BOARDS = ("xvf3800", "jabra")
STATE = "/home/jose/satelite/estado/mic_set.json"
SETS = "/home/jose/mic_sets"
SENT = os.path.expanduser("~/.friday-agent/voices_sent")
SYNC = "/home/jose/satelite-sync/sync_recordings.sh"
PERIOD_S = 10.0
SEND_RETRY_S = 600.0
FIRST_FETCH_S = 120.0  # after the change: the other satellite sends its set first
FETCH_RETRY_S = (300.0, 3600.0)  # doubled from the first to the second
INSTALL_EVERY_S = 120.0  # a start of the program takes up to about 20 s
MAX_INSTALLS = 3  # a set that cannot be installed (refused, full card, program off) restarts nothing more than this
LATE_ROUNDS = 6  # the program should have seen the board by now
MAX_BYTES = 300 << 20


def read_state(path: str = STATE) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


async def fetch(updater, board: str, folder: str = SETS) -> str:
    """"ok", "none" (no satellite made one) or "error". The file only gets its name when complete."""
    part = os.path.join(folder, board + ".tar.part")
    try:
        s, bearer = updater.settings(), updater.token()
        if not (s["url"] and s["fingerprint"] and bearer):
            return "error"
        import aiohttp
        os.makedirs(folder, mode=0o700, exist_ok=True)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as http:
            async with http.get(f"{s['url']}/v1/training/mic_set", params={"sat_id": updater.sat_id, "board": board},
                                headers={"Authorization": f"Bearer {bearer}"},
                                ssl=updater.http._ssl(s["fingerprint"])) as r:
                if r.status == 404:
                    return "none"
                if r.status != 200:
                    return "error"
                total = 0
                with open(part, "wb") as f:
                    async for chunk in r.content.iter_chunked(1 << 16):
                        total += len(chunk)
                        if total > MAX_BYTES:
                            return "error"
                        f.write(chunk)
                if r.content_length is not None and total != r.content_length:
                    return "error"
        os.chmod(part, 0o600)
        os.replace(part, os.path.join(folder, board + ".tar"))
        return "ok"
    except Exception as err:  # noqa: BLE001 - offline VM, cut download, full card: tried again later
        LOG.warning("voices of the %s not fetched: %s", board, type(err).__name__)
        return "error"
    finally:
        if os.path.exists(part):
            os.remove(part)


async def send_voices(script: str = SYNC, timeout_s: float = 900) -> bool:
    """The nightly upload, voices only. It lowers its own priority."""
    if not os.path.isfile(script):
        return False
    p = await asyncio.create_subprocess_exec("bash", script, "voices", stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(p.wait(), timeout_s) == 0
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return False


class MicWatch:
    """`step` runs every PERIOD_S; everything it touches is injected."""

    def __init__(self, started_with, board, busy, get_set, restart_program, send, restart_agent, log,
                 state=read_state, sent_path: str = SENT, sets: str = SETS, clock=time.monotonic) -> None:
        self._started, self._board, self._busy = started_with, board, busy
        self._get, self._restart_program, self._send = get_set, restart_program, send
        self._restart_agent, self._log = restart_agent, log
        self._state, self._sent_path, self._sets, self._clock = state, sent_path, sets, clock
        self._seen = self._late = self._installs = 0  # rounds in a row; restarts of the program for one change
        self._since: str | None = None  # the change being handled
        self._next_fetch = self._next_send = self._next_install = 0.0
        self._wait = FETCH_RETRY_S[0]

    def _sent(self) -> str:
        try:
            with open(self._sent_path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    async def _install(self) -> None:
        """The program installs the set at its start. Asked again just before: a download can take minutes."""
        if self._installs >= MAX_INSTALLS or self._clock() < self._next_install or await self._busy():
            return
        if (await self._restart_program()).get("ok"):
            self._installs += 1
            self._next_install = self._clock() + INSTALL_EVERY_S
            if self._installs == MAX_INSTALLS:
                await self._log("the voices of this microphone are not in use after 3 restarts of the voice program")

    async def step(self) -> None:
        board = self._board()
        self._seen = self._seen + 1 if board in BOARDS and board != self._started else 0
        if await self._busy():  # a conversation, a voice learning or an update: nothing restarts
            return
        if self._seen >= 2:  # two rounds: a board that comes and goes does not restart the agent each time
            await self._log(f"the audio board is now {board}: the agent starts again")
            self._seen = 0
            self._restart_agent()
            return
        st, now = self._state(), self._clock()
        if board not in BOARDS or not st:
            return
        self._late = self._late + 1 if st.get("mic") != board or st.get("installing") else 0
        if self._late:  # the program did not change the set (it postponed or failed)
            if self._late >= LATE_ROUNDS:
                await self._install()
            return
        since = str(st.get("since") or "")
        if since != self._since:
            if self._since is None or not st.get("borrowed"):
                self._installs = 0
            self._since, self._next_fetch, self._next_send = since, now + FIRST_FETCH_S, 0.0
            self._wait = FETCH_RETRY_S[0]
        if since and since != self._sent() and now >= self._next_send:  # also with a borrowed set
            self._next_send = now + SEND_RETRY_S
            if await self._send():
                os.makedirs(os.path.dirname(self._sent_path), exist_ok=True)
                with open(self._sent_path, "w", encoding="utf-8") as f:
                    f.write(since)
        if not st.get("borrowed") or self._installs >= MAX_INSTALLS:
            return
        if os.path.isfile(os.path.join(self._sets, board + ".tar")):
            await self._install()
        elif self._clock() >= self._next_fetch:
            got = await self._get(board)
            self._next_fetch = self._clock() + self._wait
            self._wait = min(self._wait * 2, FETCH_RETRY_S[1])
            if got == "ok":
                await self._log(f"voices of the {board} received from the server")
                await self._install()

    async def run(self) -> None:
        while True:
            await asyncio.sleep(PERIOD_S)
            try:
                await self.step()
            except Exception as err:  # noqa: BLE001
                LOG.warning("microphone check failed: %s", type(err).__name__)
