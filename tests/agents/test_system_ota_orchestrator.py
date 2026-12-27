"""System OTA orchestrator (spec 2026-12-23 §5, §7, §12, §13) with the real store, rules, freeze and Notifier. apt, the
flaw lists, the downloads and the clock are false."""
import base64
import datetime as dt
import gzip
import hashlib
import http.server
import json
import os
import re
import shutil
import threading
from zoneinfo import ZoneInfo

import pytest

from friday_agent_core.system_ota import DAY_S, parse_offer
from friday_server_agent.ota import notify as nt
from friday_server_agent.system_ota import orchestrator as orc
from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import python_tests as pt
from friday_server_agent.system_ota import web
from friday_server_agent.system_ota.store import SystemStore

SP = ZoneInfo("America/Sao_Paulo")
NOON = dt.datetime(2026, 11, 10, 12, 0, tzinfo=SP).timestamp()
HOUR = 3600
STEP = 290          # between two reports, under the 5 minutes that the proof accepts
BASE = {"libthing1": "1.0", "tool": "1.0", "dpkg-repack": "1.0"}
ROOMS = {"sat-alpha": "oficina", "sat-stable": "varanda", "sat-other": "sótão"}


def content(name, version):
    return f"{name}={version}".encode()


def candidate(name, old, new, deps=()):
    data = content(name, new)
    depends = f"Depends: {', '.join(f'{d} (>= 1)' for d in deps)}\n" if deps else ""
    stanza = f"Package: {name}\nVersion: {new}\n{depends}SHA256: {hashlib.sha256(data).hexdigest()}\nSize: {len(data)}"
    return pk.Candidate(name, old, new, hashlib.sha256(data).hexdigest(), len(data), "", False, stanza,
                        f"http://deb.debian.org/debian/pool/{name}_{new}.deb", name, new, old)


class Apt(pk.AptBox):
    """An apt that upgrades everything installed to the newest upstream version and adds what is required. What the
    rules ask without apt (the package list, the versions, the freeze) is the real box."""

    def __init__(self):
        self.upstream = dict(BASE)
        self.deps, self.errors, self.broken, self.reboot, self.plans = {}, [], set(), False, 0

    def refresh(self, snap):
        return list(self.errors)

    def _changes(self, snap, available, held, required):
        installed = pk.installed_packages(snap.status)
        return [candidate(n, installed.get(n, ""), v, self.deps.get(n, ())) for n, v in sorted(available.items())
                if installed.get(n) != v and (n in installed or n in required) and n not in held]

    def candidates(self, snap, held, required=()):
        if self.broken & set(pk.installed_packages(snap.status)):
            raise pk.AptError("apt-get failed")
        return self._changes(snap, self.upstream, held, required)

    def _frozen(self, set_dir):
        with open(os.path.join(set_dir, "Packages"), encoding="utf-8") as f:
            return dict(re.findall(r"(?m)^Package: (\S+)\nVersion: (\S+)", f.read()))

    def plan(self, snap, set_dir, held, required):
        self.plans += 1
        return pk.Plan(install=self._changes(snap, self._frozen(set_dir), held, required), reboot=self.reboot)

    def bootstrap(self, snap, set_dir):
        return pk.Plan(install=[candidate("dpkg-repack", "", self._frozen(set_dir)["dpkg-repack"])])


class Flaws:
    def __init__(self):
        self.security, self.severe, self.sources = set(), set(), None

    def refresh(self, sources):
        self.sources = sources

    def classify(self, c):
        return c.name in self.security or c.name in self.severe, c.name in self.severe, []


class Sat:
    def __init__(self, world, sat_id, channel, installed=None, model="Pi Test", board="board-a"):
        self.world, self.id, self.channel = world, sat_id, channel
        self.installed = dict(BASE if installed is None else installed)
        self.set, self.health, self.boot, self.installing = None, "ok", "boot-1", False
        self.model, self.board, self.reports = model, board, 0

    def snapshot(self):
        status = "".join(f"Package: {n}\nStatus: install ok installed\nVersion: {v}\n\n"
                         for n, v in sorted(self.installed.items()))
        sources = {"debian.list": "deb http://deb.debian.org/debian trixie main\n"}
        return gzip.compress(json.dumps({"status": status, "extended_states": "", "sources": sources, "keyrings": {},
                                         "files": []}).encode(), mtime=0)

    def message(self, **extra):
        return {"sat_id": self.id, "channel": self.channel, "set": self.set,
                "packages_sha256": hashlib.sha256(self.snapshot()).hexdigest(), "board": self.board,
                "model": self.model, "health": self.health, "installing": self.installing,
                "booted_at_boot_id": self.boot, **extra}

    def status(self, **extra):
        offer = self.world.ota.status(self.message(**extra))
        if offer["reason"] == "send_packages":
            self.world.ota.put_packages(self.id, self.snapshot())
            offer = self.world.ota.status(self.message(**extra))
        return parse_offer(offer) | {"reason": offer["reason"]}

    def report(self, result, number, error=None, rid=None, stage="health", part="packages"):
        self.reports += 1
        return self.world.ota.report({"id": rid or f"{self.id}-{self.reports}", "sat_id": self.id, "set": number,
                                      "part": part, "result": result, "stage": stage, "error": error})

    def apply(self, offer):
        """Installs what was offered and tells the VM."""
        assert offer["action"] == "install", offer
        for item in offer["install"]:
            self.installed[item["name"]] = item["version"]
        if offer["kind"] == "set":
            self.set = offer["set"]
        self.report("installed", offer["set"])
        return self.status()

    def go_back(self, before, previous):
        self.installed, self.set = dict(before), previous
        self.report("went_back", None)


