"""F.R.I.D.A.Y. satellite agent: mirrors the voice program's settings to Home Assistant."""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import secrets

import aiohttp
from aiohttp import web

from friday_agent_core import notices
from friday_agent_core.cpu import CpuUsage
from friday_agent_core.server import AgentCore

from . import capabilities as cap
from . import diagnostics as diagmod
from . import eq as eqmod
from . import hardware as hw
from . import local, mic_watch, negatives, ota, wake_rates, pairing, provision, recordings, server_watch
from . import ring_preview, room_sensors, system_ota, usb_watch
from . import wifi
from .announce import Keeper, lan_ip as _lan_ip
from . import power as power_mod
from .power import Power
from .kernel_log import KernelLog
from .program import ProgramClient, ProgramError

LOG = logging.getLogger("friday_satellite_agent")
CONFIG = os.environ.get("FRIDAY_SAT_CONFIG", "/etc/friday-satelite/config.json")
TIMERS = os.environ.get("FRIDAY_SAT_TIMERS", "/home/jose/satelite/estado/timers.json")


def read_timers() -> list | None:
    try:
        with open(TIMERS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
ETC_DIR = os.path.dirname(CONFIG)  # /etc/friday-satelite: pairable, ha_token, mic
_exit = os._exit  # replaced in tests
# versioned layout (OTA, spec 2026-11-10); a satellite of the old layout until its first OTA install: ~/satelite
PROGRAM_DIR = os.environ.get("FRIDAY_SAT_PROGRAM_DIR") or next(
    (d for d in ("/opt/friday/current/program", "/home/jose/satelite") if os.path.isdir(d)), "/home/jose/satelite")
BUNDLES = os.path.expanduser("~/.friday-agent/bundles")
APPLY_AGENT = ["sudo", "-n", "/usr/local/sbin/friday-agent-apply"]
ID_FILE = os.environ.get("FRIDAY_SAT_ID_FILE", "/etc/friday-satelite/id")
SYNC_STAMP = os.environ.get("FRIDAY_SAT_SYNC_STAMP", "/home/jose/.friday_sync_ok")  # written by the sync script
RECORDINGS = os.environ.get("FRIDAY_SAT_RECORDINGS", "/home/jose/gravacoes/ativacoes")
PORT = int(os.environ.get("FRIDAY_AGENT_PORT", "8701"))
COUNTERS = os.path.expanduser("~/.friday-agent/counters.json")  # today's counts survive an agent restart
NOTICES = os.path.expanduser("~/.friday-agent/notices.json")  # owner notices kept until Home Assistant takes them
CALIBRATION_ROUTE = "/v1/speaker_gate/calibrate"  # the VM route of the voice-check calibration (OTA bearer)
POLL_S = 20


def _read_settings() -> tuple[str, int]:
    with open(CONFIG, encoding="utf-8") as f:  # only the keys we need; never logged
        cfg = json.load(f)
    return cfg["senha_porta_local"], int(cfg.get("porta_local", 8700))


def _sat_id() -> str:
    with open(ID_FILE, encoding="utf-8") as f:
        return f.read().strip()


class VoiceSwitch:
    """The "Voice Program" switch. Its state is whether the program really runs (derived from `program_state`),
    not the intent file: the systemd ExecCondition can skip the service (no supported audio device) while the
    intent says on (spec 2026-11-17-diagnostic-sensors). The intent file stays the agent's memory of what was asked."""

    def __init__(self, power: Power, refresh) -> None:
        self.power = power
        self._refresh = refresh  # async (origin) -> None: re-reads the program and publishes the real state
        self._tasks: list[asyncio.Task] = []  # the background wait of the last command (courtesy or start)

    @staticmethod
    def derive(changes: dict) -> dict:
        """Adds `voice_enabled` to the changes of a refresh (the program's state is in them)."""
        changes["voice_enabled"] = power_mod.voice_running(changes.get("program_state"))
        return changes

    async def _voice_off(self) -> None:
        try:
            await self.power.set_voice(False)
            await self._refresh("ha")  # the courtesy wait is over and the program stopped: publish it
        except Exception as err:  # noqa: BLE001
            LOG.warning("voice off failed: %s", type(err).__name__)

    async def _voice_on(self) -> None:
        try:
            await self.power.await_start()  # logs why when the program never comes up
            await self._refresh("ha")
        except Exception as err:  # noqa: BLE001
            LOG.warning("voice on wait failed: %s", type(err).__name__)

    async def set(self, enabled: bool) -> dict:
        if self.power.updating():
            await self._refresh("ha")
            return {"ok": False, "error": "updating"}
        for t in self._tasks:
            t.cancel()  # a newer command replaces a pending wait
        self._tasks.clear()
        res = {"ok": True}
        if enabled:
            res = await self.power.set_voice(True)  # returns once the service is started: HA waits 10 s for a reply
            if res.get("ok"):
                self._tasks.append(asyncio.create_task(self._voice_on()))
        else:
            self.power.persist(False)  # durable before the (up to 120 s) wait
            self._tasks.append(asyncio.create_task(self._voice_off()))
        await self._refresh("ha")  # publishes what is true now, not what was asked
        return res if not res.get("ok") else {"ok": True}


def calibration_device(dados) -> str | None:
    """The room the program sent with its `calibracao` event (`comodo`), or None (an old program, or no room set)."""
    device = dados.get("device") if isinstance(dados, dict) else None
    return device.strip()[:40] or None if isinstance(device, str) else None


async def upload_calibration(updater, path: str, last_try: bool = False, device: str | None = None) -> str:
    """Sends the voice-check calibration wav to the VM (OTA bearer and pinned certificate, as the negatives do).
    "ok" or "final" (a 4xx is final): the wav is deleted. "retry" (offline, no credentials, 5xx): the wav is kept for
    one retry at the next connect; with `last_try` it is deleted and the result is "dropped". Never raises, never
    logs the bearer. `device` is the satellite's room: the VM names it in the calibration notices."""
    if not os.path.exists(path):
        return "dropped"
    outcome = "retry"
    try:
        s, token = updater.settings(), updater.token()
        if s["url"] and s["fingerprint"] and token:
            with open(path, "rb") as f:
                body = f.read()
            import aiohttp
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as http:
                async with http.post(f"{s['url']}{CALIBRATION_ROUTE}", params={"sat_id": updater.sat_id, **({"device": device} if device else {})},
                                     data=body,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "audio/wav"},
                                     ssl=updater.http._ssl(s["fingerprint"])) as r:
                    status = r.status
            if status == 200:
                outcome = "ok"
            elif 400 <= status < 500:
                outcome = "final"
                LOG.warning("calibration upload refused: http %s", status)
            else:
                LOG.warning("calibration upload failed: http %s", status)
        else:
            LOG.warning("calibration upload waits: no OTA credentials")
    except Exception as err:  # noqa: BLE001 - offline VM, cut upload, unreadable file: the next connect retries
        LOG.warning("calibration upload failed: %s", type(err).__name__)
    if outcome == "retry" and last_try:
        outcome = "dropped"
    if outcome != "retry":
        try:
            os.remove(path)
        except OSError:
            pass
    return outcome


