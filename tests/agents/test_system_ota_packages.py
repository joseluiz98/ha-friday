"""The isolated apt of the VM (spec 2026-12-23 §6, §8.1), with the real apt-get and dpkg-deb of the test container.

Each test builds small signed repositories and serves them through a local HTTP proxy, so the sources name the real
official hosts and nothing leaves the machine.
"""
import base64
import glob
import gzip
import hashlib
import http.server
import json
import os
import subprocess
import threading
import time
from urllib.parse import unquote

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from friday_server_agent.system_ota import packages as pk

DEBIAN = "http://deb.debian.org/debian"
EXTRA = "http://extra.example.invalid/repo"


# --- a minimal OpenPGP signer (the container has sqv to check signatures, and no tool that makes them) ------------

def _packet(tag: int, body: bytes) -> bytes:
    return bytes([0xC0 | tag, 0xFF]) + len(body).to_bytes(4, "big") + body


def _mpi(n: int) -> bytes:
    return n.bit_length().to_bytes(2, "big") + n.to_bytes((n.bit_length() + 7) // 8, "big")


def _armor(kind: str, data: bytes) -> bytes:
    body = base64.encodebytes(data).decode()
    return f"-----BEGIN PGP {kind}-----\n\n{body}-----END PGP {kind}-----\n".encode()


class Key:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = self.private.public_key().public_numbers()
        self.created = int(time.time()) - 3600
        self.body = b"\x04" + self.created.to_bytes(4, "big") + b"\x01" + _mpi(numbers.n) + _mpi(numbers.e)
        self.fingerprint = hashlib.sha1(b"\x99" + len(self.body).to_bytes(2, "big") + self.body).digest()
        uid = b"Invented Test Key"
        signed = (b"\x99" + len(self.body).to_bytes(2, "big") + self.body
                  + b"\xb4" + len(uid).to_bytes(4, "big") + uid)
        self.public = (_packet(6, self.body) + _packet(13, uid)
                       + self._signature(0x13, signed, extra=b"\x02\x1b\x03"))  # key flags: certify and sign

    def _signature(self, kind: int, data: bytes, extra: bytes = b"") -> bytes:
        created = b"\x05\x02" + (self.created + 1).to_bytes(4, "big")
        issuer = b"\x16\x21\x04" + self.fingerprint
        hashed = created + issuer + extra
        head = b"\x04" + bytes([kind]) + b"\x01\x08" + len(hashed).to_bytes(2, "big") + hashed
        trailer = head + b"\x04\xff" + len(head).to_bytes(4, "big")
        digest = hashlib.sha256(data + trailer).digest()
        sig = self.private.sign(data + trailer, padding.PKCS1v15(), hashes.SHA256())
        return _packet(2, head + b"\x00\x00" + digest[:2] + _mpi(int.from_bytes(sig, "big")))

    def sign(self, data: bytes) -> bytes:
        return _armor("SIGNATURE", self._signature(0x00, data))


@pytest.fixture(scope="module")
def keys():
    return {"vm": Key(), "extra": Key(), "stranger": Key()}


# --- repositories -------------------------------------------------------------------------------------------------

class Web:
    """One HTTP proxy that answers for every host with the files put into it."""

    def __init__(self):
        files = self.files = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = files.get(unquote(self.path).replace("/./", "/"))   # apt writes + as %2b, and ./ for a flat one
                self.send_response(200 if data is not None else 404)
                self.send_header("Content-Length", str(len(data or b"")))
                self.end_headers()
                self.wfile.write(data or b"")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def fetch(self, url, path, max_bytes):
        data = self.files.get(unquote(url).replace("/./", "/"))
        if data is None:
            raise OSError("404")
        with open(path, "wb") as f:
            f.write(data[:max_bytes + 1])

    def publish(self, base, key, debs, suite="stable", label="Debian", sha256=True):
        """Writes (or writes again) the repository at `base` with these .deb files, signed by `key`."""
        index = ""
        for deb in debs:
            data = deb.read_bytes()
            control = subprocess.run(["dpkg-deb", "-f", str(deb)], capture_output=True, text=True, check=True).stdout
            self.files[f"{base}/pool/{deb.name}"] = data
            digest = (f"SHA256: {hashlib.sha256(data).hexdigest()}" if sha256
                      else f"MD5sum: {hashlib.md5(data).hexdigest()}")
            index += f"{control}Filename: pool/{deb.name}\nSize: {len(data)}\n{digest}\n\n"
        raw = index.encode()
        publish_time = time.strftime("%a, %d %b %Y %H:%M:%S UTC", time.gmtime())
        release = (f"Origin: Debian\nLabel: {label}\nSuite: {suite}\nCodename: {suite}\nDate: {publish_time}\n"
                   f"Architectures: arm64\nComponents: main\nSHA256:\n"
                   f" {hashlib.sha256(raw).hexdigest()} {len(raw)} main/binary-arm64/Packages\n").encode()
        self.files[f"{base}/dists/{suite}/main/binary-arm64/Packages"] = raw
        self.files[f"{base}/dists/{suite}/Release"] = release
        self.files[f"{base}/dists/{suite}/Release.gpg"] = key.sign(release)


@pytest.fixture
def web(monkeypatch):
    web = Web()
    monkeypatch.setenv("http_proxy", web.url)
    monkeypatch.delenv("no_proxy", raising=False)
    yield web
    web.server.shutdown()


@pytest.fixture
def make_deb(tmp_path):
    def make(name, version, depends="", conflicts="", source=""):
        tree = tmp_path / "build" / f"{name}_{version}"
        (tree / "DEBIAN").mkdir(parents=True)
        control = (f"Package: {name}\nVersion: {version}\nArchitecture: arm64\n"
                   f"Maintainer: test\nDescription: invented\n")
        if source:
            control += f"Source: {source}\n"
        if depends:
            control += f"Depends: {depends}\n"
        if conflicts:
            control += f"Conflicts: {conflicts}\n"
        (tree / "DEBIAN/control").write_text(control)
        out = tmp_path / "debs" / f"{name}_{version.split(':')[-1]}_arm64.deb"   # as Debian: no epoch in the name
        out.parent.mkdir(exist_ok=True)
        subprocess.run(["dpkg-deb", "--build", str(tree), str(out)], capture_output=True, check=True)
        return out
    return make


def installed(*packages):
    """A dpkg status file. Each entry is (name, version) or (name, version, depends)."""
    text = ""
    for name, version, *depends in packages:
        text += (f"Package: {name}\nStatus: install ok installed\nArchitecture: arm64\nVersion: {version}\n"
                 f"Maintainer: test\nDescription: invented\n")
        if depends:
            text += f"Depends: {depends[0]}\n"
        text += "\n"
    return text


def deb822(uri, key_path="/usr/share/keyrings/debian-archive-keyring.gpg", suite="stable"):
    return f"Types: deb\nURIs: {uri}\nSuites: {suite}\nComponents: main\nSigned-By: {key_path}\n"


def snapshot(status, sources=None, keyrings=None, files=(), extended=""):
    return pk.Snapshot(status=status, extended_states=extended,
                       sources={"debian.sources": deb822(DEBIAN)} if sources is None else sources,
                       keyrings=keyrings or {}, files=list(files))


def _plain(cmd, timeout):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


@pytest.fixture
def box(tmp_path, keys):
    vm_keyring = tmp_path / "vm.gpg"
    vm_keyring.write_bytes(keys["vm"].public)
    return pk.AptBox(str(tmp_path / "box"), run=_plain, debian_keyring=str(vm_keyring),
                     raspberry_keyring=str(vm_keyring))


def names(candidates):
    return {c.name: (c.old, c.new) for c in candidates}


def freeze(tmp_path, web, candidates, name="set"):
    set_dir = str(tmp_path / name)
    pk.freeze(candidates, str(tmp_path / "pool"), set_dir, web.fetch)
    return set_dir


# --- candidates and plan ------------------------------------------------------------------------------------------

def test_upgrade_and_new_dependency_are_in_the_plan(tmp_path, web, make_deb, keys, box):
    tool = make_deb("tool", "2.0", depends="libnew")
    web.publish(DEBIAN, keys["vm"], [tool, make_deb("libnew", "1.0")])
    snap = snapshot(installed(("tool", "1.0")))
    assert box.refresh(snap) == []

    found = box.candidates(snap, set())

    assert names(found) == {"tool": ("1.0", "2.0"), "libnew": ("", "1.0")}
    got = next(c for c in found if c.name == "tool")
    assert got.sha256 == hashlib.sha256(tool.read_bytes()).hexdigest()
    assert got.size == tool.stat().st_size
    assert got.url == f"{DEBIAN}/pool/{tool.name}"
    assert got.security is False
    assert "Package: tool" in got.stanza

    plan = box.plan(snap, freeze(tmp_path, web, found), set(), [])

    assert names(plan.install) == {"tool": ("1.0", "2.0"), "libnew": ("", "1.0")}
    assert (plan.remove, plan.missing_required, plan.blocked, plan.reboot) == ([], [], None, False)
    assert {c.sha256 for c in plan.install} == {c.sha256 for c in found}


def test_version_with_an_epoch(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "1:2.0")])
    snap = snapshot(installed(("tool", "1:1.0")))
    box.refresh(snap)

    found = box.candidates(snap, set())

    assert names(found) == {"tool": ("1:1.0", "1:2.0")}
    assert names(box.plan(snap, freeze(tmp_path, web, found), set(), []).install) == names(found)


