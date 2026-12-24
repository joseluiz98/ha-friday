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
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.parse import quote, unquote, urlsplit

from packaging.requirements import InvalidRequirement, Requirement
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from friday_agent_core import third_party

from . import flaws as fl
from . import packages as pk

LOG = logging.getLogger("friday_server_agent.system_ota")

EXCEPTIONS = third_party.HERE / "python_exceptions.json"
PROJECT_URL = "https://pypi.org/pypi/{name}/json"
VERSION_URL = "https://pypi.org/pypi/{name}/{version}/json"
WAIT_S = 7 * 24 * 3600      # harmful packages on PyPI are usually found in days
INDEX_TTL_S = 3600          # one look asks many times
UV_TIMEOUT_S = 600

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


def _wheel(package: dict, rank: dict, source_only: set[str]) -> Wheel:
    name, version = name_of(package["name"]), package["version"]
    fitting = []
    for entry in package.get("wheels", []):
        tags = parse_wheel_filename(unquote(urlsplit(entry["url"]).path.rsplit("/", 1)[-1]))[3]
        if places := [rank[tag] for tag in tags if tag in rank]:
            fitting.append((min(places), entry))
    if fitting:
        entry = min(fitting, key=lambda found: found[0])[1]
    elif name in source_only and "sdist" in package:
        entry = package["sdist"]
    else:
        raise ResolveError(f"{name} {version}: no file for this machine")
    uploaded = entry.get("upload-time")
    return Wheel(name, version, entry["url"], entry["hashes"]["sha256"], entry["size"],
                 uploaded.timestamp() if uploaded else 0.0)


def resolve(floor: dict[str, str], fixed: set[str], target: Target, now: float, *,
            urgent: set[str] = frozenset(), cutoffs: dict[str, float] | None = None,
            run=pk.run_limited) -> dict[str, Wheel]:
    """The newest versions at least a week old that hold together, never below `floor` and exactly `floor` for the
    names in `fixed`, with what they require. An `urgent` name does not wait; `cutoffs` gives a name its own last
    upload time, for an installed version that is younger than a week. Raises ResolveError."""
    rules = exceptions()
    source_only = [item["name"] for item in rules["source_only"]]
    with tempfile.TemporaryDirectory() as tmp:
        wanted, overrides, out = f"{tmp}/in.txt", f"{tmp}/overrides.txt", f"{tmp}/pylock.set.toml"
        with open(wanted, "w", encoding="utf-8") as f:
            f.write("".join(f"{n}{'==' if n in fixed else '>='}{v}\n" for n, v in floor.items()))
        with open(overrides, "w", encoding="utf-8") as f:
            f.write("".join(item["requirement"] + "\n" for item in rules["overrides"]))
        local = os.path.join(os.path.dirname(sys.executable), "uv")   # the unit of run_limited has no venv in PATH
        cmd = [local if os.path.exists(local) else "uv", "pip", "compile", wanted, "--override", overrides,
               "--python", sys.executable, "--python-version", target.python, "--python-platform", target.platform,
               "--exclude-newer", _iso(now - WAIT_S), "--prerelease", "explicit", "--only-binary", ":all:",
               "--no-header", "--no-annotate", "--no-config", "--format", "pylock.toml", "-o", out]
        for name in source_only:
            cmd += ["--no-binary", name]
        for name, until in {**(cutoffs or {}), **dict.fromkeys(urgent, now)}.items():
            cmd += ["--exclude-newer-package", f"{name}={_iso(until)}"]
        try:
            result = run(cmd, UV_TIMEOUT_S)
            if result.returncode:
                said = " ".join(result.stderr.split()) or f"uv ended with {result.returncode}"
                raise ResolveError(said[:300])
            with open(out, "rb") as f:
                packages = tomllib.load(f)["packages"]
            rank = _rank(target)
            return {w.name: w for w in (_wheel(p, rank, set(source_only)) for p in packages)}
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as err:
            raise ResolveError(f"uv: {type(err).__name__}") from err


