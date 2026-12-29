"""USB watchdog of the XVF3800 (spec 2026-11-17-xvf3800-support; reworked 29/12, spec 2026-12-29-since-boot-diagnostics).

On the Pi 3 the capture of the XVF3800 can freeze at ~1/5 of real time when an audio stream opens, and then stop. The
cause is the USB driver of the Pi (migration 0012 avoids it); once it happens, only a reboot of the Pi brings it back.
This watches the capture rate the voice program publishes (`captura_taxa`, `captura_idade_s` = age of the last window)
and new kernel `error -71` lines, and asks for a reboot. Only with the XVF3800 (the Jabra is untouched) and only while
the program answers (a program stopped on purpose - switch, OTA, restart - is not a hang).
Three slow windows in a row of ONE run of the program are a hang. The same window read twice counts once, and a program
that starts again starts the count again: up to 07/12 a program that crashed in a loop made the Pi reboot.
At most 3 reboots per hour; past that it reports `exhausted` once and waits. After the boot one event tells what was
seen and whether capture came back. The sensor `usb_recoveries` shows the reboots of today, with the total since the
first use in its attributes.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

SLOW = 0.9           # fraction of real time
SLOW_WINDOWS = 3     # consecutive 10 s windows
STALE_S = 30.0       # capture window older than this while the program answers = capture stopped
NEVER_S = 180.0      # the program answers for this long and no window closed: capture never started (17/11 and 29/12)
MAX_PER_HOUR = 3
RECOVERY_WAIT_S = 300.0
STATE = os.path.expanduser("~/.friday-agent/usb_recoveries.json")


class UsbWatch:
    def __init__(self, path: str = STATE, now=time.time, mono=time.monotonic, drops=lambda: 0) -> None:
        self._path, self._now, self._drops = path, now, drops  # drops: how often the board left the USB today
        self._mono = mono  # the windows: the Pi has no clock battery, and its clock jumps minutes after a boot
        self._slow = 0
        self._window: float | None = None  # when the last window counted closed
        self._no_window: float | None = None  # since when the program answers with no window at all
        self.rate: float | None = None
        self.reason: str | None = None
        self._boot = mono()
        st = self._load()
        self.count: int = st.get("count", 0)
        self._reboots: list[float] = [t for t in st.get("reboots", []) if isinstance(t, (int, float))]
        self._pending: dict | None = st.get("pending")
        self._exhausted_at: float | None = st.get("exhausted_at")
        self._today: dict = st["today"] if isinstance(st.get("today"), dict) else {}
        self._last: dict = st["last"] if isinstance(st.get("last"), dict) else {}

    def _load(self) -> dict:
        try:
            with open(self._path, encoding="utf-8") as f:
                st = json.load(f)
            return st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"count": self.count, "reboots": self._reboots, "pending": self._pending,
                           "exhausted_at": self._exhausted_at, "today": self._today, "last": self._last}, f)
            os.replace(tmp, self._path)
        except OSError:
            pass

    def observe(self, board: str, status: dict | None, kernel_71_new: int) -> str | None:
        """`"reboot"`, `"exhausted"` (once per exhausted hour) or None. `self.reason` says why."""
        if board != "xvf3800" or status is None:
            self._slow, self._window, self._no_window = 0, None, None
            return None
        now, mono, reason = self._now(), self._mono(), None
        rate, age = status.get("captura_taxa"), status.get("captura_idade_s")
        self.rate = rate if isinstance(rate, (int, float)) else None
        if self.rate is None:  # a program that has just started, or a capture that never did
            self._slow, self._window = 0, None
            self._no_window = mono if self._no_window is None else self._no_window
        else:
            self._no_window = None
        if kernel_71_new:
            reason = "usb_error_71"
        elif isinstance(age, (int, float)) and age > STALE_S:  # monotonic in the program: NTP steps never count
            reason = "capture_stopped"
        elif self.rate is None:
            if mono - self._no_window >= NEVER_S:
                reason = "capture_stopped"
        else:
            closed = mono - age if isinstance(age, (int, float)) else mono
            if self._window is None or abs(closed - self._window) > 4.0:  # another window, not the same one again
                self._window = closed
                self._slow = self._slow + 1 if self.rate < SLOW else 0
            if self._slow >= SLOW_WINDOWS:
                reason = "capture_slow"
        if reason is None:
            return None
        self.reason, self._slow, self._no_window = reason, 0, None
        recent = [t for t in self._reboots if now - t < 3600]
        if len(recent) >= MAX_PER_HOUR:
            if self._exhausted_at is None or now - self._exhausted_at >= 3600:
                self._exhausted_at = now
                self._save()
                return "exhausted"
            return None
        return "reboot"

    def record_reboot(self) -> None:
        """Just before the reboot: the count and the pending event survive it."""
        now = self._now()
        self.count += 1
        self._reboots = [t for t in self._reboots if now - t < 3600] + [now]
        self._pending = {"reason": self.reason, "at": now, "rate": self.rate}
        if self._today.get("day") != self._day(now):
            self._today = {"day": self._day(now), "count": 0, "first_at": now}
        self._today["count"] += 1
        self._last = {"at": now, "reason": self.reason}
        self._save()

    @staticmethod
    def _day(t: float) -> str:
        return datetime.fromtimestamp(t).date().isoformat()

    def state(self) -> dict:
        """The sensor: the reboots of today, and in the attributes when they began, the last one and the total."""
        def clock(t):
            return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds") if t else None
        today = self._today if self._today.get("day") == self._day(self._now()) else {}
        return {"usb_recoveries": today.get("count", 0),
                "usb_recoveries_attributes": {"first_today_at": clock(today.get("first_at")),
                                              "last_at": clock(self._last.get("at")),
                                              "last_reason": self._last.get("reason"), "total": self.count,
                                              "drops_today": self._drops()}}

    def after_boot(self, status: dict | None) -> dict | None:
        """The event of the last reboot, once: as soon as capture runs at real time, or after 5 minutes without it."""
        if self._pending is None:
            return None
        rate = status.get("captura_taxa") if status else None
        recovered = isinstance(rate, (int, float)) and rate >= SLOW
        if not recovered and self._mono() - self._boot < RECOVERY_WAIT_S:
            return None
        ev = {**self._pending, "recovered": recovered}
        self._pending = None
        self._save()
        return ev


PERIOD_S = 10.0


async def run(board, program, core, kernel_71_count, watch: UsbWatch, reboot, sleep=None,
              period_s: float = PERIOD_S, state: dict | None = None, installing=lambda: False) -> None:
    """The agent's loop. `board` = the board name or a function reading it (re-read every round: a board swap does not
    restart the agent). `kernel_71_count()` = total `error -71` lines of this boot (or None); `reboot()` = the
    privileged reboot; `state` = the agent's hello state (HA reads the count from it on connect). The first -71 reading
    is the baseline: old lines of this boot never reboot. The after-boot event waits until HA is connected.
    While `installing()`, an update (apt, an OTA) loads the Pi and a reboot would cut it: nothing is counted, and the -71
    lines of that time are old ones after it. The health check of the update looks at the capture itself."""
    import asyncio
    board_fn = board if callable(board) else (lambda: board)
    sleep = sleep or asyncio.sleep
    connected = getattr(core, "connected", lambda: True)
    shown = None

    async def show() -> None:
        """Pushes the sensor when it changed: a reboot, a drop, or midnight."""
        nonlocal shown
        new = watch.state()
        if new != shown:
            shown = new
            if state is not None:
                state.update(new)
            await core.push_state(new, "agent")

    last = None
    pending_event = None
    if board_fn() == "xvf3800":
        await show()
        last = await asyncio.to_thread(kernel_71_count)
    while True:
        await sleep(period_s)
        if board_fn() != "xvf3800":  # the Jabra: nothing to watch. An XVF3800 plugged in later starts here (28/12)
            last = None
            watch.observe("none", None, 0)  # what was counted before does not go on when it comes back
            continue
        await show()
        n = await asyncio.to_thread(kernel_71_count)  # before the status: the age of a window is from now
        status = await program.status()
        pending_event = pending_event or watch.after_boot(status)
        new = n - last if isinstance(n, int) and isinstance(last, int) else 0
        last = n if isinstance(n, int) else last
        action = watch.observe(board_fn(), None if installing() else status, max(new, 0))
        if pending_event and connected():
            await core.push_event("usb_recovery", "rebooted", pending_event)
            pending_event = None
        if action == "exhausted":
            await core.push_event("usb_recovery", "exhausted", {"reason": watch.reason})
            await core.push_log(f"USB watchdog: {watch.reason}, but {MAX_PER_HOUR} reboots in the last hour; waiting", {})
        elif action == "reboot":
            watch.record_reboot()
            await show()
            await core.push_log(f"USB watchdog: {watch.reason} (rate {watch.rate}); rebooting the Pi", {})
            await sleep(1.0)  # let the log and the count leave first
            await reboot()
