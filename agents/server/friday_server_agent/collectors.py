"""Pure collectors for the F.R.I.D.A.Y. Server agent (no I/O)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from . import cost, reminders
from .commands import RESTART_DESCRIPTOR
from .voice_switch import DESCRIPTOR
from friday_agent_core import version as _version
from friday_agent_core.notices import KINDS
from friday_agent_core.cpu import parse_loadavg

VERSION = _version.installed_version(_version.FILE)


def vm_metrics(meminfo: str, loadavg: str, statvfs: tuple, uptime: str, ncpu: int,
               cpu_pct: float | None = None) -> dict:
    """statvfs = (f_frsize, f_blocks, f_bfree, f_bavail); percentage computed like df.
    cpu_pct = CPU Usage from the /proc/stat delta (None on the first sample); the load average is only an attribute.
    `ncpu` stays in the signature for the callers (no longer used)."""
    mem = {}
    for line in meminfo.splitlines():
        m = re.match(r"(MemTotal|MemAvailable):\s+(\d+)\s*kB", line)
        if m:
            mem[m.group(1)] = int(m.group(2))
    total = mem.get("MemTotal", 0)
    mem_pct = round(100 * (total - mem.get("MemAvailable", 0)) / total, 1) if total else None
    mem_attrs = ({"available_mb": mem.get("MemAvailable", 0) // 1024, "total_mb": total // 1024}
                 if total else None)
    _, blocks, bfree, bavail = statvfs
    used = blocks - bfree
    disk = round(100 * used / (used + bavail), 1) if used + bavail else None
    since = datetime.now(timezone.utc) - timedelta(seconds=float(uptime.split()[0]))
    since = since.replace(second=0, microsecond=0)
    return {"vm_memory_pct": mem_pct, "vm_memory_pct_attributes": mem_attrs,
            "vm_cpu_usage_pct": cpu_pct, "vm_cpu_usage_pct_attributes": parse_loadavg(loadavg),
            "vm_disk_pct": disk, "vm_uptime_since": since.isoformat()}


def conversation_open(log_text: str) -> bool:
    """Copied from /opt/friday/status/friday_status.py (conversation_open): open only if the
    last connect/disconnect line is a connect."""
    aberta = False
    for linha in log_text.splitlines():
        if "cliente desconectado" in linha:
            aberta = False
        elif "cliente conectado" in linha:
            aberta = True
    return aberta


LUCID_ATTRS = ("date", "status", "cost_usd", "turns_in", "facts_added", "facts_corrected",
               "directives_changed", "discarded")


ACTIVITY_STALE_S = 90


def activity_view(activity: dict | None, now: float) -> dict | None:
    """activity = the bot's /srv/friday/state/activity.json (sessions open, brain turns in flight,
    heartbeat every 20 s). None when absent/unreadable (caller falls back to the log rule).
    A stale heartbeat means the bot is not running: nothing is open."""
    if not isinstance(activity, dict):
        return None
    try:
        age = now - float(activity["updated_at"])
        sessions = len(activity.get("sessions") or [])
        brain = int(activity.get("brain_turns") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    if age > ACTIVITY_STALE_S:
        return {"conversation_open": False, "sessions": 0, "brain_turns": 0}
    return {"conversation_open": sessions > 0, "sessions": sessions, "brain_turns": brain}


def is_busy(activity: dict | None, now: float, log_tail) -> bool:
    """Restart guard: busy with an open session OR a brain turn in flight. Without a readable
    activity file, the old log rule; `log_tail()` returning None raises OSError (fail closed)."""
    view = activity_view(activity, now)
    if view is not None:
        return view["conversation_open"] or view["brain_turns"] > 0
    text = log_tail()
    if text is None:
        raise OSError("no log")
    return conversation_open(text)


def status_metrics(status: dict) -> dict:
    """status = JSON of GET :8800/v1/status plus `conversation_open` added by the agent."""
    lucid = status.get("lucid") or {}
    views = status.get("memory_views") or {}
    lucid_attrs = {k: lucid[k] for k in LUCID_ATTRS if k in lucid} or None
    watcher = status.get("memory_watcher")
    if not isinstance(watcher, dict) or not isinstance(watcher.get("degraded"), bool):
        watcher = None  # no proof (log unreadable): unknown, never a false "ok"
    return {
        "brain_ready": bool(status.get("ready")) if "ready" in status else None,
        "brain_last_dream": status.get("last_dream"),
        "brain_restarted_in_process": status.get("restarted_in_process"),
        "brain_version": status.get("openclaw_version"),
        "brain_memory_watcher_degraded": watcher["degraded"] if watcher else None,
        "brain_memory_watcher_degraded_attributes": (
            {"since": watcher.get("since"), "reason": watcher.get("reason")} if watcher else None),
        "lucid_last_run": lucid.get("finished_at"),
        "lucid_last_run_attributes": lucid_attrs,
        "memory_views_mode": views.get("mode"),
        "conversation_open": status.get("conversation_open"),
        "conversation_open_attributes": status.get("conversation_open_attributes"),
    }


def status_changes(status: dict) -> dict:
    """Like status_metrics, but omits conversation_open when the agent could not compute it
    (transient docker logs failure), so a valid value is not overwritten by None."""
    out = status_metrics(status)
    if "conversation_open" not in status:
        out.pop("conversation_open")
        out.pop("conversation_open_attributes")
    return out


class Source:
    """Tracks consecutive failures of one sample source; after `limit` failures its keys go to None."""

    def __init__(self, keys, limit: int = 3) -> None:
        self.keys = list(keys)
        self.limit = limit
        self.failures = 0

    def ok(self, changes: dict) -> dict:
        self.failures = 0
        return changes

    def failed(self) -> dict:
        self.failures += 1
        return {k: None for k in self.keys} if self.failures == self.limit else {}


def proxmox_metrics(node_status: dict, smart: dict, last_vzdump: dict, backup_runs: list | None = None,
                    storage: dict | None = None, guests: dict | None = None) -> dict:
    mem = (node_status.get("data") or {}).get("memory") or {}
    avail = mem.get("available", mem.get("free"))
    total = mem.get("total")
    ok = isinstance(avail, (int, float)) and isinstance(total, (int, float)) and total > 0
    mem_pct = round(100 * (total - avail) / total, 1) if ok else None
    mem_attrs = {"available_mb": int(avail // 1048576), "total_mb": int(total // 1048576)} if ok else None
    found = re.findall(r"Temperature:\s+(\d+)", (smart.get("data") or {}).get("text") or "")
    data = last_vzdump.get("data") or []
    end = data[0].get("endtime") if data else None
    backup = datetime.fromtimestamp(end, timezone.utc).isoformat() if end else None
    status = data[0].get("status") if data else None
    return {"host_memory_usage_pct": mem_pct, "host_memory_usage_pct_attributes": mem_attrs, "nvme_temperature": int(found[0]) if found else None,
            "last_backup": backup, "last_backup_attributes": {"status": status} if status else None,
            **backup_guest_metrics(backup_runs or [], guests or {}), **backup_storage_metrics(storage or {}),
            **backup_space_metrics(backup_runs or [], storage or {})}


_FINISHED = re.compile(r"Finished Backup of VM (\d+)")


def backup_guest_metrics(runs: list, guests: dict) -> dict:
    """13/11/2026: the job end time (last_backup) hides a guest whose dump failed while another one worked (VM 101
    had no backup on 12-13/11 and the sensor showed today). State = the OLDEST of each guest's last successful dump,
    so any guest falling behind ages the sensor; a guest with no success in the runs read makes it unknown.
    runs = [(task, [log line text, ...]), ...] for the latest vzdump tasks (the read-only token can read task logs
    with Sys.Audit, but listing backup files needs VM.Backup); guests = {"data": [{vmid, template}, ...]}."""
    newest: dict[str, int] = {}
    for task, lines in runs:
        when = task.get("endtime") or task.get("starttime")
        if not isinstance(when, (int, float)):
            continue
        for line in lines:
            m = _FINISHED.search(line)
            if m:
                newest[m.group(1)] = max(newest.get(m.group(1), 0), int(when))
    ids = sorted({str(g["vmid"]) for g in guests.get("data") or [] if g.get("vmid") is not None
                  and not g.get("template")}) or sorted(newest)
    if not ids:
        return {"backup_oldest_guest": None, "backup_oldest_guest_attributes": None}
    per = {i: (datetime.fromtimestamp(newest[i], timezone.utc).isoformat() if i in newest else None) for i in ids}
    missing = [i for i in ids if i not in newest]
    oldest = None if missing else datetime.fromtimestamp(min(newest[i] for i in ids), timezone.utc).isoformat()
    return {"backup_oldest_guest": oldest, "backup_oldest_guest_attributes": {"guests": per, "missing": missing}}


def backup_storage_metrics(storage: dict) -> dict:
    d = storage.get("data") or {}
    total, used, avail = d.get("total"), d.get("used"), d.get("avail")
    if not isinstance(total, (int, float)) or not total or not isinstance(used, (int, float)):
        return {"backup_storage_used_pct": None, "backup_storage_used_pct_attributes": None}
    return {"backup_storage_used_pct": round(used * 100 / total, 1),
            "backup_storage_used_pct_attributes": {"available_gb": round(avail / 1e9, 1)}
            if isinstance(avail, (int, float)) else None}


_ARCHIVE = re.compile(r"archive file size: ([\d.]+)\s*([KMGT]?)B")
_UNIT = {"": 1, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
BACKUP_MARGIN = 1.1  # an archive grows a little each night


def backup_space_metrics(runs: list, storage: dict) -> dict:
    """11/12/2026: VM 101 grew from 11 to 20 GB, an aborted run left 19 GB behind and the backup disk filled; the
    used-% sensor only crossed its line when it was too late. vzdump writes the new archive BEFORE pruning the old
    one, so the next run fits only if the free space holds one more archive of every guest. Size = the newest
    "archive file size" of each guest in the task logs (an archive line belongs to the next "Finished Backup of VM
    N" line; a failed guest has none). State = True when available < sizes x margin, None when unknown."""
    newest: dict[str, float] = {}
    for _task, lines in runs:  # newest run first
        size = None
        for line in lines:
            a = _ARCHIVE.search(line)
            if a:
                size = float(a.group(1)) * _UNIT[a.group(2)]
                continue
            f = _FINISHED.search(line)
            if f and size is not None:
                newest.setdefault(f.group(1), size)
                size = None
    avail = (storage.get("data") or {}).get("avail")
    if not newest or not isinstance(avail, (int, float)):
        return {"backup_space_short": None, "backup_space_short_attributes": None}
    need = sum(newest.values())
    return {"backup_space_short": avail < need * BACKUP_MARGIN,
            "backup_space_short_attributes": {"next_run_gb": round(need / 1e9, 1),
                                              "available_gb": round(avail / 1e9, 1)}}


def recordings_volume_metrics(sentinel_present: bool | None) -> dict:
    """11/12/2026: after a host crash the VM started before the recordings HDD was mounted on the host, and virtiofs
    exported the empty folder underneath: the satellites' uploads (recordings and voices) failed for two nights.
    The sentinel file exists only on the HDD; None = this server has no recordings folder at all."""
    return {"recordings_volume_missing": None if sentinel_present is None else not sentinel_present}


def stamp_iso(mtime: float | None) -> str | None:
    return datetime.fromtimestamp(int(mtime), timezone.utc).isoformat() if mtime is not None else None


def wakeword_pipeline_metrics(cache_mtime: float | None, satellites) -> dict:
    """Nightly wake-word cache (09/11/2026; every satellite since 18/11). cache = stamp featcache_nightly.sh touches
    only after caching every pending day of every satellite; satellites = its registry wwt-featcache.json
    {"<sat_id>": "<YYYY-MM-DD, that satellite's newest cached day>"}, anything else -> {}. Each satellite reports its own upload
    (recordings_sync_last_ok), so the office-only upload stamp left the server."""
    ok = isinstance(satellites, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in satellites.items())
    return {"wakeword_cache_last_ok": stamp_iso(cache_mtime),
            "wakeword_cache_last_ok_attributes": {"satellites": dict(satellites) if ok else {}}}


# Keep equal to voice_gateway/tts_saude.py (the agent cannot import it; tests/agents/test_server_collectors.py checks).
TTS_LIMITE_SEGUIDAS = 3
TTS_EXPIRA_S = 7 * 86400


def tts_health_metrics(state, now: float) -> dict:
    """Spec 2026-11-24 goal 5: TTS keeps failing. `state` = the bot's tts-health.json ({} = no attempt ever recorded,
    so nothing is failing; None or anything malformed = unreadable, so unknown, never a false "ok"). On from the 3rd
    consecutive failure (timers and announcements share the streak), off at the next good TTS, and expired after 7 days
    with no TTS attempt."""
    if not isinstance(state, dict):
        return {"tts_failing": None, "tts_failing_attributes": None}
    if not state:
        return {"tts_failing": False, "tts_failing_attributes": {"consecutive": 0}}
    seguidas, ultima, desde = state.get("seguidas"), state.get("ultima_tentativa"), state.get("desde")
    if isinstance(seguidas, bool) or not isinstance(seguidas, int) or isinstance(ultima, bool) \
            or not isinstance(ultima, (int, float)):
        return {"tts_failing": None, "tts_failing_attributes": None}
    vivo = now - ultima <= TTS_EXPIRA_S
    return {"tts_failing": bool(vivo and seguidas >= TTS_LIMITE_SEGUIDAS),
            "tts_failing_attributes": {"consecutive": seguidas,
                                       "since": stamp_iso(desde) if isinstance(desde, (int, float)) else None,
                                       "last_error": state.get("ultimo_erro"), "origin": state.get("origem")}}


VOICE_DESCRIPTOR = DESCRIPTOR


def capabilities(proxmox: bool) -> list[dict]:
    def s(key, name, **kw):
        return {"key": key, "platform": kw.pop("platform", "sensor"), "name": name,
                "available": kw.pop("available", True), **kw}

    diag = {"category": "diagnostic"}
    m = {"state_class": "measurement"}
    return [
        s("vm_memory_pct", "Memory Usage", unit="%", icon="mdi:memory", **m, **diag),
        s("vm_cpu_usage_pct", "CPU Usage", unit="%", icon="mdi:cpu-64-bit", **m, **diag),
        s("vm_disk_pct", "VM disk", unit="%", icon="mdi:harddisk", **m, **diag),
        s("vm_uptime_since", "VM up since", device_class="timestamp", **diag),
        s("brain_ready", "Brain ready", platform="binary_sensor", device_class="connectivity", **diag),
        s("brain_last_dream", "Brain last dream", device_class="timestamp", **diag),
        s("brain_restarted_in_process", "Brain restarted in process", platform="binary_sensor", **diag),
        s("brain_memory_watcher_degraded", "Brain memory watcher degraded", platform="binary_sensor",
          device_class="problem", **diag),
        s("brain_version", "Brain version", **diag),
        s("lucid_last_run", "Lucid Dreaming last run", device_class="timestamp", **diag),
        s("memory_views_mode", "Memory views mode", **diag),
        s("wakeword_cache_last_ok", "Wake word feature cache last OK", device_class="timestamp", **diag),
        s("conversation_open", "Conversation open", platform="binary_sensor", **diag),
        s("tts_failing", "TTS failing", platform="binary_sensor", device_class="problem", **diag),
        s("host_memory_usage_pct", "Proxmox host memory usage", unit="%", icon="mdi:memory",
          available=proxmox, **m, **diag),
        s("nvme_temperature", "Proxmox NVMe temperature", unit="°C", device_class="temperature",
          available=proxmox, **m, **diag),
        s("last_backup", "Proxmox backup job last run", device_class="timestamp", available=proxmox, **diag),
        s("backup_oldest_guest", "Proxmox backup oldest guest", device_class="timestamp", available=proxmox,
          **diag),
        s("backup_storage_used_pct", "Proxmox backup storage used", unit="%", icon="mdi:harddisk",
          available=proxmox, **m, **diag),
        s("backup_space_short", "Proxmox backup space short", platform="binary_sensor", device_class="problem",
          available=proxmox, **diag),
        s("recordings_volume_missing", "Recordings volume missing", platform="binary_sensor",
          device_class="problem", **diag),
        *cost.descriptors(),
        cost.BUDGET_DESCRIPTOR,
        {**VOICE_DESCRIPTOR, "available": True},
        {**RESTART_DESCRIPTOR, "available": True},
        reminders.DESCRIPTOR,
        s("reminder_delivery_problem", "Reminder not delivered", platform="binary_sensor",
          device_class="problem", icon="mdi:bell-alert-outline", **diag),
        s("notice", "Owner notice", platform="event", event_types=list(KINDS), category="diagnostic",
          icon="mdi:bell-ring-outline"),
        s("ota_auto_install", "Automatic updates", platform="switch", category="config", icon="mdi:update"),
        s("ota_check_now", "Check for updates", platform="button", category="config", icon="mdi:cloud-refresh"),
        s("ota_server", "Server software", platform="update", **diag),
        s("system", "System", platform="update", **diag),
        s("image_build", "Build provisioning image", platform="button", category="config", icon="mdi:sd"),
        s("image_latest", "Provisioning image", icon="mdi:sd", **diag),
        s("ota_waiting_server", "Satellites waiting for the server", icon="mdi:timer-sand", **diag),
        s("snapshot_ready", "Snapshot available", platform="binary_sensor", icon="mdi:backup-restore", **diag),
        s("ota_alpha_promotion", "Alpha promotion", device_class="timestamp", icon="mdi:timer-sand", **diag),
        s("ota_alpha_promotion_allowed", "Alpha promotion", platform="switch", category="config",
          icon="mdi:rocket-launch"),
        s("system_ota_status", "System OTA status", icon="mdi:package-up", **diag),
    ]
