"""Operating system packages of the satellites, resolved on the VM with an isolated apt (spec 2026-12-23 §6, §8.1).

apt answers for one satellite at a time from a copy of its package status, with its own configuration, state and
cache: nothing of the VM's own apt is read or changed, and nothing is installed here. A closed set is a folder with a
frozen `Packages` index and the files by their sha256.

Everything in a Snapshot comes from a satellite and is not trusted. No file name or path of it is used, its source
lines are read and written again with http(s) only and without options, and the official archives are always checked
with the keyrings of the VM.
"""
from __future__ import annotations

import base64
import binascii
import glob
import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatch
from urllib.parse import unquote, urlsplit

from friday_agent_core import third_party
from friday_agent_core.system_ota import BOOT_PACKAGES

from .versions import newer

# A set that installs or changes one of these ends with a reboot. Those of the network: the satellite looks at its
# network after the set, and a daemon that still holds the old library would show the fault only at the next start.
REBOOT_PACKAGES: tuple[str, ...] = ("libc6", "systemd", "dbus*", "udev", "libssl3*",
                                    "network-manager", "wpasupplicant", "libnm0", "libnl-*", "libndp0",
                                    "netplan-generator", "libnetplan1")
REPACK_TOOL = "dpkg-repack"   # makes the way back on the satellite (§8.1)

PACKED_MAX = 4 * 1024 * 1024
OPEN_MAX = 16 * 1024 * 1024
SOURCES_MAX = 32              # each source is one apt run
APT_TIMEOUT_S = 900
FREE_MIN = 3 * 1024 ** 3      # stays free on the disk of the VM, which can also hold her container
STALE_BOX_S = 7 * 24 * 3600   # the lists and keys that no satellite has any more are removed

LOG = logging.getLogger("friday_server_agent.system_ota")

_LOCKS: dict[str, threading.RLock] = {}   # one for each box root: apt runs and refresh() share its folders

_DEBIAN_HOST = re.compile(r"deb\.debian\.org|security\.debian\.org|ftp(\.[a-z]{2})?\.debian\.org")
_RASPBERRY_HOSTS = ("archive.raspberrypi.com", "archive.raspberrypi.org")
_DEBIAN_KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"

_NAME = re.compile(r"[A-Za-z0-9._-]+")              # file and source names of a snapshot
_KEY_PATH = re.compile(r"/?[A-Za-z0-9._+~-]+(/[A-Za-z0-9._+~-]+)*")   # a key is named by its Signed-By path
_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*")
_URI = re.compile(r"https?://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~+%/-]*)?")
_WORD = re.compile(r"[A-Za-z0-9._~+/-]+")            # suite and component
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LIST_LINE = re.compile(r"deb\s+(?:\[([^\]]*)\]\s*)?(\S+)\s+(\S+)((?:\s+\S+)*)")
_INST = re.compile(r"Inst (\S+) (?:\[([^\]]*)\] )?\((\S+) ?([^\[)]*)")
_REMV = re.compile(r"Remv (\S+)")


class PoolError(RuntimeError):
    """A package file that could not be had exactly as its index describes it."""


class AptError(RuntimeError):
    """apt gave no answer: it could not solve, it was stopped, or there is nothing it could have read. This is never
    the same as "nothing to install"."""


class NoVerdict(AptError):
    """A test of a frozen set that could not be run to its end. It runs again at a later look."""


class Stopped(NoVerdict):
    """An OTA installation or an image build goes first."""


@dataclass
class Snapshot:
    status: str                  # /var/lib/dpkg/status
    extended_states: str         # /var/lib/apt/extended_states
    sources: dict[str, str]      # file name -> text of sources.list, *.list and *.sources
    keyrings: dict[str, bytes]   # Signed-By path (or its file name) -> key; only a name to look up
    files: list[str]             # names in /usr/local/bin, /usr/local/sbin and /opt


@dataclass
class Candidate:
    name: str
    old: str          # "" when the satellite does not have it
    new: str
    sha256: str
    size: int
    origin: str
    security: bool    # the label of the archive only; flaws.py adds what the label does not say
    stanza: str       # the record of the package index
    url: str
    source: str = ""       # the source package; flaw lists name it, and its versions, not the binary ones
    new_source: str = ""
    old_source: str = ""   # "" when the satellite does not have it
    feed: str = ""         # the sources that hold exactly this file, as written in a set (X-Friday-Source)
    filename: str = ""     # the name that `pip` needs for a wheel; empty for a Debian package


@dataclass
class Plan:
    install: list[Candidate] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)   # required, not installed, and the set has no way
    blocked: str | None = None
    reboot: bool = False


# --- the snapshot ------------------------------------------------------------------------------------------------

