"""Python libraries of the System OTA: `uv` chooses the versions on the VM, PyPI says what exists and what each one
requires, and OSV how severe a flaw is (spec 2026-12-23 §5.1, §8.2).

The names of the libraries go to PyPI, as with any installation; nothing that identifies the house does.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import shutil
import sys
import tempfile
import threading
import time
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.parse import quote, unquote, urlsplit

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from friday_agent_core import third_party

from . import flaws as fl
from . import packages as pk

LOG = logging.getLogger("friday_server_agent.system_ota")

EXCEPTIONS = third_party.HERE / "python_exceptions.json"
PROJECT_URL = "https://pypi.org/pypi/{name}/json"
VERSION_URL = "https://pypi.org/pypi/{name}/{version}/json"
FILES = "https://files.pythonhosted.org/"
WAIT_S = 7 * 24 * 3600      # harmful packages on PyPI are usually found in days
INDEX_TTL_S = 3600          # one look asks many times
UV_TIMEOUT_S = 600
LOOK_MAX_S = 20 * 60         # all the sources and uv of one look
UV_CACHE_MAX = 1024 ** 3    # uv never removes by itself

_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class Target(NamedTuple):
    python: str
    platform: str


SATELLITE = Target("3.13", "aarch64-manylinux_2_40")
SERVER = Target("3.13", "x86_64-manylinux_2_40")


@dataclass
class Wheel:
    name: str
    version: str
    url: str
    sha256: str
    size: int
    uploaded: float


class ResolveError(pk.AptError):
    """No answer about the libraries. The rules treat it as they treat apt: never as "nothing to install"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Unsolvable(ResolveError):
    """uv answered: these versions do not hold together."""


class NotAsked(OSError):
    """Only what is kept may serve here."""


class Limit:
    """A slow or silent source must not hold the look thread. Inside look(), a host that did not answer is not asked
    again (what is kept serves), and everything ends at one deadline. Inside kept(), nothing is asked at all. Other
    threads are not limited."""

    def __init__(self, fetch: Callable[[str], bytes], download: Callable, run=pk.run_limited,
                 clock: Callable[[], float] = time.monotonic):
        self._fetch, self._download, self._run, self._clock = fetch, download, run, clock
        self._here = threading.local()

    @contextmanager
    def look(self):
        self._here.end, self._here.silent = self._clock() + LOOK_MAX_S, set()
        try:
            yield
        finally:
            del self._here.end

    @contextmanager
    def kept(self):
        self._here.kept = True
        try:
            yield
        finally:
            del self._here.kept

    def _left(self) -> float | None:
        """Seconds until the deadline, or None outside a look. Raises OSError after it."""
        end = getattr(self._here, "end", None)
        if end is None:
            return None
        if end <= self._clock():
            raise OSError("the look took too long")
        return end - self._clock()

    def fetch(self, url: str) -> bytes:
        if getattr(self._here, "kept", False):
            raise NotAsked("not kept")
        limited, host = self._left() is not None, urlsplit(url).hostname
        if limited and host in self._here.silent:
            raise OSError("no answer before in this look")
        try:
            return self._fetch(url)
        except OSError as err:
            # with another status the host did answer: it is this page that fails
            if limited and getattr(err, "code", None) in (None, 429, 503):
                self._here.silent.add(host)
            raise

    def download(self, url: str, path: str, max_bytes: int):
        self._left()
        return self._download(url, path, max_bytes)

    def run(self, cmd: list[str], timeout: float):
        left = self._left()
        return self._run(cmd, timeout if left is None else max(1.0, min(timeout, left)))


def trim(cache: str) -> None:
    """A cache of uv that does not grow for ever."""
    size = sum(os.lstat(os.path.join(at, name)).st_size for at, _, names in os.walk(cache) for name in names)
    if size > UV_CACHE_MAX:
        shutil.rmtree(cache, ignore_errors=True)


