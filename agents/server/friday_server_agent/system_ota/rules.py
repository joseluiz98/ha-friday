"""The rules of the System OTA that join the satellites and the sets (spec 2026-12-23 §5, §12): what a satellite lacks,
which alpha proves a set, when a set goes back and what a failure holds. The caller holds `store.lock`.

Each fact has one place. A set is failed when its proof says so, or while a satellite goes back from it because of a
fault: when that fault turns out not to be of the set, there is nothing to undo. Every failure in alpha goes through
_failed(), and leaves a doubt on that satellite: this version failed here. Only the same satellite clears it, by
staying healthy with the version, or the owner, by a promotion. What is doubted never goes to stable,
and the search for the guilty package is only the order in which the doubts are tried.
"""
from __future__ import annotations

import copy
import os
from dataclasses import asdict

from friday_agent_core.system_ota import (
    ALPHA_SEEN_S, DAY_S, FAULT_S, NO_SAFE_MOMENT_S, PROOF_GAP_S, number_key,
)

from .. import satellite_names
from ..ota import notify as nt
from . import proof as pr
from . import suspects

HEALTHY = "ok"                      # the `health` of a satellite that works
VOICE_OFF = "voice_off"             # the owner switched the voice off: it proves nothing, and it is not a fault
PROGRAM_DEAD = "program not answering"
JUDGE_S = DAY_S                     # a way back after a fault without a verdict this long: the set is guilty
AWAY_S = DAY_S                      # an alpha that is off this long tries nothing: the updates go on without it
REFUSALS = 3                        # what a satellite refuses this often does not happen
TOLD_KEPT = 20
NO_WAY_BACK = "no_way_back"         # the reason of a held package that a satellite cannot repack; the page translates it
REPACK_AGAIN_S = 7 * DAY_S          # then a package that could not be repacked is tried again
_CANNOT = ("blocked", "plan_failed", "auto_off")   # the last answer to a satellite that cannot install now

_NEW_DEVICE = {
    "channel": "stable", "set": None, "previous": None, "can_back": False, "board": None, "model": None,
    "says_back": True,        # its last status; `can_back` is what the results of its installations say
    "said": HEALTHY,          # the health as the satellite says it; `health` is what this part hears (lanes.py)
    "sick": None,             # {since, told}: its last health, voice off apart, was a fault (lanes.py)
    "health": HEALTHY, "installing": False, "last_seen": 0, "sha": None, "snapshot_sha": None, "unbound": False,
    "stale": False, "has_repack": True, "audit": None, "history": [], "installed_count": 0, "installed_at": 0,
    "held_sets": [], "offered": None, "earlier": [], "no_change": None, "go_back": None, "fault_since": None,
    "silence": None,          # what it installs or goes back from: with no answer for too long, the owner is told
    "broken": None, "blocked": None, "reason": None, "waiting_since": None, "install_requested": False,
    "pressed_set": None,      # `install_requested` is only for this set
    "pressed": False, "refused": 0, "refused_at": 0, "refused_why": "", "report_ids": [], "boot_id": None,
    "offer_open": False,      # an installation was offered, and its result is not known yet
    "late_back": None,        # the set of a way back that a status showed before its report came
    "doubts": {},             # "package version" that failed here -> its healthy time with it since then
    "told": {},               # set -> the failure of it that the owner was told
}


def new_device() -> dict:
    return copy.deepcopy(_NEW_DEVICE)