def snapshot_from_wire(raw: bytes) -> Snapshot:
    """The gzip JSON that a satellite sends, with the fields of Snapshot (keyrings in base64). Raises ValueError."""
    if len(raw) > PACKED_MAX:
        raise ValueError("snapshot: packed size over the limit")
    opener = zlib.decompressobj(wbits=31)   # gzip; opened with a limit, so a small upload cannot fill the memory
    try:
        data = opener.decompress(raw, OPEN_MAX + 1)
    except zlib.error:
        raise ValueError("snapshot: not gzip") from None
    if len(data) > OPEN_MAX:
        raise ValueError("snapshot: open size over the limit")
    if not opener.eof:
        raise ValueError("snapshot: cut short")
    try:
        doc = json.loads(data)
        if isinstance(doc, dict):   # a lone surrogate passes json and fails much later, when the text is written
            json.dumps({k: v for k, v in doc.items() if k != "files"}, ensure_ascii=False).encode()
    except RecursionError:
        raise ValueError("snapshot: nested too deep") from None
    if not isinstance(doc, dict):
        raise ValueError("snapshot: not an object")

    def get(key: str, kind: type):
        value = doc.get(key)
        if not isinstance(value, kind):
            raise ValueError(f"{key}: missing or of another type")
        return value

    def name(value, pattern=_NAME) -> str:
        if (not isinstance(value, str) or not pattern.fullmatch(value)
                or any(part in (".", "..") for part in value.split("/"))):
            raise ValueError("snapshot: bad name")
        return value

    def texts(key: str, pattern=_NAME) -> dict[str, str]:
        out = {}
        for k, v in get(key, dict).items():
            if not isinstance(v, str):
                raise ValueError(f"{key}: not text")
            out[name(k, pattern)] = v
        return out

    try:
        keyrings = {k: base64.b64decode(v, validate=True) for k, v in texts("keyrings", _KEY_PATH).items()}
    except binascii.Error:
        raise ValueError("keyrings: not base64") from None
    # an odd file name in /opt is not a reason to refuse the whole satellite: it is left out of the audit
    files = [f for f in get("files", list) if isinstance(f, str) and _NAME.fullmatch(f) and f not in (".", "..")]
    return Snapshot(status=get("status", str), extended_states=get("extended_states", str), sources=texts("sources"),
                    keyrings=keyrings, files=files)


def _stanzas(text: str) -> list[tuple[str, dict[str, str]]]:
    """(raw text, fields) of each block of a control file. Field names are lower case; a continuation line is kept."""
    out = []
    for block in re.split(r"\n[ \t]*\n", text):
        fields: dict[str, str] = {}
        key = None
        lines = [line for line in block.split("\n") if line.strip() and not line.startswith("#")]
        for line in lines:
            if line[0] in " \t" and key:
                fields[key] += "\n" + line.strip()
            elif ":" in line:
                key, _, value = line.partition(":")
                key = key.lower()
                fields[key] = value.strip()
        if fields:
            out.append(("\n".join(lines), fields))
    return out


def _installed(status: str) -> dict[str, dict[str, str]]:
    """name -> record of what a status file says is installed."""
    return {f["package"]: f for _, f in _stanzas(status)
            if f.get("package") and f.get("status", "").split()[-1:] == ["installed"]}


def installed_packages(status: str) -> dict[str, str]:
    """name -> version of what a status file says is installed."""
    return {name: f.get("version", "") for name, f in _installed(status).items()}


def _source_of(record: dict[str, str]) -> tuple[str, str]:
    """(source package, source version). `Source: name (version)`; each part left out is that of the binary."""
    name, _, version = record.get("source", "").partition(" ")
    return name or record.get("package", ""), version.strip("() ") or record.get("version", "")


def _with_sources(candidates: list[Candidate], status: str) -> list[Candidate]:
    installed = _installed(status)
    for c in candidates:
        c.source, c.new_source = _source_of(_stanzas(c.stanza)[0][1])
        c.old_source = _source_of(installed[c.name])[1] if c.name in installed else ""
    return candidates


def audit(snap: Snapshot, required: list[str], declared_files: list[str], base: set[str]) -> dict:
    """What a satellite has that the inventory does not explain, and what it lacks (spec §10, lock 3).

    A status file says nothing about which package owns a file, so a name in `files` counts as owned when a package
    has that name or keeps a configuration file under it.
    """
    installed = installed_packages(snap.status)
    automatic = {f.get("package") for _, f in _stanzas(snap.extended_states) if f.get("auto-installed") == "1"}
    folders = r"/(?:usr/local/bin|usr/local/sbin|opt)/([^/\s]+)"
    explained = set(installed)
    explained.update(m.group(1) for path in declared_files if (m := re.match(folders, path)))
    explained.update(re.findall(r"^ " + folders, snap.status, re.MULTILINE))
    return {
        "undeclared": sorted(set(snap.files) - explained),
        "by_hand": sorted(set(installed) - automatic - set(required) - set(base)),
        "missing": sorted(set(required) - set(installed)),
    }


# --- sources -----------------------------------------------------------------------------------------------------

