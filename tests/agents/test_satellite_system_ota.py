"""System OTA client of the satellite (spec 2026-12-23 §7, §8.1; plan Task 9)."""

import asyncio
import fcntl
import gzip
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agents" / "satellite"))
sys.path.insert(0, str(ROOT / "agents" / "server"))
from friday_satellite_agent import ota, system_ota  # noqa: E402
from friday_agent_core.ota.constants import RETRY_DELAYS_S  # noqa: E402
from friday_agent_core.system_ota import IDLE_S, parse_report, parse_status  # noqa: E402
from friday_server_agent.system_ota.packages import snapshot_from_wire  # noqa: E402

SAT = "sat-abc123"
FP = "ab" * 32
DEB = b"a debian package"
SHA = hashlib.sha256(DEB).hexdigest()
SET = "2026.01.05"
NEWER = "2026.01.09"
PY_SET = "2026.01.06"
IDLE = {"estado": "parada", "timers": [], "alarme": None, "musica": False, "pendentes": 0, "fila_entregas": 0,
        "ultima_abertura": 100, "update_pendente": False, "palavras_carregadas": ["friday"], "captura_taxa": 1.0,
        "captura_idade_s": 1.0}
SICK = {**IDLE, "captura_taxa": 0.5}


def none_offer(reason="up_to_date", latest=None):
    return {"action": "none", "set": None, "kind": None, "install": [], "remove": [], "reboot": False,
            "manual": False, "not_before": 0, "reason": reason, "latest": latest, "notes": []}


def offer(**kw):
    item = {"name": "libdemo", "version": "2.0", "sha256": SHA, "size": len(DEB),
            "url": f"/v1/system/file/{SHA}?sat_id={SAT}"}
    base = {**none_offer("", SET), "action": "install", "set": SET, "kind": "set", "install": [item],
            "notes": [{"name": "libdemo", "old": "1.0", "new": "2.0", "security": True},
                      {"name": "newdemo", "old": "", "new": "1.0", "security": False}]}
    return {**base, **kw}


class Http:
    def __init__(self, offer_=None):
        self.offer, self.body = offer_ or offer(), DEB
        self.statuses, self.uploads, self.reports, self.downloads = [], [], [], []
        self.libraries = []  # the lists of the Python part
        self.parts = ("packages", "python")  # that the server knows; a server of stage 1 has only the first
        self.damaged: tuple = ()  # parts that raise in the server
        self.refused_uploads = 0
        self.takes_presses = True
        self.down, self.fail_status, self.download_error = False, None, None

    async def post_json(self, url, body, token, fingerprint=None):
        assert fingerprint == FP and token == "tok"
        if self.fail_status:
            raise ota.Failure("report", self.fail_status)
        if self.down:
            raise OSError("down")
        if url.endswith("/v1/system/status"):
            parse_status(body)  # the real contract
            self.statuses.append(body)
            if body.get("install_requested") and self.takes_presses and self.offer["action"] == "install":
                self.offer = {**self.offer, "manual": True}  # the VM keeps a press for the set of that moment
            return self.offer
        assert url.endswith("/v1/system/report")
        parse_report(body)
        if body["part"] not in self.parts:
            raise ota.Failure("report", "http 400")
        if body["part"] in self.damaged:
            raise ota.Failure("report", "http 500")
        self.reports.append(body)
        return {"ok": True}

    async def put_bytes(self, url, data, token, fingerprint=None):
        route = f"/v1/system/packages?sat_id={SAT}"
        assert fingerprint == FP and url.removesuffix("&part=python").endswith(route)
        if self.down:
            raise OSError("down")
        if url.endswith("&part=python"):
            if "python" not in self.parts:
                self.refused_uploads += 1
                raise ota.Failure("upload", "http 400")
            self.libraries.append(json.loads(gzip.decompress(data)))
        else:
            self.uploads.append(snapshot_from_wire(data))

    async def download(self, url, token, dest, fingerprint=None, *, max_bytes=None, pause=0.0):
        self.downloads.append((url, max_bytes, pause))
        if self.download_error:
            raise self.download_error
        Path(dest).write_bytes(self.body)
        return hashlib.sha256(self.body).hexdigest()


class Program:
    def __init__(self, status=None):
        self.st, self.commands = dict(status or IDLE), []

    async def status(self, music=False):
        return None if self.st is None else dict(self.st)

    async def command(self, body):
        self.commands.append(body)
        if body.get("acao") == "update_pending" and self.st is not None:
            self.st["update_pendente"] = body["ligado"]
        if body.get("acao") == "system_error" and self.st is not None:
            self.st["system_error"] = body["on"]
        return {"ok": True}


class Helper:
    def __init__(self, world, suffix=".deb"):
        self.w, self.calls, self.rc, self.during, self.suffix = world, [], {}, {}, suffix

    async def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "prepare":
            plan = json.loads(Path(args[1]).read_text())
            for item in plan["install"]:
                assert (Path(args[2]) / f"{item['sha256']}{self.suffix}").read_bytes() == DEB
        if args[0] in self.during:
            self.during[args[0]]()
        return self.rc.get(args[0], (0, ""))

    def verbs(self):
        return [c[0] for c in self.calls]


class Client(system_ota.SystemOtaClient):
    """A step that asks for another one gets it at once, as in run()."""

    async def step(self):
        self._wake.clear()
        await super().step()
        if self._wake.is_set():
            await super().step()


class World:
    def __init__(self, tmp: Path, offer_=None, status=None):
        self.tmp, self.now = tmp, 5_000.0
        self.http, self.program = Http(offer_), Program(status)
        self.helper, self.py = Helper(self), Helper(self, ".whl")
        self.gaming, self.voice_off, self.stopped, self.free = False, False, False, 10 ** 12
        etc = tmp / "etc"
        etc.mkdir()
        (etc / "ota_token").write_text("tok\n")
        (etc / "ota.json").write_text(json.dumps({"channel": "alpha", "url": "https://vm:8802", "fingerprint": FP}))
        root = tmp / "root"
        for folder in ("var/lib/dpkg", "var/lib/apt", "etc/apt/sources.list.d", "usr/share/keyrings",
                       "usr/local/bin", "usr/local/sbin", "opt"):
            (root / folder).mkdir(parents=True)
        (root / "var/lib/dpkg/status").write_text("Package: libdemo\nStatus: install ok installed\nVersion: 1.0\n")
        (root / "var/lib/apt/extended_states").write_text("")
        self.root = root
        (tmp / "helper").write_text("#")
        (tmp / "boot_id").write_text("boot-1\n")

        async def stopped():
            return self.stopped

        self.ota = ota.OtaClient(SAT, self.program, self.http, self.helper, clock=lambda: self.now,
                                 state_path=str(tmp / "ota-state.json"), result_path=str(tmp / "ota-result.json"),
                                 channel_file=str(etc / "ota.json"), token_file=str(etc / "ota_token"),
                                 current=str(tmp / "current"), program_stopped=stopped,
                                 downloads=str(tmp / "ota-downloads"), helper_path=str(tmp / "helper"))
        self.owned = []
        self.c = self.client()

    def client(self, cls=Client):
        return cls(
            SAT, self.ota, self.helper, streaming=lambda: self.gaming, board="jabra", model="Pi 3",
            clock=lambda: self.now, voice_off=lambda: self.voice_off, state_path=str(self.tmp / "state.json"),
            result_path=str(self.tmp / "result.json"), downloads=str(self.tmp / "downloads"),
            helper_path=str(self.tmp / "helper"), root=str(self.root), boot_id_path=str(self.tmp / "boot_id"),
            owned=lambda paths: {p for p in paths if os.path.basename(p) in self.owned},
            disk_free=lambda path: self.free, python_helper=self.py,
            python_helper_path=str(self.tmp / "py-helper"), python_result_path=str(self.tmp / "py-result.json"))

    def result(self, state, set_number=SET, at=1.0, file="result.json", **kw):
        doc = {"set": set_number, "previous": None, "state": state, "step": "", "error": "", "at": at, **kw}
        (self.tmp / file).write_text(json.dumps(doc))

    def py_result(self, state, set_number=PY_SET, at=1.0, **kw):
        self.result(state, set_number, at, "py-result.json", **kw)

    def python(self, mark=None, release="v1", libraries=("Demo_Lib 1.0",)):
        """A release with its libraries becomes the running one, and the Python helper is there."""
        (self.tmp / "py-helper").write_text("#")
        folder = self.tmp / "releases" / release
        sp = folder / "venv/lib/python3.13/site-packages"
        sp.mkdir(parents=True)
        for line in libraries:
            add_library(sp, *line.split())
        if mark:
            (sp / "friday-system-ota.json").write_text(json.dumps({"set": mark}))
        (self.tmp / "current").unlink(missing_ok=True)
        (self.tmp / "current").symlink_to(folder)
        return folder

    async def idle(self):
        """One poll, 30 min, one more poll."""
        await self.c.step()
        self.now += IDLE_S
        await self.c.step()

    def installs(self):
        return [c for c in self.helper.calls if c[0] == "install"]


def add_library(site_packages, name, version):
    info = site_packages / f"{name}-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")


def py_offer(**kw):
    item = {"name": "demo-lib", "version": "2.0", "sha256": SHA, "size": len(DEB),
            "filename": "demo_lib-2.0-py3-none-any.whl", "url": f"/v1/system/file/{SHA}?sat_id={SAT}"}
    base = offer(part="python", set=PY_SET, latest=PY_SET, install=[item],
                 notes=[{"name": "demo-lib", "old": "1.0", "new": "2.0", "security": False}])
    return {**base, **kw}


# ------------------------------------------------------------------------------------------- safe moment

async def test_it_needs_thirty_minutes_without_use(tmp_path):
    w = World(tmp_path)
    await w.c.step()
    assert w.helper.verbs() == ["prepare"]
    w.now += IDLE_S - 1
    await w.c.step()
    assert not w.installs()
    w.now += 1
    await w.c.step()
    assert w.installs() == [["install", SET]] and w.helper.verbs().count("prepare") == 1
    assert {"acao": "ring", "state": "updating"} in w.program.commands


