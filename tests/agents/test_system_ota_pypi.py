"""PyPI, OSV and uv for the System OTA. The index pages are invented, and uv is false: test_system_ota_python_box.py has
the choices with the real one."""
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from friday_server_agent.system_ota import flaws as fl
from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import pypi
from tests.agents.local_pypi import DAY, LocalPyPI, Missing, iso

NOW = datetime(2026, 6, 30, 12, tzinfo=timezone.utc).timestamp()
SHA = "a" * 64


def test_the_file_that_dependabot_reads_has_the_uv_of_the_lock():
    """The uv of requirements_test.lock is another one: Home Assistant asks for exactly that version."""
    server = Path(__file__).resolve().parents[2] / "agents" / "server"
    seen = (server / "requirements-ota.txt").read_text(encoding="utf-8").split()
    assert len(seen) == 1 and seen[0] in (server / "requirements.lock").read_text(encoding="utf-8").split()


class Web:
    def __init__(self, pages):
        self.pages, self.calls = dict(pages), []

    def __call__(self, url):
        self.calls.append(url)
        page = self.pages.get(url, Missing())
        if isinstance(page, Exception):
            raise page
        return json.dumps(page).encode()


def project(name, *files):
    """files: (version, age in days, yanked, tag, Python it needs), the last three optional."""
    releases = {}
    for version, age, *rest in files:
        yanked, tag, python = [*rest, *(False, "py3-none-any", None)[len(rest):]]
        releases.setdefault(version, []).append(
            {"filename": f"{name}-{version}-{tag}.whl" if tag else f"{name}-{version}.tar.gz",
             "upload_time_iso_8601": iso(NOW - age * DAY), "yanked": yanked, "requires_python": python})
    return {f"https://pypi.org/pypi/{name}/json": {"releases": releases}}


def release(name, version, requires=(), vulns=()):
    return {f"https://pypi.org/pypi/{name}/{version}/json": {"info": {"requires_dist": list(requires)},
                                                            "vulnerabilities": list(vulns)}}


