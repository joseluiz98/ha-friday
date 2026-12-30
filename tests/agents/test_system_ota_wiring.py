"""The part of the server inside the service of the System OTA: what service.build gives it, its threads, its place on the
page and what happens when it does not work. The rules of the part are in test_system_ota_server_part.py; docker, the
installer, apt and PyPI are the false ones of the other tests."""
import asyncio
import os
import signal
import threading
from types import SimpleNamespace

import pytest

from friday_agent_core.system_ota import DAY_S, FAULT_S
from friday_server_agent import __main__ as agent
from friday_server_agent import collectors
from friday_server_agent.system_ota import lanes as ln
from friday_server_agent.system_ota import server_build as sb
from friday_server_agent.system_ota import service as sv
from friday_server_agent.system_ota.server_part import ServerPart
from friday_server_agent.system_ota.store import SystemStore
from tests.agents.test_system_ota_http import (  # noqa: F401 - close_services is a fixture
    ALPHA, H, OTHER, PAGE, client, close_services, make_service, needs_uv, parts, until, without_uv)
from tests.agents.test_system_ota_orchestrator import World
from tests.agents.test_system_ota_server_part import House, shop  # noqa: F401 - shop is a fixture

pytestmark = needs_uv


class Wired:
    """The real Lanes and the server part as service.build makes it, over the false docker and installer of House."""

    def __init__(self, tmp, shop):
        self.world, self.house = World(tmp / "world"), House(tmp / "house", shop)
        house, lanes = self.house, {"packages": self.world.ota}
        store = SystemStore(str(tmp / "state"), str(tmp / "files"), clock=lambda: house.now, part="server")
        self.part = sv._server(store, lanes, lambda tool: tool, installer=house, notifier=house, auto=lambda: house.auto,
                               taken=lambda: ln.taken(lanes) + store.numbers(), ota_busy=lambda sat_id: house.busy,
                               ota_waits=lambda: house.ota, next_reminder_at=lambda: None)
        self.part._build._start = house.run
        self.part._free, self.part._pinned = lambda: house.space, lambda: {"voicelib", "uv"}
        self.part._solve, self.part._clock = shop.run, lambda: house.now
        self.part.index, self.part.flaws = shop.index(tmp / "index"), shop.flaws(tmp / "pyflaws")
        self.lanes = ln.Lanes(lanes, server=self.part)

    def target(self):
        return next(t for t in self.lanes.view()["targets"] if t["sat_id"] == "server")

    def notices(self):
        return [(n["kind"], n["detail"]) for n in self.lanes.view()["notices"] if n["part"] == "server"]


@pytest.fixture
def wired(tmp_path, shop, monkeypatch):  # noqa: F811
    made = Wired(tmp_path, shop)
    monkeypatch.setattr(sv, "time", SimpleNamespace(time=lambda: made.house.now))
    made.world.sat(ALPHA)
    return made


def boom(*args, **kw):
    raise KeyError("damaged")


# ---- what the build gives

def test_build_has_the_server_as_a_target(tmp_path):
    built = sv.build(**parts(tmp_path))
    assert isinstance(built.server, ServerPart) and list(built.lanes) == ["packages", "python"] and not built.off
    target, = built.view()["targets"]
    assert (target["sat_id"], target["state"], [p["part"] for p in target["parts"]]) == ("server", "current", ["server"])
    assert built.server.store.files == str(tmp_path / "files" / "lanes" / "server")
    assert built.server._debian_flaws is built.lanes["packages"].flaws


def test_the_server_asks_the_agent_and_the_satellites(tmp_path, monkeypatch):
    asked = []
    built = sv.build(**parts(tmp_path, ota_waits=lambda: asked.append("waits") or True,
                             ota_busy=lambda sat_id: asked.append(sat_id) or False))
    server, lane = built.server, built.lanes["python"]
    now = 5_000_000.0
    monkeypatch.setattr(sv, "time", SimpleNamespace(time=lambda: now))
    assert not server._alpha() and not server._satellites()
    lane._device(ALPHA).update(channel="alpha", last_seen=now - 60, installing=True)
    assert server._alpha() and server._satellites()
    lane._device(ALPHA)["last_seen"] = now - 2 * DAY_S          # it went away in the middle of an installation
    assert not server._satellites()
    assert server._ota_waits() and server._ota_busy(None) is False and asked == ["waits", None]


