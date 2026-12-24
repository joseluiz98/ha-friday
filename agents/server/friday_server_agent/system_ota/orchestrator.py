"""System OTA on the VM (spec 2026-12-23 §5, §7, §10, §12, §13): look for updates, close sets, offer them to the voice
satellites (alpha first, stable after the proof), take their reports and tell the owner.

Task wiring: status(), report(), put_packages() and the page actions answer a request; look() is the slow cycle and
watch() the short one (every minute). look(), status() and put_packages() can run apt: call them in a thread.

Locking: `store.lock` only guards the state. apt and downloads never run under it; `_work` lets one look run at a time.
All times are the VM's clock: a satellite's clock is never read.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import asdict
from datetime import date

from friday_agent_core import third_party
from friday_agent_core.system_ota import (
    ALPHA_SEEN_S, FAULT_S, HELD_S, NO_ANSWER_S, PROOF_GAP_S, REMINDER_GUARD_S, next_number, number_key, parse_report,
    parse_status,
)

from .. import satellite_names
from ..ota import notify as nt
from . import packages as pk
from . import proof as pr
from . import suspects, web
from .view import SystemOtaView

LOG = logging.getLogger("friday_server_agent.system_ota")
HEALTHY = "ok"                      # the `health` text of a satellite that works
STABLE_RELEASE_URL = "http://deb.debian.org/debian/dists/stable/Release"
DEBIAN_EVERY_S = 24 * 3600
REPORT_IDS_KEPT = 20
HISTORY_KEPT = 20
REFUSED_RETRY_S = 3600              # an installation that the satellite refused is offered again after this
_SAT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _source_names(status: str) -> set[str]:
    """The source packages of a dpkg status: `Source:` where it differs from the binary name."""
    names = set()
    for block in status.split("\n\n"):
        found = dict(re.findall(r"^(Package|Source): (\S+)", block, re.MULTILINE))
        if found:
            names.add(found.get("Source") or found.get("Package"))
    return names


def _depends(stanza: str) -> list[str]:
    found = re.search(r"^Depends: (.*)$", stanza, re.MULTILINE)
    return sorted({re.split(r"[ :(]", p.strip())[0] for p in re.split(r"[,|]", found.group(1))}) if found else []


class SystemOta(SystemOtaView):
    def __init__(self, store, apt, flaws, notifier, *, auto_install, next_reminder_at, room_of, required_for, ota_busy,
                 clock=time.time, fetch=web.download, page=web.fetch_page, wake=lambda: None):
        """`auto_install()` the OTA switch; `next_reminder_at()` time of the next reminder or alarm, or None;
        `room_of(sat_id)` room or None; `required_for(board)` packages of the inventory; `ota_busy(sat_id)` True while
        an OTA is ready or installing for this satellite or the server changes (a stopped OTA is not busy),
        `ota_busy(None)` True while an OTA installation or an image build runs; `wake()` asks for a look() soon."""
        self.store, self.apt, self.flaws, self.notifier = store, apt, flaws, notifier
        self._auto, self._reminder, self._room = auto_install, next_reminder_at, room_of
        self._required, self._busy, self._clock = required_for, ota_busy, clock
        self._fetch, self._page, self._wake = fetch, page, wake
        self._work = threading.Lock()
        self._plans: dict[tuple, object] = {}   # apt is slow and a satellite asks every few minutes

    # ---- small helpers (call under store.lock when they read or write the state)

    def _device(self, sat_id: str) -> dict:
        return self.store.data["devices"].setdefault(sat_id, {
            "channel": "stable", "set": None, "previous": None, "can_back": False, "board": None, "model": None,
            "health": HEALTHY, "installing": False, "last_seen": 0, "sha": None, "snapshot_sha": None, "unbound": False,
            "stale": False, "has_repack": True, "audit": None, "history": [], "installed_count": 0, "held_sets": [],
            "offered": None, "go_back": None, "fault_since": None, "reboot": None, "broken": False, "blocked": None,
            "waiting_since": None, "install_requested": False, "refused": 0, "refused_at": 0, "refused_why": "", "report_ids": []})

    def _seen(self) -> dict[str, dict]:
        """The satellites that count: an old record never tests, blocks or shows."""
        now = self._clock()
        return {s: d for s, d in self.store.data["devices"].items() if now - d["last_seen"] <= ALPHA_SEEN_S}

    def _proofs(self) -> dict[str, pr.Proof]:
        return {n: pr.Proof(**p) for n, p in self.store.data["proofs"].items()}

    def _set_proof(self, number: str, **changes) -> None:
        self.store.data["proofs"].setdefault(number, asdict(pr.Proof())).update(changes)

    def _name(self, sat_id: str) -> str:
        return satellite_names.naming(sat_id, self._room(sat_id))

    def _tell(self, text: str, urgent: bool = False) -> None:
        self.notifier.queue(text, self.store.data["pushes"], urgent=urgent)

    def _target(self, d: dict, numbers: list[str]) -> str | None:
        """The set this satellite should move to, never a lower number than it has."""
        held = set(self.store.data["held_sets"]) | set(d["held_sets"])
        n = pr.target_for(d["channel"], numbers, self._proofs(), held, self._clock())
        if n and d["set"] and number_key(n) <= number_key(d["set"]):
            return None
        return n

    def _held_names(self) -> set[str]:
        return set(self.store.data["held"])

    def _hold(self, names, reason: str, versions: dict[str, str]) -> None:
        """Holds packages until a newer version than the one that failed exists."""
        for name in names:
            self.store.data["held"].setdefault(name, {"version": versions.get(name), "since": self._clock(),
                                                      "reason": reason, "told": False})

    def _moved(self, d: dict, number: str | None) -> None:
        if number != d["set"]:
            d["previous"], d["set"] = d["set"], number

    def _snapshot(self, sat_id: str) -> pk.Snapshot:
        return pk.snapshot_from_wire(self.store.read_snapshot(sat_id))

    # ---- what a satellite sends

    def put_packages(self, sat_id: str, raw: bytes) -> None:
        """The package list of a satellite (gzip JSON). Raises ValueError and keeps the old one when it is bad."""
        if not _SAT_ID.fullmatch(sat_id or ""):
            raise ValueError("sat_id")
        snap = pk.snapshot_from_wire(raw)
        with self.store.lock:
            board = self._device(sat_id)["board"]
        items = third_party.load()
        audit = pk.audit(snap, list(self._required(board)), third_party.declared_files(items),
                         third_party.base_packages())
        with self.store.lock:
            self.store.write_snapshot(sat_id, raw)
            d = self._device(sat_id)
            # the next status says which hash this list has: the satellite's own way to hash it does not matter
            d.update(unbound=True, stale=False, audit=audit,
                     has_repack=pk.REPACK_TOOL in pk.installed_packages(snap.status))
            self.store.save()

    def status(self, data: dict) -> dict:
        """Saves what a satellite says about itself, moves the proof, and answers with its offer."""
        s = parse_status(data)
        now = self._clock()
        sat_id = s["sat_id"]
        with self.store.lock:
            d = self._device(sat_id)
            self._moved(d, s["set"])
            d.update({k: s[k] for k in ("channel", "board", "model", "health", "installing")}, last_seen=now,
                     sha=s["packages_sha256"], boot_id=s["booted_at_boot_id"])
            if d["unbound"]:
                d.update(snapshot_sha=s["packages_sha256"], unbound=False)
            d["stale"] = d["snapshot_sha"] != s["packages_sha256"]
            offered = d["offered"]
            if s["installing"] and offered and offered["reboot"]:
                d["reboot"] = {"set": offered["set"], "told": False}
            elif not s["installing"]:
                d["reboot"] = None
                if s["health"] == HEALTHY:
                    d["broken"] = False
            self._fault(sat_id, d)
            self._prove(d)
            self.store.save()
        offer = self._offer(sat_id)
        with self.store.lock:
            self.store.save()
        return offer

    def _fault(self, sat_id: str, d: dict) -> None:
        """A fault of 10 min during the proof sends the set back. Only a fault that the way back cures is the set's:
        one that stays frees the set."""
        now, healthy, back = self._clock(), d["health"] == HEALTHY, d["go_back"]
        if d["installing"]:
            return
        if back:
            if d["set"] == back["set"]:
                return
            d["can_back"] = False    # one step only: the satellite has no way back from where it is now
            if back["why"] != "fault":
                d["go_back"] = None
                return
            back.setdefault("done_at", now)
            if healthy:
                d["go_back"] = None
                self._tell(nt.format_system_failed(back["set"], self._name(sat_id), back["error"]))
                self._failed(sat_id, back["set"], back["error"], back["names"])
            elif now - back["done_at"] >= FAULT_S:
                d["go_back"] = None
                self._set_proof(back["set"], failed=False, last_ok_at=None)
                self.store.event(sat_id=sat_id, set=back["set"], result="freed", error=back["error"], trigger="fault")
            return
        proof = self._proofs().get(d["set"])
        if healthy or d["channel"] != "alpha" or proof is None or pr.complete(proof) or proof.promoted:
            d["fault_since"] = None
            return
        d["fault_since"] = d["fault_since"] or now
        if now - d["fault_since"] >= FAULT_S and d["can_back"]:
            offered = d["offered"] or {}
            d["fault_since"] = None
            d["go_back"] = {"set": d["set"], "why": "fault", "error": d["health"], "names": offered.get("names", {})}
            self._set_proof(d["set"], failed=True)
            self.store.event(sat_id=sat_id, set=d["set"], result="fault", error=d["health"], trigger="fault")

    def _prove(self, d: dict) -> None:
        """Counts the time of the reporting alpha's set while any alpha on that set is on and healthy."""
        number, now = d["set"], self._clock()
        if d["channel"] != "alpha" or number not in self.store.data["proofs"]:
            return
        ok = any(a["channel"] == "alpha" and a["set"] == number and a["health"] == HEALTHY and not a["installing"]
                 and now - a["last_seen"] <= PROOF_GAP_S for a in self.store.data["devices"].values())
        proof = pr.tick(self._proofs()[number], ok, now)
        self.store.data["proofs"][number] = asdict(proof)
        self._search_passed()

    def _search_passed(self) -> None:
        search = self.store.data["search"]
        if not search or not search["set"]:
            return
        proof = self._proofs()[search["set"]]
        if pr.complete(proof) or proof.promoted:
            self.store.data["search"] = suspects.passed(search)
            self._wake()

    # ---- the offer

    def _offer(self, sat_id: str) -> dict:
        with self.store.lock:
            d = dict(self._device(sat_id))
            numbers = self.store.numbers()
            held_names, held_sets = self._held_names(), set(self.store.data["held_sets"]) | set(d["held_sets"])
            proofs = self._proofs()

        def nothing(reason: str, latest: str | None = None) -> dict:
            if reason in ("up_to_date", "auto_off"):
                with self.store.lock:
                    self._device(sat_id)["waiting_since"] = None
                    if reason == "up_to_date":
                        self._device(sat_id)["install_requested"] = False
            return {"action": "none", "set": None, "kind": None, "install": [], "remove": [], "reboot": False,
                    "manual": False, "not_before": 0, "reason": reason, "latest": latest, "notes": []}

        if d["installing"]:
            return nothing("installing")
        back = d["go_back"]
        if back and d["set"] == back["set"]:
            reboot = bool(d["offered"] and d["offered"]["reboot"])
            return {**nothing(back["why"]), "action": "go_back", "set": back["set"], "kind": "set",
                    "manual": back["why"] == "owner", "reboot": reboot}
        if d["unbound"] or d["stale"] or not d["snapshot_sha"]:
            return nothing("send_packages")
        if not d["has_repack"]:
            kind = "bootstrap"
            number = next((n for n in reversed(numbers) if n not in held_sets and not (
                proofs[n].failed or proofs[n].stopped) and pk.REPACK_TOOL in self.store.record(n)["index"]), None)
        else:
            kind = "set"
            with self.store.lock:
                number = self._target(d, numbers)
        if number is None:
            return nothing("up_to_date", d["set"])
        key = (sat_id, number, kind, d["snapshot_sha"], tuple(sorted(held_names)))
        plan = self._plans.get(key)
        if plan is None:
            if self._busy(None):
                return nothing("ota", number)
            try:
                snap = self._snapshot(sat_id)
                if kind == "bootstrap":
                    plan = self.apt.bootstrap(snap, self.store.set_dir(number))
                else:
                    plan = self.apt.plan(snap, self.store.set_dir(number), held_names,
                                         list(self._required(d["board"])))
            except (pk.AptError, OSError, ValueError) as err:
                LOG.warning("System OTA: no plan for %s: %s", sat_id, type(err).__name__)
                return nothing("plan_failed", number)
            self._plans = {k: v for k, v in self._plans.items() if k[0] != sat_id}
            self._plans[key] = plan
        with self.store.lock:
            device = self._device(sat_id)
            device["blocked"] = plan.blocked
        if plan.blocked:
            return nothing("blocked", number)
        if not plan.install and not plan.remove:
            return nothing("up_to_date", number)
        record = self.store.record(number)
        manual, severe, now = d["install_requested"], record["severe"], self._clock()
        if not manual and not pr.may_install(d["history"], now, severe):
            return nothing("daily_limit", number)
        if not manual and d["refused"] and now - d["refused_at"] < REFUSED_RETRY_S:
            return nothing("refused", number)
        if self._busy(sat_id):
            return nothing("ota", number)
        due = self._reminder()
        wait = int(due - now) + 1 if due is not None and 0 <= due - now < REMINDER_GUARD_S else 0
        if not manual and not self._auto():
            return nothing("auto_off", number)
        if not manual and d["health"] != HEALTHY:
            return nothing("unhealthy", number)
        flags = {c["name"]: c["security"] for c in record["changes"]}
        offer = {
            "action": "install", "set": number, "kind": kind,
            "install": [{"name": c.name, "version": c.new, "sha256": c.sha256, "size": c.size,
                         "url": f"/v1/system/file/{c.sha256}?sat_id={sat_id}"} for c in plan.install],
            "remove": list(plan.remove), "reboot": plan.reboot, "manual": manual, "not_before": wait,
            "reason": "reminder" if wait else "", "latest": number,
            "notes": [f"{c.name} {c.old or '-'} → {c.new}{' (security)' if flags.get(c.name) else ''}"
                      for c in plan.install][:20]}
        with self.store.lock:
            device = self._device(sat_id)
            device["offered"] = {"set": number, "kind": kind, "reboot": plan.reboot,
                                 "shas": [c.sha256 for c in plan.install],
                                 "names": {c.name: c.new for c in plan.install}}
            device["waiting_since"] = device["waiting_since"] or now
        return offer

    def package_file(self, sat_id: str, sha256: str) -> str | None:
        """Only the files of what is offered to this satellite."""
        with self.store.lock:
            offered = (self.store.data["devices"].get(sat_id) or {}).get("offered")
        if not offered or sha256 not in offered["shas"]:
            return None
        path = os.path.join(self.store.pool, f"{sha256}.deb")
        return path if os.path.isfile(path) else None

    # ---- reports

    def report(self, data: dict) -> dict:
        r = parse_report(data)
        sat_id, result, now = r["sat_id"], r["result"], self._clock()
        with self.store.lock:
            d = self._device(sat_id)
            if r["id"] in d["report_ids"]:
                return {"ok": True, "duplicate": True}
            d["report_ids"] = (d["report_ids"] + [r["id"]])[-REPORT_IDS_KEPT:]
            offered = d["offered"] or {}
            number = r["set"] or offered.get("set")
            kind = offered.get("kind") if offered.get("set") == number else "set"
            back = d["go_back"]
            trigger = back["why"] if back else "manual" if d["install_requested"] else "auto"
            d.update(reboot=None, stale=True)
            if result == "refused":     # nothing changed there: no proof, search or failure; the request stays
                d.update(refused=d["refused"] + 1, refused_at=now, refused_why=r["error"] or r["stage"])
            else:
                d.update(refused=0, install_requested=False, waiting_since=None)
            self.store.event(sat_id=sat_id, set=number, result=result, stage=r["stage"], error=r["error"] or "",
                             trigger=trigger)
            if result != "refused" and kind == "set" and not back:   # a way back is not one more installation
                d["history"] = (d["history"] + [now])[-HISTORY_KEPT:]
            error = r["error"] or r["stage"]
            if result == "installed":
                if kind == "set":
                    self._moved(d, number)
                    d.update(can_back=True, installed_count=d["installed_count"] + 1)
            elif result == "went_back" and back:
                d["can_back"] = False
                back.setdefault("done_at", now)
                if back["why"] != "fault":
                    d["go_back"] = None
            elif result in ("went_back", "failed") and number:
                if result == "failed":
                    d.update(broken=True, go_back=None)
                    self._tell(nt.format_system_broken(number, self._name(sat_id)), urgent=True)
                else:
                    self._tell(nt.format_system_failed(number, self._name(sat_id), error))
                if kind == "bootstrap":
                    d["held_sets"].append(number)
                else:
                    self._failed(sat_id, number, error, offered.get("names", {}))
            self.store.save()
        self._wake()
        return {"ok": True}

    def _failed(self, sat_id: str, number: str, error: str, names: dict[str, str]) -> None:
        """A set broke a satellite. Stable: held for that satellite only. Alpha: held for all, and the search for the
        guilty package starts or goes on. Caller holds the lock."""
        data = self.store.data
        d = self._device(sat_id)
        if d["channel"] != "alpha":
            d["held_sets"].append(number)
            return
        search = data["search"]
        if search and search["set"] == number:
            self._set_proof(number, failed=True)
            next_search, held, gave_up = suspects.failed(search)
            self._hold(held, error, search["versions"])
            data["search"] = next_search
            if gave_up:
                self._tell(nt.format_system_gave_up(", ".join(held)))
            return
        # the VM cannot tell this set from the older ones still in proof: all of them wait, and their changes are tried
        proofs = self._proofs()
        guilty = [n for n in pr.suspects([number], proofs, self.store.numbers()) if not proofs[n].failed or n == number]
        versions, deps = dict(names), {}
        for n in guilty or [number]:
            self._set_proof(n, failed=True)
            record = self.store.record(n)
            deps.update(record["depends"])
            if n != number:
                versions.update({c["name"]: c["new"] for c in record["changes"]})
        if search is None:
            data["search"], held = suspects.start(versions, {k: v for k, v in deps.items() if k in versions})
            self._hold(held, error, versions)

    # ---- owner actions

    def install(self, sat_id: str) -> None:
        """The button: install now, without the daily limit and also with automatic updates off."""
        with self.store.lock:
            d = self._device(sat_id)
            d.update(install_requested=True, held_sets=[], refused_at=0)
            self.store.event(sat_id=sat_id, set=None, result="install_requested", trigger="owner")
            self.store.save()

    def action(self, name: str, set_number: str | None, sat_id: str | None = None) -> dict:
        with self.store.lock:
            if name == "go_back":
                d = self.store.data["devices"].get(sat_id)
                if not d or not self._can_go_back(d) or set_number not in (None, d["set"]):
                    return {"ok": False, "error": "cannot_go_back"}
                set_number = d["set"]
                d["go_back"] = {"set": set_number, "why": "owner"}
                if set_number not in self.store.data["held_sets"]:
                    self.store.data["held_sets"].append(set_number)
                if self.store.data["search"] and self.store.data["search"]["set"] == set_number:
                    self.store.data["search"] = None
            elif name in ("promote", "stop", "resume"):
                proof = self._proofs().get(set_number)
                if proof is None:
                    return {"ok": False, "error": "unknown_set"}
                if name == "promote":
                    if proof.failed or proof.stopped:
                        return {"ok": False, "error": "failed" if proof.failed else "stopped"}
                    self._set_proof(set_number, promoted=True)
                    self._search_passed()
                else:
                    self._set_proof(set_number, stopped=name == "stop", last_ok_at=None)
            else:
                return {"ok": False, "error": "unknown_action"}
            self.store.event(sat_id=sat_id, set=set_number, result=name, trigger="owner")
            self.store.save()
        self._wake()
        return {"ok": True}

    def _can_go_back(self, d: dict) -> bool:
        return bool(d["can_back"] and d["set"] and not d["go_back"])

    # ---- the slow cycle

    def look(self, full: bool = False) -> None:
        """Reads the sources of the satellites and closes a set when something changed. Slow; one at a time, and not
        while an OTA installation or an image build runs. `full` also reads the Debian release again now."""
        with self._work:
            if not self._busy(None):
                self._look(full)
        self.watch()

    def _look(self, full: bool) -> None:
        with self.store.lock:
            seen = {s: dict(d) for s, d in self._seen().items() if d["snapshot_sha"] and not d["stale"]}
        snaps = {}
        for sat_id in seen:
            try:
                snaps[sat_id] = self._snapshot(sat_id)
            except (OSError, ValueError) as err:
                LOG.warning("System OTA: package list of %s unreadable: %s", sat_id, type(err).__name__)
        errors: dict[str, set[str]] = {sat_id: set() for sat_id in snaps}
        refreshed: dict[str, list[str]] = {}   # one apt update for each different source setup
        for sat_id, snap in snaps.items():
            setup = hashlib.sha256(repr((sorted(snap.sources.items()), sorted(snap.keyrings.items()))).encode())
            key = setup.hexdigest()
            if key not in refreshed:
                try:
                    refreshed[key] = self.apt.refresh(snap)
                except (pk.AptError, OSError) as err:
                    refreshed[key] = [f"apt: {type(err).__name__}"]
            errors[sat_id].update(refreshed[key])
        found = self._candidates(snaps, seen, errors)
        self._debian(snaps, full)
        self._close(found, snaps, seen, errors)
        with self.store.lock:
            now, known = self._clock(), self.store.data["source_errors"]
            for sat_id, lines in errors.items():
                before = known.get(sat_id, {})
                known[sat_id] = {line: before.get(line, now) for line in lines}
            self.store.save()
        self._clean()

    def _candidates(self, snaps, devices, errors) -> dict[str, list]:
        """sat_id -> what apt offers it, without the held packages. A newer version ends a hold. A satellite that
        fails is noted and left out."""
        with self.store.lock:
            search = self.store.data["search"]
            pinned = suspects.pins(search) if search else set()
            held = {n: h["version"] for n, h in self.store.data["held"].items()}
        out = {}
        for sat_id, snap in snaps.items():
            required = list(self._required(devices[sat_id]["board"]))
            try:
                found = self.apt.candidates(snap, pinned, required)
                newer = {c.name for c in found if c.name in held and c.new != held[c.name]}
                for name in newer:
                    held.pop(name)
                    with self.store.lock:
                        self.store.data["held"].pop(name, None)
                if held.keys() & {c.name for c in found}:
                    found = self.apt.candidates(snap, pinned | set(held), required)
            except (pk.AptError, OSError) as err:
                errors[sat_id].add(f"apt: {err}"[:200])
                continue
            out[sat_id] = found
        return out

    def _close(self, found, snaps, devices, errors) -> None:
        with self.store.lock:
            search = self.store.data["search"]
            proofs = self._proofs()
            numbers = self.store.numbers()
        if search:
            if search["set"] or not any(d["channel"] == "alpha" and d["health"] == HEALTHY and s in found
                                        for s, d in devices.items()):
                return
            suspects.next_try(search)
        else:
            newest = next((self.store.record(n) for n in reversed(numbers) if not proofs[n].failed), None)
            known = newest["index"] if newest else {}
            if not any(c.new not in known.get(c.name, []) for cands in found.values() for c in cands):
                return
        union = [c for cands in found.values() for c in cands]   # all of them: freeze joins the sources of one file
        if not union:
            if search:   # the alpha already has this group: nothing to try
                with self.store.lock:
                    self.store.data["search"] = suspects.passed(search)
                    self.store.save()
            return
        now = self._clock()
        number = next_number(date.fromtimestamp(now), numbers)
        set_dir = self.store.set_dir(number)
        try:
            dropped = pk.freeze(union, self.store.pool, set_dir, self._fetch) or []
        except (pk.PoolError, OSError) as err:
            shutil.rmtree(set_dir, ignore_errors=True)
            for sat_id in found:
                errors[sat_id].add(f"download: {err}"[:200])
            return
        reasons = dict(dropped)
        self.flaws.refresh({c.source for c in union}.union(*(_source_names(s.status) for s in snaps.values())))
        record = {"number": number, "closed_at": now, "severe": False, "changes": [], "index": {}, "depends": {},
                  "blocked": [{"name": n, "reason": why} for n, why in sorted(reasons.items())]}
        for c in sorted(union, key=lambda c: (c.name, c.new)):
            versions = record["index"].setdefault(c.name, [])   # dropped ones too: they close no second set
            if c.new in versions:    # the same change on a second satellite
                continue
            versions.append(c.new)
            if c.name in reasons:
                continue
            security, severe, cves = self.flaws.classify(c)
            record["severe"] = record["severe"] or severe
            record["depends"][c.name] = _depends(c.stanza)
            record["changes"].append({"name": c.name, "old": c.old, "new": c.new, "security": security, "cves": cves})
        if not record["changes"]:
            shutil.rmtree(set_dir, ignore_errors=True)
            return
        with self.store.lock:
            self.store.write_record(record)
            self._set_proof(number, severe=record["severe"])
            if search and search is self.store.data["search"]:   # the owner may have ended it meanwhile
                search.update(set=number, tries=search["tries"] + 1)
            self.store.event(sat_id=None, set=number, result="closed", trigger="search" if search else "auto")
            self.store.save()

    def _debian(self, snaps, full: bool) -> None:
        """A new Debian is only told: the change needs a new card."""
        now = self._clock()
        with self.store.lock:
            if not full and now - self.store.data["debian_at"] < DEBIAN_EVERY_S:
                return
        installed = set()
        for snap in snaps.values():
            text = "\n".join(snap.sources.values())
            for match in re.finditer(r"(?m)^(?:deb\s.*?debian\.org\S*\s+|Suites:\s*)([a-z]+)", text):
                installed.add(match.group(1))
        if not installed:
            return
        try:
            release = self._page(STABLE_RELEASE_URL).decode("utf-8", "replace")
        except OSError as err:
            LOG.warning("System OTA: Debian release not read: %s", type(err).__name__)
            return
        found = re.search(r"(?m)^Codename: ([a-z]+)$", release)
        with self.store.lock:
            self.store.data["debian_at"] = now
            if not found or found.group(1) in installed | {"stable"}:
                self.store.data["debian"] = None
            elif self.store.data["debian"] is None or self.store.data["debian"]["codename"] != found.group(1):
                self.store.data["debian"] = {"codename": found.group(1), "since": now}
                self._tell(nt.format_system_new_debian(found.group(1)))
            self.store.save()

    def _clean(self) -> None:
        """Keeps the files of what a satellite has, had or is offered, and of the sets still on their way to stable."""
        with self.store.lock:
            numbers, proofs = self.store.numbers(), self._proofs()
            keep = set()
            for d in self._seen().values():
                keep |= {d["set"], d["previous"], self._target(d, numbers), (d["offered"] or {}).get("set")}
            for n in reversed(numbers):
                if not proofs[n].failed:
                    keep.add(n)
                    if pr.complete(proofs[n]) or proofs[n].promoted:
                        break
        self.store.clean({n for n in keep if n})

    # ---- the short cycle

    def watch(self) -> None:
        """What happens by time alone, and the Telegram queue. Call every minute."""
        now = self._clock()
        with self.store.lock:
            data = self.store.data
            for sat_id, d in self._seen().items():
                reboot = d["reboot"]
                if reboot and not reboot["told"] and now - d["last_seen"] > NO_ANSWER_S:
                    reboot["told"] = True
                    d["broken"] = True
                    self._tell(nt.format_system_no_answer(reboot["set"], self._name(sat_id)), urgent=True)
            for name, held in data["held"].items():
                if not held["told"] and now - held["since"] >= HELD_S:
                    held["told"] = True
                    self._tell(nt.format_system_held(name, held["reason"]))
            numbers, proofs = self.store.numbers(), self._proofs()
            newest = next((n for n in reversed(numbers) if not proofs[n].failed), None)
            if newest and newest not in data["told"] and self._seen() and not pr.alphas(data["devices"], now) \
                    and not (pr.complete(proofs[newest]) or proofs[newest].promoted) \
                    and self.store.record(newest)["severe"]:
                data["told"] = data["told"] + [newest]
                self._tell(nt.format_system_severe_no_alpha(newest))
            todo = list(data["pushes"])
            self.store.save()
        left = list(todo)
        self.notifier.flush(left)
        with self.store.lock:
            newer = [p for p in self.store.data["pushes"] if not any(p is o for o in todo)]
            self.store.data["pushes"] = left + newer
            self.store.save()