@pytest.mark.parametrize("name,reboot", [
    ("network-manager", True), ("wpasupplicant", True), ("libnm0", True), ("libnl-3-200", True),
    ("libnl-genl-3-200", True), ("libnl-route-3-200", True), ("libndp0", True), ("libnetplan1", True),
    ("netplan-generator", True), ("libndpi4.2t64", False)])
def test_what_makes_the_network_ends_with_a_reboot(tmp_path, web, make_deb, keys, box, name, reboot):
    """The satellite looks at its network after the set. A library that a daemon still holds in its old version would
    show its fault only at the next start, and then nobody can reach the satellite."""
    web.publish(DEBIAN, keys["vm"], [make_deb(name, "3.1")])
    snap = snapshot(installed((name, "3.0")))
    box.refresh(snap)
    found = box.candidates(snap, set())
    assert names(found) == {name: ("3.0", "3.1")}
    assert box.plan(snap, freeze(tmp_path, web, found), set(), []).reboot is reboot


def test_security_origin_and_reboot(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("libssl3t64", "3.1")], label="Debian-Security")
    snap = snapshot(installed(("libssl3t64", "3.0")))
    box.refresh(snap)

    found = box.candidates(snap, set())

    assert [c.security for c in found] == [True]
    assert found[0].origin.startswith("Debian-Security")
    assert box.plan(snap, freeze(tmp_path, web, found), set(), []).reboot is True