def test_all_parts_share_the_numbers(tmp_path):
    built = sv.build(**parts(tmp_path))
    built.server.store.write_record({"number": "2026.11.10"})
    built.lanes["python"].store.write_record({"number": "2026.11.10.1"})
    for part in (built.server, *built.lanes.values()):
        assert sorted(part._taken()) == ["2026.11.10", "2026.11.10.1"]


# ---- through the service

async def test_a_set_of_the_server_goes_from_the_look_to_the_entity(wired, shop, aiohttp_client):  # noqa: F811
    shop.publish("codec", "1.1")
    house, state, threads = wired.house, {}, set()
    watch = wired.part.watch
    wired.part.watch = lambda: threads.add(threading.current_thread().name) or watch()

    async def push(changes):
        state.update(changes)

    svc = make_service(lambda wake: wired.lanes, push=push)
    c = await client(aiohttp_client, svc)
    await asyncio.get_running_loop().run_in_executor(svc._look_pool, svc._look, True)
    await svc.publish()
    number, = wired.part.store.numbers()
    assert state["system"]["latest"] == number and state["system"]["installed"] == "base"
    house.now += DAY_S              # the release counts as a change, and it was new for this look
    assert state["system_ota_status"] == "waiting"
    watching = asyncio.ensure_future(svc._watch_server())
    try:
        await until(lambda: state["system"]["installed"] == number)
    finally:
        watching.cancel()
    assert house.tag == f"v0.9.0-s{number}" and {t.rsplit("_", 1)[0] for t in threads} == {"system-ota-server"}
    view = await (await c.get("/v1/system/view", headers=PAGE)).json()
    assert [(s["number"], s["part"]) for s in view["sets"]] == [(number, "server")]
    assert [t["sat_id"] for t in view["targets"]] == [ALPHA, "server"]
    assert {e["part"] for e in view["history"] if e["sat_id"] == "server"} == {"server"}


@pytest.mark.parametrize("where", [{"part": "server"}, {"sat_id": "server"}, {}])
async def test_an_action_reaches_the_server(wired, shop, aiohttp_client, where):  # noqa: F811
    """An integration of v0.5.3 sends no part: the target or the number says it."""
    shop.publish("codec", "1.1")
    wired.lanes.look()
    number = wired.part._s["ready"]
    c = await client(aiohttp_client, make_service(lambda wake: wired.lanes))
    r = await c.post("/v1/system/action", json={"action": "stop", "set": number, **where}, headers=PAGE)
    assert r.status == 200 and await r.json() == {"ok": True} and wired.target()["state"] == "held"
    r = await c.post("/v1/system/action", json={"action": "go_back", "set": number, **where}, headers=PAGE)
    assert await r.json() == {"ok": False, "error": "cannot_go_back"}


async def test_a_change_of_the_server_does_not_hold_the_satellites(wired, monkeypatch):
    monkeypatch.setattr(sv, "TICK_S", 0.01)
    release, started, seen, pushed = threading.Event(), threading.Event(), [], []
    wired.part.watch = lambda: started.set() or release.wait(20)
    wired.world.ota.watch = lambda: seen.append(1)

    async def push(changes):
        pushed.append(changes)

    svc = make_service(lambda wake: wired.lanes, push=push)
    running = asyncio.ensure_future(svc.run())
    try:
        await until(started.is_set)
        before = len(seen)
        await until(lambda: len(seen) > before + 2 and pushed)
    finally:
        release.set()
        running.cancel()


