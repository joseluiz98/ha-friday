"""System OTA orchestrator: random orders of events must never break its promises. Fixed seeds, so a failure repeats."""
import json
import os
import random

import pytest

from friday_agent_core.system_ota import ALPHA_SEEN_S, DAY_S, PARTS, PROOF_GAP_S, number_key
from friday_server_agent.system_ota import proof as pr
from friday_server_agent.system_ota import suspects
from tests.agents.test_system_ota_lanes import LIBS, House as TwoParts
from tests.agents.test_system_ota_orchestrator import BASE, HOUR, STEP, World

SEEDS = 200
LOST_FILES = (523, 1104, 1138)      # here a satellite was sent to a set whose files were gone
EVENTS = 45
PACKAGES = {**BASE, "libthing2": "1.0", "other": "1.0", "only-there": "1.0", "only-alpha": "1.0"}
PASS = HOUR // 2


def without(*names):
    return {k: v for k, v in PACKAGES.items() if k not in names}


class House:
    """A world with four satellites that behave as real ones do, and what the test itself knows about the sets."""

    def __init__(self, tmp, seed):
        self.r = random.Random(seed)
        self.w = World(tmp)
        self.keep, self.saved = False, ""
        self.fast_disk()
        self.w.apt.upstream = dict(PACKAGES)
        self.w.rooms["sat-new"] = "sala de teste"
        self.sats = [self.w.sat("sat-alpha", "alpha", installed=without("only-there", "other")),
                     self.w.sat("sat-other", "alpha", installed=without("only-there")),
                     self.w.sat("sat-stable", "stable", installed=without("only-alpha")),
                     self.w.sat("sat-new", "stable", installed=without("only-there", "libthing2"))]
        self.before = {}            # sat -> (installed, set) for its way back
        self.off = set()
        self.version, self.new = 1, 0
        self.failed, self.stopped, self.promoted = set(), set(), set()
        self.doubts = {}            # (sat, package, version) that failed on an alpha -> when it installed it again
        self.locked = set()         # (sat, package, version) that dpkg-repack cannot pack
        self.log = []
        self.next = self.choose()

    def fast_disk(self):
        """save() keeps the text, and only when a restart can come before the next event: thousands of files are slow.
        A restart writes the last text to the disk first."""
        store = self.w.store

        def save():
            if self.keep:
                with store.lock:
                    self.saved = json.dumps(store.data)

        store.save = save

    # - the promises -

    def names(self, number):
        return {c["name"] for c in self.w.store.record(number)["changes"]}

    def check_offer(self, sat, offer):
        assert offer["reason"] != "plan_failed", "the files of its set are gone"
        number, held = offer["set"], self.w.store.data["held"]
        for item in offer["install"] if offer["kind"] == "set" else []:
            assert item["name"] not in held or float(item["version"]) > float(held[item["name"]]["version"]), \
                "a version that failed was offered again"
        if sat.channel != "stable" or offer["action"] != "install":
            return
        assert number not in self.failed, "a failed set reached stable"
        if number not in self.promoted:
            for (who, name, version), again in self.doubts.items():      # `again`: since when it is well with it
                assert not any((i["name"], i["version"]) == (name, version) for i in offer["install"]) or (
                    again is not None and self.w.now - again >= PASS), f"{name} {version} failed on {who}, not cleared"
        for stopped in self.stopped:
            assert number_key(number) < number_key(stopped) or not self.names(number) & self.names(stopped), \
                "a stopped change reached stable"
        if number not in self.promoted:
            record = self.w.store.record(number)
            need = pr.PROOF_SEVERE_S if record["severe"] else pr.PROOF_S
            assert self.w.now - record["closed_at"] >= need, "a set reached stable before its proof"
            assert pr.complete(self.w.ota._proofs()[number])

    def check_view(self):
        view = self.w.ota.view()
        assert self.w.ota.overall() in {"error", "held", "no_alpha", "waiting", "in_proof", "current"}
        states = {t["sat_id"]: t["state"] for t in view["targets"]}
        for sat in self.sats:
            if sat.id not in states or sat in self.off:
                continue
            missing = [n for n in self.w.store.numbers()
                       if (sat.set is None or number_key(n) > number_key(sat.set))
                       and any(c["name"] in sat.installed and float(sat.installed[c["name"]]) < float(c["new"])
                               for c in self.w.store.record(n)["changes"])]
            if missing and self.w.store.data["devices"][sat.id]["set"] == sat.set:
                assert states[sat.id] != "current", (sat.id, sat.set, missing)

    # - the events -

    def runs_it(self, sat):
        for (who, name, version), since in self.doubts.items():
            if who == sat.id and since is None and sat.installed.get(name) == version:
                self.doubts[who, name, version] = self.w.now

    def status(self, sat=None):
        sat = sat or self.r.choice(self.sats)
        if sat in self.off:
            return
        self.runs_it(sat)
        offer = sat.status(install_requested=self.r.random() < 0.1)
        self.check_offer(sat, offer)
        if offer["action"] != "none":
            shown = {t["sat_id"]: t["state"] for t in self.w.ota.view()["targets"]}
            assert shown[sat.id] != "current"
        if offer["action"] == "none" or self.r.random() < 0.2:
            return
        self.act(sat, offer)

    def act(self, sat, offer, luck=None):
        number, luck = offer["set"], self.r.random() if luck is None else luck
        if offer["action"] == "go_back":
            if luck < 0.15:
                sat.report("refused", number, "low voltage")
            elif luck < 0.2:
                sat.report("failed", number, "boom")
            else:
                sat.installed, sat.set = self.before.pop(sat.id, (sat.installed, None))
                if self.r.random() < 0.7:
                    sat.health = "ok"
                sat.report("went_back", self.r.choice([number, None]))
            return
        locked = [i["name"] for i in offer["install"]
                  if (sat.id, i["name"], sat.installed.get(i["name"])) in self.locked]
        if locked and offer["kind"] == "set":
            sat.report("refused", number, f"cannot repack {locked[0]}", stage="back")
        elif luck < 0.1:
            sat.report("refused", number, "no space")
        elif luck < 0.3:
            self.broke(sat, offer)
            if luck >= 0.27 and offer["kind"] == "set" and self.r.random() < 0.5:
                self.install(sat, offer)        # the way back failed: it keeps the new versions
            sat.report("went_back" if luck < 0.27 else "failed", number, "health")
        else:
            if offer["kind"] == "set":
                self.before[sat.id] = (dict(sat.installed), sat.set)
            self.install(sat, offer)
            sat.report("installed", number)
        if self.r.random() < 0.2:
            sat.reports -= 1        # the same report again
            sat.report("went_back", number)

    def broke(self, sat, offer):
        if sat.channel == "alpha" and offer["kind"] == "set":
            self.failed.add(offer["set"])
            self.doubts.update({(sat.id, i["name"], i["version"]): None for i in offer["install"]})

    def install(self, sat, offer):
        for item in offer["install"]:
            sat.installed[item["name"]] = item["version"]
        sat.set = offer["set"]

    def dead_after_reboot(self):
        """A satellite starts an installation with a reboot and says nothing for 16 minutes, or never again."""
        sat = self.r.choice([s for s in self.sats if s.channel == "alpha"] or self.sats)
        if sat in self.off:
            return
        self.w.apt.reboot = True
        self.w.ota._plans.clear()
        offer = sat.status()
        self.w.apt.reboot = False
        self.w.ota._plans.clear()
        self.check_offer(sat, offer)
        if offer["action"] != "install":
            return
        sat.installing = True
        sat.status()
        sat.installing = False
        if self.r.random() < 0.4:            # the server was off meanwhile: that is no silence of the satellite
            before = set(self.w.store.data["devices"][sat.id]["doubts"])
            self.saved = json.dumps(self.w.store.data)
            self.w.now += self.r.choice([16 * 60, 3 * HOUR])
            self.restart()
            self.w.ota.watch()
            assert set(self.w.store.data["devices"][sat.id]["doubts"]) <= before, "blamed for a stop of the server"
            self.act(sat, offer, luck=0.9)
            return
        self.w.now += 16 * 60
        self.w.ota.watch()
        self.broke(sat, offer)
        if self.r.random() < 0.5 and offer["kind"] == "set":
            self.install(sat, offer)
        if self.r.random() < 0.4:
            self.off.add(sat)

    def replaced(self):
        """A satellite is thrown away, and another one comes with another id. The old record stays."""
        at = self.r.randrange(len(self.sats))
        old = self.sats[at]
        self.new += 1
        self.w.rooms[f"sat-new-{self.new}"] = "sala de teste"
        self.sats[at] = self.w.sat(f"sat-new-{self.new}", old.channel, installed=dict(old.installed))

    def stop_the_try(self):
        number = (self.w.store.data["search"] or {}).get("set")
        if number and self.w.ota.action("stop", number)["ok"]:
            self.stopped.add(number)

    def locks(self):
        """dpkg-repack cannot pack a package any more, or what kept it from that has passed."""
        if self.locked and self.r.random() < 0.4:
            self.locked.discard(self.r.choice(sorted(self.locked)))
            return
        sat = self.r.choice(self.sats)
        name = self.r.choice(sorted(sat.installed))
        self.locked.add((sat.id, name, sat.installed[name]))

    def newer(self):
        self.version += 1
        for name in self.r.sample(sorted(PACKAGES), self.r.randint(1, 3)):
            self.w.apt.upstream[name] = f"{self.version}.0"
            self.w.flaws.severe = {name} if self.r.random() < 0.2 else set()

    def look(self):
        self.w.apt.broken = {"only-there"} if self.r.random() < 0.05 else set()
        before = self.saved
        self.w.ota.look()
        if self.r.random() < 0.1:       # the power went in the middle: the record of a set is there, the state is not
            self.saved = before
            self.restart()

    def owner(self):
        numbers = self.w.store.numbers()
        if not numbers:
            return
        name, number = self.r.choice(["promote", "stop", "resume", "resume", "go_back"]), self.r.choice(numbers[-4:])
        if name == "resume" and self.stopped:
            number = self.r.choice(sorted(self.stopped))
        sat = self.r.choice(self.sats)
        if name == "go_back":
            self.w.ota.action(name, None, sat.id)
        elif self.w.ota.action(name, number)["ok"]:
            {"promote": self.promoted.add, "stop": self.stopped.add, "resume": self.stopped.discard}[name](number)
            if name == "promote":
                self.failed.discard(number)
                mine = {(c["name"], c["new"]) for c in self.w.store.record(number)["changes"]}
                self.doubts = {k: v for k, v in self.doubts.items() if k[1:] not in mine}

    def both_fail(self):
        """Two alphas are offered a set at one time, and both fail with what each of them got. One may not come back
        for a long time."""
        two = [s for s in self.sats if s.channel == "alpha" and s not in self.off]
        offers = [(sat, sat.status()) for sat in self.r.sample(two, len(two))]
        for sat, offer in offers:
            if offer["action"] == "install":
                self.act(sat, offer, luck=0.2)
                if self.r.random() < 0.7:
                    self.off.add(sat)

    def channel(self):
        """The owner moves a satellite to the other channel, also in the middle of an installation."""
        sat = self.r.choice(self.sats)
        if sat in self.off:
            return
        offer = sat.status()
        self.check_offer(sat, offer)
        was, sat.channel = sat.channel, "stable" if sat.channel == "alpha" else "alpha"
        if offer["action"] == "install" and self.r.random() < 0.5:
            sat.installing = True
            sat.status()
            sat.installing = False
            now, sat.channel = sat.channel, was
            self.act(sat, offer)           # the offer was for the channel of before
            sat.channel = now

    def health(self):
        self.r.choice(self.sats).health = self.r.choice(["ok", "ok", "ok", "no network", "voice_off",
                                                         "program not answering"])

    def away(self):
        sat = self.r.choice(self.sats)
        self.off ^= {sat}

    def time(self):
        if self.r.random() < 0.1:
            self.w.now += self.r.choice([HOUR, DAY_S, 8 * DAY_S])
            return
        for sat in self.sats:
            if self.r.random() < 0.5:
                sat.health = "ok"
        for _ in range(self.r.randint(3, 15)):
            self.w.now += STEP
            for sat in self.sats:
                self.status(sat)

    def restart(self):
        with open(os.path.join(self.w.store.root, "state.json"), "w", encoding="utf-8") as f:
            f.write(self.saved)       # what the last call saved, and nothing that it forgot
        self.w.start()
        self.fast_disk()

    def watch(self):
        self.w.ota.watch()

    def choose(self):
        return self.r.choices([self.status, self.newer, self.look, self.owner, self.health, self.away, self.time,
                                self.restart, self.watch, self.channel, self.both_fail, self.dead_after_reboot,
                                self.replaced, self.stop_the_try, self.locks],
                               [4, 3, 5, 1.5, 1.5, 1, 7, 1, 1, 0.5, 2, 0.7, 0.2, 0.3, 0.6])[0]

    def step(self):
        event, self.next = self.next, self.choose()
        self.keep = event == self.look or self.next == self.restart
        if self.keep:
            self.saved = json.dumps(self.w.store.data)
        self.log.append(event.__name__)
        event()
        self.check_view()

    def settle(self):
        """The satellites work, nothing new comes, and the owner does nothing but undo a stop. Every alpha that is
        there must then clear, or see held, each version that failed on it, unless a newer one took its place. No
        package stays held because it could not be repacked."""
        for number in sorted(self.stopped):
            self.w.ota.action("resume", number)
        self.stopped.clear()
        self.locked.clear()
        self.w.apt.broken, self.off = set(), set()
        for sat in self.sats:
            sat.health = "ok"
        for day in range(40):
            for step in range(8):
                self.w.now += STEP
                for sat in self.sats:
                    self.runs_it(sat)
                    offer = sat.status()
                    self.check_offer(sat, offer)
                    if offer["action"] != "none":
                        self.act(sat, offer, luck=0.9)
                if step in (0, 4):
                    self.w.ota.look()
            left = self.left()
            if not left:
                return
            self.w.now += DAY_S
        raise AssertionError(f"doubted for ever: {left}")

    def left(self):
        data = self.w.store.data
        left = []
        for sat in self.sats:
            for key in data["devices"][sat.id]["doubts"] if sat.channel == "alpha" else []:
                name, version = key.split(" ")
                if self.w.apt.upstream[name] == version \
                        and data["held"].get(name, {}).get("version") != version:
                    left.append((sat.id, key))
        return left + [name for name, note in data["cannot_repack"].items() if not note["over"]]


