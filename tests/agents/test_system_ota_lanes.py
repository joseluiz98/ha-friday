"""System OTA with two parts (spec 2026-12-23 §5): what they share, and what one must not do to the other. The rules and
the stores are real; the two boxes, the flaw lists, the downloads and the clock are false."""
import gzip
import hashlib
import json
import os

import pytest

from friday_agent_core.system_ota import DAY_S, PARTS, number_key, parse_offer
from friday_server_agent.system_ota import lanes as ln
from friday_server_agent.system_ota import packages as pk
from tests.agents.test_system_ota_orchestrator import HOUR, Sat, World, content, texts

LIBS = {"lib-one": "1.0", "lib-two": "1.0"}


def hours(n):
    return n * HOUR


def minutes(n):
    return n * 60


class Python:
    """A box that has nothing of Debian: its lists, its index and its versions have another shape."""
    part, suffix, tool = "python", ".whl", None

    def __init__(self):
        self.upstream = dict(LIBS)

    def snapshot(self, raw):
        return json.loads(gzip.decompress(raw))["packages"]

    def installed(self, snap):
        return snap

    def check(self, record, set_dir, snaps):
        return {}

    def audit(self, snap, board):
        return None

    def sources_of(self, snap):
        return set(snap)

    def depends(self, c):
        return []

    def newer(self, a, b):
        return float(a) > float(b)

    def refresh(self, snap):
        return []

    def _changes(self, snap, available, held):
        out = []
        for name, new in sorted(available.items()):
            if name in snap and self.newer(new, snap[name]) and name not in held:
                data = content(name, new)
                out.append(pk.Candidate(name, snap[name], new, hashlib.sha256(data).hexdigest(), len(data), "", False,
                                        "", f"https://files.example.invalid/{name}_{new}.whl", name,
                                        filename=f"{name.replace('-', '_')}-{new}-py3-none-any.whl"))
        return out

    def candidates(self, snap, held, required=()):
        return self._changes(snap, self.upstream, held)

    def plan(self, snap, set_dir, held, required):
        with open(os.path.join(set_dir, "index.json"), encoding="utf-8") as f:
            return pk.Plan(install=self._changes(snap, json.load(f), held))

    def freeze(self, candidates, pool_dir, set_dir, fetch):
        for folder in (pool_dir, os.path.join(set_dir, "pool")):
            os.makedirs(folder, exist_ok=True)
            for c in candidates:
                fetch(c.url, os.path.join(folder, c.sha256 + self.suffix), c.size)
        with open(os.path.join(set_dir, "index.json"), "w", encoding="utf-8") as f:
            json.dump({c.name: c.new for c in candidates}, f)
        return []


class PartSat(Sat):
    """A satellite with both parts; `python` False: its program is of stage 1."""

    def __init__(self, world, sat_id, channel, python=True, **kw):
        super().__init__(world, sat_id, channel, **kw)
        self.python, self.libs, self.python_set, self.can_back = python, dict(LIBS), None, False
        self.before = {}            # part -> (what it had, its set), for the way back

    def wire(self, part):
        return self.snapshot() if part == "packages" else gzip.compress(
            json.dumps({"packages": self.libs}, sort_keys=True).encode(), mtime=0)

    def message(self, **extra):
        mine = {"set": self.python_set, "sha256": hashlib.sha256(self.wire("python")).hexdigest(),
                "can_back": self.can_back}
        return super().message(**({"parts": {"python": mine}} if self.python else {}), **extra)

    def ask(self, **extra):
        return self.world.ota.status(self.message(**extra))

    def status(self, **extra):
        offer = self.ask(**extra)
        for part in offer["send"]:
            self.world.ota.put_packages(self.id, self.wire(part), part)
        offer = self.ask(**extra) if offer["send"] else offer
        return parse_offer(offer)

    def tell(self, result, number, part, error=None):
        self.reports += 1
        return self.world.ota.report({"id": f"{self.id}-{self.reports}", "sat_id": self.id, "set": number, "part": part,
                                      "result": result, "stage": "health", "error": error})

    def change(self, offer):
        """The files of the offer are there, and the VM does not know it yet."""
        assert offer["action"] == "install", offer
        python = offer["part"] == "python"
        has = self.libs if python else self.installed
        self.before[offer["part"]] = (dict(has), self.python_set if python else self.set)
        has.update({i["name"]: i["version"] for i in offer["install"]})
        if python:
            self.python_set, self.can_back = offer["set"], True
        elif offer["kind"] == "set":
            self.set = offer["set"]

    def apply(self, offer):
        self.change(offer)
        self.tell("installed", offer["set"], offer["part"])
        return self.status()

    def undo(self, part):
        has, number = self.before.pop(part)
        if part == "python":
            self.libs, self.python_set, self.can_back = has, number, False
        else:
            self.installed, self.set = has, number


