"""System OTA client of a satellite (spec 2026-12-23 §7, §8.1; plan Task 9).

Every POLL_SATELLITE_S the agent sends its status to the VM (`POST /v1/system/status`, with the OTA credential and
the pinned certificate) and gets an offer back. It sends the package list when the VM does not have the current one,
downloads the files of a closed set, has the root helper check them (`prepare`) and starts it at a safe moment
(`install`, `go-back`). The helper runs detached; the agent reads its result file and reports it. Each part of the
System OTA has its own helper, list and result file (`PART_FILES`); one installation runs at a time.

Waits are on the monotonic clock: the clock of a Pi can be wrong and the clock of the VM is not used here. Reports
that the VM did not take are kept on the card, each with the same id until it arrives.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import glob
import gzip
import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import time
import uuid
from typing import Awaitable, Callable

from friday_agent_core.ota.constants import POLL_SATELLITE_S, RETRY_DELAYS_S
from friday_agent_core.system_ota import IDLE_S, PARTS, number_key, parse_offer

from . import ota

LOG = logging.getLogger("friday_satellite_agent.system_ota")
KEY = "system"  # the `update` entity
HELPER = "/usr/local/sbin/friday-system-apply"
RESULT = "/var/lib/friday/system-ota.json"  # written by the helper (0644)
# part -> (helper, its result file)
PART_FILES = {"packages": (HELPER, RESULT),
              "python": ("/usr/local/sbin/friday-system-python", "/var/lib/friday/system-ota-python.json")}
SUFFIX = {"packages": ".deb", "python": ".whl"}  # of a downloaded file
MARK = "friday-system-ota.json"  # in site-packages: the set of that folder of libraries
STATE = os.path.expanduser("~/.local/state/friday-system-ota.json")
DOWNLOADS = os.path.expanduser("~/.friday-agent/system-downloads")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
FINAL = ("installed", "went_back", "failed", "refused")
DOWNLOAD_PAUSE_S = 0.02  # after each 64 KiB: about 3 MB/s at most
SPACE_MARGIN = 500 * 1024 * 1024  # as the helpers
SPACE_FACTOR = {"packages": 2, "python": 6}  # of the size of the files: what each helper asks for, and the download
INSTALL_BUSY_S = 3600  # a result file stuck on "installing" holds the OTA, our watchdogs and buttons back no longer
MAX_UNSENT = 20
CAPTURE_RATE = (0.97, 1.03)  # as friday-system-apply: the microphone at real time
CAPTURE_AGE_S = 30
_NAME = re.compile(r"[A-Za-z0-9._-]+")  # the file names that the VM takes
_KEY_PATH = re.compile(r"/?[A-Za-z0-9._+~-]+(/[A-Za-z0-9._+~-]+)*")
_USER = re.compile(r"(?<=://)[^\s/]*@")  # `user:password@` of a private source: it never leaves the satellite
_SIGNED_BY = re.compile(r"(?im)(?:signed-by=|^signed-by:[ \t]*)(/[^\s\],]+)")


def health_of(st: dict | None) -> str:
    """"ok", or why not: the rule of the root helper for "the program works"."""
    if st is None:
        return "program not answering"
    if "estado" not in st:
        return "program status"
    if not st.get("palavras_carregadas"):
        return "no wake word loaded"
    if st.get("net_exhausted") is True:
        return "no network"
    try:
        real_time = (CAPTURE_RATE[0] <= st["captura_taxa"] <= CAPTURE_RATE[1]
                     and st["captura_idade_s"] < CAPTURE_AGE_S)
    except (KeyError, TypeError):
        real_time = False
    return "ok" if real_time else "microphone not at real time"


def moonlight_running(proc: str = "/proc") -> bool:
    """A game stream to the TV: the satellite is in use although the voice is idle."""
    for path in glob.glob(f"{proc}/[0-9]*/comm"):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if f.read().startswith("moonlight"):
                    return True
        except OSError:
            pass  # the process ended
    return False


def dpkg_owned(paths: list[str]) -> set[str]:
    """The paths that a package owns. `dpkg -S` ends with 1 when some path has no owner."""
    done = subprocess.run(["dpkg", "-S", *paths], capture_output=True, text=True, check=False)
    if done.returncode not in (0, 1):
        raise OSError("dpkg -S failed")
    return {line.split(": ", 1)[1] for line in done.stdout.splitlines() if ": " in line}


async def run_helper(args: list[str], path: str = HELPER) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec("sudo", "-n", path, *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    return proc.returncode, (out or b"").decode("utf-8", "replace")


def _text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _sha256_of(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while block := f.read(1 << 16):
                h.update(block)
    except OSError:
        return ""
    return h.hexdigest()


def _upgrade(data: dict) -> dict:
    """A state file of stage 1 has no parts: all of it is of `packages`."""
    if "what" in (data.get("refused") or {}):
        data["refused"] = {PARTS[0]: data["refused"]}
    for key in ("prepared", "uploaded"):
        if isinstance(data.get(key), str):
            data[key] = {PARTS[0]: data[key]}
    for item in (data.get("activating"), data.get("preparing"), *data.get("unsent", [])):
        if item:
            item.setdefault("part", PARTS[0])
    return data


class SystemOtaClient:
    def __init__(self, sat_id: str, ota_client: ota.OtaClient, helper: Callable[[list[str]], Awaitable] = run_helper,
                 *, streaming: Callable[[], bool], board: str | None, model: str | None,
                 clock: Callable[[], float] = time.monotonic, voice_off: Callable[[], bool] = lambda: False,
                 state_path: str = STATE, result_path: str = RESULT, downloads: str = DOWNLOADS,
                 helper_path: str = HELPER, root: str = "/", boot_id_path: str = BOOT_ID,
                 owned: Callable[[list[str]], set] = dpkg_owned, disk_free=lambda p: shutil.disk_usage(p).free,
                 on_change: Callable[[], Awaitable] | None = None,
                 python_helper: Callable[[list[str]], Awaitable] | None = None,
                 python_helper_path: str = PART_FILES["python"][0],
                 python_result_path: str = PART_FILES["python"][1]) -> None:
        self.sat_id, self.ota, self._helper = sat_id, ota_client, helper
        self._streaming, self._voice_off = streaming, voice_off
        self.board, self.model, self._clock = board, model, clock
        self.state_path, self.result_path, self.downloads = state_path, result_path, downloads
        self.helper_path, self.root = helper_path, root
        self._python_helper = python_helper or functools.partial(run_helper, path=python_helper_path)
        self._helper_paths = {"packages": helper_path, "python": python_helper_path}
        self._result_paths = {"packages": result_path, "python": python_result_path}
        self._owned, self._free, self._on_change = owned, disk_free, on_change
        self.boot_id = (_text(boot_id_path) or "").strip()
        self.data = _upgrade(ota._read_json(state_path))
        self._stamps, self._snapshots = {}, {}  # per part; a snapshot is (sha256, gzip body) of its list
        self.idle_since: float | None = None
        self._idle_mark = None
        self._not_before = 0.0
        self._retry_at: dict[str, float] = {}  # per part
        self._pressed = False  # the button, until the VM has it: it keeps the press for the set of that moment
        self._fresh_press = False  # a press not yet used to end the pause of a failed try
        self._offer_manual: dict[str, bool] = {}  # per part: the VM's last answer asked for it by hand
        self._since = clock()  # when this process first saw the running installation
        self._busy_since: dict[str, float] = {}  # a part or "ota" -> when this process first saw it install
        self._preparing = False  # the helper works on a preparation and holds the lock of the updates
        self._sent: dict | None = None  # the entity as Home Assistant got it the last time
        self._wake = asyncio.Event()
        ota_client.other_busy, ota_client.other_pending = self.busy, self.has_update
        ota_client.other_preparing = lambda: self._preparing

    # ---------------------------------------------------------------- what HA and the OTA see
    def _result(self, part: str) -> dict:
        return ota._read_json(self._result_paths[part])

    def _here(self) -> list[str]:
        """The parts that this satellite has: those with a root helper."""
        return [part for part in PARTS if os.path.exists(self._helper_paths[part])]

    def _site_packages(self) -> str | None:
        """Of the libraries that run now; an OTA puts another folder there."""
        return next(iter(sorted(glob.glob(f"{self.ota.current}/venv/lib/python3*/site-packages"))), None)

    def _mark(self) -> str | None:
        """The set of the libraries that run now."""
        sp = self._site_packages()
        number = ota._read_json(f"{sp}/{MARK}").get("set") if sp else None
        return number if isinstance(number, str) else None

    def installed_set(self, part: str = PARTS[0]) -> str | None:
        """While a helper installs, the set from before: the new one has arrived only after the health check."""
        res = self._result(part)
        if part == "python":  # else the folder says it: an OTA can put another one in place of the helper's
            number = res.get("previous") if res.get("state") == "installing" else self._mark()
            return number if isinstance(number, str) else None
        number = res.get("set") if res.get("state") == "installed" else res.get("previous")
        a, boot = self.data.get("activating") or {}, self.data.get("bootstrap") or {}
        if a.get("kind") == "bootstrap" and number == a.get("set"):
            number = res.get("previous")
        elif number == boot.get("set"):  # it only brought the tool for the way back: the set is still to come
            number = boot.get("previous")
        return number if isinstance(number, str) else None

    def _can_back(self) -> bool:
        """Of the Python part: the way back is in the release that runs, and it is that of the set that is there."""
        last = self._result("python").get("last") or {}
        release = os.path.realpath(self.ota.current)
        return (last.get("release") == release and last.get("set") == self._mark()
                and os.path.isdir(f"{release}/venv.back"))

    def _installing(self, part: str) -> bool:
        return ((self.data.get("activating") or {}).get("part") == part
                or self._result(part).get("state") == "installing")

    def _any_installing(self) -> bool:
        return any(self._installing(part) for part in PARTS)

    def _limited(self, which: str, installing: bool) -> bool:
        if not installing:
            self._busy_since.pop(which, None)
            return False
        return self._clock() - self._busy_since.setdefault(which, self._clock()) < INSTALL_BUSY_S

    def busy(self) -> bool:
        return any([self._limited(part, self._installing(part)) for part in PARTS])  # a list: each one is looked at

    def updating(self) -> bool:
        """The System OTA or the OTA installs now: our own watchdogs and the buttons of HA must not cut it."""
        ota_installs = self._limited("ota", bool(self.ota.data.get("activating")))
        return self.busy() or ota_installs

    def has_update(self) -> bool:
        latest = self.data.get("latest")
        return bool(latest and latest != self.installed_set(self.data.get("part", PARTS[0])))

    def entity_state(self) -> dict:
        """One entity for all parts: the part that waits; with nothing waiting, the newest set of all."""
        if self.has_update():
            current, latest = self.installed_set(self.data.get("part", PARTS[0])) or "base", self.data["latest"]
        else:  # HA offers Install only with an installed version
            sets = [self.installed_set(part) for part in {PARTS[0], *self._here()}]
            current = latest = max(filter(None, sets), key=number_key, default="base")
        notes = self.data.get("notes") or []
        return {KEY: {"installed": current, "latest": latest,
                      "in_progress": self._any_installing(), "title": "System", "release_url": None,
                      "summary": None, "notes": notes}}  # the integration writes the text

    def descriptors(self) -> list[dict]:
        """Unavailable until there is a helper and the VM answered once: before that nothing true can be shown."""
        available = bool(self.data.get("answered")) and os.path.exists(self.helper_path)
        return [{"key": KEY, "platform": "update", "name": "System", "category": "diagnostic", "available": available}]

    def request_install(self) -> dict:
        if not self.ota.has_credentials():
            return {"ok": False, "error": "no_credentials"}
        if not os.path.exists(self.helper_path):
            return {"ok": False, "error": "unsupported"}
        if self._any_installing():
            return {"ok": False, "error": "in_progress"}
        self._pressed = self._fresh_press = True
        self.data.pop("refused", None)
        self._wake.set()
        return {"ok": True}

    # ---------------------------------------------------------------- state and reports
    def _save(self) -> bool:
        try:
            ota._write_json(self.state_path, self.data, 0o600)
        except OSError as err:
            LOG.warning("System OTA state save failed: %s", type(err).__name__)
            return False
        return True

    async def _changed(self) -> None:
        """Compared with what was sent, not with an earlier read: a helper can end between two steps."""
        now = self.entity_state()
        if now != self._sent and self._on_change:
            try:
                await self._on_change()
                self._sent = now
            except Exception as err:  # noqa: BLE001 - HA being away never stops the System OTA
                LOG.warning("System OTA state push failed: %s", type(err).__name__)

    def _request(self, path: str) -> tuple[str, str, str]:
        """(url, bearer, certificate fingerprint), the same as the OTA uses."""
        s = self.ota.settings()
        return s["url"] + path, self.ota.token(), s["fingerprint"]

    async def _check_401(self, err: BaseException) -> None:
        if self.ota._refused(err):
            await self.ota._changed()

    def _queue(self, part: str, number: str | None, result: str, stage: str, error: str) -> None:
        q = self.data.setdefault("unsent", [])
        del q[:-(MAX_UNSENT - 1)]
        q.append({"id": uuid.uuid4().hex, "sat_id": self.sat_id, "set": number, "part": part,
                  "result": result, "stage": stage[:200], "error": error[:200]})

    async def _flush(self) -> None:
        q, stuck = self.data.get("unsent") or [], set()
        for report in list(q):
            if report["part"] in stuck:  # the reports of one part arrive in their order
                continue
            url, bearer, fp = self._request("/v1/system/report")
            try:
                await self.ota.http.post_json(url, report, bearer, fp)
            except Exception as err:  # noqa: BLE001 - kept on the card and sent again
                LOG.warning("System OTA report %s failed: %s", report.get("result"), type(err).__name__)
                await self._check_401(err)
                # a server from before this part refuses it (400), or the part is damaged there (500): the others go on
                if isinstance(err, ota.Failure) and err.error in ("http 400", "http 500"):
                    stuck.add(report["part"])
                    continue
                return
            q.remove(report)
            self._save()

    async def _nothing_changed(self, part: str, what: str, number: str, stage: str, error: str) -> None:
        """A download, a preparation or a start that changed nothing: try again later with the times of the OTA,
        without end (dpkg in use or low voltage pass). The VM hears of each try: it counts them."""
        LOG.warning("System OTA %s %s %s refused at %s: %s", part, what, number, stage, error)
        last = self.data.setdefault("refused", {}).get(part) or {}
        failures = last.get("failures", 0) + 1 if last.get("what") == f"{what}:{number}" else 1
        self._retry_at[part] = self._clock() + RETRY_DELAYS_S[min(failures, len(RETRY_DELAYS_S)) - 1]
        self._queue(part, number, "refused", stage, error)
        self.data["refused"][part] = {"what": f"{what}:{number}", "failures": failures}
        self._save()
        await self._flush()

    def _may_try(self, part: str, what: str, number: str) -> bool:
        last = (self.data.get("refused") or {}).get(part) or {}
        return last.get("what") != f"{what}:{number}" or self._clock() >= self._retry_at.get(part, 0.0)

    async def _collect(self) -> None:
        """Reports what the helper left for the installation this agent started."""
        a = self.data.get("activating")
        if not a:
            return
        part = a["part"]
        res = self._result(part)
        fresh = res.get("set") == a["set"] and res.get("at") != a["before"]
        state = res.get("state")
        if fresh and state in FINAL:
            stage, error = str(res.get("step") or ""), str(res.get("error") or "")
        elif state == "installing" or self._clock() - self._since < ota.ACTIVATE_DEADLINE_S:
            if state == "installing":
                await self._recover_once(a)
            return  # an installation has no time limit
        else:  # the helper writes before it changes anything
            state, stage, error = "refused", "check", "lost"
        if state == "installed" and a.get("kind") == "bootstrap":
            self.data["bootstrap"] = {"set": a["set"], "previous": res.get("previous")}
        elif state == "installed" and part == PARTS[0]:
            self.data.pop("bootstrap", None)
        if state == "refused" and a.get("manual"):
            self._pressed = True  # nothing started: the press still stands
        self.data.pop("activating", None)
        await self._finished(part, a["what"], a["set"], state, stage, error)

    async def _recover_once(self, a: dict) -> None:
        """Stuck past the deadline: the helper's unit may have died without a restart of the satellite. One call for
        each installation; the helper does nothing while its unit runs."""
        if a.get("recovered") or self._clock() - self._since < ota.ACTIVATE_DEADLINE_S:
            return
        a["recovered"] = True
        if not self._save():  # before the helper: it restarts this agent, and without the mark we would call for ever
            del a["recovered"]
            return
        try:
            await self._run(a["part"], ["recover"])
        except Exception as err:  # noqa: BLE001 - the next start of the satellite recovers it
            LOG.warning("System OTA recover failed: %s", type(err).__name__)

    async def _run(self, part: str, args: list[str]) -> tuple[int, str]:
        return await (self._python_helper if part == "python" else self._helper)(args)

    async def _finished(self, part: str, what: str, number: str, result: str, stage: str, error: str) -> None:
        await self._ring_off()  # before the report: a VM that is away would hold the light on
        if result == "refused" and stage == "lock":
            pass  # the OTA holds the machine: still pending, nothing to tell, the next poll tries again
        elif result == "refused":
            await self._nothing_changed(part, what, number, stage, error)
        else:
            self.data.get("refused", {}).pop(part, None)
            self.data.get("prepared", {}).pop(part, None)
            self._queue(part, number, result, stage, error)  # saved with the pop: a cut in between loses nothing
            self._save()
            await self._flush()
        await self._changed()

    async def _ring_off(self) -> None:
        """`off` only clears what was asked from outside (`updating`), never the light of a conversation or an alarm.
        While the OTA installs, `updating` is its own. Owed on the card until the program takes it."""
        if not self.data.get("updating_lit"):
            self.data["updating_lit"] = True
            self._save()
        if not self.ota.data.get("activating") and await self.ota._ring({"acao": "ring", "state": "off"}):
            self.data.pop("updating_lit", None)
            self._save()

    async def _updating_light(self) -> None:
        """Said at each step while the helper installs or proves: a program that restarted has lost it, and a repeat
        does not move its time limit. An installation that this agent did not start gets its `off` here too."""
        if any(self._result(part).get("state") == "installing" for part in PARTS):
            await self.ota._ring({"acao": "ring", "state": "updating"})
            if not self.data.get("updating_lit"):
                self.data["updating_lit"] = True
                self._save()
        elif self.data.get("updating_lit") and not self.data.get("activating"):  # else _collect ends it
            await self._ring_off()

    async def _red_light(self) -> None:
        """Spec §12: the program shows the error light while the last installation of a part `failed` and the satellite
        is not well. Said at each step, so that a program that restarted gets it again. `refused` and `went_back` never
        turn it on."""
        states = [self._result(part).get("state") for part in {PARTS[0], *self._here()}]
        if "failed" in states:
            on = health_of(await self.ota._status(music=True)) != "ok"
            await self.ota._ring({"acao": "system_error", "on": on})
        elif ((any(state in ("installed", "went_back") for state in states) or not any(states))
              and (await self.ota._status(music=False) or {}).get("system_error")):
            # the program says what it shows: nothing to remember, a lost `off` goes again
            await self.ota._ring({"acao": "system_error", "on": False})

    # ---------------------------------------------------------------- the lists of the parts
    def _path(self, path: str) -> str:
        return os.path.join(self.root, path.lstrip("/"))

    def _read_packages(self) -> None:
        """Works out the list again only when dpkg's status or the sources changed. Runs in a thread."""
        folder = self._path("/etc/apt/sources.list.d")
        sources = [self._path("/etc/apt/sources.list"),
                   *sorted(glob.glob(f"{folder}/*.list") + glob.glob(f"{folder}/*.sources"))]
        status, extended = self._path("/var/lib/dpkg/status"), self._path("/var/lib/apt/extended_states")
        ours = ("/usr/local/bin", "/usr/local/sbin", "/opt")
        stamps = []
        for path in (status, extended, folder, *sources, *map(self._path, ours)):
            try:
                stamps.append((path, os.stat(path).st_mtime_ns))
            except OSError:
                stamps.append((path, None))
        if "packages" in self._snapshots and stamps == self._stamps["packages"]:
            return
        with open(status, encoding="utf-8", errors="replace") as f:
            doc = {"status": f.read(), "extended_states": _text(extended) or "", "sources": {}, "keyrings": {}}
        for path in sources:
            name, text = os.path.basename(path), _text(path)
            if text is None or not _NAME.fullmatch(name):
                continue
            text = _USER.sub("", text)
            doc["sources"][name] = text
            for key in _SIGNED_BY.findall(text):
                if not _KEY_PATH.fullmatch(key) or {".", ".."} & set(key.split("/")):
                    continue
                try:
                    with open(self._path(key), "rb") as f:
                        doc["keyrings"][key] = base64.b64encode(f.read()).decode()
                except OSError:
                    pass  # not readable by us: left out
        found = {}
        for where in ours:
            try:
                names = os.listdir(self._path(where))
            except OSError:
                continue
            found.update({f"{where}/{n}": n for n in names if _NAME.fullmatch(n)})
        owned = self._owned(sorted(found)) if found else set()
        doc["files"] = sorted({n for path, n in found.items() if path not in owned})
        self._keep("packages", doc, stamps)

    def _keep(self, part: str, doc: dict, stamps) -> None:
        raw = json.dumps(doc, sort_keys=True).encode()
        self._snapshots[part] = (hashlib.sha256(raw).hexdigest(), gzip.compress(raw, mtime=0))
        self._stamps[part] = stamps

    def _read_python(self) -> None:
        """The libraries that run now, read again only when their folder changed (an installation or an OTA). Runs in a
        thread."""
        sp = self._site_packages()
        stamps = None
        if sp:
            st = os.stat(sp)
            stamps = (os.path.realpath(sp), st.st_ino, st.st_mtime_ns)
        if "python" in self._snapshots and stamps == self._stamps["python"]:
            return
        found = {}
        for dist in importlib.metadata.distributions(path=[stamps[0]]) if stamps else []:
            try:
                meta = dist.metadata
                name, number = meta.get("Name"), meta.get("Version")  # `[]` of a missing key is deprecated
            except Exception:  # noqa: BLE001 - one damaged library is left out, not the list
                continue
            if name and number:
                found[re.sub(r"[-_.]+", "-", name).lower()] = number
        version = os.path.basename(os.path.dirname(sp)).removeprefix("python") if sp else ""
        self._keep("python", {"schema": 1, "python": version, "platform": platform.machine(), "packages": found},
                   stamps)

    async def _upload(self, part: str) -> None:
        digest, body = self._snapshots[part]
        which = "" if part == PARTS[0] else f"&part={part}"
        url, bearer, fp = self._request(f"/v1/system/packages?sat_id={self.sat_id}{which}")
        try:
            await self.ota.http.put_bytes(url, body, bearer, fp)
        except Exception as err:  # noqa: BLE001 - the next poll sends it
            LOG.warning("System OTA %s list not sent: %s", part, type(err).__name__)
            await self._check_401(err)
            return
        self.data.setdefault("uploaded", {})[part] = digest
        self._save()

    # ---------------------------------------------------------------- download and start
    async def _download(self, offer: dict) -> None:
        os.makedirs(self.downloads, exist_ok=True)
        wanted = {f"{i['sha256']}{SUFFIX[offer['part']]}": i for i in offer["install"]}
        for name in set(os.listdir(self.downloads)) - set(wanted):
            ota._rm(os.path.join(self.downloads, name))
        # the helper's own rule, checked before the card fills up
        size = sum(i["size"] for i in offer["install"])
        if self._free(self.downloads) < SPACE_FACTOR[offer["part"]] * size + SPACE_MARGIN:
            raise ota.Failure("check", "no space")
        for name, item in wanted.items():
            dest = os.path.join(self.downloads, name)
            if await asyncio.to_thread(_sha256_of, dest) == item["sha256"]:
                continue
            url, bearer, fp = self._request(item["url"])
            got = await self.ota.http.download(url, bearer, dest, fp, max_bytes=item["size"], pause=DOWNLOAD_PAUSE_S)
            if got != item["sha256"]:
                ota._rm(dest)
                raise ota.Failure("download", "sha256 mismatch")

    async def _cut_preparation(self) -> None:
        """A mark that this process did not make: the satellite or the agent stopped during a preparation, maybe because
        the work itself was too much (a watchdog). It counts as a refused try, so the next one waits, each time longer."""
        mark = self.data.get("preparing")
        if not mark or self._preparing:
            return
        self.data.pop("preparing")
        self._offer_manual[mark["part"]] = mark["manual"]  # the press of before the cut: it does not end the pause
        await self._nothing_changed(mark["part"], "install", mark["set"], "prepare", "interrupted")

    async def _prepare(self, offer: dict, key: str, manual: bool) -> bool:
        part, number = offer["part"], offer["set"]
        try:
            await self._download(offer)
        except ota.Failure as f:  # the files that are right stay for the next try
            await self._check_401(f)
            await self._nothing_changed(part, "install", number, f.stage, f.error)
            return False
        except Exception as err:  # noqa: BLE001
            await self._nothing_changed(part, "install", number, "download", type(err).__name__)
            return False
        plan = os.path.join(self.downloads, "plan.json")
        try:
            ota._write_json(plan, offer)
            self.data["preparing"] = {"set": number, "manual": manual, "part": part}
            if not self._save():  # without the mark a reboot could repeat this for ever (_cut_preparation)
                raise OSError
            self._preparing = True
            rc, out = await self._run(part, ["prepare", plan, self.downloads])
        except Exception as err:  # noqa: BLE001 - a full card or a helper that cannot start: the files wait
            self.data.pop("preparing", None)
            await self._nothing_changed(part, "install", number, "prepare", type(err).__name__)
            return False
        finally:
            self._preparing = False
        self.data.pop("preparing", None)
        f = ota._refusal(out, "args", rc)
        if rc != 0 and f.stage == "lock":  # locked: nothing was read, so the files wait for the next poll
            self._save()
            return False
        shutil.rmtree(self.downloads, ignore_errors=True)  # root has its own copy, or did not want these
        if rc != 0:
            await self._nothing_changed(part, "install", number, f.stage, f.error)
            return False
        self.data.setdefault("prepared", {})[part] = key
        self._save()
        return True

    def _body(self, st: dict | None, installing: bool) -> dict:
        body = {"sat_id": self.sat_id, "channel": self.ota.settings()["channel"], "set": self.installed_set(),
                "packages_sha256": self._snapshots["packages"][0], "board": self.board, "model": self.model,
                "health": "voice_off" if self._voice_off() else health_of(st), "installing": installing,
                "booted_at_boot_id": self.boot_id}
        if "python" in self._here() and "python" in self._snapshots:  # in every status: without it the VM closes it
            body["parts"] = {"python": {"set": self.installed_set("python"), "sha256": self._snapshots["python"][0],
                                        "can_back": self._can_back()}}
        if self._pressed:
            body["install_requested"] = True
        return body

    async def _start(self, part: str, what: str, number: str, args: list[str], st: dict | None,
                     still_safe: Callable[[dict | None], Awaitable[bool]], kind: str = "set") -> None:
        self.data["activating"] = {"part": part, "what": what, "set": number, "kind": kind,
                                   "before": self._result(part).get("at"),
                                   "manual": what == "install" and self._pressed}
        self._since = self._clock()
        self._save()  # before the helper: it may restart this agent. The OTA sees us busy from here
        url, bearer, fp = self._request("/v1/system/status")
        try:  # the VM must know before a reboot takes us away: it then expects us back
            await self.ota.http.post_json(url, self._body(st, True), bearer, fp)
        except Exception as err:  # noqa: BLE001 - a VM that is away does not stop an installation
            LOG.info("System OTA start not told: %s", type(err).__name__)
        await self._changed()
        # `updating` before the last look: with it on, the program takes no wake word that the restart would cut
        await self.ota._ring({"acao": "ring", "state": "updating"})
        if not await still_safe(await self.ota._status(music=True)):  # all that took time too
            self.data.pop("activating", None)
            self._save()
            await self._ring_off()
            await self._changed()
            return
        try:
            rc, out = await self._run(part, args)
        except Exception as err:  # noqa: BLE001
            rc, out = 2, f"friday-system-apply: refused at check: {type(err).__name__}"
        if rc == 0 and what == "install":
            self._pressed = False  # it started
        if rc != 0:  # refused before detaching
            self.data.pop("activating", None)
            f = ota._refusal(out, "check", rc)
            if "not prepared" in f.error:
                self.data.get("prepared", {}).pop(part, None)
            await self._finished(part, what, number, "refused", f.stage, f.error)
            return
        res = self._result(part)
        # each helper's own rule for "it is there already"
        there = self.installed_set(part) if part == "python" else (res.get("last") or {}).get("set")
        if what == "install" and there == number and res.get("state") != "installing":
            self.data.pop("activating", None)  # already installed: the helper writes nothing
            await self._finished(part, what, number, "installed", "", "")

    def _track_idle(self, st: dict | None) -> None:
        if not self.ota._safe(st, False) or self._streaming():
            self.idle_since, self._idle_mark = None, None
            return
        mark = st.get("ultima_abertura")
        if self.idle_since is None or mark != self._idle_mark:  # a conversation came and went between polls
            self.idle_since, self._idle_mark = self._clock(), mark

    async def _install(self, offer: dict, manual: bool) -> None:
        part, number = offer["part"], offer["set"]
        if (number == self.installed_set(part) or self.ota.data.get("activating")
                or not self._may_try(part, "install", number)):
            return
        key = hashlib.sha256(json.dumps([number, sorted(i["sha256"] for i in offer["install"]),
                                         sorted(offer["remove"])]).encode()).hexdigest()
        if self.data.get("prepared", {}).get(part) != key:
            # that takes minutes, maybe an hour: a reminder can be near by now, or the set stopped. Ask the VM again
            if await self._prepare(offer, key, manual):
                self._wake.set()
            return
        async def safe(st: dict | None) -> bool:
            self._track_idle(st)
            if health_of(st) != "ok" or self.ota.ready_to_install():  # a sick satellite does not start; the OTA first
                return False
            if manual:  # the rule of the OTA: never in the middle of a conversation
                return self.ota._safe(st, True)
            now = self._clock()
            return self.idle_since is not None and now - self.idle_since >= IDLE_S and now >= self._not_before

        st = await self.ota._status(music=True)
        if await safe(st):
            await self._start(part, "install", number, ["install", number], st, safe, offer["kind"])

    async def _go_back(self, offer: dict) -> None:
        """Without the 30 min and on a sick satellite too: it is the cure. Never in a conversation. After a fault it waits
        for a reminder of the next hour, except with a dead program, which cannot say it; the owner's does not wait."""
        part, number = offer["part"], offer["set"]
        if (number != self.installed_set(part) or self.ota.data.get("activating")
                or not self._may_try(part, "go_back", number)):
            return
        async def safe(st: dict | None) -> bool:
            if self._voice_off() or st is not None and not offer["manual"] and self._clock() < self._not_before:
                return False
            return self.ota._safe(st, True) or (st is None and await self.ota._program_stopped())

        st = await self.ota._status(music=True)
        if await safe(st):
            await self._start(part, "go_back", number, ["go-back"], st, safe)

    # ---------------------------------------------------------------- the step
    def _note(self, offer: dict) -> None:
        if offer["reason"] in ("send_packages", "installing"):
            return  # the VM has not looked yet: what it said before stays
        if offer["action"] == "go_back" or offer["reason"] == "up_to_date":
            latest, notes = None, []  # "up to date" may name a set that changes nothing here
        else:
            latest = offer["latest"]
            notes = offer["notes"]
            if not notes and latest == self.data.get("latest"):
                notes = self.data.get("notes") or []  # an answer without the list: the same set as before
        self.data["latest"], self.data["notes"], self.data["part"] = latest, notes, offer["part"]

    async def step(self) -> None:
        try:
            await self._look()
        finally:  # also when the VM does not answer
            await self._changed()

    async def _look(self) -> None:
        self.updating()  # sees the end of one installation, so that the next one gets its own time limit
        await self._red_light()  # first: the lights need no VM
        await self._updating_light()
        if not self.ota.has_credentials() or not os.path.exists(self.helper_path):
            return
        await self._collect()
        await self._cut_preparation()
        await self._flush()
        installing, here = self._any_installing(), self._here()
        for part, read in (("packages", self._read_packages), ("python", self._read_python)):
            if part not in here or installing and part in self._snapshots:
                continue
            try:
                await asyncio.to_thread(read)
            except Exception as err:  # noqa: BLE001 - an older list still says what we have
                LOG.warning("System OTA %s list not read: %s", part, type(err).__name__)
        if PARTS[0] not in self._snapshots:
            return  # without the other list the status goes out, without that part
        st = await self.ota._status(music=True)
        self._track_idle(st)
        pressed, fresh = self._pressed, self._fresh_press
        body = self._body(st, installing)
        url, bearer, fp = self._request("/v1/system/status")
        try:
            offer = parse_offer(await self.ota.http.post_json(url, body, bearer, fp))
        except Exception as err:  # noqa: BLE001 - the VM may be down: try again next poll
            LOG.info("System OTA offer unavailable: %s", type(err).__name__)
            await self._check_401(err)
            return
        self._not_before = self._clock() + offer["not_before"]
        if not installing:  # also with an offer of the other part
            asked = {*offer["send"], *([offer["part"]] if offer["reason"] == "send_packages" else [])}
            for part, (digest, _) in list(self._snapshots.items()):
                # `packages` also when it changed; another part only when asked: an older server cannot take it
                if part in asked or part == PARTS[0] and self.data.get("uploaded", {}).get(part) != digest:
                    await self._upload(part)
        self._note(offer)
        self.data["answered"] = True
        self._save()
        await self.ota._pending(self.ota.has_update(), st)
        await self._changed()  # before an installation, which can take an hour
        if installing or offer["reason"] in ("send_packages", "installing"):
            return  # the VM has not looked
        # a new press, here or on the page, ends the pause of a failed try, once
        part = offer["part"]
        if fresh:
            self._retry_at, self._fresh_press = {}, False
        elif offer["manual"] and not self._offer_manual.get(part):
            self._retry_at.pop(part, None)
        self._offer_manual[part] = offer["manual"]
        if pressed:  # told one time: said again and again, the next press would be no news for the VM
            self._pressed = False
        if offer["reason"] in ("up_to_date", "auto_off", "blocked") or offer["action"] == "go_back":  # not a wait
            shutil.rmtree(self.downloads, ignore_errors=True)
        if self._voice_off() or part not in here:
            return  # switched off by the owner: it says so and installs nothing
        if offer["action"] == "install":
            await self._install(offer, offer["manual"])  # only the VM knows which set the press is for
        elif offer["action"] == "go_back":
            await self._go_back(offer)

    async def startup(self) -> None:
        """The helper's own unit finishes what a reboot stopped. Here only the ring and HA show it."""
        await self._updating_light()  # the saved intention alone says nothing about the helper
        if self._any_installing():
            await self._changed()

    async def run(self) -> None:
        try:
            await self.startup()
        except Exception as err:  # noqa: BLE001
            LOG.warning("System OTA start failed: %s", type(err).__name__)
        while True:
            self._wake.clear()  # before the step: what asks for another one during it is not lost
            try:
                await self.step()
            except Exception as err:  # noqa: BLE001 - the loop never dies
                LOG.warning("System OTA step failed: %s", type(err).__name__)
            try:
                await asyncio.wait_for(self._wake.wait(),
                                       ota.ACTIVATING_POLL_S if self.data.get("activating") else POLL_SATELLITE_S)
            except asyncio.TimeoutError:
                pass
