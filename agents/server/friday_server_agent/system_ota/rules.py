"""The rules of the System OTA that join the satellites and the sets (spec 2026-12-23 §5, §12): what a satellite lacks,
which alpha proves a set, when a set goes back and what a failure holds. The caller holds `store.lock`.

Each fact has one place. A set is failed when its proof says so, or while a satellite goes back from it because of a
fault: when that fault turns out not to be of the set, there is nothing to undo. Every failure in alpha goes through
_failed().
"""
from __future__ import annotations

from dataclasses import asdict

from friday_agent_core.system_ota import ALPHA_SEEN_S, DAY_S, FAULT_S, PROOF_GAP_S, number_key

from .. import satellite_names
from ..ota import notify as nt
from . import packages as pk
from . import proof as pr
from . import suspects
from .versions import newer

HEALTHY = "ok"                      # the `health` of a satellite that works
VOICE_OFF = "voice_off"             # the owner switched the voice off: it proves nothing, and it is not a fault
PROGRAM_DEAD = "program not answering"
JUDGE_S = DAY_S                     # a way back after a fault without a verdict this long: the set is guilty

_NEW_DEVICE = {
    "channel": "stable", "set": None, "previous": None, "can_back": False, "board": None, "model": None,
    "health": HEALTHY, "installing": False, "last_seen": 0, "sha": None, "snapshot_sha": None, "unbound": False,
    "stale": False, "has_repack": True, "audit": None, "history": [], "installed_count": 0, "held_sets": [],
    "offered": None, "earlier": [], "no_change": None, "go_back": None, "fault_since": None, "reboot": None,
    "broken": False, "blocked": None, "reason": None, "waiting_since": None, "install_requested": False,
    "pressed": False, "refused": 0, "refused_at": 0, "refused_why": "", "report_ids": [], "boot_id": None,
}


