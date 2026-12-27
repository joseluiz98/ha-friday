"""Routes, loops and status sensor of the System OTA (spec 2026-12-23 §7, §13; plan Task 7), and what the agent gives
the orchestrator: the OTA state, the next reminder, the room, the Raspberry Pi key. The store, the rules and the OTA
store are real; apt, the flaw lists, the downloads and the clock are false."""
import asyncio
import base64
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from aiohttp import web

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agents" / "server"))

from friday_agent_core import third_party  # noqa: E402
from friday_agent_core.ota import retry  # noqa: E402
from friday_agent_core.system_ota import LOOK_S, PROOF_S, parse_offer  # noqa: E402
from friday_server_agent import collectors, reminders, satellite_names  # noqa: E402
from friday_server_agent.ota import image as im  # noqa: E402
from friday_server_agent.system_ota import http as sh  # noqa: E402
from friday_server_agent.system_ota import lanes as ln  # noqa: E402
from friday_server_agent.system_ota import pypi  # noqa: E402
from friday_server_agent.system_ota.python_box import PythonBox  # noqa: E402
from friday_server_agent.system_ota.store import SystemStore  # noqa: E402
from friday_server_agent.system_ota import packages as pk  # noqa: E402
from friday_server_agent.system_ota import python_tests as pt  # noqa: E402
from friday_server_agent.system_ota import service as sv  # noqa: E402

from tests.agents.test_ota_orchestrator import SAT, World as OtaWorld, rel  # noqa: E402
from tests.agents.local_pypi import LocalPyPI  # noqa: E402
from tests.agents.test_system_ota_orchestrator import NOON, STEP, Sat, World, content  # noqa: E402
from tests.agents.test_system_ota_python_tests import GB, Snap, Vm, record  # noqa: E402

ALPHA, OTHER = "sat-0000a1", "sat-0000b2"
TOKENS = {ALPHA: "tok-alpha", OTHER: "tok-other"}
PAGE_TOKEN = "tok-page"
needs_uv = pytest.mark.skipif(not shutil.which("uv"), reason="uv is not installed")


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


H, PAGE = bearer("tok-alpha"), bearer(PAGE_TOKEN)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


MADE = []


@pytest.fixture(autouse=True)
def close_services():
    """The test plugin fails a test that leaves a thread alive."""
    yield
    while MADE:
        MADE.pop().close()


def make_service(make, **kw):
    MADE.append(sv.Service(make, **kw))
    return MADE[-1]


def service(world, **kw):
    """The real service around the test's orchestrator, as the only part. Call inside the event loop."""
    return make_service(lambda wake: ln.Lanes({"packages": world.ota}), **kw)


def broken_service():
    def make(wake):
        raise OSError("no folders")
    return make_service(make)


async def client(aiohttp_client, svc):
    app = web.Application()
    sh.add_routes(app, svc, lambda sat, token: bool(token) and TOKENS.get(sat) == token, lambda: PAGE_TOKEN)
    return await aiohttp_client(app)


def done(number, sat_id=ALPHA):
    """A report as the satellite sends it."""
    return {"id": "r1", "sat_id": sat_id, "set": number, "part": "packages", "result": "installed",
            "stage": "health", "error": ""}


def offered(world, sat_id=ALPHA):
    """An alpha with a closed set on offer. Gives (satellite, offer)."""
    sat = world.sat(sat_id)
    world.newer(tool="2.0")
    world.close()
    return sat, sat.status()


# ---- satellite routes

async def test_each_satellite_route_needs_its_own_token(world, aiohttp_client):
    sat, offer = offered(world)
    sha = offer["install"][0]["sha256"]
    c = await client(aiohttp_client, service(world))
    before = json.dumps(world.store.data, sort_keys=True)
    calls = [("post", "/v1/system/status", {"json": sat.message()}),
             ("put", f"/v1/system/packages?sat_id={ALPHA}", {"data": sat.snapshot()}),
             ("get", f"/v1/system/file/{sha}?sat_id={ALPHA}", {}),
             ("post", "/v1/system/report", {"json": done(offer["set"])})]
    for method, url, kw in calls:
        for headers in ({}, bearer("nope"), bearer("tok-other"), bearer(PAGE_TOKEN)):
            r = await getattr(c, method)(url, headers=headers, **kw)
            assert r.status == 401, (method, url, headers)
    assert json.dumps(world.store.data, sort_keys=True) == before