def exceptions(path: str | Path = EXCEPTIONS) -> dict:
    """The declared exceptions of the resolver; CI refuses one without a reason."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != 1:
        raise ValueError("python_exceptions.json: unknown schema")
    return doc


def name_of(name: str) -> str:
    """The one spelling of a library name. Raises ValueError: it becomes part of an address and of a file name."""
    found = canonicalize_name(name)
    if not _NAME.fullmatch(found):
        raise ValueError("bad library name")
    return found


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@lru_cache
def _rank(target: Target) -> dict:
    """tag -> place in the order of preference of the target machine."""
    arch, glibc = target.platform.split("-manylinux_2_")[0], int(target.platform.rsplit("_", 1)[1])
    aliases = {17: "manylinux2014", 12: "manylinux2010", 5: "manylinux1"}
    platforms = []
    for minor in range(glibc, 4 if arch == "x86_64" else 16, -1):
        platforms.append(f"manylinux_2_{minor}_{arch}")
        if minor in aliases:
            platforms.append(f"{aliases[minor]}_{arch}")
    platforms.append(f"linux_{arch}")
    python = tuple(int(p) for p in target.python.split("."))
    interpreter = "cp" + target.python.replace(".", "")
    tags = [*cpython_tags(python, abis=[interpreter], platforms=platforms),
            *compatible_tags(python, interpreter=interpreter, platforms=platforms)]
    return {tag: place for place, tag in enumerate(tags)}


def place(filename: str, target: Target) -> int | None:
    """How much the machine prefers this wheel (0 is the best), or None when it cannot use it."""
    try:
        return min((_rank(target)[tag] for tag in parse_wheel_filename(filename)[3] if tag in _rank(target)),
                   default=None)
    except ValueError:       # not the name of a wheel
        return None


def _built(target: Target) -> set[str]:
    """The libraries without a wheel. uv runs their setup, so only for the server, and never in a new version."""
    return {item["name"] for item in exceptions()["source_only"]} if target.platform == SERVER.platform else set()


def _wheel(package: dict, target: Target, built: set[str], until: float) -> Wheel:
    """The file for this machine, from PyPI only and not newer than `until`: uv had the same limit, and this does not
    trust it."""
    name, version = name_of(package["name"]), package["version"]
    source = name in built
    fitting = []
    for entry in [package["sdist"]] if source else package.get("wheels", []):
        filename = unquote(urlsplit(entry["url"]).path.rsplit("/", 1)[-1])
        rank = 0 if source else place(filename, target)
        uploaded = entry.get("upload-time")
        if rank is None or not uploaded or uploaded.timestamp() > until:
            continue
        said = (parse_sdist_filename if source else parse_wheel_filename)(filename)
        if not entry["url"].startswith(FILES) or said[0] != name or said[1] != Version(version):
            raise ResolveError(f"{name} {version}: the index gives a file that is not of PyPI or not of this version")
        fitting.append((rank, entry["url"], entry["hashes"]["sha256"], entry["size"], uploaded.timestamp()))
    if not fitting:
        raise ResolveError(f"{name} {version}: no file for this machine")
    return Wheel(name, version, *min(fitting)[1:])


def resolve(floor: dict[str, str], fixed: set[str], target: Target, now: float, *, cache: str,
            cutoffs: dict[str, float] | None = None, without: set[str] = frozenset(),
            extras: dict[str, set[str]] | None = None, run=pk.run_limited) -> dict[str, Wheel]:
    """The newest versions at least a week old that hold together, never below `floor` and exactly `floor` for the
    names in `fixed`, with what they require. `cutoffs` gives a name a later last upload time of its own. Such a name is
    always exact: a range would also let in every other version that came out before that time. `without`: installed,
    and not to be had from PyPI; nothing asks for it. `extras`: those that our own requirements ask for, because they
    have limits of their own and an installed list does not say them. `cache`: where uv keeps what it read (else in the home of root).
    Raises Unsolvable, or ResolveError when there is no answer."""
    rules, cutoffs = exceptions(), cutoffs or {}
    built = _built(target) & floor.keys()
    exact = fixed | cutoffs.keys() | built
    with tempfile.TemporaryDirectory() as tmp:
        wanted, overrides, out = f"{tmp}/in.txt", f"{tmp}/overrides.txt", f"{tmp}/pylock.set.toml"
        with open(wanted, "w", encoding="utf-8") as f:
            asked = {n: f"[{','.join(sorted(more))}]" for n, more in (extras or {}).items()}
            f.write("".join(f"{n}{asked.get(n, '')}{'==' if n in exact else '>='}{v}\n" for n, v in floor.items()))
        with open(overrides, "w", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in (*(item["requirement"] for item in rules["overrides"]),
                                                     *(f"{n} ; sys_platform == 'never'" for n in sorted(without)))))
        local = os.path.join(os.path.dirname(sys.executable), "uv")   # the unit of run_limited has no venv in PATH
        cmd = [local if os.path.exists(local) else "uv", "pip", "compile", wanted, "--override", overrides,
               "--python", sys.executable, "--python-version", target.python, "--python-platform", target.platform,
               "--exclude-newer", _iso(now - WAIT_S), "--prerelease", "explicit", "--only-binary", ":all:",
               "--no-header", "--no-annotate", "--no-config", "--cache-dir", cache,
               "--format", "pylock.toml", "-o", out]
        for name in sorted(built):
            cmd += ["--no-binary", name]
        for name, until in cutoffs.items():
            cmd += ["--exclude-newer-package", f"{name}={_iso(until)}"]
        try:
            result = run(cmd, UV_TIMEOUT_S)
            if result.returncode:
                said = " ".join(result.stderr.split()) or f"uv ended with {result.returncode}"
                raise (Unsolvable if "No solution found" in said else ResolveError)(said[:300])
            with open(out, "rb") as f:
                packages = tomllib.load(f)["packages"]
            wheels = [_wheel(p, target, built, cutoffs.get(name_of(p["name"]), now - WAIT_S)) for p in packages]
            return {w.name: w for w in wheels}
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as err:
            raise ResolveError(f"uv: {type(err).__name__}") from err


class Ask(NamedTuple):
    """One line for the resolver."""
    version: str
    exact: bool = False
    until: float | None = None       # the last upload time, when it is not that of all


class Choice(NamedTuple):
    wheels: dict[str, Wheel]
    absent: set[str]                 # installed, and PyPI does not have it: stays out
    fixes: dict[str, str | None]     # name -> the lowest version that ends its flaws; None: nobody could say


def choose(installed: dict[str, str], stay: set[str], index: Index, flaws: PythonFlaws, target: Target, now: float, *,
           cache: str, extras: dict[str, set[str]] | None = None, run=pk.run_limited) -> Choice:
    """The versions that this machine can have. The installed ones are the floor, and those in `stay` do not move.

    An installed version that uv would not choose today (too young, yanked, taken away) can only be kept with an exact
    line, or without one. So what may move such a library, and each fix that did not wait a week, is an extra wish: a
    wish that does not fit is dropped, and the others go on. Raises ResolveError."""
    stay = stay | _built(target)
    asks: dict[str, Ask | None] = {}
    wishes: dict[str, Ask] = {}
    released = {name: index.releases(name, target) for name in installed}
    for name, version in installed.items():
        parsed = Version(version)
        at, yanked = released[name].get(parsed, (None, False))
        young = at is not None and at > now - WAIT_S
        asks[name] = None if at is None else Ask(version, name in stay or yanked, at + 1 if young else None)
        newest = index.newest(name, now, target, parsed.is_prerelease)
        if (at is None or yanked or young) and movable(name, version, stay) and newest and Version(newest) > parsed:
            wishes[name] = Ask(version)

    def ask(lines: dict[str, Ask | None]) -> dict[str, Wheel]:
        given = {n: a for n, a in lines.items() if a}
        return resolve({n: a.version for n, a in given.items()}, {n for n, a in given.items() if a.exact}, target, now,
                       cutoffs={n: a.until for n, a in given.items() if a.until}, without=lines.keys() - given.keys(),
                       extras=extras, cache=cache, run=run)

    def add(lines: dict, got: dict, more: dict[str, Ask]) -> tuple[dict, dict]:
        for name, wish in more.items():
            try:
                lines, got = {**lines, name: wish}, ask({**lines, name: wish})
            except Unsolvable:
                pass
        return lines, got

    try:
        lines = {**asks, **wishes}
        got = ask(lines)
    except Unsolvable:
        if not wishes:
            raise
        lines, got = add(asks, ask(asks), wishes)
    fixes = flaws.fixes({n: v for n, v in installed.items() if movable(n, v, stay)},
                        lambda name: [str(v) for v, (_, yanked) in released[name].items() if not yanked])
    late = {n: Ask(v, True, released[n][Version(v)][0] + 1) for n, v in fixes.items()
            if v and (n not in got or flaws.left(n, installed[n], got[n].version))}
    try:        # all in one run of uv; one by one only when they do not hold together
        if late:
            got = ask({**lines, **late})
            lines = {**lines, **late}
    except Unsolvable:
        lines, got = add(lines, got, late)
    return Choice(got, {n for n, line in lines.items() if not line}, fixes)


def movable(name: str, version: str, stay: set[str]) -> bool:
    """A version with a local part (`1.0+x`) is somebody's own build: PyPI has nothing that replaces it."""
    return name not in stay and Version(version).local is None