def test_source_package_and_its_versions(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [
        make_deb("libthing1", "2.0-1+b3", source="thing (2.0-1)", depends="plain, renamed"),  # rebuilt binary
        make_deb("plain", "1.0"), make_deb("renamed", "4.0", source="origin-src")])
    status = installed(("libthing1", "1.0-1+b1"), ("plain", "0.9")).replace(
        "Package: libthing1\n", "Package: libthing1\nSource: thing (1.0-1)\n")
    snap = snapshot(status)
    box.refresh(snap)

    found = box.candidates(snap, set())

    expected = {"libthing1": ("thing", "1.0-1", "2.0-1"), "plain": ("plain", "0.9", "1.0"),
                "renamed": ("origin-src", "", "4.0")}
    assert {c.name: (c.source, c.old_source, c.new_source) for c in found} == expected
    plan = box.plan(snap, freeze(tmp_path, web, found), set(), [])
    assert {c.name: (c.source, c.old_source, c.new_source) for c in plan.install} == expected


def test_security_origin_next_to_another_one(web, make_deb, keys, box):
    security = "http://security.debian.org/debian-security"
    deb = make_deb("tool", "2.0")
    web.publish(DEBIAN, keys["vm"], [deb])
    web.publish(security, keys["vm"], [deb], label="Debian-Security")
    snap = snapshot(installed(("tool", "1.0")),
                    sources={"debian.sources": deb822(DEBIAN) + "\n" + deb822(security)})
    assert box.refresh(snap) == []

    found = box.candidates(snap, set())

    assert not found[0].origin.startswith("Debian-Security"), found[0].origin   # the combined form, label second
    assert found[0].security is True


def test_kernel_and_firmware_never_enter(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("linux-image-rpi-v8", "2.0"), make_deb("raspi-firmware", "2.0"),
                                     make_deb("tool", "2.0")])
    snap = snapshot(installed(("linux-image-rpi-v8", "1.0"), ("raspi-firmware", "1.0"), ("tool", "1.0")))
    box.refresh(snap)

    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}


def test_held_package_stays_and_the_others_go(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0"), make_deb("other", "2.0")])
    snap = snapshot(installed(("tool", "1.0"), ("other", "1.0")))
    box.refresh(snap)

    assert names(box.candidates(snap, {"tool"})) == {"other": ("1.0", "2.0")}
    everything = freeze(tmp_path, web, box.candidates(snap, set()))
    assert names(box.plan(snap, everything, {"tool"}, []).install) == {"other": ("1.0", "2.0")}


def test_plan_that_removes_a_required_package_is_blocked(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0", depends="newmixer"),
                                     make_deb("newmixer", "1.0", conflicts="oldmixer")])
    snap = snapshot(installed(("tool", "1.0"), ("oldmixer", "1.0")))
    box.refresh(snap)
    set_dir = freeze(tmp_path, web, box.candidates(snap, set()))

    plan = box.plan(snap, set_dir, set(), ["oldmixer"])

    assert plan.remove == ["oldmixer"]
    assert plan.blocked == "removes:oldmixer"
    assert box.plan(snap, set_dir, set(), []).blocked is None