def _cached(path: str, ttl: float, fetch, url: str, reduce: Callable[[dict], object], missing):
    """What `reduce` keeps of one page, from `path` while it is younger than `ttl`. A page that does not exist is
    `missing`. A source that does not answer gives the last good data; with none, the error goes to the caller."""
    try:
        with open(path, encoding="utf-8") as f:
            kept = json.load(f)
        if time.time() - kept["at"] < ttl:
            return kept["data"]
    except (OSError, ValueError, KeyError, TypeError):
        kept = None
    try:
        data = reduce(json.loads(fetch(url)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        if getattr(err, "code", None) == 404:
            return missing
        if kept is None:
            raise
        LOG.warning("system_ota: %s not read (%s); keeps the last good data", urlsplit(url).hostname,
                    type(err).__name__)
        return kept["data"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pk._write(path, json.dumps({"at": time.time(), "data": data}))
    return data


def _uploaded(file: dict) -> float:
    return datetime.fromisoformat(file["upload_time_iso_8601"]).timestamp()


def _releases(doc: dict) -> dict:
    """version -> [first upload, last upload, all files yanked]."""
    out = {}
    for version, files in doc["releases"].items():
        if files:
            times = [_uploaded(f) for f in files]
            out[version] = [min(times), max(times), all(f.get("yanked") for f in files)]
    return out


class Index:
    """What PyPI says. `fetch(url)` as in flaws.py. Raises ResolveError when it does not answer and nothing is kept."""

    def __init__(self, fetch: Callable[[str], bytes], cache_dir: str):
        self._fetch, self._dir = fetch, cache_dir
        rules = [Requirement(item["requirement"]) for item in exceptions()["overrides"]]
        self._overrides = {canonicalize_name(r.name): r for r in rules}

    def _get(self, kind: str, name: str, ttl: float, url: str, reduce, missing):
        try:
            return _cached(os.path.join(self._dir, kind, f"{quote(name, safe='+')}.json"), ttl, self._fetch, url,
                           reduce, missing)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            raise ResolveError(f"PyPI: {name}: {type(err).__name__}") from err

    def _project(self, name: str) -> dict:
        name = name_of(name)
        return self._get("projects", name, INDEX_TTL_S, PROJECT_URL.format(name=name), _releases, {})

    def newest(self, name: str, now: float, pre: bool = False) -> str | None:
        """The newest version that is not yanked and at least a week old. A pre-release counts only with `pre`: the
        installed one is a pre-release, as `--prerelease explicit` of resolve() decides."""
        found = []
        for version, (first, _, yanked) in self._project(name).items():
            try:
                parsed = Version(version)
            except InvalidVersion:
                continue
            if not (yanked or parsed.is_prerelease and not pre or first > now - WAIT_S):
                found.append((parsed, version))
        return max(found)[1] if found else None

    def uploaded(self, name: str, version: str) -> float | None:
        found = self._project(name).get(version)
        return found[1] if found else None

    def yanked(self, name: str, version: str) -> bool:
        found = self._project(name).get(version)
        return bool(found and found[2])

    def requires(self, name: str, version: str, target: Target) -> list[Requirement]:
        """What this version requires on this machine, with the declared overrides."""
        name = name_of(name)
        lines = self._get("requires", f"{name}-{version}", float("inf"),   # a published file never changes
                          VERSION_URL.format(name=name, version=quote(version, safe="")),
                          lambda doc: doc["info"]["requires_dist"] or [], [])
        arch = target.platform.split("-manylinux")[0]
        machine = {"python_version": target.python, "python_full_version": f"{target.python}.0",
                   "sys_platform": "linux", "platform_system": "Linux", "platform_machine": arch, "os_name": "posix",
                   "platform_python_implementation": "CPython", "implementation_name": "cpython", "extra": ""}
        out = []
        for line in lines:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                continue
            req = self._overrides.get(canonicalize_name(req.name), req)
            if not req.marker or req.marker.evaluate(machine):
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

    def _of(self, name: str, version: str) -> list | None:
        """None when nobody can say now."""
        try:
            name = name_of(name)
            path = os.path.join(self._dir, "releases", f"{name}-{quote(version, safe='+')}.json")
            url = VERSION_URL.format(name=name, version=quote(version, safe=""))
            return _cached(path, fl.DAY_S, self._fetch, url, _vulnerabilities, [])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            LOG.warning("system_ota: flaws of a library not read (%s)", type(err).__name__)
            return None

    def classify(self, c) -> tuple[bool, bool, list[str]]:
        old = self._of(c.source, c.old_source) if c.old_source else None
        new = self._of(c.source, c.new_source) if old else None
        if new is None:
            return c.security, False, []
        left = {ident for names, _ in new for ident in names}
        ended = [names for names, _ in old if not left.intersection(names)]
        severe = self._severe(sorted({ident for names in ended for ident in names}))
        if self._dirty:
            self._save()
        shown = sorted({next((n for n in names if n.startswith("CVE-")), names[0]) for names in ended})
        return c.security or bool(ended), severe, shown

    def fixes(self, installed: dict[str, str]) -> dict[str, str]:
        """name -> the lowest version that ends the known flaws of the installed one that have an end."""
        out = {}
        for name, version in installed.items():
            ends = []
            for _, fixed_in in self._of(name, version) or []:
                above = []
                for fixed in fixed_in:
                    try:
                        if Version(fixed) > Version(version) and not Version(fixed).is_prerelease:
                            above.append((Version(fixed), fixed))
                    except InvalidVersion:
                        continue
                if above:
                    ends.append(min(above))
            if ends:
                out[name] = max(ends)[1]
        return out