class SystemOtaRules:
    # ---- the satellites

    def _device(self, sat_id: str) -> dict:
        devices = self.store.data["devices"]
        if sat_id not in devices:
            devices[sat_id] = {k: list(v) if isinstance(v, list) else v for k, v in _NEW_DEVICE.items()}
        return devices[sat_id]

    def _seen(self) -> dict[str, dict]:
        """The satellites that count: an old record never tests, blocks or shows."""
        now = self._clock()
        return {s: d for s, d in self.store.data["devices"].items() if now - d["last_seen"] <= ALPHA_SEEN_S}

    def _name(self, sat_id: str) -> str:
        return satellite_names.naming(sat_id, self._room(sat_id))

    def _tell(self, text: str, urgent: bool = False) -> None:
        self.notifier.queue(text, self.store.data["pushes"], urgent=urgent)

    def _moved(self, d: dict, number: str | None) -> None:
        """The satellite has another set. Its own holds end with a set that is not older than them."""
        if number != d["set"]:
            d["previous"], d["set"] = d["set"], number
        if number:
            d["held_sets"] = [n for n in d["held_sets"] if number_key(n) > number_key(number)]

    def _snapshot(self, sat_id: str) -> pk.Snapshot:
        return pk.snapshot_from_wire(self.store.read_snapshot(sat_id))

    def _installed(self, sat_id: str) -> dict[str, str] | None:
        """The packages of a satellite in its last list, or None without one."""
        if sat_id not in self._packages:
            try:
                self._packages[sat_id] = pk.installed_packages(self._snapshot(sat_id).status)
            except (OSError, ValueError):
                return None
        return self._packages[sat_id]

    def _lacks(self, sat_id: str, name: str, version: str) -> bool:
        """This satellite has this package in a lower version, or needs it and does not have it. A package that it
        never had is no change for it."""
        installed = self._installed(sat_id)
        if installed is None:
            return True
        if name not in installed:
            return name in self._required(self._device(sat_id)["board"])
        return newer(version, installed[name])

    def _changes_here(self, sat_id: str, number: str) -> bool:
        """The set still has something for this satellite. apt has the last word: it may have found nothing."""
        d = self._device(sat_id)
        none = d["no_change"]
        if none and none["sha"] == d["snapshot_sha"] and number in none["sets"]:
            return False
        return any(self._lacks(sat_id, c["name"], c["new"]) for c in self.store.record(number)["changes"])

    # ---- the sets

    def _judging(self) -> set[str]:
        """The sets that a satellite goes back from because of a fault: guilty or not, nobody knows yet."""
        return {d["go_back"]["set"] for d in self.store.data["devices"].values()
                if d["go_back"] and d["go_back"]["why"] == "fault"}

    def _proofs(self) -> dict[str, pr.Proof]:
        """The proof of every set. A cut between the record of a set and the state leaves none: it starts then."""
        saved, judging, out = self.store.data["proofs"], self._judging(), {}
        for n in self.store.numbers():
            p = pr.Proof(**saved[n]) if n in saved else pr.Proof(severe=self.store.record(n)["severe"])
            p.failed = p.failed or n in judging
            out[n] = p
        return out

    def _set_proof(self, number: str, **changes) -> None:
        proofs = self.store.data["proofs"]
        if number not in proofs:
            proofs[number] = asdict(pr.Proof(severe=self.store.record(number)["severe"]))
        proofs[number].update(changes)

    def _names_of(self, number: str) -> set[str]:
        return {c["name"] for c in self.store.record(number)["changes"]}

    def _paused(self, proofs: dict[str, pr.Proof]) -> dict[str, str]:
        return pr.paused(proofs, self._names_of)

    def _target(self, sat_id: str, d: dict, numbers: list[str]) -> str | None:
        """The set this satellite should move to: above the one it has, allowed on its channel, and with a change for
        it."""
        proofs = self._proofs()
        held = set(self.store.data["held_sets"]) | set(d["held_sets"])
        if d["channel"] == "stable":
            held |= set(self._paused(proofs))
        ahead = [n for n in numbers if not d["set"] or number_key(n) > number_key(d["set"])]
        while (n := pr.target_for(d["channel"], ahead, proofs, held)) and not self._changes_here(sat_id, n):
            ahead = ahead[:ahead.index(n)]
        return n

    # ---- held packages

    def _held_names(self) -> set[str]:
        return {n for n, h in self.store.data["held"].items() if not h["over"]}

    def _held_back(self, name: str, version: str) -> bool:
        """This version, or a newer one of the package, failed. Never installed again, also from an older set."""
        held = self.store.data["held"].get(name)
        return bool(held) and not newer(version, held["version"])

    def _hold(self, names: list[str], error: str, versions: dict[str, str]) -> None:
        for name in names:
            before = self.store.data["held"].get(name)
            version = versions[name]
            if before and newer(before["version"], version):
                version = before["version"]
            if before and not before["over"]:
                before["version"] = version
            else:
                self.store.data["held"][name] = {"version": version, "since": self._clock(), "reason": error,
                                                 "told": False, "over": False}

    def _end_holds(self) -> None:
        """A hold is over when a set with a strictly newer version exists; the version that failed stays barred."""
        proofs = self._proofs()
        for n in reversed(proofs):
            if not proofs[n].failed:
                for c in self.store.record(n)["changes"]:
                    held = self.store.data["held"].get(c["name"])
                    if held and not held["over"] and newer(c["new"], held["version"]):
                        held["over"] = True
                return

    # ---- proof

    def _prove(self, d: dict) -> None:
        """Counts the time of every set that an alpha proves. An alpha proves the set it has, and each set that has no
        change left for it: one that it has through a newer set, or one that is only for other satellites."""
        if d["channel"] != "alpha":
            return
        now = self._clock()
        testers = [(s, a) for s, a in self.store.data["devices"].items()
                   if a["channel"] == "alpha" and a["health"] == HEALTHY and not a["installing"]
                   and now - a["last_seen"] <= PROOF_GAP_S]
        for n, proof in self._proofs().items():
            if proof.failed or pr.proven(proof):
                continue
            ok = any(a["set"] == n or a["snapshot_sha"] and not a["stale"] and not self._changes_here(s, n)
                     for s, a in testers)
            if ok or proof.last_ok_at is not None:
                self._set_proof(n, **asdict(pr.tick(proof, ok, now)))
        self._search_moves()

    def _search_moves(self) -> None:
        search = self.store.data["search"]
        if not search or not search["set"]:
            return
        proof = self._proofs()[search["set"]]
        if not proof.failed and (proof.healthy_s >= suspects.PASS_S or pr.proven(proof)):
            self._save_search(suspects.passed(search))
            self._wake()

    def _save_search(self, search: dict | None) -> None:
        if search:
            search["since"] = self._clock()
        self.store.data["search"] = search

    # ---- faults, ways back, failures

    def _go_back(self, d: dict, why: str, error: str = "") -> None:
        d["go_back"] = {"set": d["set"], "why": why, "error": error, "since": self._clock(), "done_at": None,
                        "refused": 0, "retry_at": 0}

    def _offered(self, d: dict, number: str) -> dict | None:
        """What this satellite was offered as this set, lately."""
        return next((o for o in [d["offered"], *d["earlier"]] if o and o["set"] == number), None)

    def _fault(self, sat_id: str, d: dict) -> None:
        """A fault of 10 min during the proof sends the set back. Only a fault that the way back cures is the set's:
        one that stays frees the set."""
        now, back = self._clock(), d["go_back"]
        if d["installing"] or back and d["set"] == back["set"]:
            return
        if back:
            self._is_back(d)
            if back["why"] != "fault":
                return
            if d["health"] == HEALTHY:
                self._tell(nt.format_system_failed(back["set"], self._name(sat_id), back["error"]))
                self._guilty(sat_id, d)
            elif d["health"] == VOICE_OFF:
                back["done_at"] = now
            elif now - back["done_at"] >= FAULT_S:
                d["go_back"] = None
                self._set_proof(back["set"], last_ok_at=None)
                self.store.event(sat_id=sat_id, set=back["set"], result="freed", error=back["error"], trigger="fault")
            return
        proof = self._proofs().get(d["set"])
        if d["health"] in (HEALTHY, VOICE_OFF) or d["channel"] != "alpha" or proof is None or pr.proven(proof):
            d["fault_since"] = None
            return
        d["fault_since"] = d["fault_since"] or now
        if now - d["fault_since"] < FAULT_S:
            return
        if d["can_back"]:
            d["fault_since"] = None
            self._go_back(d, "fault", d["health"])
            self.store.event(sat_id=sat_id, set=d["set"], result="fault", error=d["health"], trigger="fault")
        elif not d["broken"]:
            d["broken"] = True
            self._tell(nt.format_system_broken(d["set"], self._name(sat_id)), urgent=True)

    def _is_back(self, d: dict) -> None:
        """The satellite left the set. One step only: it has no way back from where it is now."""
        d["can_back"] = False
        d["go_back"]["done_at"] = d["go_back"]["done_at"] or self._clock()
        if d["go_back"]["why"] != "fault":
            d["go_back"] = None

    def _guilty(self, sat_id: str, d: dict) -> None:
        back = d["go_back"]
        d["go_back"] = None
        self._failed(sat_id, back["set"], back["error"])

    def _no_way_back(self, sat_id: str, d: dict, error: str) -> None:
        """The way back does not happen. After a fault the set is guilty, and the satellite cannot be cured here."""
        back = d["go_back"]
        if back["why"] != "fault":
            d["go_back"] = None
            self._tell(nt.format_system_stays(back["set"], self._name(sat_id), error))
            return
        if d["set"] == back["set"] and d["health"] != VOICE_OFF:
            d.update(broken=True, can_back=False)
            self._tell(nt.format_system_broken(back["set"], self._name(sat_id)), urgent=True)
        self._guilty(sat_id, d)

    def _judge_late(self) -> None:
        """A satellite that never says how its way back ended does not stop the updates of the house."""
        for sat_id, d in self.store.data["devices"].items():
            back = d["go_back"]
            if back and (back["why"] == "fault" or back["refused"]) and self._clock() - back["since"] >= JUDGE_S:
                self._no_way_back(sat_id, d, back["error"])

    def _failed(self, sat_id: str, number: str, error: str) -> None:
        """A set broke an alpha satellite, or the owner says so: it is held for all, and its changes become suspects.
        The older sets still in proof fail with it, because the VM cannot tell which one is guilty, and so do the
        newer unproven ones that have the same change."""
        data, numbers = self.store.data, self.store.numbers()
        if number not in numbers or data["proofs"].get(number, {}).get("failed"):
            return
        proofs, search = self._proofs(), data["search"]
        tried = bool(search) and search["set"] == number
        offered = self._offered(self._device(sat_id), number)
        versions: dict[str, str] = {}
        failed = [number]

        def suspect(name: str, version: str) -> None:
            if name not in versions or newer(version, versions[name]):
                versions[name] = version

        if tried:
            for c in self.store.record(number)["changes"]:
                if c["name"] in search["group"]:
                    suspect(c["name"], c["new"])
        else:
            failed = [n for n in pr.suspects([number], proofs, numbers) if n == number or not proofs[n].failed]
            for name, version in (offered or {}).get("names", {}).items():
                suspect(name, version)
            for n in failed:
                if n != number or not offered:   # of its own set, only what this satellite got
                    for c in self.store.record(n)["changes"]:
                        suspect(c["name"], c["new"])
        failed += [n for n in numbers if number_key(n) > number_key(number) and not proofs[n].failed
                   and not pr.proven(proofs[n])
                   and any(versions.get(c["name"]) == c["new"] for c in self.store.record(n)["changes"])]
        deps: dict[str, list[str]] = {}
        for n in failed:
            self._set_proof(n, failed=True)
            deps.update(self.store.record(n)["depends"])
        known = set() if tried else suspects.names(search)
        group = [n for n in versions if n not in known and (tried or not self._held_back(n, versions[n]))]
        if group:
            search, hold, gave_up = suspects.failed(search, group, deps, tried)
            self._hold(hold, error, versions)
            if gave_up:
                here = [s for s in self._seen() if any(n in (self._installed(s) or ()) for n in hold)]
                self._tell(nt.format_system_gave_up(", ".join(hold), self._name(here[0]) if len(here) == 1 else None))
        if search and search["set"] in failed:   # not guilty: its set had the change of another group too
            suspects.reopen(search)
        self._save_search(search)
