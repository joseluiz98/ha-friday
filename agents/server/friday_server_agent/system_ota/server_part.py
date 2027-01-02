"""The server in the System OTA (spec 2026-12-23 §5.2, §5.3, §6, §9): a set is a new image of the release that runs, and
new libraries for this agent. server_build.py makes and tests the image, ota/server_install.py puts it in service; here
is what decides.

There is one server, so there is no search and no second tester. Its state is one record (`devices["server"]` of its own
SystemStore), and it is saved before each step:

| State | What happens | Next state | Saved first | The owner sees |
|---|---|---|---|---|
| current | the daily look finds nothing new | current | `next_look` | current |
| current, ready | the look finds something new | (builds) | `tries` of these versions | nothing yet |
| (builds) | no answer, or the machine stops | as before; 3 tries, then held | - | the error, after a day |
| (builds) | an OTA or an image build begins, or the agent stops | the build ends; as before, looks again after it | - | as before |
| (builds) | the build or a test fails | current + held: the libraries of the part that failed; Debian only when alone | record, `held` | held, set failed |
| (builds) | it passes | ready | record, `ready` | waiting, or no satellite in alpha |
| ready | an OTA brought another release | current, looks again now | `sha`, `changed_at` | current |
| ready | `Stop` | the same set, and no look, until `Resume`; also what an OTA made again of it | `proofs` | held, promotion stopped |
| ready | a safe moment; for a set with no image, also no proof under way | step `switch` | `step` | installing |
| `switch` | deferred, blocked | ready | `reason` | waiting (blocked: told once) |
| `switch` | interrupted | ready; the second time: held | `strikes` | waiting, then held |
| `switch` | went back, failed | current + held versions | `held` | held, and told |
| `switch` | installed | in proof, and `agent` when the set has libraries for it | `set`, `previous` | in proof |
| `agent` | a safe moment | step `agent`, and this program is replaced | `step` | installing |
| `agent` | an OTA changed the libraries, or the files of the set are gone | current, looks again now | `agent` | current |
| step `agent` | blocked: no space | `agent`, asks again in an hour | `reason` | told once |
| step `agent` | the libraries did not install, the first time | `agent`, again in an hour | `strikes` | waiting |
| step `agent` | installed; or anything else | `agent` ends; the libraries are held when it failed | `held` | told when it failed (urgent: the way back too) |
| in proof | 48 h of health (24 h for a severe set), counted when the agent has its libraries too | current | `proofs` | current |
| in proof | 10 min of fault with no gap, or `Go back` | `go_back` | `go_back` | waiting |
| `go_back` of a fault | it works again, or nobody can say (somebody stopped the container) | in proof | `go_back` | in proof |
| `go_back` | nobody talks to her | step `back` | `step` | installing |
| step `back` | installed | the previous set, `agent` with its old libraries; the versions are held | `held` | held |
| step `back` | the previous image does not work either | the previous image stays, and the set is ready again; the second time also stopped | `cleared` | told; then it waits for `Resume` |
| step `back` | interrupted two times | in proof; only the owner can ask for it again | `previous` | told |

An agent that starts finds the step: the installer gives the outcome (`system_result`), or, when the agent stopped
before the installer began or after it ended, the container that runs says what happened.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict
from datetime import date
from typing import Callable

from friday_agent_core import third_party
from friday_agent_core.system_ota import (
    DAY_S, FAULT_S, HELD_S, LOOK_S, NO_SAFE_MOMENT_S, PROOF_GAP_S, PROOF_S, PROOF_SEVERE_S, REMINDER_GUARD_S,
    next_number,
)

from ..ota import notify as nt
from . import packages as pk
from . import proof as pr
from . import pypi
from . import server_build as sb
from .look import _OUR_PATH, SETS_SHOWN
from .store import Unreadable
from .view import SOURCE_ERROR_AFTER_S, _once

LOG = logging.getLogger("friday_server_agent.system_ota")
PART = ID = "server"
EVERY_S = DAY_S - 3600              # one look a day, also when each one starts a little later than the last
DISK_MIN = 10 * 1024 ** 3
CLOSE_S = 20
BLOCKED_S = 3600                    # each try asks Proxmox for a snapshot
TRIES = 3                           # builds of the same versions that ended without an answer
STRIKES = 2                         # the same for the change itself, which stops the voice
OWNER = ("no_alpha", "auto_off", "stopped")     # what waits for the owner is not stuck
IMAGE = "image"                     # base and Debian packages: `apt-get upgrade` takes them all, or none
_BASE = re.compile(r"(?m)^ARG BASE=(\S+)$")
_NEW = {
    "sha": "", "release": "", "tag": "", "set": None, "ready": None,
    "previous": None,               # {"tag", "set"} of what the installed set replaced; a tag None: the same image.
                                    # "tried": the way back to it was cut two times
    "step": None, "go_back": None, "agent": None, "strikes": 0, "tries": None, "done": None, "base": None,
    "cleared": {},                  # {set: ways back that did not help, so the fault was not of the set}
    "next_look": 0, "changed_at": 0, "seen_at": 0, "fault_since": None, "waiting_since": None, "reason": None,
    "pressed": False, "broken": False, "error": None, "looks_failed": 0, "blocked_told": None, "stuck_told": None,
    "severe_told": [], "retry_at": 0, "health": None,
}


def pinned() -> set[str]:
    """The libraries that only a release of ours changes."""
    return {pypi.name_of(item["name"]) for item in third_party.load()
            if item["kind"] == "pip" and item["target"] == "server" and item["mode"] != "auto"}


def _changed(wheels: dict[str, pypi.Wheel], installed: dict[str, str]) -> dict[str, pypi.Wheel]:
    return {n: w for n, w in wheels.items() if installed.get(n) != w.version}


def _key(change: dict) -> str:
    """Under this name a change is held."""
    return IMAGE if change["where"] == IMAGE else f"{change['where']} {change['name']}"


class ServerPart:
    def __init__(self, store, installer, index, flaws, *, alpha: Callable[[], bool], auto: Callable[[], bool],
                 taken: Callable[[], list[str]], ota_busy: Callable[[None], bool], ota_waits: Callable[[], bool],
                 satellites_install: Callable[[], bool], next_reminder_at: Callable[[], float | None], notifier,
                 debian_flaws=None, clock: Callable[[], float] = time.time, run=sb.run_docker, solve=pk.run_limited,
                 free: Callable[[], tuple[int, int]] = sb.free, pinned: Callable[[], set[str]] = pinned,
                 looking=nullcontext):
        """`alpha()` a satellite is in alpha; `auto()` the OTA switch; `taken()` the numbers of all sets of all parts;
        `ota_busy(None)` an OTA installation or an image build runs; `ota_waits()` an OTA waits for the server;
        `satellites_install()` a satellite installs now; `flaws` those of Python, `debian_flaws` those of Debian;
        `looking()` is around one search, for its time limit."""
        self.store, self.installer, self.index, self.flaws, self.notifier = store, installer, index, flaws, notifier
        self._alpha, self._auto, self._taken, self._ota_busy, self._ota_waits = alpha, auto, taken, ota_busy, ota_waits
        self._satellites, self._reminder, self._debian_flaws = satellites_install, next_reminder_at, debian_flaws
        self._clock, self._solve, self._free, self._pinned = clock, solve, free, pinned
        self._looking = looking
        self._build = sb.ServerBuild(store.files, run)
        self._building, self._closed = threading.Event(), threading.Event()
        self._starved = False               # the build ended because the memory was nearly gone
        self._s = store.data["devices"].setdefault(ID, {})
        for key, value in _NEW.items():
            self._s.setdefault(key, json.loads(json.dumps(value)))

    def close(self) -> None:
        """The agent stops: a build that runs ends now, and is no try. The next agent cleans up after it. Gives back when
        the state says so, or after CLOSE_S: systemd does not wait for ever, and a try more is no harm."""
        self._closed.set()
        self._build.stop.set()
        end = time.monotonic() + CLOSE_S
        while self._building.is_set() and time.monotonic() < end:
            time.sleep(0.1)

    # ---- the slow cycle

    def look(self, full: bool = False) -> None:
        """Once a day: what is new, and an image with it. `full`: now. Call it in the thread of Lanes.look(), never at
        the same time as it: both choose the number of a set."""
        with self.store.lock:
            s, ready = self._s, self._s["ready"]
            if s["step"] or s["go_back"] or s["agent"] or not full and self._clock() < s["next_look"]:
                return
        if ready and self._why_not(ready) not in ("no_alpha", "auto_off"):
            return                      # stopped: until the owner says so. Else it goes in soon: a newer one would wait again
        if self._ota_busy(None) or self._ota_waits() or self.installer.pending():
            return
        # The first look can come before the first watch(), which would take the set for one of an older release
        self._observe()
        running = self.installer.container()
        if running is None or running["status"] != "running":
            return
        with self.store.lock:
            tries = self._s["tries"]
        self._starved = False
        self._build.stop.clear()
        if self._closed.is_set():       # asked after the clear, which can undo the stop of close()
            return
        self._building.set()
        try:
            os.makedirs(self.store.files, exist_ok=True)
            self._build.tidy(self._kept())
            pypi.trim(self._uv_cache)
            with self._looking():
                self._search(running)
            self._looked(None)
        except sb.Stopped:
            self._build.stop.clear()        # what it made can go away now
            with self.store.lock:
                self._s.update(tries=tries, next_look=0)
                self.store.save()
            if self._starved:               # it can be the build itself that takes it: not again at once, and told
                self._looked(sb.NO_MEMORY)
        except Exception as err:  # noqa: BLE001 - whatever it was, the next try is hours away and not a minute
            self._looked(str(err) if isinstance(err, (pk.AptError, Unreadable)) else type(err).__name__)
        finally:
            shutil.rmtree(self._work, ignore_errors=True)
            if not self._closed.is_set():
                self._build.tidy(self._kept())
            self._building.clear()

    @property
    def _work(self) -> str:
        return os.path.join(self.store.files, "work")

    @property
    def _uv_cache(self) -> str:
        return os.path.join(self.store.files, "uv-cache")

    def _kept(self) -> set[str]:
        with self.store.lock:
            s = self._s
            ready = self.store.record(s["ready"])["tag"] if s["ready"] else None
            step = s["step"] or {}
            return {t for t in (s["tag"], (s["previous"] or {}).get("tag"), ready, step.get("tag")) if t}

    def _looked(self, error: str | None) -> None:
        with self.store.lock:
            s, now = self._s, self._clock()
            s["looks_failed"] = s["looks_failed"] + 1 if error else 0
            s["next_look"] = now + (LOOK_S if error else EVERY_S)
            if error:
                LOG.warning("System OTA server: no look: %s", error)
                s["error"] = {"since": (s["error"] or {}).get("since", now), "text": _OUR_PATH.sub("(file)", error)[:200]}
            else:
                s["error"] = None
            self.store.save()
            keep = {n for n in (s["ready"], s["set"], (s["agent"] or {}).get("number")) if n}
        self.store.clean(keep)

    def _choose(self, where: str, installed: dict[str, str], extras: dict[str, set[str]]) -> pypi.Choice:
        """What `where` can have now, without the versions that failed there."""
        stay = self._pinned()
        while True:
            choice = pypi.choose(installed, stay, self.index, self.flaws, pypi.SERVER, self._clock(),
                                 cache=self._uv_cache, extras=extras,
                                 run=self._solve)
            if choice.absent:
                raise pypi.ResolveError(f"not on PyPI: {', '.join(sorted(choice.absent))}")
            changed = {n: w.version for n, w in _changed(choice.wheels, installed).items()}
            # uv does not read the upper limit of `requires-python`; pip does, and refuses all
            held = {n for n, v in changed.items()
                    if n in installed and self.index.refuses(n, v, pypi.SERVER)}
            with self.store.lock:
                held = (held | {n for n, v in changed.items() if self._holds(f"{where} {n}", v)}) - stay
            if not held:
                return choice
            stay |= held

    def _holds(self, key: str, version: str) -> bool:
        return self.store.data["held"].get(key, {}).get("version") == version

    def _behind(self, installed: dict[str, str], choice: pypi.Choice, extras: dict[str, set[str]]) -> list[dict]:
        """The fixes that a limit of another library keeps out, with the words of the Python part."""
        out = []
        for name, fix in choice.fixes.items():
            left = self.flaws.left(name, installed[name], choice.wheels[name].version) if name in choice.wheels else None
            if left is False:
                continue
            why = "no answer about its flaws"
            if fix and left:
                who = next((by for by, w in choice.wheels.items() for extra in ("", *sorted(extras.get(by, ())))
                            for r in self.index.requires(by, w.version, pypi.SERVER, extra) if pypi.name_of(r.name) == name and not r.specifier.contains(fix, prereleases=True)),
                           "the resolver")
                why = f"fix {fix} blocked by {who}"
            out.append({"name": name, "reason": why})
        return out

    def _search(self, running: dict) -> None:
        disk, memory = self._free()
        if disk < DISK_MIN:
            raise pk.AptError("disk: less than 10 GB free on the VM")
        if memory < sb.MEMORY_MIN:
            raise pk.AptError(sb.NO_MEMORY)
        shutil.rmtree(self._work, ignore_errors=True)
        os.makedirs(self._work)
        tree, image = self.installer.release_tree(os.path.join(self._work, "tree")), f"friday:{running['tag']}"
        with open(os.path.join(tree, "server", "image", "Dockerfile"), encoding="utf-8") as f:
            base_name = _BASE.search(recipe := f.read())
        if not base_name or "ARG SYSTEM_SET" not in recipe:
            raise pk.AptError("release: its image cannot be made again")
        agent_tree = self.installer.release_tree(os.path.join(self._work, "agent"), "server-agent")
        with open(os.path.join(agent_tree, "agents", "server", "requirements.lock"), "rb") as f:
            agent_lock = (self.installer.installed_lock() or f.read()).decode()
        with open(os.path.join(tree, "voice_gateway", "requirements-ota.txt"), encoding="utf-8") as f:
            extras = {"gateway": sb.extras_of(f.read()), "agent": {}}

        self._build.limit()
        base = self._build.base(base_name[1], self._s["base"])
        with self.store.lock:
            self._s["base"] = base
        layers = self._build.layers(image)
        new_base = layers[:len(base["layers"])] != base["layers"]
        debian = self._build.upgrades(image)
        gateway, agent = self._build.libraries(image), sb.pins(agent_lock)
        self.flaws.refresh(gateway.keys() | agent.keys())
        installed = {"gateway": gateway, "agent": agent}
        chosen = {where: self._choose(where, has, extras[where]) for where, has in installed.items()}
        wheels = {where: _changed(chosen[where].wheels, has) for where, has in installed.items()}
        system = hashlib.sha256(json.dumps([base["digest"], sorted(debian.items())]).encode()).hexdigest() \
            if new_base or debian else ""
        blocked = [line for where, has in installed.items() for line in self._behind(has, chosen[where], extras[where])]
        number = next_number(date.fromtimestamp(self._clock()), self._taken())
        with self.store.lock:
            self._trim_holds(chosen, system)
            if system and self._holds(IMAGE, system):       # each build would bring these packages again
                system, wheels["gateway"] = "", {}
            new_image = bool(system or wheels["gateway"])
            if not new_image and not wheels["agent"]:
                return
            # an OTA can change only the agent, and takes the libraries of its set away: then the same set is new again
            key = hashlib.sha256(json.dumps([
                running["sha"], agent_lock, system, *(sorted((n, w.version) for n, w in found.items())
                                                      for found in wheels.values())]).encode()).hexdigest()
            if key == self._s["done"]:
                return
            tries = self._s["tries"] or {}
            tries = {"key": key, "n": tries["n"] + 1 if tries.get("key") == key else 1}
            self._s["tries"] = tries
            self.store.save()                   # before the build: one that stops the VM is counted too
            mark = self._mark()

        changes = [self._library(where, n, w, has) for where, has in installed.items()
                   for n, w in sorted(wheels[where].items())]
        if system:
            changes = self._debian_changes(image, base_name[1] if new_base else "", base, debian) + changes
        tag, failed = f"{running['release']}-s{number}" if new_image else None, ""
        # Only one part is held, so that the others get a set of their own at the next look; the Debian packages last
        blamed = next(w for w in ("gateway", IMAGE, "agent") if any(c["where"] == w for c in changes))
        try:
            if tries["n"] > TRIES:
                raise sb.SetFailed(f"no answer after {TRIES} tries")
            if wheels["agent"]:
                try:
                    self._build.test_agent(self._work, agent_tree, sb.lock_of(chosen["agent"].wheels))
                except sb.SetFailed:
                    blamed = "agent"
                    raise
            if new_image:
                self._build.build(f"friday:{tag}", tree, base=f"{base_name[1]}@{base['digest']}", number=number,
                                  release=running["release"], sha=running["sha"],
                                  lock=sb.lock_of(chosen["gateway"].wheels))
                self._build.test(f"friday:{tag}", image, tree, self.installer.release_tree(
                    os.path.join(self._work, "gateway"), "voice-gateway"), self._pinned())
        except sb.SetFailed as err:
            failed = str(err)
        severe = [c for c in changes if c.pop("severe")]
        record = {"number": number, "closed_at": self._clock(), "severe": bool(severe),
                  "severe_items": sorted({cve for c in severe for cve in c["cves"] or [c["name"]]}),
                  "changes": changes, "index": {}, "depends": {}, "blocked": blocked,
                  "release": running["release"], "tag": tag, "system": system, "agent": bool(wheels["agent"])}
        if wheels["agent"] and not failed:
            folder = self.store.set_dir(number)
            shutil.rmtree(folder, ignore_errors=True)
            os.makedirs(folder)
            for name, text in (("agent.lock", sb.lock_of(chosen["agent"].wheels)), ("agent-before.lock", agent_lock)):
                pk._write(os.path.join(folder, name), text)
        self._close(record, key, mark, failed, blamed)

    def _library(self, where: str, name: str, wheel: pypi.Wheel, installed: dict[str, str]) -> dict:
        old = installed.get(name, "")
        security, severe, cves = self.flaws.classify(pk.Candidate(
            name, old, wheel.version, wheel.sha256, wheel.size, "PyPI", False, "", wheel.url, source=name,
            new_source=wheel.version, old_source=old))
        return {"name": name, "old": old, "new": wheel.version, "security": security, "cves": cves, "where": where,
                "severe": severe}

    def _debian_changes(self, image: str, base_name: str, base: dict, debian: dict) -> list[dict]:
        """Of the base image only that it is another one: its packages can be known only after the build."""
        out = [] if not base_name else [
            {"name": base_name, "old": "", "new": base["digest"].removeprefix("sha256:")[:12], "security": False,
             "cves": [], "where": IMAGE, "severe": False}]
        sources = self._build.packages(image) if debian and self._debian_flaws else {}
        if sources:
            self._debian_flaws.refresh({source for _, source, _ in sources.values()})
        for name, (old, new, origin) in sorted(debian.items()):
            security, severe, cves = "Security" in origin, False, []
            if name in sources and sources[name][2] == old:     # else the new source version is not known here
                security, severe, cves = self._debian_flaws.classify(pk.Candidate(
                    name, old, new, "", 0, origin, security, "", "", source=sources[name][1], new_source=new,
                    old_source=old))
            out.append({"name": name, "old": old, "new": new, "security": security, "cves": cves, "where": IMAGE,
                        "severe": severe})
        return out

    def _mark(self) -> str:
        """What a new set depends on: it can change while the image is built."""
        return repr((self._s["sha"], self._s["tag"], sorted(self.store.data["held"].items()), self._s["go_back"]))

    def _close(self, record: dict, key: str, mark: str, failed: str, blamed: str) -> None:
        number = record["number"]
        with self.store.lock:
            if self._mark() != mark:
                self._s["tries"] = None
                raise pk.AptError("the server changed during the build")
            self.store.write_record(record)
            self._set_proof(number)
            self._s.update(done=key, tries=None)
            if failed:
                self._fail(number, failed, (blamed,))
            else:                       # a press was for the set that this one replaces
                self._s.update(ready=number, strikes=0, waiting_since=None, pressed=False)
            self._event(number, "failed" if failed else "closed", "test" if failed else "", failed)
            self.store.save()

    # ---- held versions and proofs (the caller holds store.lock)

    def _trim_holds(self, chosen: dict[str, pypi.Choice], system: str) -> None:
        """A hold ends when a newer version can take its place. The Debian packages: when the list is another one."""
        held = self.store.data["held"]
        for key, h in list(held.items()):
            where, _, name = key.partition(" ")
            wheel = chosen[where].wheels.get(name) if where != IMAGE else None
            if h["version"] != system if where == IMAGE else \
                    wheel is None or pypi.Version(wheel.version) >= pypi.Version(h["version"]):
                del held[key]

    def _hold(self, number: str, why: str, places: tuple[str, ...]) -> None:
        record = self.store.record(number)
        for c in record["changes"]:
            if c["where"] in places:
                self.store.data["held"][_key(c)] = {
                    "version": record["system"] if c["where"] == IMAGE else c["new"], "since": self._clock(),
                    "reason": why, "set": number}

    def _fail(self, number: str, why: str, places: tuple[str, ...] = (IMAGE, "gateway")) -> None:
        self._set_proof(number, failed=True)
        self._hold(number, why, places)
        if self._s["ready"] == number:
            self._s.update(ready=None, waiting_since=None)

    def _proof(self, number: str | None) -> pr.Proof | None:
        saved = self.store.data["proofs"].get(number)
        return pr.Proof(**saved) if saved else None

    def _paused(self) -> dict[str, str]:
        """{set: the stopped set that pauses it}, as in a lane: a stop also holds what an OTA made again of it."""
        return pr.paused({n: self._proof(n) or pr.Proof() for n in self.store.numbers()},
                         lambda n: {_key(c) for c in self.store.record(n)["changes"]})

    def _set_proof(self, number: str, **changes) -> None:
        proofs = self.store.data["proofs"]
        proofs.setdefault(number, asdict(pr.Proof(severe=self.store.record(number)["severe"]))).update(changes)

    def _event(self, number: str | None, result: str, stage: str = "", error: str = "", trigger: str = "auto") -> None:
        self.store.event(sat_id=ID, set=number, result=result, stage=stage, error=error, trigger=trigger)

    def _tell(self, text: str, urgent: bool = False) -> None:
        self.notifier.queue(text, self.store.data["pushes"], urgent=urgent)

    # ---- the short cycle

    def watch(self) -> None:
        """Every minute, in a thread of its own: a change takes up to 20 minutes, and here is nothing else to hold up."""
        if self._building.is_set():         # the other one goes first, and the machine has no memory for both
            if self._ota_busy(None):
                self._build.stop.set()
            elif self._free()[1] < sb.MEMORY_LOW:
                self._starved = True
                self._build.stop.set()
        try:
            self._settle()
            self._observe()
            self._act()
            self._alarms()
        finally:
            self._send()

    def _settle(self) -> None:
        """The end of a step that this call did not see: the agent was replaced, or the VM stopped."""
        out = self.installer.system_result()
        with self.store.lock:
            step = self._s["step"]
        if step is None:
            if out:
                LOG.warning("System OTA server: a result without a step: %s", out.get("result"))
            return
        if out is None or out.get("number") != step["number"] or out.get("stage") == "interrupted":
            # an interrupted way back from a container that was down ends on the image that was wanted
            if self.installer.pending() or (out := self._facts(step)) is None:
                return
        self._finish(step, out)

    def _facts(self, step: dict) -> dict | None:
        if step["what"] == "agent":
            done = self.installer.agent_lock() == step["lock"]
        else:
            running = self.installer.container()
            if running is None:
                return None
            done = running["tag"] == step["tag"]
        return {"result": "installed"} if done else {"result": "rolled_back", "stage": "interrupted", "error": ""}

    def _observe(self) -> None:
        """What runs now, whoever put it there, and its health."""
        with self.store.lock:
            s, tag = self._s, self._s["tag"]
        running = None if s["step"] or self.installer.pending() else self.installer.container()
        if running is None:
            return
        health, now = self.installer.health(), self._clock()
        with self.store.lock:
            if s["step"] or s["tag"] != tag:        # look() and watch() are two threads: what docker said is old now
                return
            if (running["sha"], running["tag"]) != (s["sha"], s["tag"]):
                if running["sha"] != s["sha"]:      # an OTA: the image has no set, and what is ready is of the old release
                    s.update(ready=None, done=None, tries=None, next_look=0, waiting_since=None, pressed=False)
                s.update({k: running[k] for k in ("sha", "release", "tag")}, previous=None, go_back=None, agent=None,
                         fault_since=None, changed_at=now,      # a release and a set on one day: whose is a fault?
                         set=running["set"] if running["set"] in self.store.numbers() else None)
                if s["ready"] == s["set"]:          # somebody put it there by hand
                    s.update(ready=None, waiting_since=None, pressed=False)
            if now - s["seen_at"] > PROOF_GAP_S:    # nobody looked meanwhile: a fault counts from now
                s["fault_since"] = None
            s.update(seen_at=now, health=health)
            proof = self._proof(s["set"])
            proves = bool(proof) and not proof.failed and not pr.complete(proof)
            if health is not None and proves and not s["agent"]:        # the proof is of all that the set changes
                self.store.data["proofs"][s["set"]] = asdict(pr.tick(proof, health, now))
            if health is False:
                s["fault_since"] = s["fault_since"] or now
                if proves and now - s["fault_since"] >= FAULT_S and self._can_go_back() and s["previous"]["tag"] \
                        and not s["previous"].get("tried"):
                    s.update(go_back={"why": "fault", "strikes": 0}, retry_at=0)    # an hour of rest was for a set
            else:       # it works, or nobody can say (the owner stopped it): nothing goes back because of a guess
                s["fault_since"], s["broken"] = None, s["broken"] and not health
                if (s["go_back"] or {}).get("why") == "fault":
                    s["go_back"] = None
            self.store.save()

    # ---- a safe moment

    def _reminder_soon(self) -> bool:
        due = self._reminder()
        return due is not None and 0 <= due - self._clock() < REMINDER_GUARD_S

    def _why_not(self, number: str) -> str | None:
        """Why this set does not go in now. The installer adds the idle time and the conversations."""
        with self.store.lock:
            record, proof, s = self.store.record(number), self._proof(number), dict(self._s)
            stopped, current = number in self._paused(), self._proof(s["set"])
        if stopped:
            return "stopped"
        if not proof.promoted and not self._alpha():
            return "no_alpha"
        if not s["pressed"] and not self._auto():
            return "auto_off"
        if not s["pressed"] and not record["severe"] and self._clock() - s["changed_at"] < DAY_S:
            return "daily_limit"
        if not record["tag"] and (s["previous"] or {}).get("tag") and current and not current.failed \
                and not pr.complete(current):
            return "proof"              # it would take the place of the image that the way back needs
        if self._ota_waits() or self._ota_busy(None):
            return "ota"
        if self._satellites():
            return "satellite"
        return "reminder" if self._reminder_soon() else None

    def _act(self) -> None:
        with self.store.lock:
            s = self._s
            step, back, agent, ready = s["step"], s["go_back"], s["agent"], s["ready"]
        if step or self._clock() < s["retry_at"] or self.installer.pending():
            return
        if back:
            self._start_back()
        elif self._building.is_set():
            return
        elif agent:
            self._start_agent(agent)
        elif ready:
            why = self._why_not(ready)
            with self.store.lock:
                s["reason"] = why
                s["waiting_since"] = None if why in OWNER else s["waiting_since"] or self._clock()
                self.store.save()
            if not why:
                self._start_switch(ready)

    def _begin(self, step: dict) -> dict:
        with self.store.lock:
            self._s["step"] = step
            try:
                self.store.save()
            except OSError:         # nothing began: no step without its trace on the disk
                self._s["step"] = None
                raise
        return step

    def _start_switch(self, number: str) -> None:
        tag = self.store.record(number)["tag"]
        step = self._begin({"what": "switch", "number": number, "tag": tag or self._s["tag"]})
        self._finish(step, self.installer.switch_image(tag, number, manual=self._s["pressed"]) if tag
                     else {"result": "installed"})

    def _start_back(self) -> None:
        with self.store.lock:
            s, previous = self._s, self._s["previous"]
            number, down = s["set"], s["fault_since"] is not None
        if not down and self._reminder_soon():
            return
        step = self._begin({"what": "back", "number": number, "tag": previous["tag"] or s["tag"]})
        self._finish(step, self.installer.switch_image(previous["tag"], number, manual=True, back=True)
                     if previous["tag"] else {"result": "installed"})

    def _start_agent(self, agent: dict) -> None:
        """This program ends in the middle of it; _settle() of the next one reads what became of it."""
        if self._satellites() or self._ota_busy(None):
            return
        number, texts = agent["number"], {}
        try:
            for name in ("agent.lock", "agent-before.lock"):
                with open(os.path.join(self.store.set_dir(number), name), encoding="utf-8") as f:
                    texts[name] = f.read()
        except OSError:             # the folder of the files is not in the backup
            pass
        hashes = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()}
        lock, wanted = texts.get(agent["file"]), hashes.get(agent["file"])
        has = self.installer.agent_lock()       # "": it left no copy, which says nothing
        if lock is None or has and has not in hashes.values():
            # An OTA can bring only a new agent: the libraries of the set are then older than its own
            with self.store.lock:
                self._s.update(agent=None, done=None, next_look=0)
                if agent["file"] == "agent.lock" and not self.store.record(number)["tag"]:
                    self._leave(number)
                self.store.save()
            return
        step = self._begin({"what": "agent", "number": number, "tag": None, "lock": wanted})
        out = {"result": "installed"} if has == wanted else self.installer.renew_agent(lock, number)
        if out["result"] != "handed_off":
            self._finish(step, out)

    def _leave(self, number: str) -> None:
        """Nothing of this set came: what was there before it is what is there now."""
        if self._s["set"] == number:
            self._s.update(set=(self._s["previous"] or {}).get("set"), previous=None)

    # ---- the end of a step

    def _finish(self, step: dict, out: dict) -> None:
        result, stage, error = out["result"], out.get("stage") or "", out.get("error") or ""
        error = _OUR_PATH.sub("(file)", error or stage)[:200]
        cut = stage == "interrupted" or result == "failed" and stage == "prepare"     # says nothing about the set
        with self.store.lock:
            s = self._s
            s["step"] = None
            if result in ("deferred", "blocked"):
                s["reason"] = stage
                if result == "blocked":
                    self._blocked(step, stage, error, out)
            else:
                s["blocked_told"] = None
                getattr(self, f"_end_{step['what']}")(step, result, stage, error, cut)
            self.store.save()

    def _blocked(self, step: dict, stage: str, error: str, out: dict) -> None:
        s = self._s
        if stage in ("image", "release"):
            if step["what"] == "back":
                s["go_back"], s["previous"] = None, None
                self._tell(nt.format_system_stays(step["number"], "o servidor", error))
            else:                       # an OTA removed it: the next look makes it again
                s.update(ready=None, done=None, next_look=0, waiting_since=None, pressed=False)
            return
        s["retry_at"] = self._clock() + BLOCKED_S
        # as the OTA: once for each reason; that the container is down has its own alarms
        s["reason"] = why = error if stage == "preflight" else stage
        if s["blocked_told"] != why and why != "container not healthy":
            s["blocked_told"] = why
            self._event(step["number"], "refused", stage, error)
            self._tell(nt.format_blocked(f"do sistema {step['number']}", why, list(out.get("missing") or [])))

    def _end_switch(self, step: dict, result: str, stage: str, error: str, cut: bool) -> None:
        s, number, now = self._s, step["number"], self._clock()
        record = self.store.record(number)
        if record["tag"]:
            s["changed_at"] = now
        if result == "installed":
            s.update(previous={"tag": s["tag"] if record["tag"] else None, "set": s["set"]}, tag=step["tag"], set=number,
                     ready=None, pressed=False, reason=None, waiting_since=None, fault_since=None, strikes=0,
                     agent={"number": number, "file": "agent.lock", "strikes": 0} if record["agent"] else None)
            self._event(number, "installed")
        elif cut and s["strikes"] + 1 < STRIKES:
            s["strikes"] += 1
            self._event(number, "refused", stage, error)
        else:
            broken = stage == "rollback"
            s.update(pressed=False, broken=broken)
            self._fail(number, error)
            self._event(number, "failed" if broken else "went_back", stage, error)
            self._tell(nt.format_system_server_broken(number, error) if broken
                       else nt.format_system_server_failed(number, error), urgent=broken)

    def _end_back(self, step: dict, result: str, stage: str, error: str, cut: bool) -> None:
        s, number, previous = self._s, step["number"], self._s["previous"]
        why, record = s["go_back"]["why"], self.store.record(number)
        if cut and s["go_back"]["strikes"] + 1 < STRIKES:
            s["go_back"]["strikes"] += 1
            return
        s.update(go_back=None, changed_at=self._clock())
        if cut:             # the previous image is still there, and nobody tried it: `Go back` stays for the owner
            previous["tried"] = True
            self._event(number, "failed", stage, error, trigger=why)
            self._tell(nt.format_system_stays(number, "o servidor", error))
            return
        helped = result == "installed"
        if not helped and stage in ("health", "switch") and result == "failed":
            # the previous image is there now, and it does not work either: the set is not guilty
            cleared = s["cleared"].get(number, 0) + 1
            s.update(previous=None, tag=step["tag"], set=previous["set"], broken=True, cleared={number: cleared})
            self._set_proof(number, last_ok_at=None)
            if why == "owner":
                self._fail(number, why)
            else:                       # no to and fro for ever: from the second time on the owner says when
                s.update(ready=number, waiting_since=None, done=None)      # one that was ready is made again later
                if cleared >= STRIKES:
                    self._set_proof(number, stopped=True)
            self._event(number, "went_back", stage, error, trigger=why)
            self._tell(nt.format_system_server_fault_stays(number, why == "fault" and cleared >= STRIKES), urgent=True)
        elif not helped:                # the installer kept, or put back, what was there
            broken = stage == "rollback"
            s.update(previous=None, broken=broken)
            self._event(number, "failed", stage, error, trigger=why)
            self._tell(nt.format_system_server_broken(number, error) if broken
                       else nt.format_system_stays(number, "o servidor", error), urgent=broken)
        else:
            applied = record["agent"] and s["agent"] is None        # else its libraries never came
            s.update(previous=None, tag=step["tag"], set=previous["set"], fault_since=None,
                     agent={"number": number, "file": "agent-before.lock", "strikes": 0} if applied else None)
            self._fail(number, why, (IMAGE, "gateway", "agent"))
            self._event(number, "went_back", trigger=why)
            if why == "fault":
                self._tell(nt.format_system_server_failed(number, "ela parou de responder"))

    def _end_agent(self, step: dict, result: str, stage: str, error: str, cut: bool) -> None:
        s, number, agent = self._s, step["number"], self._s["agent"]
        if result == "installed" and self.installer.agent_lock() != step["lock"]:
            result, error = "failed", "the agent does not have the new libraries"
        # they were tested, so `install` can be PyPI that did not answer: again in an hour, and the second time counts
        if (cut or (stage, result) == ("install", "rolled_back")) and agent["strikes"] + 1 < STRIKES:
            agent["strikes"] += 1
            if not cut:
                s["retry_at"] = self._clock() + BLOCKED_S
            return
        s["agent"] = None
        place = "agent" if agent["file"] == "agent.lock" else "agent_back"      # the old libraries are no installation
        if result == "installed":
            self._event(number, "installed", place)
            return
        self._event(number, "failed" if result == "failed" else "went_back", place, error)
        if agent["file"] == "agent.lock":
            self._hold(number, error, ("agent",))
            if not self.store.record(number)["tag"]:        # the libraries of the agent were all that it had
                self._fail(number, error, ())
                self._leave(number)
        broken = stage == "rollback"
        error = f"agente do servidor: {error}"
        self._tell(nt.format_system_server_broken(number, error) if broken
                   else nt.format_system_server_failed(number, error), urgent=broken)

    # ---- what the owner is told

    def _stuck(self) -> tuple[str, float, float] | None:
        """(why, since, after how long the owner is told) of what keeps the updates away without a decision of his."""
        s, held = self._s, self.store.data["held"]
        if s["error"]:
            return s["error"]["text"], s["error"]["since"], NO_SAFE_MOMENT_S
        if s["ready"] and s["waiting_since"]:
            return s["reason"] or "busy", s["waiting_since"], NO_SAFE_MOMENT_S
        if failed := [h["since"] for h in held.values() if h["reason"] != "owner"]:
            return "held", min(failed), HELD_S
        return None

    def _alarms(self) -> None:
        ready = self._s["ready"]
        alone = bool(ready) and self._why_not(ready) == "no_alpha"
        with self.store.lock:
            s, now = self._s, self._clock()
            stuck = self._stuck()
            if stuck is None:
                s["stuck_told"] = None
            elif now - stuck[1] >= stuck[2] and s["stuck_told"] != stuck[1]:
                s["stuck_told"] = stuck[1]
                self._tell(nt.format_system_server_stuck(int((now - stuck[1]) // DAY_S), stuck[0]))
            for key, h in list(self.store.data["held"].items()):
                # told above; what failed may work now. What the owner went back from waits for a newer version
                if now - h["since"] >= HELD_S and h["reason"] != "owner":
                    del self.store.data["held"][key]
                    s["done"] = None
            items = set(self.store.record(ready)["severe_items"]) if alone else set()
            if items - set(s["severe_told"]):
                s["severe_told"] = sorted({*s["severe_told"], *items})
                self._tell(nt.format_system_severe_no_alpha(ready))
            self.store.save()

    def _send(self) -> None:
        with self.store.lock:
            todo = list(self.store.data["pushes"])
        left = list(todo)
        self.notifier.flush(left)
        with self.store.lock:
            self.store.data["pushes"] = left + [p for p in self.store.data["pushes"] if not any(p is o for o in todo)]
            self.store.save()

    # ---- the owner

    def _can_go_back(self) -> bool:
        s = self._s
        return bool(s["set"] and s["previous"] and not s["go_back"] and not s["step"]
                    and (s["previous"]["tag"] or self.store.record(s["set"])["agent"]))

    def _no_promote(self, number: str | None) -> str | None:
        proof = self._proof(number)
        if proof is None or number != self._s["ready"]:
            return "failed" if proof and proof.failed else "unknown_set"
        return "stopped" if number in self._paused() else None

    def action(self, name: str, number: str | None = None) -> dict:
        """The buttons of the page, with the answers of SystemOta.action(), and `install` for the `System` entity."""
        with self.store.lock:
            s, error = self._s, None
            if name == "install":
                if not s["ready"]:
                    error = "nothing_to_install"
                else:
                    s.update(pressed=True, retry_at=0)
                    number = s["ready"]
            elif name == "go_back":
                if s["step"]:
                    error = "installing"
                elif not self._can_go_back() or number not in (None, s["set"]):
                    error = "cannot_go_back"
                else:
                    s.update(go_back={"why": "owner", "strikes": 0}, retry_at=0)
                    number = s["set"]
            elif name == "promote":
                if not (error := self._no_promote(number)):
                    self._set_proof(number, promoted=True)
            elif name in ("stop", "resume"):
                if self._proof(number) is None:
                    error = "unknown_set"
                else:
                    self._set_proof(number, stopped=name == "stop", last_ok_at=None)
            else:
                error = "unknown_action"
            if error:
                return {"ok": False, "error": error}
            self._event(number, "install_requested" if name == "install" else name, trigger="owner")
            self.store.save()
        return {"ok": True}

    # ---- what the owner sees, in the shape of a lane (view.py)

    @property
    def blind(self) -> bool:
        return self._s["looks_failed"] >= 2         # one bad look can be the network

    @property
    def damaged(self) -> bool:
        return self.store.damaged

    def overall(self) -> str:
        """The first of view.STATES that applies."""
        ready = self._s["ready"]
        why = self._why_not(ready) if ready else None
        with self.store.lock:
            s, proof = self._s, self._proof(self._s["set"])
            if s["broken"]:
                return "error"
            if why == "stopped" or self.store.data["held"] and not ready:
                return "held"
            if why == "no_alpha":
                return "no_alpha"
            if ready or s["go_back"] or s["agent"] or s["step"]:
                return "waiting"
            return "in_proof" if proof and not proof.failed and not pr.complete(proof) else "current"

    def target(self) -> dict:
        state, channel = self.overall(), "alpha" if self._alpha() else "stable"
        with self.store.lock:
            s, proof = self._s, self._proof(self._s["set"])
            stop = self._paused().get(s["ready"])
            reason = s["go_back"]["why"] if s["go_back"] else "installing" if s["step"] else \
                s["reason"] if s["ready"] or s["agent"] else None
            return {"sat_id": ID, "name": ID, "room": None, "channel": channel,
                    "set": s["set"], "state": state,
                    "proof": {"done_s": int(proof.healthy_s), "total_s": PROOF_SEVERE_S if proof.severe else PROOF_S}
                    if state == "in_proof" else None,
                    "held": sorted({key.partition(" ")[2] or "Debian" for key in self.store.data["held"]}
                                   | ({stop} if stop else set())),
                    "can_go_back": self._can_go_back(), "health": {True: "ok", False: "not answering", None: ""}[s["health"]],
                    "reason": reason, "last_seen": s["seen_at"], "away": False,
                    "blocked": s["error"]["text"] if s["error"] else None}

    def sets(self) -> list[dict]:
        alpha = self._alpha()
        with self.store.lock:
            s, held, paused, out = self._s, self.store.data["held"], self._paused(), []
            live = {s["ready"], s["set"], *((s[k] or {}).get(w) for k, w in (("agent", "number"), ("step", "number")))}
            for number in reversed(self.store.numbers()[-SETS_SHOWN:]):
                record, proof = self.store.record(number), self._proof(number) or pr.Proof()
                kept = {_key(c): held[_key(c)] for c in record["changes"] if held.get(_key(c), {}).get("set") == number}
                out.append({
                    "number": number, "closed_at": record["closed_at"], "severe": record["severe"],
                    "state": "failed" if proof.failed else "stopped" if number in paused else "stable"
                    if pr.complete(proof) else "replaced" if number not in live
                    else "in_proof" if proof.started_at and number != s["ready"]
                    else "waiting",         # also one that went back and is not guilty: it goes in again
                    "changes": record["changes"], "waiting": [], "blocked": record["blocked"],
                    "stopped_by": paused.get(number),
                    "can_promote": not alpha and not proof.promoted and self._no_promote(number) is None,
                    "held": [{"name": key.partition(" ")[2] or "Debian", "since": h["since"], "reason": h["reason"],
                              "version": "" if key == IMAGE else h["version"]} for key, h in sorted(kept.items())]})
            return json.loads(json.dumps(out))

    def notices(self) -> list[dict]:
        with self.store.lock:
            stuck, now = self._stuck(), self._clock()
            if stuck is None:
                return []
            why, since, after = stuck
            if why == "held":
                why = ", ".join(sorted(key.partition(" ")[2] or "Debian" for key, h in self.store.data["held"].items()
                                       if h["since"] == since))
            kind = "source_error" if self._s["error"] else "held_14_days" if stuck[0] == "held" else "no_safe_moment"
            after = SOURCE_ERROR_AFTER_S if kind == "source_error" else after
            return [{"kind": kind, "sat_id": ID, "detail": why, "since": since}] if now - since >= after else []

    def view(self) -> dict:
        """The page of a lane with one target."""
        history = [{k: e.get(k) for k in ("at", "sat_id", "set", "part", "result", "stage", "error", "trigger")}
                   for e in _once(reversed(self.store.events()))]
        return {"targets": [self.target()], "sets": self.sets(), "history": history, "audit": {},
                "notices": self.notices()}

    def view_damaged(self) -> dict:
        """The page when the state cannot be read: only that there is an error."""
        return {"targets": [{
            "sat_id": ID, "name": ID, "room": None, "channel": "stable", "set": None, "state": "error", "proof": None,
            "held": [], "can_go_back": False, "health": "", "reason": None, "last_seen": self._s["seen_at"],
            "away": False, "blocked": None}], "sets": [], "history": [], "audit": {}, "notices": []}

    def entity(self) -> dict:
        """The `System` update entity, with the keys of the one of a satellite."""
        ready = self._s["ready"]
        why = self._why_not(ready) if ready else None
        with self.store.lock:
            s = self._s
            current = s["set"] or "base"
            offered = bool(ready) and why not in ("no_alpha", "stopped")
            changes = self.store.record(ready)["changes"] if offered else []
            return {"installed": current, "latest": ready if offered else current,
                    "in_progress": bool(s["step"]), "title": "System", "release_url": None, "summary": None,
                    "notes": [{k: c[k] for k in ("name", "old", "new", "security", "where")} for c in changes]}
