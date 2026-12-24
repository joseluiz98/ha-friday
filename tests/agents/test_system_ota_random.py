"""System OTA orchestrator: random orders of events must never break its promises. Fixed seeds, so a failure repeats."""
import json
import os
import random

import pytest

from friday_agent_core.system_ota import DAY_S, number_key
from friday_server_agent.system_ota import proof as pr
from friday_server_agent.system_ota import suspects
from tests.agents.test_system_ota_orchestrator import BASE, HOUR, STEP, World

SEEDS = 200
EVENTS = 45
PACKAGES = {**BASE, "libthing2": "1.0", "other": "1.0", "only-there": "1.0"}


class House:
    """A world with three satellites that behave as real ones do, and what the test itself knows about the sets."""

    def __init__(self, tmp, seed):
        self.r = random.Random(seed)
        self.w = World(tmp)
        self.fast_disk()
        self.w.apt.upstream = dict(PACKAGES)
        few = {k: v for k, v in PACKAGES.items() if k != "only-there"}
        self.sats = [self.w.sat("sat-alpha", "alpha", installed=few), self.w.sat("sat-other", "alpha", installed=few),
                     self.w.sat("sat-stable", "stable", installed=PACKAGES)]
        self.before = {}            # sat -> (installed, set) for its way back
        self.off = set()
        self.version = 1
        self.failed, self.stopped, self.promoted = set(), set(), set()
        self.log = []

    def fast_disk(self):
        """save() keeps the text; a restart writes it to the disk first. Writing thousands of files is slow."""
        store = self.w.store

        def save():
            with store.lock:
                self.saved = json.dumps(store.data)

        store.save = save
        save()

    # - the promises -

    def names(self, number):
        return {c["name"] for c in self.w.store.record(number)["changes"]}

    def check_offer(self, sat, offer):
        number, held = offer["set"], self.w.store.data["held"]
        for item in offer["install"] if offer["kind"] == "set" else []:
            assert item["name"] not in held or float(item["version"]) > float(held[item["name"]]["version"]), \
                "a version that failed was offered again"
        if sat.channel != "stable" or offer["action"] != "install":
            return
        assert number not in self.failed, "a failed set reached stable"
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

    def status(self, sat=None):
        sat = sat or self.r.choice(self.sats)
        if sat in self.off:
            return
        offer = sat.status(install_requested=self.r.random() < 0.1)
        self.check_offer(sat, offer)
        if offer["action"] != "none":
            shown = {t["sat_id"]: t["state"] for t in self.w.ota.view()["targets"]}
            assert shown[sat.id] != "current"
        if offer["action"] == "none" or self.r.random() < 0.2:
            return
        self.act(sat, offer)

    def act(self, sat, offer):
        number, luck = offer["set"], self.r.random()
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
        if luck < 0.1:
            sat.report("refused", number, "no space")
        elif luck < 0.3:
            if sat.channel == "alpha" and offer["kind"] == "set":
                self.failed.add(number)
            sat.report("went_back" if luck < 0.27 else "failed", number, "health")
        else:
            if offer["kind"] == "set":
                self.before[sat.id] = (dict(sat.installed), sat.set)
            for item in offer["install"]:
                sat.installed[item["name"]] = item["version"]
            sat.set = number
            sat.report("installed", number)
        if self.r.random() < 0.2:
            sat.reports -= 1        # the same report again
            sat.report("went_back", number)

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
        sat = self.r.choice(self.sats)
        if name == "go_back":
            self.w.ota.action(name, None, sat.id)
        elif self.w.ota.action(name, number)["ok"]:
            {"promote": self.promoted.add, "stop": self.stopped.add, "resume": self.stopped.discard}[name](number)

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
        for _ in range(self.r.randint(3, 15)):
            self.w.now += STEP
            for sat in self.sats:
                self.status(sat)

    def restart(self):
        with open(os.path.join(self.w.store.root, "state.json"), "w", encoding="utf-8") as f:
            f.write(self.saved)       # what the last call saved, and nothing that it forgot
        self.w.start()
        self.fast_disk()

    def step(self):
        event = self.r.choices([self.status, self.newer, self.look, self.owner, self.health, self.away, self.time,
                                self.restart, self.w.ota.watch], [4, 3, 5, 2, 2, 1, 6, 1, 1])[0]
        self.log.append(event.__name__)
        event()
        self.check_view()


@pytest.mark.parametrize("part", range(10))
def test_random_orders_of_events_keep_the_promises(tmp_path, monkeypatch, part):
    monkeypatch.setattr(pr, "PROOF_S", 2 * HOUR)            # the days of a proof, in fewer steps
    monkeypatch.setattr(pr, "PROOF_SEVERE_S", HOUR)
    monkeypatch.setattr(suspects, "PASS_S", HOUR // 2)
    reached = 0
    for seed in range(part * SEEDS // 10, (part + 1) * SEEDS // 10):
        house = House(tmp_path / str(seed), seed)
        try:
            for _ in range(EVENTS):
                house.step()
        except Exception as err:
            raise AssertionError(f"seed {seed}, after {house.log}") from err
        reached += house.sats[2].set is not None
    assert reached > 2              # sets do reach the stable satellite: the promises are not kept by standing still