async def test_a_satellite_gets_a_set_through_the_routes(world, aiohttp_client):
    sat = world.sat(ALPHA)
    world.newer(tool="2.0")
    world.close()
    c = await client(aiohttp_client, service(world))
    sat.installed["extra"] = "1.0"      # a new list, so the VM asks for it
    r = await c.post("/v1/system/status", json=sat.message(), headers=H)
    assert r.status == 200 and (await r.json())["reason"] == "send_packages"
    r = await c.put(f"/v1/system/packages?sat_id={ALPHA}", data=sat.snapshot(), headers=H)
    assert r.status == 200
    offer = await (await c.post("/v1/system/status", json=sat.message(), headers=H)).json()
    assert offer["action"] == "install"
    r = await c.get(offer["install"][0]["url"], headers=H)    # the offer's url as given
    assert r.status == 200 and await r.read() == content("tool", "2.0")
    r = await c.post("/v1/system/report", json=done(offer["set"]), headers=H)
    assert r.status == 200 and await r.json() == {"ok": True}


async def test_file_serves_only_what_this_satellite_is_offered(world, aiohttp_client):
    _, offer = offered(world)
    world.sat(OTHER, "stable")
    sha = offer["install"][0]["sha256"]
    c = await client(aiohttp_client, service(world))
    assert (await c.get(f"/v1/system/file/{sha}?sat_id={OTHER}", headers=bearer("tok-other"))).status == 404
    for bad in ("0" * 64, "x", "..%2F..%2Fstate%2Fstate.json"):
        assert (await c.get(f"/v1/system/file/{bad}?sat_id={ALPHA}", headers=H)).status == 404


async def test_bad_bodies_are_400(world, aiohttp_client):
    c = await client(aiohttp_client, service(world))
    assert (await c.post("/v1/system/status", data=b"{", headers=H)).status == 400
    assert (await c.post("/v1/system/status", json={"sat_id": ALPHA}, headers=H)).status == 400
    assert (await c.post("/v1/system/report", json={"sat_id": ALPHA}, headers=H)).status == 400
    r = await c.put(f"/v1/system/packages?sat_id={ALPHA}", data=b"not gzip", headers=H)
    assert r.status == 400