@pytest.mark.parametrize("busy", [{"estado": "conversa"}, {"estado": "alarme"}, {"musica": True},
                                  {"timers": [{"nome": "x"}]}, {"alarme": "x"}, {"pendentes": 1},
                                  {"fila_entregas": 1}, "gaming"])
async def test_use_blocks_the_automatic_start(tmp_path, busy):
    w = World(tmp_path, status=IDLE if busy == "gaming" else {**IDLE, **busy})
    w.gaming = busy == "gaming"
    await w.idle()
    assert not w.installs()


async def test_a_conversation_between_two_polls_restarts_the_thirty_minutes(tmp_path):
    w = World(tmp_path)
    await w.c.step()
    w.now += IDLE_S
    w.program.st["ultima_abertura"] = 200
    await w.c.step()
    assert not w.installs()
    w.now += IDLE_S
    await w.c.step()
    assert w.installs()


async def test_not_before_is_seconds_from_now_on_our_clock(tmp_path):
    w = World(tmp_path, offer(not_before=600, reason="reminder"))
    await w.idle()
    assert not w.installs()
    w.now += 601
    w.http.offer = offer()
    await w.c.step()
    assert w.installs()


def test_moonlight_is_found_by_its_process_name(tmp_path):
    proc = tmp_path / "proc"
    (proc / "12").mkdir(parents=True)
    (proc / "12" / "comm").write_text("bash\n")
    assert not system_ota.moonlight_running(str(proc))
    (proc / "34").mkdir()
    (proc / "34" / "comm").write_text("moonlight-qt\n")
    assert system_ota.moonlight_running(str(proc))


async def test_the_button_does_not_wait_but_never_cuts_a_conversation(tmp_path):
    w = World(tmp_path, status={**IDLE, "estado": "conversa"})
    assert w.c.request_install() == {"ok": True}
    await w.c.step()
    assert not w.installs() and w.http.statuses[0]["install_requested"] is True
    w.program.st.update(estado="parada", musica=True)
    await w.c.step()
    assert w.installs()


async def test_a_press_with_nothing_to_install_does_not_arm_a_later_set(tmp_path):
    w = World(tmp_path, none_offer("up_to_date", SET))
    w.c.request_install()
    await w.c.step()
    w.http.offer = offer()
    await w.c.step()
    assert not w.installs() and "install_requested" not in w.http.statuses[-1]


async def test_install_asked_on_the_page_is_manual(tmp_path):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    assert w.installs()


async def test_go_back_runs_without_the_thirty_minutes_and_never_in_a_conversation(tmp_path):
    w = World(tmp_path, {**none_offer("owner"), "action": "go_back", "set": SET, "kind": "set", "manual": True},
              {**IDLE, "estado": "conversa", "palavras_carregadas": []})
    w.result("installed")
    await w.c.step()
    assert not w.helper.calls
    w.program.st["estado"] = "parada"  # sick (no wake word) and it still goes back
    await w.c.step()
    assert w.helper.calls == [["go-back"]]
    w.result("went_back", at=2.0, error="go-back")
    await w.c.step()
    assert w.http.reports[-1]["result"] == "went_back" and w.http.reports[-1]["set"] == SET


async def test_an_ota_that_is_ready_goes_first(tmp_path):
    w = World(tmp_path)
    w.ota.ready_to_install = lambda: True
    await w.idle()
    assert not w.installs()


async def test_an_ota_with_finished_tries_does_not_block(tmp_path):
    w = World(tmp_path)
    w.ota.data["attempts"] = {"version": "v0.3.0", "exhausted": True}
    w.ota.latest = "v0.3.0"
    assert w.ota.ready_to_install() is False
    await w.idle()
    assert w.installs()


async def ota_offer(tmp_path, **kw):
    """The OTA alone, with a VM that offers it a release."""
    w = World(tmp_path, status={**IDLE, "musica": True})

    async def get_json(url, params, token, fingerprint=None):
        return {"tag": "v0.3.0", "sha256": "c" * 64, "url": "/x", "auto_install": True, **kw}

    w.http.get_json = get_json
    w.ota.data.update(staged="v0.3.0", staged_sha256="c" * 64)
    await w.ota.step()
    return w


async def test_the_ota_says_when_it_can_install(tmp_path):
    w = await ota_offer(tmp_path)
    assert w.ota.ready_to_install() is True  # only waits for the music to end
    w.ota.data["attempts"] = {"version": "v0.3.0", "failures": 9, "exhausted": True}
    await w.ota.step()
    assert w.ota.ready_to_install() is False


async def test_the_ota_with_auto_install_off_is_not_ready(tmp_path):
    w = await ota_offer(tmp_path, auto_install=False)
    assert w.ota.ready_to_install() is False


async def test_the_ota_waits_while_the_system_installs(tmp_path):
    w = await ota_offer(tmp_path)
    w.program.st["musica"] = False
    w.ota.other_busy = lambda: True
    w.helper.calls.clear()
    await w.ota.step()
    assert not w.helper.calls


async def test_the_system_client_tells_the_ota_that_it_is_busy(tmp_path):
    w = World(tmp_path, offer(manual=True))
    assert w.ota.other_busy() is False
    await w.c.step()
    assert w.ota.other_busy() is True
    w.result("installed")
    await w.c.step()
    assert w.ota.other_busy() is False


async def test_a_sick_satellite_does_not_start(tmp_path):
    w = World(tmp_path, offer(manual=True), {**IDLE, "captura_taxa": 0.5})
    w.c.request_install()
    await w.idle()
    assert not w.installs() and w.http.statuses[-1]["health"] == "microphone not at real time"


@pytest.mark.parametrize("change", [{}, {"palavras_carregadas": []}, {"net_exhausted": True}, {"captura_taxa": None},
                                    {"captura_taxa": 1.2}, {"captura_idade_s": 99}])
def test_health_is_the_rule_of_the_root_helper(change):
    loader = importlib.machinery.SourceFileLoader("sysapply", str(ROOT / "agents/satellite/friday-system-apply"))
    helper = importlib.util.module_from_spec(importlib.util.spec_from_loader("sysapply", loader))
    loader.exec_module(helper)
    st = {**IDLE, **change}
    helper._status = lambda: (200, st)
    ok, why = helper._program_ok()
    if ok and not helper.capture_ok():
        ok, why = False, "microphone not at real time"
    assert system_ota.health_of(st) == ("ok" if ok else why)
    assert system_ota.health_of(None) == "program not answering"