def _official(uri: str) -> str | None:
    host = urlsplit(uri).hostname or ""
    if _DEBIAN_HOST.fullmatch(host):
        return "debian"
    return "raspberry" if host in _RASPBERRY_HOSTS else None


def _written_sources(name: str, text: str) -> list[tuple[str, str, list[str], str]]:
    """(uri, suite, components, signed-by) of one source file, as written. Every other option is dropped here."""
    out = []
    if name.endswith(".sources"):
        for _, f in _stanzas(text):
            off = f.get("enabled", "yes").lower() in ("no", "false", "0", "off")
            if off or "deb" not in f.get("types", "").split():
                continue
            for uri in f.get("uris", "").split() or [""]:
                for suite in f.get("suites", "").split() or [""]:
                    out.append((uri, suite, f.get("components", "").split(), f.get("signed-by", "")))
        return out
    for line in text.split("\n"):
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("deb-src "):
            continue
        match = _LIST_LINE.fullmatch(line)
        if not match:
            out.append(("", "", [], ""))
            continue
        options, uri, suite, components = match.groups()
        signed = dict(o.split("=", 1) for o in (options or "").split() if "=" in o)
        out.append((uri, suite, components.split(), signed.get("signed-by", "")))
    return out


# --- apt ---------------------------------------------------------------------------------------------------------