def _cached(path: str, ttl: float, fetch, url: str, reduce: Callable[[dict], object], missing) -> tuple[object, bool]:
    """(what `reduce` keeps of one page, is it an answer of now), from `path` while it is younger than `ttl`. A page
    that does not exist is `missing`, and is asked for again after an hour. A source that does not answer gives the last good
    data; with none, the error goes to the caller."""
    try:
        with open(path, encoding="utf-8") as f:
            kept = json.load(f)
        if time.time() - kept["at"] < (min(ttl, INDEX_TTL_S) if kept["gone"] else ttl):
            return kept["data"], True
    except (OSError, ValueError, KeyError, TypeError):
        kept = None
    gone = False
    try:
        data = reduce(json.loads(fetch(url)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        if getattr(err, "code", None) != 404:
            if kept is None:
                raise
            if not isinstance(err, NotAsked):
                LOG.warning("system_ota: %s not read (%s); keeps the last good data", urlsplit(url).hostname,
                            type(err).__name__)
            return kept["data"], False
        data, gone = missing, True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pk._write(path, json.dumps({"at": time.time(), "gone": gone, "data": data}))
    return data, True


def _files(doc: dict) -> dict:
    """version -> [[file name, upload time, yanked, the Python it needs]], without the files of other systems."""
    return {version: [[f["filename"], datetime.fromisoformat(f["upload_time_iso_8601"]).timestamp(),
                       bool(f.get("yanked")), f.get("requires_python") or ""]
                      for f in files if not f["filename"].endswith(".whl") or re.search("-any|linux", f["filename"])]
            for version, files in doc["releases"].items()}


def _runs(needs: str, target: Target) -> bool:
    try:
        return SpecifierSet(needs).contains(f"{target.python}.0")
    except InvalidSpecifier:
        return True


class Index:
    """What PyPI says. `fetch(url)` as in flaws.py. Raises ResolveError when it does not answer and nothing is kept."""

    def __init__(self, fetch: Callable[[str], bytes], cache_dir: str):
        self._fetch, self._dir = fetch, cache_dir
        rules = [Requirement(item["requirement"]) for item in exceptions()["overrides"]]
        self._overrides = {canonicalize_name(r.name): r for r in rules}

    def _get(self, kind: str, name: str, ttl: float, url: str, reduce, missing):
        try:
            return _cached(os.path.join(self._dir, kind, f"{quote(name, safe='+')}.json"), ttl, self._fetch, url,
                           reduce, missing)[0]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            raise ResolveError(f"PyPI: {name}: {type(err).__name__}") from err

    def releases(self, name: str, target: Target) -> dict[Version, tuple[float, bool]]:
        """version -> (when it came out, yanked), lowest first: only the versions that this machine can have, at the
        time of the first file for it. A file that comes later to an old version is a new file."""
        name, built, out = name_of(name), _built(target), {}
        pages = self._get("projects", name, INDEX_TTL_S, PROJECT_URL.format(name=name), _files, {})
        for version, files in pages.items():
            fits = [(yanked, uploaded) for filename, uploaded, yanked, needs in files
                    if _runs(needs, target) and (place(filename, target) is not None
                                                 or name in built and filename.endswith((".tar.gz", ".zip")))]
            try:
                parsed = Version(version)
            except InvalidVersion:
                continue
            if fits:
                yanked, uploaded = min(fits)       # the first one that is not yanked
                out[parsed] = (uploaded, yanked)
        return dict(sorted(out.items()))

    def refuses(self, name: str, version: str, target: Target) -> bool:
        """Every file of this version asks for another Python. False for one that the page kept here does not have yet."""
        pages = self._get("projects", name := name_of(name), INDEX_TTL_S, PROJECT_URL.format(name=name), _files, {})
        files = pages.get(version, [])
        return bool(files) and not any(_runs(needs, target) for *_, needs in files)

    def newest(self, name: str, now: float, target: Target, pre: bool = False) -> str | None:
        """The newest version that is not yanked and at least a week old. A pre-release counts only with `pre`: the
        installed one is a pre-release, as `--prerelease explicit` of resolve() decides."""
        found = [v for v, (uploaded, yanked) in self.releases(name, target).items()
                 if not yanked and uploaded <= now - WAIT_S and (pre or not v.is_prerelease)]
        return str(found[-1]) if found else None

    def requires(self, name: str, version: str, target: Target, extra: str = "") -> list[Requirement]:
        """What this version requires on this machine, with the declared overrides; or only what `extra` adds."""
        name = name_of(name)
        lines = self._get("requires", f"{name}-{version}", float("inf"),   # a published file never changes
                          VERSION_URL.format(name=name, version=quote(version, safe="")),
                          lambda doc: doc["info"]["requires_dist"] or [], [])
        arch = target.platform.split("-manylinux")[0]
        machine = {"python_version": target.python, "python_full_version": f"{target.python}.0",
                   "sys_platform": "linux", "platform_system": "Linux", "platform_machine": arch, "os_name": "posix",
                   "platform_python_implementation": "CPython", "implementation_name": "cpython"}

        def asked(req: Requirement, by: str) -> bool:
            return not req.marker or req.marker.evaluate({**machine, "extra": by})

        out = []
        for line in lines:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                continue
            req = self._overrides.get(canonicalize_name(req.name), req)
            if asked(req, extra) and not (extra and asked(req, "")):
                out.append(req)
        return out


def _vulnerabilities(doc: dict) -> list:
    """[[every name of the flaw], [versions that end it]] of one release."""
    return [[[v["id"], *v.get("aliases", [])], v.get("fixed_in") or []]
            for v in doc.get("vulnerabilities") or [] if not v.get("withdrawn")]


class PythonFlaws(fl.Flaws):
    """The flaws of Python libraries: PyPI lists them for each release (from OSV); KEV and the severity are those of
    flaws.py. refresh() and classify() never raise."""

    _ID = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA(-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+)$")

    def __init__(self, fetch: Callable[[str], bytes], cache_dir: str, clock: Callable[[], float] = time.time):
        super().__init__(fetch, os.path.join(cache_dir, "python"), None, clock=clock)

    def refresh(self, names: set[str]) -> None:
        self._restart_osv()
        now = self._clock()
        if self._kev_at is None or now - self._kev_at >= fl.DAY_S:
            self._read_kev(now)

    def _of(self, name: str, version: str) -> tuple[list | None, bool]:
        """(the flaws of one version, None when nobody can say; is it an answer of now)."""
        try:
            name = name_of(name)
            path = os.path.join(self._dir, "releases", f"{name}-{quote(version, safe='+')}.json")
            url = VERSION_URL.format(name=name, version=quote(version, safe=""))
            return _cached(path, fl.DAY_S, self._fetch, url, _vulnerabilities, [])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            LOG.warning("system_ota: flaws of a library not read (%s)", type(err).__name__)
            return None, False

    def known(self, name: str, version: str) -> bool:
        """Somebody can say which flaws this version has, at least from what is kept."""
        return self._of(name, version)[0] is not None

    def unread(self, installed: dict[str, str]) -> list[str]:
        """The libraries that PyPI says nothing about now: a flaw of them can be there without a word."""
        return sorted(name for name, version in installed.items() if not self._of(name, version)[1])

    def classify(self, c) -> tuple[bool, bool, list[str]]:
        old = self._of(c.source, c.old_source)[0] if c.old_source else None
        new = self._of(c.source, c.new_source)[0] if old else None
        if new is None:
            return c.security, False, []
        left = {ident for names, _ in new for ident in names}
        ended = [names for names, _ in old if not left.intersection(names)]
        severe = self._severe(sorted({ident for names in ended for ident in names}))
        if self._dirty:
            self._save()
        shown = sorted({next((n for n in names if n.startswith("CVE-")), names[0]) for names in ended})
        return c.security or bool(ended), severe, shown

    def _ended_by(self, name: str, version: str) -> list[tuple[list[str], Version]]:
        """(every name of the flaw, the first later version with a fix) for each flaw that has one."""
        out = []
        for names, fixed_in in self._of(name, version)[0] or []:
            above = []
            for fixed in fixed_in:
                try:
                    if Version(fixed) > Version(version):
                        above.append(Version(fixed))
                except InvalidVersion:
                    continue
            if above:
                out.append((names, min(above)))
        return out

    def left(self, name: str, old: str, new: str) -> bool | None:
        """`new` still has a flaw of `old` that has a fix. None when nobody can say."""
        there = self._of(name, new)[0]
        if there is None:
            return None
        known = {ident for names, _ in there for ident in names}
        return any(known.intersection(names) for names, _ in self._ended_by(name, old))

    def fixes(self, installed: dict[str, str], versions: Callable[[str], list[str]]) -> dict[str, str | None]:
        """name -> the lowest of `versions(name)` (lowest first) that ends the flaws of the installed one that have
        an end. Each version is asked for its own flaws: a fix can be in 1.5 and 2.1, and not in 2.0. None when there is
        no answer about one of them: a higher one would not be the lowest."""
        out: dict[str, str | None] = {}
        for name, version in installed.items():
            ended = self._ended_by(name, version)
            for new in versions(name) if ended else []:
                if Version(new) < max(at for _, at in ended) \
                        or Version(new).is_prerelease and not Version(version).is_prerelease:
                    continue
                left = self.left(name, version, new)
                if not left:
                    out[name] = None if left is None else new
                    break
        return out