class House(World):
    def __init__(self, tmp):
        self.box, self.sats = Python(), {}
        super().__init__(tmp)
        self.began = self.now

    def start(self):
        lanes = {}
        for box, required in ((self.apt, ("dpkg-repack",)), (self.box, ())):
            lanes[box.part] = self.lane(box, required, taken=lambda: ln.taken(lanes),
                                        others=lambda sat_id, part=box.part: ln.others(lanes, part, sat_id))
        self.ota, self.lanes, self.store = ln.Lanes(lanes), lanes, lanes["packages"].store

    def add(self, name, channel="alpha", **kw):
        sat = self.sats[name] = PartSat(self, f"sat-{name}", channel, **kw)
        sat.status()
        return sat

    def device(self, name, part):
        return self.lanes[part].store.data["devices"].get(f"sat-{name}")

    def release(self, *parts, severe=False):
        """A new version upstream in each of these parts, and a look. Gives the number of the new set of each one."""
        before = {part: self.lanes[part].store.numbers() for part in parts}
        for part in parts:
            box, name = (self.apt, "tool") if part == "packages" else (self.box, "lib-one")
            box.upstream[name] = f"{float(box.upstream[name]) + 1}"
            self.flaws.severe = {name} if severe else set()
        assert self.ota.look()
        new = [next(n for n in self.lanes[part].store.numbers() if n not in before[part]) for part in parts]
        return new[0] if len(new) == 1 else new

    def at(self, seconds):
        self.stay(self.began + seconds - self.now, *self.sats.values())

    def installs(self, name, part, at):
        self.at(at)
        number = self.release(part)
        offer = self.sats[name].status()
        assert (offer["part"], offer["set"]) == (part, number)
        self.sats[name].apply(offer)
        return number

    def fault(self, name, at):
        self.at(at)
        self.sats[name].health = "no network"
        self.sats[name].status()
        self.stay(minutes(10), self.sats[name])

    def offer(self, name):
        offer = self.sats[name].status()
        return offer["action"], offer["part"]

    def reason(self, name, part):
        self.sats[name].status()
        return self.device(name, part)["reason"]

    def goes_back(self, name, part):
        sat = self.sats[name]
        number = sat.python_set if part == "python" else sat.set
        sat.undo(part)
        sat.tell("went_back", number, part)

    def healthy(self, name, seconds):
        self.sats[name].health = "ok"
        self.stay(seconds, self.sats[name])

    def failed(self, part):
        lane = self.lanes[part]
        return lane.store.data["proofs"][lane.store.numbers()[-1]]["failed"]


@pytest.fixture
def house(tmp_path):
    made = House(tmp_path)
    made.add("alpha")
    return made


# ---- a satellite and a state of stage 1

def test_a_satellite_of_stage_1_gets_packages_only(house):
    old = house.add("other", python=False)
    number, _ = house.release("packages", "python")
    offer = old.status()
    assert (offer["action"], offer["part"], offer["set"]) == ("install", "packages", number)
    old.apply(offer)
    offer = old.status()
    assert offer["action"] == "none" and offer["reason"] == "up_to_date" and offer["send"] == []
    assert house.device("other", "python") is None
    shown = next(t for t in house.ota.view()["targets"] if t["sat_id"] == "sat-other")
    assert [p["part"] for p in shown["parts"]] == ["packages"] and shown["state"] == "in_proof"


def test_an_older_program_that_comes_back_ends_what_was_open_in_the_other_part(house):
    alpha = house.sats["alpha"]
    house.release("python")
    offer = alpha.status()
    alpha.status(installing=True)
    assert offer["part"] == "python" and house.device("alpha", "python")["installing"]
    alpha.python = False
    house.release("packages")
    assert house.offer("alpha") == ("install", "packages")
    house.pass_time(minutes(20), alpha)
    assert texts(house, "não respondeu") == []
    alpha.python = True                              # and back again: the part goes on
    alpha.apply(alpha.status())
    assert house.offer("alpha") == ("install", "python")


def test_the_state_of_stage_1_stays_where_it_is(tmp_path):
    world = World(tmp_path)
    alpha = world.sat()
    world.newer(tool="2.0")
    number = world.close()
    alpha.apply(alpha.status())
    house = House(tmp_path)
    house.apt.upstream["tool"] = "2.0"
    device = house.device("alpha", "packages")
    assert device["set"] == number and device["can_back"] and house.lanes["packages"].store.numbers() == [number]
    sat = house.add("alpha", installed=alpha.installed)
    sat.set = number
    second = house.release("python")
    assert second == f"{number}.1"
    sat.apply(sat.status())
    assert (tmp_path / "state" / "sets" / f"{number}.json").is_file()
    assert (tmp_path / "state" / "lanes" / "python" / "sets" / f"{second}.json").is_file()
    assert (tmp_path / "files" / "sets" / number / "Packages").is_file()
    pool = os.listdir(tmp_path / "files" / "lanes" / "python" / "pool")
    assert pool and all(name.endswith(".whl") for name in pool)


# ---- what the parts share

def test_numbers_are_unique_over_the_lanes(house):
    numbers = [*house.release("packages", "python"), *house.release("python", "packages")]
    day = numbers[0]
    assert numbers == [day, f"{day}.1", f"{day}.3", f"{day}.2"]      # `packages` looks first
    assert house.ota.action("stop", numbers[1]) == {"ok": True}      # so a number says its part
    assert house.lanes["python"].store.data["proofs"][numbers[1]]["stopped"]
    assert [s["number"] for s in house.ota.view()["sets"]] == sorted(numbers, key=number_key, reverse=True)


def test_two_installations_a_day_over_all_lanes(house):
    """Both in the same second: the times are counted, not compared."""
    alpha = house.sats["alpha"]
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=0)
    house.release("packages", "python")
    assert house.reason("alpha", "packages") == house.reason("alpha", "python") == "daily_limit"
    assert alpha.status(install_requested=True)["manual"] is True
    for part in PARTS:
        house.device("alpha", part)["install_requested"] = False
    house.at(DAY_S - 60)
    assert house.offer("alpha")[0] == "none"
    house.at(DAY_S)
    assert house.offer("alpha") == ("install", "packages")


def test_a_severe_flaw_ignores_the_shared_limit(house):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=0)
    house.release("packages")
    assert house.offer("alpha")[0] == "none"
    house.release("python", severe=True)
    assert house.offer("alpha") == ("install", "python")