async def test_close_ends_a_build(wired, shop):  # noqa: F811
    shop.publish("codec", "1.1")
    began, start = threading.Event(), wired.house.run

    def run(cmd, timeout, stop):
        if cmd[:2] == ["docker", "build"]:
            began.set()
            return sb.run_docker(["sleep", "60"], 60, stop)
        return start(cmd, timeout, stop)

    wired.part._build._start = run
    svc = make_service(lambda wake: wired.lanes)
    looking = asyncio.get_running_loop().run_in_executor(svc._look_pool, svc._look, False)
    await until(began.is_set)
    await asyncio.wait_for(asyncio.to_thread(svc.close), 20)
    await looking
    assert not wired.part.store.numbers()


async def test_a_stop_of_the_agent_during_a_build_is_no_try(wired, shop, tmp_path, monkeypatch):  # noqa: F811
    """systemd sends the signal to the agent and to its children: a build can end before the agent knows why."""
    shop.publish("codec", "1.1")
    began, start, pid, ended = threading.Event(), wired.house.run, tmp_path / "pid", []

    def run(cmd, timeout, stop):
        if cmd[:2] == ["docker", "build"]:
            began.set()
            return sb.run_docker(["sh", "-c", f"echo $$ > {pid}; exec sleep 60"], 60, stop)
        return start(cmd, timeout, stop)

    wired.part._build._start = run
    svc = make_service(lambda wake: wired.lanes)
    monkeypatch.setattr(agent, "_end", lambda: ended.append(wired.part._s["tries"]))
    agent.end_on_sigterm(svc)
    try:
        looking = asyncio.get_running_loop().run_in_executor(svc._look_pool, svc._look, False)
        await until(lambda: began.is_set() and pid.exists() and pid.read_text().strip())
        assert wired.part._s["tries"]["n"] == 1
        os.kill(int(pid.read_text()), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGTERM)
        await until(lambda: ended)
        await looking
    finally:
        asyncio.get_running_loop().remove_signal_handler(signal.SIGTERM)
    assert ended == [None] and not wired.part.store.numbers() and not wired.part.store.data["held"]


async def test_the_test_containers_of_an_agent_that_was_killed_go_away_at_the_start(wired, monkeypatch):
    """They can run for hours with a core and 2 GB, and an OTA or an image build would not end them."""
    order = []
    monkeypatch.setattr(sv.subprocess, "run", lambda cmd, **kw: order.append(cmd))
    wired.lanes.look = lambda full=False: order.append("look")
    running = asyncio.ensure_future(make_service(lambda wake: wired.lanes).run())
    try:
        await until(lambda: "look" in order)
    finally:
        running.cancel()
    assert order[0] == ["docker", "rm", "-f", "friday-system-tests", "friday-system-run"]


# ---- the order, and the locks

def test_the_server_looks_before_the_tests_of_a_python_set(tmp_path, monkeypatch):
    """They take hours, and a severe fix of the server must not wait for them."""
    built, order = sv.build(**parts(tmp_path)), []
    for part, lane in (("packages", built.lanes["packages"]), ("python", built.lanes["python"]), ("server", built.server)):
        monkeypatch.setattr(lane, "look", lambda full, part=part: order.append((part, full)) or (None if part == "server" else True))
    built.watched = None
    assert built.look(True) is True and order == [("packages", True), ("server", True), ("python", True)]
    monkeypatch.setattr(built.lanes["python"], "look", lambda full: False)
    assert built.look() is False


def test_the_server_is_never_asked_with_the_lock_of_the_lanes(wired, shop):  # noqa: F811
    """Its callbacks take this lock and the one of the OTA, in the other order."""
    shop.publish("codec", "1.1")
    wired.lanes.look()
    held = []
    for name in ("_ota_waits", "_ota_busy", "_alpha", "_auto"):
        call = getattr(wired.part, name)
        setattr(wired.part, name, lambda *a, call=call: held.append(wired.lanes._lock._is_owned()
                                                                    or wired.part.store.lock._is_owned()) or call(*a))
    for ask in (wired.lanes.view, wired.lanes.overall, wired.lanes.entity, wired.lanes.watch_server,
                lambda: wired.lanes.action("stop", None, "server")):
        ask()
    assert held and not any(held)