async def _pieces(total):
    for _ in range(total // 65536 + 1):
        yield b"x" * 65536


@pytest.mark.parametrize("chunked", [False, True])
async def test_an_upload_over_the_limit_is_413_and_changes_nothing(world, aiohttp_client, chunked):
    sat = world.sat(ALPHA)
    kept = world.store.read_snapshot(ALPHA)
    c = await client(aiohttp_client, service(world))
    size = pk.PACKED_MAX + 1
    body = _pieces(size) if chunked else b"x" * size
    r = await c.put(f"/v1/system/packages?sat_id={ALPHA}", data=body, headers=H)
    assert r.status == 413
    assert world.store.read_snapshot(ALPHA) == kept == sat.snapshot()


async def test_a_slow_answer_is_503_and_the_satellite_asks_later(world, aiohttp_client, monkeypatch):
    monkeypatch.setattr(sv, "ANSWER_S", 0.2)
    sat = world.sat(ALPHA)
    release = threading.Event()
    monkeypatch.setattr(world.ota, "hear", lambda *a, **kw: release.wait(10))
    monkeypatch.setattr(world.ota, "report", lambda data: release.wait(10))
    c = await client(aiohttp_client, service(world))
    started = time.monotonic()
    try:
        assert (await c.post("/v1/system/status", json=sat.message(), headers=H)).status == 503
        assert (await c.post("/v1/system/report", json=done("2026.11.10"), headers=H)).status == 503
        assert time.monotonic() - started < 5
    finally:
        release.set()


def test_while_a_look_holds_apt_a_status_does_not_wait_for_it(world):
    sat = world.sat(ALPHA)
    world.newer(tool="2.0")
    world.close()
    planned = world.apt.plans
    with world.ota._work:     # a look runs
        offer = sat.status()
    assert offer["action"] == "none" and offer["reason"] == "changed" and world.apt.plans == planned
    assert sat.status()["action"] == "install"


def test_one_plan_at_a_time_and_nobody_waits_for_it(world):
    """A plan has apt for minutes and the requests have two threads: the other one must stay free."""
    sat, other = world.sat(ALPHA), world.sat(OTHER)
    world.newer(tool="2.0")
    world.close()
    real, started, release = world.apt.plan, threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        release.wait(10)
        return real(*args)
    world.apt.plan = slow
    first, second = [], []
    planning = threading.Thread(target=lambda: first.append(sat.status()))
    planning.start()
    try:
        assert started.wait(5)
        asking = threading.Thread(target=lambda: second.append(other.status()))
        asking.start()
        asking.join(3)
        assert second and second[0]["action"] == "none" and second[0]["reason"] == "changed"
    finally:
        release.set()
        planning.join(5)
    assert first[0]["action"] == "install" and other.status()["action"] == "install"


def test_a_plan_that_failed_does_not_stop_the_next_one(world):
    sat = world.sat(ALPHA)
    world.newer(tool="2.0")
    world.close()
    real = world.apt.plan

    def broken(*args):
        raise pk.AptError("apt-get failed")
    world.apt.plan = broken
    assert sat.status()["reason"] == "plan_failed"
    world.apt.plan = real
    assert sat.status()["action"] == "install"


# ---- page routes

async def test_the_page_routes_need_the_agent_token(world, aiohttp_client):
    c = await client(aiohttp_client, service(world))
    for headers in ({}, H, bearer("")):
        assert (await c.get("/v1/system/view", headers=headers)).status == 401
        r = await c.post("/v1/system/action", json={"action": "stop", "set": "x"}, headers=headers)
        assert r.status == 401


async def test_view_and_actions(world, aiohttp_client):
    _, offer = offered(world)
    c = await client(aiohttp_client, service(world))
    view = await (await c.get("/v1/system/view", headers=PAGE)).json()
    assert [t["sat_id"] for t in view["targets"]] == [ALPHA]
    r = await c.post("/v1/system/action", json={"action": "stop", "set": offer["set"]}, headers=PAGE)
    assert r.status == 200 and await r.json() == {"ok": True}
    assert world.store.data["proofs"][offer["set"]]["stopped"] is True


@pytest.mark.parametrize("body", [{"action": "erase", "set": "x"}, {"action": ["stop"]}, {"action": "stop", "set": 5},
                                  {"action": "go_back", "set": None, "sat_id": {}}, [1], "stop"])
async def test_a_malformed_action_is_400(world, aiohttp_client, body):
    c = await client(aiohttp_client, service(world))
    r = await c.post("/v1/system/action", json=body, headers=PAGE)
    assert r.status == 400 and (await r.json())["ok"] is False


@pytest.mark.parametrize("body,why", [({"action": "stop", "set": "unknown"}, "unknown_set"),
                                      ({"action": "go_back", "set": None, "sat_id": ALPHA}, "cannot_go_back")])
async def test_a_refused_action_is_200_with_its_reason(world, aiohttp_client, body, why):
    """The page loses the reason of a 4xx."""
    c = await client(aiohttp_client, service(world))
    r = await c.post("/v1/system/action", json=body, headers=PAGE)
    assert r.status == 200 and await r.json() == {"ok": False, "error": why}


async def test_an_action_does_not_wait_for_the_sensor(world, aiohttp_client, monkeypatch):
    """watch() sends Telegram messages in the sensor's thread, 30 s each."""
    _, offer = offered(world)
    release, pushed = threading.Event(), []

    async def push(changes):
        pushed.append(changes["system_ota_status"])

    monkeypatch.setattr(world.ota, "watch", lambda: release.wait(10))
    svc = service(world, push=push)
    c = await client(aiohttp_client, svc)
    watching = asyncio.ensure_future(svc._watch())
    try:
        await asyncio.sleep(0.05)
        r = await asyncio.wait_for(
            c.post("/v1/system/action", json={"action": "stop", "set": offer["set"]}, headers=PAGE), 3)
        assert r.status == 200 and pushed == []
        release.set()
        await until(lambda: pushed)
    finally:
        release.set()
        watching.cancel()


# ---- it never stops the agent

async def test_without_a_system_ota_the_routes_say_503_and_the_sensor_error(aiohttp_client):
    svc = broken_service()
    c = await client(aiohttp_client, svc)
    assert (await c.post("/v1/system/status", json={"sat_id": ALPHA}, headers=H)).status == 503
    assert (await c.get("/v1/system/view", headers=PAGE)).status == 503
    assert svc.status_value() == "error"
    svc.check_now()      # the button must not fail


async def test_an_error_inside_is_500_and_not_a_crash(world, aiohttp_client, monkeypatch):
    def boom(*a):
        raise KeyError("damaged")
    svc = service(world)
    monkeypatch.setattr(svc.system, "view", boom)        # one damaged part does not do this: lanes.py
    monkeypatch.setattr(svc.system, "overall", boom)
    c = await client(aiohttp_client, svc)
    assert (await c.get("/v1/system/view", headers=PAGE)).status == 500
    assert svc.status_value() == "error"


async def until(condition):
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("did not happen")


async def test_the_loops_go_on_after_look_and_watch_raise(world, monkeypatch):
    monkeypatch.setattr(sv, "TICK_S", 0.02)
    monkeypatch.setattr(sv, "LOOK_S", 0.02)
    looks, watches, pushed, broken = [], [], [], [True]

    def look(full=False):
        looks.append(threading.current_thread().name)
        if broken[0]:
            raise OSError("apt")

    def watch():
        watches.append(threading.current_thread().name)
        if broken[0]:
            raise OSError("disk")

    async def push(changes):
        pushed.append(changes["system_ota_status"])

    monkeypatch.setattr(world.ota, "look", look)
    monkeypatch.setattr(world.ota, "watch", watch)
    task = asyncio.ensure_future(service(world, push=push).run())
    try:
        await until(lambda: len(looks) >= 2 and len(watches) >= 2 and "error" in pushed)
        broken[0] = False
        await until(lambda: pushed[-1] == "current")
    finally:
        task.cancel()
    assert all(n.startswith("system-ota") for n in looks + watches)


async def test_a_push_that_fails_does_not_end_the_loops(world, monkeypatch):
    monkeypatch.setattr(sv, "TICK_S", 0.02)
    watches = []

    async def push(changes):
        raise ConnectionError

    monkeypatch.setattr(world.ota, "watch", lambda: watches.append(1))
    task = asyncio.ensure_future(service(world, push=push).run())
    try:
        await until(lambda: len(watches) >= 3)
    finally:
        task.cancel()


async def test_check_now_reads_the_sources_again(world, monkeypatch):
    looks = []
    monkeypatch.setattr(world.ota, "look", lambda full=False: looks.append(full))
    svc = service(world)
    task = asyncio.ensure_future(svc.run())
    try:
        await until(lambda: looks == [False])
        svc.check_now()
        await until(lambda: looks == [False, True])
    finally:
        task.cancel()


async def test_wake_only_plans_a_look_for_later(world, monkeypatch):
    """wake() comes from any thread and with the state lock held; the satellite sends its new list first."""
    assert sv.WAKE_DELAY_S >= 120 and LOOK_S == sv.LOOK_S
    monkeypatch.setattr(sv, "WAKE_DELAY_S", 0.3)
    looks = []
    monkeypatch.setattr(world.ota, "look", lambda full=False: looks.append(time.monotonic()))
    svc = service(world)
    task = asyncio.ensure_future(svc.run())
    try:
        await until(lambda: len(looks) == 1)

        def report():
            with world.store.lock:
                svc.wake()
        start = time.monotonic()
        await asyncio.to_thread(report)
        await until(lambda: len(looks) == 2)
        assert looks[1] - start >= 0.25
    finally:
        task.cancel()


async def test_a_look_that_was_skipped_comes_again_and_stays_full(world, monkeypatch):
    monkeypatch.setattr(sv, "WAKE_DELAY_S", 0.2)
    looks, free = [], [True]

    def look(full=False):
        looks.append(full)
        return free[0]

    monkeypatch.setattr(world.ota, "look", look)
    svc = service(world)
    task = asyncio.ensure_future(svc.run())
    try:
        await until(lambda: looks == [False])
        free[0] = False
        svc.check_now()
        await until(lambda: len(looks) == 3)     # skipped, and planned again
        svc.wake()                              # a light wake does not take the full one away
        await asyncio.sleep(0.05)
        free[0] = True
        await until(lambda: len(looks) >= 4)
        await asyncio.sleep(0.5)
        assert looks[1:] == [True] * (len(looks) - 1) and len(looks) <= 5     # and it ends when one runs
    finally:
        task.cancel()


def no_answer(*args):
    raise pk.AptError("no source could be read")


@pytest.mark.parametrize("step", ["refresh", "candidates"])
async def test_two_looks_that_can_read_no_satellite_show_error(world, monkeypatch, step):
    world.sat(ALPHA), world.sat(OTHER)
    svc = service(world)
    with monkeypatch.context() as broken:
        broken.setattr(world.apt, step, no_answer)
        world.ota.look()
        assert svc.status_value() != "error"     # one bad look
        world.ota.look()
        assert svc.status_value() == "error"
    world.ota.look()
    assert svc.status_value() != "error"
    with monkeypatch.context() as broken:
        broken.setattr(world.apt, step, no_answer)
        world.ota.look()
        assert svc.status_value() != "error"     # the count starts again


async def test_a_look_that_asks_apt_nothing_does_not_clear_the_error(world, monkeypatch):
    world.sat(ALPHA)
    svc = service(world)
    with monkeypatch.context() as broken:
        broken.setattr(world.apt, "candidates", no_answer)
        world.ota.look()
        world.ota.look()
    monkeypatch.setattr(world.ota, "_judging", lambda: {"x"})     # a way back is being judged: no set can close
    world.ota.look()
    assert svc.status_value() == "error"


async def test_one_satellite_that_can_be_read_is_no_error(world):
    world.sat(ALPHA)
    world.sat(OTHER, installed={"tool": "1.0", "odd": "1.0"})
    world.apt.broken = {"odd"}
    svc = service(world)
    world.ota.look()
    world.ota.look()
    assert svc.status_value() != "error"


async def test_no_satellite_known_is_no_error(world, monkeypatch):
    monkeypatch.setattr(world.apt, "refresh", no_answer)
    svc = service(world)
    world.ota.look()
    world.ota.look()
    assert svc.status_value() == "current"


def test_a_look_says_when_it_was_skipped(world):
    assert world.ota.look() is True
    world.busy.add(None)
    assert world.ota.look(True) is False


# ---- building the orchestrator

def parts(tmp_path, **kw):
    return {"auto_install": lambda: True, "next_reminder_at": lambda: None, "room_of": lambda s: None,
            "ota_busy": lambda s=None: False, "ota_waits": lambda: False, "installer": None, "releases": dict, "source": lambda sha, paths: b"",
            "notifier": None, "wake": lambda: None, "root": str(tmp_path / "state"),
            "files": str(tmp_path / "files"), "which": lambda tool: f"/usr/bin/{tool}", **kw}


def test_build_gives_the_real_parts(tmp_path):
    built = sv.build(**parts(tmp_path))
    assert list(built.lanes) == ["packages", "python"] and built.watched is not None
    python = built.lanes["python"]
    assert isinstance(python.box, PythonBox) and isinstance(python.flaws, pypi.PythonFlaws)
    assert python.store.part == "python" and python._required("xvf3800") == []
    system = built.lanes["packages"]
    assert (tmp_path / "state").is_dir() and (tmp_path / "files").is_dir()
    assert system.box.keyrings["raspberry"] == sv.RASPBERRY_KEYRING
    assert system.flaws._compare is sv.versions.compare
    assert system._required("xvf3800") == third_party.required_packages(third_party.load(), "xvf3800")
    assert system.overall() == "current"


def test_the_python_part_tests_its_sets_and_a_busy_house_ends_the_test(tmp_path, monkeypatch):
    (tmp_path / "vm").mkdir()
    vm, calls = Vm(tmp_path / "vm"), tmp_path / "calls"
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f"""#!/bin/sh
echo "$1 $2" >> {calls}
case $1 in image) echo {pt._file_sha(pt.DOCKERFILE)};; run) exec sleep 60;; esac
""")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{docker.parent}:{os.environ['PATH']}")
    busy = lambda sat_id: sat_id is None and calls.exists() and "run" in calls.read_text()   # noqa: E731
    box = sv.build(**parts(tmp_path, ota_busy=busy, releases=lambda: {"v1.0.0": vm.release("v1.0.0")},
                           source=vm.source)).lanes["python"].box
    monkeypatch.setattr(box, "plan", lambda snap, set_dir, held, required: vm.plan(snap, set_dir))
    monkeypatch.setattr(box._checker.__self__, "_free", lambda: (30 * GB, 4 * GB))      # not what this machine has
    with pytest.raises(pk.Stopped):
        box.check(record(), vm.set_dir, {ALPHA: Snap()})
    assert calls.read_text().split("\n")[-3:] == ["run --rm", "rm -f", ""]
    assert (tmp_path / "files" / "lanes" / "python" / "envs").is_dir()