def test_one_offer_at_a_time(house):
    alpha = house.sats["alpha"]
    house.release("packages", "python")
    first = alpha.status()
    assert first["part"] == "packages" and house.device("alpha", "python")["reason"] == "busy"
    assert house.ota.package_file("sat-alpha", first["install"][0]["sha256"]).endswith(".deb")
    assert alpha.status(installing=True)["reason"] == "installing"
    assert house.device("alpha", "packages")["installing"] and not house.device("alpha", "python")["installing"]
    second = alpha.apply(first)
    assert (second["action"], second["part"]) == ("install", "python")
    item = second["install"][0]
    assert item["filename"] == "lib_one-2.0-py3-none-any.whl"
    assert house.ota.package_file("sat-alpha", item["sha256"]).endswith(f"{item['sha256']}.whl")


def test_a_part_that_offers_while_the_other_plans_wins(house, monkeypatch):
    house.release("packages")
    real = house.apt.plan

    def plan(*args):
        house.device("alpha", "python")["offer_open"] = True
        return real(*args)
    monkeypatch.setattr(house.apt, "plan", plan)
    assert house.lanes["packages"].status(house.sats["alpha"].message())["reason"] == "busy"


def test_the_open_offer_stays_first(house):
    house.release("python")
    assert house.offer("alpha") == ("install", "python")
    house.release("packages")
    assert house.offer("alpha") == ("install", "python")


def test_a_way_back_goes_before_an_installation(house):
    number = house.installs("alpha", "python", at=0)
    house.release("packages")
    assert house.offer("alpha") == ("install", "packages")
    assert house.ota.action("go_back", number, "sat-alpha") == {"ok": True}
    assert house.offer("alpha") == ("go_back", "python")
    assert house.device("alpha", "packages")["reason"] == "busy"
    assert not house.device("alpha", "packages")["offer_open"]
    house.goes_back("alpha", "python")
    assert house.offer("alpha") == ("install", "packages")


def test_no_way_back_while_the_other_part_installs(house):
    number = house.installs("alpha", "packages", at=0)
    house.release("python")
    alpha = house.sats["alpha"]
    alpha.status()
    alpha.status(installing=True)
    assert house.ota.action("go_back", number, "sat-alpha", "packages") == {"ok": False, "error": "installing"}
    assert house.ota.action("go_back", number, "sat-alpha", "kernel") == {"ok": False, "error": "unknown_part"}


def test_a_missing_list_of_one_part_does_not_stop_the_other(house):
    alpha = house.sats["alpha"]
    house.release("packages")
    alpha.libs["lib-two"] = "1.5"                    # an OTA brought other libraries
    offer = alpha.ask()
    assert (offer["action"], offer["part"], offer["send"]) == ("install", "packages", ["python"])
    with pytest.raises(ValueError, match="part"):
        house.ota.put_packages("sat-alpha", b"", "kernel")


# ---- one part does nothing to the other

def test_a_failed_python_set_does_not_hold_a_packages_set(house):
    alpha, stable = house.sats["alpha"], house.add("stable", "stable")
    good, bad = house.release("packages", "python")
    alpha.apply(alpha.status())
    offer = alpha.status()
    assert offer["part"] == "python"
    alpha.tell("went_back", bad, "python", "no wake words")
    assert house.failed("python") and not house.failed("packages")
    assert set(house.lanes["python"].store.data["held"]) == {"lib-one"} and house.held() == set()
    house.stay(hours(49), alpha, stable)
    offer = stable.status()
    assert (offer["part"], offer["set"]) == ("packages", good)
    stable.apply(offer)
    assert house.offer("stable")[0] == "none"


def test_a_stable_satellite_gets_each_part_after_its_own_proof(house):
    alpha, stable = house.sats["alpha"], house.add("stable", "stable")
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(10))
    house.at(hours(49))
    offer = stable.status()
    assert offer["part"] == "packages"
    stable.apply(offer)
    assert house.offer("stable")[0] == "none"
    house.at(hours(59))
    assert house.offer("stable") == ("install", "python")
    assert alpha.status()["action"] == "none"


@pytest.mark.parametrize("part, other", [PARTS, PARTS[::-1]])
def test_an_installation_of_one_part_is_no_silence_of_the_other(house, part, other):
    alpha = house.sats["alpha"]
    house.installs("alpha", other, at=0)
    number = house.release(part)
    assert alpha.status()["part"] == part
    alpha.health = "program not answering"           # it restarts
    alpha.status(installing=True)
    assert house.device("alpha", other)["silence"] is None and house.device("alpha", other)["health"] == "voice_off"
    house.now += minutes(16)
    house.ota.watch()
    assert len(texts(house, "não respondeu")) == 1 and number in texts(house, "não respondeu")[0]
    assert house.device("alpha", part)["broken"] == number and house.device("alpha", other)["broken"] is None
    assert house.failed(part) and not house.failed(other)


def test_the_proof_of_a_part_waits_while_the_other_installs(house):
    house.installs("alpha", "packages", at=0)
    house.release("python")
    alpha = house.sats["alpha"]
    alpha.status()
    proof = lambda: house.lanes["packages"].store.data["proofs"][alpha.set]["healthy_s"]
    before = proof()
    for _ in range(4):
        house.now += 120
        alpha.status(installing=True)
    assert proof() == before