async def test_voice_switched_off_is_told_and_installs_nothing(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.program.st, w.voice_off, w.stopped = None, True, True
    w.c.request_install()
    await w.c.step()
    assert w.http.statuses[-1]["health"] == "voice_off" and not w.helper.calls and not w.http.downloads
    w.http.offer = {**none_offer("owner"), "action": "go_back", "set": SET, "kind": "set", "manual": True}
    w.result("installed")
    await w.c.step()
    assert not w.helper.calls


# ------------------------------------------------------------------------------------------- status and packages

async def test_the_status_says_what_the_satellite_is(tmp_path):
    w = World(tmp_path, none_offer())
    w.result("installed")
    await w.c.step()
    st = w.http.statuses[0]
    assert (st["sat_id"], st["channel"], st["set"], st["board"], st["model"]) == (SAT, "alpha", SET, "jabra", "Pi 3")
    assert st["health"] == "ok" and st["installing"] is False and st["booted_at_boot_id"] == "boot-1"


@pytest.mark.parametrize("state,expected", [("installed", SET), ("went_back", "2026.01.01"),
                                            ("refused", "2026.01.01"), ("installing", "2026.01.01")])
async def test_the_set_is_the_one_that_is_installed(tmp_path, state, expected):
    w = World(tmp_path, none_offer())
    w.result(state, previous="2026.01.01")
    await w.c.step()
    assert w.http.statuses[0]["set"] == expected


async def test_the_package_list_is_sent_only_when_its_hash_changes(tmp_path):
    w = World(tmp_path, none_offer())
    (w.root / "etc/apt/sources.list").write_text("deb [signed-by=/usr/share/keyrings/x.gpg] http://h.example s main\n")
    (w.root / "etc/apt/sources.list.d/y.sources").write_text("Types: deb\nSigned-By: /usr/share/keyrings/y.gpg\n")
    (w.root / "etc/apt/sources.list.d/bad name.list").write_text("x")
    (w.root / "usr/share/keyrings/x.gpg").write_bytes(b"KEYX")
    for name in ("mine", "theirs", "odd name"):
        (w.root / "usr/local/bin" / name).write_text("")
    (w.root / "opt/tool").mkdir()
    w.owned = ["theirs"]
    await w.c.step()
    await w.c.step()
    assert len(w.http.uploads) == 1
    snap = w.http.uploads[0]
    assert "libdemo" in snap.status and set(snap.sources) == {"sources.list", "y.sources"}
    assert snap.keyrings == {"/usr/share/keyrings/x.gpg": b"KEYX"}  # y.gpg is not there: left out
    assert sorted(snap.files) == ["mine", "tool"]
    assert w.http.statuses[0]["packages_sha256"] == w.http.statuses[1]["packages_sha256"]
    status = w.root / "var/lib/dpkg/status"
    status.write_text(status.read_text() + "\nPackage: more\nStatus: install ok installed\nVersion: 1\n")
    os.utime(status, (1, 1))
    await w.c.step()
    assert len(w.http.uploads) == 2
    w.http.offer = none_offer("send_packages")  # the VM lost it
    await w.c.step()
    assert len(w.http.uploads) == 3


async def test_the_hash_is_not_worked_out_at_each_poll(tmp_path):
    w = World(tmp_path, none_offer())
    calls = []
    real = w.c._owned
    w.c._owned = lambda paths: calls.append(1) or real(paths)
    (w.root / "opt/tool").mkdir()
    for _ in range(3):
        await w.c.step()
    assert len(calls) == 1


def test_owned_files_are_those_that_dpkg_names(monkeypatch):
    class Done:
        returncode, stdout = 1, "pkg-a, pkg-b: /opt/a\ndiversion by x from: /opt/c\n"

    monkeypatch.setattr(system_ota.subprocess, "run", lambda *a, **kw: Done())
    assert "/opt/a" in system_ota.dpkg_owned(["/opt/a", "/opt/b"])
    assert "/opt/b" not in system_ota.dpkg_owned(["/opt/a", "/opt/b"])


# ------------------------------------------------------------------------------------------- download

async def test_the_download_is_slow_bounded_and_deleted_after_prepare(tmp_path):
    w = World(tmp_path)
    await w.c.step()
    url, max_bytes, pause = w.http.downloads[0]
    assert url == f"https://vm:8802/v1/system/file/{SHA}?sat_id={SAT}"
    assert max_bytes == len(DEB) and pause > 0
    assert not (tmp_path / "downloads").exists()


async def test_a_file_with_a_wrong_hash_is_deleted_and_not_installed(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.http.body = b"something else!!"
    await w.c.step()
    assert not w.helper.calls and not (tmp_path / "downloads" / f"{SHA}.deb").exists()
    r = w.http.reports[-1]
    assert (r["result"], r["stage"], r["error"], r["set"]) == ("refused", "download", "sha256 mismatch", SET)


async def test_a_file_already_there_is_not_downloaded_again(tmp_path):
    w = World(tmp_path)
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / f"{SHA}.deb").write_bytes(DEB)
    await w.c.step()
    assert not w.http.downloads and w.helper.verbs() == ["prepare"]


async def test_a_card_that_is_almost_full_downloads_nothing(tmp_path):
    w = World(tmp_path)
    w.free = 1000
    await w.c.step()
    assert not w.http.downloads and w.http.reports[-1]["error"] == "no space"


async def test_a_failed_download_waits_the_times_of_the_ota(tmp_path):
    w = World(tmp_path)
    w.http.download_error = OSError("cut")
    await w.c.step()
    await w.c.step()
    assert len(w.http.downloads) == 1 and len(w.http.reports) == 1
    w.now += RETRY_DELAYS_S[0]
    await w.c.step()
    assert len(w.http.downloads) == 2 and len(w.http.reports) == 2  # each try is told: the VM counts them
    for _ in range(len(RETRY_DELAYS_S) + 2):  # it never gives up: "try later"
        w.now += RETRY_DELAYS_S[-1]
        await w.c.step()
    assert len(w.http.downloads) == len(RETRY_DELAYS_S) + 4
    w.c.request_install()  # the button does not wait
    await w.c.step()
    assert len(w.http.downloads) == len(RETRY_DELAYS_S) + 5


async def test_the_real_client_stops_at_the_offered_size(tmp_path):
    class Content:
        async def iter_chunked(self, n):
            for _ in range(3):
                yield b"x" * 10

    dest = tmp_path / "f"
    with pytest.raises(ota.Failure):
        with open(dest, "wb") as f:
            await ota._copy_stream(Content(), f, hashlib.sha256(), max_bytes=25, pause=0)


# ------------------------------------------------------------------------------------------- reports

async def test_vm_away_from_the_start_still_finishes_and_reports_later(tmp_path):
    w = World(tmp_path, offer(manual=True))
    real = w.http.post_json

    async def post_json(url, body, token, fingerprint=None):
        w.http.down = w.http.down or body.get("installing", False)  # it goes just before the start is told
        return await real(url, body, token, fingerprint)

    w.http.post_json = post_json
    await w.c.step()
    assert w.installs() and w.http.down
    w.http.post_json = real
    w.result("installed")
    await w.c.step()
    assert not w.http.reports
    queued = json.loads((tmp_path / "state.json").read_text())["unsent"]
    w.c = w.client()  # the agent restarted
    w.http.down = False
    w.http.offer = none_offer()
    await w.c.step()
    assert w.http.reports == queued and w.http.reports[0]["result"] == "installed"
    await w.c.step()
    assert len(w.http.reports) == 1


async def test_vm_away_after_the_preparation_starts_nothing_until_it_answers(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.helper.during["prepare"] = lambda: setattr(w.http, "down", True)
    await w.c.step()
    assert not w.installs()
    w.http.down = False
    await w.c.step()
    assert w.helper.verbs() == ["prepare", "install"]


@pytest.mark.parametrize("state", ["installed", "went_back", "failed", "refused"])
async def test_the_result_of_the_helper_is_reported(tmp_path, state):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result(state, step="health", error="why")
    w.http.offer = none_offer()
    await w.c.step()
    r = w.http.reports[-1]
    assert (r["result"], r["stage"], r["set"], r["part"]) == (state, "health", SET, "packages")
    assert w.program.commands[-1] != {"acao": "ring", "state": "updating"}


async def test_while_installing_it_keeps_reporting_and_shows_the_ring(tmp_path):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result("installing")
    w.program.commands.clear()
    w.c = w.client()
    await w.c.startup()
    assert {"acao": "ring", "state": "updating"} in w.program.commands
    await w.c.step()
    assert w.http.statuses[-1]["installing"] is True and len(w.installs()) == 1 and not w.http.reports
    assert w.c.entity_state()["system"]["in_progress"] is True
    assert w.c.request_install() == {"ok": False, "error": "in_progress"}


async def test_an_installation_stuck_past_the_deadline_gets_one_recover(tmp_path):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result("installing", at=2.0)
    await w.c.step()
    assert "recover" not in w.helper.verbs()
    w.now += ota.ACTIVATE_DEADLINE_S
    await w.c.step()
    w.now += ota.ACTIVATE_DEADLINE_S
    await w.c.step()
    assert w.helper.verbs().count("recover") == 1
    w.c = w.client()  # a restart of the agent: the same installation, no second call
    await w.c.step()
    w.now += ota.ACTIVATE_DEADLINE_S
    await w.c.step()
    assert w.helper.verbs().count("recover") == 1 and not w.http.reports


async def test_no_recover_while_its_mark_cannot_be_saved(tmp_path, monkeypatch):
    """A full card: the mark would be lost, and each restart that `recover` makes would call it again."""
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result("installing", at=2.0)
    write = ota._write_json

    def full(*a, **kw):
        raise OSError("No space left on device")

    monkeypatch.setattr(ota, "_write_json", full)
    for _ in range(2):
        w.now += ota.ACTIVATE_DEADLINE_S
        await w.c.step()
    assert "recover" not in w.helper.verbs()
    monkeypatch.setattr(ota, "_write_json", write)
    await w.c.step()
    assert w.helper.verbs().count("recover") == 1


async def test_an_old_result_of_the_same_set_is_not_reported(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.result("refused", at=7.0)
    await w.c.step()
    w.http.offer = none_offer()
    await w.c.step()
    assert not w.http.reports
    w.now += ota.ACTIVATE_DEADLINE_S  # the helper never wrote: nothing changed
    await w.c.step()
    assert (w.http.reports[-1]["result"], w.http.reports[-1]["error"]) == ("refused", "lost")


async def test_a_refusal_at_once_is_reported_and_retried_later(tmp_path):
    w = World(tmp_path)
    w.helper.rc["install"] = (2, "friday-system-apply: refused at check: dpkg is in use\n")
    await w.idle()
    r = w.http.reports[-1]
    assert (r["result"], r["stage"], r["error"]) == ("refused", "check", "dpkg is in use")
    assert w.ota.other_busy() is False
    await w.c.step()
    assert len(w.installs()) == 1
    w.now += RETRY_DELAYS_S[0]
    await w.c.step()
    assert len(w.installs()) == 2 and w.helper.verbs().count("prepare") == 1
    refused = [r for r in w.http.reports if r["result"] == "refused"]      # the VM counts the tries
    assert len(refused) == 2 and len({r["id"] for r in refused}) == 2


async def test_a_401_drops_the_token_as_the_ota_does(tmp_path):
    w = World(tmp_path)
    w.http.fail_status = "http 401"
    await w.c.step()
    assert not (tmp_path / "etc" / "ota_token").exists()


async def test_without_the_root_helper_nothing_happens(tmp_path):
    w = World(tmp_path)
    (tmp_path / "helper").unlink()
    await w.c.step()
    assert not w.http.statuses
    assert w.c.request_install() == {"ok": False, "error": "unsupported"}


async def test_an_error_never_leaves_the_step(tmp_path):
    w = World(tmp_path, {"action": "nonsense"})
    await w.c.step()
    (w.root / "var/lib/dpkg/status").unlink()
    w.c = w.client()
    await w.c.step()
    assert not w.helper.calls


# ------------------------------------------------------------------------------------------- what HA and the ring see

async def test_the_update_entity(tmp_path):
    w = World(tmp_path)
    await w.c.step()
    s = w.c.entity_state()["system"]
    assert (s["installed"], s["latest"], s["in_progress"], s["title"]) == ("base", SET, False, "System")
    assert s["notes"] == [{"name": "libdemo", "old": "1.0", "new": "2.0", "security": True},
                          {"name": "newdemo", "old": "", "new": "1.0", "security": False}]
    assert s["summary"] is None  # the integration writes the text from the notes
    w.http.offer = none_offer("up_to_date", "2026.02.01")  # that set changes nothing here
    await w.c.step()
    s = w.c.entity_state()["system"]
    assert s["latest"] == s["installed"] and s["notes"] == []
    assert w.c.descriptors() == [
        {"key": "system", "platform": "update", "name": "System", "category": "diagnostic", "available": True}]


async def test_one_pending_light_for_both(tmp_path):
    w = World(tmp_path, none_offer("auto_off", SET))
    on = {"acao": "update_pending", "ligado": True}
    off = {"acao": "update_pending", "ligado": False}
    await w.c.step()
    assert w.program.commands == [on]
    await w.ota._pending(False, await w.program.status())  # the OTA has nothing: the light stays
    assert w.program.commands == [on]
    w.ota.latest = "v0.3.0"
    w.http.offer = none_offer()
    await w.c.step()
    assert w.program.commands == [on]  # now the OTA keeps it on
    w.ota.latest = None
    await w.c.step()
    assert w.program.commands[-1] == off


# ------------------------------------------------------------------------------------------- the two updaters meet

LOCK = (2, "friday-system-apply: refused at lock: another update is running\n")


async def test_the_vm_knows_of_the_installation_before_the_helper_starts(tmp_path):
    w = World(tmp_path, offer(manual=True))
    seen = []
    w.helper.during["install"] = lambda: seen.append(w.http.statuses[-1]["installing"])
    await w.c.step()
    assert seen == [True]


async def test_a_conversation_that_starts_while_the_vm_is_told_stops_the_start(tmp_path):
    w = World(tmp_path, offer(manual=True))
    real = w.http.post_json

    async def post(url, body, token, fingerprint=None):
        if body.get("installing"):
            w.program.st["estado"] = "conversa"
        return await real(url, body, token, fingerprint)

    w.http.post_json = post
    await w.c.step()
    assert not w.installs() and w.ota.other_busy() is False
    w.program.st["estado"] = "parada"
    w.http.post_json = real
    await w.c.step()
    assert w.installs()


@pytest.mark.parametrize("verb", ["prepare", "install"])
async def test_a_locked_helper_leaves_the_set_pending(tmp_path, verb):
    w = World(tmp_path)
    w.c.request_install()
    w.helper.rc[verb] = LOCK
    await w.c.step()
    assert not w.http.reports and w.c.entity_state()["system"]["in_progress"] is False
    w.helper.rc.clear()
    await w.c.step()  # the next poll, no wait, and the press still counts
    assert w.installs()[-1] == ["install", SET] and w.c.entity_state()["system"]["in_progress"] is True
    assert len(w.http.downloads) == 1


async def test_a_lock_met_by_the_detached_helper_is_not_reported(tmp_path):
    w = World(tmp_path)
    w.c.request_install()
    await w.c.step()
    w.result("refused", step="lock", error="another update is running")
    await w.c.step()
    assert not w.http.reports and len(w.installs()) == 2


async def test_a_locked_go_back_tries_again_at_the_next_poll(tmp_path):
    w = World(tmp_path, {**none_offer("owner"), "action": "go_back", "set": SET, "kind": "set"})
    w.result("installed")
    w.helper.rc["go-back"] = LOCK
    await w.c.step()
    await w.c.step()
    assert w.helper.verbs() == ["go-back", "go-back"] and not w.http.reports


@pytest.mark.parametrize("verb", ["stage", "activate"])
async def test_the_ota_that_meets_the_system_ota_stays_pending(tmp_path, verb):
    w = await ota_offer(tmp_path)
    w.program.st["musica"] = False
    w.ota.data.pop("activating", None)
    w.ota.data.pop("attempts", None)
    if verb == "stage":
        w.ota.data.pop("staged", None)

        async def stage_download(offer_):
            return str(tmp_path / "pkg"), None

        w.ota._download = stage_download
    w.helper.calls.clear()
    w.helper.rc[verb] = (2, "friday-ota-apply: refused at lock: another update is running\n")
    w.ota.manual_asked = True
    await w.ota.step()
    assert verb in w.helper.verbs()
    assert not w.ota.data.get("attempts") and not w.ota.data.get("unsent") and not w.ota.data.get("activating")
    assert w.ota.manual_tag == "v0.3.0" and w.ota.in_progress is False
    w.helper.rc.clear()
    w.helper.calls.clear()
    await w.ota.step()
    assert "activate" in w.helper.verbs()


async def test_a_bootstrap_does_not_claim_the_set_of_its_number(tmp_path):
    w = World(tmp_path, offer(manual=True, kind="bootstrap"))
    w.result("installed", "2026.01.01")
    await w.c.step()
    w.result("installed", at=2.0, previous="2026.01.01")
    w.http.offer = none_offer()
    await w.c.step()
    assert w.http.statuses[-1]["set"] == "2026.01.01" and w.http.reports[-1]["result"] == "installed"
    w.c = w.client()
    assert w.c.installed_set() == "2026.01.01"


# ------------------------------------------------------------------------------------------- review round 1


def fail_download(w):
    w.http.download_error = OSError("cut")
    return lambda: len(w.http.downloads)


def fail_hash(w):
    w.http.body = b"something else!!"
    return lambda: len(w.http.downloads)


def fail_space(w):
    tries = []
    w.c._free = lambda path: tries.append(1) or 1000
    return lambda: len(tries)


def raise_at(w, verb):
    def boom():
        raise OSError("cannot start")

    w.helper.during[verb] = boom
    return lambda: w.helper.verbs().count(verb)


def refuse_at(w, verb):
    w.helper.rc[verb] = (2, "friday-system-apply: refused at check: dpkg is in use\n")
    return lambda: w.helper.verbs().count(verb)


FAILURES = {"download": fail_download, "hash": fail_hash, "space": fail_space,
            "prepare raises": lambda w: raise_at(w, "prepare"), "prepare refuses": lambda w: refuse_at(w, "prepare"),
            "install raises": lambda w: raise_at(w, "install"), "install refuses": lambda w: refuse_at(w, "install")}


@pytest.mark.parametrize("asked", ["page", "button"])
@pytest.mark.parametrize("failure", list(FAILURES))
async def test_a_manual_installation_that_fails_waits_too(tmp_path, asked, failure):
    w = World(tmp_path, offer(manual=asked == "page"))
    if asked == "button":
        w.c.request_install()
    tries = FAILURES[failure](w)
    for _ in range(3):
        await w.c.step()
        w.now += 120
    assert tries() == 1 and len(w.http.reports) == 1 and w.http.reports[0]["result"] == "refused"
    w.now += RETRY_DELAYS_S[0]
    await w.c.step()
    assert tries() == 2


async def test_a_manual_installation_refused_by_the_detached_helper_waits_too(tmp_path):
    w = World(tmp_path)
    w.c.request_install()
    await w.c.step()
    w.result("refused", step="check", error="dpkg is in use")
    for _ in range(3):
        await w.c.step()
        w.now += 120
    assert len(w.installs()) == 1
    w.now += RETRY_DELAYS_S[0]
    w.program.st["ultima_abertura"] = 200  # somebody spoke: no 30 min of idle
    await w.c.step()
    assert len(w.installs()) == 2, "the press still stands: nothing had started"


@pytest.mark.parametrize("how", ["button", "page"])
async def test_a_new_press_ends_the_pause_once(tmp_path, how):
    w = World(tmp_path)
    w.http.download_error = OSError("cut")
    await w.c.step()
    await w.c.step()
    assert len(w.http.downloads) == 1
    if how == "button":
        w.c.request_install()
    else:
        w.http.offer = offer(manual=True)
    await w.c.step()
    await w.c.step()
    assert len(w.http.downloads) == 2


async def test_a_press_during_a_step_that_fails_still_counts(tmp_path):
    w = World(tmp_path)

    async def download(*a, **kw):
        w.http.downloads.append(a)
        if len(w.http.downloads) == 1:
            w.c.request_install()
        raise OSError("cut")

    w.http.download = download
    await w.c.step()
    await w.c.step()
    await w.c.step()
    assert len(w.http.downloads) == 2


async def test_a_press_is_told_until_the_vm_has_it(tmp_path):
    """The VM keeps it. Said again and again, a second press would be no news there, and the VM would not take it."""
    w = World(tmp_path, none_offer("ota", SET))
    w.http.down = True
    w.c.request_install()
    await w.c.step()
    w.http.down = False
    await w.c.step()
    await w.c.step()
    w.c.request_install()
    await w.c.step()
    assert [s.get("install_requested") for s in w.http.statuses] == [True, None, True]


async def test_a_press_that_the_vm_did_not_look_at_is_told_again(tmp_path):
    w = World(tmp_path, none_offer("send_packages"))
    w.c.request_install()
    await w.c.step()
    before = len(w.http.statuses)
    w.http.offer = offer()
    await w.c.step()
    assert w.http.statuses[before]["install_requested"] is True and w.installs()


async def test_a_press_does_not_start_another_set_without_the_idle_time(tmp_path):
    """The VM says which set the press is for. Here another one closed meanwhile."""
    w = World(tmp_path, none_offer("busy", SET))
    w.http.takes_presses = False
    w.c.request_install()
    await w.c.step()
    w.http.offer = offer(set=NEWER, latest=NEWER)
    w.c.request_install()
    await w.c.step()
    await w.c.step()
    assert not w.installs()
    w.now += IDLE_S
    await w.c.step()
    assert w.installs() == [["install", NEWER]]


async def test_a_press_while_the_answer_is_on_its_way_goes_in_the_next_status(tmp_path):
    w = World(tmp_path)
    real, pressed = w.http.post_json, []

    async def post_json(url, body, token, fingerprint=None):
        answer = await real(url, body, token, fingerprint)
        if not pressed:
            pressed.append(w.c.request_install())
        return answer

    w.http.post_json = post_json
    w.c = w.client(system_ota.SystemOtaClient)
    await w.c.step()
    assert not w.installs() and "install_requested" not in w.http.statuses[0]
    await w.c.step()
    assert w.http.statuses[1]["install_requested"] is True and w.installs() == [["install", SET]]


@pytest.mark.parametrize("verb", ["prepare", "install"])
async def test_a_helper_that_cannot_run_is_told_and_keeps_the_download(tmp_path, verb):
    w = World(tmp_path, offer(manual=True))
    raise_at(w, verb)
    await w.c.step()
    r = w.http.reports[-1]
    assert (r["result"], r["set"]) == ("refused", SET) and w.ota.other_busy() is False
    if verb == "prepare":
        assert (r["stage"], r["error"]) == ("prepare", "OSError")
        assert (tmp_path / "downloads" / f"{SHA}.deb").exists()
        w.helper.during.clear()
        w.now += RETRY_DELAYS_S[0]
        await w.c.step()
        assert w.installs() and len(w.http.downloads) == 1


async def test_a_card_too_full_for_the_plan_keeps_the_download(tmp_path, monkeypatch):
    w = World(tmp_path, offer(manual=True))
    real = ota._write_json

    def write(path, data, mode=0o644):
        if path.endswith("plan.json"):
            raise OSError(28, "no space left")
        real(path, data, mode)

    monkeypatch.setattr(system_ota.ota, "_write_json", write)
    await w.c.step()
    assert w.http.reports[-1]["stage"] == "prepare" and (tmp_path / "downloads" / f"{SHA}.deb").exists()


@pytest.mark.parametrize("args", [["prepare"], ["install", SET], ["go-back"]])
async def test_the_real_helper_with_the_lock_taken_is_only_pending(tmp_path, args):
    """The words of friday-system-apply itself, not a copy of them."""
    root = tmp_path / "helper-root"
    (root / "run").mkdir(parents=True)
    if args == ["prepare"]:
        (tmp_path / "plan.json").write_text(json.dumps(offer(notes=[])))
        args = ["prepare", str(tmp_path / "plan.json"), str(tmp_path)]
    env = {**os.environ, "FRIDAY_OTA_ROOT": str(root), "PYTHONPATH": str(ROOT / "agents" / "common")}
    env.pop("FRIDAY_SYSTEM_DETACHED", None)
    with open(root / "run/friday-update.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = subprocess.run([sys.executable, str(ROOT / "agents/satellite/friday-system-apply"), *args],
                              env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2
    refusal = ota._refusal(done.stdout + done.stderr, "none", done.returncode)
    assert (refusal.stage, refusal.error) == ("lock", "another update is running")


async def test_the_ring_is_updating_before_the_last_safe_look(tmp_path):
    w = World(tmp_path, offer(manual=True))
    seen = []
    real = w.program.status

    async def status(music=False):
        seen.append(("status", None))
        return await real(music)

    async def command(body):
        seen.append(("ring", body.get("state")))
        return {"ok": True}

    async def changed():
        seen.append(("changed", None))

    w.program.status, w.program.command, w.c._on_change = status, command, changed
    w.helper.during["install"] = lambda: seen.append(("helper", None))
    await w.c.step()
    start = seen[:seen.index(("helper", None))]
    assert start[-2:] == [("ring", "updating"), ("status", None)]
    assert ("changed", None) in start[:-2]


async def test_a_conversation_at_the_last_look_takes_the_ring_back(tmp_path):
    w = World(tmp_path, offer(manual=True))

    async def command(body):
        w.program.commands.append(body)
        if body.get("state") == "updating":
            w.program.st["estado"] = "conversa"  # the wake word came just before
        return {"ok": True}

    w.program.command = command
    await w.c.step()
    assert not w.installs()
    assert w.program.commands[-1] == {"acao": "ring", "state": "off"}
    assert w.c.entity_state()["system"]["in_progress"] is False


async def test_a_refused_start_takes_the_ring_back(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.helper.rc["install"] = LOCK
    w.helper.during["install"] = lambda: w.program.st.update(estado="alarme")
    await w.c.step()
    assert w.program.commands[-1] == {"acao": "ring", "state": "off"}


async def test_the_entity_is_unavailable_until_the_vm_answered(tmp_path):
    w = World(tmp_path, none_offer())
    w.http.down = True
    await w.c.step()
    assert w.c.descriptors()[0]["available"] is False
    w.http.down = False
    await w.c.step()
    assert w.c.descriptors()[0]["available"] is True
    assert w.client().descriptors()[0]["available"] is True  # the agent restarted
    (tmp_path / "helper").unlink()
    assert w.c.descriptors()[0]["available"] is False


@pytest.mark.parametrize("answer", [none_offer(), none_offer("auto_off", SET), none_offer("blocked", SET),
                                    {**none_offer("owner"), "action": "go_back", "set": SET, "kind": "set"}])
async def test_an_answer_without_that_installation_removes_the_download(tmp_path, answer):
    w = World(tmp_path, offer(manual=True))
    raise_at(w, "prepare")
    await w.c.step()
    assert (tmp_path / "downloads").exists()
    w.http.offer = none_offer("send_packages")  # the VM has not looked: the files stay
    await w.c.step()
    assert (tmp_path / "downloads").exists()
    w.http.offer = answer
    await w.c.step()
    assert not (tmp_path / "downloads").exists()


async def test_files_are_hashed_off_the_event_loop(tmp_path, monkeypatch):
    w = World(tmp_path)
    threads = []
    real = system_ota._sha256_of
    monkeypatch.setattr(system_ota, "_sha256_of",
                        lambda path: threads.append(threading.current_thread()) or real(path))
    await w.c.step()
    assert threads and threading.main_thread() not in threads


@pytest.mark.parametrize("folder", ["usr/local/bin", "usr/local/sbin", "opt"])
async def test_a_new_file_of_ours_changes_the_list(tmp_path, folder):
    w = World(tmp_path, none_offer())
    os.utime(w.root / folder, (1, 1))
    await w.c.step()
    (w.root / folder / "new-tool").write_text("")
    await w.c.step()
    assert len(w.http.uploads) == 2 and w.http.uploads[-1].files == ["new-tool"]


async def test_an_agent_restarted_in_the_middle_of_a_download_starts_it_again(tmp_path):
    w = World(tmp_path)
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / f"{SHA}.deb.part").write_bytes(DEB[:3])
    await w.c.step()
    assert len(w.http.downloads) == 1 and w.helper.verbs() == ["prepare"]
    assert not (tmp_path / "downloads").exists() and not w.http.reports


@pytest.mark.parametrize("reason", ["refused", "ota", "reminder", "daily_limit", "unhealthy", "plan_failed"])
async def test_a_wait_keeps_the_download(tmp_path, reason):
    w = World(tmp_path, offer(manual=True))
    raise_at(w, "prepare")
    await w.c.step()
    w.http.offer = none_offer(reason, SET)
    await w.c.step()
    assert (tmp_path / "downloads" / f"{SHA}.deb").exists()


async def test_after_a_refused_start_the_ring_goes_off_before_the_report(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.helper.rc["install"] = (2, "friday-system-apply: refused at check: dpkg is in use\n")
    seen = []
    real = w.http.post_json

    async def post(url, body, token, fingerprint=None):
        if url.endswith("/report"):
            seen.extend(w.program.commands)
        return await real(url, body, token, fingerprint)

    w.http.post_json = post
    await w.c.step()
    assert seen[-1] == {"acao": "ring", "state": "off"}


async def test_a_restart_does_not_show_updating_from_the_intention_alone(tmp_path):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()  # the start is saved; the helper has written nothing
    w.program.commands.clear()
    w.c = w.client()
    await w.c.startup()
    assert not w.program.commands and w.c.entity_state()["system"]["in_progress"] is True


@pytest.mark.parametrize("reason", ["blocked", "plan_failed"])
async def test_a_press_that_cannot_be_served_does_not_arm_a_later_set(tmp_path, reason):
    w = World(tmp_path, none_offer(reason, SET))
    w.c.request_install()
    await w.c.step()
    w.http.offer = offer()
    await w.c.step()
    assert not w.installs() and "install_requested" not in w.http.statuses[-1]


# ------------------------------------------------------------------------------------------- red light (spec §12)

def lights(w):
    return [c["on"] for c in w.program.commands if c.get("acao") == "system_error"]


async def test_a_failed_installation_turns_the_red_light_on_at_each_poll(tmp_path):
    w = World(tmp_path, none_offer(), status=SICK)
    w.result("failed")
    await w.c.step()
    await w.c.step()  # again: the program may have restarted and lost it
    assert lights(w) == [True, True]


@pytest.mark.parametrize("state", ["went_back", "refused"])
async def test_went_back_never_turns_the_light_on(tmp_path, state):
    w = World(tmp_path)
    w.result(state)
    await w.c.step()
    assert True not in lights(w)


@pytest.mark.parametrize("later", ["installed", "went_back"])
async def test_a_later_result_that_works_turns_the_light_off(tmp_path, later):
    w = World(tmp_path, none_offer(), status=SICK)
    w.result("failed")
    await w.c.step()
    w.result(later, at=2.0)
    await w.c.step()
    assert lights(w) == [True, False]


async def test_the_light_does_not_need_the_vm(tmp_path):
    w = World(tmp_path, status=SICK)
    w.http.down = True
    w.result("failed")
    await w.client().step()  # a new process of the agent reads the same result
    assert lights(w) == [True]


async def test_no_result_says_nothing_to_the_light(tmp_path):
    w = World(tmp_path)
    await w.c.step()
    assert lights(w) == []


async def test_failed_but_healthy_shows_no_light_until_it_is_sick_again(tmp_path):
    w = World(tmp_path, none_offer(), status=SICK)
    w.result("failed")
    await w.c.step()
    w.program.st = dict(IDLE)  # the owner plugged the microphone in again
    await w.c.step()
    w.program.st = dict(SICK)
    await w.c.step()
    assert lights(w) == [True, False, True]


async def test_the_light_goes_off_when_the_failed_result_is_gone(tmp_path):
    w = World(tmp_path, none_offer(), status=SICK)
    w.result("failed")
    await w.c.step()
    (tmp_path / "result.json").unlink()  # a person cleared it
    w.c = w.client()
    await w.c.step()
    await w.c.step()
    assert lights(w) == [True, False]


async def test_a_result_that_works_sends_nothing_when_no_light_was_asked(tmp_path):
    w = World(tmp_path)
    w.result("installed")
    await w.c.step()
    await w.c.step()
    assert lights(w) == []


async def test_a_light_that_the_agent_does_not_remember_is_put_out(tmp_path):
    """The program says what it shows: a lost state file of the agent leaves no light behind."""
    w = World(tmp_path, status=dict(IDLE, system_error=True))
    w.result("installed")
    await w.c.step()
    await w.c.step()
    assert lights(w) == [False]


def deaf_once(w, wanted):
    """The first command equal to `wanted` does not reach the program."""
    real, left = w.program.command, [1]

    async def command(body):
        if body == wanted and left:
            left.pop()
            raise OSError("timeout")
        return await real(body)

    w.program.command = command


async def test_a_red_light_off_that_did_not_arrive_is_sent_again_and_then_no_more(tmp_path):
    w = World(tmp_path, none_offer(), status=SICK)
    w.result("failed")
    await w.c.step()
    w.result("installed", at=2.0)
    deaf_once(w, {"acao": "system_error", "on": False})
    await w.c.step()
    await w.c.step()
    await w.c.step()
    assert lights(w) == [True, False]


# ------------------------------------------------------------------------------------------- the light of an update
def rings(w):
    return [c["state"] for c in w.program.commands if c.get("acao") == "ring"]


async def test_updating_is_said_again_while_the_installation_runs(tmp_path):
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result("installing", at=2.0)
    w.program.commands.clear()  # the program restarted and lost it
    await w.c.step()
    await w.c.step()
    assert rings(w) == ["updating", "updating"]


@pytest.mark.parametrize("restart", [False, True])
async def test_an_installation_that_is_not_ours_ends_with_one_off(tmp_path, restart):
    w = World(tmp_path, none_offer())
    w.result("installing")  # a go-back run by hand
    await w.c.startup()
    await w.c.step()
    assert rings(w)[-1] == "updating"
    w.result("went_back", at=2.0)
    if restart:
        w.c = w.client()
    w.ota.data["activating"] = {"tag": "v9.9.9"}  # the normal OTA installs: the light is its own
    w.program.commands.clear()
    await w.c._updating_light()
    assert rings(w) == []
    w.ota.data.pop("activating")
    await w.c.step()
    await w.c.step()
    assert rings(w) == ["off"]



@pytest.mark.parametrize("path", ["finished", "not_safe"])
async def test_an_updating_off_that_did_not_arrive_is_sent_again(tmp_path, path):
    w = World(tmp_path, offer(manual=True) if path == "not_safe" else none_offer())
    off = {"acao": "ring", "state": "off"}
    deaf_once(w, off)
    if path == "finished":
        await w.c._finished("packages", "install", SET, "installed", "", "")
    else:
        real = w.program.command

        async def command(body):
            if body.get("state") == "updating":
                w.program.st["estado"] = "conversa"  # the wake word came just before
            return await real(body)

        w.program.command = command
        await w.c.step()
    assert off not in w.program.commands
    w.c = w.client()  # nor does a restart of the agent lose it
    w.http.down = True
    await w.c.step()
    await w.c.step()
    assert w.program.commands.count(off) == 1


# ------------------------------------------------------------------------------------------- final review, 24/12
async def test_updating_is_true_for_both_updates_and_ends_by_itself(tmp_path):
    w = World(tmp_path, none_offer())
    assert w.c.updating() is False
    w.result("installing")
    assert w.c.updating() is True and w.c.busy() is True
    w.now += system_ota.INSTALL_BUSY_S
    assert w.c.updating() is False  # a stuck result file does not keep our watchdogs off
    w.result("installed", at=2.0)
    assert w.c.updating() is False
    w.ota.data["activating"] = {"tag": "v9.9.9", "at": 0, "before": None}
    assert w.c.updating() is True and w.c.busy() is False
    w.now += system_ota.INSTALL_BUSY_S
    assert w.c.updating() is False
    w.ota.data.pop("activating")
    await w.c.step()
    w.ota.data["activating"] = {"tag": "v9.9.9", "at": 0, "before": None}
    assert w.c.updating() is True  # another one counts from its own start


async def test_it_reports_at_each_step_of_a_long_installation(tmp_path):
    """The VM calls 15 min of silence a dead satellite, whatever the helper does meanwhile."""
    w = World(tmp_path, offer(manual=True))
    await w.c.step()
    w.result("installing", at=2.0, step="back")
    w.http.statuses.clear()
    for _ in range(100):
        w.now += ota.ACTIVATING_POLL_S
        await w.c.step()
    assert [s["installing"] for s in w.http.statuses] == [True] * 100 and w.c.data["activating"]


async def test_a_package_without_a_way_back_is_told_from_the_preparation(tmp_path):
    w = World(tmp_path)
    w.helper.rc["prepare"] = (2, "friday-system-apply: refused at back: cannot repack libdemo\n")
    await w.c.step()
    r = w.http.reports[-1]
    assert (r["result"], r["stage"], r["error"]) == ("refused", "back", "cannot repack libdemo")
    assert not w.installs() and "updating" not in rings(w)


@pytest.mark.parametrize("manual, status, starts", [
    (False, {**IDLE, "captura_taxa": 0.5}, False), (True, {**IDLE, "captura_taxa": 0.5}, True), (False, None, True)])
async def test_a_way_back_after_a_fault_waits_for_the_reminder(tmp_path, manual, status, starts):
    go = {**none_offer("owner" if manual else "fault"), "action": "go_back", "set": SET, "kind": "set",
          "manual": manual, "not_before": 600}
    w = World(tmp_path, go)
    w.program.st, w.stopped = status, status is None
    w.result("installed")
    await w.c.step()
    assert (w.helper.calls == [["go-back"]]) is starts
    if not starts:
        w.now += 601
        w.http.offer = {**go, "not_before": 0}
        await w.c.step()
        assert w.helper.calls == [["go-back"]]


async def test_no_password_of_a_source_leaves_the_satellite(tmp_path):
    w = World(tmp_path, none_offer())
    folder = w.root / "etc/apt/sources.list.d"
    (folder / "own.list").write_text("deb [arch=arm64] https://user:se@cret@own-host/x stable main\n")
    (folder / "own.sources").write_text("URIs: http://token@own-host/y\n  https://u:p@other-host/\n")
    await w.c.step()
    sent = w.http.uploads[0].sources
    assert sent["own.list"] == "deb [arch=arm64] https://own-host/x stable main\n"
    assert sent["own.sources"] == "URIs: http://own-host/y\n  https://other-host/\n"


async def test_the_set_after_a_bootstrap_installs_as_the_owner_pressed(tmp_path):
    w = World(tmp_path, offer(kind="bootstrap", manual=True))
    w.c.request_install()
    await w.c.step()
    w.result("installed", at=2.0)
    w.http.offer = offer(manual=True)  # the VM keeps the press
    await w.c.step()
    assert len(w.installs()) == 2


# ------------------------------------------------------------------------------------------- re-review, 24/12
async def run_until(w, done):
    """The real loop, until `done()`; then some more turns, so that what must not happen has the time to happen."""
    task = asyncio.create_task(w.c.run())
    try:
        for _ in range(500):
            if done():
                break
            await asyncio.sleep(0.01)
        assert done()
        await asyncio.sleep(0.2)
    finally:
        task.cancel()


@pytest.mark.parametrize("answer", [offer(not_before=300, reason="reminder"), none_offer("up_to_date", None),
                                    none_offer("auto_off", SET)])
async def test_after_a_long_preparation_the_vm_is_asked_again(tmp_path, answer):
    """A reminder in 65 min gives not_before 0; the preparation takes 60. Or: a Stop, or automatic updates off."""
    w = World(tmp_path)
    w.c = w.client(system_ota.SystemOtaClient)

    def hour():
        w.now += 3600
        w.http.offer = answer

    w.helper.during["prepare"] = hour
    await run_until(w, lambda: len(w.http.statuses) >= 2)
    assert w.helper.verbs() == ["prepare"] and len(w.http.statuses) == 2
    if answer["action"] == "install":
        w.now += 301
        w.http.offer = offer()
        await w.c.step()  # nothing to prepare: it starts in this step
        assert w.helper.verbs() == ["prepare", "install"]


async def test_a_press_during_a_step_gets_its_own_step(tmp_path):
    w = World(tmp_path, none_offer())
    w.c = w.client(system_ota.SystemOtaClient)
    real, left = w.http.post_json, [1]

    async def post_json(url, body, token, fingerprint=None):
        answer = await real(url, body, token, fingerprint)
        if left:
            left.pop()
            w.c.request_install()
        return answer

    w.http.post_json = post_json
    await run_until(w, lambda: len(w.http.statuses) >= 2)
    assert w.http.statuses[1]["install_requested"] is True and len(w.http.statuses) == 2


class PowerCut(BaseException):
    pass


@pytest.mark.parametrize("manual", [False, True])
async def test_a_preparation_that_a_reboot_cuts_waits_longer_each_time(tmp_path, manual):
    w = World(tmp_path, offer(manual=manual))

    def cut():
        raise PowerCut

    w.helper.during["prepare"] = cut
    for turn in range(3):
        with pytest.raises(PowerCut):
            await w.c.step()
        w.c = w.client()  # the satellite starts again
        await w.c.step()
        r = w.http.reports[-1]
        assert (r["result"], r["stage"], r["error"]) == ("refused", "prepare", "interrupted")
        assert len(w.http.reports) == turn + 1 and len(w.helper.calls) == turn + 1
        w.now += RETRY_DELAYS_S[turn] - 1
        await w.c.step()
        assert len(w.helper.calls) == turn + 1
        w.now += 1
    w.helper.during.clear()
    await w.c.step()
    w.c = w.client()
    await w.c.step()
    assert len(w.http.reports) == 3  # a preparation that ended leaves no mark


async def test_a_preparation_that_is_refused_leaves_no_mark(tmp_path):
    w = World(tmp_path)
    w.helper.rc["prepare"] = (2, "friday-system-apply: refused at lock: another update is running\n")
    await w.c.step()
    w.c = w.client()
    await w.c.step()
    assert not w.http.reports and w.helper.verbs() == ["prepare", "prepare"]


async def test_an_ota_that_is_ready_waits_for_the_preparation_without_a_light(tmp_path):
    w = await ota_offer(tmp_path)
    w.program.st["musica"] = False
    w.ota.manual_asked = True
    inside, go_on = asyncio.Event(), asyncio.Event()
    real = w.c._helper

    async def helper(args):
        if args[0] == "prepare":
            inside.set()
            await go_on.wait()
        return await real(args)

    w.c._helper = helper
    step = asyncio.create_task(w.c.step())
    await inside.wait()
    await w.ota.step()
    assert not rings(w) and "activate" not in w.helper.verbs() and w.ota.manual_tag == "v0.3.0"
    assert w.c.updating() is False  # our watchdogs and the buttons work while it prepares
    go_on.set()
    await step
    await w.ota.step()
    assert "activate" in w.helper.verbs()


# ------------------------------------------------------------------------------------------- the parts


async def test_an_offer_without_a_part_is_packages(tmp_path):
    w = World(tmp_path, offer(manual=True))
    w.python()
    await w.c.step()
    assert w.helper.verbs() == ["prepare", "install"] and not w.py.calls
    w.result("installed")
    await w.c.step()
    assert w.http.reports[-1]["part"] == "packages"


def stage_1_state(tmp_path, **data):
    (tmp_path / "state.json").write_text(json.dumps(data))


async def test_a_state_file_of_stage_1_is_read(tmp_path):
    w = World(tmp_path, none_offer())
    w.python()
    queued = {"id": "a" * 32, "sat_id": SAT, "set": "2026.01.01", "part": "packages", "result": "installed",
              "stage": "", "error": ""}
    stage_1_state(tmp_path, activating={"what": "install", "set": SET, "kind": "set", "before": None, "manual": False},
                  unsent=[queued])
    w.result("installed")
    w.c = w.client()
    assert w.c.busy()
    await w.c.step()
    assert w.http.reports[0] == queued
    assert [(r["set"], r["part"], r["result"]) for r in w.http.reports[1:]] == [(SET, "packages", "installed")]
    assert not w.py.calls and not w.c.busy()


async def test_a_prepared_set_and_a_pause_of_stage_1_are_kept(tmp_path):
    w = World(tmp_path)
    await w.c.step()  # prepares
    saved = json.loads((tmp_path / "state.json").read_text())
    stage_1_state(tmp_path, prepared=saved["prepared"]["packages"], uploaded=saved["uploaded"]["packages"])
    w.c = w.client()
    await w.idle()
    assert w.helper.verbs() == ["prepare", "install"] and len(w.http.uploads) == 1


async def test_a_cut_preparation_of_stage_1_is_of_packages(tmp_path):
    w = World(tmp_path)
    stage_1_state(tmp_path, preparing={"set": SET, "manual": False},
                  refused={"what": f"install:{SET}", "failures": 1})
    w.c = w.client()
    await w.c.step()
    r = w.http.reports[-1]
    assert (r["part"], r["error"]) == ("packages", "interrupted")
    assert w.c.data["refused"]["packages"]["failures"] == 2 and not w.helper.calls


async def test_the_part_of_the_offer_reaches_its_helper(tmp_path):
    w = World(tmp_path, py_offer(manual=True))
    w.python()
    await w.c.step()
    assert w.py.verbs() == ["prepare", "install"] and not w.helper.calls
    assert w.py.calls[-1] == ["install", PY_SET]
    w.py_result("installed")
    w.http.offer = none_offer()
    await w.c.step()
    assert [(r["part"], r["set"], r["result"]) for r in w.http.reports] == [("python", PY_SET, "installed")]
    (tmp_path / "current/venv/lib/python3.13/site-packages/friday-system-ota.json").write_text(
        json.dumps({"set": PY_SET}))
    w.http.offer = {**none_offer("owner"), "part": "python", "action": "go_back", "set": PY_SET, "kind": "set"}
    await w.c.step()
    assert w.py.calls[-1] == ["go-back"] and not w.helper.calls


async def test_an_installation_that_the_helper_has_already_is_installed_at_once(tmp_path):
    w = World(tmp_path, py_offer(manual=True))
    w.python()
    sp = tmp_path / "current/venv/lib/python3.13/site-packages"
    w.py.during["install"] = lambda: (sp / "friday-system-ota.json").write_text(json.dumps({"set": PY_SET}))
    await w.c.step()
    assert [(r["part"], r["result"]) for r in w.http.reports] == [("python", "installed")] and not w.c.busy()


async def test_the_list_of_libraries_goes_when_the_vm_asks(tmp_path):
    w = World(tmp_path, none_offer())
    folder = w.python(mark=PY_SET)
    await w.c.step()
    assert not w.http.libraries and len(w.http.uploads) == 1  # not asked
    w.http.offer = {**none_offer("send_packages"), "part": "python", "send": ["python"]}
    await w.c.step()
    assert w.http.libraries == [{"schema": 1, "python": "3.13", "platform": system_ota.platform.machine(),
                                 "packages": {"demo-lib": "1.0"}}]
    part = w.http.statuses[0]["parts"]["python"]
    assert part["set"] == PY_SET and part["can_back"] is False
    sp = folder / "venv/lib/python3.13/site-packages"
    raw = json.dumps(w.http.libraries[0], sort_keys=True).encode()
    assert part["sha256"] == hashlib.sha256(raw).hexdigest() and sp.is_dir()
    w.http.offer = none_offer()
    await w.c.step()
    assert len(w.http.libraries) == 1
    w.http.offer = offer(manual=True, send=["python"])  # an installation of one part and the list of the other
    await w.c.step()
    assert len(w.http.libraries) == 3 and w.installs()  # twice asked: a preparation is followed by a poll
    w.result("installed")
    w.http.offer = {**none_offer("send_packages"), "part": "python", "send": ["python"]}
    await w.c.step()
    assert len(w.http.libraries) == 4 and len(w.http.uploads) == 1


async def test_the_list_changes_only_when_the_folder_changes(tmp_path, monkeypatch):
    w = World(tmp_path, {**none_offer(), "send": ["python"]})
    folder = w.python()
    threads = []
    real = system_ota.importlib.metadata.distributions

    def distributions(**kw):
        threads.append(threading.current_thread())
        return real(**kw)

    monkeypatch.setattr(system_ota.importlib.metadata, "distributions", distributions)
    for _ in range(3):
        await w.c.step()
    assert len(threads) == 1 and threading.main_thread() not in threads
    sp = folder / "venv/lib/python3.13/site-packages"
    os.utime(sp, (1, 1))
    add_library(sp, "other", "3")
    await w.c.step()
    assert len(threads) == 2 and w.http.libraries[-1]["packages"] == {"demo-lib": "1.0", "other": "3"}
    w.python(release="v2", libraries=("demo-lib 9",))  # an OTA
    await w.c.step()
    assert len(threads) == 3 and w.http.libraries[-1]["packages"] == {"demo-lib": "9"}


async def test_after_an_ota_with_a_new_lock_the_part_has_no_set(tmp_path):
    w = World(tmp_path, none_offer())
    folder = w.python(mark=PY_SET)
    (folder / "venv.back").mkdir()
    w.py_result("installed", last={"set": PY_SET, "release": os.path.realpath(folder)})
    await w.c.step()
    part = w.http.statuses[-1]["parts"]["python"]
    assert (part["set"], part["can_back"]) == (PY_SET, True)
    (folder / "venv.back").rmdir()
    await w.c.step()
    assert w.http.statuses[-1]["parts"]["python"]["can_back"] is False
    (folder / "venv.back").mkdir()
    w.python(release="v2")  # no mark, and the state file still names the set
    (tmp_path / "releases/v2/venv.back").mkdir()
    await w.c.step()
    part = w.http.statuses[-1]["parts"]["python"]
    assert (part["set"], part["can_back"]) == (None, False)


async def test_one_entity_for_all_parts(tmp_path):
    w = World(tmp_path, py_offer(reason="daily_limit", action="none", set=None, kind=None, install=[]))
    w.python(mark="2026.01.02")
    w.result("installed", "2026.01.03")

    async def shown():
        await w.c.step()
        s = w.c.entity_state()["system"]
        return s["installed"], s["latest"]

    assert await shown() == ("2026.01.02", PY_SET) and w.ota.other_pending()  # the part that waits
    w.http.offer = none_offer("daily_limit", "2026.01.07")
    assert await shown() == ("2026.01.03", "2026.01.07")
    w.http.offer = none_offer()  # nothing waits: the newest of all
    assert await shown() == ("2026.01.03", "2026.01.03") and not w.ota.other_pending()
    w.python(mark=PY_SET, release="v2")
    assert await shown() == (PY_SET, PY_SET)
    w.python(release="v3")
    w.http.offer = py_offer(reason="daily_limit", action="none", set=None, kind=None, install=[])
    assert await shown() == ("base", PY_SET)


async def test_one_press_installs_each_part_that_waits(tmp_path):
    w = World(tmp_path, offer())
    w.python()
    w.c.request_install()
    await w.c.step()
    assert w.installs() == [["install", SET]] and not w.py.calls
    w.result("installed")
    w.http.offer = py_offer(manual=True)  # the VM keeps the press for the other part
    await w.c.step()
    assert w.py.verbs() == ["prepare", "install"]


async def test_one_installation_at_a_time(tmp_path):
    w = World(tmp_path, py_offer(manual=True))
    w.python()
    w.result("installing")
    await w.c.step()
    assert not w.py.calls and w.http.statuses[-1]["installing"] is True


async def test_a_pause_is_for_its_part(tmp_path):
    w = World(tmp_path, py_offer(manual=True))
    w.python()
    w.py.rc["prepare"] = (2, "friday-system-python: refused at pip: no\n")
    await w.c.step()
    w.helper.rc["prepare"] = (2, "friday-system-apply: refused at check: dpkg is in use\n")
    w.http.offer = offer(manual=True)
    await w.c.step()
    w.http.offer = py_offer(manual=True)
    await w.c.step()
    assert w.py.verbs() == ["prepare"] and [r["part"] for r in w.http.reports] == ["python", "packages"]


async def test_the_red_light_of_any_part(tmp_path):
    w = World(tmp_path, none_offer(), status=SICK)
    w.python()
    w.result("installed")
    w.py_result("failed")
    await w.c.step()
    assert lights(w) == [True]
    w.py_result("went_back", at=2.0)
    w.result("refused", at=2.0)
    await w.c.step()
    assert lights(w) == [True, False]


async def test_the_ota_and_the_watchdogs_wait_for_any_part(tmp_path):
    w = World(tmp_path, none_offer())
    w.python()
    w.py_result("installing")
    assert w.c.busy() and w.c.updating() and w.ota.other_busy()
    await w.c.startup()
    assert rings(w) == ["updating"] and w.c.entity_state()["system"]["in_progress"] is True
    assert w.c.request_install() == {"ok": False, "error": "in_progress"}
    w.now += system_ota.INSTALL_BUSY_S
    assert not w.c.busy()  # a result file that is stuck
    w.result("installing")
    assert w.c.busy()  # the other part has its own limit


async def test_without_the_python_helper_nothing_changes(tmp_path):
    w = World(tmp_path, none_offer())
    w.python(mark=PY_SET)
    (tmp_path / "py-helper").unlink()
    await w.c.step()
    assert "parts" not in w.http.statuses[0] and len(w.http.uploads) == 1 and not w.http.libraries
    assert w.c.entity_state()["system"]["installed"] == "base"


async def test_another_part_does_not_end_what_a_bootstrap_says(tmp_path):
    w = World(tmp_path, offer(manual=True, kind="bootstrap"))
    w.python()
    await w.c.step()
    w.result("installed", previous="2026.01.01")
    w.http.offer = py_offer(manual=True)
    await w.c.step()
    w.py_result("installed", at=2.0)
    w.http.offer = none_offer()
    await w.c.step()
    assert w.c.installed_set() == "2026.01.01"


# ------------------------------------------------------------------------------------------- the parts, fix round 1

ASKS = {**none_offer(), "send": ["python"]}


async def test_a_damaged_library_is_left_out_of_the_list(tmp_path):
    w = World(tmp_path, ASKS)
    sp = w.python() / "venv/lib/python3.13/site-packages"
    add_library(sp, "bad", "1")
    (sp / "bad-1.dist-info/METADATA").write_bytes(b"Name: bad\nSummary: \xff\xfe\nVersion: 1\n")
    (sp / "empty-1.dist-info").mkdir()
    add_library(sp, "noversion", "1")
    (sp / "noversion-1.dist-info/METADATA").write_text("Name: noversion\n")
    add_library(sp, "noname", "1")
    (sp / "noname-1.dist-info/METADATA").write_text("Version: 1\n")
    await w.c.step()
    assert w.http.libraries[-1]["packages"] == {"demo-lib": "1.0"} and "python" in w.http.statuses[-1]["parts"]


async def test_a_python_list_that_cannot_be_read_does_not_hold_the_status_back(tmp_path, monkeypatch):
    w = World(tmp_path, offer(manual=True, send=["python"]))
    w.python()

    def broken(**kw):
        raise PermissionError("no")

    monkeypatch.setattr(system_ota.importlib.metadata, "distributions", broken)
    await w.c.step()
    assert "parts" not in w.http.statuses[0] and w.installs() and not w.http.libraries


async def test_a_server_of_stage_1_never_gets_the_python_list(tmp_path):
    w = World(tmp_path, none_offer())
    w.http.parts = ("packages",)
    folder = w.python()
    for turn in range(3):
        add_library(folder / "venv/lib/python3.13/site-packages", f"more{turn}", "1")
        await w.c.step()
    assert w.http.refused_uploads == 0 and len(w.http.uploads) == 1


async def test_a_report_that_an_old_server_refuses_holds_no_other_back(tmp_path):
    w = World(tmp_path, none_offer())
    w.http.parts = ("packages",)
    base = {"sat_id": SAT, "set": SET, "result": "installed", "stage": "", "error": ""}
    queued = [{**base, "id": "a" * 32, "part": "python"}, {**base, "id": "b" * 32, "part": "packages"}]
    (tmp_path / "state.json").write_text(json.dumps({"unsent": queued}))
    w.c = w.client()
    await w.c.step()
    assert [r["id"] for r in w.http.reports] == ["b" * 32] and w.c.data["unsent"] == queued[:1]
    w.http.parts = ("packages", "python")  # the new server is back
    await w.c.step()
    assert [r["id"] for r in w.http.reports] == ["b" * 32, "a" * 32] and not w.c.data["unsent"]


@pytest.mark.parametrize("part, other", [("packages", "python"), ("python", "packages")])
async def test_a_part_that_is_damaged_in_the_server_holds_only_its_own_reports(tmp_path, monkeypatch, part, other):
    w = World(tmp_path, none_offer())
    base = {"sat_id": SAT, "set": SET, "stage": "", "error": ""}
    queued = [{**base, "id": "a" * 32, "part": part, "result": "installed"},
              {**base, "id": "b" * 32, "part": other, "result": "installed"},
              {**base, "id": "c" * 32, "part": part, "result": "went_back"},
              {**base, "id": "d" * 32, "part": other, "result": "went_back"}]
    (tmp_path / "state.json").write_text(json.dumps({"unsent": queued}))
    w.c, w.http.damaged = w.client(), (part,)
    tried, post = [], w.http.post_json

    async def post_json(url, body, *args):
        tried.append(body.get("id"))
        return await post(url, body, *args)
    monkeypatch.setattr(w.http, "post_json", post_json)
    await w.c.step()
    assert [r["id"][0] for r in w.http.reports] == ["b", "d"] and "c" * 32 not in tried  # the older one goes first
    assert w.c.data["unsent"] == [queued[0], queued[2]]
    assert w.http.statuses  # the status goes too: the other part gets its updates
    w.http.damaged = ()
    await w.c.step()
    assert [r["id"][0] for r in w.http.reports] == ["b", "d", "a", "c"] and not w.c.data["unsent"]


async def test_a_server_that_is_busy_gets_one_report_at_a_time(tmp_path, monkeypatch):
    w = World(tmp_path, none_offer())
    queued = [{"sat_id": SAT, "set": SET, "stage": "", "error": "", "id": c * 32, "part": part, "result": "installed"}
              for c, part in (("a", "python"), ("b", "packages"))]
    w.c.data["unsent"], tried = list(queued), []

    async def busy(url, body, *args):
        tried.append(body)
        raise ota.Failure("report", "http 503")
    monkeypatch.setattr(w.http, "post_json", busy)
    await w.c._flush()
    assert tried == queued[:1] and w.c.data["unsent"] == queued


@pytest.mark.parametrize("part,factor", [("packages", 2), ("python", 6)])
@pytest.mark.parametrize("enough", [True, False])
async def test_the_space_that_each_helper_needs(tmp_path, part, factor, enough):
    w = World(tmp_path, py_offer(manual=True) if part == "python" else offer(manual=True))
    w.python()
    w.free = factor * len(DEB) + system_ota.SPACE_MARGIN - (0 if enough else 1)
    await w.c.step()
    assert bool(w.http.downloads) is enough


async def test_the_set_of_python_is_the_old_one_until_the_health_check_ends(tmp_path):
    w = World(tmp_path, py_offer(reason="daily_limit", action="none", set=None, kind=None, install=[]))
    w.python(mark=PY_SET)  # the exchange is done
    mark = tmp_path / "current/venv/lib/python3.13/site-packages/friday-system-ota.json"

    async def seen():
        await w.c.step()
        return w.http.statuses[-1]["parts"]["python"]["set"], w.c.entity_state()["system"]["installed"]

    w.py_result("installing", step="health", previous="2026.01.02")
    assert await seen() == ("2026.01.02", "2026.01.02")
    w.py_result("installed", at=2.0, previous="2026.01.02")
    assert await seen() == (PY_SET, PY_SET)
    w.py_result("installing", at=3.0, step="return_restart", previous="2026.01.02")
    mark.write_text(json.dumps({"set": "2026.01.02"}))
    assert (await seen())[0] == "2026.01.02"
    w.py_result("went_back", at=4.0, previous="2026.01.02")
    assert (await seen())[0] == "2026.01.02"


# ------------------------------------------------------------------------------------------- what Home Assistant got
def watch(w):
    """The entity at each push: what Home Assistant has, and not what is true now."""
    sent = []

    async def changed():
        sent.append(w.c.entity_state()["system"])
    w.c._on_change = changed
    return sent


WAITS = {**offer(), "action": "none", "set": None, "kind": None, "install": [], "reason": "idle"}  # nothing else changes


@pytest.mark.parametrize("seen", [True, False])  # a step ran during the installation, or none did
@pytest.mark.parametrize("ours", [True, False])  # this agent started it, or it knows only the result file
@pytest.mark.parametrize("end", ["refused", "went_back", "installed", "failed"])
async def test_home_assistant_gets_the_end_of_an_installation(tmp_path, end, ours, seen):
    """The helper ends between two steps. An installation is not ours after a start by hand, or when a full card lost
    the note of it before the helper started this agent again."""
    w = World(tmp_path, offer(manual=True) if ours else WAITS)
    sent = watch(w)
    if ours:
        w.helper.during["install"] = lambda: w.result("installing", at=2.0)
        await w.c.step()
        assert w.installs()
    else:
        await w.c.step()
        w.result("installing", at=2.0)
        await w.c.startup()
    assert sent[-1]["in_progress"] is True
    w.http.offer = WAITS
    if seen:
        await w.c.step()
    w.result(end, at=3.0)
    await w.c.step()
    assert sent[-1] == w.c.entity_state()["system"] and sent[-1]["in_progress"] is False
    pushes = len(sent)
    await w.c.step()
    assert len(sent) == pushes


@pytest.mark.parametrize("end", ["refused", "went_back", "installed", "failed"])
async def test_home_assistant_gets_the_end_that_came_while_the_agent_started(tmp_path, end):
    """The hello of a new agent takes the value from before its first step."""
    w = World(tmp_path, WAITS)
    await w.c.step()
    w.result("installing", at=2.0)
    w.c = w.client()
    sent = watch(w)
    assert w.c.entity_state()["system"]["in_progress"] is True
    w.result(end, at=3.0)
    await w.c.startup()
    await w.c.step()
    assert sent[-1] == w.c.entity_state()["system"] and sent[-1]["in_progress"] is False


async def test_home_assistant_gets_the_end_also_when_the_vm_does_not_answer(tmp_path):
    w = World(tmp_path, WAITS)
    sent = watch(w)
    await w.c.step()
    w.result("installing", at=2.0)
    await w.c.startup()
    w.result("refused", at=3.0)
    w.http.down = True
    await w.c.step()
    assert sent[-1]["in_progress"] is False