@pytest.mark.parametrize("missing", ["apt-get", "dpkg", "systemd-run"])
def test_build_refuses_a_machine_without_the_tools(tmp_path, missing):
    with pytest.raises(OSError, match=missing):
        sv.build(**parts(tmp_path, which=lambda tool: None if tool == missing else tool))


def without_uv(tool):
    return None if tool.endswith("uv") else tool


def test_a_lane_that_cannot_start_leaves_the_others(tmp_path, caplog):
    system = sv.build(**parts(tmp_path, which=without_uv))
    assert list(system.lanes) == ["packages"] and "uv is missing" in caplog.text
    assert [(n["kind"], n["part"], n["detail"]) for n in system.view()["notices"]] == [
        ("part_off", part, "OSError: uv is missing") for part in ("python", "server")]
    assert system.overall() == "current" and not system.damaged and not system.blind
    assert list(system.off) == ["python", "server"]


async def test_a_part_that_did_not_start_shows_error(tmp_path):
    svc = make_service(lambda wake: sv.build(**parts(tmp_path, which=without_uv, wake=wake)))
    assert svc.system is not None and svc.status_value() == "error"


@pytest.mark.parametrize("part", ["python", "server"])
def test_a_part_that_is_off_keeps_its_set_numbers(tmp_path, part):
    store = SystemStore(str(tmp_path / "state"), str(tmp_path / "files"), part=part)
    store.write_record({"number": "2026.11.10.1"})
    system = sv.build(**parts(tmp_path, which=without_uv))
    assert system.lanes["packages"]._taken() == ["2026.11.10.1"]


