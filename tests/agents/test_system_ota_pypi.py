"""PyPI, OSV and uv for the System OTA. The index pages are invented; only the last test runs the real `uv`, against an
index served from this process."""
import hashlib
import io
import json
import shutil
import subprocess
import threading
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from friday_server_agent.system_ota import flaws as fl
from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import pypi

NOW = datetime(2026, 6, 30, 12, tzinfo=timezone.utc).timestamp()
DAY = 86400
SHA = "a" * 64


def test_the_file_that_dependabot_reads_has_the_uv_of_the_lock():
    server = Path(__file__).resolve().parents[2] / "agents" / "server"
    seen = (server / "requirements-ota.txt").read_text(encoding="utf-8").split()
    assert len(seen) == 1 and seen[0] in (server / "requirements.lock").read_text(encoding="utf-8").split()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Missing(OSError):
    code = 404


class Web:
    def __init__(self, pages):
        self.pages, self.calls = dict(pages), []

    def __call__(self, url):
        self.calls.append(url)
        page = self.pages.get(url, Missing())
        if isinstance(page, Exception):
            raise page
        return json.dumps(page).encode()


def project(name, **versions):
    """versions: "1.0" -> (age in days, yanked)."""
    return {f"https://pypi.org/pypi/{name}/json": {"releases": {
        v: [{"upload_time_iso_8601": iso(NOW - age * DAY), "yanked": yanked}] for v, (age, yanked) in versions.items()}}}


def release(name, version, requires=(), vulns=()):
    return {f"https://pypi.org/pypi/{name}/{version}/json": {"info": {"requires_dist": list(requires)},
                                                            "vulnerabilities": list(vulns)}}


def wheel(name, version, tags):
    return (f'{{ url = "https://files.example/{name}-{version}-{tags}.whl", upload-time = 2026-01-01T00:00:00Z, '
            f'size = 10, hashes = {{ sha256 = "{hashlib.sha256(tags.encode()).hexdigest()}" }} }}')


class Uv:
    """A false uv: writes `lock` where -o says and keeps the command and the input files."""

    def __init__(self, lock="", code=0, error=""):
        self.lock, self.code, self.error = lock, code, error

    def __call__(self, cmd, timeout):
        self.cmd = cmd
        with open(cmd[cmd.index("compile") + 1], encoding="utf-8") as f:
            self.input = f.read().split("\n")
        with open(cmd[cmd.index("--override") + 1], encoding="utf-8") as f:
            self.overrides = f.read()
        with open(cmd[cmd.index("-o") + 1], "w", encoding="utf-8") as f:
            f.write(self.lock)
        return subprocess.CompletedProcess(cmd, self.code, "", self.error)


def lock(*packages):
    return 'lock-version = "1.0"\n' + "".join(
        f'[[packages]]\nname = "{name}"\nversion = "{version}"\nwheels = [{", ".join(wheels)}]\n'
        for name, version, wheels in packages)


# --- resolve ---------------------------------------------------------------------------------------------------------

def test_the_command_has_the_rules_of_the_house():
    uv = Uv(lock(("idna", "3.2", [wheel("idna", "3.2", "py3-none-any")])))
    got = pypi.resolve({"idna": "3.1", "numpy": "2.0"}, {"numpy"}, pypi.SATELLITE, NOW, urgent={"idna"}, run=uv)

    assert got["idna"].version == "3.2" and got["idna"].size == 10
    assert uv.input[:2] == ["idna>=3.1", "numpy==2.0"]
    assert 'tflite-runtime ; sys_platform == \'never\'' in uv.overrides
    at = {uv.cmd[i]: uv.cmd[i + 1] for i in range(len(uv.cmd) - 1)}
    assert at["--exclude-newer"] == iso(NOW - 7 * DAY)
    assert at["--exclude-newer-package"] == f"idna={iso(NOW)}"
    assert at["--prerelease"] == "explicit" and at["--only-binary"] == ":all:" and at["--no-binary"] == "docopt"
    assert at["--python-platform"] == "aarch64-manylinux_2_40" and at["--python-version"] == "3.13"