def test_a_restart_of_the_server_in_the_middle_of_an_installation(house):
    house.installs("alpha", "packages", at=0)
    house.release("python")
    alpha = house.sats["alpha"]
    offer = alpha.status()
    house.start()
    alpha.status(installing=True)
    assert house.device("alpha", "python")["installing"] and not house.device("alpha", "packages")["installing"]
    house.start()
    alpha.apply(offer)
    assert house.device("alpha", "python")["can_back"] and len(house.device("alpha", "python")["history"]) == 1
    assert house.offer("alpha")[0] == "none" and house.ota.overall() == "in_proof"


# ---- whose fault it is

def test_a_fault_after_two_parts_goes_back_from_the_newest_first(house):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    house.fault("alpha", at=hours(30))
    assert house.offer("alpha") == ("go_back", "python")
    house.goes_back("alpha", "python")
    house.healthy("alpha", minutes(11))
    assert house.failed("python") and not house.failed("packages")


def test_a_fault_that_stays_goes_back_from_the_next_part(house):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    house.fault("alpha", at=hours(30))
    assert house.offer("alpha") == ("go_back", "python")
    house.goes_back("alpha", "python")
    house.stay(minutes(30), house.sats["alpha"])     # 10 min to free the first part, 10 for the next one, in steps of 5
    assert house.offer("alpha") == ("go_back", "packages")
    house.goes_back("alpha", "packages")
    house.healthy("alpha", minutes(11))
    assert house.failed("packages") and not house.failed("python")


def test_the_newest_installation_is_not_the_newest_try(house):
    """A set that went back by itself is not what runs there."""
    house.installs("alpha", "python", at=0)
    house.installs("alpha", "packages", at=hours(3))
    house.at(hours(25))
    number = house.release("python")
    assert house.offer("alpha") == ("install", "python")
    house.sats["alpha"].tell("went_back", number, "python", "x")
    house.fault("alpha", at=hours(26))
    assert house.offer("alpha") == ("go_back", "packages")


def test_a_part_without_a_way_back_is_no_suspect(house):
    """After an OTA the old folder of libraries is gone."""
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    house.sats["alpha"].can_back = False
    house.fault("alpha", at=hours(4))
    assert house.offer("alpha") == ("go_back", "packages")
    assert house.ota.view()["targets"][0]["parts"][1]["can_go_back"] is False


def test_a_release_that_goes_back_brings_the_way_back_of_the_set_again(house):
    """The new release has no copy of the libraries from before the set. The one that comes back still has it."""
    house.installs("alpha", "python", at=0)
    alpha = house.sats["alpha"]
    shown = []
    for alpha.can_back in (False, True):
        alpha.status()
        shown.append(house.ota.view()["targets"][0]["parts"][1]["can_go_back"])
    assert shown == [False, True]
    house.fault("alpha", at=hours(1))
    assert house.offer("alpha") == ("go_back", "python")


def test_a_way_back_that_failed_does_not_come_again_because_the_satellite_says_it(house):
    number = house.installs("alpha", "python", at=0)
    alpha = house.sats["alpha"]
    assert house.ota.action("go_back", number, "sat-alpha") == {"ok": True}
    alpha.tell("failed", number, "python")
    assert alpha.can_back and alpha.status()["action"] == "none"
    assert not house.ota.view()["targets"][0]["parts"][1]["can_go_back"]


def test_a_fault_on_a_stable_satellite_goes_back_from_nothing(house):
    alpha, stable = house.sats["alpha"], house.add("stable", "stable")
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=0)
    house.at(hours(49))
    stable.apply(stable.apply(stable.status()))
    house.release("packages", "python")
    house.fault("stable", at=hours(75))
    house.stay(hours(1), alpha, stable)
    assert house.offer("stable")[0] == "none" and texts(house, "sat") == house.sent == []
    assert house.reason("stable", "packages") == house.reason("stable", "python") != "voice_off"


def test_the_button_works_on_a_satellite_with_a_fault_of_the_other_part(house):
    house.installs("alpha", "python", at=0)
    number = house.release("packages")
    alpha = house.sats["alpha"]
    alpha.health = "no network"
    alpha.status()
    assert house.device("alpha", "packages")["reason"] == "unhealthy"
    offer = alpha.status(install_requested=True)
    assert (offer["action"], offer["set"], offer["manual"]) == ("install", number, True)


def test_a_voice_that_is_off_is_off_for_both_parts(house):
    house.release("packages", "python")
    house.sats["alpha"].health = "voice_off"
    assert house.reason("alpha", "packages") == house.reason("alpha", "python") == "voice_off"


# ---- a fault of one satellite holds every set that it may be of, until its verdict

def both_alphas(house, *parts):
    """Two alphas install a set of each part, 3 h apart, and a stable satellite waits. Gives the numbers."""
    house.add("other")
    house.add("stable", "stable")
    numbers = []
    for i, part in enumerate(parts):
        numbers.append(house.installs("alpha", part, at=hours(3 * i)))
        house.sats["other"].apply(house.sats["other"].status())
    return numbers


def lives(house, seconds, sick, refuses=lambda: False):
    """Time passes, and alpha does what it is asked. `sick()` says if it works now. Gives what stable was offered."""
    alpha, offered, end = house.sats["alpha"], set(), house.now + seconds
    while house.now < end:
        house.now += minutes(4)
        alpha.health = "no network" if sick() else "ok"
        offer = alpha.status()
        if offer["action"] == "go_back" and refuses():
            alpha.tell("refused", offer["set"], offer["part"], "low voltage")
        elif offer["action"] == "go_back":
            house.goes_back("alpha", offer["part"])
        for name, sat in house.sats.items():
            if name != "alpha" and (offer := sat.status())["action"] == "install":
                offered.add(offer["set"])
        house.ota.watch()
    return offered