async def test_an_unknown_part_is_refused(world, aiohttp_client):
    sat = world.sat(ALPHA)
    kept = world.store.read_snapshot(ALPHA)
    c = await client(aiohttp_client, service(world))
    for part in ("kernel", "", "python"):      # `python` did not start here
        r = await c.put(f"/v1/system/packages?sat_id={ALPHA}&part={part}", data=sat.snapshot(), headers=H)
        assert r.status == 400 and (await r.json())["error"] == "part", part
    assert world.store.read_snapshot(ALPHA) == kept
    r = await c.post("/v1/system/action", json={"action": "stop", "set": "x", "part": "kernel"}, headers=PAGE)
    assert r.status == 200 and await r.json() == {"ok": False, "error": "unknown_part"}
    r = await c.post("/v1/system/action", json={"action": "stop", "set": "x", "part": 1}, headers=PAGE)
    assert r.status == 400


async def test_a_slow_package_list_is_503_too(world, aiohttp_client, monkeypatch):
    monkeypatch.setattr(sv, "ANSWER_S", 0.2)
    sat = world.sat(ALPHA)
    release = threading.Event()
    monkeypatch.setattr(world.ota, "put_packages", lambda *a: release.wait(10))
    c = await client(aiohttp_client, service(world))
    try:
        r = await c.put(f"/v1/system/packages?sat_id={ALPHA}", data=sat.snapshot(), headers=H)
        assert r.status == 503
    finally:
        release.set()