# ---- it does not work

async def test_a_server_part_that_does_not_start_leaves_the_satellites(tmp_path):
    pushed = []

    async def push(changes):
        pushed.append(changes)

    svc = make_service(lambda wake: sv.build(**parts(tmp_path, which=lambda t: None if t == "docker" else t, wake=wake)),
                       push=push)
    assert list(svc.system.lanes) == ["packages", "python"] and svc.system.server is None
    notice, = svc.system.view()["notices"]
    assert (notice["kind"], notice["part"], notice["detail"]) == ("part_off", "server", "OSError: docker is missing")
    await svc.publish()
    assert pushed == [{"system_ota_status": "error"}]           # and the entity stays unavailable
    assert await svc.install() == {"ok": False, "error": "unavailable"}
    assert svc.system.action("go_back", None, None, "server") == {"ok": False, "error": "unknown_part"}


async def test_a_server_part_that_raises_is_told_and_the_satellites_go_on(wired):
    svc, watch = make_service(lambda wake: wired.lanes), wired.part.watch
    wired.part.watch = boom
    svc._cycle("watch_server")
    assert wired.notices() == [("part_off", "KeyError")] and wired.target()["state"] == "error"
    assert svc.status_value() == wired.lanes.overall() == "error"
    assert wired.world.sat(OTHER, "stable").status()["reason"] == "up_to_date"
    svc._cycle("watch")
    assert wired.notices() != []                                # what works for the satellites does not hide it
    wired.part.watch = watch
    svc._cycle("watch_server")
    assert wired.notices() == [] and wired.target()["state"] == svc.status_value() == "current"


def test_a_damaged_folder_of_sets_is_named_where_it_is(tmp_path):
    """All parts ask it for their numbers, so an error with no name would be of the part that asked."""
    running = {"status": "running", "tag": "v0.9.0", "release": "v0.9.0", "sha": "a" * 40, "set": None}
    built = sv.build(**parts(tmp_path, notifier=SimpleNamespace(flush=lambda pushes: None), installer=SimpleNamespace(
        system_result=lambda: None, pending=lambda: False, container=lambda: running, health=lambda: True)))
    built.watched = None
    folder = tmp_path / "state" / "lanes" / "server" / "sets"
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.write_text("a file")
    said = "lanes/server/sets cannot be read: NotADirectoryError"
    for lane in built.lanes.values():
        with pytest.raises(OSError, match=said):
            lane._taken()
    with pytest.raises(OSError):
        built.watch_server()
    notice, = built.view()["notices"]
    assert (notice["kind"], notice["part"], notice["detail"]) == ("part_off", "server", said)
    folder.unlink()
    folder.mkdir()
    (folder / "copy.json").write_text("{}")
    with pytest.raises(OSError, match="lanes/server/sets cannot be read: ValueError"):
        built.lanes["packages"]._taken()


def test_a_damaged_folder_of_another_part_is_named_in_the_look_of_the_server(wired, shop):  # noqa: F811
    shop.publish("codec", "1.1")
    wired.world.store.write_record({"number": "2026.11.10"})
    folder = wired.world.tmp / "state" / "sets"
    (folder / "2026.11.10.json").unlink()
    folder.rmdir()
    folder.write_text("a file")
    wired.part.look()
    assert wired.part.target()["blocked"] == "sets cannot be read: NotADirectoryError"


def test_a_look_of_the_server_that_raises_does_not_stop_the_others(tmp_path, monkeypatch):
    built, looked = sv.build(**parts(tmp_path)), []
    built.watched = None
    for part, lane in built.lanes.items():
        monkeypatch.setattr(lane, "look", lambda full, part=part: looked.append(part) or True)
    monkeypatch.setattr(built.server, "look", boom)
    with pytest.raises(KeyError):
        built.look()
    assert looked == ["packages", "python"] and built.view()["notices"][0]["part"] == "server"