class World:
    def __init__(self, tmp):
        self.now, self.sent, self.auto, self.reminder, self.busy = NOON, [], True, None, set()
        self.rooms, self.debian = dict(ROOMS), "trixie"
        self.apt, self.flaws, self.tmp = Apt(), Flaws(), tmp
        self.start()

    def start(self):
        """The agent starts, or starts again from what is on disk."""
        self.ota = self.lane(self.apt)
        self.store = self.ota.store

    def lane(self, box, required=("dpkg-repack",), **shared):
        """The real rules around one box."""
        store = SystemStore(str(self.tmp / "state"), str(self.tmp / "files"), clock=lambda: self.now, part=box.part)
        run = lambda cmd, **kw: (self.sent.append(cmd[-1]), type("R", (), {"returncode": 0})())[1]
        return orc.SystemOta(
            store, box, self.flaws, nt.Notifier("1", run=run, clock=lambda: self.now, tz=SP),
            auto_install=lambda: self.auto, next_reminder_at=lambda: self.reminder, room_of=self.rooms.get,
            required_for=lambda board: list(required), ota_busy=lambda sat: sat in self.busy,
            clock=lambda: self.now, fetch=self.fetch,
            page=lambda url: f"Origin: Debian\nSuite: stable\nCodename: {self.debian}\n".encode(), **shared)

    def fetch(self, url, path, max_bytes=None):
        name, version = url.rsplit("/", 1)[1][:-4].split("_")
        with open(path, "wb") as f:
            f.write(content(name, version))

    def sat(self, sat_id="sat-alpha", channel="alpha", **kw):
        sat = Sat(self, sat_id, channel, **kw)
        sat.status()
        return sat

    def newer(self, **versions):
        self.apt.upstream.update({n.replace("_", "-"): v for n, v in versions.items()})

    def close(self):
        before = self.store.numbers()
        self.ota.look()
        new = [n for n in self.store.numbers() if n not in before]
        return new[0] if new else None

    def stay(self, seconds, *sats):
        """Time passes and the satellites report: a longer silence is not time of a fault or of a proof."""
        end = self.now + seconds
        while self.now < end:
            self.now = min(end, self.now + STEP)
            for sat in sats:
                sat.status()

    def pass_time(self, seconds, *sats):
        self.stay(seconds, *sats)
        self.ota.watch()

    def held(self):
        return {n for n, h in self.store.data["held"].items() if not h.get("over")}

    def failed(self, number):
        return self.store.data["proofs"][number]["failed"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def pair(world, **upstream):
    """An alpha and a stable satellite, and one closed set."""
    alpha, stable = world.sat(), world.sat("sat-stable", "stable")
    world.newer(**(upstream or {"tool": "2.0"}))
    return alpha, stable, world.close()


def names(offer):
    return [i["name"] for i in offer["install"]]


def texts(world, part):
    return [t for t in world.sent if part in t]


# ---- closing sets

def test_what_fails_the_test_of_a_set_is_held_and_the_rest_closes_again(world):
    alpha = world.sat()
    world.apt.check = lambda record, set_dir, snaps: {"tool": "program tests"} if "tool" in record["index"] else {}
    world.newer(tool="2.0", libthing1="2.0")
    assert world.close() is None and world.held() == {"tool"}
    assert world.close() and names(alpha.status()) == ["libthing1"]


@pytest.mark.parametrize("error", [pt.NoVerdict, pt.Stopped])
def test_a_set_without_a_verdict_does_not_open(world, error):
    world.sat()
    world.newer(tool="2.0")

    def check(record, set_dir, snaps):
        raise error("no answer")

    world.apt.check = check
    assert world.close() is None and world.store.numbers() == [] and world.held() == set()
    del world.apt.check
    assert world.close()

def test_nothing_new_closes_no_set(world):
    world.sat()
    assert world.close() is None and world.store.numbers() == []


def test_two_changes_in_one_day_give_two_numbers(world):
    alpha = world.sat()
    world.newer(tool="2.0")
    first = world.close()
    assert world.close() is None          # the same changes close no second set
    world.newer(libthing1="2.0")
    second = world.close()
    assert second == f"{first}.1"
    assert names(alpha.status()) == ["libthing1", "tool"]


def test_apt_that_fails_for_one_satellite_does_not_stop_the_others(world):
    world.sat()
    world.sat("sat-other", "stable", installed={**BASE, "poison": "1"})
    world.apt.broken = {"poison"}
    world.newer(tool="2.0")
    assert world.close()
    world.pass_time(DAY_S + 60)
    for sat_id in ("sat-alpha", "sat-other"):     # both still seen
        world.store.data["devices"][sat_id]["last_seen"] = world.now
    notices = [n for n in world.ota.view()["notices"] if n["kind"] == "source_error"]
    assert [n["sat_id"] for n in notices] == ["sat-other"] and "apt" in notices[0]["detail"]


def test_dropped_packages_are_shown_as_blocked_and_close_no_second_set(world, monkeypatch):
    world.sat()
    world.newer(tool="2.0", libthing1="2.0")
    real = pk.freeze
    monkeypatch.setattr(pk, "freeze", lambda found, *a: real([c for c in found if c.name != "tool"], *a)
                        and None or [("tool", "not downloaded")])
    number = world.close()
    shown = world.ota.view()["sets"][0]
    assert shown["number"] == number and [c["name"] for c in shown["changes"]] == ["libthing1"]
    assert shown["blocked"] == [{"name": "tool", "reason": "not downloaded"}]
    assert world.close() is None


# ---- alpha, proof, stable

def test_same_set_goes_from_alpha_to_stable_after_48_h(world):
    alpha, stable, number = pair(world)
    offered = alpha.status()
    assert offered["set"] == number and offered["kind"] == "set"
    alpha.apply(offered)
    world.pass_time(47 * HOUR, alpha, stable)
    assert stable.status()["action"] == "none" and world.ota.overall() == "in_proof"
    world.pass_time(2 * HOUR, alpha, stable)
    later = stable.status()
    assert later["set"] == number
    assert [i["sha256"] for i in later["install"]] == [i["sha256"] for i in offered["install"]]
    path = world.ota.package_file("sat-stable", later["install"][0]["sha256"])
    assert path and open(path, "rb").read() == content("tool", "2.0")
    assert world.ota.package_file("sat-stable", "0" * 64) is None


def test_the_time_of_a_satellite_that_is_off_or_unhealthy_proves_nothing(world):
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    world.now += 50 * HOUR
    alpha.status()
    assert stable.status()["action"] == "none"


def test_any_healthy_alpha_on_the_set_counts(world):
    alpha, stable, number = pair(world)
    second = world.sat("sat-other", "alpha")
    alpha.apply(alpha.status())
    second.apply(second.status())
    second.health = "microphone silent"
    for _ in range(3):
        world.now += STEP
        alpha.status()
        second.status()
    assert world.store.data["proofs"][number]["healthy_s"] >= 2 * STEP


def test_first_offer_is_a_bootstrap_when_dpkg_repack_is_missing(world):
    alpha = world.sat(installed={"tool": "1.0", "libthing1": "1.0"})
    world.newer(tool="2.0")
    number = world.close()
    offer = alpha.status()
    assert offer["kind"] == "bootstrap" and names(offer) == ["dpkg-repack"] and offer["remove"] == []
    alpha.apply(offer)
    assert alpha.set is None and world.store.data["devices"]["sat-alpha"]["set"] is None
    assert world.store.data["proofs"][number]["started_at"] is None
    assert world.store.data["devices"]["sat-alpha"]["history"] == []
    normal = alpha.status()
    assert normal["kind"] == "set" and names(normal) == ["tool"]
    alpha.apply(normal)
    # the page must not say two times that the same set was installed
    assert [(e["set"], e["stage"]) for e in world.ota.view()["history"] if e["result"] == "installed"] == [
        (number, "health"), (number, "bootstrap")]


def test_first_offer_brings_the_other_missing_packages_with_the_normal_set(world):
    world.ota._required = lambda board: ["dpkg-repack", "extra-tool"]
    world.apt.upstream["extra-tool"] = "1.0"
    alpha = world.sat(installed={"tool": "1.0", "libthing1": "1.0"})
    world.close()
    offer = alpha.status()
    assert names(offer) == ["dpkg-repack"]
    alpha.apply(offer)
    world.close()
    assert names(alpha.status()) == ["extra-tool"]


# ---- the order of the offer

def test_reminder_in_the_next_hour_waits(world):
    alpha, _, _ = pair(world)
    world.reminder = world.now + 600
    offer = alpha.status()
    assert offer["action"] == "install" and 590 <= offer["not_before"] <= 601
    world.ota.install("sat-alpha")
    assert alpha.status()["not_before"] > 0          # a manual request keeps this rule
    world.reminder = world.now + 2 * HOUR
    assert alpha.status()["not_before"] == 0


def test_ota_ready_goes_first(world):
    alpha, _, _ = pair(world)
    world.busy = {"sat-alpha"}
    assert alpha.status()["reason"] == "ota"
    world.busy = set()
    assert alpha.status()["action"] == "install"


def test_no_apt_work_while_the_vm_installs_or_builds(world):
    alpha = world.sat()
    world.newer(tool="2.0")
    world.busy = {None}
    assert world.close() is None


def test_automatic_updates_off_offers_only_by_hand(world):
    alpha, _, number = pair(world)
    world.auto = False
    assert alpha.status()["reason"] == "auto_off"
    world.ota.install("sat-alpha")
    offer = alpha.status()
    assert offer["set"] == number and offer["manual"] is True


def test_two_installations_a_day_unless_severe_or_by_hand(world):
    alpha = world.sat()
    for version in ("2.0", "3.0"):
        world.newer(tool=version)
        world.close()
        alpha.apply(alpha.status())
    world.newer(tool="4.0")
    world.close()
    assert alpha.status()["reason"] == "daily_limit"
    world.ota.install("sat-alpha")
    assert alpha.status()["action"] == "install"
    world.store.data["devices"]["sat-alpha"]["install_requested"] = False
    world.flaws.severe = {"libthing1"}
    world.newer(libthing1="2.0")
    world.close()
    assert alpha.status()["action"] == "install"


def test_installing_and_unknown_satellites_get_nothing(world):
    alpha, _, _ = pair(world)
    alpha.installing = True
    assert alpha.status()["reason"] == "installing"
    new = Sat(world, "sat-other", "stable")
    assert world.ota.status(new.message())["reason"] == "send_packages"


def test_bad_package_list_changes_nothing(world):
    alpha = world.sat()
    before = world.store.read_snapshot("sat-alpha")
    with pytest.raises(ValueError):
        world.ota.put_packages("sat-alpha", b"not gzip")
    with pytest.raises(ValueError):
        world.ota.put_packages("../x", alpha.snapshot())
    assert world.store.read_snapshot("sat-alpha") == before


# ---- failures

def test_failure_in_alpha_holds_for_all_and_splits(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    before = dict(alpha.installed)
    offer = alpha.status()
    alpha.installed.update(tool="2.0", libthing1="2.0")
    alpha.go_back(before, None)
    world.ota.watch()                                # sends the Telegram queue
    assert texts(world, "falhou") == [
        f"F.R.I.D.A.Y.: a atualização do sistema {number} em oficina falhou (health) e voltou atrás. "
        "O satélite continua funcionando."]
    assert stable.status()["action"] == "none" and alpha.status()["action"] == "none"
    first = world.close()
    assert first
    one = names(alpha.status())
    assert len(one) == 1 and first != number
    alpha.apply(alpha.status())
    world.pass_time(49 * HOUR, alpha, stable)
    assert names(stable.status()) == one             # the good group goes on to stable
    second = world.close()
    other = names(alpha.status())
    assert second and len(other) == 1 and other != one and set(one + other) == {"tool", "libthing1"}
    assert offer["set"] == number


def test_a_try_whose_download_fails_is_tried_again(world):
    alpha, _, number = pair(world, tool="2.0", libthing1="2.0")
    alpha.status()
    alpha.report("went_back", number, "x")
    alpha.status()
    good = world.ota._fetch

    def down(url, path, max_bytes=None):
        raise OSError("down")

    for name in os.listdir(world.store.pool):
        os.remove(os.path.join(world.store.pool, name))
    world.ota._fetch = down
    assert world.close() is None
    world.ota._fetch = good
    assert world.close() and len(names(alpha.status())) == 1
    assert world.store.data["search"]["tries"] == 1 and len(world.store.data["search"]["queue"]) == 1


def test_failure_of_one_package_holds_it(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("went_back", number, "wake words")
    assert world.held() == {"tool"} and world.ota.overall() == "held"
    assert world.close() is None
    world.newer(tool="3.0")                          # a newer version ends the hold
    assert world.close() and world.held() == set()


def test_failure_in_stable_holds_only_there(world):
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    world.pass_time(49 * HOUR, alpha, stable)
    stable.status()
    stable.report("went_back", number, "network")
    world.ota.watch()
    assert stable.status()["action"] == "none"
    assert world.held() == set() and world.store.data["search"] is None
    assert not world.store.data["proofs"][number]["failed"]
    assert len(texts(world, "em varanda falhou (network)")) == 1
    third = world.sat("sat-other", "stable")
    assert third.status()["set"] == number
    world.ota.install("sat-stable")                  # the button tries again
    assert stable.status()["set"] == number


def test_way_back_that_fails_is_urgent(world):
    alpha, _, number = pair(world)
    alpha.status()
    world.now = NOON + 11 * HOUR                     # 23:00
    alpha.report("failed", number, "boom")
    world.ota.watch()
    assert texts(world, "não consegue funcionar") == [
        f"F.R.I.D.A.Y.: oficina não consegue funcionar depois da atualização do sistema {number}, "
        "e a volta também falhou."]
    assert world.ota.overall() == "error"


def test_refused_holds_nothing_and_is_tried_again_later(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("refused", number, "no space")
    assert world.sent == [] and world.held() == set() and world.store.data["search"] is None
    assert not world.store.data["proofs"][number]["failed"]
    assert world.store.data["devices"]["sat-alpha"]["history"] == []
    assert alpha.status()["reason"] == "refused"
    world.now += HOUR
    assert alpha.status()["set"] == number


def test_three_refusals_in_a_row_are_a_notice(world):
    alpha, _, number = pair(world)
    kinds = lambda: [n for n in world.ota.view()["notices"] if n["kind"] == "refused"]
    for _ in range(3):
        assert not kinds()
        world.now += HOUR
        alpha.status()
        alpha.report("refused", number, "low voltage")
    alpha.status()
    assert [(n["sat_id"], n["detail"]) for n in kinds()] == [("sat-alpha", "low voltage")]
    world.now += HOUR
    alpha.apply(alpha.status())
    assert not kinds()


def test_a_manual_request_survives_a_refusal(world):
    alpha, _, number = pair(world)
    world.auto = False
    world.ota.install("sat-alpha")
    alpha.status()
    alpha.report("refused", number, "busy")
    world.ota.install("sat-alpha")
    assert alpha.status()["manual"] is True


def test_the_same_file_from_two_satellites_reaches_freeze_twice(world, monkeypatch):
    world.sat()
    world.sat("sat-stable", "stable")
    world.newer(tool="2.0")
    seen, real = [], pk.freeze
    monkeypatch.setattr(pk, "freeze", lambda found, *a: seen.extend(found) or real(found, *a))
    number = world.close()
    assert len(seen) == 2 and len(world.store.record(number)["changes"]) == 1


def test_six_tries_then_held_and_one_telegram(world):
    many = {f"pkg{i:03}": "1.0" for i in range(100)}
    world.apt.upstream.update(many)
    alpha = world.sat(installed={**BASE, **many})
    world.apt.upstream.update({n: "2.0" for n in many})
    number = world.close()
    before = dict(alpha.installed)
    for _ in range(7):                               # the first set and six tries
        offer = alpha.status()
        assert offer["action"] == "install", (offer["reason"], _, world.store.data["search"] and (
            world.store.data["search"]["tries"], world.store.data["search"]["set"]))
        alpha.go_back(before, None)
        alpha.status()
        world.ota.watch()
        world.now += DAY_S                           # the daily limit
        alpha.status()
        world.close()
    search = world.store.data["search"]              # the rest waits for this alpha, as one new group
    assert len({n for group in [*search["queue"], search["group"]] for n in group}) == 98
    assert len(texts(world, "depois de 6 tentativas")) == 1
    assert len(world.held()) == 2
    assert offer["set"] != number


def test_fault_of_10_min_in_the_proof_goes_back(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    alpha.health = "wake words"
    alpha.status()
    world.stay(9 * 60, alpha)
    assert alpha.status()["action"] == "none"
    world.now += 61
    offer = alpha.status()
    assert offer["action"] == "go_back" and offer["set"] == number and offer["manual"] is False
    assert world.sent == []                          # not known yet that the set is guilty
    alpha.health = "ok"
    alpha.go_back(before, None)
    alpha.status()
    world.ota.watch()
    assert len(texts(world, "falhou (wake words) e voltou atrás")) == 1
    assert world.held() == {"tool"} and stable.status()["action"] == "none"


def test_fault_that_stays_after_going_back_frees_the_set(world):
    alpha, _, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    alpha.health = "no network card"
    alpha.status()
    world.stay(10 * 60, alpha)
    assert alpha.status()["action"] == "go_back"
    alpha.go_back(before, None)
    alpha.status()
    world.stay(10 * 60, alpha)
    assert alpha.status()["reason"] == "unhealthy"
    assert not world.store.data["proofs"][number]["failed"] and world.held() == set() and world.sent == []
    alpha.health = "ok"
    assert alpha.status()["set"] == number           # it returns to the proof


def test_go_back_holds_the_set_for_all_until_a_newer_one(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    assert world.ota.view()["targets"][0]["can_go_back"]
    assert world.ota.action("go_back", number, "sat-alpha") == {"ok": True}
    offer = alpha.status()
    assert offer["action"] == "go_back" and offer["manual"] is True
    alpha.go_back(before, None)
    assert alpha.status()["action"] == "none" and stable.status()["action"] == "none"
    assert world.sent == [] and not world.ota.view()["targets"][0]["can_go_back"]
    assert world.ota.action("go_back", number, "sat-alpha") == {"ok": False, "error": "cannot_go_back"}
    assert world.close() is None
    world.newer(tool="3.0")
    newer = world.close()
    assert alpha.status()["set"] == newer


def test_stop_resume_and_promote(world):
    alpha, stable, number = pair(world)
    assert world.ota.action("stop", number) == {"ok": True}
    assert alpha.status()["action"] == "none"
    assert world.ota.action("promote", number) == {"ok": False, "error": "stopped"}
    assert world.ota.action("resume", number) == {"ok": True}
    assert world.ota.action("promote", number) == {"ok": True}       # without any proof
    assert stable.status()["set"] == number
    assert world.ota.action("promote", "2020.01.01") == {"ok": False, "error": "unknown_set"}
    assert world.ota.action("reboot", number) == {"ok": False, "error": "unknown_action"}


# ---- notices

def test_no_alpha_with_a_severe_set_tells_telegram_once(world):
    world.flaws.severe = {"tool"}
    stable = world.sat("sat-stable", "stable")
    world.newer(tool="2.0")
    number = world.close()
    world.pass_time(HOUR, stable)
    assert texts(world, "correção grave") == [
        f"F.R.I.D.A.Y.: há uma correção grave no conjunto {number}, mas nenhum satélite está em alpha para prová-la. "
        "Promova na página System OTA ou ponha um satélite em alpha."]
    assert world.ota.overall() == "no_alpha"


def test_no_answer_15_min_after_a_reboot_is_urgent_at_any_hour(world):
    world.apt.reboot = True
    alpha, _, number = pair(world)
    world.now = NOON + 11 * HOUR                     # 23:00
    assert alpha.status()["reboot"] is True
    alpha.installing = True
    alpha.status()
    world.now += 14 * 60
    world.ota.watch()
    assert world.sent == []
    world.now += 2 * 60
    world.ota.watch()
    world.ota.watch()
    assert world.sent == [f"F.R.I.D.A.Y.: oficina não respondeu depois da atualização do sistema {number}. "
                          "Pode ser preciso religar o satélite na tomada."]


def test_no_safe_moment_for_3_days_is_in_the_view(world):
    alpha, _, _ = pair(world)
    alpha.status()
    kinds = lambda: [n["kind"] for n in world.ota.view()["notices"]]
    world.now += 3 * DAY_S - 60
    alpha.status()
    assert "no_safe_moment" not in kinds()
    world.now += 120
    alpha.status()
    assert "no_safe_moment" in kinds()


def test_source_error_is_in_the_view_after_24_h(world):
    alpha = world.sat()
    world.apt.errors = ["http://extra.example.invalid/repo trixie: bad signature"]
    world.close()
    kinds = lambda: [n["kind"] for n in world.ota.view()["notices"]]
    world.now += DAY_S - 60
    alpha.status()
    world.close()
    assert "source_error" not in kinds()
    world.now += 120
    assert "source_error" in kinds()


def test_new_debian_is_told_once(world):
    world.sat()
    world.close()
    assert world.sent == []
    world.debian = "duke"
    world.ota.look(True)
    world.now += 2 * DAY_S
    world.store.data["devices"]["sat-alpha"]["last_seen"] = world.now
    world.ota.look()
    assert world.sent == ["F.R.I.D.A.Y.: saiu um Debian novo (duke). Os satélites continuam no atual; a troca precisa "
                          "de um cartão novo."]
    assert [n["detail"] for n in world.ota.view()["notices"] if n["kind"] == "new_debian"] == ["duke"]
    assert world.store.numbers() == []


def test_first_of_its_model_is_in_the_view(world):
    alpha, stable, _ = pair(world)
    other = world.sat("sat-other", "stable", model="Pi Other")
    alpha.apply(alpha.status())
    first = [n["sat_id"] for n in world.ota.view()["notices"] if n["kind"] == "first_of_model"]
    assert first == ["sat-other"]


def test_held_for_14_days_is_told_once(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("went_back", number, "wake words")
    world.ota.watch()
    world.sent.clear()
    world.now += 14 * DAY_S
    alpha.status()
    world.ota.watch()
    world.ota.watch()
    assert world.sent == ["F.R.I.D.A.Y.: tool está retido há 14 dias nas atualizações do sistema. "
                          "Motivo: wake words."]
    assert "held_14_days" in [n["kind"] for n in world.ota.view()["notices"]]


def test_telegram_uses_the_room(world):
    alpha, _, number = pair(world)
    world.rooms.pop("sat-alpha")
    alpha.status()
    alpha.report("went_back", number, "x")
    world.ota.watch()
    assert "em sat-alpha falhou" in world.sent[0]    # without a room, the name of the device


# ---- what never counts

def test_duplicate_report_counts_once(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("went_back", number, "x", rid="r-1")
    assert alpha.report("went_back", number, "x", rid="r-1") == {"ok": True, "duplicate": True}
    world.ota.watch()
    assert len(world.sent) == 1 and len(world.store.data["devices"]["sat-alpha"]["history"]) == 1
    assert len([e for e in world.ota.view()["history"] if e["result"] == "went_back"]) == 1


def test_wrong_clock_of_the_satellite_changes_nothing(world):
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    for _ in range(3):
        world.now += STEP
        alpha.status(at=0, now=4_000_000_000)
    assert world.store.data["proofs"][number]["healthy_s"] == pytest.approx(3 * STEP)
    assert world.store.data["devices"]["sat-alpha"]["last_seen"] == world.now


def test_removed_satellite_never_blocks(world):
    gone = world.sat("sat-other", "alpha", installed={**BASE, "poison": "1"})
    world.now += 8 * DAY_S
    stable = world.sat("sat-stable", "stable")
    world.apt.broken = {"poison"}
    world.flaws.severe = {"tool"}
    world.newer(tool="2.0")
    assert world.close()
    assert [t["sat_id"] for t in world.ota.view()["targets"]] == ["sat-stable"]
    assert world.ota.overall() == "no_alpha" and len(texts(world, "correção grave")) == 1
    assert gone.id not in world.store.data["source_errors"]


# ---- downloads

def test_downloads_say_nothing_about_the_house_and_have_a_size_limit(tmp_path):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))
            body = b"x" * 100
            self.send_response(404 if self.path == "/none" else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        web.download(f"{url}/file", str(tmp_path / "f"), 100)
        assert (tmp_path / "f").read_bytes() == b"x" * 100 and web.fetch_page(f"{url}/page") == b"x" * 100
        with pytest.raises(OSError):
            web.download(f"{url}/file", str(tmp_path / "f"), 99)
        with pytest.raises(OSError) as missing:
            web.fetch_page(f"{url}/none")
        assert missing.value.code == 404        # the flaw lists need it for "no record"
    finally:
        server.shutdown()
        server.server_close()
    assert seen[0]["User-Agent"] == "system-ota" and "Cookie" not in seen[0] and "Authorization" not in seen[0]


# ---- files and records

def test_cleaning_keeps_installed_previous_and_in_proof(world):
    alpha = world.sat()
    numbers = []
    for version in ("2.0", "3.0", "4.0"):
        world.newer(tool=version)
        numbers.append(world.close())
        alpha.apply(alpha.status())
        world.pass_time(49 * HOUR, alpha)
    world.newer(tool="5.0")
    numbers.append(world.close())
    kept = set(os.listdir(os.path.join(world.store.files, "sets")))
    assert kept == set(numbers[1:])          # previous, installed, in proof
    files = {hashlib.sha256(content("tool", v)).hexdigest() + ".deb" for v in ("3.0", "4.0", "5.0")}
    assert set(os.listdir(world.store.pool)) == files


def two_proven_sets(world):
    """An alpha proved both sets. Stable was away and has none of them."""
    alpha, stable = world.sat(), world.sat("sat-stable", "stable")
    world.newer(tool="2.0")
    first = world.close()
    world.newer(libthing1="2.0")
    second = world.close()
    alpha.apply(alpha.status())
    world.pass_time(49 * HOUR, alpha, stable)
    world.ota.look()
    assert stable.status()["set"] == second
    return alpha, stable, first, second


def lose_files(world, *numbers):
    for number in numbers:
        shutil.rmtree(world.store.set_dir(number))
    world.ota._plans.clear()


def test_the_set_below_the_target_keeps_its_files(world):
    """The owner stops the newest set: the satellite gets the one before it."""
    _, stable, first, second = two_proven_sets(world)
    world.ota.action("stop", second)
    offer = stable.status()
    assert (offer["action"], offer["set"]) == ("install", first)


def test_a_set_without_its_files_is_no_target(world):
    _, stable, first, second = two_proven_sets(world)
    lose_files(world, first)
    world.ota.action("stop", second)
    assert stable.status()["reason"] == "up_to_date"
    assert world.ota.overall() == "held"


def test_a_set_that_lost_its_files_closes_again(world):
    alpha, stable, first, second = two_proven_sets(world)
    lose_files(world, first, second)
    assert stable.status()["action"] == "none" and world.ota.overall() == "in_proof"
    again = world.close()
    assert again not in (None, first, second) and world.close() is None
    world.pass_time(49 * HOUR, alpha, stable)
    offer = stable.status()
    assert offer["set"] == again and names(offer) == ["libthing1", "tool"]


@pytest.mark.parametrize("action", ["go_back", "stop"])
def test_a_set_that_the_owner_does_not_want_does_not_close_again(world, action):
    """With a new number, the alpha would get it at once, and stable after its proof."""
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    assert world.ota.action(action, number, "sat-alpha") == {"ok": True}
    if action == "go_back":
        assert alpha.status()["action"] == "go_back"
        alpha.go_back(before, None)
        alpha.status()
    lose_files(world, number)
    assert world.close() is None
    assert alpha.status()["action"] == stable.status()["action"] == "none"
    world.newer(libthing1="2.0")                     # it waited for something new
    assert world.close() not in (None, number)


def test_a_set_without_its_files_cannot_be_promoted(world):
    """No satellite could get it, so its doubts and holds must stay."""
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("went_back", number, "x")
    alpha.status()
    world.now += 8 * DAY_S                           # nobody is left to clear the doubt
    lose_files(world, number)
    assert world.ota.action("promote", number) == {"ok": False, "error": "failed"}
    world.newer(libthing1="2.0")
    world.sat("sat-stable", "stable")
    good = world.close()
    assert world.ota.view()["sets"][0]["can_promote"]
    lose_files(world, good)
    assert not world.ota.view()["sets"][0]["can_promote"]
    assert world.ota.action("promote", good) == {"ok": False, "error": "failed"}
    assert not world.store.data["proofs"][good]["promoted"]


@pytest.mark.parametrize("opened", [True, False])
def test_a_try_that_lost_its_files_closes_again(world, opened):
    alpha, _, number = pair(world, tool="2.0", libthing1="2.0")
    alpha.status()
    alpha.report("went_back", number, "x")
    alpha.status()
    first = world.close()
    group = names(alpha.status())
    if not opened:                       # the alpha cannot try it now, so the try waits in the queue
        alpha.health = "no network"
        alpha.status()
        world.ota.look()
        assert world.store.data["search"]["set"] is None
        alpha.health = "ok"
    lose_files(world, first)
    assert alpha.status()["action"] == "none"
    again = world.close()
    assert again not in (None, number, first)
    offer = alpha.status()
    assert offer["set"] == again and names(offer) == group


def test_set_records_stay_for_ever(world):
    alpha = world.sat()
    numbers = []
    for version in ("2.0", "3.0", "4.0", "5.0"):
        world.newer(tool=version)
        numbers.append(world.close())
        world.ota.action("promote", numbers[-1])
        world.now += DAY_S
        alpha.apply(alpha.status())
    assert world.store.numbers() == numbers
    assert not os.path.exists(world.store.set_dir(numbers[0]))
    assert world.store.record(numbers[0])["changes"][0]["new"] == "2.0"


def test_state_survives_a_restart(world, tmp_path):
    alpha, _, number = pair(world)
    alpha.status()
    again = SystemStore(str(tmp_path / "state"), str(tmp_path / "files"))
    assert again.numbers() == [number] and again.data["devices"]["sat-alpha"]["offered"]["set"] == number


def test_view_has_the_agreed_keys(world):
    world.flaws.security = {"tool"}
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    view = world.ota.view()
    assert set(view) == {"targets", "sets", "history", "audit", "notices", "testing", "held"}
    assert view["testing"] is None and view["held"] == []
    assert set(view["targets"][0]) == {"sat_id", "name", "room", "channel", "set", "state", "proof", "held",
                                       "can_go_back", "health", "reason", "blocked", "last_seen",
                                       "away"}
    assert view["targets"][0]["proof"] == {"done_s": 0, "total_s": 48 * HOUR}
    assert set(view["sets"][0]) == {"number", "closed_at", "state", "severe", "changes", "waiting", "blocked", "held",
                                    "stopped_by", "can_promote", "not_compared"}
    assert view["sets"][0]["changes"] == [{"name": "tool", "old": "1.0", "new": "2.0", "security": True, "cves": []}]
    assert set(view["audit"]["sat-alpha"]) == {"undeclared", "by_hand", "missing"}
    assert set(view["history"][0]) == {"at", "sat_id", "set", "part", "result", "stage", "error", "trigger"}