def healthy_s(house, part, number):
    return house.lanes[part].store.data["proofs"][number]["healthy_s"]


def test_a_set_does_not_end_its_proof_while_another_part_is_blamed(house):
    """The set of `packages` is bad, and shows it only just before the other alpha ends its proof."""
    both_alphas(house, "packages", "python")
    alpha = house.sats["alpha"]
    house.at(hours(47.7))
    assert lives(house, hours(2), lambda: alpha.installed["tool"] == "2.0") == set()
    assert house.failed("packages") and not house.failed("python")
    assert alpha.set is None and alpha.python_set is None


def test_a_refused_way_back_does_not_let_the_other_set_go_to_stable(house):
    number, _ = both_alphas(house, "packages", "python")
    alpha = house.sats["alpha"]
    house.at(hours(30))
    bad = lambda: alpha.installed["tool"] == "2.0"
    assert lives(house, hours(18), bad, refuses=lambda: True) == set()
    assert healthy_s(house, "packages", number) < hours(31)
    assert lives(house, hours(2), bad) == set()
    assert house.failed("packages") and not house.failed("python")


def test_the_proof_goes_on_after_the_verdict(house):
    number, bad = both_alphas(house, "packages", "python")
    alpha = house.sats["alpha"]
    house.at(hours(40))
    assert lives(house, hours(7), lambda: alpha.libs["lib-one"] == "2.0") == set()
    assert house.failed("python") and not house.failed("packages")
    assert lives(house, hours(3), lambda: False) == {number}


def test_a_way_back_without_a_verdict_holds_the_other_set_also_when_the_satellite_is_well_again(house):
    number, _ = both_alphas(house, "packages", "python")
    house.at(hours(40))
    until = house.now + minutes(20)
    assert lives(house, hours(10), lambda: house.now < until, refuses=lambda: True) == set()
    assert healthy_s(house, "packages", number) < hours(41)


def test_the_promotion_of_the_owner_wins_over_a_fault(house):
    number, _ = both_alphas(house, "packages", "python")
    house.fault("alpha", at=hours(30))
    assert house.ota.action("promote", number) == {"ok": True}
    assert lives(house, minutes(5), lambda: True, refuses=lambda: True) == {number}


def test_a_set_that_only_the_healthy_alpha_has_goes_on_with_its_proof(house):
    both_alphas(house, "packages", "python")
    house.sats["alpha"].health = "no network"
    house.sats["alpha"].status()
    number = house.release("packages")
    other = house.sats["other"]
    house.at(DAY_S)
    other.apply(other.status())
    lives(house, hours(5), lambda: True, refuses=lambda: True)
    assert healthy_s(house, "packages", number) > hours(4)


@pytest.mark.parametrize("promoted", [False, True])
def test_a_sick_alpha_does_not_hold_a_set_for_a_change_that_is_proven(house, promoted):
    """A set also has the older changes that stable lacks. An alpha that has only those does not have the set."""
    (old,) = both_alphas(house, "packages")
    if promoted:
        assert house.ota.action("promote", old) == {"ok": True}
    house.at(hours(5 if promoted else 49))
    alpha, other = house.sats["alpha"], house.sats["other"]
    alpha.health = "no network"                      # for another reason: it has nothing without a proof
    alpha.status()
    house.apt.upstream["libthing1"], house.flaws.severe = "2.0", {"libthing1"}
    assert house.ota.look()
    number = house.store.numbers()[-1]
    assert {c["name"] for c in house.store.record(number)["changes"]} == {"tool", "libthing1"}
    offer = other.status()
    assert offer["set"] == number
    other.apply(offer)
    assert number in lives(house, hours(25), lambda: True)
    assert alpha.set == old and house.device("alpha", "packages")["sick"]


def notices(house, kind="held_by_fault"):
    return [n for n in house.ota.view()["notices"] if n["kind"] == kind]


@pytest.mark.parametrize("gone", ["voice off", "no power"])
def test_a_hold_that_nobody_ends_is_told_after_a_day(house, gone):
    """One fault, and then nobody can know if it has passed."""
    numbers = both_alphas(house, "packages", "python")
    alpha = house.sats["alpha"]
    house.at(hours(4))                               # Telegram speaks at the end of each wait below
    alpha.health, since = "no network", house.now
    alpha.status()
    alpha.health = "voice_off"
    if gone == "no power":
        del house.sats["alpha"]
    polled = list(house.sats.values())
    house.pass_time(hours(23), *polled)
    assert notices(house) == [] and house.sent == []
    house.pass_time(hours(2), *polled)
    assert notices(house) == [{"kind": "held_by_fault", "sat_id": "sat-alpha", "detail": number, "since": since,
                               "part": part} for part, number in zip(PARTS, numbers)]
    assert len(house.sent) == 1 and "oficina" in house.sent[0]
    house.start()                                    # the server starts again: it was told already
    house.pass_time(hours(26), *polled)
    assert len(house.sent) == 1 and len(notices(house)) == 2
    alpha.health = "ok"
    alpha.status()
    assert notices(house) == []
    alpha.health = "no network"                      # another fault is another case
    alpha.status()
    house.pass_time(hours(25), *polled[-2:])
    assert len(notices(house)) == 2 and len(house.sent) == 2


def test_a_hold_of_a_broken_part_is_told_once_only(house):
    both_alphas(house, "packages", "python")
    house.at(hours(28))
    bad = house.release("python")
    house.sats["alpha"].status()
    house.sats["alpha"].tell("failed", bad, "python", "no wake words")
    lives(house, hours(30), lambda: True)
    assert notices(house) == [] and len(house.sent) == 1 and house.ota.overall() == "error"


