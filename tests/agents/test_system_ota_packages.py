"""The isolated apt of the VM (spec 2026-12-23 §6, §8.1), with the real apt-get and dpkg-deb of the test container.

Each test builds small signed repositories and serves them through a local HTTP proxy, so the sources name the real
official hosts and nothing leaves the machine.
"""
import base64
import gzip
import hashlib
import http.server
import json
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
                data = files.get(unquote(self.path))   # apt writes + as %2b
                self.send_response(200 if data is not None else 404)
                self.send_header("Content-Length", str(len(data or b"")))
                self.end_headers()
                self.wfile.write(data or b"")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def fetch(self, url, path):
        with open(path, "wb") as f:
            f.write(self.files[unquote(url)])

    def publish(self, base, key, debs, suite="stable", label="Debian"):
        """Writes (or writes again) the repository at `base` with these .deb files, signed by `key`."""
        index = ""
        for deb in debs:
            data = deb.read_bytes()
            control = subprocess.run(["dpkg-deb", "-f", str(deb)], capture_output=True, text=True, check=True).stdout
            self.files[f"{base}/pool/{deb.name}"] = data
            index += (f"{control}Filename: pool/{deb.name}\nSize: {len(data)}\n"
                      f"SHA256: {hashlib.sha256(data).hexdigest()}\n\n")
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
        out = tmp_path / "debs" / f"{name}_{version}_arm64.deb"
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
    assert box.candidates(broken, set()) == []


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


def test_two_versions_of_one_name_and_an_extra_source_stays_with_its_satellite(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    web.publish(EXTRA, keys["extra"], [make_deb("tool", "5.0")], label="Invented")
    plain = snapshot(installed(("tool", "1.0")))
    with_extra = snapshot(installed(("tool", "1.0")), keyrings={"extra.gpg": keys["extra"].public},
                          sources={"debian.sources": deb822(DEBIAN),
                                   "extra.list": f"deb [signed-by=/etc/apt/keyrings/extra.gpg] {EXTRA} stable main\n"})
    assert box.refresh(plain) == []
    assert box.refresh(with_extra) == []
    union = box.candidates(plain, set()) + box.candidates(with_extra, set())

    set_dir = freeze(tmp_path, web, union)

    assert (tmp_path / "set/Packages").read_text().count("Package: tool\n") == 2
    assert names(box.plan(plain, set_dir, set(), []).install) == {"tool": ("1.0", "2.0")}
    assert names(box.plan(with_extra, set_dir, set(), []).install) == {"tool": ("1.0", "5.0")}


def test_wrong_hash_is_refused(tmp_path, web, make_deb, keys, box):
    web.publish(DEBIAN, keys["vm"], [make_deb("tool", "2.0")])
    snap = snapshot(installed(("tool", "1.0")))
    box.refresh(snap)
    found = box.candidates(snap, set())
    web.files[found[0].url] = b"x" * found[0].size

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
    assert box.candidates(snap, set()) == []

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
    assert box.candidates(snap, set()) == []  # not even the index that was verified before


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
    {"files": ["../etc"]}, {"files": [".."]}, {"files": ["a/b"]}, {"files": ["x\n"]},
    {"sources": {"../debian.sources": ""}}, {"keyrings": {"/etc/key.gpg": ""}},
])
def test_snapshot_with_a_path_in_a_name_is_refused(changes):
    with pytest.raises(ValueError):
        pk.snapshot_from_wire(_wire(**changes))


@pytest.mark.parametrize("raw", [b"not gzip", gzip.compress(b"[]"), gzip.compress(b"{}")])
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
