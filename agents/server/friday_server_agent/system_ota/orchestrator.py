"""System OTA on the VM (spec 2026-12-23 §5, §7, §10, §12, §13): what the satellites and the owner say, and the offer
that each satellite gets. rules.py has the rules between satellites and sets, look.py the cycles, view.py the page.

Task wiring: status(), report(), put_packages() and the page actions answer a request; look() is the slow cycle and
watch() the short one (every minute). look(), status() and put_packages() can run apt: call them in a thread.

Locking: `store.lock` guards the state. apt and downloads never run under it, so what they were asked for is checked
again before it is used. `_work` lets one look run at a time, `_sending` one flush of the Telegram queue.
All times are the VM's clock: a satellite's clock is never read.

The rules know nothing of apt. They ask a **box**, which knows one part (packages.AptBox): `part`, `suffix` of its
files, `tool` that a satellite needs for the way back (or None), snapshot(raw), installed(snap), audit(snap, board),
sources_of(snap), depends(candidate), newer(a, b), refresh(snap), candidates(snap, held, required),
plan(snap, set_dir, held, required), bootstrap(snap, set_dir), freeze(candidates, pool_dir, set_dir, fetch) and
check(record, set_dir, snaps). No answer is pk.AptError, a file that cannot be had is pk.PoolError. freeze() also links
each file in `<set_dir>/pool`: store.clean() reads there what a set still needs.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from friday_agent_core.system_ota import PROOF_GAP_S, REMINDER_GUARD_S, number_key, parse_report, parse_status

from ..ota import notify as nt
from . import packages as pk
from . import proof as pr
from . import web
from .look import SystemOtaLook
from .rules import HEALTHY, PROGRAM_DEAD, VOICE_OFF, SystemOtaRules, new_device
from .view import SystemOtaView

LOG = logging.getLogger("friday_server_agent.system_ota")
REPORT_IDS_KEPT = 50
HISTORY_KEPT = 20
OFFERS_KEPT = 3                     # a report can come after the offer of a newer set
REFUSED_RETRY_S = 3600              # what the satellite refused is offered again after this
_CANNOT_REPACK = re.compile(r"cannot repack ([a-z0-9][a-z0-9.+-]*)(?::[a-z0-9]+)?")   # as friday-system-apply says it
_SAT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class SystemOta(SystemOtaRules, SystemOtaLook, SystemOtaView):
    def __init__(self, store, box, flaws, notifier, *, auto_install, next_reminder_at, room_of, required_for, ota_busy,
                 clock=time.time, fetch=web.download, page=web.fetch_page, wake=lambda: None, taken=None, others=None):
        """`auto_install()` the OTA switch; `next_reminder_at()` time of the next reminder or alarm, or None;
        `room_of(sat_id)` room or None; `required_for(board)` packages of the inventory; `ota_busy(sat_id)` True while
        an OTA is ready or installing for this satellite or the server changes (a stopped OTA is not busy),
        `ota_busy(None)` True while an OTA installation or an image build runs; `wake()` asks for a look() soon.
        With more than one part (lanes.py): `taken()` the numbers of all sets; `others(sat_id)` the installations of the
        other parts there (`history`), if one of them has an offer or installs now (`busy`), and if the satellite has a
        fault that can be of any part (`fault`)."""
        self.store, self.box, self.flaws, self.notifier = store, box, flaws, notifier
        self._auto, self._reminder, self._room = auto_install, next_reminder_at, room_of
        self._required, self._busy, self._clock = required_for, ota_busy, clock
        self._fetch, self._page, self._wake = fetch, page, wake
        self._taken = taken or store.numbers
        self._others = others or (lambda sat_id: {"history": [], "busy": False, "fault": False})
        self.deaf: set[str] = set()              # satellites whose last status raised here (lanes.py)
        self._started = clock()
        self._work, self._sending = threading.Lock(), threading.Lock()
        self._planning = threading.Lock()        # one plan at a time: the other request thread stays free
        self._plans: dict[tuple, pk.Plan] = {}   # apt is slow and a satellite asks every few minutes
        self._packages: dict[str, dict[str, str]] = {}   # what each satellite has, from its last list
        for d in store.data["devices"].values():
            for key, value in new_device().items():
                d.setdefault(key, value)

    # ---- what a satellite sends

    def put_packages(self, sat_id: str, raw: bytes) -> None:
        """The package list of a satellite (gzip JSON). Raises ValueError and keeps the old one when it is bad."""
        if not _SAT_ID.fullmatch(sat_id or ""):
            raise ValueError("sat_id")
        snap = self.box.snapshot(raw)
        with self.store.lock:
            board = self._device(sat_id)["board"]
        audit, installed = self.box.audit(snap, board), self.box.installed(snap)
        with self.store.lock:
            self.store.write_snapshot(sat_id, raw)
            self._packages[sat_id] = installed
            # the next status says which hash this list has: the satellite's own way to hash it does not matter
            self._device(sat_id).update(unbound=True, stale=False, audit=audit, no_change=None,
                                        has_repack=self.box.tool is None or self.box.tool in installed)
            self.store.save()

    def status(self, data: dict) -> dict:
        """Saves what a satellite says about itself, moves the proof, and answers with its offer."""
        return self.hear(parse_status(data))

    def hear(self, s: dict, concerned: bool = True, can_back: bool = True) -> dict:
        """The same with a status that was checked. `concerned` False: its installation or its fault is of another part.
        `can_back` False: the satellite says that it has no way back in the release that runs now."""
        now = self._clock()
        sat_id = s["sat_id"]
        with self.store.lock:
            d = self._device(sat_id)
            if now - d["last_seen"] > PROOF_GAP_S:   # nobody knows how it was meanwhile: a fault counts from now again
                d["fault_since"] = None
                if d["go_back"] and d["go_back"]["done_at"]:
                    d["go_back"]["done_at"] = now
            self._moved(d, s["set"])
            d.update({k: s[k] for k in ("channel", "board", "model")}, last_seen=now, sha=s["packages_sha256"],
                     boot_id=s["booted_at_boot_id"], said=s["health"], health=s["health"] if concerned else VOICE_OFF,
                     installing=s["installing"] and concerned, says_back=can_back)
            if d["unbound"]:
                first = not d["snapshot_sha"]
                d.update(snapshot_sha=s["packages_sha256"], unbound=False)
                if first:                      # the next look can be 6 h away
                    self._wake()
            d["stale"] = d["snapshot_sha"] != s["packages_sha256"]
            running = {"set": d["go_back"]["set"], "kind": "set"} if d["go_back"] else d["offered"]
            if d["installing"] and running:
                d["silence"] = {"set": running["set"], "kind": running["kind"], "told": False}
            elif not d["installing"]:
                d["silence"] = None
                if d["health"] == HEALTHY:
                    d["broken"] = None
            if s["install_requested"] and not d["pressed"]:   # the satellite repeats a press until it has an effect
                self.install(sat_id)
            d["pressed"] = s["install_requested"]
            self._fault(sat_id, d)
            self._clear_doubts(sat_id, d)
            self._prove(d)
            self.store.save()
        offer = self._offer(sat_id)
        with self.store.lock:
            self.store.save()
        return offer

    def absent(self, sat_id: str) -> None:
        """The program that runs there does not know this part (an older release came back): what was open there has
        ended, and it is no tester. Its doubts stay."""
        with self.store.lock:
            d = self.store.data["devices"].get(sat_id)
            if d and d["last_seen"]:
                d.update(last_seen=0, installing=False, offer_open=False, go_back=None, silence=None, sick=None,
                         broken=None)
                self.store.save()

    # ---- the offer

    def _nothing(self, d: dict, reason: str, latest: str | None = None) -> dict:
        d["reason"] = reason
        if reason != "installing":
            d["offer_open"] = False
        if reason in ("up_to_date", "auto_off"):
            d["waiting_since"] = None
        # a plan that apt could not make is asked again, for as long as the press is for this set (_offer)
        if reason in ("up_to_date", "blocked"):
            d["install_requested"] = False
        return {"action": "none", "part": self.box.part, "set": None, "kind": None, "install": [], "remove": [],
                "reboot": False, "manual": False, "not_before": 0, "reason": reason, "latest": latest, "notes": [],
                "send": [self.box.part] if reason == "send_packages" else []}

    def _wait(self) -> int:
        """Seconds until a reminder or alarm of the next hour has passed."""
        due, now = self._reminder(), self._clock()
        return int(due - now) + 1 if due is not None and 0 <= due - now < REMINDER_GUARD_S else 0

    def _pick(self, sat_id: str, d: dict) -> tuple[str | None, str]:
        """(set, kind). Without dpkg-repack a satellite has no way back: a set only brings that tool first."""
        numbers = self.store.numbers()
        if d["has_repack"]:
            return self._target(sat_id, d, numbers), "set"
        with_tool = [n for n in numbers if self.box.tool in self._names_of(n)]
        return self._target(sat_id, {**d, "set": None}, with_tool), "bootstrap"

    def _wanted(self, sat_id: str, d: dict) -> str | None:
        """The set that a press is for. A bootstrap is only a step to it, or all that this satellite lacks."""
        return self._target(sat_id, d, self.store.numbers()) or self._pick(sat_id, d)[0]

    def _outside(self, sat_id: str) -> tuple[bool, int, bool]:
        """(OTA first, seconds to wait for a reminder, automatic updates). Asked without the lock: it is not ours."""
        return self._busy(sat_id), self._wait(), self._auto()

    def _way_back(self, d: dict, ota_busy: bool, wait: int) -> dict:
        back = d["go_back"]
        if self._clock() < back["retry_at"]:
            return self._nothing(d, "refused", d["set"])
        if ota_busy:
            return self._nothing(d, "ota", d["set"])
        # a program that gives no answer cannot say the reminder either
        dead = back["why"] == "fault" and d["health"] == PROGRAM_DEAD
        offered = self._offered(d, back["set"])
        return {**self._nothing(d, back["why"]), "action": "go_back", "set": back["set"], "kind": "set",
                "manual": back["why"] == "owner", "reboot": bool(offered and offered["reboot"]),
                "not_before": 0 if dead else wait}

    def _offer(self, sat_id: str) -> dict:
        ota_busy, wait, auto = self._outside(sat_id)
        with self.store.lock:
            d = self._device(sat_id)
            if d["installing"]:
                return self._nothing(d, "installing")
            if d["said"] == VOICE_OFF:
                return self._nothing(d, "voice_off")
            if d["go_back"] and d["set"] == d["go_back"]["set"]:
                return self._way_back(d, ota_busy, wait)
            if d["unbound"] or d["stale"] or not d["snapshot_sha"]:
                return self._nothing(d, "send_packages")
            number, kind = self._pick(sat_id, d)
            if number is None:
                d["blocked"] = None
                return self._nothing(d, "up_to_date", d["set"])
            if d["install_requested"]:
                wanted = self._wanted(sat_id, d)
                d["pressed_set"] = d["pressed_set"] or wanted      # a release before this one saved a press without it
                d["install_requested"] = d["pressed_set"] == wanted
            if self._others(sat_id)["busy"]:
                return self._nothing(d, "busy", number)
            record = self.store.record(number)
            held = {c["name"] for c in record["changes"] if self._held_back(c["name"], c["new"])}
            key = (sat_id, number, kind, d["snapshot_sha"], tuple(sorted(held)))
            plan, board = self._plans.get(key), d["board"]
        if plan is None:
            plan = self._plan(sat_id, number, kind, held, board)
            ota_busy, wait, auto = self._outside(sat_id)     # apt can take minutes
            with self.store.lock:
                if isinstance(plan, str):
                    return self._nothing(d, plan, number)
                self._plans = {k: v for k, v in self._plans.items() if k[0] != sat_id} | {key: plan}
        with self.store.lock:
            if self._pick(sat_id, d) != (number, kind):   # stopped or failed while apt worked
                return self._nothing(d, "changed")
            d["blocked"] = plan.blocked
            if plan.blocked:
                return self._nothing(d, "blocked", number)
            if not plan.install and not plan.remove:
                if not held:
                    none = d["no_change"]
                    before = none["sets"] if none and none["sha"] == d["snapshot_sha"] else []
                    d["no_change"] = {"sha": d["snapshot_sha"], "sets": sorted({*before, number})}
                return self._nothing(d, "up_to_date", number)
            manual, now, others = d["install_requested"], self._clock(), self._others(sat_id)
            if others["busy"]:         # again: another part may have offered while apt worked
                return self._nothing(d, "busy", number)
            if not manual and not pr.may_install(d["history"] + others["history"], now, record["severe"]):
                return self._nothing(d, "daily_limit", number)
            if not manual and d["refused"] and now - d["refused_at"] < REFUSED_RETRY_S:
                return self._nothing(d, "refused", number)
            if ota_busy:
                return self._nothing(d, "ota", number)
            if not manual and not auto:
                return self._nothing(d, "auto_off", number)
            if not manual and d["health"] != HEALTHY:
                return self._nothing(d, "unhealthy", number)
            before = [o for o in [d["offered"], *d["earlier"]] if o and o["set"] != number]
            d["earlier"] = before[:OFFERS_KEPT - 1]
            d["offered"] = {"set": number, "kind": kind, "reboot": plan.reboot, "channel": d["channel"], "done": False,
                            "shas": [c.sha256 for c in plan.install], "names": {c.name: c.new for c in plan.install}}
            d["waiting_since"] = d["waiting_since"] or now
            d.update(offer_open=True, reason="reminder" if wait else None)
            if d["late_back"] == number:      # the report of that way back is lost: the next one is of this offer
                d["late_back"] = None
        security = {(c["name"], c["new"]): c["security"] for c in record["changes"]}
        return {
            "action": "install", "part": self.box.part, "set": number, "kind": kind,
            "install": [{"name": c.name, "version": c.new, "sha256": c.sha256, "size": c.size,
                         "url": f"/v1/system/file/{c.sha256}?sat_id={sat_id}",
                         **({"filename": c.filename} if c.filename else {})} for c in plan.install],
            "remove": list(plan.remove), "reboot": plan.reboot, "manual": manual, "not_before": wait,
            "reason": "reminder" if wait else "", "latest": number,
            "notes": [{"name": c.name, "old": c.old, "new": c.new, "security": security.get((c.name, c.new), False)}
                      for c in plan.install], "send": []}

    def _plan(self, sat_id: str, number: str, kind: str, held: set[str], board: str | None) -> pk.Plan | str:
        """What the set changes on this satellite, or the reason why nobody can say now."""
        if self._busy(None):
            return "ota"
        testing = self.testing      # hours, and the box is free: the sets that are closed can go on
        if self._work.locked() and not testing:     # a look has apt for minutes: the satellite asks again
            return "changed"
        if not self._planning.acquire(blocking=False):     # the same for the plan of another request
            return "changed"
        try:
            snap = self._snapshot(sat_id)
            plan = (self.box.bootstrap(snap, self.store.set_dir(number)) if kind == "bootstrap" else
                    self.box.plan(snap, self.store.set_dir(number), held, list(self._required(board))))
            return "changed" if testing and self.testing is not testing else plan     # the look goes on since then
        except (pk.AptError, OSError, ValueError) as err:
            LOG.warning("System OTA: no plan for %s: %s", sat_id, type(err).__name__)
            return "plan_failed"
        finally:
            self._planning.release()

    def package_file(self, sat_id: str, sha256: str) -> str | None:
        """Only the files of what is offered to this satellite."""
        with self.store.lock:
            offered = (self.store.data["devices"].get(sat_id) or {}).get("offered")
        if not offered or sha256 not in offered["shas"]:
            return None
        path = os.path.join(self.store.pool, f"{sha256}{self.box.suffix}")
        return path if os.path.isfile(path) else None

    # ---- reports

    def report(self, data: dict) -> dict:
        r = parse_report(data)
        sat_id, result = r["sat_id"], r["result"]
        with self.store.lock:
            d = self._device(sat_id)
            if r["id"] in d["report_ids"]:
                return {"ok": True, "duplicate": True}
            back = d["go_back"]
            late = d["late_back"] if result == "went_back" and not back else None
            number = r["set"] or (back["set"] if back else late or (d["offered"] or {}).get("set"))
            offered = self._offered(d, number)
            open_offer = bool(offered) and not offered["done"]
            is_back = bool(back) and number == back["set"] and result != "installed"
            trigger = back["why"] if is_back else "manual" if d["install_requested"] else "auto"
            error = r["error"] or r["stage"]
            if is_back:
                self._back_report(sat_id, d, result, error)
            elif late and number == late:      # the status said it before
                d["late_back"] = None
            elif open_offer or number and number == d["set"] and result in ("went_back", "failed"):
                # else: a set it was never offered, or a result that is known already; only recorded
                self._install_report(sat_id, d, number, (offered or {}).get("kind", "set"), result, error)
            # last: when something above raises, the satellite sends the report again and it is not a duplicate
            d["report_ids"] = (d["report_ids"] + [r["id"]])[-REPORT_IDS_KEPT:]
            # the tool for the way back comes first, under the number of the same set: the history tells them apart
            tool = result == "installed" and (offered or {}).get("kind") == "bootstrap"
            self.store.event(sat_id=sat_id, set=number, result=result, stage="bootstrap" if tool else r["stage"],
                             error=r["error"] or "", trigger=trigger)
            self.store.save()
        self._wake()
        return {"ok": True}

    def _back_report(self, sat_id: str, d: dict, result: str, error: str) -> None:
        back = d["go_back"]
        if result == "refused":
            back.update(refused=back["refused"] + 1, retry_at=self._clock() + REFUSED_RETRY_S)
            if back["why"] != "fault":
                back["error"] = error
            return               # it ends by time (_judge_late), not by a count: what refuses it can pass
        d.update(silence=None, stale=True)
        if result == "went_back":
            d["late_back"] = None
            self._is_back(d)     # the next status says if the fault is gone
            return
        if back["why"] == "fault":
            self._guilty(sat_id, d)
        d.update(broken=back["set"], can_back=False, go_back=None)
        self._tell_failure(sat_id, back["set"], broken=True)

    def _install_report(self, sat_id: str, d: dict, number: str, kind: str, result: str, error: str) -> None:
        now, offered = self._clock(), self._offered(d, number)
        if result in ("went_back", "failed"):
            self._broke(sat_id, d, number, kind, error)
        d.update(silence=None, stale=True, offer_open=False)
        if result == "refused":     # nothing changed there: no proof, search or failure; the request stays
            found = _CANNOT_REPACK.fullmatch(error)
            if found and kind == "set" and self._note_cannot_repack(sat_id, found.group(1), offered):
                return           # the next set goes without this package, and must not wait for the next try
            d.update(refused=d["refused"] + 1, refused_at=now, refused_why=error)
            return
        if offered:
            offered["done"] = True
        # a bootstrap only brings a tool: the press was for the set that comes after it
        pressed = d["install_requested"] and kind == "bootstrap" and result == "installed"
        d.update(refused=0, install_requested=pressed, waiting_since=None)
        if kind == "set":
            d["history"] = (d["history"] + [now])[-HISTORY_KEPT:]
        if result == "installed":
            if kind == "set":
                self._moved(d, number)
                d.update(can_back=True, says_back=True, installed_at=now, installed_count=d["installed_count"] + 1)
            return
        if result == "failed":
            d.update(broken=number, go_back=None)
        self._tell_failure(sat_id, number, error, broken=result == "failed")

    # ---- owner actions

    def install(self, sat_id: str) -> None:
        """The button: install the set that is offered now, without the daily limit and also with automatic updates off.
        A set that closes later is not what the owner asked for."""
        with self.store.lock:
            d = self._device(sat_id)
            d.update(held_sets=[], refused_at=0)
            wanted = self._wanted(sat_id, d)
            d.update(install_requested=wanted is not None, pressed_set=wanted)
            self.store.event(sat_id=sat_id, set=None, result="install_requested", trigger="owner")
            self.store.save()

    def action(self, name: str, set_number: str | None, sat_id: str | None = None) -> dict:
        with self.store.lock:
            if name == "go_back":
                d = self.store.data["devices"].get(sat_id)
                if d and self._installs(d):
                    return {"ok": False, "error": "installing"}
                if not d or not self._can_go_back(d) or set_number not in (None, d["set"]):
                    return {"ok": False, "error": "cannot_go_back"}
                set_number = d["set"]
                self._go_back(d, "owner")
                changes, held = self._versions_of(set_number), self.store.data["held_sets"]
                for n in self.store.numbers():       # the newer ones with the same change would bring it again
                    if n == set_number or number_key(n) > number_key(set_number) and changes & self._versions_of(n):
                        held += [n] if n not in held else []
                if (self.store.data["search"] or {}).get("set") == set_number:   # the owner answers for the open try
                    self._failed(sat_id, set_number, "owner")
            elif name in ("promote", "stop", "resume"):
                proofs = self._proofs()
                if set_number not in proofs:
                    return {"ok": False, "error": "unknown_set"}
                if name == "promote":
                    if error := self._no_promote(set_number, proofs, self._paused(proofs)):
                        return {"ok": False, "error": error}
                    self._promoted(set_number)
                else:
                    self._set_proof(set_number, stopped=name == "stop", last_ok_at=None)
            else:
                return {"ok": False, "error": "unknown_action"}
            self.store.event(sat_id=sat_id, set=set_number, result=name, trigger="owner")
            self.store.save()
        self._wake()
        return {"ok": True}

    def _can_go_back(self, d: dict) -> bool:
        return bool(self._has_way_back(d) and d["set"] and not d["go_back"] and not self._installs(d))

    @staticmethod
    def _installs(d: dict) -> bool:
        """From the offer to its result, the satellite can start at any moment, and a way back would be lost."""
        return d["installing"] or d["offer_open"]