# ---- the two real parts

class TwoParts(World):
    """The real Lanes: apt is the false one, the Python part is the real box, `uv` and rules over a local PyPI."""

    def __init__(self, tmp, shop):
        self.shop, self.tmp_box = shop, tmp / "box"
        super().__init__(tmp)

    def start(self):
        lanes = {}
        shared = {"taken": lambda: ln.taken(lanes)}
        lanes["packages"] = self.lane(self.apt, others=lambda s: ln.others(lanes, "packages", s), **shared)
        limit = pypi.Limit(self.shop.page, self.shop.download, run=self.shop.run)
        flaws = pypi.PythonFlaws(limit.fetch, str(self.tmp_box / "flaws"))
        box = PythonBox(str(self.tmp_box), pypi.Index(limit.fetch, str(self.tmp_box / "index")), flaws, lambda: set(),
                        run=limit.run, clock=lambda: self.now, limit=limit)
        python = lanes["python"] = self.lane(box, (), others=lambda s: ln.others(lanes, "python", s), **shared)
        python.flaws, python._fetch = flaws, limit.download
        self.ota, self.store = ln.Lanes(lanes), lanes["packages"].store


@pytest.fixture
def shop(monkeypatch):
    shop = LocalPyPI(NOON)
    monkeypatch.setattr(pypi, "FILES", shop.url)
    yield shop
    shop.close()


def python_list(**libraries):
    return gzip.compress(json.dumps({"schema": 1, "python": "3.13", "platform": "aarch64",
                                     "packages": libraries}).encode(), mtime=0)


async def two_parts(tmp_path, shop, aiohttp_client):
    """An alpha and a stable satellite that told their libraries, and a Python set on offer to the alpha."""
    for version in ("1.0", "1.1"):
        shop.publish("alpha", version)
    world = TwoParts(tmp_path, shop)
    c = await client(aiohttp_client, service_of(world))
    listed = python_list(alpha="1.0")
    sats = {}
    for sat_id, channel, token in ((ALPHA, "alpha", "tok-alpha"), (OTHER, "stable", "tok-other")):
        sat = sats[sat_id] = Sat(world, sat_id, channel)

        async def ask(sat=sat, headers=bearer(token)):
            mine = {"set": sat.python_set, "sha256": hashlib.sha256(sat.listed).hexdigest(), "can_back": False}
            r = await c.post("/v1/system/status", json=sat.message(parts={"python": mine}), headers=headers)
            assert r.status == 200
            body = await r.json()
            return parse_offer(body) | {"reason": body["reason"]}

        sat.python_set, sat.listed, sat.ask = None, listed, ask
        assert (await ask())["send"] == ["packages", "python"]
        for part, raw in (("packages", sat.snapshot()), ("python", listed)):
            r = await c.put(f"/v1/system/packages?sat_id={sat_id}&part={part}", data=raw, headers=bearer(token))
            assert r.status == 200, await r.text()
        await ask()
    await asyncio.to_thread(world.ota.look)
    return world, c, sats[ALPHA], sats[OTHER]


def service_of(world):
    return make_service(lambda wake: world.ota)


@needs_uv
async def test_a_python_set_goes_from_the_list_to_stable(tmp_path, shop, aiohttp_client):
    world, c, alpha, stable = await two_parts(tmp_path, shop, aiohttp_client)
    offer = await alpha.ask()
    assert (offer["action"], offer["part"]) == ("install", "python")
    item, = offer["install"]
    assert (item["name"], item["version"], item["filename"]) == ("alpha", "1.1", "alpha-1.1-py3-none-any.whl")
    r = await c.get(item["url"], headers=H)
    assert r.status == 200 and hashlib.sha256(await r.read()).hexdigest() == item["sha256"]

    number = alpha.python_set = offer["set"]
    assert alpha.report("installed", number, part="python") == {"ok": True}
    alpha.listed = python_list(alpha="1.1")                # the new list, asked for and sent
    assert (await alpha.ask())["send"] == ["python"]
    r = await c.put(f"/v1/system/packages?sat_id={ALPHA}&part=python", data=alpha.listed, headers=H)
    assert r.status == 200, await r.text()
    assert (await stable.ask())["action"] == "none"       # not proven yet
    end = world.now + PROOF_S + STEP
    while world.now < end:
        world.now += STEP
        await alpha.ask()
    await asyncio.to_thread(world.ota.watch)
    view = await (await c.get("/v1/system/view", headers=PAGE)).json()
    assert [(s["number"], s["state"], s["part"]) for s in view["sets"]] == [(number, "stable", "python")]
    assert view["behind"] == []
    offer = await stable.ask()
    assert (offer["action"], offer["part"], offer["set"]) == ("install", "python", number)


