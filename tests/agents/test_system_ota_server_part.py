"""The server in the System OTA (spec 2026-12-23 §5, §6, §9). The rules, the build steps, `uv`, the recipe of the image and
the state on the disk are real; docker, the installer and PyPI are local ones with invented versions."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from friday_agent_core.system_ota import DAY_S, FAULT_S, HELD_S, PROOF_S, number_key
from friday_server_agent.ota import notify as nt
from friday_server_agent.ota import server_install as si
from friday_server_agent.system_ota import lanes, pypi
from friday_server_agent.system_ota import server_build as sb
from friday_server_agent.system_ota import server_part as sp
from friday_server_agent.system_ota.store import SystemStore
from tests.agents.local_pypi import LocalPyPI
from tests.agents import test_ota_server_install as real
from tests.agents.test_system_ota_orchestrator import HOUR, NOON

pytestmark = pytest.mark.skipif(not shutil.which("uv"), reason="uv is not installed")

ROOT = Path(__file__).resolve().parents[2]
SHA, SHA2 = "a" * 40, "b" * 40
GATEWAY = {"httpfast": "1.0", "voicelib": "1.0", "codec": "1.0"}
AGENT = {"httpfast": "1.0", "uv": "1.0"}
GB = 1024 ** 3


class PowerCut(BaseException):
    pass


class House:
    """The VM: images, the container that runs, the installer, and what the owner gets."""

    def __init__(self, tmp, shop):
        self.tmp, self.shop, self.now = tmp, shop, NOON
        self.base, self.apt = "sha256:" + "1" * 64, {}
        self.images = {"v0.9.0": {"base": self.base, "libs": dict(GATEWAY), "apt": {}, "labels": {"sha": SHA}}}
        self.tag, self.release, self.sha, self.status = "v0.9.0", "v0.9.0", SHA, "running"
        self.lock = "".join(f"{n}=={v}\n" for n, v in AGENT.items())
        self.alpha, self.auto, self.busy, self.ota, self.satellites, self.reminder = True, True, False, False, False, None
        self.idle, self.sick, self.outcome, self.run_saved = True, set(), None, False
        self.switches, self.renewals, self.cmds, self.docker = [], [], [], {}
        self.answers, self.agent_answer, self.space = [], "installed", (30 * GB, 6 * GB)
        self.sent, self.bad_tests, self.first_only = [], {}, set()
        self.in_use, self.recipes = set(), []       # images that docker does not remove; what agent locks were tried
        self.installer = self
        self.start()

    def start(self):
        """The agent starts: only what is on the disk is left."""
        self.store = SystemStore(str(self.tmp / "root"), str(self.tmp / "files"), clock=lambda: self.now, part="server")
        folder = self.tmp / "pypi"
        self.part = sp.ServerPart(
            self.store, self.installer, self.shop.index(folder / "index"), self.shop.flaws(folder / "flaws"),
            alpha=lambda: self.alpha, auto=lambda: self.auto, taken=lambda: ["2026.01.01", *self.store.numbers()],
            ota_busy=lambda _: self.busy, ota_waits=lambda: self.ota, satellites_install=lambda: self.satellites,
            next_reminder_at=lambda: self.reminder, notifier=self, clock=lambda: self.now, run=self.run,
            solve=self.shop.run, free=lambda: self.space, pinned=lambda: {"voicelib", "uv"})

    # - the notifier -

    def queue(self, text, pushes, urgent=False):
        pushes.append({"at": 0, "text": text, "urgent": urgent})

    def flush(self, pushes):
        self.sent += [p["text"] for p in pushes]
        pushes.clear()

    # - the installer -

    def container(self):
        if self.status is None:
            return None
        labels = self.images[self.tag]["labels"]
        return {"status": self.status, "tag": self.tag, "release": self.release, "sha": self.sha,
                "set": labels.get("set")}

    def health(self):
        return None if self.run_saved or self.status != "running" else self.tag not in self.sick

    def pending(self):
        return self.run_saved

    def system_result(self):
        out, self.outcome = self.outcome, None
        return out

    def installed_lock(self):
        return self.lock.encode()

    def agent_lock(self):
        return hashlib.sha256(self.lock.encode()).hexdigest()

    def release_tree(self, dest, comp="container"):
        if comp == "voice-gateway":
            Path(dest, "voice_gateway").mkdir(parents=True)
            return dest
        shutil.copytree(ROOT / "server" / "image", f"{dest}/server/image")
        for name in ("voice_gateway/requirements.lock", "voice_gateway/requirements-ota.txt",
                     "agents/server/requirements.lock"):
            Path(dest, name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, Path(dest, name))
        return dest

    def switch_image(self, tag, number, manual=False, back=False):
        assert self.outcome is None, "a result that nobody read"
        self.switches.append((tag, number, manual, back))
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            if answer["result"] != "installed":
                return {"stage": "", "error": "", **answer}
        elif not self.idle and not manual:
            return {"result": "deferred", "stage": "heavy_idle", "error": ""}
        elif tag not in self.images:
            return {"result": "blocked", "stage": "image", "error": "the image is gone"}
        elif tag in self.sick and not (back and self.tag in self.sick):
            return {"result": "rolled_back", "stage": "health", "error": "container not healthy in 600s"}
        old, self.tag = self.tag, tag
        for t in [t for t in self.images if t not in (tag, old)]:
            del self.images[t]
        if tag in self.sick:
            return {"result": "failed", "stage": "health", "error": "container not healthy in 600s"}
        return {"result": "installed", "stage": "", "error": ""}

    def renew_agent(self, lock, number):
        assert self.outcome is None, "a result that nobody read"
        self.renewals.append((lock, number))
        if self.agent_answer == "installed":
            self.lock = lock
        self.outcome = {"result": self.agent_answer, "stage": "", "error": "", "number": number,
                        "component": "server-agent"}
        return {"result": "handed_off"}

    # - docker -

    def run(self, cmd, timeout, stop=None):
        self.cmds.append(cmd)
        out = self._run(cmd)
        rc, stdout, stderr = out if isinstance(out, tuple) else (0, out or "", "")
        return subprocess.CompletedProcess(cmd, rc, stdout, stderr)

    def _run(self, cmd):
        if cmd[0] == "env":
            done = subprocess.run(cmd, capture_output=True, text=True)
            return done.returncode, done.stdout, done.stderr
        if cmd[0] == "systemctl":
            return ""
        if cmd[0] == "systemd-run":
            if "install" in cmd:
                self.recipes.append(Path(cmd[-1]).read_text())
            return self.docker.get("agent pip" if "install" in cmd else "agent import" if "-c" in cmd else "", "")
        what = cmd[1]
        if what in self.docker:
            answer = self.docker[what]
            if isinstance(answer, BaseException):
                raise answer
            return answer
        if what == "buildx":
            return f"Name: x\nDigest: {self.base}\n"
        if what == "image":
            digest = cmd[3].partition("@")[2] or self.images[cmd[3].partition(":")[2]]["base"]
            return json.dumps([digest, "layer"] if "@" not in cmd[3] else [digest])
        if what == "images":
            return "\n".join(self.images)
        if what == "rmi" and cmd[2].partition(":")[2] in self.in_use:
            return 1, "", "Error: conflict: the image is being used by a container"
        if what == "rmi":
            self.images.pop(cmd[2].partition(":")[2], None)
        if what == "build":
            return self._build(cmd)
        if what == "run":
            return self._inside(cmd)
        return ""

    def _build(self, cmd):
        args = [cmd[i + 1] for i, word in enumerate(cmd) if word in ("--build-arg", "--label")]
        said = dict(a.split("=", 1) for a in args)
        lock = sb.pins(Path(cmd[-1], "requirements.lock").read_text())
        tag = cmd[cmd.index("-t") + 1].partition(":")[2]
        self.images[tag] = {"base": said["BASE"].partition("@")[2], "libs": lock, "apt": dict(self.apt),
                            "labels": {k.removeprefix("friday."): v for k, v in said.items() if "friday." in k}}

    def _inside(self, cmd):
        at = cmd.index("--entrypoint")
        image, args = self.images[cmd[at + 2].partition(":")[2]], [cmd[at + 1], *cmd[at + 3:]]
        if "check" in args:
            return self.docker.get("check", "")
        if "list" in args:
            return json.dumps([{"name": n, "version": v} for n, v in {**image["libs"], "pip": "27.0"}.items()])
        if args[0] == "sh":
            return "".join(f"Inst {n} [{image['apt'].get(n, '1.0')}] ({v} Debian-Security:13/stable-security [amd64])\n"
                           for n, v in self.apt.items() if image["apt"].get(n) != v)
        if args[0] == "bash":
            return self.docker.get(args[1].rsplit("/", 1)[-1], "")
        if "unittest" in args:
            only = args[args.index("-q") + 1:]
            bad = {t for name, tests in self.bad_tests.items() for t in tests
                   if (name in ("*", *(f"{n}=={v}" for n, v in image["libs"].items()))) and (not only or t in only)}
            bad |= self.first_only if not only else set()
            said = "".join(f"FAIL: {t.rsplit('.', 1)[-1]} ({t})\n" for t in sorted(bad)) + "Ran 9 tests in 1.0s\n"
            return (1 if bad else 0), "", said
        raise AssertionError(args)

    # - time -

    def later(self, seconds, step=None):
        """The minutes go by; a long time in steps of 5, the longest gap that still counts as proof."""
        step = step or (60 if seconds <= HOUR else 300)
        for _ in range(int(seconds // step)):
            self.now += step
            self.part.watch()

    def look(self):
        self.now = max(self.now, self.part._s["next_look"])
        self.part.look()
        return self.part._s["ready"]

    def cycle(self):
        """One look, and the minutes after it."""
        number = self.look()
        self.later(300)
        return number

    @property
    def builds(self):
        return [c for c in self.cmds if c[:2] == ["docker", "build"]]

    @property
    def state(self):
        return self.part.overall()


@pytest.fixture
def shop(monkeypatch):
    shop = LocalPyPI(NOON)
    monkeypatch.setattr(pypi, "FILES", shop.url)
    for name in ("httpfast", "voicelib", "codec", "uv"):
        shop.publish(name, "1.0", age=300)
    yield shop
    shop.close()


@pytest.fixture
def house(tmp_path, shop):
    h = House(tmp_path, shop)
    h.part.watch()
    h.part._s["changed_at"] = 0         # its release is there for longer than a day
    return h


def changes(house, number):
    return {(c["where"], c["name"]): (c["old"], c["new"]) for c in house.store.record(number)["changes"]}


# ---- the look, the build and its tests

def test_nothing_new_builds_nothing(house):
    assert house.look() is None
    assert not house.builds and house.state == "current" and not house.store.numbers()


def test_a_new_library_becomes_an_image_and_goes_in(house, shop):
    shop.publish("codec", "1.1")
    number = house.look()
    assert changes(house, number) == {("gateway", "codec"): ("1.0", "1.1")}
    assert house.state == "waiting" and house.part.entity()["latest"] == number
    house.later(60)
    assert house.tag == f"v0.9.0-s{number}" and house.images[house.tag]["libs"]["codec"] == "1.1"
    assert house.part.entity()["installed"] == number and house.state == "in_proof"
    assert house.switches == [(house.tag, number, False, False)] and not house.renewals


@pytest.mark.parametrize("what", ["base", "apt"])
def test_a_new_base_or_a_debian_package_is_a_change(house, what):
    house.idle = False              # ready, and not in service yet: the entity offers it
    if what == "base":
        house.base = "sha256:" + "2" * 64
    else:
        house.apt = {"libssl3": "3.1"}
    house.cycle()
    assert [n["where"] for n in house.part.entity()["notes"]] == ["image"]
    house.idle = True
    house.later(120)
    number = house.part._s["set"]
    assert len(house.builds) == 1 and number
    assert f"BASE=node:24-trixie-slim@{house.base}" in house.builds[0]
    house.now += DAY_S
    assert house.look() is None and len(house.builds) == 1       # the new image has it


def test_the_ota_items_keep_their_versions(house, shop):
    shop.publish("voicelib", "2.0")
    shop.publish("uv", "2.0")
    assert house.look() is None and not house.builds
    shop.publish("codec", "1.1")
    house.look()
    assert house.images["v0.9.0-s" + house.part._s["ready"]]["libs"]["voicelib"] == "1.0"


def test_a_version_waits_its_week_and_the_lock_has_the_file_that_waited(house, shop):
    shop.publish("codec", "1.1", age=3)
    assert house.look() is None
    name = shop.publish("codec", "1.2", age=8)
    lock = []
    build = house._build
    house._build = lambda cmd: lock.append(Path(cmd[-1], "requirements.lock").read_text()) or build(cmd)
    house.look()
    assert f"codec==1.2 --hash=sha256:{shop.files[name]['sha256']}\n" in lock[0]


def test_a_limit_of_an_extra_that_the_release_asks_for_counts(house, shop):
    """The installed list does not say the extras: without them pip refuses the lock in the build (rehearsal, 26/12)."""
    shop.publish("codec", "1.5")
    shop.publish("codec", "2.0")
    shop.requires["voicelib", "1.0"] = ["codec<2; extra == 'web'"]
    shop.publish("voicelib", "1.0", age=300)
    tree = house.release_tree

    def with_extra(dest, comp="container"):
        Path(tree(dest, comp), "voice_gateway", "requirements-ota.txt").write_text("# pins\nvoicelib[web]==1.0\n")
        return dest

    house.release_tree = with_extra
    assert changes(house, house.look()) == {("gateway", "codec"): ("1.0", "1.5")}


def test_the_labels_of_a_set_image(house, shop):
    shop.publish("codec", "1.1")
    number = house.look()
    labels = house.images[f"v0.9.0-s{number}"]["labels"]
    assert (labels["sha"], labels["release"], labels["set"]) == (SHA, "v0.9.0", number)
    assert re.fullmatch("[0-9a-f]{64}", labels["lock"])


def test_the_work_has_limits_and_no_network_in_the_tests(house, shop):
    shop.publish("codec", "1.1")
    house.look()
    build = house.builds[0]
    assert build[build.index("--cgroup-parent") + 1] == sb.SLICE
    limits = next(c for c in house.cmds if "set-property" in c)
    assert "MemoryMax=2G" in limits and "CPUQuota=100%" in limits
    runs = [c for c in house.cmds if c[:2] == ["docker", "run"]]
    assert all("--cgroup-parent" in c for c in runs)
    assert all("--init" in c for c in runs)         # else the first process does not hear a stop, and it takes 30 s
    assert [c for c in runs if "none" not in c] == [c for c in runs if "sh" in c]      # only apt has a network
    tests = next(c for c in runs if "unittest" in c)
    assert any(word.endswith("/gateway/voice_gateway:/w") for word in tests)       # the gateway that runs now
    assert not any("/srv/friday" in word for c in runs for word in c)


@pytest.mark.parametrize("trouble", ["build", "check", "test_openclaw_pin.sh", "test_python_version.sh", "gateway", "down"])
def test_a_build_or_a_test_that_fails_holds_the_set(house, shop, trouble):
    shop.publish("codec", "1.1")
    if trouble == "gateway":
        house.bad_tests = {"codec==1.1": {"test_audio.Codec.test_reads"}}
    elif trouble == "down":
        build = house._build
        house._build = lambda cmd: build(cmd) or house.images[cmd[cmd.index("-t") + 1][7:]]["libs"].update(voicelib="0.9")
    else:
        house.docker[trouble] = (1, "codec 1.1 requires other, which is not installed.\nFALHA - pin", "ERROR: bad wheel")
    assert house.look() is None
    number = house.store.numbers()[-1]
    assert house.state == "held" and house.part.sets()[0]["state"] == "failed"
    assert house.part.sets()[0]["held"][0]["name"] == "codec"
    assert f"v0.9.0-s{number}" not in house.images and not house.switches
    built = len(house.builds)
    house.docker, house.bad_tests, house.now = {}, {}, house.now + 3 * DAY_S
    house.look()
    assert len(house.builds) == built and house.store.numbers() == [number]


def test_a_newer_version_of_what_failed_is_tried(house, shop):
    shop.publish("codec", "1.1")
    house.bad_tests = {"codec==1.1": {"test_audio.Codec.test_reads"}}
    house.cycle()
    shop.publish("codec", "1.2")
    house.now += DAY_S
    assert changes(house, house.cycle()) == {("gateway", "codec"): ("1.0", "1.2")}
    assert house.tag != "v0.9.0" and not house.store.data["held"]


def test_what_failed_does_not_stop_another_library(house, shop):
    shop.publish("codec", "1.1")
    house.bad_tests = {"codec==1.1": {"test_audio.Codec.test_reads"}}
    house.cycle()
    shop.publish("httpfast", "1.1")
    house.now += DAY_S
    number = house.look()
    assert ("gateway", "httpfast") in changes(house, number) and ("gateway", "codec") not in changes(house, number)


def test_a_failure_that_is_there_today_or_only_once_is_not_of_the_set(house, shop):
    shop.publish("codec", "1.1")
    house.bad_tests = {"*": {"test_env.Env.test_needs_a_workspace"}}
    house.first_only = {"test_clock.Clock.test_is_fast"}
    assert house.look()


@pytest.mark.parametrize("trouble", [(1, "", "E: Temporary failure resolving 'deb.debian.org'"),
                                     (1, "", "process did not complete successfully: exit code: 137"),
                                     subprocess.TimeoutExpired("docker", 1)])
def test_no_answer_is_no_verdict_but_not_for_ever(house, shop, trouble):
    shop.publish("codec", "1.1")
    house.docker["build"] = trouble
    for _ in range(sp.TRIES):
        assert house.look() is None and not house.store.numbers() and not house.store.data["held"]
    assert house.part.blind
    house.look()
    assert len(house.store.numbers()) == 1 and house.state == "held"
    assert len(house.builds) == sp.TRIES


@pytest.mark.parametrize("said, verdict", [
    ("ERROR: Ignored async-timeout 5.1: it needs another version", True),
    ("ModuleNotFoundError: No module named 'codec'", True), ("npm error code ENOTFOUND", False),
    ("pip._vendor.urllib3.exceptions.ReadTimeoutError: Read timed out.", False),
    ("ConnectTimeoutError(<HTTPSConnection>)", False), ("Err:3 http://deb.debian.org Timeout was reached", False),
    ("failed to do request: dial tcp: i/o timeout", False), ("npm error code ETIMEDOUT", False)])
def test_the_name_of_a_library_is_no_network_error(house, shop, said, verdict):
    shop.publish("codec", "1.1")
    house.docker["build"] = (1, "", said)
    house.look()
    assert bool(house.store.data["held"]) == verdict


def test_an_agent_that_stops_ends_the_build(house, shop):
    """Else the look holds the end of the agent until systemd kills it. The clean-up can take minutes, so it waits too."""
    shop.publish("codec", "1.1")
    began, start = threading.Event(), house.run
    house.images["v0.9.0-s2026.01.01"] = house.images["v0.9.0"]
    after = []

    def run(cmd, timeout, stop):
        if cmd[:2] == ["docker", "build"]:
            began.set()
            return sb.run_docker(["sleep", "60"], 60, stop)
        if began.is_set():
            after.append(cmd)
        return start(cmd, timeout, stop)

    house.part._build._start = run
    look = threading.Thread(target=house.look)
    look.start()
    assert began.wait(60)
    house.part.close()
    look.join(20)
    assert not look.is_alive() and house.part._s["tries"] is None and not house.store.numbers()
    assert not [c for c in after if c[1] in ("images", "rmi", "builder")]
    builds = len(house.builds)
    house.part.look(full=True)          # one that starts now does nothing
    assert len(house.builds) == builds and not [c for c in after if c[1] == "buildx"]


@pytest.mark.parametrize("why", ["an ota", "no memory"])
@pytest.mark.parametrize("during", ["the build", "the tests of the agent"])
def test_an_ota_or_a_full_memory_ends_the_build_and_it_is_no_try(house, shop, during, why):
    shop.publish("httpfast", "1.1")
    began, start = threading.Event(), house.run

    def run(cmd, timeout, stop):
        if cmd[:2] == ["docker", "build"] or "install" in cmd and during != "the build":
            began.set()
            return sb.run_docker(["sleep", "60"], 60, stop)
        return start(cmd, timeout, stop)

    house.part._build._start = run
    now = time.monotonic()
    look = threading.Thread(target=house.look)
    look.start()
    assert began.wait(60)
    house.part.watch()
    assert look.is_alive()
    if why == "an ota":
        house.busy = True                           # or the image of a satellite
    else:
        house.space = (30 * GB, GB - 1)             # another program took it, and the VM has no swap
    house.part.watch()
    look.join(30)
    assert not look.is_alive() and time.monotonic() - now < 50
    s = house.part._s
    assert not house.store.numbers() and s["tries"] is None
    house.part._build._start, house.busy = start, False
    if why == "an ota":
        assert s["error"] is None and s["next_look"] == 0
    else:                                           # the build itself can be what takes it: told, and not again at once
        assert s["error"]["text"] == sb.NO_MEMORY and s["next_look"] >= house.now + HOUR
        house.space, house.now = (30 * GB, 6 * GB), house.now + DAY_S
    assert house.look()                             # now, not a day later


def test_a_build_that_stops_the_machine_is_counted(house, shop):
    shop.publish("codec", "1.1")
    house.docker["build"] = PowerCut()
    for _ in range(sp.TRIES):
        with pytest.raises(PowerCut):
            house.look()
        house.start()
    house.look()
    assert house.state == "held" and len(house.builds) == sp.TRIES


def test_no_build_with_less_than_10_gb_free(house, shop):
    shop.publish("codec", "1.1")
    house.space = (9 * GB, 6 * GB)
    assert house.look() is None and not house.builds
    house.now += DAY_S
    assert house.part.notices()[0]["detail"].startswith("disk: ")
    house.space = (30 * GB, 2 * GB)
    assert house.look() is None and not house.builds
    house.space = (30 * GB, 6 * GB)
    assert house.look() and not house.part.notices()


@pytest.mark.parametrize("name", ["busy", "ota", "run_saved"])
def test_no_look_while_an_ota_or_an_image_build_runs(house, shop, name):
    shop.publish("codec", "1.1")
    setattr(house, name, True)
    assert house.look() is None and not house.cmds
    setattr(house, name, False)
    assert house.look()


def test_a_version_for_an_older_python_holds_nothing_else(house, shop):
    """uv takes it, because it does not read the upper limit of `requires-python`; pip then refuses the whole image."""
    shop.publish("codec", "1.1", python=">=3.8,<3.11")
    shop.publish("httpfast", "1.1")
    house.look()
    assert {c["name"] for c in house.store.record(house.store.numbers()[-1])["changes"]} == {"httpfast"}


def test_a_set_that_a_release_took_away_is_not_told_as_in_proof(house, shop):
    shop.publish("codec", "1.1")
    first = house.cycle()
    assert [(s["number"], s["state"]) for s in house.part.sets()] == [(first, "in_proof")]
    house.images["v0.9.1"] = {**house.images["v0.9.0"], "labels": {"sha": SHA2}}
    house.tag, house.release, house.sha = "v0.9.1", "v0.9.1", SHA2
    house.part.watch()
    second = house.look()
    assert [(s["number"], s["state"]) for s in house.part.sets()] == [(second, "waiting"), (first, "replaced")]


def test_only_the_set_that_runs_is_told_as_in_proof(house, shop):
    shop.publish("codec", "1.1")
    first = house.cycle()
    house.now += DAY_S
    shop.publish("httpfast", "1.1")
    second = house.cycle()
    assert house.part._s["set"] == second and house.part._s["previous"]["set"] == first
    assert [(s["number"], s["state"]) for s in house.part.sets()] == [(second, "in_proof"), (first, "replaced")]


def test_the_newest_images_and_the_previous_one_stay(house, shop):
    house.alpha = False                       # ready sets wait, and a newer one takes the place of each
    for n in range(1, 4):
        shop.publish("codec", f"1.{n}")
        house.look()
        house.now += DAY_S
    ready = f"v0.9.0-s{house.part._s['ready']}"
    house.images["v0.8.0"] = house.images["v0.9.0"]
    house.look()
    assert set(house.images) == {"v0.8.0", "v0.9.0", ready}      # an image of a release is not ours
    assert any("prune" in c for c in house.cmds)


def test_an_image_that_somebody_uses_does_not_keep_the_others(house, shop):
    old = ["v0.9.0-s2026.01.02", "v0.9.0-s2026.01.03"]
    for tag in old:
        house.images[tag] = house.images["v0.9.0"]
    house.in_use = {old[0]}
    house.look()
    assert old[0] in house.images and old[1] not in house.images and any("prune" in c for c in house.cmds)


@pytest.mark.parametrize("guilty", ["gateway", "debian", "agent"])
def test_only_one_part_is_held_and_the_others_get_their_own_set(house, shop, guilty):
    """A security fix of Debian does not wait 14 days for a library."""
    house.apt = {"libssl3": "3.1"}
    shop.publish("codec", "1.1")
    if guilty == "agent":
        shop.publish("httpfast", "1.1")
        house.docker["agent import"] = (1, "", "Traceback\nModuleNotFoundError: No module named 'httpfast'")
    elif guilty == "gateway":
        house.bad_tests = {"codec==1.1": {"test_audio.Codec.test_reads"}}
    else:
        house.docker["test_python_version.sh"] = (1, "FALHA - python", "")
    assert house.look() is None
    assert set(house.store.data["held"]) == ({"agent httpfast"} if guilty == "agent" else {"gateway codec"})
    number = house.look()
    if guilty == "debian":
        assert number is None and set(house.store.data["held"]) == {"gateway codec", "image"}
        return
    places = {("image", "libssl3")} | ({("gateway", "codec"), ("gateway", "httpfast")} if guilty == "agent" else set())
    assert set(changes(house, number)) == places


def test_numbers_are_new_over_all_parts(house, shop):
    day = "2026.01.05"
    house.part._taken = lambda: [day, day + ".1", *house.store.numbers()]
    shop.publish("codec", "1.1")
    number = house.look()
    assert number_key(number) > number_key(day + ".1")


def test_the_record_has_no_secret_and_no_path_of_the_vm(house, shop):
    shop.publish("codec", "1.1")
    house.docker["build"] = (1, "", f"#9 1.2 ERROR: cannot read {house.tmp}/files/lanes/server/work/context/x")
    house.look()
    text = json.dumps(house.store.record(house.store.numbers()[0])) + json.dumps(house.part.view())
    assert str(house.tmp) not in text and "/srv/" not in text and "(file)" in text


# ---- when it goes in

def test_it_waits_30_min_without_use(house, shop):
    shop.publish("codec", "1.1")
    house.idle = False
    house.cycle()
    assert house.tag == "v0.9.0" and house.part.target()["reason"] == "heavy_idle"
    house.idle = True
    house.later(60)
    assert house.tag != "v0.9.0"


@pytest.mark.parametrize("name, reason", [("busy", "ota"), ("ota", "ota"), ("satellites", "satellite")])
def test_no_change_while_a_satellite_installs_or_an_ota_waits(house, shop, name, reason):
    shop.publish("codec", "1.1")
    house.look()
    setattr(house, name, True)
    house.later(300)
    assert not house.switches and house.part.target()["reason"] == reason
    setattr(house, name, False)
    house.later(60)
    assert len(house.switches) == 1


def test_no_change_with_a_reminder_in_the_next_hour(house, shop):
    shop.publish("codec", "1.1")
    house.look()
    house.reminder = house.now + 1800
    house.later(600)
    assert not house.switches
    house.later(1500)
    assert len(house.switches) == 1


def test_one_change_a_day(house, shop):
    shop.publish("codec", "1.1")
    house.cycle()
    shop.publish("codec", "1.2")
    house.now += 2 * HOUR
    house.part.look(full=True)
    house.later(HOUR)
    assert len(house.switches) == 1 and house.part.target()["reason"] == "daily_limit"
    house.later(DAY_S)
    assert len(house.switches) == 2


def ota(house, release="v0.9.1", sha=SHA2):
    """An OTA brings another release, with the libraries of the one before."""
    house.images[release] = {"base": house.base, "libs": dict(GATEWAY), "apt": {}, "labels": {"sha": sha}}
    house.tag, house.release, house.sha = release, release, sha


@pytest.mark.parametrize("first", [True, False])
def test_a_set_waits_a_day_after_a_release(tmp_path, shop, first):
    """Two new images in one night: nobody could say which one a fault is of."""
    house = House(tmp_path, shop)
    if not first:
        house.part.watch()
        house.now += 3 * DAY_S
        ota(house)
    shop.publish("codec", "1.1")
    assert house.look()
    house.later(20 * HOUR)
    assert not house.switches and house.part.target()["reason"] == "daily_limit"
    house.later(5 * HOUR)
    assert len(house.switches) == 1 and not house.sent


@pytest.mark.parametrize("why", ["severe", "pressed"])
def test_a_severe_set_and_a_press_do_not_wait_after_a_release(tmp_path, shop, monkeypatch, why):
    house = House(tmp_path, shop)
    if why == "severe":
        monkeypatch.setattr(house.part.flaws, "classify", lambda c: (True, True, ["CVE-2026-0007"]))
    shop.publish("codec", "1.1")
    house.look()
    if why == "pressed":
        assert house.part.action("install") == {"ok": True}
    house.later(60)
    assert len(house.switches) == 1


def test_a_severe_flaw_ignores_the_daily_limit(house, shop, monkeypatch):
    shop.publish("codec", "1.1")
    house.cycle()
    monkeypatch.setattr(house.part.flaws, "classify", lambda c: (True, True, ["CVE-2026-0007"]))
    shop.publish("codec", "1.2")
    house.now += 2 * HOUR
    house.part.look(full=True)
    house.later(60)
    assert len(house.switches) == 2 and house.store.record(house.part._s["set"])["severe"]


def test_with_no_alpha_it_waits_for_the_button(house, shop):
    house.alpha = False
    shop.publish("codec", "1.1")
    number = house.cycle()
    assert not house.switches and house.state == "no_alpha" and house.part.sets()[0]["can_promote"]
    assert house.part.entity()["latest"] == "base"
    house.later(5 * DAY_S, step=HOUR)
    assert not house.sent                       # it is the owner's decision, so nothing is stuck
    assert house.part.action("promote", number) == {"ok": True}
    house.later(60)
    assert len(house.switches) == 1 and not house.part.sets()[0]["can_promote"]


def test_a_severe_set_with_no_alpha_is_told_once(house, shop, monkeypatch):
    monkeypatch.setattr(house.part.flaws, "classify", lambda c: (True, True, ["CVE-2026-0007"]))
    house.alpha = False
    shop.publish("codec", "1.1")
    number = house.cycle()
    assert house.sent == [nt.format_system_severe_no_alpha(number)]


def test_without_automatic_updates_it_waits_for_install(house, shop):
    house.auto, house.idle = False, False
    shop.publish("codec", "1.1")
    number = house.cycle()
    assert not house.switches and house.part.entity()["latest"] == number
    assert house.part.action("install") == {"ok": True}
    house.later(60)
    assert house.switches == [(f"v0.9.0-s{number}", number, True, False)]
    assert house.part.action("install") == {"ok": False, "error": "nothing_to_install"}


def test_a_stop_holds_it_until_resume(house, shop):
    shop.publish("codec", "1.1")
    number = house.look()
    house.part.action("stop", number)
    house.later(300)
    assert not house.switches and house.part.sets()[0]["state"] == "stopped" and house.state == "held"
    house.part.action("resume", number)
    house.later(60)
    assert len(house.switches) == 1


@pytest.mark.parametrize("ota", [False, True])
def test_a_stopped_set_stays_until_the_owner_says_so(house, shop, ota):
    """Else the look of the next day made the same set again, and it went in."""
    shop.publish("codec", "1.1")
    first = house.look()
    house.part.action("stop", first)
    shop.publish("codec", "1.2")
    if ota:                                         # its image is of the release before: this one must be made again
        house.images["v0.9.1"] = {**house.images["v0.9.0"], "labels": {"sha": SHA2}}
        house.tag, house.release, house.sha = "v0.9.1", "v0.9.1", SHA2
    for _ in range(3):
        house.now += DAY_S
        house.cycle()
        house.part.look(full=True)
    last = house.part._s["ready"]
    assert not house.switches and (last == first) != ota and len(house.store.numbers()) == 1 + ota
    assert house.state == "held" and house.part.target()["held"] == [first] and house.part.entity()["latest"] == "base"
    assert {s["stopped_by"] for s in house.part.sets()} == {first} and not house.sent
    assert house.part.action("promote", last) == {"ok": False, "error": "stopped"}
    house.part.action("resume", first)
    house.later(120)
    assert house.part._s["set"] == last


# ---- the end of a change

@pytest.mark.parametrize("answer", [
    {"result": "deferred", "stage": s} for s in ("busy", "busy_run", "unread_result", "pending_run", "self_update")
] + [{"result": "blocked", "stage": "snapshot", "error": "refused"},
     {"result": "blocked", "stage": "preflight", "error": "container not healthy"}])
def test_deferred_and_blocked_hold_nothing(house, shop, answer):
    shop.publish("codec", "1.1")
    house.answers = [answer]
    number = house.look()
    house.later(60)
    assert not house.store.data["held"] and house.part._s["ready"] == number and house.state == "waiting"
    house.later(HOUR)
    assert house.part._s["set"] == number


def test_blocked_by_proxmox_is_told_once_and_asks_once_an_hour(house, shop):
    shop.publish("codec", "1.1")
    house.answers = [{"result": "blocked", "stage": "snapshot", "error": f"try {n}"} for n in range(9)]
    house.look()
    house.later(3 * HOUR)
    assert len(house.switches) == 3 and len(house.sent) == 1 and "Proxmox" in house.sent[0]


def test_a_failed_set_is_not_built_again_with_the_same_versions(house, shop):
    shop.publish("codec", "1.1")
    number = house.look()
    house.sick = {f"v0.9.0-s{number}"}
    house.later(60)
    assert house.tag == "v0.9.0" and house.state == "held"
    assert len(house.sent) == 1 and "voltou atrás" in house.sent[0] and "satélite" not in house.sent[0]
    for _ in range(5):
        house.now += DAY_S
        house.cycle()
    assert len(house.switches) == 1 and len(house.builds) == 1


def test_debian_packages_that_failed_wait_for_other_ones(house, shop):
    house.apt = {"libssl3": "3.1"}
    house.answers = [{"result": "rolled_back", "stage": "health", "error": "x"}]
    house.cycle()
    shop.publish("codec", "1.1")            # an image with it would bring the same packages again
    house.now += DAY_S
    house.cycle()
    assert len(house.builds) == 1
    house.apt = {"libssl3": "3.2"}
    house.now += DAY_S
    house.cycle()
    assert len(house.builds) == 2 and house.tag != "v0.9.0"


def test_what_is_held_is_told_after_14_days_and_tried_again(house, shop):
    shop.publish("codec", "1.1")
    house.answers = [{"result": "rolled_back", "stage": "health", "error": "x"}]
    house.cycle()
    house.sent.clear()
    house.later(HELD_S, step=HOUR)
    assert len(house.sent) == 1 and "14 dias" in house.sent[0]
    house.cycle()
    assert house.tag != "v0.9.0"


def test_two_interrupted_hold_the_set(house, shop):
    shop.publish("codec", "1.1")
    house.answers = [{"result": "rolled_back", "stage": "interrupted"}] * 2
    number = house.cycle()
    assert house.part._s["ready"] == number and not house.store.data["held"] and len(house.switches) == 1
    house.later(DAY_S + HOUR, step=600)
    assert len(house.switches) == 2 and house.state == "held"


def test_a_way_back_that_failed_is_urgent(house, shop):
    shop.publish("codec", "1.1")
    house.answers = [{"result": "failed", "stage": "rollback", "error": "could not revert"}]
    urgent = []
    queue = house.queue
    house.queue = lambda text, pushes, urgent_=False, **kw: urgent.append(kw) or queue(text, pushes)
    house.part.notifier = house
    house.cycle()
    assert urgent == [{"urgent": True}] and "fora do ar" in house.sent[0]


@pytest.mark.parametrize("came", ["installed", "rolled_back", "cut before it began", "cut after it ended"])
def test_a_result_is_read_before_a_new_run(house, shop, came):
    shop.publish("codec", "1.1")
    number = house.look()
    house.answers = [PowerCut()]
    with pytest.raises(PowerCut):
        house.later(60)
    if came in ("installed", "cut after it ended"):
        house.tag = f"v0.9.0-s{number}"
    house.run_saved = "cut" not in came
    house.start()
    if house.run_saved:
        house.later(300)
        assert house.part._s["step"]              # the installer has not said yet what became of it
    house.run_saved = False
    if "cut" not in came:
        house.outcome = {"result": came, "stage": "" if came == "installed" else "health", "error": "", "number": number}
    house.part.watch()
    assert house.part._s["set"] == (number if came in ("installed", "cut after it ended") else None)
    assert bool(house.store.data["held"]) == (came == "rolled_back")
    assert (house.part._s["ready"] == number) == (came == "cut before it began")
    assert len(house.switches) == 1


def test_an_image_that_is_gone_is_made_again(house, shop):
    shop.publish("codec", "1.1")
    house.idle = False
    first = house.cycle()
    del house.images[f"v0.9.0-s{first}"]
    house.idle = True
    house.later(60)
    assert house.tag == "v0.9.0" and not house.store.data["held"]
    second = house.cycle()
    assert second != first and house.tag == f"v0.9.0-s{second}"


# ---- the proof and the way back

def test_48_h_of_health_is_its_proof(house, shop):
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.later(PROOF_S - HOUR)
    assert house.state == "in_proof" and house.part.target()["proof"]["total_s"] == PROOF_S
    house.later(2 * HOUR)
    assert house.state == "current" and house.part.sets()[0]["state"] == "stable"
    assert house.part._s["set"] == number and house.part.target()["can_go_back"]


def test_the_time_without_an_answer_is_no_proof_and_no_fault(house, shop):
    shop.publish("codec", "1.1")
    house.cycle()
    before = house.part.target()["proof"]["done_s"]
    house.health = lambda: None
    house.later(6 * HOUR)
    assert house.part.target()["proof"]["done_s"] == before and len(house.switches) == 1


def test_a_fault_in_the_proof_goes_back_once(house, shop):
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.sick = {house.tag}
    house.later(FAULT_S - 60)
    assert len(house.switches) == 1
    house.later(300)
    assert house.switches[1:] == [("v0.9.0", number, True, True)] and house.tag == "v0.9.0"
    assert house.state == "held" and house.part.sets()[0]["state"] == "failed" and len(house.sent) == 1
    house.now += DAY_S
    house.cycle()
    assert len(house.builds) == 1


def test_a_change_that_was_blocked_does_not_hold_back_the_way_back(house, shop, monkeypatch):
    """A severe set was ready when the container fell down: its hour of rest is not for the way back."""
    shop.publish("codec", "1.1")
    house.cycle()
    monkeypatch.setattr(house.part.flaws, "classify", lambda c: (True, True, ["CVE-2026-0007"]))
    shop.publish("codec", "1.2")
    house.part.look(full=True)
    house.sick, house.answers = {house.tag}, [{"result": "blocked", "stage": "preflight", "error": "container not healthy"}]
    house.later(FAULT_S + 60)
    assert len(house.switches) == 3 and house.switches[-1][3] and house.tag == "v0.9.0"


@pytest.mark.parametrize("before", [60, FAULT_S - 60, FAULT_S + 60])
def test_a_container_that_the_owner_stopped_is_not_started(house, shop, before):
    """`docker stop friday`: the watch can still see it not ready, one time or for minutes."""
    shop.publish("codec", "1.1")
    house.cycle()
    house.sick = {house.tag}
    house.answers = [{"result": "deferred", "stage": "busy"}] * 9        # with a way back that already waits, too
    house.later(before)
    asked, house.status = len(house.switches), "exited"
    house.later(3 * FAULT_S)
    assert len(house.switches) == asked and house.part._s["go_back"] is None
    assert house.part.target()["can_go_back"]


def test_a_short_fault_or_one_after_the_proof_changes_nothing(house, shop):
    shop.publish("codec", "1.1")
    house.cycle()
    house.sick = {house.tag}
    house.later(300)
    house.sick = set()
    house.later(PROOF_S + HOUR)
    house.sick = {house.tag}
    house.later(DAY_S, step=300)
    assert len(house.switches) == 1


def test_a_fault_that_stays_is_not_of_the_set(house, shop):
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.sick = {house.tag, "v0.9.0"}
    house.later(FAULT_S + 300)
    assert house.tag == "v0.9.0" and not house.store.data["held"] and house.part._s["ready"] == number
    assert house.state == "error" and house.sent == [nt.format_system_server_fault_stays(number)]
    # it was in the server and is not now: it waits to go in again, and the page offers Stop
    assert [s["state"] for s in house.part.sets() if s["number"] == number] == ["waiting"]
    house.later(HOUR)
    assert len(house.switches) == 2               # it does not go to and fro
    house.sick = set()
    house.later(DAY_S)
    assert house.part._s["set"] == number         # back in its proof
    assert house.part.sets()[0]["state"] == "in_proof"


def test_a_set_that_is_not_guilty_two_times_waits_for_the_owner(house, shop):
    """The machine has a fault that comes and goes: the set must not go in and out for ever."""
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.sick = {house.tag, "v0.9.0"}
    house.later(FAULT_S + 300)
    house.sick = set()
    house.now += DAY_S
    house.later(300)
    assert house.part._s["set"] == number           # its second and last try
    shop.publish("httpfast", "1.1")
    house.part.look(full=True)
    other = house.part._s["ready"]
    assert other not in (None, number)
    house.sick = {house.tag, "v0.9.0"}
    house.later(FAULT_S + 300)
    house.sick = set()
    house.later(5 * DAY_S, step=300)
    house.cycle()
    assert len(house.switches) == 4 and house.tag == "v0.9.0" and house.part._s["ready"] == number
    assert house.sent == [nt.format_system_server_fault_stays(number), nt.format_system_server_fault_stays(number, True)]
    house.part.action("resume", number)
    house.later(120)
    assert house.part._s["set"] == number
    assert ("gateway", "httpfast") in changes(house, house.look())       # the other one is not forgotten


@pytest.mark.parametrize("why", ["owner", "fault"])
@pytest.mark.parametrize("where", ["before", "after"])
def test_a_cut_during_the_way_back(house, shop, why, where):
    """`before` the container changed, or `after`: the agent stopped, and nobody wrote the end of it."""
    shop.publish("codec", "1.1")
    number = house.cycle()

    def cut_back():
        house.answers = [PowerCut()]
        with pytest.raises(PowerCut):
            house.later(FAULT_S + 120)
        if where == "after":
            house.tag = "v0.9.0"
        house.start()

    if why == "owner":
        house.part.action("go_back")
    else:
        house.sick = {house.tag}
    cut_back()
    if where == "after":
        house.part.watch()
        assert house.part._s["set"] is None and house.state == "held" and len(house.switches) == 2
        return
    cut_back()
    house.later(HOUR)
    assert len(house.switches) == 3 and house.part._s["set"] == number and len(house.sent) == 1
    assert house.part.action("go_back") == {"ok": True}      # it was never tried: the button stays
    house.later(60)
    assert house.tag == "v0.9.0" and house.state == "held"


def test_go_back_uses_the_previous_image(house, shop):
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.later(PROOF_S + HOUR, step=300)
    assert house.part.action("go_back", number) == {"ok": True}
    assert house.part.action("go_back", number) == {"ok": False, "error": "cannot_go_back"}
    house.later(60)
    assert house.tag == "v0.9.0" and house.switches[-1] == ("v0.9.0", number, True, True)
    assert house.part.entity()["installed"] == "base" and house.part.sets()[0]["held"][0]["reason"] == "owner"
    house.later(HELD_S + DAY_S, step=HOUR)
    house.cycle()
    assert len(house.builds) == 1 and not house.sent       # his decision has no end, and nobody has to tell him
    shop.publish("codec", "1.2")
    house.now += DAY_S
    house.cycle()
    assert house.tag != "v0.9.0"


def test_go_back_while_an_image_is_built_wins(house, shop):
    shop.publish("codec", "1.1")
    house.cycle()
    shop.publish("httpfast", "1.1")
    house.now += DAY_S
    inside = house._inside

    def pressed(cmd):           # in the last test, so that nothing else can stop the new set
        out = inside(cmd)
        if "unittest" in cmd:
            assert house.part.action("go_back") == {"ok": True}
            house.part.watch()
        return out

    house._inside = pressed
    assert house.look() is None and house.tag == "v0.9.0"
    assert house.part._s["error"]["text"] == "the server changed during the build"
    assert len(house.store.numbers()) == 1         # what was built has the versions that went back


def test_after_an_ota_the_set_is_made_again(house, shop):
    shop.publish("codec", "1.1")
    first = house.cycle()
    house.images["v0.9.1"] = {"base": house.base, "libs": dict(GATEWAY), "apt": {}, "labels": {"sha": SHA2}}
    house.tag, house.release, house.sha = "v0.9.1", "v0.9.1", SHA2
    house.later(60)
    assert house.part._s["set"] is None and not house.part.target()["can_go_back"]
    second = house.look()                          # now, not a day later
    assert second != first and f"v0.9.1-s{second}" in house.images
    house.later(DAY_S + HOUR, step=600)
    assert house.tag == f"v0.9.1-s{second}"


def test_an_ota_during_the_wait_drops_the_set_of_the_old_release(house, shop):
    shop.publish("codec", "1.1")
    house.idle = False
    house.cycle()
    house.images["v0.9.1"] = {"base": house.base, "libs": dict(GATEWAY, codec="1.1"), "apt": {}, "labels": {"sha": SHA2}}
    house.tag, house.release, house.sha, house.idle = "v0.9.1", "v0.9.1", SHA2, True
    house.switches.clear()
    house.later(600)
    assert not house.switches and house.look() is None


def test_docker_that_does_not_answer_changes_nothing(house, shop):
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.status = None
    house.later(600)
    house.status = "running"
    house.later(60)
    assert house.part._s["set"] == number and house.part._s["previous"]


# ---- the libraries of the agent

def agent_restarts(house):
    house.start()
    house.part.watch()


def test_the_agent_changes_after_the_container(house, shop):
    shop.publish("httpfast", "1.1")
    number = house.look()
    assert changes(house, number) == {("gateway", "httpfast"): ("1.0", "1.1"), ("agent", "httpfast"): ("1.0", "1.1")}
    house.now += 60
    house.part.watch()
    assert house.tag == f"v0.9.0-s{number}" and not house.renewals
    house.now += 60
    house.satellites = True
    house.part.watch()
    assert not house.renewals                      # no change while a satellite installs
    house.satellites = False
    house.part.watch()
    assert len(house.renewals) == 1 and "httpfast==1.1 --hash=sha256:" in house.renewals[0][0]
    agent_restarts(house)
    assert house.part._s["agent"] is None and house.state == "in_proof" and not house.sent
    house.now += DAY_S
    assert house.look() is None and len(house.renewals) == 1


def test_the_agent_set_is_resolved_with_its_own_floor(house, shop):
    house.lock = "httpfast==1.1\nuv==1.0\n"          # newer than in the gateway
    shop.publish("httpfast", "1.1")
    assert changes(house, house.look()) == {("gateway", "httpfast"): ("1.0", "1.1")}


def test_uv_itself_is_never_changed_by_a_set(house, shop):
    shop.publish("uv", "2.0")
    shop.publish("httpfast", "1.1")
    house.cycle()
    assert "uv==1.0 " in house.renewals[0][0]


def test_a_set_with_libraries_for_the_agent_only_makes_no_image(house, shop):
    house.images["v0.9.0"]["libs"]["httpfast"] = "1.1"
    shop.publish("httpfast", "1.1")
    house.look()
    house.later(120)
    agent_restarts(house)
    assert not house.builds and not house.switches and len(house.renewals) == 1
    assert house.part.entity()["installed"] == house.store.numbers()[-1]


def test_the_libraries_of_the_agent_are_tried_before_the_set_is_ready(house, shop):
    shop.publish("httpfast", "1.1")
    house.look()
    assert len(house.recipes) == 1 and "httpfast==1.1 --hash=sha256:" in house.recipes[0]
    mine = [c for c in house.cmds if c[0] == "systemd-run"]
    assert mine and all(c[c.index("--slice") + 1] == sb.SLICE for c in mine)
    assert house.cmds.index(mine[-1]) < house.cmds.index(house.builds[0])       # the short one first
    assert not Path(house.store.files, "work").exists()


def test_the_import_check_of_the_agent_passes_with_our_real_code():
    """The house above has a false `python -c`. A module that loads only in another container failed each set."""
    root = Path(__file__).resolve().parents[2] / "agents"
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": f"{root}/server:{root}/common", "PYTHONDONTWRITEBYTECODE": "1",
           "ORT_DISABLE_TELEMETRY": "1"}
    out = subprocess.run([sys.executable, "-c", sb.IMPORT_AGENT], capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-600:]


def test_a_download_that_fails_for_the_agent_is_no_verdict(house, shop):
    shop.publish("httpfast", "1.1")
    house.docker["agent pip"] = (1, "", "ReadTimeoutError: Read timed out.")
    assert house.look() is None and not house.store.data["held"] and house.part._s["error"]


@pytest.mark.parametrize("when", ["before it changed", "in the way back"])
def test_an_ota_of_the_agent_only_keeps_its_libraries(house, shop, when):
    """The container has the same release, so only the lock says it: the lock of the set is older than that agent."""
    shop.publish("httpfast", "1.1")
    house.look()
    house.now += 60
    house.part.watch()                              # the container has the set, and the agent is next
    if when == "in the way back":
        house.part.watch()
        agent_restarts(house)
        house.part.action("go_back")
        house.part.watch()
    renewals = len(house.renewals)
    house.lock = "httpfast==1.0\nneedful==3.0\nuv==1.0\n"
    house.later(300)
    assert len(house.renewals) == renewals and "needful" in house.lock and house.part._s["agent"] is None
    assert not house.sent and house.part._s["next_look"] == 0
    shop.publish("needful", "3.0", age=300)
    if when == "before it changed":
        assert changes(house, house.look()) == {("agent", "httpfast"): ("1.0", "1.1")}


def test_a_set_that_was_only_for_the_old_agent_leaves(house, shop):
    house.images["v0.9.0"]["libs"]["httpfast"] = "1.1"
    shop.publish("httpfast", "1.1")
    house.look()
    house.part.watch()
    house.lock = "httpfast==1.1\nuv==1.0\nneedful==3.0\n"
    house.part.watch()
    assert not house.renewals and house.part.entity()["installed"] == "base"


def test_an_ota_that_takes_the_libraries_of_the_agent_away_gets_them_again(house, shop):
    """Only the agent changed, so the container says the same as before; its lock says what the agent lost."""
    house.images["v0.9.0"]["libs"]["httpfast"] = "1.1"
    shop.publish("httpfast", "1.1")
    first = house.cycle()
    agent_restarts(house)
    assert "httpfast==1.1" in house.lock
    house.lock = "httpfast==1.0\nneedful==3.0\nuv==1.0\n"
    shop.publish("needful", "3.0", age=300)
    second = house.cycle()
    agent_restarts(house)
    assert second != first and "httpfast==1.1" in house.lock and "needful==3.0" in house.lock


def test_an_agent_that_left_no_copy_of_its_lock_still_changes(house, shop):
    shop.publish("httpfast", "1.1")
    house.look()
    house.agent_lock = lambda: ""
    house.later(120)
    assert len(house.renewals) == 1


def test_the_proof_begins_when_the_agent_has_its_libraries(house, shop):
    shop.publish("httpfast", "1.1")
    house.look()
    house.satellites = False
    house.now += 60
    house.part.watch()
    house.satellites = True
    house.later(PROOF_S + HOUR, step=300)
    assert not house.renewals and house.part._proof(house.part._s["set"]).healthy_s == 0
    house.sick = {house.tag}                        # a fault still counts
    house.later(FAULT_S + 120)
    assert house.tag == "v0.9.0"


def test_a_set_for_the_agent_waits_for_the_proof_of_the_image(house, shop):
    """Else it takes the place of the way back to the image before."""
    house.images["v0.9.0"]["libs"]["httpfast"] = "1.1"
    shop.publish("httpfast", "1.1", age=6)          # the agent can have it tomorrow
    shop.publish("codec", "1.1")
    first = house.cycle()
    house.now += DAY_S
    second = house.cycle()
    assert second != first and house.part.target()["reason"] == "proof" and house.part._s["set"] == first
    house.sick = {house.tag}
    house.later(FAULT_S + 300)
    assert house.tag == "v0.9.0" and not house.renewals


def test_no_space_for_the_copy_of_the_agent_waits_and_is_told_once(house, shop):
    shop.publish("httpfast", "1.1")
    renew = house.renew_agent
    house.renew_agent = lambda lock, number: {"result": "blocked", "stage": "disk", "error": "less than 2 GB free"}
    number = house.cycle()
    house.later(3 * HOUR)
    assert house.sent == [nt.format_blocked(f"do sistema {number}", "disk", [])] and "disco" in house.sent[0]
    assert not house.store.data["held"] and house.part.target()["reason"] == "disk"
    house.renew_agent = renew
    house.later(HOUR + 60)
    assert len(house.renewals) == 1


def test_an_agent_that_goes_back_holds_only_its_libraries(house, shop):
    shop.publish("httpfast", "1.1")
    house.agent_answer = "rolled_back"
    number = house.cycle()
    agent_restarts(house)
    assert house.tag == f"v0.9.0-s{number}" and list(house.store.data["held"]) == ["agent httpfast"]
    assert len(house.renewals) == 1 and len(house.sent) == 1
    house.now += DAY_S
    house.cycle()
    assert len(house.renewals) == 1


def test_an_agent_with_other_libraries_than_the_set_is_a_failure(house, shop):
    shop.publish("httpfast", "1.1")
    renew, before = house.renew_agent, house.lock
    house.renew_agent = lambda lock, number: renew(before, number)
    house.cycle()
    assert list(house.store.data["held"]) == ["agent httpfast"]


@pytest.mark.parametrize("stage, back", [("health", True), ("rollback", False)])
def test_an_agent_that_did_not_come_back_is_not_told_as_back(house, shop, stage, back):
    shop.publish("httpfast", "1.1")
    urgent, queue, renew = [], house.queue, house.renew_agent
    house.queue = lambda text, pushes, urgent_=False, **kw: urgent.append(kw.get("urgent", urgent_)) or queue(text, pushes)

    def fails(lock, number):
        out = renew(lock, number)
        house.outcome.update(result="rolled_back" if back else "failed", stage=stage)
        return out

    house.renew_agent, house.agent_answer = fails, "failed"
    house.cycle()
    assert len(house.sent) == 1 and ("como antes" in house.sent[0]) is back and urgent == [not back]


@pytest.mark.parametrize("again", ["installed", "rolled_back"])
def test_libraries_of_the_agent_that_do_not_install_are_tried_again(house, shop, again):
    """They were tested, so it can be that PyPI did not answer. That passes in an hour, and a second time counts."""
    shop.publish("httpfast", "1.1")
    renew = house.renew_agent

    def no_answer(lock, number):
        out = renew(lock, number)
        if house.outcome["result"] == "rolled_back":
            house.outcome["stage"] = "install"
        return out

    house.renew_agent, house.agent_answer = no_answer, "rolled_back"
    house.cycle()
    assert len(house.renewals) == 1 and not house.store.data["held"] and not house.sent
    house.agent_answer = again
    house.later(1800)
    assert len(house.renewals) == 1
    house.later(HOUR)
    assert len(house.renewals) == 2 and house.part._s["agent"] is None
    assert list(house.store.data["held"]) == ([] if again == "installed" else ["agent httpfast"])
    assert len(house.sent) == (again != "installed")


def test_go_back_gives_the_agent_its_old_libraries_too(house, shop):
    before = house.lock
    shop.publish("httpfast", "1.1")
    house.cycle()
    agent_restarts(house)
    house.part.action("go_back")
    house.later(120)
    agent_restarts(house)
    assert house.tag == "v0.9.0" and house.lock == before and house.part._s["agent"] is None
    house.now += DAY_S
    assert house.look() is None


@pytest.mark.parametrize(("answer", "told"), [("installed", "installed"), ("rolled_back", "went_back"), ("failed", "failed")])
def test_the_old_libraries_of_the_agent_are_no_installation_of_the_set(house, shop, answer, told):
    """The history must tell the way back of the agent from the set that comes in."""
    shop.publish("httpfast", "1.1")
    number = house.cycle()
    agent_restarts(house)
    house.part.action("go_back")
    house.agent_answer, held = answer, {}
    house.later(120)
    held.update(house.store.data["held"])
    agent_restarts(house)
    agent = [(e["set"], e["result"]) for e in house.part.view()["history"] if e["stage"] == "agent_back"]
    assert agent == [(number, told)] and house.part._s["agent"] is None
    assert [e["result"] for e in house.part.view()["history"] if e["stage"] == "agent"] == ["installed"]     # it came in
    assert house.store.data["held"] == held                 # nothing more is held for it


# ---- the page

def test_the_page_shows_the_server_as_a_lane(house, shop):
    shop.publish("codec", "1.1")
    house.cycle()
    view = house.part.view()
    assert set(view) == {"targets", "sets", "history", "audit", "notices"}
    assert set(view["targets"][0]) >= set(lanes._IN_PART) - {"part"}
    assert view["history"][0]["part"] == "server" and view["history"][0]["sat_id"] == "server"
    assert json.loads(json.dumps(view)) == view


@pytest.mark.parametrize("why", ["heavy_idle", "busy", "ota", "satellite", "reminder", "held", "proof", "disk"])
def test_each_wait_is_told_in_words(why):
    assert f"Motivo: {why}." not in nt.format_system_server_stuck(3, why)


def test_a_wait_without_an_end_is_told_once(house, shop):
    shop.publish("codec", "1.1")
    house.idle = False
    house.cycle()
    house.later(5 * DAY_S, step=600)
    assert len(house.sent) == 1 and "30 minutos sem uso" in house.sent[0]
    assert house.part.notices()[0]["kind"] == "no_safe_moment"


def test_a_look_that_never_works_is_told(house, shop):
    house.docker["buildx"] = (1, "", "ERROR: no such host")
    for _ in range(20):
        house.look()
        house.part.watch()
    assert len(house.sent) == 1 and "3 dias" in house.sent[0] and house.part.blind


def test_a_fix_that_another_library_keeps_out_is_named(house, shop):
    shop.requires["voicelib", "1.0"] = ["codec<1.5"]
    shop.publish("voicelib", "1.0", age=300)
    shop.flaw("codec", ["1.0", "1.1"], "1.5")
    shop.publish("codec", "1.1")
    shop.publish("codec", "1.5")
    number = house.look()
    assert house.part.sets()[0]["blocked"] == [{"name": "codec", "reason": "fix 1.5 blocked by voicelib"}]
    assert changes(house, number) == {("gateway", "codec"): ("1.0", "1.1")}


@pytest.mark.parametrize("where", ["container", "health"])
@pytest.mark.parametrize("ended", [True, False])
def test_a_change_while_the_look_asks_docker_keeps_its_way_back(house, shop, where, ended):
    """Two threads ask what runs. What the slow one read is old when a change began, or ended, meanwhile."""
    shop.publish("codec", "1.1")
    number = house.look()
    real = getattr(house, where)

    def slow():
        answer = real()
        delattr(house, where)
        if ended:
            house.part._start_switch(number)
        else:
            house.part._begin({"what": "switch", "number": number, "tag": f"v0.9.0-s{number}"})
            house.tag = f"v0.9.0-s{number}"
            answer = real()
        return answer

    setattr(house, where, slow)
    before = json.loads(json.dumps(house.part._s))
    house.part._observe()
    s = house.part._s
    if ended:
        assert (s["set"], s["tag"], s["previous"]) == (number, house.tag, {"tag": "v0.9.0", "set": None})
    else:
        assert {**s, "step": None} == before


def test_a_set_put_in_by_hand_is_not_ready_any_more(house, shop):
    house.alpha = False
    shop.publish("codec", "1.1")
    number = house.cycle()
    house.tag = f"v0.9.0-s{number}"
    house.later(60)
    assert house.part._s["set"] == number and house.part._s["ready"] is None and house.state == "in_proof"


# ---- with the real installer

class RealWorld(real.World):
    """The labels are those of the image that runs, as docker gives them."""
    house = None

    @property
    def set_label(self):
        return self.house.images[self.image[7:]]["labels"].get("set", "") if self.house else ""

    @set_label.setter
    def set_label(self, value):
        pass


@pytest.mark.parametrize("step", ["snapshot", "switch", "health", "end", None])
def test_a_power_cut_at_any_point_ends_in_a_set_that_runs(house, shop, tmp_path, step):
    (tmp_path / "w").mkdir()
    w = RealWorld(tmp_path / "w")
    house.images = {"v0.1.0": house.images["v0.9.0"]}
    w.house, w.now = house, house.now
    Path(w.paths["lock:server-agent"]).write_text(house.lock)

    def agent():
        """The program starts: the OTA thread first looks for a run that was left."""
        w.inst = si.ServerInstaller(w.store, real.Repo(()), w.snaps, lambda: "tok", run=w.run, http=w.http,
                                    log_tail=lambda: "", clock=lambda: w.now, sleep=lambda s: None, paths=w.paths)
        w.inst.release_tree = house.release_tree
        house.installer = w.inst
        house.start()

    def minutes(seconds):
        step = 60 if seconds <= HOUR else 300
        for _ in range(int(seconds // step)):
            house.now = w.now = house.now + step
            w.write_activity()
            w.inst.sample_idle()
            w.inst.recover()
            house.part.watch()

    def cut(*args, **kw):
        raise real.PowerCut

    agent()
    minutes(60)
    house.part._s["changed_at"] = 0
    shop.publish("codec", "1.1")
    number = house.look()
    w.now = house.now
    if step:
        on, name = {"snapshot": (w.snaps, "create"), "switch": (w.inst, "_compose_up"), "health": (w.inst, "healthy"),
                    "end": (w.inst, "_end_system_run")}[step]
        setattr(on, name, cut)
        with pytest.raises(real.PowerCut):
            minutes(HOUR)
        delattr(on, name)
        real.rebooted(w, json.loads(Path(w.store.path).read_text()))
        agent()
        minutes(HOUR)
        if step in ("snapshot", "switch"):          # else the new image works, and nobody undoes it
            assert w.image == "friday:v0.1.0" and house.part._s["ready"] == number and house.part._s["strikes"] == 1
            minutes(DAY_S)
    else:
        minutes(HOUR)
    assert w.image == f"friday:v0.1.0-s{number}" and house.part._s["set"] == number
    assert "rollback" not in [c[0] for c in w.snaps.calls] and not house.sent


def test_the_agent_is_replaced_for_real(house, shop, tmp_path):
    (tmp_path / "w").mkdir()
    w = RealWorld(tmp_path / "w", changed=())
    house.images["v0.9.0"]["libs"]["httpfast"] = "1.1"
    house.images = {"v0.1.0": house.images["v0.9.0"]}
    w.house, w.now = house, house.now
    Path(w.paths["lock:server-agent"]).write_text(house.lock)
    w.inst.release_tree, w.inst._clock = house.release_tree, lambda: house.now
    house.installer = w.inst
    house.start()
    house.part.watch()
    house.part._s["changed_at"] = 0
    shop.publish("httpfast", "1.1")
    number = house.look()
    w.now = house.now
    w.write_activity()
    for _ in range(2):
        house.part.watch()
    new = Path(w.paths["root"], "self", "new", "agents", "server", "requirements.lock").read_text()
    assert "httpfast==1.1 --hash" in new and house.part._s["step"]["what"] == "agent"
    # self_update.sh installed it, and the new agent starts
    Path(w.paths["lock:server-agent"]).write_text(new)
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.1.0", "result": "installed", "stage": ""}')
    house.start()
    assert w.inst.absorb_self_result() is None and w.inst.recover() is None
    house.part.watch()
    assert house.part._s["set"] == number and house.part._s["agent"] is None and not house.sent
