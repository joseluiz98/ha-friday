"""Provisioning of a newly adopted satellite (spec 2026-11-05 §6.3, §9, §10).

After the spoken-code adoption the integration does, in order: `info` (ask the satellite who it is), `registry`
(satellites.json, what used to be hand-written), `sync_key` (the nightly-upload key on the server VM), `update`
(the frozen bootstrap contract: an old image gets the current agent), `ota_credentials` (the satellite's own OTA token,
issued by the VM), `ota_converge` (the satellite installs the release of its channel through the OTA and the step waits
for it; plan 2026-11-10 Task 16, spec §7), `voices` and `onboarding` (the satellite tests the wake word and opens the
presentation conversation). Each step has up to 3 attempts; the state of every
step is persisted so a reload or a Home Assistant restart never repeats a finished step.

The legacy satellite (no `provisioned` key in its subentry) never enters here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import functools
import json
import logging
import os
import re
import threading
import time
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.logbook import async_log_entry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.storage import Store

from .const import CONF_AREA_ID, DEVICE_KIND_SERVER, DOMAIN
from .entity import SETTINGS_AREA

_LOGGER = logging.getLogger(__name__)

SATELLITES_JSON = "/share/friday/satellites.json"  # constant so tests can point it elsewhere
STORE_KEY = "friday.provisioning"
STEPS = ("info", "registry", "sync_key", "update", "ota_credentials", "ota_converge", "voices", "onboarding")
ATTEMPTS = 3
STEP_ATTEMPTS = {"ota_converge": 1}  # the satellite and the VM retry an OTA on their own schedule (15 min, 1 h…)
OTA_CONVERGE_TIMEOUT_S = 1800
OTA_POLL_S = 10
OTA_SLOW_S = 300
RETRY_DELAYS = (5, 30, 120)  # wait before attempt 2, attempt 3 (the third value is spare)
BUNDLE_TIMEOUT_S = 480  # download (300) + restart wait (120) + margin
CONNECT_WAIT_S = 90

DONE, FAILED = "done", "failed"


# Every change is a read-modify-write from an executor thread; an area change writes the room and the player at once.
_REGISTRY_LOCK = threading.RLock()


def _locked(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _REGISTRY_LOCK:
            return fn(*args, **kwargs)
    return wrapper


class StepError(Exception):
    """A step failed; the message is a short reason for the log."""


@_locked
def write_registry(path: str, sat_id: str, fields: dict[str, Any], defaults: dict[str, Any] | None = None) -> None:
    """Merge `fields` into the satellite's entry of satellites.json; other entries untouched. Atomic, 600, and a
    `.bak.<date>` copy the first time the file is changed each day."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict):
        raise StepError("registry_corrupt")
    entry = dict(data.get(sat_id) or defaults or {})
    entry.update(fields)
    if data.get(sat_id) == entry:
        return
    data[sat_id] = entry
    _save_registry(path, data)


@_locked
def set_registry_field(path: str, sat_id: str, field: str, value: str) -> None:
    """Changes one field of a satellite already registered (it has the port password): an unknown id never creates a
    line, so a satellite removed meanwhile stays removed."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return
    if isinstance(data, dict) and isinstance(data.get(sat_id), dict):
        write_registry(path, sat_id, {field: value})


def set_registry_room(path: str, sat_id: str, room: str) -> None:
    """The room the voice reads follows the device's area in HA."""
    set_registry_field(path, sat_id, "comodo", room)


def set_registry_name(path: str, sat_id: str, name: str) -> None:
    """The name the owner gave the satellite in HA (`name_by_user`, "" = none): the VM names the satellite with it in
    its notices when no room is known."""
    set_registry_field(path, sat_id, "name_by_user", name)


def set_registry_player(path: str, sat_id: str, player: str) -> None:
    """The player the voice plays music on for this satellite."""
    set_registry_field(path, sat_id, "player", player)


def satellite_id(device) -> str | None:
    """`sat-xxxxxx` of a F.R.I.D.A.Y. satellite device, None for anything else (the Server included)."""
    for domain, ident in getattr(device, "identifiers", ()):
        if domain == DOMAIN and isinstance(ident, str) and ident.startswith("sat-"):
            return ident
    return None


