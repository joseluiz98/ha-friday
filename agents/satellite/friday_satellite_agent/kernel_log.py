"""Undervoltage and USB events of the kernel log: how many today, the first and the last, and how many since the boot
(spec 2026-12-29-since-boot-diagnostics).

One `journalctl` feeds all of them, from where the last reading stopped. Today's count survives a reboot; the count
since the boot does not. A time of this boot is kept as seconds since its start and turned into clock time only when it
is shown or when the boot ends: the Pi has no clock battery, so its clock starts with the time of the last shutdown. The
log is not read until the clock is set (5 minutes at most, for a house with no internet): the lines wait in the journal.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime

STATE = os.path.expanduser("~/.friday-agent/kernel_log.json")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
UPTIME = "/proc/uptime"
JOURNAL = ["journalctl", "-k", "-b", "-o", "short-monotonic", "--no-pager", "--show-cursor"]
XVF_VENDOR = "idVendor=2886"
CLOCK_SET = "/run/systemd/timesync/synchronized"
CLOCK_WAIT_S = 300.0
SHIFT_S = 5.0  # the clock moved (NTP) when the start of the boot differs by more than this
KINDS = ("undervoltage", "usb_drop", "usb_71")

_MONO = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\]")
_PORT = re.compile(r"usb (\S+): (?:New USB device found|USB disconnect)")


def _run(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False).stdout


def _read_file(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _new_kind() -> dict:
    """first/last: clock time (epoch). first_up/last_up: seconds since the boot, while that boot is this one."""
    return {"boot": 0, "today": 0, "first": None, "first_up": None, "last": None, "last_up": None}


class KernelLog:
    """Thread-safe: the hardware loop and the USB watchdog use the same one."""

    def __init__(self, run=_run, read=_read_file, path: str = STATE, now=time.time,
                 clock_set=lambda: os.path.exists(CLOCK_SET)) -> None:
        self._run, self._read, self._path, self._now, self._clock_set = run, read, path, now, clock_set
        self._reading = threading.Lock()  # one journalctl at a time; it can take seconds
        self._lock = threading.RLock()    # the counts: the event loop asks for them and must not wait for journalctl
        self._start: float | None = None  # clock time of the boot, kept still between readings
        self._st = self._load()

    def _load(self) -> dict:
        try:
            with open(self._path, encoding="utf-8") as f:
                st = json.load(f)
            if (isinstance(st["boot_id"], str) and isinstance(st["day"], str) and isinstance(st["ports"], list)
                    and isinstance(st["cursor"], (str, type(None))) and set(st["kinds"]) == set(KINDS)
                    and all(set(k) == set(_new_kind()) and isinstance(k["boot"], int) and isinstance(k["today"], int)
                            for k in st["kinds"].values())):
                return st
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {"boot_id": "", "day": "", "cursor": None, "ports": [], "kinds": {k: _new_kind() for k in KINDS}}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._st, f)
            os.replace(tmp, self._path)
        except OSError:
            pass  # kept in memory; the next change writes it

    def _clock(self) -> None:
        """Brings the clock times of this boot up to date."""
        start = self._now() - float(self._read(UPTIME).split()[0])
        if self._start is None or abs(start - self._start) > SHIFT_S:
            self._start = start
        for k in self._st["kinds"].values():
            for name in ("first", "last"):
                if k[name + "_up"] is not None:
                    k[name] = self._start + k[name + "_up"]

    def _roll(self) -> None:
        """A new boot starts the count since the boot again; a new day starts today's again."""
        boot = self._read(BOOT_ID).strip()
        if boot != self._st["boot_id"]:
            self._st.update(boot_id=boot, cursor=None, ports=[])
            self._start = None
            for k in self._st["kinds"].values():
                k.update(boot=0, first_up=None, last_up=None)  # their clock times stay
        day = datetime.fromtimestamp(self._now()).date().isoformat()
        if day != self._st["day"]:
            self._st["day"] = day
            for k in self._st["kinds"].values():
                k.update(today=0, first=None, first_up=None)

    def read(self) -> bool:
        """False: the log is unreadable (then the counts are unknown, never 0)."""
        with self._reading:
            try:
                if not self._clock_set() and float(self._read(UPTIME).split()[0]) < CLOCK_WAIT_S:
                    return False
                with self._lock:
                    self._roll()
                    cursor = self._st["cursor"]
                text = self._run(JOURNAL + (["--after-cursor", cursor] if cursor else []))
                with self._lock:
                    self._clock()
                    new_cursor = None
                    for line in text.splitlines():
                        if line.startswith("-- cursor: "):
                            new_cursor = line[len("-- cursor: "):].strip() or None
                        else:
                            self._line(line)
                    self._clock()
                    if new_cursor is None:
                        return cursor is not None  # nothing new since the last reading
                    self._st["cursor"] = new_cursor
                    self._save()
                    return True
            except Exception:  # noqa: BLE001 - journalctl missing, timeout, unreadable boot id
                return False

    def _line(self, line: str) -> None:
        m = _MONO.match(line)
        up = float(m.group(1)) if m else None
        if "Undervoltage detected" in line:
            self._add("undervoltage", up)
        if "error -71" in line:
            self._add("usb_71", up)
        port = _PORT.search(line)
        if port is None:
            return
        ports = self._st["ports"]
        if XVF_VENDOR in line and port.group(1) not in ports:
            ports.append(port.group(1))
        elif "USB disconnect" in line and port.group(1) in ports:
            ports.remove(port.group(1))
            self._add("usb_drop", up)

    def _add(self, kind: str, up: float | None) -> None:
        k = self._st["kinds"][kind]
        k["boot"] += 1
        k["last_up"] = up
        if up is None or datetime.fromtimestamp(self._start + up).date().isoformat() == self._st["day"]:
            k["today"] += 1  # by the time of the event: the first reading after an update sees the whole boot
            if k["today"] == 1:
                k["first_up"] = up

    def since_boot(self, kind: str) -> int:
        with self._lock:
            return self._st["kinds"][kind]["boot"]

    def today(self, kind: str) -> int:
        with self._lock:
            return self._st["kinds"][kind]["today"]

    def details(self, kind: str) -> dict:
        def shown(t):
            return None if t is None else datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")
        with self._lock:
            k = self._st["kinds"][kind]
            return {"first_today_at": shown(k["first"]), "last_at": shown(k["last"]), "since_boot": k["boot"]}