def test_missing_required_package_enters_the_set_with_its_dependencies(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("needed", "1.0", depends="libneeded"), make_deb("libneeded", "1.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)

    found = box.candidates(snap, set(), ["needed", "not-in-any-source"])

    assert names(found) == {"needed": ("", "1.0"), "libneeded": ("", "1.0")}
    plan = box.plan(snap, freeze(tmp_path, web, found), set(), ["needed", "not-in-any-source"])
    assert names(plan.install) == names(found)
    assert plan.missing_required == ["not-in-any-source"]
    assert plan.blocked is None


def test_a_set_that_apt_cannot_solve_is_blocked(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    good = snapshot(installed(("tool", "1.0")))
    box.refresh(good)
    set_dir = freeze(tmp_path, web, box.candidates(good, set()))
    broken = snapshot(installed(("tool", "1.0"), ("orphan", "1.0", "gone")))

    plan = box.plan(broken, set_dir, set(), [])

    assert plan.blocked.startswith("unsolvable:")
    assert plan.install == []
    box.refresh(broken)
    with pytest.raises(pk.AptError):
        box.candidates(broken, set())


# --- bootstrap ----------------------------------------------------------------------------------------------------

def test_bootstrap_adds_only_the_repack_tool(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("dpkg-repack", "1.0", depends="librepack"),
                                     make_deb("librepack", "1.0"), make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    set_dir = freeze(tmp_path, web, box.candidates(snap, set(), ["dpkg-repack"]))

    plan = box.bootstrap(snap, set_dir)

    assert names(plan.install) == {"dpkg-repack": ("", "1.0"), "librepack": ("", "1.0")}
    assert (plan.remove, plan.blocked) == ([], None)
    there = snapshot(installed(("dpkg-repack", "1.0"), ("tool", "1.0")))
    assert box.bootstrap(there, set_dir).install == []


def test_bootstrap_that_would_change_a_package_is_blocked(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("dpkg-repack", "1.0", depends="librepack (>= 2.0)"),
                                     make_deb("librepack", "2.0")])
    snap = snapshot(installed(("librepack", "1.0")))
    box.refresh(snap)
    set_dir = freeze(tmp_path, web, box.candidates(snap, set(), ["dpkg-repack"]))

    plan = box.bootstrap(snap, set_dir)

    assert plan.blocked == "changes:librepack"


def test_bootstrap_without_the_tool_in_the_set_is_blocked(tmp_path, web, box):
    plan = box.bootstrap(snapshot(installed(("tool", "1.0"))), freeze(tmp_path, web, []))

    assert plan.blocked == "missing:dpkg-repack"


# --- frozen sets --------------------------------------------------------------------------------------------------

def test_frozen_set_ignores_newer_files(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    set_dir = freeze(tmp_path, web, box.candidates(snap, set()))

    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "3.0")])
    box.refresh(snap)

    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "3.0")}
    assert names(box.plan(snap, set_dir, set(), []).install) == {"tool": ("1.0", "2.0")}


def _extra(key_name, uri=EXTRA, suite="stable"):
    return f"deb [signed-by=/etc/apt/keyrings/{key_name}] {uri} {suite} main\n"


def _with_extra(status, key, uri=EXTRA, suite="stable"):
    return snapshot(status, keyrings={"extra.gpg": key.public},
                    sources={"debian.sources": deb822(DEBIAN), "extra.list": _extra("extra.gpg", uri, suite)})


def test_two_versions_of_one_name_and_an_extra_source_stays_with_its_satellite(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "5.0")])
    web.publish(f"{EXTRA}-two", keys["stranger"], [make_deb("addon", "7.0")])
    status = installed(("tool", "1.0"), ("addon", "1.0"))
    plain = snapshot(status)
    one = _with_extra(status, keys["extra"])
    two = _with_extra(status, keys["stranger"], f"{EXTRA}-two")
    union = []
    for snap in (plain, one, two):
        assert box.refresh(snap) == []
        union += box.candidates(snap, set())

    set_dir = freeze(tmp_path, web, union)

    assert (tmp_path / "set/Packages").read_text().count("Package: addon\n") == 2
    assert names(box.plan(plain, set_dir, set(), []).install) == {"tool": ("1.0", "2.0")}
    assert names(box.plan(one, set_dir, set(), []).install)["addon"] == ("1.0", "5.0")
    assert names(box.plan(two, set_dir, set(), []).install)["addon"] == ("1.0", "7.0")


def test_official_suites_do_not_reach_each_other(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "9.0")], suite="unstable")
    stable = snapshot(installed(("tool", "1.0")))
    unstable = snapshot(installed(("tool", "1.0")), sources={"debian.sources": deb822(DEBIAN, suite="unstable")})
    union = []
    for snap in (stable, unstable):
        assert box.refresh(snap) == []
        union += box.candidates(snap, set())

    set_dir = freeze(tmp_path, web, union)

    assert names(box.plan(stable, set_dir, set(), []).install) == {"tool": ("1.0", "2.0")}
    assert names(box.plan(unstable, set_dir, set(), []).install) == {"tool": ("1.0", "9.0")}


@pytest.mark.parametrize("other_uri, other_key", [(EXTRA, "stranger"), (f"{EXTRA}/sub", "extra")])
def test_an_extra_record_needs_the_same_source_and_key(tmp_path, web, make_deb, keys, box, other_uri, other_key):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "5.0")])
    status = installed(("tool", "1.0"), ("addon", "1.0"))
    owner = _with_extra(status, keys["extra"])
    box.refresh(owner)
    set_dir = freeze(tmp_path, web, box.candidates(owner, set()))
    other = _with_extra(status, keys[other_key], other_uri)   # another key, or a path below the same one

    assert names(box.plan(other, set_dir, set(), []).install) == {"tool": ("1.0", "2.0")}


