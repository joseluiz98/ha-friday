"""The cycles of the System OTA: look() reads the sources and closes sets, watch() does what happens by time alone
(spec 2026-12-23 §5, §12, §13.3)."""
from __future__ import annotations

import logging
import re
import shutil
from contextlib import nullcontext
from datetime import date

from friday_agent_core.system_ota import HELD_S, NO_ANSWER_S, PARTS, next_number

from ..ota import notify as nt
from . import packages as pk
from . import proof as pr
from . import suspects
from .rules import NO_WAY_BACK

LOG = logging.getLogger("friday_server_agent.system_ota")
STABLE_RELEASE_URL = "http://deb.debian.org/debian/dists/stable/Release"
DEBIAN_EVERY_S = 24 * 3600
SETS_SHOWN = 10                     # the page has the newest ones
_OUR_PATH = re.compile(r"file:\S+|(?<![\w:/.-])/[\w.+~-]+/\S*")   # a path of the VM; not a part of an address


def _note(errors: dict[str, str], line: str) -> None:
    """Keeps one error for each source: the text before the first ': ' names it, and the rest changes with each try."""
    line = _OUR_PATH.sub("(file)", line)[:200]
    errors[line.split(": ")[0]] = line


class SystemOtaLook:
    _blind_looks = 0             # looks in a row that could read no satellite
    _asked = _answered = False   # in this look: apt was asked for candidates, and gave them for a satellite
    testing: dict | None = None  # {set, since}: the box tests this frozen set now, for the page

    @property
    def blind(self) -> bool:
        """apt works for no satellite, so no set can close: the sensor must not say that all is current."""
        return self._blind_looks >= 2      # one bad look can be the network

    @property
    def _solver(self) -> str:
        """Who gave no answer, in an error that the page shows."""
        return "apt" if self.box.part == PARTS[0] else self.box.part

    @staticmethod
    def _setup(snap) -> str:
        """Satellites with the same sources need one read of them."""
        return repr((sorted(snap.sources.items()), sorted(snap.keyrings.items()))
                    if isinstance(snap, pk.Snapshot) else snap)

    def look(self, full: bool = False) -> bool:
        """Reads the sources of the satellites and closes a set when something changed. Slow; one at a time, and not
        while an OTA installation or an image build runs. `full` also reads the Debian release again now.
        False: skipped for one of those, so ask again soon."""
        with self._work:
            skipped = self._busy(None)
            if not skipped:
                with getattr(self.box, "looking", nullcontext)():     # a box can limit what one look takes
                    self._look(full)
        self.watch()
        return not skipped

    def _look(self, full: bool) -> None:
        with self.store.lock:
            self._end_cannot_repack()
            seen = {s: dict(d) for s, d in self._seen().items() if d["snapshot_sha"] and not d["stale"]}
        snaps, errors = {}, {}
        for sat_id in seen:
            try:
                snaps[sat_id], errors[sat_id] = self._snapshot(sat_id), {}
            except (OSError, ValueError) as err:
                LOG.warning("System OTA: package list of %s unreadable: %s", sat_id, type(err).__name__)
        self._asked = self._answered = False
        readable = self._refresh(snaps, errors)
        self._debian(snaps, full)
        self._severe_again(readable, seen, errors)
        self._close(readable, seen, errors)
        if self._answered:
            self._blind_looks = 0
        elif seen and (self._asked or not readable):     # a look that asked apt nothing says neither
            self._blind_looks += 1
        with self.store.lock:
            now, known = self._clock(), self.store.data["source_errors"]
            for sat_id, lines in errors.items():
                before = known.get(sat_id, {})
                known[sat_id] = {source: {"since": before.get(source, {}).get("since", now), "text": text}
                                 for source, text in lines.items()}
            self._end_holds()
            self.store.save()
        self._clean()

    def _refresh(self, snaps, errors) -> dict[str, pk.Snapshot]:
        """One apt update for each different source setup. Gives the satellites whose sources could be read."""
        lines: dict[str, list[str]] = {}
        failed = set()
        for sat_id, snap in snaps.items():
            setup = self._setup(snap)
            if setup not in lines:
                try:
                    lines[setup] = self.box.refresh(snap)
                except (pk.AptError, OSError) as err:
                    lines[setup] = [str(err) if isinstance(err, pk.AptError)
                                    else f"{self._solver}: {type(err).__name__}"]
                    failed.add(setup)
            for line in lines[setup]:
                _note(errors[sat_id], line)
        return {s: snap for s, snap in snaps.items() if self._setup(snap) not in failed}

    def _candidates(self, snaps, devices, errors, pinned: set[str], waits: set[str] = frozenset(),
                    again: set[str] = frozenset()) -> dict[str, list]:
        """sat_id -> what apt offers it, without `waits`, the versions that failed, the packages without a way back
        (except `again`) and the suspects in `pinned` (a newer version of a suspect is another matter). A satellite that
        fails is noted and left out."""
        out = {}
        for sat_id, snap in snaps.items():
            self._asked = True
            required = list(self._required(devices[sat_id]["board"]))
            with self.store.lock:
                left_out = set(waits) | (set(self._cannot_repack()) - again)
            try:
                while True:
                    found = self.box.candidates(snap, left_out, required)
                    with self.store.lock:
                        bad = {c.name for c in found if self._held_back(c.name, c.new)
                               or c.name in pinned and self._suspected(c.name, c.new)} - left_out
                    if not bad:
                        break
                    left_out |= bad
            except (pk.AptError, OSError) as err:
                _note(errors[sat_id], f"{self._solver}: {err}")
                continue
            out[sat_id] = found
            self._answered = True
        return out

    # ---- closing a set

    def _mark(self) -> str:
        """What a new set depends on. A report can change it while apt or a download runs."""
        search = self.store.data["search"] or {}
        return repr(([search.get(k) for k in ("queue", "group", "set")],
                     {n: h["version"] for n, h in self.store.data["held"].items()},
                     sorted(self._cannot_repack()),
                     [n for n, p in self._proofs().items() if p.failed],
                     [sorted(d["doubts"]) for d in self.store.data["devices"].values()]))

    def _tries(self) -> list[tuple[list[str], list[str]]]:
        """[(group, satellites that must try it)]: the open try, or the groups that can be tried now. An open try that
        cannot go on goes back to the queue. A package that waits for a satellite that cannot try holds only what
        depends on it, not the rest of its group. Last come all of them together: apt may refuse each group alone because
        of a tie that `Depends` does not say."""
        search = self.store.data["search"]
        if not search:
            return []
        if search["set"]:
            lost = search["set"] in self.store.data["held_sets"] or not self._has_files(search["set"])
            testers = None if lost else self._testers([n for n in search["group"] if self._doubt(n)])
            if testers:
                return [(search["group"], testers)]
            suspects.reopen(search)
            self._trim_search()
            search = self.store.data["search"]
        tries, queue = [], []
        for group in search["queue"] if search else []:
            part = [n for tied in pr.components(group, search["deps"]) if self._testers(tied) for n in tied]
            if part and not self._stopped(group):
                tries.append((part, self._testers(part)))
                queue += [part, rest] if (rest := [n for n in group if n not in part]) else [part]
            else:
                queue.append(group)
        if tries:
            search["queue"] = queue
        if len(tries) > 1:
            together = sorted(n for group, _ in tries for n in group)
            tries.append((together, self._testers(together)))
        return tries

    def _severe_again(self, snaps, devices, errors) -> None:
        """A severe flaw does not wait a week: each new version that fixes one is tried once more on a satellite that
        could not repack what it has."""
        with self.store.lock:
            held, pinned = self._cannot_repack(), suspects.names(self.store.data["search"])
        if not held:
            return
        found = self._candidates(snaps, devices, errors, pinned, again=set(held))
        union = [c for cands in found.values() for c in cands]
        self._read_flaws(union, snaps)
        for c in union:
            tried = held[c.name]["version"] if c.name in held else None      # the version of the last refusal
            if tried and self.box.newer(c.new, tried) and self.flaws.classify(c)[1]:
                with self.store.lock:
                    if c.name in self.store.data["cannot_repack"]:
                        self.store.data["cannot_repack"][c.name]["over"] = True

    def _close(self, snaps, devices, errors) -> None:
        with self.store.lock:
            if self._judging():    # its set would close again under a new number
                return
            numbers, proofs = self.store.numbers(), self._proofs()
            newest = next((n for n in reversed(numbers) if not proofs[n].failed), None)
            known = self.store.record(newest)["index"] if newest else {}
            unwanted = newest and (newest in self.store.data["held_sets"] or proofs[newest].stopped)
            if newest and (self._names_of(newest) & set(self._cannot_repack())
                           or not self._has_files(newest) and not unwanted):   # the owner's no is for a new number too
                known = {}         # a satellite cannot install this set: the rest of it closes again
            tries = self._tries()
            if any(s not in devices for _, testers in tries for s in testers):
                return             # its new package list comes with the next status: that is not a missing alpha
            mark, search = self._mark(), self.store.data["search"]
            open_try, suspected = bool(search and search["set"]), suspects.names(search)
        for group, testers in tries:
            found = self._candidates(snaps, devices, errors, suspected - set(group))
            if open_try and all(s in found for s in testers) or all(
                    any(c.name in group for c in found.get(s, [])) or self._has_all(s, group) for s in testers):
                break
        else:
            group, found = [], self._candidates(snaps, devices, errors, suspected)

        def union() -> list:      # all of them: freeze joins the sources of one file
            return [c for cands in found.values() for c in cands]

        new = [c for c in union() if c.new not in known.get(c.name, [])]
        wanted = set(group)
        if group and not open_try and self._is_try(newest, group, suspected):
            self._open(mark, group, wanted, newest)       # its try was put aside, and no newer set closed since
            return
        if group:
            self._read_flaws(union(), snaps)
            severe = {c.name for c in new if self.flaws.classify(c)[1]}
            if open_try and not severe:
                return
            # a try has its group and what cannot wait; what is only new waits for the end of the search
            wanted |= severe
            while more := {n for c in union() if c.name in wanted for n in self.box.depends(c)} - wanted:
                wanted |= more
            waits = {c.name for c in new} - wanted
            if waits:
                only = self._candidates(snaps, devices, errors, suspected - set(group), waits)
                if open_try or set(group) & {c.name for cands in only.values() for c in cands}:   # else it needs them
                    found = only
            wanted = set(group) | {c.name for c in union() if c.new not in known.get(c.name, [])}
        elif not new:
            return
        if not union() or group and not open_try and not set(group) & {c.name for c in union()}:
            return               # every satellite has the group: the healthy time of its testers is the try
        record = self._freeze(union(), snaps, errors)
        if record and not self._tested(record, snaps, errors):
            shutil.rmtree(self.store.set_dir(record["number"]), ignore_errors=True)
            return
        if record and not self._open(mark, group, wanted, record["number"], record):
            shutil.rmtree(self.store.set_dir(record["number"]), ignore_errors=True)
            self._wake()

    def _tested(self, record: dict, snaps, errors) -> bool:
        """The box tests the frozen set, which can take hours. What fails is held, and the next look closes a set
        without it."""
        self.testing = {"set": record["number"], "since": self._clock()}
        try:
            bad = self.box.check(record, self.store.set_dir(record["number"]), snaps)
        except pk.AptError as err:
            if isinstance(err, pk.Stopped):
                self._wake()
            else:
                for sat_errors in errors.values():
                    _note(sat_errors, f"test: {err}")
            return False
        finally:
            self.testing = None
        if bad:
            versions = {c["name"]: c["new"] for c in record["changes"]}
            with self.store.lock:
                for name, why in bad.items():
                    self._hold([name], why, versions)
                self.store.save()
            self._wake()
        return not bad

    def _has_all(self, sat_id: str, group: list[str]) -> bool:
        """This satellite has the whole group already: its healthy time is the try."""
        with self.store.lock:
            installed = self._installed(sat_id) or {}
            return all(installed.get(n) == self._doubt(n) for n in group)

    def _is_try(self, number: str | None, group: list[str], suspected: set[str]) -> bool:
        with self.store.lock:
            if not number or number in self.store.data["held_sets"] or not self._has_files(number):
                return False
            changes = {c["name"]: c["new"] for c in self.store.record(number)["changes"]}
            return suspected & set(changes) == set(group) and all(changes[n] == self._doubt(n) for n in group)

    def _open(self, mark: str, group: list[str], wanted: set[str], number: str, record: dict | None = None) -> bool:
        """Saves a closed set, and the try that it is. False when a report moved the state meanwhile."""
        with self.store.lock:
            if self._mark() != mark:
                return False
            search = self.store.data["search"]
            if record:
                self.store.write_record(record)
                self._set_proof(number, severe=record["severe"])
            if group:
                if not search["set"]:
                    search["queue"] = [group] + [g for g in search["queue"] if not set(g) <= set(group)]
                suspects.opened(search, number, wanted)
                self._save_search(search)
            elif search:
                suspects.reopen(search)      # the alphas move on to this set
            if record:
                self._trim_search({c["name"] for c in record["changes"]
                                   if (doubt := self._doubt(c["name"])) and self.box.newer(c["new"], doubt)})
                self.store.event(sat_id=None, set=number, result="closed", trigger="search" if group else "auto")
            self.store.save()
            return True

    def _read_flaws(self, union, snaps) -> None:
        self.flaws.refresh({c.source for c in union}.union(*map(self.box.sources_of, snaps.values())))

    def _freeze(self, union, snaps, errors) -> dict | None:
        """Downloads the files and writes the frozen index. Gives the record of the set, or None."""
        now = self._clock()
        number = next_number(date.fromtimestamp(now), self._taken())
        set_dir = self.store.set_dir(number)
        shutil.rmtree(set_dir, ignore_errors=True)   # left by a restart in the middle
        try:
            reasons = dict(self.box.freeze(union, self.store.pool, set_dir, self._fetch) or [])
        except (pk.PoolError, OSError) as err:
            shutil.rmtree(set_dir, ignore_errors=True)
            for sat_errors in errors.values():
                _note(sat_errors, f"download: {err}")
            return None
        self._read_flaws(union, snaps)
        record = {"number": number, "closed_at": now, "severe": False, "severe_items": [], "changes": [], "index": {},
                  "depends": {},
                  "blocked": [{"name": n, "reason": _OUR_PATH.sub("(file)", why)}
                              for n, why in sorted(reasons.items())]}
        for c in sorted(union, key=lambda c: (c.name, c.new)):
            versions = record["index"].setdefault(c.name, [])   # dropped ones too: they close no second set
            if c.new in versions:    # the same change on a second satellite
                continue
            versions.append(c.new)
            if c.name in reasons:
                continue
            security, severe, cves = self.flaws.classify(c)
            if severe:
                record["severe"] = True
                record["severe_items"] += cves or [c.name]
            record["depends"][c.name] = self.box.depends(c)
            record["changes"].append({"name": c.name, "old": c.old, "new": c.new, "security": security, "cves": cves})
        if not record["changes"]:
            shutil.rmtree(set_dir, ignore_errors=True)
            return None
        return record

    # ---- a new Debian, old files

    def _debian(self, snaps, full: bool) -> None:
        """A new Debian is only told: the change needs a new card."""
        if self.box.part != PARTS[0]:
            return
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
        """Keeps the files of what each satellite has, had or is offered (also one that is away), of the set that it gets
        when that one fails there or is stopped, and of the sets from the newest one that stable can have now."""
        with self.store.lock:
            numbers, proofs = self.store.numbers(), self._proofs()
            barred = self._barred(proofs)
            keep = set()
            for sat_id, d in self.store.data["devices"].items():
                target = self._target(sat_id, d, numbers)
                keep |= {d["set"], d["previous"], target, (d["offered"] or {}).get("set")}
                if target:
                    keep.add(self._target(sat_id, d, numbers[:numbers.index(target)]))
            doubted = {key for d in self.store.data["devices"].values() for key in d["doubts"]}
            keep |= {n for n in numbers[-SETS_SHOWN:]     # the owner may promote it when nobody can clear it
                     if any(f"{name} {version}" in doubted for name, version in self._versions_of(n))}
            for n in reversed(numbers):
                if not proofs[n].failed or n in self._judging():
                    keep.add(n)
                    if pr.proven(proofs[n]) and not proofs[n].failed and n not in barred:
                        break
        self.store.clean({n for n in keep if n})

    # ---- the short cycle

    def watch(self) -> None:
        """What happens by time alone, and the Telegram queue. Call every minute."""
        now = self._clock()
        with self.store.lock:
            data = self.store.data
            for sat_id, d in self._seen().items():
                silence = d["silence"]
                if silence and not silence["told"] and now - max(d["last_seen"], self._started) > NO_ANSWER_S:
                    # nobody could answer a server that was off
                    if not d["go_back"]:     # a way back has its own verdict
                        self._broke(sat_id, d, silence["set"], silence["kind"], "no answer")
                    silence["told"] = True
                    d["broken"] = silence["set"]
                    self._tell(nt.format_system_no_answer(silence["set"], self._name(sat_id)), urgent=True)
            self._judge_late()
            self._end_cannot_repack()
            for name, held in sorted(self._holds().items()):
                if not held["told"] and now - held["since"] >= HELD_S:
                    held["told"] = True
                    self._tell(nt.format_system_held(name, nt.SYSTEM_NO_WAY_BACK if held["reason"] == NO_WAY_BACK
                                                     else held["reason"]))
            self._severe_without_alpha()
            self.store.save()
        with self._sending:       # two flushes of one queue would send a message two times
            with self.store.lock:
                todo = list(self.store.data["pushes"])
            left = list(todo)
            self.notifier.flush(left)
            with self.store.lock:
                added = [p for p in self.store.data["pushes"] if not any(p is o for o in todo)]
                self.store.data["pushes"] = left + added
                self.store.save()

    def _severe_without_alpha(self) -> None:
        """One message for each case, not for each set that has it. An alpha satellite ends the cases."""
        data, seen = self.store.data, self._seen()
        if pr.alphas(data["devices"], self._clock()):
            data["told"] = []
            return
        proofs = self._proofs()
        newest = next((n for n in reversed(proofs) if not proofs[n].failed), None)
        if not newest or pr.proven(proofs[newest]) or not any(self._changes_here(s, newest) for s in seen):
            return
        items = self.store.record(newest)["severe_items"]
        if set(items) - set(data["told"]):
            data["told"] = sorted({*data["told"], *items})
            self._tell(nt.format_system_severe_no_alpha(newest))
