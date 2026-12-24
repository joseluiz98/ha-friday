"""The Python libraries of the satellites, chosen on the VM (spec 2026-12-23 §8.2): the box of the part `python`.

The installed versions are the floor. A closed set is a folder with `index.json` and the wheels by their sha256.
Everything in a list from a satellite is not trusted.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import unquote, urlsplit

from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from . import packages as pk
from . import pypi

LOG = logging.getLogger("friday_server_agent.system_ota")

_PYTHON = re.compile(r"3\.\d{1,2}")


@dataclass
class Snapshot:
    python: str
    packages: dict[str, str]
    # a look groups satellites by these two to refresh once; the index is the same for all
    sources: dict = field(default_factory=dict)
    keyrings: dict = field(default_factory=dict)


def _is_pre(version: str) -> bool:
    return Version(version).is_prerelease


class PythonBox:
    part = "python"
    suffix = ".whl"
    tool = None          # the way back is the old folder: nothing to install first

    def __init__(self, folder: str, index, flaws, pinned: Callable[[], set[str]], checker=None, *,
                 run=pk.run_limited, clock: Callable[[], float] = time.time):
        """`pinned()`: the libraries of the inventory that only a release of ours changes. `checker(record, set_dir,
        snaps)` tests a closed set and gives {name: reason} of what must stay out."""
        self.root, self.index, self.flaws, self.pinned = folder, index, flaws, pinned
        self._checker, self._run, self._clock = checker, run, clock
        self._blocked: dict[tuple, dict[str, str]] = {}   # per list of libraries, from its last candidates()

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
        return json.loads(c.stanza)

    # ---- choosing

    def refresh(self, snap: Snapshot) -> list[str]:
        """A new look: the index keeps its own age, only what the last look found blocked goes."""
        self._blocked.clear()
        return []

    def _target(self, snap: Snapshot) -> pypi.Target:
        return pypi.Target(snap.python, pypi.SATELLITE.platform)

    def candidates(self, snap: Snapshot, held: set[str], required: list[str] = ()) -> list[pk.Candidate]:
        """What this satellite can have now. `required` names Debian packages and says nothing here. Raises
        pk.AptError when there is no answer."""
        installed, target, now = snap.packages, self._target(snap), self._clock()
        held = {canonicalize_name(n) for n in held}
        stay = (held | {canonicalize_name(n) for n in self.pinned()}) & installed.keys()
        fixes = self.flaws.fixes(installed)
        urgent, cutoffs, fixed = set(), {}, set(stay)
        for name, version in installed.items():
            newest = self.index.newest(name, now, _is_pre(version))
            fix = fixes.get(name)
            if fix and name not in stay and not (newest and not self.newer(fix, newest)):
                urgent.add(name)
                continue
            uploaded = self.index.uploaded(name, version)
            if uploaded and uploaded > now - pypi.WAIT_S:      # a release of ours brought it
                cutoffs[name] = uploaded + 1
            # uv takes a yanked version only when asked for it exactly
            if self.index.yanked(name, version) and not (newest and self.newer(newest, version)):
                fixed.add(name)
        while True:
            got = pypi.resolve(installed, fixed, target, now, urgent=urgent - fixed, cutoffs=cutoffs, run=self._run)
            requires = {n: self.index.requires(n, w.version, target) for n, w in got.items()}
            unwanted = held & (got.keys() - installed.keys())
            if not unwanted:
                break
            needing = {n for n, reqs in requires.items()
                       if n in installed and unwanted & {canonicalize_name(r.name) for r in reqs}} - fixed
            if not needing:
                raise pypi.ResolveError(f"held and still required: {min(unwanted)}")
            fixed |= needing
        self._blocked[tuple(sorted(installed.items()))] = self._who_blocks(installed, got, requires, stay, now)
        changed = [n for n, w in got.items() if n in installed and self.newer(w.version, installed[n])]
        if changed:
            changed += [n for n in got if n not in installed]
        out = []
        for name in sorted(changed):
            wheel, old = got[name], installed.get(name, "")
            filename = unquote(urlsplit(wheel.url).path.rsplit("/", 1)[-1])
            if not filename.endswith(".whl"):       # a satellite builds nothing
                LOG.warning("System OTA: %s %s has no wheel, left out", name, wheel.version)
                continue
            depends = sorted({canonicalize_name(r.name) for r in requires[name]})
            out.append(pk.Candidate(name, old, wheel.version, wheel.sha256, wheel.size, "PyPI", False,
                                    json.dumps(depends), wheel.url, source=name, new_source=wheel.version,
                                    old_source=old, filename=filename))
        return out

    def _who_blocks(self, installed: dict, got: dict, requires: dict, stay: set[str],
                    now: float) -> dict[str, str]:
        out = {}
        for name, wheel in got.items():
            newest = None if name in stay else self.index.newest(name, now, _is_pre(installed.get(name, "0")))
            if not newest or not self.newer(newest, wheel.version):
                continue
            who = sorted(other for other, reqs in requires.items() for r in reqs
                         if canonicalize_name(r.name) == name and not r.specifier.contains(newest))
            out[name] = f"blocked by {who[0] if who else 'the resolver'}"
        return out

    # ---- closed sets

    def freeze(self, candidates: list[pk.Candidate], pool_dir: str, set_dir: str, fetch) -> list[tuple[str, str]]:
        """Every file in the pool by its sha256, then the index; the checks of pk.freeze. Returns (name, reason) of
        what another library keeps back. A name that the set changes is not there: the rules leave those out."""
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
                            "filename": c.filename, "depends": self.depends(c)})
        pk._write(os.path.join(set_dir, "index.json"), json.dumps({"schema": 1, "packages": entries}))
        changed = {c.name for c in candidates}
        blocked = {n: why for found in self._blocked.values() for n, why in found.items() if n not in changed}
        return sorted(blocked.items())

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
        """What a closed set changes on this satellite: newer versions of what it has, and what those need."""
        installed, target = snap.packages, self._target(snap)
        stay = {canonicalize_name(n) for n in (*held, *self.pinned())}
        with open(os.path.join(set_dir, "index.json"), encoding="utf-8") as f:
            best: dict[str, dict] = {}
            for entry in json.load(f)["packages"]:
                if entry["name"] not in best or self.newer(entry["version"], best[entry["name"]]["version"]):
                    best[entry["name"]] = entry
        chosen = {n: e for n, e in best.items()
                  if n in installed and n not in stay and self.newer(e["version"], installed[n])
                  # another satellite of the set can have a pre-release; this one moves to one only from one
                  and (_is_pre(installed[n]) or not _is_pre(e["version"]))}
        todo = list(chosen.values())
        while todo:
            for name in todo.pop()["depends"]:
                if name in best and name not in installed and name not in chosen and name not in stay:
                    chosen[name] = best[name]
                    todo.append(best[name])
        broken = self._broken(installed, {n: e["version"] for n, e in chosen.items()}, target)
        if broken:
            return pk.Plan(blocked=f"unsolvable:{broken}")
        return pk.Plan(install=[
            pk.Candidate(n, installed.get(n, ""), e["version"], e["sha256"], e["size"], "PyPI", False,
                         json.dumps(e["depends"]), e["url"], source=n, new_source=e["version"],
                         old_source=installed.get(n, ""), filename=e["filename"])
            for n, e in sorted(chosen.items())])

    def _broken(self, installed: dict, changes: dict, target: pypi.Target) -> str | None:
        """The first requirement that the changes would break. What was already broken before is not counted."""
        after = {**installed, **changes}
        for name, version in sorted(after.items()):
            for req in self.index.requires(name, version, target):
                other = canonicalize_name(req.name)
                if ((name in changes or other in changes)
                        and not (other in after and req.specifier.contains(after[other], prereleases=True))):
                    return f"{name} needs {req.name}{req.specifier}"
        return None

    def bootstrap(self, snap: Snapshot, set_dir: str) -> pk.Plan:
        return pk.Plan()

    def check(self, record: dict, set_dir: str, snaps: dict) -> dict[str, str]:
        return self._checker(record, set_dir, snaps) if self._checker else {}
