"""The Python libraries of the satellites, chosen on the VM (spec 2026-12-23 §8.2): the box of the part `python`.

pypi.choose() says which versions exist for a machine; here is what they do to the libraries of one satellite. A closed
set is a folder with `index.json` and the wheels by their sha256. Everything in a list from a satellite is not trusted.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import zlib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import Callable
from urllib.parse import unquote, urlsplit

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from friday_agent_core.system_ota import FIELD_MAX, FILE_URL_PREFIX, parse_offer

from . import packages as pk
from . import pypi

LIBRARIES_MAX = 500                  # a satellite has about 45
UV_CACHE_MAX = 1024 ** 3             # uv never removes by itself
_PYTHON = re.compile(r"3\.\d{1,2}")


@dataclass
class Snapshot:
    python: str
    packages: dict[str, str]


def _is_pre(version: str) -> bool:
    return Version(version).is_prerelease


def _fits(req: Requirement, version: str | None) -> bool:
    return version is not None and req.specifier.contains(version, prereleases=True)


def _can_be_sent(c: pk.Candidate) -> bool:
    """The satellite refuses the whole offer for one name, version or file name that it cannot read."""
    try:
        parse_offer({"action": "none", "part": "python", "set": None, "kind": None, "remove": [], "reboot": False,
                     "manual": False, "not_before": 0, "reason": "", "latest": None,
                     "install": [{"name": c.name, "version": c.new, "sha256": c.sha256, "size": c.size,
                                  "url": FILE_URL_PREFIX + c.sha256, "filename": c.filename}],
                     "notes": [{"name": c.name, "old": c.old, "new": c.new, "security": False}]})
    except ValueError:
        return False
    return True


class PythonBox:
    part = "python"
    suffix = ".whl"
    tool = None          # the way back is the old folder: nothing to install first

    def __init__(self, folder: str, index, flaws, pinned: Callable[[], set[str]], checker=None, *,
                 run=pk.run_limited, clock: Callable[[], float] = time.time, limit: pypi.Limit | None = None):
        """`pinned()`: the libraries of the inventory that only a release of ours changes. `checker(record, set_dir,
        snaps)` tests a closed set and gives {name: reason} of what must stay out."""
        self.root, self.index, self.flaws, self.pinned = folder, index, flaws, pinned
        self._checker, self._run, self._clock, self._limit = checker, run, clock, limit
        self._blocked: dict[str, dict[str, str]] = {}   # list of libraries -> {name: reason}, of the last full look
        self._looking: set[str] = set()                 # the lists of the look that runs now
        self._told: set[str] = set()                    # those of them that have their answer

    # ---- what a satellite sends

    def snapshot(self, raw: bytes) -> Snapshot:
        """The gzip JSON list of a satellite. Raises ValueError."""
        if len(raw) > pk.PACKED_MAX:
            raise ValueError("list: packed size over the limit")
        opener = zlib.decompressobj(wbits=31)
        try:
            data = opener.decompress(raw, pk.OPEN_MAX + 1)
            if len(data) > pk.OPEN_MAX or not opener.eof:
                raise ValueError("list: cut short or too large")
            doc = json.loads(data)
            if len(doc["packages"]) > LIBRARIES_MAX or any(
                    len(text) > FIELD_MAX for pair in doc["packages"].items() for text in pair):
                raise ValueError("list: over the limits")
            if doc["schema"] != 1 or doc["platform"] != "aarch64" or not _PYTHON.fullmatch(doc["python"]):
                raise ValueError("list: unknown schema, platform or Python")
            found = {pypi.name_of(name): str(Version(version)) for name, version in doc["packages"].items()}
        except (zlib.error, RecursionError, KeyError, TypeError, AttributeError) as err:
            raise ValueError(f"list: {type(err).__name__}") from None
        return Snapshot(doc["python"], found)

    def installed(self, snap: Snapshot) -> dict[str, str]:
        return dict(snap.packages)

    def sources_of(self, snap: Snapshot) -> set[str]:
        return set(snap.packages)

    def audit(self, snap: Snapshot, board: str | None) -> None:
        return None

    def newer(self, a: str, b: str) -> bool:
        try:
            return Version(a) > Version(b)
        except InvalidVersion:
            return False

    def depends(self, c: pk.Candidate) -> list[str]:
        return json.loads(c.stanza)["depends"]

    # ---- choosing

    @contextmanager
    def looking(self):
        """Around one look: its time limit, a uv cache that does not grow for ever, and blocked() without the lists
        that no satellite has any more."""
        self._looking, self._told = set(), set()
        cache = os.path.join(self.root, "uv-cache")
        size = sum(os.lstat(os.path.join(at, name)).st_size for at, _, names in os.walk(cache) for name in names)
        if size > UV_CACHE_MAX:
            shutil.rmtree(cache, ignore_errors=True)
        with self._limit.look() if self._limit else nullcontext():
            yield
        self._blocked = {k: v for k, v in self._blocked.items() if k in self._looking}

    def refresh(self, snap: Snapshot) -> list[str]:
        """A look starts. The index keeps its own age; the lines say what could not be read."""
        if self._told:       # the look before this one has ended
            self._looking, self._told = set(), set()
        self._looking.add(repr(snap))
        unread = self.flaws.unread(snap.packages)
        return [f"PyPI flaws: no answer about {', '.join(unread)}"] if unread else []

    def blocked(self) -> list[dict]:
        """What does not get its newest version (or its fix) on some satellite, and why, from the last full look."""
        found = {name: why for reasons in list(self._blocked.values()) for name, why in reasons.items()}
        return [{"name": name, "reason": why} for name, why in sorted(found.items())]

    def _target(self, snap: Snapshot) -> pypi.Target:
        return pypi.Target(snap.python, pypi.SATELLITE.platform)

    def candidates(self, snap: Snapshot, held: set[str], required: list[str] = ()) -> list[pk.Candidate]:
        """What this satellite can have now. `required` names Debian packages and says nothing here. Raises
        pk.AptError when there is no answer."""
        installed, target, now = snap.packages, self._target(snap), self._clock()
        stay = {canonicalize_name(n) for n in (*held, *self.pinned())}
        choice = pypi.choose(installed, stay, self.index, self.flaws, target, now,
                             cache=os.path.join(self.root, "uv-cache"), run=self._run)
        found, unsent = {}, set()
        for name, wheel in choice.wheels.items():
            if name in stay or name in installed and not self.newer(wheel.version, installed[name]):
                continue
            c = pk.Candidate(name, installed.get(name, ""), wheel.version, wheel.sha256, wheel.size, "PyPI", False, "",
                             wheel.url, source=name, new_source=wheel.version, old_source=installed.get(name, ""),
                             filename=unquote(urlsplit(wheel.url).path.rsplit("/", 1)[-1]))
            if _can_be_sent(c):
                found[name] = c
            else:
                unsent.add(name)
        changes, _ = self._fit(installed, {n: [c.new] for n, c in found.items()}, target)
        after = {**installed, **changes}
        needs = self._needs(after, target)
        for name in changes:
            found[name].stanza = json.dumps({
                "depends": sorted({canonicalize_name(r.name) for who, _, r in needs if who == name}),
                "uploaded": choice.wheels[name].uploaded})
        self._tell(snap, {**self._behind(installed, after, needs, stay, choice, target, now),
                          **{n: "its file cannot be sent" for n in unsent if n in installed}})
        return [found[n] for n in sorted(changes)]

    def _tell(self, snap: Snapshot, reasons: dict[str, str]) -> None:
        """A look asks again with more names held, for one try: only its first answer about a list is the full one."""
        key = repr(snap)
        if key in self._looking - self._told:
            self._told.add(key)
            self._blocked = {**{k: v for k, v in self._blocked.items() if k in self._looking}, key: reasons}

    def _behind(self, installed: dict, after: dict, needs: list, stay: set[str], choice: pypi.Choice,
                target: pypi.Target, now: float) -> dict[str, str]:
        """Why a library does not have the newest version that waited its week, or the fix of its flaws."""
        def blocked(name: str, version: str) -> str:
            who = sorted(by for _, by, r in needs if canonicalize_name(r.name) == name and not _fits(r, version))
            return f"blocked by {who[0] if who else 'the resolver'}"

        out = dict.fromkeys(choice.absent - stay, "not on PyPI")
        for name in installed.keys() - stay - out.keys():
            newest = self.index.newest(name, now, target, _is_pre(installed[name]))
            if newest and self.newer(newest, after[name]) and after[name] != choice.fixes.get(name):
                out[name] = blocked(name, newest)
        for name, fix in choice.fixes.items():
            left = self.flaws.left(name, installed[name], after[name])
            if left is not False:
                known = fix and left
                out[name] = f"fix {fix} {blocked(name, fix)}" if known else "no answer about its flaws"
        return out

    # ---- what holds together

    def _needs(self, env: dict[str, str], target: pypi.Target, spare: dict[str, str] | None = None,
               known: set[tuple[str, str]] = frozenset()) -> list[tuple[str, str, Requirement]]:
        """(who, name, requirement) of the libraries of `env`: `who` is `name`, or what asked for the extra of `name`
        that has this requirement. What is needed and only in `spare` joins `env`. `known`: not to look at."""
        out, seen = [], set()
        todo = [(name, name, "") for name in sorted(env, reverse=True)]
        while todo:
            step = who, name, extra = todo.pop()
            if step in seen or name not in env:
                continue
            seen.add(step)
            for req in self.index.requires(name, env[name], target, extra):
                if (name, str(req)) in known:
                    continue
                other = canonicalize_name(req.name)
                if other not in env and other in (spare or {}):
                    env[other] = spare[other]
                out.append((who, name, req))
                todo.append((other, other, ""))
                todo += [(by, other, e) for e in sorted(req.extras) for by in dict.fromkeys((who, name))]
        return out

    def _fit(self, installed: dict[str, str], offered: dict[str, list[str]],
             target: pypi.Target) -> tuple[dict[str, str], str | None]:
        """The changes (name -> version) that hold together on this satellite, with the highest versions of `offered`
        (name -> versions, best first), and the first conflict. A new library comes only when something needs it. What
        is broken today says nothing about a change."""
        known = {(name, str(req)) for _, name, req in self._needs(dict(installed), target)
                 if not _fits(req, installed.get(canonicalize_name(req.name)))}
        left, conflict = {n: list(versions) for n, versions in offered.items()}, None
        while True:
            env = {n: left[n][0] if left.get(n) else version for n, version in installed.items()}
            needs = self._needs(env, target, {n: v[0] for n, v in left.items() if v and n not in installed}, known)
            changes = {n: v for n, v in env.items() if installed.get(n) != v}
            broken = []
            for who, name, req in needs:
                other = canonicalize_name(req.name)
                if not _fits(req, env.get(other)) and changes.keys() & {who, name, other}:
                    lower = [*left.get(other, [])[1:], installed.get(other)] if other in changes else []
                    broken.append((any(_fits(req, v) for v in lower), who, name, other, req))
            if not broken:
                return changes, conflict
            # first what no version can satisfy: that one goes for sure, and may end the other conflicts
            can_lower, who, name, other, req = min(broken, key=lambda b: b[0])
            conflict = conflict or f"{name} needs {req.name}{req.specifier}"
            left[other if can_lower else next(n for n in (name, who, other) if n in changes)].pop(0)

    # ---- closed sets

    def freeze(self, candidates: list[pk.Candidate], pool_dir: str, set_dir: str, fetch) -> list[tuple[str, str]]:
        """Every file in the pool by its sha256, then the index; the checks of pk.freeze. Leaves nothing out: what
        another library keeps back is not a candidate, and blocked() tells it."""
        os.makedirs(pool_dir, exist_ok=True)
        os.makedirs(os.path.join(set_dir, "pool"), exist_ok=True)
        files = {c.sha256: c for c in candidates}
        missing = sum(c.size for sha256, c in files.items()
                      if not os.path.isfile(os.path.join(pool_dir, sha256 + self.suffix)))
        if shutil.disk_usage(pool_dir).free - missing < pk.FREE_MIN:
            raise pk.PoolError("less than 3 GB would stay free on the disk of the VM")
        entries = []
        for sha256, c in files.items():
            filename = sha256 + self.suffix
            pooled, link = os.path.join(pool_dir, filename), os.path.join(set_dir, "pool", filename)
            self._pool(c, pooled, fetch)
            if not os.path.exists(link):
                try:
                    os.link(pooled, link)
                except OSError:   # the set is on another file system
                    os.symlink(os.path.abspath(pooled), link)
            entries.append({"name": c.name, "version": c.new, "url": c.url, "sha256": sha256, "size": c.size,
                            "filename": c.filename, **json.loads(c.stanza)})
        pk._write(os.path.join(set_dir, "index.json"), json.dumps({"schema": 1, "packages": entries}))
        return []

    @staticmethod
    def _pool(c: pk.Candidate, pooled: str, fetch) -> None:
        if not pk._SHA256.fullmatch(c.sha256):
            raise pk.PoolError(f"{c.name}: bad sha256")
        if os.path.isfile(pooled) and pk._sha256_of(pooled) == c.sha256:
            return
        tmp = pk._temp(os.path.dirname(pooled))
        try:
            fetch(c.url, tmp, c.size)
            if os.path.getsize(tmp) != c.size or pk._sha256_of(tmp) != c.sha256:
                raise pk.PoolError(f"{c.name} {c.new}: the file is not the one of the index")
            os.replace(tmp, pooled)
        except OSError as exc:
            raise pk.PoolError(f"{c.name} {c.new}: {type(exc).__name__}") from exc
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def plan(self, snap: Snapshot, set_dir: str, held: set[str], required: list[str]) -> pk.Plan:
        """What a closed set changes on this satellite: newer versions of what it has, and what those need. A set can
        hold several versions of a library, and files for more than one Python.

        A satellite waits for this answer: only what the looks kept is read, and a page that is not there is no plan."""
        with self._limit.kept() if self._limit else nullcontext():
            return self._plan(snap, set_dir, held)

    def _plan(self, snap: Snapshot, set_dir: str, held: set[str]) -> pk.Plan:
        installed, target = snap.packages, self._target(snap)
        stay = {canonicalize_name(n) for n in (*held, *self.pinned())}
        with open(os.path.join(set_dir, "index.json"), encoding="utf-8") as f:
            packages = json.load(f)["packages"]
        entries: dict[str, dict[str, dict]] = {}      # name -> version -> the file that this machine prefers
        for place, e in sorted(((pypi.place(e["filename"], target), e) for e in packages
                                if pypi.place(e["filename"], target) is not None), key=lambda found: found[0]):
            if e["name"] not in stay and self._may_have(installed.get(e["name"]), e, target):
                entries.setdefault(e["name"], {}).setdefault(e["version"], e)
        offered = {name: sorted(versions, key=Version, reverse=True) for name, versions in entries.items()}
        changes, conflict = self._fit(installed, offered, target)
        if conflict and not changes:
            return pk.Plan(blocked=f"unsolvable:{conflict}")
        return pk.Plan(install=[
            pk.Candidate(n, installed.get(n, ""), v, e["sha256"], e["size"], "PyPI", False,
                         json.dumps({"depends": e["depends"], "uploaded": e["uploaded"]}), e["url"], source=n,
                         new_source=v, old_source=installed.get(n, ""), filename=e["filename"])
            for n, v in sorted(changes.items()) for e in [entries[n][v]]])

    def _may_have(self, has: str | None, entry: dict, target: pypi.Target) -> bool:
        """The rules of candidates() for a file that another satellite may have brought into the set."""
        name, version = entry["name"], entry["version"]
        if has is not None and not (self.newer(version, has) and pypi.movable(name, has, set())
                                    and (_is_pre(has) or not _is_pre(version))):
            return False
        if entry["uploaded"] <= self._clock() - pypi.WAIT_S:
            return True
        # it did not wait because it ends a flaw there: here too?
        if has is None:
            return False
        fixes = self.flaws.fixes({name: has}, lambda n: [
            str(v) for v, (_, yanked) in self.index.releases(n, target).items() if not yanked])
        if not self.flaws.known(name, has) or name in fixes and fixes[name] is None:
            raise pypi.ResolveError(f"{name}: its flaws are not known")    # not the same as "nothing to install"
        return version == fixes.get(name)

    def bootstrap(self, snap: Snapshot, set_dir: str) -> pk.Plan:
        return pk.Plan()

    def check(self, record: dict, set_dir: str, snaps: dict) -> dict[str, str]:
        return self._checker(record, set_dir, snaps) if self._checker else {}
