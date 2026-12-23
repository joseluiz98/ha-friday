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
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatch
from urllib.parse import unquote, urlsplit

from friday_agent_core.system_ota import BOOT_PACKAGES

# A set that installs or changes one of these ends with a reboot.
REBOOT_PACKAGES: tuple[str, ...] = ("libc6", "systemd", "dbus*", "udev", "libssl3*")
REPACK_TOOL = "dpkg-repack"   # makes the way back on the satellite (§8.1)

PACKED_MAX = 4 * 1024 * 1024
OPEN_MAX = 16 * 1024 * 1024
SOURCES_MAX = 32              # each source is one apt run
APT_TIMEOUT_S = 900
STALE_BOX_S = 7 * 24 * 3600   # the lists of a source setup that no satellite has any more are removed

_DEBIAN_HOST = re.compile(r"deb\.debian\.org|security\.debian\.org|ftp(\.[a-z]{2})?\.debian\.org")
_RASPBERRY_HOSTS = ("archive.raspberrypi.com", "archive.raspberrypi.org")
_DEBIAN_KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"

_NAME = re.compile(r"[A-Za-z0-9._-]+")              # file, source and keyring names of a snapshot
_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*")
_URI = re.compile(r"https?://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~+%/-]*)?")
_WORD = re.compile(r"[A-Za-z0-9._~+/-]+")            # suite and component
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LIST_LINE = re.compile(r"deb\s+(?:\[([^\]]*)\]\s*)?(\S+)\s+(\S+)((?:\s+\S+)*)")
_INST = re.compile(r"Inst (\S+) (?:\[([^\]]*)\] )?\((\S+) ?([^\[)]*)")
_REMV = re.compile(r"Remv (\S+)")


class PoolError(RuntimeError):
    """A package file that could not be had exactly as its index describes it."""


@dataclass
class Snapshot:
    status: str                  # /var/lib/dpkg/status
    extended_states: str         # /var/lib/apt/extended_states
    sources: dict[str, str]      # file name -> text of sources.list, *.list and *.sources
    keyrings: dict[str, bytes]   # file name of a Signed-By path -> key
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
    doc = json.loads(data)
    if not isinstance(doc, dict):
        raise ValueError("snapshot: not an object")

    def get(key: str, kind: type):
        value = doc.get(key)
        if not isinstance(value, kind):
            raise ValueError(f"{key}: missing or of another type")
        return value

    def name(value) -> str:
        if not isinstance(value, str) or not _NAME.fullmatch(value) or value in (".", ".."):
            raise ValueError("snapshot: bad name")
        return value

    def texts(key: str) -> dict[str, str]:
        out = {}
        for k, v in get(key, dict).items():
            if not isinstance(v, str):
                raise ValueError(f"{key}: not text")
            out[name(k)] = v
        return out

    try:
        keyrings = {k: base64.b64decode(v, validate=True) for k, v in texts("keyrings").items()}
    except binascii.Error:
        raise ValueError("keyrings: not base64") from None
    return Snapshot(status=get("status", str), extended_states=get("extended_states", str), sources=texts("sources"),
                    keyrings=keyrings, files=[name(f) for f in get("files", list)])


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
            if "deb" not in f.get("types", "").split() or f.get("enabled", "yes").lower() == "no":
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


def _write(path: str, data: str | bytes) -> None:
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data.encode() if isinstance(data, str) else data)
    os.replace(tmp, path)


def _first_error(result: subprocess.CompletedProcess) -> str:
    lines = (result.stderr + "\n" + result.stdout).split("\n")
    found = [line[3:] for prefix in ("E: ", "W: ") for line in lines if line.startswith(prefix)]
    return (found[0] if found else f"apt ended with {result.returncode}")[:200]