def test_a_sick_alpha_that_holds_nothing_is_no_notice(house):
    house.sats["alpha"].health = "no network"
    house.pass_time(hours(30), *house.sats.values())
    assert notices(house) == [] and house.sent == []


def test_an_alpha_that_never_comes_back_does_not_hold_the_sets_for_ever(house):
    number, _ = both_alphas(house, "packages", "python")
    house.fault("alpha", at=hours(30))
    del house.sats["alpha"]
    house.at(hours(33))
    assert healthy_s(house, "packages", number) < hours(31)
    house.now += 7 * DAY_S
    house.stay(hours(19), *house.sats.values())
    assert house.offer("stable") == ("install", "packages")


@pytest.mark.parametrize("part", PARTS)
def test_a_set_without_a_way_back_is_told_and_does_not_go_to_stable(house, part):
    """After an OTA the old folder of libraries is gone."""
    (number,) = both_alphas(house, part)
    alpha = house.sats["alpha"]
    alpha.can_back = False
    house.device("alpha", part)["can_back"] = False
    house.at(hours(2))
    assert lives(house, hours(49), lambda: True) == set()
    assert house.device("alpha", part)["broken"] == number
    assert len(house.sent) == 1 and number in house.sent[0]
    assert "não há cópia" in house.sent[0] and "falhou" not in house.sent[0]       # nobody tried a way back
    assert next(t for t in house.ota.view()["targets"] if t["sat_id"] == "sat-alpha")["state"] == "error"
    before = healthy_s(house, part, number)
    lives(house, hours(1), lambda: False)
    assert healthy_s(house, part, number) > before + minutes(50)


def test_a_set_without_a_way_back_is_blamed_after_the_ones_that_can_go_back(house):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    house.sats["alpha"].can_back = False
    house.fault("alpha", at=hours(4))
    house.goes_back("alpha", "packages")
    house.stay(minutes(30), house.sats["alpha"])
    assert house.device("alpha", "python")["broken"] == house.sats["alpha"].python_set
    assert not house.failed("packages")


def test_a_part_that_is_broken_keeps_the_fault(house):
    number, _ = both_alphas(house, "packages", "python")
    house.at(hours(28))
    alpha, bad = house.sats["alpha"], house.release("python")
    assert house.offer("alpha") == ("install", "python")
    alpha.tell("failed", bad, "python", "no wake words")
    assert lives(house, hours(30), lambda: True) == set()
    assert alpha.set == number and not house.failed("packages")
    assert house.device("alpha", "python")["broken"] == bad and house.device("alpha", "packages")["go_back"] is None


def test_a_satellite_that_is_silent_in_an_installation_holds_the_other_part(house):
    number, _ = both_alphas(house, "packages", "python")
    house.at(hours(28))
    house.release("python")
    house.sats["alpha"].status()
    house.sats["alpha"].status(installing=True)
    house.now += minutes(16)
    house.ota.watch()
    before = healthy_s(house, "packages", number)
    house.stay(hours(30), house.sats["other"], house.sats["stable"])
    assert healthy_s(house, "packages", number) == before and house.offer("stable")[0] == "none"


def test_one_part_alone_holds_its_sets_as_stage_1_does(house):
    house.installs("alpha", "packages", at=0)
    house.sats["alpha"].health = "no network"
    house.sats["alpha"].status()
    assert ln.others(house.lanes, "packages", "sat-alpha")["fault"]
    assert not ln.others({"packages": house.lanes["packages"]}, "packages", "sat-alpha")["fault"]


# ---- the turn of each part

def test_a_part_that_is_refused_again_and_again_lets_the_other_go(house):
    alpha, tried = house.sats["alpha"], []
    house.release("packages", "python")
    for i in range(6):
        house.now += minutes(2)
        offer = alpha.status(install_requested=i == 0)
        tried.append(offer["part"])
        alpha.status(installing=True)
        alpha.tell("refused", offer["set"], offer["part"], "no space")
    assert tried == ["packages", "python"] * 3


def test_the_parts_take_turns(house):
    """More sets than a satellite may install: no part takes the whole limit of the day."""
    alpha, count = house.sats["alpha"], dict.fromkeys(PARTS, 0)
    house.installs("alpha", "packages", at=0)
    for half_day in range(1, 11):
        house.at(half_day * DAY_S / 2 - HOUR)
        house.release(*PARTS)                        # both wait for the end of the limit
        house.at(half_day * DAY_S / 2)
        offer = alpha.status()
        while offer["action"] == "install":
            count[offer["part"]] += 1
            offer = alpha.apply(offer)
    assert count == {"packages": 5, "python": 5}


# ---- a part that does not work

def broken(*args, **kw):
    raise OSError("record")


def test_an_open_offer_of_a_damaged_part_does_not_keep_the_other_from_its_turn(house, monkeypatch):
    house.release("python")
    assert house.offer("alpha") == ("install", "python")
    house.release("packages")
    hear = house.lanes["python"].hear
    monkeypatch.setattr(house.lanes["python"], "hear", broken)
    assert house.sats["alpha"].status(installing=True)["action"] == "none"     # it installs that part now
    assert house.offer("alpha") == ("install", "packages")
    house.sats["alpha"].apply(house.sats["alpha"].status())
    monkeypatch.setattr(house.lanes["python"], "hear", hear)
    assert house.offer("alpha") == ("install", "python")