def _write_room(hass: HomeAssistant, sat_id: str, room: str) -> None:
    """File I/O off the loop, as a tracked task (callers and tests can wait for it)."""
    async def _job() -> None:
        await hass.async_add_executor_job(set_registry_room, SATELLITES_JSON, sat_id, room)

    hass.async_create_task(_job(), f"friday registry room {sat_id}")


def _write_name(hass: HomeAssistant, sat_id: str, name: str) -> None:
    async def _job() -> None:
        await hass.async_add_executor_job(set_registry_name, SATELLITES_JSON, sat_id, name)

    hass.async_create_task(_job(), f"friday registry name {sat_id}")


def device_area_listener(hass: HomeAssistant) -> Callable:
    """18/11: the device's area is the single truth for the satellite's room, whoever set it (the form with the code,
    the presentation conversation, or the user on the device page): every change rewrites satellites.json. The name
    the owner gives the device (`name_by_user`) is mirrored there the same way."""
    @callback
    def _on(event) -> None:
        changes = event.data.get("changes") or {}
        if event.data.get("action") != "update" or not ({"area_id", "name_by_user"} & set(changes)):
            return
        device = dr.async_get(hass).async_get(event.data.get("device_id"))
        sat_id = satellite_id(device) if device else None
        if sat_id is None:
            return
        if "area_id" in changes:
            area = ar.async_get(hass).async_get_area(device.area_id) if device.area_id else None
            _write_room(hass, sat_id, area.name if area else "")
        if "name_by_user" in changes:
            _write_name(hass, sat_id, device.name_by_user or "")
    return _on


def sync_registry_rooms(hass: HomeAssistant, entry) -> None:
    """At setup: satellites.json catches up with areas and names changed while the integration was not listening."""
    areas = ar.async_get(hass)
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        sat_id = satellite_id(device)
        if sat_id is not None:
            area = areas.async_get_area(device.area_id) if device.area_id else None
            _write_room(hass, sat_id, area.name if area else "")
            _write_name(hass, sat_id, device.name_by_user or "")