class AptBox:
    """apt in a folder of its own. The source setup of a satellite has its own package lists under `boxes/`."""

    def __init__(self, root: str, run=run_limited, *, debian_keyring: str = _DEBIAN_KEYRING,
                 raspberry_keyring: str | None = None):
        self.root = os.path.abspath(root)
        self.run = run
        self.keyrings = {"debian": debian_keyring,
                         "raspberry": raspberry_keyring
                         or os.path.join(self.root, "raspberrypi-archive-keyring.gpg")}

    # - sources -

    def _key_file(self, data: bytes) -> str:
        folder = os.path.join(self.root, "keys")
        os.makedirs(folder, exist_ok=True)
        suffix = ".asc" if data.startswith(b"-----BEGIN") else ".gpg"
        path = os.path.join(folder, hashlib.sha256(data).hexdigest() + suffix)
        _write(path, data)
        return path

    def _sources(self, snap: Snapshot) -> tuple[list[dict], list[str]]:
        """The sources of a satellite as we will give them to apt, and why the others are left out."""
        sources, errors, seen = [], [], set()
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
                        continue
                elif "BEGIN PGP PUBLIC KEY BLOCK" in signed_by:   # deb822 can hold the key itself
                    armor = "\n".join("" if line == "." else line for line in signed_by.strip().split("\n"))
                    key = self._key_file((armor + "\n").encode())
                else:   # only the file name picks among the keys sent; the path itself is never opened
                    data = snap.keyrings.get(signed_by.split(",")[0].strip().rsplit("/", 1)[-1])
                    if not data:
                        errors.append(f"{label}: no key for this source")
                        continue
                    key = self._key_file(data)
                if (uri.rstrip("/"), suite) in seen:
                    continue   # apt refuses the whole list when one source appears with two keys
                if len(sources) == SOURCES_MAX:
                    errors.append(f"{label}: too many sources")
                    continue
                seen.add((uri.rstrip("/"), suite))
                sources.append({"uri": uri, "suite": suite, "components": components, "key": key})
        return sources, errors

    @staticmethod
    def _deb822(source: dict) -> str:
        text = f"Types: deb\nURIs: {source['uri']}\nSuites: {source['suite']}\n"
        if source["components"]:
            text += f"Components: {' '.join(source['components'])}\n"
        return text + f"Signed-By: {source['key']}\n"

    def _box(self, sources: list[dict]) -> str:
        return os.path.join(self.root, "boxes", hashlib.sha256(json.dumps(sources).encode()).hexdigest()[:24])

    # - runs -

    @contextmanager
    def _apt(self, snap: Snapshot, lists: str, sources: str, held: set[str] = frozenset()):
        """A fresh apt configuration for this status; yields run(program, *args)."""
        os.makedirs(self.root, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            for folder in ("etc/empty", "state", "cache/archives/partial"):
                os.makedirs(os.path.join(tmp, folder))
            os.makedirs(os.path.join(lists, "partial"), exist_ok=True)
            _write(os.path.join(tmp, "status"), snap.status)
            _write(os.path.join(tmp, "extended_states"), snap.extended_states)
            pins = list(BOOT_PACKAGES) + sorted(n for n in held if _PACKAGE.fullmatch(n))
            _write(os.path.join(tmp, "etc/preferences"),
                   "".join(f"Package: {n}\nPin: version *\nPin-Priority: -1\n\n" for n in pins))
            _write(os.path.join(tmp, "etc/sources.sources"), sources)
            settings = {
                "Dir::Etc": f"{tmp}/etc/",
                "Dir::Etc::sourcelist": f"{tmp}/etc/sources.sources",
                "Dir::Etc::sourceparts": f"{tmp}/etc/empty",
                "Dir::Etc::preferences": f"{tmp}/etc/preferences",
                "Dir::Etc::preferencesparts": f"{tmp}/etc/empty",
                "Dir::State": f"{tmp}/state/",
                "Dir::State::status": f"{tmp}/status",
                "Dir::State::extended_states": f"{tmp}/extended_states",
                "Dir::State::lists": f"{lists}/",
                "Dir::Cache": f"{tmp}/cache/",
                "APT::Architecture": "arm64",
                "APT::Architectures": "arm64",
                "APT::Get::List-Cleanup": "false",    # one update for each source adds to the same lists
                "APT::Sandbox::User": "root",         # the _apt user cannot write in our folders
                "Acquire::Languages": "none",
            }
            conf = os.path.join(tmp, "apt.conf")
            _write(conf, "".join(f'{k} "{v}";\n' for k, v in settings.items()))

            def apt(program: str, *args: str) -> subprocess.CompletedProcess:
                cmd = ["env", f"APT_CONFIG={conf}", "LC_ALL=C.UTF-8", program, *args]
                try:
                    return self.run(cmd, APT_TIMEOUT_S)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    return subprocess.CompletedProcess(cmd, 1, "", f"E: {type(exc).__name__}")

            yield apt

    def refresh(self, snap: Snapshot) -> list[str]:
        """Reads the sources of a satellite again. Returns one line for each source that gives nothing.

        The lists start empty, so a source that fails now closes no set with what it said before.
        """
        sources, errors = self._sources(snap)
        box = self._box(sources)
        shutil.rmtree(box, ignore_errors=True)
        good = []
        for source in sources:
            with self._apt(snap, f"{box}/lists", self._deb822(source)) as apt:
                result = apt("apt-get", "-o", "APT::Update::Error-Mode=any", "update")
            if result.returncode:
                errors.append(f"{source['uri']} {source['suite']}: {_first_error(result)}"[:300])
            else:
                good.append(source)
        os.makedirs(box, exist_ok=True)
        _write(f"{box}/sources", "\n".join(self._deb822(s) for s in good))
        for old in os.scandir(os.path.join(self.root, "boxes")):
            if time.time() - old.stat().st_mtime > STALE_BOX_S:
                shutil.rmtree(old.path, ignore_errors=True)
        return errors

    @staticmethod
    def _simulate(apt, installed: dict[str, str], *args: str):
        """(None, [(name, old, new, origin)], removed) of a simulated run, or (why it cannot be solved, [], [])."""
        result = apt("apt-get", "-s", *args)
        if result.returncode:
            return _first_error(result), [], []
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
        Empty when apt cannot solve the status; plan() then says why."""
        box = self._box(self._sources(snap)[0])
        if not os.path.isfile(f"{box}/sources"):
            return []
        with open(f"{box}/sources", encoding="utf-8") as f:
            sources = f.read()
        installed = installed_packages(snap.status)
        with self._apt(snap, f"{box}/lists", sources, held) as apt:
            wanted = []
            for name in required:
                if name not in installed and _PACKAGE.fullmatch(name):
                    policy = apt("apt-cache", "policy", name).stdout
                    if "Candidate: " in policy and "Candidate: (none)" not in policy:
                        wanted.append(name)
            error, install, _ = self._upgrade(apt, installed, wanted)
            if error or not install:
                return []
            pairs = [f"{name}={new}" for name, _, new, _ in install]
            shown = _stanzas(apt("apt-cache", "show", *pairs).stdout)
            uris = apt("apt-get", "download", "--print-uris", *pairs).stdout
        records: dict[tuple[str, str], list] = {}
        for raw, f in shown:
            if "filename" in f:
                records.setdefault((f.get("package"), f.get("version")), []).append((raw, f))
        urls = {}
        for url, filename in re.findall(r"^'([^']+)' (\S+) ", uris, re.MULTILINE):
            name, version = filename.split("_")[:2]
            urls[name, unquote(version)] = url
        out = []
        for name, old, new, origin in install:
            url = urls.get((name, new), "")
            for raw, f in records.get((name, new), []):
                if (url.startswith(("http://", "https://")) and unquote(url).endswith(f["filename"].lstrip("./"))
                        and _SHA256.fullmatch(f.get("sha256", "")) and f.get("size", "").isdigit()):
                    out.append(Candidate(name, old, new, f["sha256"], int(f["size"]), origin,
                                         "Debian-Security" in origin, raw, url))   # apt may name two origins
                    break
        return _with_sources(out, snap.status)

    # - closed sets -

    def _set_for(self, snap: Snapshot, set_dir: str) -> list[tuple[str, dict[str, str]]]:
        """The records of a set that this satellite may see: those of the official archives, and those of an extra
        source only when the satellite has that source."""
        own = tuple(urlsplit(s["uri"]).netloc + urlsplit(s["uri"]).path.rstrip("/") + "/"
                    for s in self._sources(snap)[0])
        with open(os.path.join(set_dir, "Packages"), encoding="utf-8") as f:
            records = _stanzas(f.read())
        out = []
        for raw, fields in records:
            url = urlsplit(fields.get("x-friday-url", ""))
            if _official(url.geturl()) or (url.netloc + url.path).startswith(own or ("\0",)):
                out.append((raw, fields))
        return out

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
                yield apt, records, _first_error(result) if result.returncode else None

    @staticmethod
    def _planned(records, install, remove, status: str) -> Plan:
        by_version = {(f.get("package"), f.get("version")): (raw, f) for raw, f in records}
        out = []
        for name, old, new, origin in install:
            raw, f = by_version[name, new]
            out.append(Candidate(name, old, new, f["sha256"], int(f["size"]), origin, False, raw,
                                 f.get("x-friday-url", "")))
        changed = [c.name for c in out] + remove
        return Plan(install=_with_sources(out, status), remove=remove,
                    reboot=any(fnmatch(n, pattern) for n in changed for pattern in REBOOT_PACKAGES))

    def plan(self, snap: Snapshot, set_dir: str, held: set[str], required: list[str]) -> Plan:
        """What a closed set changes on this satellite. A set that must not be installed has `blocked` set."""
        installed = installed_packages(snap.status)
        with self._set_apt(snap, set_dir, held) as (apt, records, error):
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
        with self._set_apt(snap, set_dir, set()) as (apt, records, error):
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


def _sha256_of(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def freeze(candidates: list[Candidate], pool_dir: str, set_dir: str, fetch) -> None:
    """Closes a set: every file in the pool by its sha256, then the index. `fetch(url, path)` writes a file.

    Raises PoolError without writing the index when one file is not exactly what its record says.
    """
    os.makedirs(pool_dir, exist_ok=True)
    os.makedirs(os.path.join(set_dir, "pool"), exist_ok=True)
    index = {}
    for c in candidates:
        if c.sha256 in index:
            continue
        if not _SHA256.fullmatch(c.sha256):
            raise PoolError(f"{c.name}: bad sha256")
        filename = f"{c.sha256}.deb"
        pooled = os.path.join(pool_dir, filename)
        if not (os.path.isfile(pooled) and _sha256_of(pooled) == c.sha256):
            tmp = os.path.join(pool_dir, f".{filename}.tmp")
            try:
                fetch(c.url, tmp)
                if os.path.getsize(tmp) != c.size or _sha256_of(tmp) != c.sha256:
                    raise PoolError(f"{c.name} {c.new}: the file is not the one of the index")
                os.replace(tmp, pooled)
            except OSError as exc:
                raise PoolError(f"{c.name} {c.new}: {type(exc).__name__}") from exc
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        link = os.path.join(set_dir, "pool", filename)
        if not os.path.exists(link):
            try:
                os.link(pooled, link)
            except OSError:   # the set is on another file system
                os.symlink(os.path.abspath(pooled), link)
        kept = [line for line in c.stanza.split("\n") if not line.startswith(("Filename:", "X-Friday-Url:"))]
        index[c.sha256] = "\n".join(kept + [f"Filename: pool/{filename}", f"X-Friday-Url: {c.url}"])
    _write(os.path.join(set_dir, "Packages"), "".join(stanza + "\n\n" for stanza in index.values()))