def wheel(name, version, tags, age=100, host=pypi.FILES, file_version=None):
    return (f'{{ url = "{host}{name}-{file_version or version}-{tags}.whl", upload-time = {iso(NOW - age * DAY)}, '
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

def resolve(floor, fixed=(), target=pypi.SATELLITE, **options):
    return pypi.resolve(floor, set(fixed), target, NOW, cache="/uv-cache", **options)


def test_the_command_has_the_rules_of_the_house():
    uv = Uv(lock(("idna", "3.2", [wheel("idna", "3.2", "py3-none-any", age=1)])))
    got = resolve({"idna": "3.2", "numpy": "2.0", "aiohttp": "3.0"}, {"numpy"}, cutoffs={"idna": NOW - DAY + 1},
                  without={"our-own"}, run=uv)

    assert got["idna"].version == "3.2" and got["idna"].size == 10
    assert uv.input[:3] == ["idna==3.2", "numpy==2.0", "aiohttp>=3.0"]        # a time of its own is always exact
    assert uv.overrides.splitlines() == ["tflite-runtime ; sys_platform == 'never'", "our-own ; sys_platform == 'never'"]
    at = {uv.cmd[i]: uv.cmd[i + 1] for i in range(len(uv.cmd) - 1)}
    assert at["--exclude-newer"] == iso(NOW - 7 * DAY)
    assert at["--exclude-newer-package"] == f"idna={iso(NOW - DAY + 1)}"
    assert at["--prerelease"] == "explicit" and at["--only-binary"] == ":all:" and "--no-binary" not in uv.cmd
    assert at["--python-platform"] == "aarch64-manylinux_2_40" and at["--python-version"] == "3.13"
    assert at["--cache-dir"] == "/uv-cache"             # not the home of root


def test_only_the_server_builds_and_only_the_version_it_has():
    uv = Uv('[[packages]]\nname = "docopt"\nversion = "0.6.2"\nsdist = '
            + wheel("docopt", "0.6.2", "x").replace("-x.whl", ".tar.gz"))
    assert resolve({"docopt": "0.6.2"}, target=pypi.SERVER, run=uv)["docopt"].url.endswith("docopt-0.6.2.tar.gz")
    assert uv.input[0] == "docopt==0.6.2" and uv.cmd[uv.cmd.index("--no-binary") + 1] == "docopt"

    uv = Uv(lock(("idna", "3.1", [wheel("idna", "3.1", "py3-none-any")])))
    resolve({"idna": "3.1"}, target=pypi.SERVER, run=uv)
    assert "--no-binary" not in uv.cmd                  # a new dependency does not run its setup here


def test_the_wheel_fits_the_machine():
    """Of several wheels, the first in the tag order of the target."""
    tags = ["py3-none-any", "cp313-cp313-manylinux_2_28_x86_64", "cp313-cp313-manylinux_2_17_aarch64",
            "cp313-cp313-manylinux_2_28_aarch64", "cp313-cp313-musllinux_1_2_aarch64"]
    uv = Uv(lock(("numpy", "2.0", [wheel("numpy", "2.0", t) for t in tags])))

    got = resolve({"numpy": "1.0"}, run=uv)

    assert got["numpy"].url.endswith("cp313-cp313-manylinux_2_28_aarch64.whl")
    assert got["numpy"].sha256 == hashlib.sha256(tags[3].encode()).hexdigest()
    assert resolve({"numpy": "1.0"}, target=pypi.SERVER, run=uv)["numpy"].url.endswith("2_28_x86_64.whl")


@pytest.mark.parametrize("bad", [
    {"host": "https://files.example/"}, {"host": "http://files.pythonhosted.org/"},
    {"host": "https://files.pythonhosted.org.example/"}, {"file_version": "1.9"}, {"age": 6}])
def test_a_file_from_elsewhere_of_another_version_or_too_young_is_an_error(bad):
    """The answer of uv is not trusted for what matters most."""
    with pytest.raises(pypi.ResolveError):
        resolve({"idna": "1.0"}, run=Uv(lock(("idna", "2.0", [wheel("idna", "2.0", "py3-none-any", **bad)]))))
    with pytest.raises(pypi.ResolveError):
        resolve({"idna": "1.0"}, run=Uv(lock(("idna", "2.0", [wheel("other", "2.0", "py3-none-any")]))))


def test_no_answer_of_uv_is_an_error():
    with pytest.raises(pypi.ResolveError, match="no route") as err:
        resolve({"idna": "1.0"}, run=Uv(code=2, error="error: no route to the index"))
    assert isinstance(err.value, pk.AptError)

    def stopped(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    with pytest.raises(pypi.ResolveError):
        resolve({"idna": "1.0"}, run=stopped)


# --- the index -------------------------------------------------------------------------------------------------------

def test_newest_is_final_not_yanked_a_week_old_and_for_this_machine(tmp_path):
    web = Web(project("idna", ("1.0", 30), ("1.1", 9), ("1.2", 8, True), ("1.3rc1", 9), ("1.4", 2),
                      ("1.5", 9, False, "cp313-cp313-manylinux_2_28_x86_64"), ("1.6", 9, False, "py3-none-any", ">=3.14"),
                      ("1.7", 9, False, None), ("bad version", 9)))
    index = pypi.Index(web, str(tmp_path))

    assert index.newest("idna", NOW, pypi.SATELLITE) == "1.1"
    assert index.newest("idna", NOW, pypi.SATELLITE, pre=True) == "1.3rc1"
    assert index.newest("idna", NOW, pypi.SERVER) == "1.5"
    assert index.newest("Idna", NOW, pypi.SATELLITE) == "1.1" and len(web.calls) == 1    # kept; one name for both
    assert index.newest("nothing-here", NOW, pypi.SATELLITE) is None
    assert index.newest("nothing-here", NOW, pypi.SATELLITE) is None and len(web.calls) == 2


def test_a_version_came_out_with_its_first_file_for_the_machine(tmp_path):
    arm = "cp313-cp313-manylinux_2_28_aarch64"
    index = pypi.Index(Web(project("numpy", ("2.0", 30, False, "cp313-cp313-win_amd64"), ("2.0", 5, False, arm),
                                   ("2.0", 1), ("1.0", 40, True, arm), ("1.0", 3))), str(tmp_path))

    assert index.releases("numpy", pypi.SATELLITE) == {
        Version("1.0"): (NOW - 3 * DAY, False), Version("2.0"): (NOW - 5 * DAY, False)}


def test_requires_of_the_target_with_the_declared_overrides(tmp_path):
    web = Web(release("waker", "2.0", ["numpy>=1", "tflite-runtime<3; platform_system == 'Linux'",
                                       "pywin32; sys_platform == 'win32'", "extra-lib; extra == 'full'",
                                       "arm-lib; platform_machine == 'aarch64'"]))
    index = pypi.Index(web, str(tmp_path))

    assert [r.name for r in index.requires("waker", "2.0", pypi.SATELLITE)] == ["numpy", "arm-lib"]
    assert [r.name for r in index.requires("waker", "2.0", pypi.SERVER)] == ["numpy"]
    assert [r.name for r in index.requires("waker", "2.0", pypi.SERVER, "full")] == ["extra-lib"]
    assert str(index.requires("waker", "2.0", pypi.SERVER)[0]) == str(Requirement("numpy>=1"))


def test_an_index_that_does_not_answer_keeps_what_it_knew(tmp_path, monkeypatch):
    web = Web(project("idna", ("1.0", 30)))
    index = pypi.Index(web, str(tmp_path))
    assert index.newest("idna", NOW, pypi.SATELLITE) == "1.0"

    monkeypatch.setattr(pypi, "INDEX_TTL_S", 0)
    web.pages = {url: OSError("down") for url in web.pages}
    assert index.newest("idna", NOW, pypi.SATELLITE) == "1.0"
    with pytest.raises(pypi.ResolveError):
        pypi.Index(web, str(tmp_path / "new")).newest("idna", NOW, pypi.SATELLITE)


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
    flaws = pypi.PythonFlaws(flaw_web(), str(tmp_path))

    def fixes(*versions):
        return flaws.fixes({"lib": "1.0", "other": "1.0"}, lambda name: list(versions))

    assert fixes("1.0", "1.5", "1.7", "1.8") == {"lib": "1.7"}
    assert fixes("1.0", "1.5", "1.7rc1", "1.8") == {"lib": "1.8"}           # 1.7 is not there for this machine
    assert fixes("1.0", "1.5") == {}
    assert flaws.left("lib", "1.0", "1.0") and flaws.left("lib", "1.0", "1.7") is False
    assert flaws.unread({"lib": "1.0", "other": "1.0"}) == []


def test_no_answer_about_a_version_is_no_fix_and_no_other_one_takes_its_place(tmp_path):
    web = flaw_web()
    web.pages["https://pypi.org/pypi/lib/1.7/json"] = OSError("down")
    flaws = pypi.PythonFlaws(web, str(tmp_path))

    assert flaws.fixes({"lib": "1.0"}, lambda name: ["1.7", "1.8"]) == {"lib": None}
    assert flaws.unread({"lib": "1.7", "other": "1.0"}) == ["lib"]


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


# --- the server, with the real uv --------------------------------------------------------------------------------------

@pytest.mark.skipif(not shutil.which("uv"), reason="uv is not installed")
def test_the_server_has_the_same_rules_and_keeps_what_has_only_source(tmp_path, monkeypatch):
    shop = LocalPyPI(NOW)
    monkeypatch.setattr(pypi, "FILES", shop.url)
    try:
        for version in ("1.0", "1.1"):
            shop.publish("user", version, "docopt")
        shop.publish("user", "1.2", "docopt>=0.6.3")
        shop.publish("docopt", "0.6.2", tag=None)
        shop.publish("docopt", "0.6.3", tag=None)
        shop.flaw("docopt", ["0.6.2"], "0.6.3")
        choice = pypi.choose({"user": "1.0", "docopt": "0.6.2"}, set(), shop.index(tmp_path / "index"),
                             shop.flaws(tmp_path / "flaws"), pypi.SERVER, NOW, cache=str(tmp_path / "uv"), run=shop.run)
    finally:
        shop.close()

    assert {n: w.version for n, w in choice.wheels.items()} == {"user": "1.1", "docopt": "0.6.2"}