@_locked
def remove_from_registry(path: str, sat_id: str) -> None:
    """The satellite left the house: its line (with the port password) goes away; other entries untouched."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return
    if isinstance(data, dict) and data.pop(sat_id, None) is not None:
        _save_registry(path, data)


def _save_registry(path: str, data: dict) -> None:
    if os.path.exists(path):
        bak = f"{path}.bak.{time.strftime('%Y%m%d')}"
        if not os.path.exists(bak):
            with open(path, "rb") as src, open(bak, "wb") as dst:
                dst.write(src.read())
            os.chmod(bak, 0o600)
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


CLOSE_SETTLE_S = 3  # the voice enrollment opens right after the presentation closes; `ready` waits for it


async def forget_steps(hass, sat_id: str) -> None:
    """The satellite forgot its home: everything has to run again when it is adopted back."""
    store: Store = Store(hass, 1, STORE_KEY)
    data = await store.async_load() or {}
    if data.pop(sat_id, None) is not None:
        await store.async_save(data)


async def forget_satellite(hass, entry, subentry_id: str, sat_id: str) -> None:
    """Factory reset confirmed by the satellite itself: device, entities, registry line and steps go away. It comes back
    as a new device, through the spoken code."""
    await forget_steps(hass, sat_id)
    hass.data.get(DOMAIN, {}).get("orchestrators", {}).pop(sat_id, None)
    await hass.async_add_executor_job(remove_from_registry, SATELLITES_JSON, sat_id)
    hass.config_entries.async_remove_subentry(entry, subentry_id)
    async_log_entry(hass, f"Satellite {sat_id}", "factory reset: removed from Home Assistant", DOMAIN)


class Orchestrator:
    """One per adopted satellite; survives config entry reloads (kept in hass.data)."""

    def __init__(self, hass: HomeAssistant, sat_id: str, subentry_id: str, sleep: Callable = asyncio.sleep) -> None:
        self.hass, self.sat_id, self.subentry_id = hass, sat_id, subentry_id
        self._sleep = sleep
        self._store: Store = Store(hass, 1, STORE_KEY)
        self._lock = asyncio.Lock()
        self.info: dict = {}
        self.people: list[str] = []
        self.ready_pending = False  # the area was chosen; waiting for the presentation conversation to close

    # ---- helpers
    def _entry(self):
        return next(e for e in self.hass.config_entries.async_entries(DOMAIN) if self.subentry_id in e.subentries)

    def connection(self):
        return self._entry().runtime_data.get(self.subentry_id)

    def server_connection(self):
        for c in self._entry().runtime_data.values():
            hello = c.hello
            if c.connected and hello is not None and hello.device.get("kind") == DEVICE_KIND_SERVER:
                return c
        return None

    async def _wait_connected(self, timeout: float = CONNECT_WAIT_S):
        waited = 0.0
        while waited <= timeout:
            c = self.connection()
            if c is not None and c.connected:
                return c
            await self._sleep(2)
            waited += 2
        raise StepError("satellite_offline")

    async def _load(self) -> dict:
        return (await self._store.async_load()) or {}

    async def _save_step(self, step: str, status: str, reason: str | None = None) -> None:
        data = await self._load()
        rec = data.setdefault(self.sat_id, {"steps": {}, "failed": {}})
        rec["steps"][step] = status
        if status == FAILED:
            rec["failed"][step] = reason or "error"
        else:
            rec["failed"].pop(step, None)
        await self._store.async_save(data)

    async def steps_state(self) -> dict:
        return ((await self._load()).get(self.sat_id) or {}).get("steps", {})

    async def say(self, keys: list[str]) -> None:
        """Pre-recorded phrase on the satellite; if it is not connected or refuses, nothing else depends on it."""
        c = self.connection()
        if c is None or not c.connected:
            return
        try:
            await c.send("say", timeout=15, keys=keys)
        except HomeAssistantError as err:
            _LOGGER.debug("Satellite %s phrase %s not played: %s", self.sat_id, keys, err)

    def _log(self, message: str) -> None:
        async_log_entry(self.hass, f"Satellite {self.sat_id}", message, DOMAIN)

    # ---- steps
    async def _step_info(self) -> None:
        c = await self._wait_connected()
        self.info = await c.send("provision_info", timeout=15)
        if not self.info.get("program_password"):
            raise StepError("no_info")

    def _need_info(self) -> dict:
        if not self.info:
            raise StepError("no_info")
        return self.info

    async def _step_registry(self) -> None:
        info = self._need_info()
        await self.hass.async_add_executor_job(
            write_registry, SATELLITES_JSON, self.sat_id,
            {"ip": info.get("ip", ""), "senha": info["program_password"]}, {"comodo": ""})

    async def _step_sync_key(self) -> None:
        info = self._need_info()
        server = self.server_connection()
        if server is None:
            raise StepError("server_offline")
        res = await server.send("register_sync_key", timeout=20, sat_id=self.sat_id, pubkey=info.get("sync_pubkey", ""))
        await self._deliver_sync_host_key((res or {}).get("host_key"))

    async def _deliver_sync_host_key(self, host_key) -> bool:
        """The satellite pins the VM's SSH host key for its nightly upload (never accepted blindly on first contact).
        The host is the one the satellite's upload script uses (`sync_host`, from its own endereco_friday), so the
        satellite never has to guess. Returns True when pinned."""
        if not host_key:
            _LOGGER.error("Satellite %s: the server handed no SSH host key; its nightly upload stays blocked", self.sat_id)
            return False
        host = self.info.get("sync_host")
        if not host:
            _LOGGER.warning("Satellite %s reports no upload address: VM host key not pinned", self.sat_id)
            return False
        c = await self._wait_connected()
        try:
            await c.send("set_sync_host_key", timeout=15, host=host, key=host_key)
        except HomeAssistantError as err:
            if str(err) == "unknown_command":  # an image older than this: pinned on reconnect after its update
                _LOGGER.info("Satellite %s cannot pin the VM host key yet (old agent)", self.sat_id)
                return False
            raise
        return True

    async def pin_sync_host_key(self) -> bool:
        """An already paired satellite whose agent reports `sync_host_known: false`: the VM host key is read (read-only
        on the server: authorized_keys is not rewritten) and pinned; no other step runs again."""
        server = self.server_connection()
        if server is None:
            raise StepError("server_offline")
        c = await self._wait_connected()
        self.info = await c.send("provision_info", timeout=15)
        res = await server.send("sync_host_key", timeout=20)
        return await self._deliver_sync_host_key((res or {}).get("host_key"))

    async def _bundle(self, kind: str) -> dict:
        server = self.server_connection()
        if server is None:
            raise StepError("server_offline")
        bundle = await server.send("prepare_bundle", timeout=120, kind=kind, sat_id=self.sat_id)
        c = await self._wait_connected()
        await c.send("apply_bundle", timeout=BUNDLE_TIMEOUT_S, kind=kind, url=bundle["url"], sha256=bundle["sha256"])
        return bundle

    async def _step_update(self) -> None:
        await self._bundle("update")
        await self._wait_connected()  # the agent restarts itself after an update

    async def issue_ota_credentials(self) -> None:
        """The VM issues the satellite's OTA token (shown once) and the satellite keeps it with the VM url."""
        server = self.server_connection()
        if server is None:
            raise StepError("server_offline")
        cred = await server.send("ota_issue_token", timeout=20, sat_id=self.sat_id)
        if not isinstance(cred, dict) or not cred.get("token") or not cred.get("url") or not cred.get("fingerprint"):
            raise StepError("no_token")
        c = await self._wait_connected()
        await c.send("ota_set_credentials", timeout=20, token=cred["token"], url=cred["url"],
                     fingerprint=cred["fingerprint"])

    async def _step_ota_credentials(self) -> None:
        await self.issue_ota_credentials()

    async def _ota_device(self, server) -> tuple[dict, str | None]:
        st = await server.send("ota_status", timeout=20)
        dev = (st.get("devices") or {}).get(self.sat_id) or {}
        return dev, (st.get("targets") or {}).get(dev.get("channel") or "stable")

    @staticmethod
    def _at_least(installed, target) -> bool:
        def key(t):
            m = re.match(r"^v(\d+)\.(\d+)\.(\d+)$", t or "")
            return tuple(int(x) for x in m.groups()) if m else None
        a, b = key(installed), key(target)
        return a is not None and b is not None and a >= b

    async def _step_ota_converge(self) -> None:
        """Until the satellite runs the release of its channel (or a newer one): it reports `installed` to the VM. A
        transient failure is retried by the satellite itself inside the window; a rollback ends the step."""
        server = self.server_connection()
        if server is None:
            raise StepError("server_offline")
        dev, target = await self._ota_device(server)
        if not target or self._at_least(dev.get("installed"), target):
            return
        before = dev.get("last_report")
        c = await self._wait_connected()
        try:
            await c.send("ota_install", timeout=20)
        except HomeAssistantError as err:
            if str(err) != "in_progress":  # an install already running: wait for it like ours
                raise
        await self.say(["updating"])
        deadline = time.monotonic() + OTA_CONVERGE_TIMEOUT_S
        waited, slow = 0, False
        while waited < OTA_CONVERGE_TIMEOUT_S and time.monotonic() < deadline:
            await self._sleep(OTA_POLL_S)
            waited += OTA_POLL_S
            if waited >= OTA_SLOW_S and not slow:
                slow = True
                await self.say(["update_slow"])
            try:
                dev, now_target = await self._ota_device(server)
            except HomeAssistantError:
                continue  # the VM busy or restarting: keep waiting
            target = now_target or target
            if self._at_least(dev.get("installed"), target):
                return
            rep = dev.get("last_report") or {}
            if rep != before and rep.get("result") == "rolled_back":
                raise StepError(f"ota_rolled_back: {rep.get('stage') or '?'}")
        raise StepError("ota_timeout")

    async def _step_voices(self) -> None:
        try:
            bundle = await self._bundle("voices")
        except HomeAssistantError as err:
            if str(err) == "source_missing":  # no voices on the VM yet: nothing to deliver, not a failure
                self.people = []
                return
            raise
        self.people = [p for p in bundle.get("people", []) if isinstance(p, str)]

    async def _step_onboarding(self) -> None:
        failed = sorted((await self._load()).get(self.sat_id, {}).get("failed", {}), key=STEPS.index)
        areas = [{"id": a.id, "name": a.name} for a in ar.async_get(self.hass).async_list_areas()
                 if a.name != SETTINGS_AREA]  # it is not a room
        c = await self._wait_connected()
        facts = {"areas": areas, "known_voices": self.people, "failed_steps": failed}
        device = next((d for d in dr.async_entries_for_config_entry(dr.async_get(self.hass), self._entry().entry_id)
                       if satellite_id(d) == self.sat_id), None)
        current = ar.async_get(self.hass).async_get_area(device.area_id) if device and device.area_id else None
        if current is not None and current.name != SETTINGS_AREA:  # 18/11: chosen with the code: the voice does not ask
            facts["current_area"] = {"id": current.id, "name": current.name}
        await c.send("start_onboarding", timeout=30, facts=facts)

    # ---- running
    async def _attempt(self, step: str) -> None:
        fn = getattr(self, f"_step_{step}")
        last: Exception | None = None
        for n in range(STEP_ATTEMPTS.get(step, ATTEMPTS)):
            if n:
                await self._sleep(RETRY_DELAYS[n - 1])
            try:
                await fn()
                await self._save_step(step, DONE)
                return
            except (HomeAssistantError, StepError, KeyError, OSError) as err:
                last = err
                _LOGGER.warning("Provisioning %s step %s attempt %s failed: %s", self.sat_id, step, n + 1, err)
        reason = str(last) or type(last).__name__
        await self._save_step(step, FAILED, reason)
        self._log(f"provisioning step {step} failed: {reason}")
        await self.say(["step_failed"])
        persistent_notification.async_create(
            self.hass, f"Satellite {self.sat_id}: the step '{step}' failed ({reason}). "
                       "Call friday.retry_provisioning to try again.",
            title="F.R.I.D.A.Y. satellite setup", notification_id=f"friday_provisioning_{self.sat_id}_{step}")

    async def run(self, retry: bool = False) -> None:
        """Run the pending steps (all of them for a new satellite; only the failed ones with retry=True)."""
        if self._lock.locked():
            return
        async with self._lock:
            state = await self.steps_state()
            for step in STEPS:
                if state.get(step) == DONE:
                    continue
                if retry and state.get(step) != FAILED:
                    continue
                if step in ("registry", "sync_key") and not self.info:
                    try:
                        await self._step_info()  # a retried run in a fresh process has no info yet
                    except (HomeAssistantError, StepError) as err:
                        await self._save_step(step, FAILED, f"no_info: {err}")
                        continue
                persistent_notification.async_dismiss(self.hass, f"friday_provisioning_{self.sat_id}_{step}")
                await self._attempt(step)
                state = await self.steps_state()

    # ---- the area answer
    async def area_selected(self, area_id: str) -> None:
        areas = ar.async_get(self.hass)
        area = areas.async_get_area(area_id)
        if area is None:
            _LOGGER.warning("Satellite %s picked an unknown area", self.sat_id)
            return
        entry = self._entry()
        sub = entry.subentries[self.subentry_id]
        await self.hass.async_add_executor_job(write_registry, SATELLITES_JSON, self.sat_id, {"comodo": area.name})
        dev = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=entry.entry_id, config_subentry_id=self.subentry_id, identifiers={(DOMAIN, self.sat_id)})
        dr.async_get(self.hass).async_update_device(dev.id, area_id=area_id)
        self._log(f"placed in {area.name}")
        self.ready_pending = True
        # last: this reloads the entry; `provisioned` flips when the presentation conversation closes
        self.hass.config_entries.async_update_subentry(
            entry, sub, title=f"Satellite {area.name}", data={**sub.data, CONF_AREA_ID: area_id})

    async def conversation_closed(self) -> None:
        """Called when the satellite's program_state goes back to idle: the satellite says `ready` once (only when no
        step failed) and the subentry becomes provisioned."""
        if not self.ready_pending:
            return
        await self._sleep(CLOSE_SETTLE_S)
        c = self.connection()
        if not self.ready_pending or (c is not None and getattr(c, "state", {}).get("program_state", "idle") != "idle"):
            return  # reopened (the voice enrollment right after the presentation): the next idle tries again
        self.ready_pending = False
        failed = any(v == FAILED for v in (await self.steps_state()).values())
        if not failed:
            await self.say(["ready"])
        entry = self._entry()
        sub = entry.subentries[self.subentry_id]
        self.hass.config_entries.async_update_subentry(entry, sub, data={**sub.data, "provisioned": True})