def test_two_lines_of_one_source_keep_both_components(web, keys, box):
    snap = snapshot(installed(), sources={"a.list": f"deb {DEBIAN} stable main\ndeb {DEBIAN} stable contrib\n"})

    sources = box._sources(snap)[0]

    assert [s["components"] for s in sources] == [["main", "contrib"]]


def test_an_extra_source_cannot_replace_a_debian_package(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("libc6", "2.0"), make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("libc6", "99.0"), make_deb("tool", "99.0"), make_deb("addon", "2.0")])
    status = installed(("libc6", "2.0"), ("tool", "50.0"), ("addon", "1.0"))   # tool: replaced by hand
    snap = _with_extra(status, keys["extra"])
    assert box.refresh(snap) == []

    found = box.candidates(snap, set())

    assert names(found) == {"addon": ("1.0", "2.0")}
    plan = box.plan(snap, freeze(tmp_path, web, found), set(), [])
    assert names(plan.install) == {"addon": ("1.0", "2.0")} and plan.remove == []


def test_extra_record_of_an_official_name_is_not_planned(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("libc6", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("libc6", "99.0")])
    lone = snapshot(installed(("libc6", "1.0")), keyrings={"extra.gpg": keys["extra"].public},
                    sources={"extra.list": _extra("extra.gpg")})    # no official source: its set holds libc6 99
    both = _with_extra(installed(("libc6", "1.0")), keys["extra"])
    union = []
    for snap in (lone, both):
        assert box.refresh(snap) == []
        union += box.candidates(snap, set())

    set_dir = freeze(tmp_path, web, union)

    assert names(box.plan(both, set_dir, set(), []).install) == {"libc6": ("1.0", "2.0")}


def test_extra_sources_wait_while_an_official_one_fails(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(DEBIAN, keys["stranger"], [make_deb("libc6", "2.0")], suite="broken")
    web.publish(EXTRA, keys["extra"], [make_deb("libc6", "99.0")])
    snap = _with_extra(installed(("libc6", "1.0"), ("tool", "1.0")), keys["extra"])
    snap.sources["more.sources"] = deb822(DEBIAN, suite="broken")

    assert len(box.refresh(snap)) == 1

    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}


@pytest.mark.parametrize("damage", ["gone", "changed"])
def test_a_bad_extra_file_is_dropped_and_the_set_closes(tmp_path, web, make_deb, keys, box, damage):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0", depends="addonlib"), make_deb("addonlib", "1.0")])
    snap = _with_extra(installed(("tool", "1.0"), ("addon", "1.0")), keys["extra"])
    box.refresh(snap)
    found = box.candidates(snap, set())
    url = next(c.url for c in found if c.name == "addonlib")
    if damage == "gone":
        del web.files[url]
    else:
        web.files[url] = b"something else"

    dropped = pk.freeze(found, str(tmp_path / "pool"), str(tmp_path / "set"), web.fetch)

    assert [name for name, _ in dropped] == ["addonlib"] and dropped[0][1]
    plan = box.plan(snap, str(tmp_path / "set"), set(), [])
    assert names(plan.install) == {"tool": ("1.0", "2.0")} and plan.blocked is None


def test_fetch_gets_the_size_of_the_file(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    found = box.candidates(snap, set())
    asked = []

    def fetch(url, path, max_bytes):
        asked.append(max_bytes)
        web.fetch(url, path, max_bytes)

    assert pk.freeze(found, str(tmp_path / "pool"), str(tmp_path / "set"), fetch) == []
    assert asked == [found[0].size]


def test_a_satellite_newer_than_the_set_is_not_downgraded(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    old = snapshot(installed(("tool", "1.0")))
    box.refresh(old)
    set_dir = freeze(tmp_path, web, box.candidates(old, set()))

    plan = box.plan(snapshot(installed(("tool", "3.0"))), set_dir, set(), ["tool"])

    assert (plan.install, plan.remove, plan.blocked) == ([], [], None)


# --- failures are not "nothing to do" -----------------------------------------------------------------------------

def test_nothing_to_install_is_an_empty_list(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "2.0")))
    box.refresh(snap)

    assert box.candidates(snap, set()) == []


def test_candidates_without_a_refresh_is_an_error(box):
    with pytest.raises(pk.AptError, match="refresh"):
        box.candidates(snapshot(installed(("tool", "1.0"))), set())


def _fail_on(box, word, how):
    def run(cmd, timeout):
        if word not in cmd:
            return _plain(cmd, timeout)
        if how == "timeout":
            raise subprocess.TimeoutExpired(cmd, timeout)
        if how == "killed":
            return subprocess.CompletedProcess(cmd, -9, "", "")
        return subprocess.CompletedProcess(cmd, 0, "Inst ghost (1.0 stable [arm64])\n" if word == "-s" else "", "")
    box.run = run


@pytest.mark.parametrize("word, how", [("-s", "timeout"), ("-s", "killed"), ("--print-uris", "killed"),
                                       ("--print-uris", "empty"), ("-s", "unknown package")])