def test_a_server_part_that_cannot_show_itself_is_an_error_on_the_page(wired):
    shown = set(wired.target())
    wired.part.view = wired.part.overall = wired.part.entity = boom
    assert wired.target()["state"] == wired.lanes.overall() == "error" and set(wired.target()) == shown
    assert [t["state"] for t in wired.lanes.view()["targets"]] == ["current", "error"]
    assert wired.lanes.entity() is None


async def test_the_server_that_stops_working_shows_a_fault(wired, shop):  # noqa: F811
    shop.publish("codec", "1.1")
    wired.lanes.look()
    house, number = wired.house, wired.part._s["ready"]
    house.now += DAY_S
    wired.lanes.watch_server()
    house.sick = {house.tag}
    for _ in range(FAULT_S // 60 + 3):
        house.now += 60
        wired.lanes.watch_server()
    assert house.tag == "v0.9.0" and wired.target()["set"] is None
    assert next(s for s in wired.lanes.view()["sets"] if s["number"] == number)["state"] == "failed"


# ---- Install on the `System` entity of the server

async def test_install_reaches_the_server_and_nothing_else(wired, shop):  # noqa: F811
    ota = []

    async def fallback(cmd):
        ota.append(cmd)
        return {"ok": True}

    svc = make_service(lambda wake: wired.lanes)
    install = agent.make_install_dispatch(svc, fallback)
    assert await install({"key": "system"}) == {"ok": False, "error": "nothing_to_install"}
    shop.publish("codec", "1.1")
    wired.lanes.look()
    wired.house.auto = False
    assert wired.part._why_not(wired.part._s["ready"]) == "auto_off"
    assert await install({"args": {"key": "system"}}) == {"ok": True}
    assert wired.part._why_not(wired.part._s["ready"]) is None and ota == []
    assert await install({"key": "ota_server"}) == {"ok": True} and ota == [{"key": "ota_server"}]
    wired.part.action = boom
    assert await install({"key": "system"}) == {"ok": False, "error": "internal"}


def test_the_entity_of_the_server_is_the_one_of_a_satellite():
    d = next(d for d in collectors.capabilities(False) if d["key"] == sv.ENTITY)
    assert (d["key"], d["platform"], d["name"], d["category"]) == ("system", "update", "System", "diagnostic")


# ---- a satellite of v0.5.3

async def test_a_satellite_of_v0_5_3_talks_to_this_server(wired, aiohttp_client):
    """Its status has no `parts`, and its report is of `packages`. It ignores the new fields of the answer."""
    c = await client(aiohttp_client, make_service(lambda wake: wired.lanes))
    sat = wired.world.sat(ALPHA)
    wired.world.newer(tool="2.0")
    wired.world.close()
    body = {"sat_id": ALPHA, "channel": "alpha", "set": None, "packages_sha256": sat.message()["packages_sha256"],
            "board": "xvf3800", "model": "Raspberry Pi 3 Model B Plus Rev 1.3", "health": "ok", "installing": False,
            "booted_at_boot_id": "boot-1", "install_requested": True}
    r = await c.post("/v1/system/status", json=body, headers=H)
    offer = await r.json()
    assert r.status == 200 and offer["action"] == "install", offer
    # what the parser of that release asks for
    assert set(offer) >= {"action", "set", "kind", "install", "remove", "reboot", "manual", "not_before", "reason",
                          "latest", "notes"}
    assert all(set(i) == {"name", "version", "sha256", "size", "url"} for i in offer["install"])
    r = await c.post("/v1/system/report", json={"id": "r1", "sat_id": ALPHA, "set": offer["set"], "part": "packages",
                                                "result": "installed", "stage": "health", "error": None}, headers=H)
    assert r.status == 200 and await r.json() == {"ok": True}