class SystemOtaRules:
    # ---- the satellites

    def _device(self, sat_id: str) -> dict:
        devices = self.store.data["devices"]
        if sat_id not in devices:
            devices[sat_id] = new_device()
        return devices[sat_id]

    def _seen(self) -> dict[str, dict]:
        """The satellites that count: an old record never tests, blocks or shows."""
        now = self._clock()
        return {s: d for s, d in self.store.data["devices"].items() if now - d["last_seen"] <= ALPHA_SEEN_S}

    def _name(self, sat_id: str) -> str:
        return satellite_names.naming(sat_id, self._room(sat_id))

    def _tell(self, text: str, urgent: bool = False) -> None:
        self.notifier.queue(text, self.store.data["pushes"], urgent=urgent)

    def _tell_failure(self, sat_id: str, number: str, error: str = "", broken: bool = False, tried: bool = True) -> None:
        """Once for each set and satellite, also when its health goes up and down. That it cannot work is more than
        that it went back. `tried` False: broken, and it has no way back to try."""
        told = self._device(sat_id)["told"]
        if told.get(number) == "broken" or told.get(number) and not broken:
            return
        told[number] = "broken" if broken else "failed"
        for old in list(told)[:-TOLD_KEPT]:
            del told[old]
        name = self._name(sat_id)
        self._tell(nt.format_system_broken(number, name, tried) if broken else nt.format_system_failed(number, name, error),
                   urgent=broken)

    def _moved(self, d: dict, number: str | None) -> None:
        """The satellite has another set. Its own holds end with a set that is not older than them."""
        if number != d["set"]:
            d["previous"], d["set"] = d["set"], number
        if number:
            d["held_sets"] = [n for n in d["held_sets"] if number_key(n) > number_key(number)]

    def _snapshot(self, sat_id: str):
        return self.box.snapshot(self.store.read_snapshot(sat_id))

    def _installed(self, sat_id: str) -> dict[str, str] | None:
        """The packages of a satellite in its last list, or None without one."""
        if sat_id not in self._packages:
            try:
                self._packages[sat_id] = self.box.installed(self._snapshot(sat_id))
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
        return self.box.newer(version, installed[name])

    def _changes_here(self, sat_id: str, number: str) -> bool:
        """The set still has something for this satellite. apt has the last word: it may have found nothing."""
        d = self._device(sat_id)
        none = d["no_change"]
        if none and none["sha"] == d["snapshot_sha"] and number in none["sets"]:
            return False
        return any(self._lacks(sat_id, c["name"], c["new"]) for c in self.store.record(number)["changes"])

    def unproven_there(self, sat_id: str) -> list[str]:
        """The sets without a proof that this satellite runs, whole or in part (also as a newer version). A set has the
        older changes that another satellite lacks: a version of a set with a proof does not count."""
        proofs, installed = self._proofs(), self._installed(sat_id) or {}
        good = {v for n, p in proofs.items() if pr.proven(p) and not p.failed for v in self._versions_of(n)}

        def runs(name: str, version: str) -> bool:
            has = installed.get(name)
            return has is not None and not self.box.newer(version, has) and not good & {(name, version), (name, has)}

        mine = self._device(sat_id)["set"]
        return [n for n, p in proofs.items() if not p.failed and not pr.proven(p)
                and (n == mine or any(runs(*v) for v in self._versions_of(n)))]

    # ---- the sets

    def _judging(self) -> set[str]:
        """The sets that a satellite goes back from because of a fault: guilty or not, nobody knows yet."""
        return {d["go_back"]["set"] for d in self.store.data["devices"].values()
                if d["go_back"] and d["go_back"]["why"] == "fault" and not d["go_back"]["judged"]}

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

    def _has_files(self, number: str) -> bool:
        """An old set lost them in _clean(), and `files` is not in the backup."""
        return os.path.isdir(self.store.set_dir(number))

    def _names_of(self, number: str) -> set[str]:
        return {c["name"] for c in self.store.record(number)["changes"]}

    def _versions_of(self, number: str) -> set[tuple[str, str]]:
        return {(c["name"], c["new"]) for c in self.store.record(number)["changes"]}

    def unproven(self, number: str | None) -> bool:
        proof = self._proofs().get(number)
        return proof is not None and not pr.proven(proof)

    def _paused(self, proofs: dict[str, pr.Proof]) -> dict[str, str]:
        """{set: the stopped set that pauses it}."""
        return pr.paused(proofs, self._names_of)

    def _barred(self, proofs: dict[str, pr.Proof]) -> set[str]:
        """The sets that no stable satellite gets now, whatever their proof says: held for all, paused, or with a
        version that an alpha doubts or is broken with. The owner's promotion wins over the last one."""
        bad = {tuple(key.split(" ")) for d in self.store.data["devices"].values() for key in d["doubts"]}
        for d in self._seen().values():
            if d["channel"] == "alpha" and d["broken"] in proofs:
                bad |= self._versions_of(d["broken"])
        return set(self.store.data["held_sets"]) | set(self._paused(proofs)) | {
            n for n, p in proofs.items() if not p.promoted and bad & self._versions_of(n)}

    def _target(self, sat_id: str, d: dict, numbers: list[str]) -> str | None:
        """The set this satellite should move to: above the one it has, allowed on its channel, with its files, and with
        a change for it."""
        proofs = self._proofs()
        held = set(d["held_sets"]) | (self._barred(proofs) if d["channel"] == "stable"
                                      else set(self.store.data["held_sets"]))
        ahead = [n for n in numbers if not d["set"] or number_key(n) > number_key(d["set"])]
        mine = {name for name, note in self._cannot_repack().items() if note["sat"] == sat_id}
        if mine and any(not proofs[n].failed and not mine & self._names_of(n) for n in ahead):
            ahead = [n for n in ahead if not mine & self._names_of(n)]     # it would refuse the others again
        while (n := pr.target_for(d["channel"], ahead, proofs, held)) and not (
                self._changes_here(sat_id, n) and self._has_files(n)):
            ahead = ahead[:ahead.index(n)]
        return n

    # ---- held packages

    def _held_names(self) -> set[str]:
        return {n for n, h in self.store.data["held"].items() if not h["over"]}

    def _held_back(self, name: str, version: str) -> bool:
        """This version, or a newer one of the package, failed. Never installed again, also from an older set."""
        held = self.store.data["held"].get(name)
        return bool(held) and not self.box.newer(version, held["version"])

    def _hold(self, names: list[str], error: str, versions: dict[str, str]) -> None:
        for name in names:
            before = self.store.data["held"].get(name)
            version = versions[name]
            if before and self.box.newer(before["version"], version):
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
                    if held and not held["over"] and self.box.newer(c["new"], held["version"]):
                        held["over"] = True
                return

    # ---- packages without a way back

    def _note_cannot_repack(self, sat_id: str, name: str, offered: dict | None) -> bool:
        """The satellite cannot make a copy of the version that it has of this package, so it refuses every set that
        changes it (spec §8.1). The package is held for all, and the rest goes on in a new set. This says nothing about
        the new version: no failure, no doubt. False when it is held already.

        The cause can pass, and a held package never gets another version by itself. So a hold is `over` after a week,
        and the package is tried again. `since` stays the first refusal of this satellite and version."""
        has, before = (self._installed(sat_id) or {}).get(name), self.store.data["cannot_repack"].get(name)
        if has is None or before and not before["over"]:
            return False
        note = {"sat": sat_id, "has": has, "since": self._clock(), "reason": NO_WAY_BACK, "told": False}
        if before and (before["sat"], before["has"]) == (sat_id, has):
            note = before
        note.update(version=(offered or {}).get("names", {}).get(name), refused_at=self._clock(), over=False)
        self.store.data["cannot_repack"][name] = note
        return True

    def _cannot_repack(self) -> dict[str, dict]:
        """The packages that are held now because they have no way back."""
        return {name: note for name, note in self.store.data["cannot_repack"].items() if not note["over"]}

    def _end_cannot_repack(self) -> None:
        """Forgotten when the satellite has another version of the package, or is gone. Tried again after a week."""
        seen, notes = self._seen(), self.store.data["cannot_repack"]
        for name, note in list(notes.items()):
            if note["sat"] not in seen or (self._installed(note["sat"]) or {}).get(name) != note["has"]:
                del notes[name]
                self._wake()
            elif not note["over"] and self._clock() - note["refused_at"] >= REPACK_AGAIN_S:
                note["over"] = True
                self._wake()

    def _holds(self) -> dict[str, dict]:
        """Every held package, for the owner: {name: {version, since, reason, told}}."""
        return {**self._cannot_repack(), **{n: self.store.data["held"][n] for n in self._held_names()}}

    # ---- doubts: versions that failed on an alpha

    def _doubt(self, name: str) -> str | None:
        """The newest version of this package that somebody doubts."""
        found = None
        for d in self.store.data["devices"].values():
            for key in d["doubts"]:
                package, version = key.split(" ")
                if package == name and (found is None or self.box.newer(version, found)):
                    found = version
        return found

    def _suspected(self, name: str, version: str) -> bool:
        doubt = self._doubt(name)
        return doubt is not None and not self.box.newer(version, doubt)

    def _gone(self, d: dict) -> bool:
        """It can never clear a doubt: it was taken away, or it is not alpha any more."""
        return d["channel"] != "alpha" or self._clock() - d["last_seen"] > ALPHA_SEEN_S

    def _able(self, d: dict) -> bool:
        """This satellite can try a group now. One that cannot is like one that is not there."""
        now = self._clock()
        return (d["channel"] == "alpha" and d["health"] == HEALTHY and now - d["last_seen"] <= AWAY_S
                and not d["go_back"] and not d["blocked"] and d["reason"] not in _CANNOT
                and (d["refused"] < REFUSALS or now - d["refused_at"] > AWAY_S)      # the cause may be gone by then
                and not (d["waiting_since"] and now - d["waiting_since"] >= NO_SAFE_MOMENT_S))

    def _stopped(self, group: list[str]) -> bool:
        return any(p.stopped and self._names_of(n) & set(group) for n, p in self._proofs().items())

    def _testers(self, group: list[str]) -> list[str] | None:
        """The satellites that must try this group: all that doubt it and are still alphas of the house. None when one
        of them cannot now, when the owner stopped a set with one of its packages, or when a package has no way back.
        One that is gone keeps its doubt, and that keeps the version out of stable, but it does not keep the others
        from trying."""
        if self._stopped(group) or set(group) & set(self._cannot_repack()):
            return None
        out = set()
        for name in group:
            version = self._doubt(name)
            for sat_id, d in self.store.data["devices"].items():
                if f"{name} {version}" not in d["doubts"] or self._gone(d):
                    continue
                has = (self._installed(sat_id) or {}).get(name)
                # with a newer one it says nothing of this one
                if not self._able(d) or has and self.box.newer(has, version):
                    return None
                out.add(sat_id)
        return sorted(out) or None

    def _clear_doubts(self, sat_id: str, d: dict) -> None:
        """Counts the healthy time of this alpha with each version that failed on it and that it has now: installed
        again, or never left because the way back did not happen."""
        if not d["doubts"]:
            return
        now, installed = self._clock(), self._installed(sat_id) or {}
        well = (d["channel"] == "alpha" and d["health"] == HEALTHY
                and not (d["installing"] or d["stale"] or d["go_back"]))
        for key, time in list(d["doubts"].items()):
            name, version = key.split(" ")
            ok = well and installed.get(name) == version
            tested = pr.tick(pr.Proof(healthy_s=time["healthy_s"], last_ok_at=time["last_ok_at"]), ok, now)
            d["doubts"][key] = {"healthy_s": tested.healthy_s, "last_ok_at": tested.last_ok_at}
            if tested.healthy_s >= suspects.PASS_S:
                del d["doubts"][key]
                if not self._doubt(name) and self.store.data["held"].get(name, {}).get("version") == version:
                    del self.store.data["held"][name]     # held because it failed here, and it works here
        self._trim_search()

    def _trim_search(self, gone: set[str] = frozenset()) -> None:
        """Nobody doubts it, or a newer version took its place (`gone`): it is no suspect any more."""
        search = self.store.data["search"]
        before = repr(search)
        search = suspects.only(search, {n for n in suspects.names(search) - gone if self._doubt(n)})
        if repr(search) != before:
            self._save_search(search)
            self._wake()

    def _no_promote(self, number: str, proofs: dict[str, pr.Proof], paused: dict[str, str]) -> str | None:
        """Why the owner cannot promote this set now, or None. One that failed can be promoted only when every
        satellite that doubts it is gone or is not alpha any more: then nobody is left to clear it."""
        if number in self.store.data["held_sets"] or not self._has_files(number):
            return "failed"      # the owner went back from it, or nobody can get it: it waits for a newer one
        if proofs[number].failed:
            keys = {f"{name} {version}" for name, version in self._versions_of(number)}
            doubters = [d for d in self.store.data["devices"].values() if keys & set(d["doubts"])]
            if not doubters or number in self._judging() or not all(self._gone(d) for d in doubters):
                return "failed"
        return "stopped" if number in paused else None

    def _promoted(self, number: str) -> None:
        """The owner answers for every version of this set, also for one that failed."""
        self._set_proof(number, promoted=True, failed=False)
        for name, version in self._versions_of(number):
            if self.store.data["held"].get(name, {}).get("version") == version:
                del self.store.data["held"][name]
            for d in self.store.data["devices"].values():
                d["doubts"].pop(f"{name} {version}", None)
        self._trim_search()

    # ---- proof

    def _prove(self, d: dict) -> None:
        """Counts the time of every set that an alpha proves. An alpha proves the set it has, and each set that has no
        change left for it: one that it has through a newer set, or one that is only for other satellites. With more
        than one part, no alpha proves what another alpha with a fault has: it may be the cause."""
        if d["channel"] != "alpha":
            return
        now = self._clock()
        held = {n for s, a in self._seen().items() if a["channel"] == "alpha" and self._others(s)["fault"]
                for n in self.unproven_there(s)}
        testers = [(s, a) for s, a in self.store.data["devices"].items()
                   if a["channel"] == "alpha" and a["health"] == HEALTHY and not a["installing"]
                   and now - a["last_seen"] <= PROOF_GAP_S]
        for n, proof in self._proofs().items():
            if proof.failed or pr.proven(proof):
                continue
            ok = any(a["set"] == n or a["snapshot_sha"] and not a["stale"] and not self._changes_here(s, n)
                     for s, a in testers) and n not in held
            if ok or proof.last_ok_at is not None:
                self._set_proof(n, **asdict(pr.tick(proof, ok, now)))

    def _save_search(self, search: dict | None) -> None:
        if search:
            search["since"] = self._clock()
        self.store.data["search"] = search

    # ---- faults, ways back, failures

    def _go_back(self, d: dict, why: str, error: str = "") -> None:
        d["go_back"] = {"set": d["set"], "why": why, "error": error, "since": self._clock(), "done_at": None,
                        "refused": 0, "retry_at": 0, "judged": False}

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
            if d["set"] and number_key(d["set"]) > number_key(back["set"]):   # an installation was faster
                d["go_back"] = None
                return
            if back["done_at"] is None:
                d["late_back"] = back["set"]
            self._is_back(d)
            if back["why"] != "fault":
                return
            if d["health"] == HEALTHY:
                self._tell_failure(sat_id, back["set"], back["error"])
                self._guilty(sat_id, d)
            elif d["health"] == VOICE_OFF:
                back["done_at"] = now
            elif now - back["done_at"] >= FAULT_S:
                d["go_back"] = None
                if not back["judged"]:
                    self._set_proof(back["set"], last_ok_at=None)
                    self.store.event(sat_id=sat_id, set=back["set"], result="freed", error=back["error"],
                                     trigger="fault")
            return
        if d["health"] in (HEALTHY, VOICE_OFF) or d["channel"] != "alpha" or not self.unproven(d["set"]):
            d["fault_since"] = None
            return
        d["fault_since"] = d["fault_since"] or now
        if now - d["fault_since"] < FAULT_S:
            return
        if self._has_way_back(d):
            d["fault_since"] = None
            self._go_back(d, "fault", d["health"])
            self.store.event(sat_id=sat_id, set=d["set"], result="fault", error=d["health"], trigger="fault")
        else:
            d["broken"] = d["broken"] or d["set"]
            self._tell_failure(sat_id, d["set"], broken=True, tried=False)

    @staticmethod
    def _has_way_back(d: dict) -> bool:
        """An OTA that goes back gives the satellite its way back again, so the two are kept apart."""
        return d["can_back"] and d["says_back"]

    def _is_back(self, d: dict) -> None:
        """The satellite left the set. One step only: it has no way back from where it is now."""
        d["can_back"] = False
        if offered := self._offered(d, d["go_back"]["set"]):
            offered["done"] = True
        d["go_back"]["done_at"] = d["go_back"]["done_at"] or self._clock()
        if d["go_back"]["why"] != "fault":
            d["go_back"] = None

    def _guilty(self, sat_id: str, d: dict) -> None:
        back = d["go_back"]
        if not back["judged"]:
            self._failed(sat_id, back["set"], back["error"])    # first: if it raises, the way back is still there
        d["go_back"] = None

    def _no_way_back(self, sat_id: str, d: dict, error: str) -> None:
        """The way back does not happen. After a fault the set is guilty, and the satellite cannot be cured here."""
        back = d["go_back"]
        if back["why"] != "fault":
            d["go_back"] = None
            self._tell(nt.format_system_stays(back["set"], self._name(sat_id), error))
            return
        if d["set"] == back["set"] and d["health"] != VOICE_OFF:
            d.update(broken=back["set"], can_back=False)
            self._tell_failure(sat_id, back["set"], broken=True)
        self._guilty(sat_id, d)

    def _judge_late(self) -> None:
        """A satellite that never says how its way back ended does not stop the updates of the house: after a day the set
        counts as guilty. The satellite still has it, so its way back stays, unless it refused it again and again: dpkg
        in use or low voltage pass in a day."""
        for sat_id, d in self.store.data["devices"].items():
            back = d["go_back"]
            if not back or self._clock() - back["since"] < JUDGE_S:
                continue
            if back["refused"] >= (REFUSALS if back["why"] == "fault" else 1):
                self._no_way_back(sat_id, d, back["error"])
            elif back["why"] == "fault" and not back["judged"]:
                self._failed(sat_id, back["set"], back["error"])
                back["judged"] = True

    def _broke(self, sat_id: str, d: dict, number: str, kind: str, error: str) -> None:
        """An installation broke this satellite: for all when it was offered to an alpha, else only for this one."""
        if kind == "set" and (self._offered(d, number) or d)["channel"] == "alpha":   # the channel can change meanwhile
            self._failed(sat_id, number, error)
        elif number not in d["held_sets"]:
            d["held_sets"].append(number)

    def _failed(self, sat_id: str, number: str, error: str) -> None:
        """A set broke an alpha satellite, or the owner says so: it is held for all, and this satellite doubts what it
        got. The older sets still in proof fail with it, because the VM cannot tell which one is guilty (a try has only
        its own group), and so do the newer unproven ones with the same change. A second satellite can fail on other
        packages of the same set. The callers call it before they change anything else: it can raise, and a second
        call does the same again."""
        data, numbers = self.store.data, self.store.numbers()
        if number not in numbers:
            return
        d, proofs, search = self._device(sat_id), self._proofs(), data["search"]
        offered = self._offered(d, number)
        versions = dict(offered["names"]) if offered else {}
        installed = self._installed(sat_id)

        def suspect(n: str) -> None:
            for c in self.store.record(n)["changes"]:
                if installed is not None and (c["name"] not in installed
                                              or n != number and self.box.newer(c["new"], installed[c["name"]])):
                    continue       # it never ran this, so it cannot blame it
                if c["name"] not in versions or self.box.newer(c["new"], versions[c["name"]]):
                    versions[c["name"]] = c["new"]

        if not offered:
            suspect(number)
        failed = [number]
        if not (search and search["set"] == number):
            older = [n for n in pr.suspects([number], proofs, numbers) if n != number and not proofs[n].failed]
            for n in older:
                suspect(n)
            failed += older
        failed += [n for n in numbers if number_key(n) > number_key(number) and not proofs[n].failed
                   and not pr.proven(proofs[n])
                   and any(versions.get(c["name"]) == c["new"] for c in self.store.record(n)["changes"])]
        deps: dict[str, list[str]] = {}
        for n in failed:
            self._set_proof(n, failed=True)
            deps.update(self.store.record(n)["depends"])
        for name, version in versions.items():
            d["doubts"][f"{name} {version}"] = {"healthy_s": 0, "last_ok_at": None}
        waiting = {n for group in search["queue"] for n in group} if search else set()
        group = [n for n in versions if n not in waiting and not self._held_back(n, versions[n])]
        if group:
            search, hold, gave_up = suspects.failed(search, group, deps)
            self._hold(hold, error, versions)
            if gave_up:
                here = [s for s in self._seen() if any(n in (self._installed(s) or ()) for n in hold)]
                self._tell(nt.format_system_gave_up(", ".join(hold), self._name(here[0]) if len(here) == 1 else None))
        if search and search["set"] in failed:   # not guilty: its set had the change of another group too
            suspects.reopen(search)
        self._save_search(search)
        self._trim_search()