def test_a_failing_apt_raises(web, make_deb, keys, box, word, how):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    _fail_on(box, word, how)

    with pytest.raises(pk.AptError):
        box.candidates(snap, set(), ["tool"])


def test_a_killed_plan_raises_and_is_not_blocked(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    set_dir = freeze(tmp_path, web, box.candidates(snap, set()))
    _fail_on(box, "-s", "killed")

    with pytest.raises(pk.AptError):
        box.plan(snap, set_dir, set(), [])


@pytest.mark.parametrize("value", ["no", "false", "0", "Off"])
def test_a_source_that_is_not_enabled_is_skipped(box, value):
    snap = snapshot(installed(), sources={"a.sources": deb822(DEBIAN) + f"Enabled: {value}\n"})

    assert box._sources(snap)[:2] == ([], [])


def test_two_runs_on_one_box_do_not_disturb_each_other(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    again = pk.AptBox(box.root, run=_plain, debian_keyring=box.keyrings["debian"])
    failures = []

    def work(one):
        try:
            for _ in range(3):
                assert one.refresh(snap) == []
                assert names(one.candidates(snap, set())) == {"tool": ("1.0", "2.0")}
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=work, args=(one,)) for one in (box, again)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []


def test_old_keys_are_removed_with_the_old_boxes(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0")])
    box.refresh(_with_extra(installed(), keys["extra"]))
    folders = [tmp_path / "box/keys", tmp_path / "box/boxes"]
    old = time.time() - 30 * 24 * 3600
    before = [p for folder in folders for p in folder.iterdir()]
    for path in before:
        os.utime(path, (old, old))

    box.refresh(snapshot(installed()))

    assert not any(p.exists() for p in before)


def test_security_label_counts_only_from_an_official_archive(web, make_deb, keys, box):
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0")], label="Debian-Security")
    snap = _with_extra(installed(("addon", "1.0")), keys["extra"])
    web.publish(DEBIAN, keys["vm"], [])
    box.refresh(snap)

    found = box.candidates(snap, set())

    assert "Debian-Security" in found[0].origin and found[0].security is False


def test_keyrings_with_one_file_name_in_two_folders(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [])
    web.publish(EXTRA, keys["extra"], [make_deb("one", "2.0")])
    web.publish(f"{EXTRA}-two", keys["stranger"], [make_deb("two", "2.0")])
    snap = snapshot(installed(("one", "1.0"), ("two", "1.0")),
                    keyrings={"/etc/apt/keyrings/k.gpg": keys["extra"].public,
                              "/usr/share/keyrings/k.gpg": keys["stranger"].public},
                    sources={"debian.sources": deb822(DEBIAN),
                             "a.list": f"deb [signed-by=/etc/apt/keyrings/k.gpg] {EXTRA} stable main\n",
                             "b.list": f"deb [signed-by=/usr/share/keyrings/k.gpg] {EXTRA}-two stable main\n"})

    assert box.refresh(snap) == []
    assert names(box.candidates(snap, set())) == {"one": ("1.0", "2.0"), "two": ("1.0", "2.0")}


def test_wrong_hash_is_refused(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    found = box.candidates(snap, set())
    web.files[found[0].url] = b"x" * found[0].size   # an official file

    with pytest.raises(pk.PoolError):
        freeze(tmp_path, web, found)

    assert not (tmp_path / "set/Packages").exists()
    assert list((tmp_path / "pool").iterdir()) == []


# --- sources and keys ---------------------------------------------------------------------------------------------

def test_official_source_uses_the_keyring_of_the_vm(web, make_deb, keys, box):
    sent = {"debian-archive-keyring.gpg": keys["stranger"].public}
    snap = snapshot(installed(("tool", "1.0")), keyrings=sent)
    web.publish(DEBIAN, keys["stranger"], [make_deb("tool", "6.0")])

    assert len(box.refresh(snap)) == 1
    with pytest.raises(pk.AptError):
        box.candidates(snap, set())

    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    assert box.refresh(snap) == []
    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}


def test_source_with_a_wrong_signature_closes_nothing(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    assert box.refresh(snap) == []

    web.publish(DEBIAN, keys["stranger"], [make_deb("tool", "3.0")])
    errors = box.refresh(snap)

    assert len(errors) == 1 and errors[0].startswith(f"{DEBIAN} stable: ")
    with pytest.raises(pk.AptError):   # not even the index that was verified before
        box.candidates(snap, set())


@pytest.mark.parametrize("extra, key_names", [
    (f"deb [signed-by=/k/extra.gpg] {EXTRA} stable main\n", ["extra.gpg"]),     # nothing there: 404
    (f"deb [trusted=yes] {EXTRA} stable main\n", []),                           # no key: trusted=yes is ignored
    ("deb [signed-by=/k/extra.gpg] file:/tmp stable main\n", ["extra.gpg"]),   # only http and https
    ("deb [signed-by=/k/gone.gpg] http://extra.example.invalid/x stable main\n", []),
    ("this is not a source\n", []),
])
def test_failing_extra_source_does_not_stop_the_official_ones(web, make_deb, keys, box, extra, key_names):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")), keyrings={n: keys["extra"].public for n in key_names},
                    sources={"debian.sources": deb822(DEBIAN), "extra.list": extra})

    errors = box.refresh(snap)

    assert len(errors) == 1
    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}


def test_key_written_inside_a_source_file(web, make_deb, keys, box):
    armored = _armor("PUBLIC KEY BLOCK", keys["extra"].public).decode()
    inline = "".join(f" {line or '.'}\n" for line in armored.splitlines())
    web.publish(EXTRA, keys["extra"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")), sources={
        "extra.sources": f"# comment\nTypes: deb\nURIs: {EXTRA}\nSuites: stable\nComponents: main\nSigned-By:\n{inline}"
                         f"\nEnabled: no\nTypes: deb\nURIs: {DEBIAN}\nSuites: stable\nComponents: main\n"})

    assert box.refresh(snap) == []
    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}