@needs_uv
@pytest.mark.parametrize("part", ["packages", "python"])
async def test_a_file_is_only_for_the_satellite_of_its_offer(tmp_path, shop, aiohttp_client, part):
    world, c, alpha, _ = await two_parts(tmp_path, shop, aiohttp_client)
    if part == "packages":
        world.newer(tool="2.0")
        shop.publish("alpha", "1.1", yanked=True)      # no Python set in the way
        world.ota.lanes["python"].action("stop", world.ota.lanes["python"].store.numbers()[0])
        await asyncio.to_thread(world.ota.look)
    offer = await alpha.ask()
    assert (offer["action"], offer["part"]) == ("install", part)
    sha = offer["install"][0]["sha256"]
    assert (await c.get(f"/v1/system/file/{sha}?sat_id={ALPHA}", headers=H)).status == 200
    assert (await c.get(f"/v1/system/file/{sha}?sat_id={OTHER}", headers=bearer("tok-other"))).status == 404
    assert (await c.get(f"/v1/system/file/{sha}?sat_id={ALPHA}", headers=bearer("tok-other"))).status == 401


def test_build_fails_when_the_folders_cannot_be_made(tmp_path):
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError):
        sv.build(**parts(tmp_path, files=str(tmp_path / "file" / "files")))


async def test_a_damaged_state_shows_error(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "state.json").write_text("{")
    svc = make_service(lambda wake: sv.build(**parts(tmp_path, wake=wake)))
    assert svc.system is not None and svc.status_value() == "error"


# ---- what the agent tells the orchestrator

def ota_world(tmp_path, **kw):
    w = OtaWorld(tmp_path, [rel("v0.3.0")], **kw)
    w.orch.poll()
    w.orch.offer(SAT, "stable", "v0.2.0", 1, "L" * 64)
    return w


def test_busy_while_an_ota_is_ready_or_installing(tmp_path):
    w = ota_world(tmp_path)
    assert w.orch.busy(SAT) is True and w.orch.busy(None) is False and w.orch.busy("sat-ffffff") is False
    w.store.device(SAT)["installed"] = "v0.3.0"
    assert w.orch.busy(SAT) is False


@pytest.mark.parametrize("stopped", ["exhausted", "retry_later", "held", "auto_off"])
def test_a_stopped_ota_is_not_busy(tmp_path, stopped):
    w = ota_world(tmp_path)
    d = w.store.device(SAT)
    if stopped == "exhausted":
        d["attempts"] = retry.Attempts("v0.3.0", failures=5, exhausted=True).to_dict()
    elif stopped == "retry_later":
        d["attempts"] = retry.Attempts("v0.3.0", failures=1, next_at=w.now + 3600).to_dict()
    elif stopped == "held":     # the server does not run that release: the satellite waits for it
        w.store.data["server_ota"]["installed_tag"] = "v0.2.0"
        assert w.orch.offer(SAT, "stable", "v0.2.0", 1, "L" * 64)["reason"] == "waiting_server"
    else:
        w.orch.set_auto(False)
    assert w.orch.busy(SAT) is False
    if stopped != "held":       # the button starts it again
        w.orch.install(SAT)
        assert w.orch.busy(SAT) is True


def test_the_releases_in_use_are_what_the_satellites_have(tmp_path):
    w = ota_world(tmp_path)
    w.store.device(SAT).update(installed="v0.3.0", last_seen=w.now - 6 * 24 * 3600)
    # retired, or never seen: nobody deletes its record, and its release can be gone, which ends every test
    w.store.device("sat-eeeeee").update(installed="v0.0.1", last_seen=w.now - 8 * 24 * 3600)
    w.store.device("sat-ffffff")["installed"] = "v0.0.2"
    assert w.orch.releases_in_use() == {"v0.3.0": os.path.join(w.orch.root, "packages", "v0.3.0")}


def test_busy_while_the_server_changes(tmp_path):
    w = ota_world(tmp_path)
    w.store.device(SAT)["installed"] = "v0.3.0"
    w.store.data["server_ota"]["run"] = {"stage": "apply", "tag": "v0.3.0"}
    assert w.orch.busy(SAT) is True and w.orch.busy(None) is True and w.orch.busy("sat-ffffff") is True