async def calibrate_voice_check(program) -> dict:
    """The press of "Calibrate voice check": the program's answer, with its reason when it refuses (busy while
    the program is not idle) so HA shows it; a program that does not answer is "unavailable"."""
    try:
        reply = await program.command({"acao": "calibrate_voice_check"})
    except (ProgramError, aiohttp.ClientError, OSError, TimeoutError):
        return {"ok": False, "error": "unavailable"}
    if not isinstance(reply, dict) or not reply.get("ok"):
        reason = (reply.get("erro") or reply.get("error")) if isinstance(reply, dict) else None
        return {"ok": False, "error": reason or "error"}
    return {"ok": True}


def sync_stamp_mtime(path: str | None = None) -> float | None:
    """mtime of the last whole recordings upload (one os.stat); None = no stamp."""
    try:
        return os.stat(path or SYNC_STAMP).st_mtime
    except OSError:
        return None


async def read_program(program, mapper, memo: dict) -> dict | None:
    """What the voice program says now, as state changes; None = it answered but could not be read (keep the last).
    A program that does not answer gives `program_state: off` and None for every key that came from it."""
    status = await program.status()
    if status is None:
        memo["cfg"] = None
        return mapper.down_state()
    try:
        memo["cfg"] = await program.get_config()
        memo["ww"] = await program.wakewords()
    except (ProgramError, OSError):
        return None
    return mapper.state(memo["cfg"], memo["ww"], status, sync_stamp_mtime())


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    token, program_port = _read_settings()
    if not isinstance(token, str) or not token.strip():
        LOG.error("senha_porta_local in %s is empty", CONFIG)
        raise SystemExit("missing local port password")
    sat_id = _sat_id()
    program = ProgramClient(token, f"http://127.0.0.1:{program_port}")
    # `token` above is the program's local password (program <-> agent, loopback). The token HA must present is a
    # different thing: the one HA issued at adoption, or - legacy satellites paired by hand - that same password.
    pairable = pairing.pairing_state(ETC_DIR) == "pairable"
    # while pairable nobody can know the agent token: a random one that is never disclosed
    ha_token = secrets.token_urlsafe(32) if pairable else pairing.agent_token(ETC_DIR, {"senha_porta_local": token})
    session = pairing.PairingSession() if pairable else None
    zc_box: list = []
    board = cap.read_board(os.path.join(ETC_DIR, "audio_board"))  # read once: after a swap MicWatch starts the agent again
    outbox = notices.Outbox(NOTICES)
    mapper, tracker = cap.Mapper(board=board), cap.Tracker(path=COUNTERS, outbox=outbox)
    memo: dict = {"cfg": None, "ww": [], "state": {"program_state": "off", **tracker.counters(),
                                                   "sw_version": cap.VERSION, "wifi_change": "idle"}}
    device = {"id": sat_id, "kind": "satellite", "name": f"Satellite {sat_id}",
              "model": cap.model_for_board(board), "sw_version": cap.VERSION}

    async def power_log(message: str) -> None:
        await core.push_log(message, {})

    async def sleep_and_refresh(seconds: float) -> None:
        """Power waits on the program coming up or going down: re-read it each second instead of the 20 s poll."""
        await asyncio.sleep(seconds)
        try:
            await refresh("agent")
        except Exception as err:  # noqa: BLE001 - a failed read must not break the wait
            LOG.warning("refresh during wait failed: %s", type(err).__name__)

    power = Power(program_state=lambda: memo["state"].get("program_state"), log=power_log, sleep=sleep_and_refresh,
                  updating=lambda: system.updating())
    preview = ring_preview.RingPreview(program.command, lambda: memo["state"].get("program_state"))
    voice = VoiceSwitch(power, lambda origin: refresh(origin))
    memo["state"]["voice_enabled"] = power_mod.voice_running(memo["state"]["program_state"])

    async def apply_agent(stage: str) -> int:
        return await power_mod.run_command(APPLY_AGENT + [stage])

    async def ota_changed() -> None:
        changes = updater.entity_state()
        memo["state"].update(changes)
        await core.push_state(changes, "agent")

    updater = ota.OtaClient(sat_id, program, on_change=ota_changed, legacy_version=cap.VERSION)
    memo["state"].update(updater.entity_state())

    async def system_changed() -> None:
        changes = system.entity_state()
        memo["state"].update(changes)
        await core.push_state(changes, "agent")

    system = system_ota.SystemOtaClient(sat_id, updater, streaming=system_ota.moonlight_running, board=board,
                                        model=cap.model_for_board(board), voice_off=lambda: not power.enabled,
                                        on_change=system_changed)
    memo["state"].update(system.entity_state())

    prov = provision.Provisioner(
        etc_dir=ETC_DIR, config_path=CONFIG, ssh_dir=os.path.expanduser("~/.ssh"), program_dir=PROGRAM_DIR,
        bundles_dir=BUNDLES, voices_dir=os.path.expanduser("~/vozes"), models_dir=os.path.expanduser("~/modelos"),
        program=program, restart_program=power.restart_program, apply_agent=apply_agent,
        exit_fn=lambda code: _exit(code), ip_fn=lambda: _lan_ip(), ota_credentials=updater.has_credentials,
        release=lambda: ota.installed()[0], versioned=lambda: os.path.islink(ota.CURRENT))
    memo["state"]["sync_host_known"] = prov.sync_host_known()  # False: HA delivers the VM host key on connect

    def _args(cmd: dict) -> dict:
        return cmd["args"] if isinstance(cmd.get("args"), dict) else cmd

    async def do_provision_info(cmd: dict) -> dict:
        return await prov.info()

    async def do_apply_bundle(cmd: dict) -> dict:
        a = _args(cmd)
        return await prov.apply_bundle(a.get("kind"), a.get("url"), a.get("sha256"))

    async def do_start_onboarding(cmd: dict) -> dict:
        return await prov.start_onboarding(_args(cmd).get("facts"))

    async def do_factory_reset(cmd: dict) -> dict:
        return await prov.factory_reset(_args(cmd).get("level"))

    async def do_set_sync_host_key(cmd: dict) -> dict:
        a = _args(cmd)
        res = await prov.set_sync_host_key(a.get("host"), a.get("key"))
        known = prov.sync_host_known()
        if memo["state"].get("sync_host_known") != known:
            memo["state"]["sync_host_known"] = known
            await core.push_state({"sync_host_known": known}, "agent")
        return res

    async def do_ota_install(cmd: dict) -> dict:
        if (cmd.get("key") or _args(cmd).get("key")) == system_ota.KEY:
            return system.request_install()
        return updater.request_install()

    async def do_ota_set_credentials(cmd: dict) -> dict:
        a = _args(cmd)
        res = await asyncio.to_thread(updater.set_credentials, a.get("token"), a.get("url"),
                                      a.get("fingerprint"))
        await ota_changed()
        return res

    async def do_say(cmd: dict) -> dict:
        keys = _args(cmd).get("keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            return {"ok": False, "error": "invalid"}
        return {"ok": await prov.say(keys)}

    async def do_press(cmd: dict) -> dict:
        key = cmd.get("key")
        if key == "reset_network":
            return await prov.factory_reset(1)
        if key == "reset_home":
            return await prov.press_reset_home()
        if key == "reboot":
            return await power.reboot()
        if key == "restart_program":
            return await power.restart_program()
        if key == "ring_preview":
            return preview.start()
        if key == "learn_tv_direction":
            return await program.command({"acao": "learn_tv_direction"})
        if key == "calibrate_voice_check":
            return await calibrate_voice_check(program)
        return {"ok": False, "error": "unknown_key"}

    room = room_sensors.Monitor(room_sensors.RoomSensors(), lambda v: room_state(v), lambda: room_caps())
    memo["sent_caps"] = None
    equalizer = eqmod.Equalizer()

    def capabilities() -> list[dict]:
        return (cap.controls_from_config(memo["cfg"] or {}, memo["ww"], board=board) + cap.room_descriptors(room.keys)
                + equalizer.descriptors() + ota.OtaClient.descriptors() + system.descriptors())

    async def room_state(values: dict) -> None:
        memo["state"].update(values)
        await core.push_state(values, "agent")

    async def room_caps() -> None:
        memo["sent_caps"] = capabilities()  # the poll must not announce the same change again
        await core.push_capabilities()

    async def refresh(origin: str) -> None:
        changes = await read_program(program, mapper, memo)
        if changes is None:
            return
        voice.derive(changes)
        timers = await asyncio.to_thread(read_timers)
        if timers is not None:
            changes.update(cap.timers_state(timers))
        changes.update(tracker.counters())
        memo["state"].update(changes)
        for key in mapper.program_keys:  # the program stopped: no value, so none in the hello either
            if key in changes and changes[key] is None:
                memo["state"].pop(key, None)
        await core.push_state(changes, origin)

    refresh = cap.serialized(refresh)  # poll, events and HA sets never interleave

    async def do_set(cmd: dict) -> dict:
        if cmd.get("key") == "voice_enabled":
            return await voice.set(bool(cmd.get("value")))
        if cmd.get("key") == "ota_channel":
            res = await asyncio.to_thread(updater.set_channel, cmd.get("value"))
            await ota_changed()
            return res
        if cmd.get("key") in eqmod.BANDS:
            res = await equalizer.apply({cmd["key"]: cmd.get("value")})
            memo["state"].update(equalizer.state())
            await core.push_state(equalizer.state(), "ha")
            return res
        cfg = memo["cfg"]
        if cfg is None:
            return {"ok": False, "error": "program_down"}
        plan = mapper.to_program(cfg, cmd.get("key"), cmd.get("value"))
        if plan is None:
            return {"ok": False, "error": "unknown_key"}
        try:
            if "config" in plan:
                if plan["config"]:  # empty = nothing to change (record_ambient on with a custom window)
                    tracker.mark_ha(plan["config"])
                    await program.put_config(plan["config"])
            else:
                name, mode = plan["wakeword"]
                tracker.mark_ha(["modo_friday", "palavras_extras"])
                await program.set_wakeword(name, modo=mode)
        except ProgramError as err:
            return {"ok": False, "error": "rejected" if err.status in (400, 409) else "program_error"}
        except (OSError, TimeoutError):
            return {"ok": False, "error": "program_down"}
        await refresh("ha")
        return {"ok": True}

    changer = wifi.Changer()
    network = hw.NetworkFacts()  # one for the whole run: the nmcli reading is kept between samples
    wifi_tasks: set = set()

    async def wifi_report(status: str, message: str | None = None) -> None:
        memo["state"]["wifi_change"] = status
        if status in ("ok", "rolled_back"):  # the network changed, maybe under the same address and route
            network.forget()
        await core.push_state({"wifi_change": status}, "agent")
        if message:
            await core.push_log(message, {})

    async def wifi_job(ssid: str, password: str, server_host) -> None:
        try:
            await wifi_report("running")
            result = await changer.set_wifi(ssid, password, server_host)
            if result.get("ok"):
                await wifi_report("ok", "Wi-Fi changed")
            else:
                await wifi_report("rolled_back", "Wi-Fi change failed; previous network restored")
        except Exception as err:  # noqa: BLE001 - never log args (password)
            LOG.error("wifi change crashed: %s", type(err).__name__)
            await changer.recover()
            await wifi_report("rolled_back", "Wi-Fi change failed; previous network restored")

    async def do_wifi(cmd: dict) -> dict:
        args = cmd.get("args")
        if not isinstance(args, dict) or not wifi.nmcli_available():
            return {"ok": False, "error": "unsupported"}
        ssid, password = args.get("ssid"), args.get("password")
        if not wifi.valid_credentials(ssid, password):
            return {"ok": False, "error": "invalid"}
        if memo["state"].get("wifi_change") == "running":
            return {"ok": False, "error": "busy"}
        host = args.get("server_host") or core.last_peer
        # a background task owned by the agent: a dropped websocket (the IP may change) cannot cancel it
        task = asyncio.create_task(wifi_job(ssid, password, host))
        wifi_tasks.add(task)
        task.add_done_callback(wifi_tasks.discard)
        memo["state"]["wifi_change"] = "running"
        return {"ok": True, "data": {"status": "started"}}

    calibration_pending: dict[str, str | None] = {}  # uploads that failed on the link (path -> room): one retry at the next connect
    background: set = set()  # fire-and-forget tasks: the loop keeps only weak references to them

    def spawn(coro) -> None:
        task = asyncio.create_task(coro)
        background.add(task)
        task.add_done_callback(background.discard)

    async def calibration_job(path: str, device: str | None = None) -> None:
        if await upload_calibration(updater, path, device=device) == "retry":
            calibration_pending[path] = device

    async def calibration_on_connect() -> None:
        for path, device in list(calibration_pending.items()):
            calibration_pending.pop(path, None)
            await upload_calibration(updater, path, last_try=True, device=device)

    async def drain_notices_now() -> None:
        try:
            await notices.drain(core, outbox)
        except Exception as err:  # noqa: BLE001 - the notice loop retries
            LOG.warning("owner notices not delivered: %s", type(err).__name__)

    async def on_event(tipo: str, dados: dict) -> None:
        if tipo == "calibracao":  # the program's 60 s capture, in a background task (the event loop never waits)
            path = dados.get("arquivo") if isinstance(dados, dict) else None
            if isinstance(path, str) and path:
                spawn(calibration_job(path, calibration_device(dados)))
            return
        out = tracker.on_event(tipo, dados)
        if tipo == "onboarding":
            spawn(prov.on_onboarding(dados.get("resultado")))
        if not out:
            return
        if out.get("notice"):
            spawn(drain_notices_now())  # pushed now when linked; otherwise kept for the next connect
            return
        if "config" in out:
            await refresh(out["origin"])
            return
        if out.get("state"):
            memo["state"].update(out["state"])
            await core.push_state(out["state"], "voice")
        if out.get("event"):
            await core.push_event(*out["event"])

    core = AgentCore(ha_token, device, capabilities, lambda: dict(memo["state"]), {"set": do_set, "press": do_press, "wifi_set": do_wifi,
                      "provision_info": do_provision_info, "apply_bundle": do_apply_bundle,
                      "start_onboarding": do_start_onboarding, "say": do_say, "factory_reset": do_factory_reset,
                      "set_sync_host_key": do_set_sync_host_key,
                      "diagnostics": diagmod.make_handler(CONFIG, lambda: dict(memo["state"])),
                      "ota_install": do_ota_install, "ota_set_credentials": do_ota_set_credentials})

    async def timers_watch() -> None:
        """Timers file changed (created/cancelled/finished): refresh at once instead of waiting the poll."""
        last = None
        while True:
            try:
                mtime = os.stat(TIMERS).st_mtime
            except OSError:
                mtime = None
            if last is not None and mtime != last:
                try:
                    await refresh("voice")
                except Exception as err:  # noqa: BLE001
                    LOG.warning("timers refresh failed: %s", type(err).__name__)
            last = mtime
            await asyncio.sleep(2)

    async def poll() -> None:
        while True:
            try:
                await refresh("agent")
                caps = capabilities()
                if memo["sent_caps"] is not None and caps != memo["sent_caps"]:
                    await core.push_capabilities()
                memo["sent_caps"] = caps
            except Exception as err:  # noqa: BLE001
                LOG.warning("poll failed: %s", type(err).__name__)
            await asyncio.sleep(POLL_S)

    kernel_log = KernelLog()  # one for the agent: the hardware loop and the USB watchdog share it

    def kernel_71() -> int | None:
        return kernel_log.since_boot("usb_71") if kernel_log.read() else None

    async def hardware_loop() -> None:
        cpu_usage = CpuUsage()  # one for the whole run: CPU Usage is the difference between two samples
        while True:
            try:
                changes = await hw.sample_async(with_network=wifi.nmcli_available(), cpu=cpu_usage,
                                                kernel_log=kernel_log, network=network)
                memo["state"].update(changes)
                await core.push_state(changes, "agent")
            except Exception as err:  # noqa: BLE001
                LOG.warning("hardware sample failed: %s", type(err).__name__)
            await asyncio.sleep(hw.SAMPLE_S)

    async def room_loop() -> None:
        while True:
            try:
                await room.step()
            except Exception as err:  # noqa: BLE001
                LOG.warning("room sensors failed: %s", type(err).__name__)
            await asyncio.sleep(room_sensors.READ_S)

    async def midnight() -> None:
        while True:
            now = datetime.datetime.now()
            nxt = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=1, microsecond=0)
            await asyncio.sleep((nxt - now).total_seconds())
            changes = tracker.reset_day()
            memo["state"].update(changes)
            await core.push_state(changes, "system")

    await asyncio.to_thread(room.prime)
    await power.startup()
    if await asyncio.to_thread(equalizer.detect):
        await equalizer.startup()
        memo["state"].update(equalizer.state())
    if await changer.recover():  # an attempt interrupted by an agent restart is rolled back
        memo["state"]["wifi_change"] = "rolled_back"
    async def speak_code() -> None:
        """Pairing mode: ring in setup colors and the code, spoken now and every 60 s until adopted."""
        while True:
            delay = 60
            try:
                await program.command({"acao": "ring", "state": "setup"})
                keys = ["setup_mode", "pairing_code"] + [f"digit_{d}" for d in session.code]
                await program.command({"acao": "play_phrases", "keys": keys})
            except Exception as err:  # noqa: BLE001 - the program may still be starting
                LOG.warning("pairing prompt failed: %s", type(err).__name__)
                delay = 5
            await asyncio.sleep(delay)

    async def finish_pairing() -> None:
        await asyncio.sleep(1.0)  # let the HTTP reply leave first
        try:
            await program.command({"acao": "ring", "state": "off"})
        except Exception:  # noqa: BLE001
            pass
        for zc_ in zc_box:
            zc_.close()  # goodbye packet; the restarted agent announces state=paired
        _exit(3)  # the unit has Restart=always: comes back with the new token

    async def on_paired(new_token: str) -> None:
        await asyncio.to_thread(pairing.persist_pairing, ETC_DIR, new_token)
        LOG.info("paired with Home Assistant; restarting to load the new token")
        asyncio.create_task(finish_pairing())

    async def on_negatives(seconds: float) -> dict:
        st = await asyncio.to_thread(os.stat, os.path.dirname(os.path.dirname(negatives.DEST)))  # the home's owner, to hand the folder over
        return await negatives.fetch(updater, min(max(seconds, 60.0), 1800.0), owner=(st.st_uid, st.st_gid))

    async def on_wake_rates(body: dict) -> dict:
        return await wake_rates.upload(updater, body)

    async def on_wake_rates_result(body: dict) -> dict:
        return await wake_rates.result(updater, body)

    app = local.make_app(token, on_event, core.app(), on_negatives, on_wake_rates, on_wake_rates_result)
    if pairable:
        pairing.add_routes(app, session, sat_id, on_paired)
    # 21/11: satellites adopted with the spoken code are called by HA with ha_token; legacy ones (hand-paired)
    # present the local password. Both open the recordings routes.
    recordings.add_routes(app, (ha_token, token), RECORDINGS)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    keeper = Keeper(sat_id, PORT, "pairable" if pairable else "paired", zc_box)
    try:
        async def busy() -> bool:
            status = await program.status() or {}
            return bool(system.updating() or status.get("voice_learning")
                        or memo["state"].get("program_state") in ("listening", "conversation"))

        microphone = mic_watch.MicWatch(
            board, lambda: cap.read_board(os.path.join(ETC_DIR, "audio_board")), busy,
            lambda b: mic_watch.fetch(updater, b), power.restart_program, mic_watch.send_voices,
            lambda: _exit(3), lambda message: core.push_log(message, {}))
        tasks = [poll(), midnight(), microphone.run(), hardware_loop(), room_loop(), timers_watch(),
                 server_watch.ServerWatch(CONFIG, program).run(), keeper.run(), updater.run(), system.run(),
                 # 14 (tv-proof): owner notices drained on every connect and every 60 s; calibration retry on connect
                 notices.notice_loop(core, outbox, every_s=60.0, on_connect=calibration_on_connect),
                 # 17/11: USB watchdog of the XVF3800 (does nothing on the Jabra)
                 usb_watch.run(lambda: cap.read_board(os.path.join(ETC_DIR, "audio_board")), program, core,
                               kernel_71, usb_watch.UsbWatch(drops=lambda: kernel_log.today("usb_drop")),
                               lambda: power_mod.run_command(power_mod.REBOOT),
                               state=memo["state"], installing=system.updating)]
        if pairable:
            tasks.append(speak_code())
        await asyncio.gather(*tasks)
    finally:
        keeper.close()


if __name__ == "__main__":
    asyncio.run(main())