# --- snapshot -----------------------------------------------------------------------------------------------------

def _wire(**changes):
    doc = {"status": installed(("tool", "1.0")), "extended_states": "", "sources": {"debian.sources": deb822(DEBIAN)},
           "keyrings": {"extra.gpg": base64.b64encode(b"key").decode()}, "files": ["helper-1.0", "vendor"]}
    doc.update(changes)
    return gzip.compress(json.dumps(doc).encode())


def test_snapshot_from_the_wire():
    snap = pk.snapshot_from_wire(_wire())

    assert snap.keyrings == {"extra.gpg": b"key"}
    assert snap.files == ["helper-1.0", "vendor"]
    assert "Package: tool" in snap.status


@pytest.mark.parametrize("changes", [
    {"sources": {"../debian.sources": ""}}, {"keyrings": {"/etc/../key.gpg": ""}}, {"keyrings": {"a/./k": ""}},
])
def test_snapshot_with_a_path_in_a_name_is_refused(changes):
    with pytest.raises(ValueError):
        pk.snapshot_from_wire(_wire(**changes))


def test_snapshot_drops_file_names_that_are_not_names():
    wire = _wire(files=["ok", "../etc", "..", "a/b", "x\n", "with space", 5, "\ud800"])

    assert pk.snapshot_from_wire(wire).files == ["ok"]


@pytest.mark.parametrize("raw", [b"not gzip", gzip.compress(b"[]"), gzip.compress(b"{}"),
                                 gzip.compress(b"[" * 100000), _wire(status="\ud800"),
                                 _wire(sources={"a.list": "\udfff"})])
def test_snapshot_that_is_not_one_is_refused(raw):
    with pytest.raises(ValueError):
        pk.snapshot_from_wire(raw)


def test_snapshot_that_opens_too_large_is_refused():
    with pytest.raises(ValueError, match="open"):
        pk.snapshot_from_wire(_wire(status="x" * (16 * 1024 * 1024)))
    with pytest.raises(ValueError, match="packed"):
        pk.snapshot_from_wire(b"x" * (4 * 1024 * 1024 + 1))


# --- audit --------------------------------------------------------------------------------------------------------

def test_audit_separates_by_hand_undeclared_and_missing():
    snap = snapshot(installed(("declared", "1"), ("by-hand", "1"), ("pulled-in", "1"), ("owner", "1")),
                    files=["sendspin-cli", "friday", "owner", "stray"],
                    extended="Package: pulled-in\nArchitecture: arm64\nAuto-Installed: 1\n\n")

    result = pk.audit(snap, ["declared", "not-there"],
                      ["/usr/local/bin/sendspin-cli", "/opt/friday/current/program/vendor/xvf_host.py"], {"owner"})

    assert result == {"undeclared": ["stray"], "by_hand": ["by-hand"], "missing": ["not-there"]}


def test_audit_does_not_list_the_base_system():
    snap = snapshot(installed(("base-one", "1"), ("base-two", "1"))
                    + "Package: removed\nStatus: deinstall ok config-files\nArchitecture: arm64\nVersion: 1\n\n")

    assert pk.audit(snap, [], [], {"base-one", "base-two"}) == {"undeclared": [], "by_hand": [], "missing": []}


# --- limits -------------------------------------------------------------------------------------------------------

def test_work_runs_in_a_limited_unit(monkeypatch):
    seen = []
    monkeypatch.setattr(pk.subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw)))

    pk.run_limited(["apt-get", "update"], 60)

    cmd, kw = seen[0]
    assert cmd[0] == "systemd-run" and cmd[-2:] == ["apt-get", "update"]
    for flag in ("--wait", "--pipe", "--collect", "CPUQuota=100%", "MemoryMax=2G", "Nice=19",
                 "IOSchedulingClass=idle", "RuntimeMaxSec=60"):
        assert flag in cmd
    assert kw["timeout"] > 60