def test_busy_for_the_vm_while_it_builds_an_image(tmp_path):
    w = ota_world(tmp_path)

    class Images:
        def building(self):
            return True
    w.orch.images = Images()
    assert w.orch.busy(None) is True
    w.store.device(SAT)["installed"] = "v0.3.0"
    assert w.orch.busy(SAT) is False    # nothing of this satellite changes


@pytest.mark.parametrize("state,unit,running", [("building", True, True), ("building", False, False),
                                                 ("ok", True, False)])
def test_asking_about_an_image_build_only_reads(tmp_path, monkeypatch, state, unit, running):
    """It is asked from a request: a hung share must not hang it, and it writes no state."""
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0 if unit else 3)
    images = im.ImageBuilder(str(tmp_path / "image.json"), str(tmp_path / "image.lock"), str(tmp_path / "share"),
                             str(tmp_path / "ota"), run=run)
    (tmp_path / "image.json").write_text(json.dumps({"status": state}))
    monkeypatch.setattr(im.glob, "glob", lambda *a: pytest.fail("looked at the share"))
    assert images.building() is running
    assert json.loads((tmp_path / "image.json").read_text()) == {"status": state}


def reminder_db(tmp_path, *jobs):
    path = str(tmp_path / "openclaw.sqlite")
    con = sqlite3.connect(path)
    con.execute("create table cron_jobs (job_id text, job_json text, state_json text)")
    for n, (to, at) in enumerate(jobs):
        job = {"enabled": True, "name": "x", "delivery": {"completionDestination": {"to": to}}}
        con.execute("insert into cron_jobs values (?, ?, ?)",
                    (str(n), json.dumps(job), json.dumps({"nextRunAtMs": at * 1000})))
    con.commit()
    con.close()
    return path


def test_next_reminder_is_the_earliest_of_the_house(tmp_path):
    now = int(time.time())
    db = reminder_db(tmp_path, ("http://host.invalid/reminder", now + 7200),
                     ("http://host.invalid/reminder?satellite=a", now + 600), ("telegram", now + 60))
    assert reminders.next_at(db) == now + 600


def test_no_reminder_or_no_database_is_none(tmp_path):
    assert reminders.next_at(reminder_db(tmp_path)) is None
    assert reminders.next_at(str(tmp_path / "missing.sqlite")) is None


def test_the_room_of_a_satellite(tmp_path):
    cache = tmp_path / "rooms.json"     # the bot's copy of the registry: only the room is used
    cache.write_text(json.dumps({ALPHA: {"comodo": " oficina "}, OTHER: {"comodo": ""}}))
    assert satellite_names.room(ALPHA, str(cache)) == "oficina"
    assert satellite_names.room(OTHER, str(cache)) is None
    assert satellite_names.room("sat-ffffff", str(cache)) is None
    assert satellite_names.room(ALPHA, str(tmp_path / "missing")) is None


def key_fingerprints(armored: str) -> list[str]:
    """The v4 fingerprints of the primary keys of an armored keyring (RFC 4880 §12.2), without gpg."""
    body = armored.split("-----BEGIN PGP PUBLIC KEY BLOCK-----")[1].split("-----END")[0]
    lines = body.strip("\n").split("\n")
    data = base64.b64decode("".join(x for x in lines[lines.index("") + 1:] if not x.startswith("=")))
    found, at = [], 0
    while at < len(data):
        head = data[at]
        if head & 0x40:     # new packet format
            tag, first = head & 0x3F, data[at + 1]
            if first < 192:
                length, skip = first, 2
            elif first < 224:
                length, skip = ((first - 192) << 8) + data[at + 2] + 192, 3
            else:
                length, skip = int.from_bytes(data[at + 2:at + 6], "big"), 6
        else:
            tag, size = (head >> 2) & 0x0F, 1 << (head & 3)
            length, skip = int.from_bytes(data[at + 1:at + 1 + size], "big"), 1 + size
        if tag == 6:
            packet = data[at + skip:at + skip + length]
            found.append(hashlib.sha1(b"\x99" + length.to_bytes(2, "big") + packet).hexdigest().upper())
        at += skip + length
    return found


def test_the_raspberry_pi_key_is_the_published_one():
    text = Path(sv.RASPBERRY_KEYRING).read_text(encoding="ascii")
    assert key_fingerprints(text) == ["CF8A1AF502A2AA2D763BAE7E82B129927FA3303E"]
    installed = "/opt/friday/agent/friday_server_agent/system_ota/" + Path(sv.RASPBERRY_KEYRING).name
    assert [i["target"] for i in third_party.load()
            if i["kind"] == "file" and installed in i["installs"]] == ["server"]


def test_the_status_sensor():
    d = next(d for d in collectors.capabilities(False) if d["key"] == sv.KEY)
    assert sv.KEY == "system_ota_status"
    assert (d["platform"], d["name"], d["icon"], d["category"]) == (
        "sensor", "System OTA status", "mdi:package-up", "diagnostic")
