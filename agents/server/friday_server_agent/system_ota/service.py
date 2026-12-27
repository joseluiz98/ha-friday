"""The System OTA inside the server agent: it builds the orchestrator from its real parts, runs its cycles in threads of
its own and gives the state of its sensor. Nothing here may stop the agent, the OTA or the voice: what fails is logged
and the sensor shows `error`.

Threads, none of them from the default pool (the voice paths use it): one for look() (minutes: apt and downloads), one
for watch() and the sensor (Telegram can take 30 s), one for watch_server() (a change of the server takes 20 minutes),
and two for the requests, which must answer while a look runs.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable

from friday_agent_core import third_party
from friday_agent_core.system_ota import LOOK_S, PARTS

from ..ota import loop as otaloop
from . import lanes as ln
from . import packages as pk
from . import proof as pr
from . import store as st
from . import versions, web
from .flaws import Flaws
from .look import _OUR_PATH
from .orchestrator import SystemOta
from .rules import AWAY_S

LOG = logging.getLogger("friday_server_agent.system_ota")
KEY = "system_ota_status"
ENTITY = "system"       # the `update` entity of the server, as the one of a satellite
RASPBERRY_KEYRING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "raspberrypi-archive-keyring.asc")
TOOLS = ("apt-get", "dpkg", "systemd-run")
TICK_S = 60
WAKE_DELAY_S = 180      # a satellite sends its new package list with its next status, every 2 minutes
ANSWER_S = 8            # a satellite gets an answer, or a 503, in less than 10 s


def build(*, auto_install, next_reminder_at, room_of, ota_busy, ota_waits, installer, releases, source, notifier, wake,
          root: str = st.ROOT, files: str = st.FILES, which=shutil.which) -> ln.Lanes:
    """Raises when this machine cannot run the part `packages` (a tool is missing, a folder cannot be made, the state is
    not usable). Another part that cannot start is left out, and the page says it. `releases()` and `source` are for the
    tests of the Python sets (python_tests.Checker); `installer` (ota.server_install) and `ota_waits()`, True while an OTA
    of the server waits, for the part of the server."""
    for tool in TOOLS:
        if not which(tool):
            raise OSError(f"{tool} is missing")
    os.makedirs(root, exist_ok=True)
    os.makedirs(files, exist_ok=True)
    lanes: dict[str, SystemOta] = {}
    off: dict[str, str] = {}
    unused: list[str] = []          # the numbers of a part that is off: no other set gets one of them
    mine: list[st.SystemStore] = []     # of the server, also when its part is off

    def taken() -> list[str]:
        return ln.taken(lanes) + unused + [number for store in mine for number in store.numbers()]

    def lane(store, box, flaws, required, **kw) -> SystemOta:
        return SystemOta(store, box, flaws, notifier, auto_install=auto_install, next_reminder_at=next_reminder_at,
                         room_of=room_of, ota_busy=ota_busy, required_for=required, wake=wake,
                         taken=taken,
                         others=lambda sat_id: ln.others(lanes, box.part, sat_id), **kw)

    lanes[PARTS[0]] = lane(
        st.SystemStore(root, files),
        pk.AptBox(os.path.join(files, "apt"), raspberry_keyring=RASPBERRY_KEYRING),
        Flaws(web.fetch_page, os.path.join(files, "flaws"), versions.compare),
        lambda board: third_party.required_packages(third_party.load(), board))
    try:
        lanes["python"] = _python(lane, root, files, which, releases, source, lambda: ota_busy(None))
    except Exception as err:  # noqa: BLE001 - the packages go on without it
        LOG.error("System OTA: the Python part did not start: %s: %s", type(err).__name__, err)
        off["python"] = _OUR_PATH.sub("(file)", f"{type(err).__name__}: {err}")[:200]
        try:
            unused += st.SystemStore(root, files, part="python").numbers()
        except OSError:
            pass
    server = None
    try:
        mine.append(st.SystemStore(root, files, part=ln.SERVER))
        server = _server(mine[0], lanes, which, installer=installer, notifier=notifier, auto=auto_install, taken=taken,
                         ota_busy=ota_busy, ota_waits=ota_waits, next_reminder_at=next_reminder_at)
    except Exception as err:  # noqa: BLE001 - the satellites go on without it
        LOG.error("System OTA: the part of the server did not start: %s: %s", type(err).__name__, err)
        off[ln.SERVER] = _OUR_PATH.sub("(file)", f"{type(err).__name__}: {err}")[:200]
    try:
        from .watched import Watched          # needs `packaging`, as the Python part does
        watched = Watched(web.fetch_page, os.path.join(root, "watched.json"))
    except Exception as err:  # noqa: BLE001 - only a notice
        LOG.error("System OTA: no watch of releases: %s: %s", type(err).__name__, err)
        watched = None
    return ln.Lanes(lanes, off, watched, server=server)


def _needs_uv(which) -> None:
    if not which(os.path.join(os.path.dirname(sys.executable), "uv")):      # in the venv of the agent, not in PATH
        raise OSError("uv is missing")


def _server(store: st.SystemStore, lanes: dict[str, SystemOta], which, **kw):
    """The part of the image and of the libraries of this agent. Imported here, as the Python part."""
    from . import pypi
    from .server_part import ServerPart

    _needs_uv(which)
    if not which("docker"):
        raise OSError("docker is missing")

    def devices() -> list[dict]:
        out = []
        for lane in lanes.values():
            with lane.store.lock:
                out.append({sat_id: dict(d) for sat_id, d in lane.store.data["devices"].items()})
        return out

    def alpha() -> bool:
        return any(pr.alphas(known, time.time()) for known in devices())

    def satellites_install() -> bool:
        """One that went away in the middle of it does not hold the server for ever."""
        return any(d["installing"] and time.time() - d["last_seen"] <= AWAY_S
                   for known in devices() for d in known.values())

    limit = pypi.Limit(web.fetch_page, web.download)
    return ServerPart(store, kw.pop("installer"), pypi.Index(limit.fetch, os.path.join(store.files, "pypi")),
                      pypi.PythonFlaws(limit.fetch, os.path.join(store.files, "flaws")),
                      debian_flaws=lanes[PARTS[0]].flaws, solve=limit.run, looking=limit.look, alpha=alpha,
                      satellites_install=satellites_install, **kw)


def _python(lane, root: str, files: str, which, releases, source, busy) -> SystemOta:
    """The part of the Python libraries of the satellites. Imported here: what it lacks stops only this part."""
    from . import pypi
    from .python_box import PythonBox
    from .python_tests import Checker

    _needs_uv(which)
    limit = pypi.Limit(web.fetch_page, web.download)
    flaws = pypi.PythonFlaws(limit.fetch, os.path.join(files, "flaws"))
    checker = Checker(os.path.join(files, "lanes", "python"), releases, source=source, busy=busy,
                      plan=lambda snap, set_dir: box.plan(snap, set_dir, set(), []))
    box = PythonBox(
        os.path.join(files, "python"), pypi.Index(limit.fetch, os.path.join(files, "pypi")), flaws,
        lambda: {i["name"] for i in third_party.load()
                 if i["kind"] == "pip" and i["target"] == "satellite" and i["mode"] != "auto"},
        checker=checker.check, run=limit.run, limit=limit)
    return lane(st.SystemStore(root, files, part="python"), box, flaws, lambda board: [], fetch=limit.download)


def _forget_tests() -> None:
    """The test containers of an agent that was killed run for hours, and an OTA or an image build would not end them."""
    try:
        from .python_tests import CONTAINER
        from .server_build import RUN_NAME
        subprocess.run(["docker", "rm", "-f", CONTAINER, RUN_NAME], timeout=60, capture_output=True)
    except (ImportError, OSError, subprocess.SubprocessError) as err:
        LOG.warning("System OTA: old test containers not removed: %s", type(err).__name__)


class Service:
    def __init__(self, make: Callable[[Callable[[], None]], ln.Lanes],
                 push: Callable[[dict], Awaitable] | None = None):
        """Call inside the event loop. `make(wake)` gives the orchestrator; `push(changes)` sends the sensor."""
        self._loop = asyncio.get_running_loop()
        self._push, self._shown = push, {}
        self.kick = otaloop.Kick()
        self._later: asyncio.TimerHandle | None = None
        self._later_full = False                # the planned look reads everything again
        self._publishing: set[asyncio.Task] = set()
        self._failed: set[str] = set()          # the cycles that failed the last time
        self._look_pool = ThreadPoolExecutor(1, "system-ota-look")
        self._watch_pool = ThreadPoolExecutor(1, "system-ota-watch")
        self._server_pool = ThreadPoolExecutor(1, "system-ota-server")
        self._requests = ThreadPoolExecutor(2, "system-ota-request")
        try:
            self.system: ln.Lanes | None = make(self.wake)
        except Exception as err:  # noqa: BLE001 - the agent starts without it
            LOG.error("System OTA not started: %s: %s", type(err).__name__, err)
            self.system = None

    async def call(self, fn, *args, timeout: float | None = None):
        """One request, in its own threads. TimeoutError: it waited too long (a call that already runs goes on)."""
        return await asyncio.wait_for(self._loop.run_in_executor(self._requests, fn, *args), timeout)

    def stop(self) -> None:
        """The process ends now: a build of the server ends first, so that it is no try."""
        if self.system:
            self.system.close()

    def close(self) -> None:
        """Ends the threads, after what runs in them. Not after a change of the server, which can take 20 minutes: a
        change that is cut ends well by itself (server_part.py). A build ends at once."""
        self.stop()
        self._server_pool.shutdown(wait=False, cancel_futures=True)
        if self._later:
            self._later.cancel()
        for task in self._publishing:
            task.cancel()
        for pool in (self._look_pool, self._watch_pool, self._requests):
            pool.shutdown(cancel_futures=True)

    def check_now(self) -> None:
        self.kick.kick(True)

    def wake(self) -> None:
        """From any thread, also with the state lock held: it only plans a look, after the satellite had time to send
        its new list."""
        try:
            self._loop.call_soon_threadsafe(self._plan_look)
        except RuntimeError:    # the loop is closed
            pass

    def _plan_look(self, full: bool = False) -> None:
        self._later_full |= full
        if self._later:
            self._later.cancel()
        self._later = self._loop.call_later(WAKE_DELAY_S, self._kick_later)

    def _kick_later(self) -> None:
        full, self._later_full = self._later_full, False
        self.kick.kick(full)

    def status_value(self) -> str:
        if self.system is None or self._failed or self.system.off or self.system.damaged or self.system.blind:
            return "error"
        try:
            return self.system.overall()
        except Exception as err:  # noqa: BLE001 - a damaged record or package list
            LOG.warning("System OTA state not known: %s", type(err).__name__)
            return "error"

    def _values(self) -> dict:
        values = {KEY: self.status_value()}
        if self.system and self.system.server:      # else the entity stays unavailable
            values[ENTITY] = self.system.entity()
        return values

    async def install(self) -> dict:
        """`Install` on the `System` entity of the server."""
        if not (self.system and self.system.server):
            return {"ok": False, "error": "unavailable"}
        try:
            out = await self.call(self.system.action, "install", None, None, ln.SERVER)
        except Exception as err:  # noqa: BLE001
            LOG.warning("System OTA install failed: %s", type(err).__name__)
            return {"ok": False, "error": "internal"}
        self.publish_soon()
        return out

    async def publish(self) -> None:
        values = await self._loop.run_in_executor(self._watch_pool, self._values)
        changes = {key: value for key, value in values.items() if key not in self._shown or self._shown[key] != value}
        if self._push and changes:
            try:
                await self._push(changes)
                self._shown.update(changes)
            except Exception as err:  # noqa: BLE001
                LOG.warning("System OTA state push failed: %s", type(err).__name__)

    def publish_soon(self) -> None:
        """For a request: the sensor's thread can be in a Telegram call for 30 s."""
        task = self._loop.create_task(self.publish())
        self._publishing.add(task)
        task.add_done_callback(self._publishing.discard)

    def _cycle(self, name: str, *args):
        try:
            out = getattr(self.system, name)(*args)
            self._failed.discard(name)
            return out
        except Exception as err:  # noqa: BLE001 - the loops outlive any one bad cycle
            self._failed.add(name)
            LOG.warning("System OTA %s failed: %s", name, type(err).__name__)

    def _look(self, full: bool) -> None:
        if self._cycle("look", full) is False:     # skipped: the OTA installs or builds; try again soon
            self._loop.call_soon_threadsafe(self._plan_look, full)

    async def _watch(self) -> None:
        while True:
            if self.system is not None:
                await self._loop.run_in_executor(self._watch_pool, self._cycle, "watch")
            await self.publish()
            await asyncio.sleep(TICK_S)

    async def _watch_server(self) -> None:
        while True:
            await self._loop.run_in_executor(self._server_pool, self._cycle, "watch_server")
            await self.publish()
            await asyncio.sleep(TICK_S)

    async def run(self) -> None:
        await self._loop.run_in_executor(self._look_pool, _forget_tests)
        if self.system is None:
            await self._watch()     # only the sensor
        await asyncio.gather(
            otaloop.run(self._look, self.kick, LOOK_S, after=self.publish,
                        executor=self._look_pool),
            self._watch(), *([self._watch_server()] if self.system.server else []))