def test_flat_extra_source(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [])
    deb = make_deb("addon", "2.0")
    control = subprocess.run(["dpkg-deb", "-f", str(deb)], capture_output=True, text=True, check=True).stdout
    data = deb.read_bytes()
    index = f"{control}Filename: {deb.name}\nSize: {len(data)}\nSHA256: {hashlib.sha256(data).hexdigest()}\n".encode()
    release = (f"Date: {time.strftime('%a, %d %b %Y %H:%M:%S UTC', time.gmtime())}\n"
               f"SHA256:\n {hashlib.sha256(index).hexdigest()} {len(index)} Packages\n").encode()
    web.files.update({f"{EXTRA}/{deb.name}": data, f"{EXTRA}/Packages": index, f"{EXTRA}/Release": release,
                      f"{EXTRA}/Release.gpg": keys["extra"].sign(release)})
    snap = snapshot(installed(("addon", "1.0")), keyrings={"extra.gpg": keys["extra"].public},
                    sources={"debian.sources": deb822(DEBIAN), "a.list": f"deb [signed-by=/k/extra.gpg] {EXTRA} ./\n"})
    assert box.refresh(snap) == []

    found = box.candidates(snap, set())

    assert names(found) == {"addon": ("1.0", "2.0")}
    assert names(box.plan(snap, freeze(tmp_path, web, found), set(), []).install) == names(found)


def test_an_extra_record_without_sha256_is_left_out(tmp_path, web, make_deb, keys, box, caplog):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0")], sha256=False)
    snap = _with_extra(installed(("tool", "1.0"), ("addon", "1.0")), keys["extra"])
    assert box.refresh(snap) == []

    found = box.candidates(snap, set())

    assert names(found) == {"tool": ("1.0", "2.0")}
    assert [r.getMessage() for r in caplog.records if "addon" in r.getMessage()] == [
        "addon 2.0 of an extra source left out: no address, size or sha256 for its file"]
    assert names(box.plan(snap, freeze(tmp_path, web, found), set(), []).install) == {"tool": ("1.0", "2.0")}


def test_an_official_record_without_sha256_raises(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")], sha256=False)
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)

    with pytest.raises(pk.AptError, match="sha256"):
        box.candidates(snap, set())


def test_package_lists_are_kept_as_plain_files(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    seen = []

    def run(cmd, timeout):
        with open(cmd[1].removeprefix("APT_CONFIG="), encoding="utf-8") as f:
            seen.append(f.read())
        return _plain(cmd, timeout)

    box.run = run
    box.refresh(snapshot(installed()))

    assert seen and all('Acquire::GzipIndexes "false";' in conf for conf in seen)


def _lose_lists(box, host):
    """Before apt is asked for its index files, the list of one host is gone."""
    def run(cmd, timeout):
        if "indextargets" in cmd:
            for path in glob.glob(f"{box.root}/boxes/*/lists/{host}*_Packages*"):
                os.remove(path)
        return _plain(cmd, timeout)
    box.run = run


def test_an_official_index_without_a_list_file_raises(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    _lose_lists(box, "deb.debian.org")

    with pytest.raises(pk.AptError, match="list"):
        box.refresh(snap)
    with pytest.raises(pk.AptError):   # and nothing is left to answer from
        box.candidates(snap, set())


def test_an_empty_official_index_does_not_raise(web, keys, box):
    web.publish(DEBIAN, keys["vm"], [])   # as contrib or non-free of a real -updates suite: apt keeps no file
    snap = snapshot(installed(("tool", "1.0")))

    assert box.refresh(snap) == []
    assert box.candidates(snap, set()) == []


def test_an_extra_index_without_a_list_file_does_not_raise(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0")])
    snap = _with_extra(installed(("tool", "1.0"), ("addon", "1.0")), keys["extra"])
    _lose_lists(box, "extra.example.invalid")

    assert box.refresh(snap) == []


def test_extra_records_wait_in_the_plan_while_an_official_source_fails(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    other = make_deb("other", "2.0")
    web.publish(DEBIAN, keys["vm"], [other], suite="second")
    web.publish(EXTRA, keys["extra"], [make_deb("addon", "2.0")])
    snap = _with_extra(installed(("tool", "1.0"), ("other", "1.0"), ("addon", "1.0")), keys["extra"])
    snap.sources["more.sources"] = deb822(DEBIAN, suite="second")
    assert box.refresh(snap) == []
    set_dir = freeze(tmp_path, web, box.candidates(snap, set()))
    assert "addon" in names(box.plan(snap, set_dir, set(), []).install)

    web.publish(DEBIAN, keys["stranger"], [other], suite="second")
    assert len(box.refresh(snap)) == 1

    assert "addon" not in names(box.plan(snap, set_dir, set(), []).install)
    assert "tool" in names(box.plan(snap, set_dir, set(), []).install)


def test_one_official_source_on_http_and_https_is_one_source(web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")), sources={
        "a.sources": deb822(DEBIAN), "b.list": f"deb {DEBIAN.replace('http:', 'https:')} stable main\n"})

    assert box.refresh(snap) == []
    assert names(box.candidates(snap, set())) == {"tool": ("1.0", "2.0")}