def test_the_wheel_fits_the_machine():
    """Of several wheels, the first in the tag order of the target."""
    tags = ["py3-none-any", "cp313-cp313-manylinux_2_28_x86_64", "cp313-cp313-manylinux_2_17_aarch64",
            "cp313-cp313-manylinux_2_28_aarch64", "cp313-cp313-musllinux_1_2_aarch64"]
    uv = Uv(lock(("numpy", "2.0", [wheel("numpy", "2.0", t) for t in tags])))

    got = pypi.resolve({"numpy": "1.0"}, set(), pypi.SATELLITE, NOW, run=uv)

    assert got["numpy"].url.endswith("cp313-cp313-manylinux_2_28_aarch64.whl")
    assert got["numpy"].sha256 == hashlib.sha256(tags[3].encode()).hexdigest()
    assert pypi.resolve({"numpy": "1.0"}, set(), pypi.SERVER, NOW, run=uv)["numpy"].url.endswith("2_28_x86_64.whl")


def test_no_answer_of_uv_is_an_error():
    with pytest.raises(pypi.ResolveError, match="no route") as err:
        pypi.resolve({"idna": "1.0"}, set(), pypi.SATELLITE, NOW, run=Uv(code=2, error="error: no route to the index"))
    assert isinstance(err.value, pk.AptError)

    def stopped(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    with pytest.raises(pypi.ResolveError):
        pypi.resolve({"idna": "1.0"}, set(), pypi.SATELLITE, NOW, run=stopped)


# --- the index -------------------------------------------------------------------------------------------------------

def test_newest_is_final_not_yanked_and_a_week_old(tmp_path):
    web = Web(project("idna", **{"1.0": (30, False), "1.1": (9, False), "1.2": (8, True), "1.3rc1": (9, False),
                                 "1.4": (2, False)}))
    index = pypi.Index(web, str(tmp_path))

    assert index.newest("idna", NOW) == "1.1"
    assert index.newest("idna", NOW, pre=True) == "1.3rc1"
    assert index.newest("Idna", NOW) == "1.1" and len(web.calls) == 1        # kept, and one name for both spellings
    assert index.newest("nothing-here", NOW) is None


def test_requires_of_the_target_with_the_declared_overrides(tmp_path):
    web = Web(release("waker", "2.0", ["numpy>=1", "tflite-runtime<3; platform_system == 'Linux'",
                                       "pywin32; sys_platform == 'win32'", "extra-lib; extra == 'full'",
                                       "arm-lib; platform_machine == 'aarch64'"]))
    index = pypi.Index(web, str(tmp_path))

    assert [r.name for r in index.requires("waker", "2.0", pypi.SATELLITE)] == ["numpy", "arm-lib"]
    assert [r.name for r in index.requires("waker", "2.0", pypi.SERVER)] == ["numpy"]
    assert str(index.requires("waker", "2.0", pypi.SERVER)[0]) == str(Requirement("numpy>=1"))


def test_an_index_that_does_not_answer_keeps_what_it_knew(tmp_path, monkeypatch):
    web = Web(project("idna", **{"1.0": (30, False)}))
    index = pypi.Index(web, str(tmp_path))
    assert index.newest("idna", NOW) == "1.0"

    monkeypatch.setattr(pypi, "INDEX_TTL_S", 0)
    web.pages = {url: OSError("down") for url in web.pages}
    assert index.newest("idna", NOW) == "1.0"
    with pytest.raises(pypi.ResolveError):
        pypi.Index(web, str(tmp_path / "new")).newest("idna", NOW)


# --- flaws -----------------------------------------------------------------------------------------------------------

SEVERE = {"severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}]}


def vuln(ident, cve, *fixed_in):
    return {"id": ident, "aliases": [cve], "fixed_in": list(fixed_in), "withdrawn": None}


def flaw_web():
    first = vuln("GHSA-aaaa-bbbb-cccc", "CVE-2026-0001", "1.5", "2.0")
    second = vuln("PYSEC-2026-2", "CVE-2026-0002", "1.7")
    unfixed = vuln("GHSA-dddd-eeee-ffff", "CVE-2026-0003")
    return Web({**release("lib", "1.0", vulns=[first, second, unfixed]), **release("lib", "1.7", vulns=[unfixed]),
                fl.KEV_URL: {"vulnerabilities": []}, fl.OSV_URL.format(cve="GHSA-aaaa-bbbb-cccc"): SEVERE})


def test_the_lowest_version_that_ends_the_known_flaws(tmp_path):
    assert pypi.PythonFlaws(flaw_web(), str(tmp_path)).fixes({"lib": "1.0", "other": "1.0"}) == {"lib": "1.7"}


def test_an_update_that_ends_a_flaw_is_security_and_severity_comes_from_osv(tmp_path, monkeypatch):
    monkeypatch.setattr(fl, "MIN_KEV", 0)
    web = flaw_web()
    web.pages["https://pypi.org/pypi/lib/1.8/json"] = OSError("down")
    flaws = pypi.PythonFlaws(web, str(tmp_path))
    flaws.refresh({"lib"})
    update = pk.Candidate("lib", "1.0", "1.7", SHA, 1, "PyPI", False, "", "", source="lib", new_source="1.7",
                          old_source="1.0")

    assert flaws.classify(update) == (True, True, ["CVE-2026-0001", "CVE-2026-0002"])
    update.new_source = "1.8"                  # no answer about the new version: nothing is claimed
    assert flaws.classify(update) == (False, False, [])


# --- the real uv -----------------------------------------------------------------------------------------------------

def built(name, version, requires=()):
    data = io.BytesIO()
    info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                   + "".join(f"Requires-Dist: {r}\n" for r in requires))
        z.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(f"{info}/RECORD", "")
    return data.getvalue()


@pytest.fixture
def local_index():
    """name -> [(version, age in days, yanked, requires)], served as the JSON of the simple API."""
    releases = {"waker": [("1.0", 90, False, ()), ("1.1", 30, False, ("newdep",)), ("1.2", 20, True, ()),
                          ("1.3rc1", 20, False, ()), ("1.4", 2, False, ())],
                "early": [("0.1b1", 60, False, ()), ("0.1b2", 30, False, ())],
                "newdep": [("0.1", 40, False, ("win-only; sys_platform == 'win32'",))]}
    files = {f"{n}-{v}-py3-none-any.whl": built(n, v, req) for n, all_ in releases.items() for v, _, _, req in all_}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parts = self.path.strip("/").split("/")
            if parts[0] == "files":
                body, kind = files[parts[1]], "application/octet-stream"
            elif len(parts) == 2 and parts[1] in releases:
                kind = "application/vnd.pypi.simple.v1+json"
                body = json.dumps({"meta": {"api-version": "1.1"}, "name": parts[1], "files": [
                    {"filename": (name := f"{parts[1]}-{v}-py3-none-any.whl"),
                     "url": f"http://127.0.0.1:{self.server.server_port}/files/{name}",
                     "hashes": {"sha256": hashlib.sha256(files[name]).hexdigest()}, "size": len(files[name]),
                     "upload-time": iso(NOW - age * DAY), "yanked": yanked}
                    for v, age, yanked, _ in releases[parts[1]]]}).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/simple/", files
    server.shutdown()
    server.server_close()


@pytest.mark.skipif(not shutil.which("uv"), reason="uv is not installed")
def test_the_real_uv_keeps_the_rules(local_index, tmp_path):
    """A week of age, no pre-release, nothing yanked, the new dependency of the target only."""
    url, files = local_index

    def run(cmd, timeout):
        return subprocess.run(cmd + ["--default-index", url, "--cache-dir", str(tmp_path)], capture_output=True,
                              text=True, timeout=timeout)

    got = pypi.resolve({"waker": "1.0", "early": "0.1b1"}, set(), pypi.SATELLITE, NOW, run=run)

    assert {n: w.version for n, w in got.items()} == {"waker": "1.1", "newdep": "0.1", "early": "0.1b2"}
    name = "waker-1.1-py3-none-any.whl"
    assert got["waker"].sha256 == hashlib.sha256(files[name]).hexdigest() and got["waker"].size == len(files[name])
    assert pypi.resolve({"waker": "1.0"}, set(), pypi.SATELLITE, NOW, urgent={"waker"}, run=run)["waker"].version == "1.4"