def one_part(tmp, seed):
    """One sequence. Gives the house at its end."""
    house = House(tmp, seed)
    try:
        for _ in range(EVENTS):
            house.step()
        if seed % 5 == 0:
            house.settle()
    except Exception as err:
        raise AssertionError(f"seed {seed}, after {house.log}") from err
    return house


@pytest.fixture
def short_proofs(monkeypatch):
    """The days of a proof, in fewer steps."""
    monkeypatch.setattr(pr, "PROOF_S", 2 * HOUR)
    monkeypatch.setattr(pr, "PROOF_SEVERE_S", HOUR)
    monkeypatch.setattr(suspects, "PASS_S", PASS)


@pytest.mark.parametrize("part", range(10))
def test_random_orders_of_events_keep_the_promises(tmp_path, short_proofs, part):
    reached = 0
    for seed in range(part * SEEDS // 10, (part + 1) * SEEDS // 10):
        reached += any(s.set for s in one_part(tmp_path / str(seed), seed).sats[2:])
    assert reached > 2              # sets do reach the stable satellite: the promises are not kept by standing still


@pytest.mark.parametrize("seed", LOST_FILES)
def test_the_orders_that_lost_the_files_of_a_set(tmp_path, short_proofs, seed):
    one_part(tmp_path, seed)


# ---- two parts

class TwoPartHouse:
    """Four satellites with two parts, one of them with a program of stage 1, and what the test itself counts."""

    def __init__(self, tmp, seed):
        self.r = random.Random(seed)
        self.h = TwoParts(tmp)
        self.saved = {}
        self.fast_disk()
        self.sats = [self.h.add("alpha"), self.h.add("other"), self.h.add("stable", "stable"),
                     self.h.add("old", "stable", python=False)]
        self.runs = {}                  # sat -> the offer that it installs now
        self.done = {s.id: [] for s in self.sats}      # the time of each installation, whatever its part
        self.off, self.promoted, self.log = set(), set(), []
        self.bad = {}                   # (package, version) -> the satellites that it makes sick, and after how long
        self.sick_at = {}               # (sat, package, version) -> since when it is sick with it
        self.open = {}                  # alpha with a fault -> {(part, set): the proof of it when the fault came}
        self.seen, self.unowned = {}, {}               # sat -> last status; since when nobody has its fault
        self.turns = {}                 # (sat, part) -> tries of the other part while this one waits

    def fast_disk(self):
        """As House.fast_disk(): the text of the last save goes to the disk before a restart."""
        for part, lane in self.h.lanes.items():
            def save(part=part, store=lane.store):
                self.saved[part] = json.dumps(store.data)
            lane.store.save = save

    def restart(self):
        for part, text in self.saved.items():
            path = os.path.join(self.h.lanes[part].store.root, "state.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        self.h.start()
        self.fast_disk()

    def lane(self, offer):
        return self.h.lanes[offer["part"]]

    # - the promises -

    def devices(self, sat):
        return {p: lane.store.data["devices"].get(sat.id) for p, lane in self.h.lanes.items()
                if p == "packages" or sat.python}

    def has(self, sat):
        """The sets that this satellite runs, whole or in part: {(part, set)}. What a proven set brought is good."""
        there = {"packages": (sat.installed, sat.set), **({"python": (sat.libs, sat.python_set)} if sat.python else {})}
        out = set()
        for part, (runs, mine) in there.items():
            proofs, changes = self.h.lanes[part]._proofs(), {}
            for n in proofs:
                changes[n] = {(c["name"], float(c["new"])) for c in self.h.lanes[part].store.record(n)["changes"]}
            good = {v for n, p in proofs.items() if pr.proven(p) and not p.failed for v in changes[n]}
            doubtful = {name: float(v) for name, v in runs.items() if (name, float(v)) not in good}
            out |= {(part, n) for n in proofs if n == mine or any(
                doubtful.get(name, 0) >= v for name, v in changes[n] - good)}
        return out

    def check_fault(self, sat, before):
        """From the start of a fault to its verdict: one part has it, and no unproven set of this alpha gets proof."""
        devices, late = self.devices(sat), self.h.now - self.seen.get(sat, 0) > PROOF_GAP_S
        self.seen[sat] = self.h.now
        if sat.channel != "alpha" or sat in self.runs or sat.health == "voice_off":
            self.unowned.pop(sat, None)
            return
        backs = [p for p, d in devices.items() if d["go_back"] and d["go_back"]["why"] == "fault"]
        if sat.health == "ok":
            self.unowned.pop(sat, None)
            if not any(not devices[p]["go_back"]["judged"] for p in backs):
                self.open.pop(sat, None)
            return
        self.open.setdefault(sat, {})
        assert [d["health"] for d in devices.values()].count(sat.health) == 1, "a fault of no part, or of two"
        broken = [p for p, d in before.items() if d["broken"]]
        if broken and not any(d["go_back"] for d in before.values()):
            assert not set(backs) - set(broken), "blamed for the fault of a part that is broken"
        owned = any(d["go_back"] or d["broken"] for d in devices.values())
        if owned or late or not any(self.h.lanes[p].unproven(d["set"]) for p, d in devices.items()):
            self.unowned.pop(sat, None)
        elif self.h.now - self.unowned.setdefault(sat, self.h.now) > 25 * 60:
            raise AssertionError("nobody has the fault")

    def check_proofs(self):
        for sat, held in self.open.items():
            if self.h.now - self.seen[sat] > ALPHA_SEEN_S:
                held.clear()
                continue
            has = self.has(sat)
            for key in [k for k in held if k not in has or k[1] in self.promoted]:
                del held[key]
            for part, n in has:
                proof = self.h.lanes[part]._proofs()[n]
                if (part, n) in held:
                    assert proof.healthy_s == held[part, n], f"{n} got proof with {sat.id} sick"
                elif not pr.proven(proof):
                    held[part, n] = proof.healthy_s

    def check(self, sat, offer):
        devices = {p: lane.store.data["devices"].get(sat.id) for p, lane in self.h.lanes.items()}
        busy = [p for p, d in devices.items() if d and (d["installing"] or d["offer_open"] or d["go_back"])]
        assert len(busy) <= 1, f"two parts at the same time: {busy}"
        assert sat.python or offer["part"] == "packages" and not offer["send"]
        assert "plan_failed" not in [d["reason"] for d in devices.values() if d], "the files of its set are gone"
        if sat in self.runs:
            assert offer["action"] == "none", "an offer in the middle of an installation"
        if offer["action"] != "install":
            return
        number, record = offer["set"], self.lane(offer).store.record(offer["set"])
        recent = [t for t in self.done[sat.id] if self.h.now - t < DAY_S]
        assert offer["manual"] or record["severe"] or len(recent) < 2, "three installations in one day"
        if sat.channel == "stable" and number not in self.promoted:
            proof = self.lane(offer)._proofs()[number]
            assert pr.complete(proof) and not proof.failed, "a set reached stable before its proof"
            for sick, held in self.open.items():
                assert (offer["part"], number) not in held, f"stable gets what {sick.id} is sick with"
                doubts = (self.devices(sick).get(offer["part"]) or {"doubts": {}})["doubts"]
                assert not doubts.keys() & {f"{i['name']} {i['version']}" for i in offer["install"]}

    def ask(self, sat, **extra):
        self.falls_sick(sat)
        before = {p: dict(d) for p, d in self.devices(sat).items() if d}
        offer = sat.status(installing=sat in self.runs, **extra)
        self.check_fault(sat, before)
        self.check_proofs()
        self.check(sat, offer)
        for part, d in self.devices(sat).items():
            if d["reason"] != "busy":
                self.turns[sat, part] = 0
        return offer

    def falls_sick(self, sat):
        """A bad version shows itself some time after it was installed, and again after each other `ok`."""
        for name, version in [*sat.installed.items(), *sat.libs.items()]:
            who, after = self.bad.get((name, version), ((), 0))
            if sat.id in who and self.h.now >= self.sick_at.setdefault((sat, name, version), self.h.now + after):
                sat.health = "no network"

    # - the events -

    def status(self):
        sat = self.r.choice(self.sats)
        if sat in self.off:
            return
        if sat in self.runs:
            self.ends(sat)
        offer = self.ask(sat, install_requested=self.r.random() < 0.05)
        if self.r.random() < 0.8:
            self.act(sat, offer)

    def act(self, sat, offer):
        if offer["action"] == "go_back" and self.r.random() < 0.8:
            if offer["part"] not in sat.before or self.r.random() < 0.15:
                sat.tell("refused", offer["set"], offer["part"], "low voltage")
                return
            sat.undo(offer["part"])
            sat.health = "ok" if self.r.random() < 0.7 else sat.health
            sat.tell("went_back", offer["set"], offer["part"])
        elif offer["action"] == "install":
            self.runs[sat] = offer
            self.ask(sat)

    def ends(self, sat, luck=None):
        offer, luck = self.runs.pop(sat), self.r.random() if luck is None else luck
        for part, d in self.devices(sat).items():
            if part != offer["part"] and d["reason"] == "busy":
                self.turns[sat, part] = self.turns.get((sat, part), 0) + 1
                assert self.turns[sat, part] <= 2, f"{part} waits for ever"
        if luck < 0.1:
            sat.tell("refused", offer["set"], offer["part"], "no space")
            return
        if offer["kind"] == "set":
            self.done[sat.id].append(self.h.now)
        if luck < 0.3:
            sat.tell("went_back", offer["set"], offer["part"], "health")
            return
        if luck < 0.34:
            if self.r.random() < 0.5:
                sat.change(offer)
            sat.health = "no network"
            sat.tell("failed", offer["set"], offer["part"], "boom")
            return
        sat.change(offer)
        sat.tell("installed", offer["set"], offer["part"])
        if self.r.random() < 0.2:
            sat.health = "no network"

    def release(self):
        for part in self.r.sample(PARTS, self.r.randint(1, 2)):
            upstream = (self.h.apt if part == "packages" else self.h.box).upstream
            name = self.r.choice(["tool", "libthing1"] if part == "packages" else sorted(LIBS))
            upstream[name] = f"{float(upstream[name]) + 1}"
            self.h.flaws.severe = {name} if self.r.random() < 0.15 else set()
            if self.r.random() < 0.2:
                self.bad[name, upstream[name]] = (self.r.choice([("sat-alpha",), ("sat-other",),
                                                                 ("sat-alpha", "sat-other", "sat-stable")]),
                                                  self.r.choice([0, HOUR, 1.9 * HOUR]))
        self.h.ota.look()

    def silent(self):
        """A satellite that installs gives no answer for 16 minutes: only that part is blamed."""
        if not self.runs:
            return
        sat, offer = self.r.choice(sorted(self.runs.items(), key=lambda run: run[0].id))
        other = next(lane for part, lane in self.h.lanes.items() if part != offer["part"])

        def blamed():                   # here only: another satellite may be silent too, with that part
            d = other.store.data["devices"].get(sat.id) or {}
            return json.dumps([d.get("broken"), d.get("doubts")])
        before = blamed()
        self.h.now += 16 * 60
        self.h.ota.watch()
        assert blamed() == before, "the other part was blamed for a silence"

    def owner(self):
        name, part = self.r.choice(["promote", "stop", "resume", "resume", "go_back"]), self.r.choice(PARTS)
        numbers = self.h.lanes[part].store.numbers()
        if name == "go_back":
            self.h.ota.action(name, None, self.r.choice(self.sats).id, part)
        elif numbers and self.h.ota.action(name, number := self.r.choice(numbers[-3:]))["ok"] and name == "promote":
            self.promoted.add(number)

    def health(self):
        self.r.choice(self.sats).health = self.r.choice(["ok", "ok", "no network", "voice_off"])

    def program(self):
        """An OTA: the libraries stay and their way back is gone, or an older program comes back for some time."""
        sat = self.r.choice(self.sats[:3])
        if sat not in self.runs:
            sat.can_back = False
            sat.python = self.r.random() < 0.7
            self.unowned.pop(sat, None)

    def away(self):
        self.off ^= {self.r.choice(self.sats)}

    def time(self):
        for sat in self.sats:
            if self.r.random() < 0.5:
                sat.health = "ok"
        if self.r.random() < 0.1:
            self.h.now += self.r.choice([HOUR, DAY_S])
        for _ in range(self.r.randint(3, 20)):
            self.h.now += STEP
            for sat in self.sats:
                if sat in self.off:
                    continue
                if sat in self.runs:
                    self.ends(sat)
                self.act(sat, self.ask(sat))

    def step(self):
        event = self.r.choices([self.status, self.release, self.owner, self.health, self.program, self.away, self.time,
                                self.restart, self.silent], [5, 4, 1.5, 1.5, 0.7, 1, 6, 1, 1])[0]
        self.log.append(event.__name__)
        event()
        view = self.h.ota.view()
        assert len({t["sat_id"] for t in view["targets"]}) == len(view["targets"])
        assert len({s["number"] for s in view["sets"]}) == len(view["sets"])

    def settle(self):
        """Nothing new comes and all satellites work: no part keeps the other from its turn for ever."""
        self.off.clear()
        self.bad.clear()
        for lane in self.h.lanes.values():
            for number in lane.store.numbers():
                self.h.ota.action("resume", number)
        for sat in self.sats:
            sat.health = "ok"
            sat.python = sat is not self.sats[3]
        for _ in range(30):
            for step in range(8):
                self.h.now += STEP
                for sat in self.sats:
                    if sat in self.runs:
                        self.ends(sat, luck=0.9)
                        sat.health = "ok"
                    offer = self.ask(sat)
                    if offer["action"] == "go_back" and offer["part"] in sat.before:
                        sat.undo(offer["part"])
                        sat.tell("went_back", offer["set"], offer["part"])
                    elif offer["action"] == "install":
                        self.runs[sat] = offer
                if step in (0, 4):
                    self.h.ota.look()
            self.h.now += DAY_S
        states = {(t["sat_id"], p["part"]): p["state"] for t in self.h.ota.view()["targets"] for p in t["parts"]}
        assert set(states.values()) <= {"current", "in_proof", "held"}, states


def two_parts(tmp, seed):
    """One sequence. Gives the house at its end."""
    house = TwoPartHouse(tmp, seed)
    try:
        for _ in range(EVENTS):
            house.step()
        if seed % 5 == 0:
            house.settle()
    except Exception as err:
        raise AssertionError(f"seed {seed}, after {house.log}") from err
    return house


@pytest.mark.parametrize("group", range(6))
def test_random_orders_over_two_parts_keep_the_promises(tmp_path, short_proofs, group):
    reached = {part: 0 for part in PARTS}
    for seed in range(group * 15, (group + 1) * 15):
        stable = two_parts(tmp_path / str(seed), seed).sats[2]
        reached["packages"] += stable.set is not None
        reached["python"] += stable.python_set is not None
    assert min(reached.values()) > 2, reached