def test_a_way_back_of_a_damaged_part_does_not_keep_the_other_from_its_turn(house, monkeypatch):
    number = house.installs("alpha", "python", at=0)
    second = house.installs("alpha", "packages", at=hours(1))
    assert house.ota.action("go_back", number, "sat-alpha") == {"ok": True}
    monkeypatch.setattr(house.lanes["python"], "hear", broken)
    house.sats["alpha"].status()
    assert house.ota.action("go_back", second, "sat-alpha") == {"ok": True}
    assert house.offer("alpha") == ("go_back", "packages")
    house.goes_back("alpha", "packages")
    house.sats["alpha"].status()
    house.release("packages")
    assert house.reason("alpha", "packages") == "daily_limit"      # and not `busy`


def test_a_fault_is_of_a_part_that_works_when_the_other_is_damaged(house, monkeypatch):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    monkeypatch.setattr(house.lanes["python"], "unproven", broken)
    house.fault("alpha", at=hours(4))
    assert house.offer("alpha") == ("go_back", "packages")


@pytest.mark.parametrize("part, other", [PARTS, PARTS[::-1]])
def test_a_damaged_part_shows_an_error_and_the_other_part_stays_on_the_page(house, monkeypatch, part, other):
    house.release(other)
    for name in ("absent", "view", "overall"):
        monkeypatch.setattr(house.lanes[part], name, broken)
    view = house.ota.view()
    target = view["targets"][0]
    assert target["state"] == "error" == house.ota.overall()
    assert {p["part"]: p["state"] for p in target["parts"]} == {part: "error", other: "waiting"}
    assert [s["part"] for s in view["sets"]] == [other]
    house.sats["alpha"].python = False              # an older program: that part is told that it is absent
    assert house.sats["alpha"].ask()["reason"] in ("", "up_to_date", None)


def test_a_damaged_part_does_not_stop_the_other(house, monkeypatch):
    house.release("packages", "python")
    for name in ("hear", "watch", "look"):
        monkeypatch.setattr(house.lanes["packages"], name, broken)
    assert house.offer("alpha") == ("install", "python")
    done = []
    monkeypatch.setattr(house.lanes["python"], "watch", lambda: done.append("watch"))
    monkeypatch.setattr(house.lanes["python"], "look", lambda full: done.append(full))
    with pytest.raises(OSError):
        house.ota.watch()
    with pytest.raises(OSError):
        house.ota.look(True)
    assert done == ["watch", True]
    monkeypatch.setattr(house.lanes["python"], "hear", broken)
    with pytest.raises(OSError):
        house.sats["alpha"].ask()


def test_a_report_of_a_part_that_did_not_start_does_not_stay_on_the_satellite(house):
    only = ln.Lanes({"packages": house.lanes["packages"]})
    report = {"id": "r-1", "sat_id": "sat-alpha", "set": "2027.01.06", "part": "python", "result": "installed",
              "stage": "", "error": None}
    assert only.report(report) == {"ok": True}
    assert only.status(house.sats["alpha"].message())["send"] == []


@pytest.mark.parametrize("damage", [OSError("record"), ValueError("record")])
def test_a_report_that_a_damaged_part_cannot_take_is_no_wrong_report(house, monkeypatch, damage):
    """ValueError says that the report is wrong (400). This one must come again, and be taken then."""
    alpha, number = house.sats["alpha"], house.release("python")
    alpha.change(alpha.status())

    def report(data):
        raise damage
    monkeypatch.setattr(house.lanes["python"], "report", report)
    with pytest.raises(Exception) as err:
        alpha.tell("installed", number, "python")
    assert not isinstance(err.value, ValueError)
    monkeypatch.undo()
    alpha.reports -= 1
    assert alpha.tell("installed", number, "python") == {"ok": True}
    assert house.device("alpha", "python")["can_back"]
    with pytest.raises(ValueError):
        house.ota.report({"sat_id": "sat-alpha"})


def test_a_look_that_one_part_skipped_is_asked_again(house):
    assert house.ota.look() is True
    house.busy.add(None)
    assert house.ota.look() is False


def test_one_blind_or_damaged_part_shows(house):
    assert not house.ota.blind and not house.ota.damaged
    house.lanes["python"]._blind_looks = 2
    house.lanes["python"].store.damaged = True
    assert house.ota.blind and house.ota.damaged


# ---- the page

def test_the_view_has_one_target_for_each_satellite(house):
    house.add("stable", "stable")
    old = house.installs("alpha", "packages", at=0)
    new = house.release("python")
    house.sats["alpha"].status()
    view = house.ota.view()
    assert set(view) == {"targets", "sets", "history", "audit", "notices", "behind", "testing", "held"}
    assert view["testing"] == [] == view["held"]
    assert [t["sat_id"] for t in view["targets"]] == ["sat-alpha", "sat-stable"]
    target = view["targets"][0]
    assert set(target) == {"sat_id", "name", "room", "channel", "set", "state", "proof", "held", "can_go_back",
                           "health", "reason", "blocked", "last_seen", "away", "parts"}
    assert target["state"] == "waiting" == house.ota.overall()       # the worst part: python has not installed
    assert [set(p) for p in target["parts"]] == [
        {"part", "set", "state", "proof", "held", "can_go_back", "reason", "blocked"}] * 2
    assert [(p["part"], p["set"], p["state"], p["can_go_back"]) for p in target["parts"]] == [
        ("packages", old, "in_proof", True), ("python", None, "waiting", False)]
    assert [(s["number"], s["part"]) for s in view["sets"]] == [(new, "python"), (old, "packages")]
    assert {e["part"] for e in view["history"]} == set(PARTS)
    assert {(n["kind"], n["part"]) for n in view["notices"]} == {("first_of_model", "python")}
    assert [e["at"] for e in view["history"]] == sorted((e["at"] for e in view["history"]), reverse=True)
    assert set(view["audit"]) == {"sat-alpha", "sat-stable"}
    assert [c["name"] for c in view["sets"][0]["changes"]] == ["lib-one"]