def run_limited(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Runs in its own unit with the limits of §6: the VM has no swap, and the voice must not stop. RuntimeMaxSec
    ends the unit itself, because ending systemd-run on a timeout does not."""
    unit = ["systemd-run", "--quiet", "--wait", "--pipe", "--collect", f"--uid={os.getuid()}"]
    for limit in ("CPUQuota=100%", "MemoryMax=2G", "Nice=19", "IOSchedulingClass=idle",
                  f"RuntimeMaxSec={int(timeout)}"):
        unit += ["-p", limit]
    return subprocess.run(unit + cmd, capture_output=True, text=True, timeout=timeout + 30)


def _temp(folder: str) -> str:
    """A new empty file with a name of its own: two writers never share a temporary file."""
    fd, path = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    os.close(fd)
    os.chmod(path, 0o644)
    return path


def _write(path: str, data: str | bytes) -> None:
    tmp = _temp(os.path.dirname(path))
    with open(tmp, "wb") as f:
        f.write(data.encode() if isinstance(data, str) else data)
    os.replace(tmp, path)


def _first_error(result: subprocess.CompletedProcess) -> str:
    lines = (result.stderr + "\n" + result.stdout).split("\n")
    found = [line[3:] for prefix in ("E: ", "W: ") for line in lines if line.startswith(prefix)]
    return (found[0] if found else f"apt ended with {result.returncode}")[:200]


class AptBox:
    """apt in a folder of its own. The source setup of a satellite has its own package lists under `boxes/`."""

    part, suffix, tool = "packages", ".deb", REPACK_TOOL

    def __init__(self, root: str, run=run_limited, *, debian_keyring: str = _DEBIAN_KEYRING,
                 raspberry_keyring: str | None = None):
        self.root = os.path.abspath(root)
        self.run = run
        self.keyrings = {"debian": debian_keyring,
                         "raspberry": raspberry_keyring
                         or os.path.join(self.root, "raspberrypi-archive-keyring.gpg")}
        self._lock = _LOCKS.setdefault(self.root, threading.RLock())

    # - what the rules ask of every box (SystemOta) -

    def snapshot(self, raw: bytes) -> Snapshot:
        return snapshot_from_wire(raw)

    def installed(self, snap: Snapshot) -> dict[str, str]:
        return installed_packages(snap.status)

    def audit(self, snap: Snapshot, board: str | None) -> dict:
        items = third_party.load()
        return audit(snap, third_party.required_packages(items, board), third_party.declared_files(items),
                     third_party.base_packages())

    def sources_of(self, snap: Snapshot) -> set[str]:
        """The source packages of a dpkg status: `Source:` where it differs from the binary name."""
        names = set()
        for block in snap.status.split("\n\n"):
            found = dict(re.findall(r"^(Package|Source): (\S+)", block, re.MULTILINE))
            if found:
                names.add(found.get("Source") or found.get("Package"))
        return names

    def depends(self, c: Candidate) -> list[str]:
        found = re.search(r"^Depends: (.*)$", c.stanza, re.MULTILINE)
        return sorted({re.split(r"[ :(]", p.strip())[0]
                       for p in re.split(r"[,|]", found.group(1))}) if found else []

    def newer(self, a: str, b: str) -> bool:
        return newer(a, b)

    def freeze(self, candidates: list[Candidate], pool_dir: str, set_dir: str, fetch) -> list[tuple[str, str]]:
        return freeze(candidates, pool_dir, set_dir, fetch)

    def check(self, record: dict, set_dir: str, snaps: dict[str, Snapshot]) -> dict[str, str]:
        """{name: why} of what must stay out of a frozen set. The satellites in alpha are the test of a package."""
        return {}

    # - sources -

    def _key_file(self, data: bytes) -> str:
        folder = os.path.join(self.root, "keys")
        os.makedirs(folder, exist_ok=True)
        suffix = ".asc" if data.startswith(b"-----BEGIN") else ".gpg"
        path = os.path.join(folder, hashlib.sha256(data).hexdigest() + suffix)
        _write(path, data)   # written again on each use, so its age tells when it was last used
        return path

    def _sources(self, snap: Snapshot) -> tuple[list[dict], list[str], bool]:
        """The sources of a satellite as we will give them to apt (official first, so apt takes a file from them),
        why the others are left out, and whether an official one is among those."""
        sources, errors, seen, lost = [], [], {}, False
        for filename, text in sorted(snap.sources.items()):
            for uri, suite, components, signed_by in _written_sources(filename, text):
                label = f"{uri or filename} {suite}".strip()[:200]
                flat = suite.endswith("/")
                if not (_URI.fullmatch(uri) and _WORD.fullmatch(suite) and flat != bool(components)
                        and all(_WORD.fullmatch(c) for c in components)):
                    errors.append(f"{label}: not a source line with http or https")
                    continue
                family = _official(uri)
                if family:
                    key = self.keyrings[family]
                    if not os.path.isfile(key):
                        errors.append(f"{label}: the VM has no keyring for this archive")
                        lost = True
                        continue
                elif "BEGIN PGP PUBLIC KEY BLOCK" in signed_by:   # deb822 can hold the key itself
                    armor = "\n".join("" if line == "." else line for line in signed_by.strip().split("\n"))
                    key = self._key_file((armor + "\n").encode())
                else:   # the path only picks among the keys sent; it is never opened
                    path = next(iter(signed_by.replace(",", " ").split()), "")
                    data = snap.keyrings.get(path) or snap.keyrings.get(path.rsplit("/", 1)[-1])
                    if not data:
                        errors.append(f"{label}: no key for this source")
                        continue
                    key = self._key_file(data)
                # apt names its list files without http or https: two of them would hide each other
                place = (uri.rstrip("/").split("://")[1] if family else uri.rstrip("/"), suite)
                same = seen.get(place)
                if same:   # one source in two lines; apt refuses the whole list when the keys differ
                    if same["key"] != key:
                        errors.append(f"{label}: a second key for the same source")
                    else:
                        same["components"] += [c for c in components if c not in same["components"]]
                    continue
                if len(sources) == SOURCES_MAX:
                    errors.append(f"{label}: too many sources")
                    lost = lost or bool(family)
                    continue
                source = {"uri": uri, "suite": suite, "components": list(components), "key": key}
                seen[place] = source
                sources.append(source)
        sources.sort(key=lambda source: not _official(source["uri"]))
        return sources, errors, lost

    @staticmethod
    def _feed(source: dict, component: str) -> str:
        """The name of one index in a set: exactly this source, and for an extra source exactly this key."""
        key = "" if _official(source["uri"]) else os.path.basename(source["key"]).split(".")[0]
        return f"{source['uri'].rstrip('/')}|{source['suite']}|{component}|{key}"

    @staticmethod
    def _deb822(source: dict) -> str:
        text = f"Types: deb\nURIs: {source['uri']}\nSuites: {source['suite']}\n"
        if source["components"]:
            text += f"Components: {' '.join(source['components'])}\n"
        return text + f"Signed-By: {source['key']}\n"

    def _box(self, sources: list[dict]) -> str:
        return os.path.join(self.root, "boxes", hashlib.sha256(json.dumps(sources).encode()).hexdigest()[:24])

    def _meta(self, sources: list[dict]) -> dict | None:
        """What the last refresh() of these sources got: {"sources": the good ones, "indexes": their list files}."""
        try:
            with open(f"{self._box(sources)}/meta.json", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    # - runs -

    @contextmanager
    def _apt(self, snap: Snapshot, lists: str, sources: str, held: set[str] = frozenset()):
        """A fresh apt configuration for this status; yields run(program, *args). `run.pin(names, host)` adds a pin
        that keeps those names of that host out."""
        os.makedirs(self.root, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            for folder in ("etc/empty", "state", "cache/archives/partial"):
                os.makedirs(os.path.join(tmp, folder))
            os.makedirs(os.path.join(lists, "partial"), exist_ok=True)
            _write(os.path.join(tmp, "status"), snap.status)
            _write(os.path.join(tmp, "extended_states"), snap.extended_states)
            pins = list(BOOT_PACKAGES) + sorted(n for n in held if _PACKAGE.fullmatch(n))
            preferences = os.path.join(tmp, "etc/preferences")
            _write(preferences, "".join(f"Package: {n}\nPin: version *\nPin-Priority: -1\n\n" for n in pins))
            _write(os.path.join(tmp, "etc/sources.sources"), sources)
            settings = {
                "Dir::Etc": f"{tmp}/etc/",
                "Dir::Etc::sourcelist": f"{tmp}/etc/sources.sources",
                "Dir::Etc::sourceparts": f"{tmp}/etc/empty",
                "Dir::Etc::preferences": preferences,
                "Dir::Etc::preferencesparts": f"{tmp}/etc/empty",
                "Dir::State": f"{tmp}/state/",
                "Dir::State::status": f"{tmp}/status",
                "Dir::State::extended_states": f"{tmp}/extended_states",
                "Dir::State::lists": f"{lists}/",
                "Dir::Cache": f"{tmp}/cache/",
                "APT::Architecture": "arm64",
                "APT::Architectures": "arm64",
                "APT::Solver": "internal",            # as the satellites; apt 3.2 has another default and other answers
                "APT::Get::List-Cleanup": "false",    # one update for each source adds to the same lists
                "APT::Sandbox::User": "root",         # the _apt user cannot write in our folders
                "Acquire::Languages": "none",
                "Acquire::GzipIndexes": "false",      # we read the list files ourselves
            }
            conf = os.path.join(tmp, "apt.conf")
            _write(conf, "".join(f'{k} "{v}";\n' for k, v in settings.items()))

            def apt(program: str, *args: str) -> subprocess.CompletedProcess:
                cmd = ["env", f"APT_CONFIG={conf}", "LC_ALL=C.UTF-8", program, *args]
                try:
                    return self.run(cmd, APT_TIMEOUT_S)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    return subprocess.CompletedProcess(cmd, 1, "", f"E: {type(exc).__name__}")

            def pin(names: str, host: str) -> None:
                with open(preferences, "a", encoding="utf-8") as f:
                    f.write(f"Package: {names}\nPin: origin \"{host}\"\nPin-Priority: -1\n\n")

            apt.pin = pin
            yield apt

    def refresh(self, snap: Snapshot) -> list[str]:
        """Reads the sources of a satellite again. Returns one line for each source that gives nothing.

        The lists start empty, so a source that fails now closes no set with what it said before. Raises AptError
        when an official source was read and a package list that its Release says is not empty is not there: its
        names would be unknown, and an extra source could then replace them.
        """
        with self._lock:
            sources, errors, _ = self._sources(snap)
            box = self._box(sources)
            shutil.rmtree(box, ignore_errors=True)
            os.makedirs(box, exist_ok=True)
            good, releases = [], []
            for source in sources:
                before = set(glob.glob(f"{box}/lists/*Release"))
                with self._apt(snap, f"{box}/lists", self._deb822(source)) as apt:
                    result = apt("apt-get", "-o", "APT::Update::Error-Mode=any", "update")
                if result.returncode:
                    errors.append(f"{source['uri']} {source['suite']}: {_first_error(result)}"[:300])
                else:
                    good.append(source)
                    releases.append(set(glob.glob(f"{box}/lists/*Release")) - before)
            with self._apt(snap, f"{box}/lists", "\n".join(self._deb822(s) for s in good)) as apt:
                targets = apt("apt-get", "indextargets", "Created-By: Packages") if good else None
            if targets is None or not targets.returncode:
                by_source = {(s["uri"].rstrip("/"), s["suite"].rstrip("/")): s for s in good}
                indexes = []
                for _, f in _stanzas(targets.stdout if targets else ""):
                    uri = f.get("repo-uri", "").rstrip("/")
                    source = by_source.get((uri, f.get("release", "").rstrip("/")))
                    if source and os.path.isfile(f.get("filename", "")):
                        indexes.append({"file": f["filename"], "uri": uri, "official": bool(_official(uri)),
                                        "feed": self._feed(source, f.get("component", ""))})
                read = {tuple(i["feed"].split("|")[:3]) for i in indexes}
                for source, release in zip(good, releases):
                    uri = source["uri"].rstrip("/")
                    if not _official(uri):
                        continue
                    filled = _filled_components(release, source)
                    if filled is None or any((uri, source["suite"], c) not in read for c in filled):
                        raise AptError(f"{uri} {source['suite']}: apt left no package list"[:300])
                _write(f"{box}/meta.json", json.dumps({"sources": good, "indexes": indexes}))
            else:
                errors.append(f"package lists: {_first_error(targets)}")
            self._clean()
            return errors

    def _clean(self) -> None:
        for folder in ("boxes", "keys"):
            path = os.path.join(self.root, folder)
            for old in os.scandir(path) if os.path.isdir(path) else []:
                if time.time() - old.stat().st_mtime > STALE_BOX_S:
                    shutil.rmtree(old.path) if old.is_dir() else os.remove(old.path)

    @staticmethod
    def _simulate(apt, installed: dict[str, str], *args: str):
        """[(name, old, new, origin)] and the removed names of a simulated run. Returns (why apt cannot solve it,
        [], []) instead; raises AptError when apt was stopped or did not get that far (it ends with 100 when it
        looked and said no)."""
        result = apt("apt-get", "-s", *args)
        if result.returncode == 100:
            return _first_error(result), [], []
        if result.returncode:
            raise AptError(_first_error(result))
        install, remove = [], []
        for line in result.stdout.split("\n"):
            if match := _INST.match(line):
                name, old, new, origin = match.groups()
                install.append((name, old or installed.get(name, ""), new, origin.strip()))
            elif match := _REMV.match(line):
                remove.append(match.group(1))
        return None, install, remove

    def _upgrade(self, apt, installed: dict[str, str], wanted: list[str]):
        """full-upgrade with the missing required packages; without them when they make it impossible."""
        error, install, remove = self._simulate(apt, installed, "full-upgrade", *wanted)
        if error and wanted:
            error, install, remove = self._simulate(apt, installed, "full-upgrade")
        return error, install, remove

    def candidates(self, snap: Snapshot, held: set[str], required: list[str] = ()) -> list[Candidate]:
        """What the last refresh() offers this satellite: upgrades, what they bring, and the missing `required`.

        `[]` means apt looked and there is nothing to install; every failure raises AptError. A package name that an
        official source offers never comes from an extra source, and no extra source counts while an official one is
        missing. Known limit: a Debian package that a person replaced by hand from an extra source keeps that version
        until the official archive has a newer one (apt never goes back to an older version).
        """
        with self._lock:
            sources, _, lost = self._sources(snap)
            meta = self._meta(sources)
            if meta is None:
                raise AptError("no refresh of these sources")
            if not meta["sources"]:
                raise AptError("no source could be read")
            installed = installed_packages(snap.status)
            box = self._box(sources)
            good = "\n".join(self._deb822(s) for s in meta["sources"])
            with self._apt(snap, f"{box}/lists", good, held) as apt:
                lost = lost or any(_official(s["uri"]) and s not in meta["sources"] for s in sources)
                self._pin_extra(apt, meta, lost)
                wanted = []
                for name in required:
                    if name not in installed and _PACKAGE.fullmatch(name):
                        policy = apt("apt-cache", "policy", name)
                        if policy.returncode:
                            raise AptError(_first_error(policy))
                        if "Candidate: " in policy.stdout and "Candidate: (none)" not in policy.stdout:
                            wanted.append(name)
                error, install, _ = self._upgrade(apt, installed, wanted)
                if error:
                    raise AptError(error)
                if not install:
                    return []
                shown = apt("apt-get", "download", "--print-uris", *[f"{n}={new}" for n, _, new, _ in install])
                if shown.returncode:
                    raise AptError(_first_error(shown))
            urls = {}
            for url, filename in re.findall(r"^'([^']+)' (\S+) ", shown.stdout, re.MULTILINE):
                name, _, version = filename.partition("_")
                urls[name, unquote(version.split("_")[0])] = url
            return self._records(snap, meta, install, urls)

    @staticmethod
    def _pin_extra(apt, meta: dict, lost: bool) -> None:
        extra = [i for i in meta["indexes"] if not i["official"]]
        if not extra:
            return
        official = set()
        for index in meta["indexes"]:
            if index["official"]:
                official |= _names(index["file"])
        for index in extra:
            names = "*" if lost else " ".join(sorted(official & _names(index["file"])))
            if names:
                apt.pin(names, urlsplit(index["uri"]).hostname)

    def _records(self, snap: Snapshot, meta: dict, install: list, urls: dict) -> list[Candidate]:
        """Each planned package with the record of the very file that apt would download, and every source that has
        that file."""
        wanted = {name for name, _, _, _ in install}
        found: dict[tuple[str, str], list] = {}
        for index in meta["indexes"]:
            for name, block in _blocks(index["file"], wanted):
                raw, fields = _stanzas(block)[0]
                found.setdefault((name, fields.get("version")), []).append((index, raw, fields))
        out = []
        for name, old, new, origin in install:
            url = urls.get((name, new), "")
            records = found.get((name, new), [])
            chosen = next(((raw, f) for index, raw, f in records
                           if unquote(url).startswith(unquote(index["uri"]) + "/")
                           and unquote(url).endswith("/" + f.get("filename", "?").removeprefix("./"))), None)
            if not (chosen and url.startswith(("http://", "https://"))
                    and _SHA256.fullmatch(chosen[1].get("sha256", "")) and chosen[1].get("size", "").isdigit()):
                why = f"{name} {new}: no address, size or sha256 for its file"
                if _official(url) if url else any(index["official"] for index, _, _ in records):
                    raise AptError(why)
                # one poor hand-installed source must not stop the updates of the official ones
                LOG.warning("%s %s of an extra source left out: %s", name, new, why.split(": ", 1)[1])
                continue
            raw, f = chosen
            feeds = dict.fromkeys(index["feed"] for index, _, other in records if other.get("sha256") == f["sha256"])
            out.append(Candidate(name, old, new, f["sha256"], int(f["size"]), origin,
                                 # apt may name two origins; an extra source can call itself anything
                                 bool(_official(url)) and "Debian-Security" in origin, raw, url,
                                 feed=" ".join(feeds)))
        return _with_sources(out, snap.status)

    # - closed sets -

    def _set_for(self, snap: Snapshot, set_dir: str) -> list[tuple[str, dict[str, str]]]:
        """The records of a set that this satellite may see: those of a source that it has, exactly. A record of an
        extra source is also left out when an official source of the satellite offers the name, and all of them are
        while an official source is missing, because its names are then unknown."""
        sources, _, lost = self._sources(snap)
        meta = self._meta(sources) or {"sources": [], "indexes": []}
        lost = lost or any(_official(s["uri"]) and s not in meta["sources"] for s in sources)
        own = {self._feed(s, c) for s in sources for c in (s["components"] or [""])}
        with open(os.path.join(set_dir, "Packages"), encoding="utf-8") as f:
            records = _stanzas(f.read())
        seen, official = [], set()
        for raw, fields in records:
            feeds = set(fields.get("x-friday-source", "").split()) & own
            if feeds:
                is_official = any(_official(feed.split("|")[0]) for feed in feeds)
                seen.append((raw, fields, is_official))
                if is_official:
                    official.add(fields.get("package"))
        for index in meta["indexes"]:
            if index["official"]:
                official |= _names(index["file"])
        return [(raw, fields) for raw, fields, is_official in seen
                if is_official or not (lost or fields.get("package") in official)]

    @contextmanager
    def _set_apt(self, snap: Snapshot, set_dir: str, held: set[str]):
        """apt with one source, the frozen set; yields (apt, records, why it could not be read)."""
        records = self._set_for(snap, set_dir)
        os.makedirs(self.root, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            _write(f"{tmp}/Packages", "".join(raw + "\n\n" for raw, _ in records))
            # trusted: there is no signature to check here, freeze() checked the hash of every file
            source = f"Types: deb\nURIs: file:{tmp}\nSuites: ./\nTrusted: yes\n"
            with self._apt(snap, f"{tmp}/lists", source, held) as apt:
                result = apt("apt-get", "-o", "APT::Update::Error-Mode=any", "update")
                if result.returncode and result.returncode != 100:
                    raise AptError(_first_error(result))
                yield apt, records, _first_error(result) if result.returncode else None

    @staticmethod
    def _planned(records, install, remove, status: str) -> Plan:
        by_version = {(f.get("package"), f.get("version")): (raw, f) for raw, f in records}
        out = []
        for name, old, new, origin in install:
            raw, f = by_version[name, new]
            out.append(Candidate(name, old, new, f["sha256"], int(f["size"]), origin, False, raw,
                                 f.get("x-friday-url", ""), feed=f.get("x-friday-source", "")))
        changed = [c.name for c in out] + remove
        return Plan(install=_with_sources(out, status), remove=remove,
                    reboot=any(fnmatch(n, pattern) for n in changed for pattern in REBOOT_PACKAGES))

    def plan(self, snap: Snapshot, set_dir: str, held: set[str], required: list[str]) -> Plan:
        """What a closed set changes on this satellite. A set that must not be installed has `blocked` set.
        Raises AptError when apt was stopped: that says nothing about the set."""
        installed = installed_packages(snap.status)
        with self._lock, self._set_apt(snap, set_dir, held) as (apt, records, error):
            if not error:
                available = {f.get("package") for _, f in records}
                wanted = [n for n in required if n not in installed and n in available]
                error, install, remove = self._upgrade(apt, installed, wanted)
        if error:
            return Plan(blocked=f"unsolvable:{error}",
                        missing_required=sorted(set(required) - set(installed)))
        plan = self._planned(records, install, remove, snap.status)
        after = (set(installed) - set(remove)) | {c.name for c in plan.install}
        plan.missing_required = sorted(set(required) - set(installed) - after)
        needed = [n for n in remove if n in required or any(fnmatch(n, p) for p in BOOT_PACKAGES)]
        if needed:
            plan.blocked = f"removes:{needed[0]}"
        return plan

    def bootstrap(self, snap: Snapshot, set_dir: str) -> Plan:
        """The first installation on a satellite without dpkg-repack: that tool and what it needs, from the set, and
        no change to what is installed, because there is no way back yet."""
        installed = installed_packages(snap.status)
        if REPACK_TOOL in installed:
            return Plan()
        with self._lock, self._set_apt(snap, set_dir, set()) as (apt, records, error):
            if not error and REPACK_TOOL not in {f.get("package") for _, f in records}:
                return Plan(missing_required=[REPACK_TOOL], blocked=f"missing:{REPACK_TOOL}")
            if not error:
                error, install, remove = self._simulate(apt, installed, "--no-install-recommends", "install",
                                                        REPACK_TOOL)
        if error:
            return Plan(missing_required=[REPACK_TOOL], blocked=f"unsolvable:{error}")
        changed = [name for name, old, _, _ in install if old] + remove
        if changed:
            return Plan(missing_required=[REPACK_TOOL], blocked=f"changes:{changed[0]}")
        return self._planned(records, install, remove, snap.status)


def _filled_components(release_files: set[str], source: dict) -> list[str] | None:
    """The components of a source that have packages for us, as its signed Release says; None without a Release.
    apt keeps no list file for an empty index, and the official suites have several."""
    if not release_files:
        return None
    sizes = {}
    for path in release_files:
        with open(path, encoding="utf-8", errors="replace") as f:
            sizes.update((name, int(size))
                         for size, name in re.findall(r"^ [0-9a-f]{64} +(\d+) +(\S+)\s*$", f.read(), re.MULTILINE))
    if not source["components"]:
        return [""] if sizes.get("Packages") else []
    return [c for c in source["components"]
            if sizes.get(f"{c}/binary-arm64/Packages") or sizes.get(f"{c}/binary-all/Packages")]


# The list of Debian main is tens of MB: these two read it line by line, so the agent never holds it whole.

def _names(index_file: str) -> set[str]:
    with open(index_file, encoding="utf-8", errors="replace") as f:
        names = {line[9:].strip() for line in f if line.startswith("Package: ")}
    return {n for n in names if _PACKAGE.fullmatch(n)}   # they go into a preferences file


def _blocks(index_file: str, wanted: set[str]):
    """(name, record) of each record of these packages."""
    with open(index_file, encoding="utf-8", errors="replace") as f:
        lines, name = [], None
        for line in itertools.chain(f, ["\n"]):
            if line.strip():
                lines.append(line)
                if line.startswith("Package: "):
                    name = line[9:].strip()
                continue
            if name in wanted:
                yield name, "".join(lines).rstrip("\n")
            lines, name = [], None


def _sha256_of(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def freeze(candidates: list[Candidate], pool_dir: str, set_dir: str, fetch) -> list[tuple[str, str]]:
    """Closes a set: every file in the pool by its sha256, then the index. `fetch(url, path, max_bytes)` writes a
    file and raises OSError when it cannot.

    A file of an official archive that is not exactly what its record says raises PoolError and no index is written.
    A file of an extra source is left out instead, so that one bad source does not stop the updates of the others.
    Returns what was left out, as (name, why).
    """
    os.makedirs(pool_dir, exist_ok=True)
    os.makedirs(os.path.join(set_dir, "pool"), exist_ok=True)
    files: dict[str, list[Candidate]] = {}
    for c in candidates:
        files.setdefault(c.sha256, []).append(c)
    missing = sum(same[0].size for sha256, same in files.items()
                  if not os.path.isfile(os.path.join(pool_dir, f"{sha256}.deb")))
    if shutil.disk_usage(pool_dir).free - missing < FREE_MIN:
        raise PoolError("less than 3 GB would stay free on the disk of the VM")
    index, dropped = [], []
    for sha256, same in files.items():
        same.sort(key=lambda c: not _official(c.url))
        try:
            url = _pool(same, pool_dir, fetch)
        except PoolError as exc:
            if _official(same[0].url):
                raise
            dropped.append((same[0].name, str(exc)))
            continue
        filename = f"{sha256}.deb"
        pooled, link = os.path.join(pool_dir, filename), os.path.join(set_dir, "pool", filename)
        if not os.path.exists(link):
            try:
                os.link(pooled, link)
            except OSError:   # the set is on another file system
                os.symlink(os.path.abspath(pooled), link)
        ours = ("filename:", "x-friday-url:", "x-friday-source:")
        kept = [line for line in same[0].stanza.split("\n") if not line.lower().startswith(ours)]
        feeds = dict.fromkeys(feed for c in same for feed in c.feed.split())
        index.append("\n".join(kept + [f"Filename: pool/{filename}", f"X-Friday-Url: {url}",
                                        f"X-Friday-Source: {' '.join(feeds)}"]))
    _write(os.path.join(set_dir, "Packages"), "".join(stanza + "\n\n" for stanza in index))
    return dropped


def _pool(same: list[Candidate], pool_dir: str, fetch) -> str:
    """Puts one file (the candidates of one sha256) in the pool; gives the address it stands for."""
    first = same[0]
    if not _SHA256.fullmatch(first.sha256):
        raise PoolError(f"{first.name}: bad sha256")
    pooled = os.path.join(pool_dir, f"{first.sha256}.deb")
    if os.path.isfile(pooled) and _sha256_of(pooled) == first.sha256:
        return first.url
    why = ""
    for c in same:   # the same bytes may be at more than one address
        tmp = _temp(pool_dir)
        try:
            fetch(c.url, tmp, c.size)
            if os.path.getsize(tmp) == c.size and _sha256_of(tmp) == c.sha256:
                os.replace(tmp, pooled)
                return c.url
            why = "the file is not the one of the index"
        except OSError as exc:
            why = type(exc).__name__
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    raise PoolError(f"{first.name} {first.new}: {why}")