def test_the_page_tells_that_a_set_is_tested(house):
    house.installs("alpha", "packages", at=0)
    seen = []
    house.lanes["python"].box.check = lambda record, set_dir, snaps: seen.append(
        (house.ota.view()["testing"], record["number"])) or {}
    number = house.release("python")
    assert seen == [([{"set": number, "since": house.now, "part": "python"}], number)]
    assert house.ota.view()["testing"] == []


def test_the_page_tells_where_the_scores_were_not_compared(house):
    """One name for each satellite, whatever the number of words, and none for one where all were compared."""
    house.installs("alpha", "packages", at=0)

    def check(record, set_dir, snaps):
        record["scores"] = [{"sat_id": "sat-b", "word": "one", "not_compared": "few clips"},
                            {"sat_id": "sat-b", "word": "two", "not_compared": "no wake word model on the VM"},
                            {"sat_id": "sat-a", "not_compared": "few clips"},
                            {"sat_id": "sat-c", "word": "one", "worst": 0.001, "changed": 0}]
        return {}
    house.lanes["python"].box.check = check
    number = house.release("python")
    found = {s["number"]: s["not_compared"] for s in house.ota.view()["sets"]}
    assert found.pop(number) == ["sat-a", "sat-b"]
    assert set(map(tuple, found.values())) == {()}        # the packages have no scores


@pytest.mark.parametrize("first", [True, False])
def test_the_page_tells_why_a_library_that_failed_the_tests_is_held(house, first):
    """Its set was never closed, so no set of the view can say it. `first`: there is no set at all."""
    if not first:
        house.release("python")
    house.lanes["python"].box.check = lambda record, set_dir, snaps: {"lib-two": "program tests"}
    house.box.upstream["lib-two"] = "2.0"
    house.ota.look()
    view = house.ota.view()
    assert view["held"] == [{"part": "python", "name": "lib-two", "version": "2.0", "since": house.now, "reason": "program tests"}]
    assert len([s for s in view["sets"] if s["part"] == "python"]) == (0 if first else 1)
    assert "lib-two" not in [h["name"] for s in view["sets"] for h in s["held"]]
    house.lanes["python"].box.check = lambda record, set_dir, snaps: {}
    house.box.upstream["lib-two"] = "3.0"
    house.ota.look()
    assert house.ota.view()["held"] == []


def test_a_held_version_is_told_when_the_sets_have_only_another_one(house):
    older = house.release("python")
    house.lanes["python"].box.check = lambda record, set_dir, snaps: {"lib-one": "program tests"}
    house.box.upstream["lib-one"] = "3.0"
    house.ota.look()
    view = house.ota.view()
    assert [(c["name"], c["new"]) for s in view["sets"] if s["number"] == older for c in s["changes"]] == [("lib-one", "2.0")]
    assert [(h["name"], h["version"]) for h in view["held"]] == [("lib-one", "3.0")]
    assert [h for s in view["sets"] for h in s["held"]] == []       # one time, and not under a set with a good version


def test_a_held_package_of_a_set_is_told_there_only(house):
    house.installs("alpha", "packages", at=0)
    house.fault("alpha", at=0)
    offer = house.sats["alpha"].status()
    house.sats["alpha"].undo("packages")
    house.sats["alpha"].tell("went_back", offer["set"], "packages")
    house.sats["alpha"].health = "ok"
    house.sats["alpha"].status()
    view = house.ota.view()
    assert [h["name"] for s in view["sets"] for h in s["held"]] == ["tool"] and view["held"] == []


def test_an_older_set_is_offered_while_a_new_one_is_tested(house):
    older, seen = house.release("python"), []
    house.lanes["python"].box.check = lambda record, set_dir, snaps: seen.append(house.sats["alpha"].status()) or {}
    newer = house.release("python")
    assert [(o["action"], o["part"], o["set"]) for o in seen] == [("install", "python", older)]
    assert house.sats["alpha"].status()["set"] == newer


def test_a_status_while_a_look_closes_a_set_asks_again(house, monkeypatch):
    house.release("python")
    lane, seen = house.lanes["python"], []
    for name in ("freeze", "open"):      # before and after the test
        owner, name = (lane.box, name) if name == "freeze" else (lane, "_open")
        monkeypatch.setattr(owner, name, lambda *a, real=getattr(owner, name), **kw: (
            seen.append(house.reason("alpha", "python")), real(*a, **kw))[1])
    house.release("python")
    assert seen == ["changed", "changed"]


def test_a_plan_that_ends_after_the_test_asks_again(house, monkeypatch):
    """The look closes the set by then."""
    house.release("python")
    lane, seen = house.lanes["python"], []
    real = lane.box.plan

    def slow(*args):
        lane.testing = None
        return real(*args)

    def check(record, set_dir, snaps):
        with monkeypatch.context() as m:
            m.setattr(lane.box, "plan", slow)
            seen.append(house.reason("alpha", "python"))
        return {}

    lane.box.check = check
    house.release("python")
    assert seen == ["changed"] and house.offer("alpha") == ("install", "python")


def test_the_page_shows_the_real_health_while_a_fault_is_of_the_other_part(house):
    house.installs("alpha", "python", at=0)
    house.fault("alpha", at=0)
    assert house.device("alpha", "packages")["health"] == "voice_off"
    assert house.ota.view()["targets"][0]["health"] == "no network"
