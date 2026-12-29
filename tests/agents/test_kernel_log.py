"""Undervoltage and USB events of the kernel log, today and since the boot (spec 2026-12-29-since-boot-diagnostics)."""
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))
from friday_satellite_agent import kernel_log as kl  # noqa: E402

T0 = datetime(2027, 1, 15, 12, 0).timestamp()  # local noon: the tests cross midnight on purpose only


class Pi:
    def __init__(self, tmp_path):
        self.path, self.boot, self.up, self.now, self.logs, self.calls = str(tmp_path / "k.json"), "a", 60.0, T0, [], []
        self.set = True

    def read(self, p):
        return {kl.BOOT_ID: self.boot + "\n", kl.UPTIME: f"{self.up} 1.0"}[p]

    def run(self, argv):
        self.calls.append(argv)
        out = self.logs.pop(0) if self.logs else ""
        if isinstance(out, Exception):
            raise out
        return out

    def new(self):
        return kl.KernelLog(run=self.run, read=self.read, path=self.path, now=lambda: self.now,
                            clock_set=lambda: self.set)

    def go(self, s):
        self.up += s; self.now += s


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


UV = "[%8.1f] pi kernel: hwmon hwmon1: Undervoltage detected!\n"
XVF = "[    1.1] pi kernel: usb 1-1.5: New USB device found, idVendor=2886, idProduct=001a, bcdDevice= 2.11\n"
OTHER = "[    1.2] pi kernel: usb 1-1.2: New USB device found, idVendor=0b0e, idProduct=0412, bcdDevice= 1.09\n"
OFF = "[%8.1f] pi kernel: usb %s: USB disconnect, device number 4\n"


def at(iso):
    return datetime.fromisoformat(iso).timestamp()


def test_count_first_last_and_only_new_lines(pi):
    pi.logs = [UV % 10 + UV % 40 + "-- cursor: c1\n", UV % 70 + "-- cursor: c2\n"]
    k = pi.new()
    assert k.read()
    pi.go(20)
    assert k.read()
    d, boot = k.details("undervoltage"), T0 - 60
    assert k.today("undervoltage") == 3 and d["since_boot"] == 3
    assert at(d["first_today_at"]) == boot + 10 and at(d["last_at"]) == boot + 70
    assert pi.calls == [kl.JOURNAL, kl.JOURNAL + ["--after-cursor", "c1"]]


def test_nothing_new_and_an_unreadable_log(pi):
    k = pi.new()
    assert k.read() is False                     # no permission: empty and no cursor
    pi.logs = ["-- cursor: c1\n", "", OSError("journalctl")]
    assert k.read() is True and k.read() is True  # nothing new
    assert k.read() is False
    assert k.details("undervoltage") == {"first_today_at": None, "last_at": None, "since_boot": 0}


def test_only_the_drops_of_the_xvf_count(pi):
    pi.logs = [XVF + OTHER + OFF % (20, "1-1.2") + "-- cursor: c1\n", OFF % (50, "1-1.5") + "-- cursor: c2\n"]
    k = pi.new(); k.read()
    assert k.today("usb_drop") == 0
    k = pi.new(); k.read()                       # the port is remembered after a restart of the agent
    assert k.today("usb_drop") == 1


def test_a_new_boot_keeps_today_and_its_first_time(pi):
    pi.logs = [UV % 10 + "-- cursor: c1\n"]
    pi.new().read()
    pi.boot, pi.up, pi.now = "b", 30.0, T0 + 600
    pi.logs = [UV % 3 + "-- cursor: d1\n"]
    k = pi.new(); k.read()
    d = k.details("undervoltage")
    assert pi.calls[-1] == kl.JOURNAL            # the new boot is read from its start
    assert k.today("undervoltage") == 2 and d["since_boot"] == 1
    assert at(d["first_today_at"]) == T0 - 50 and at(d["last_at"]) == T0 + 573


def test_today_starts_again_at_midnight(pi):
    pi.logs = [UV % 10 + "-- cursor: c1\n"]
    k = pi.new(); k.read()
    pi.go(86400); k.read()
    d = k.details("undervoltage")
    assert k.today("undervoltage") == 0 and d["first_today_at"] is None
    assert d["since_boot"] == 1 and at(d["last_at"]) == T0 - 50


def test_the_times_follow_the_clock_when_it_is_set(pi):
    pi.logs = [UV % 10 + "-- cursor: c1\n"]
    k = pi.new(); k.read()
    before = k.details("undervoltage")["last_at"]
    pi.now += 1; k.read()                        # jitter: the attribute does not move
    assert k.details("undervoltage")["last_at"] == before
    pi.now += 240; k.read()                      # NTP
    assert at(k.details("undervoltage")["last_at"]) - at(before) == 241


def test_the_first_reading_of_a_long_boot_counts_only_today(pi):
    pi.up = 3 * 86400.0
    pi.logs = [UV % 10 + UV % (pi.up - 60) + "-- cursor: c1\n"]
    k = pi.new(); k.read()
    d = k.details("undervoltage")
    assert k.today("undervoltage") == 1 and d["since_boot"] == 2
    assert at(d["first_today_at"]) == T0 - 60


def test_the_log_waits_until_the_clock_is_set(pi):
    pi.set, pi.logs = False, [UV % 10 + "-- cursor: c1\n"]
    k = pi.new()
    assert k.read() is False and not pi.calls
    pi.go(300)                                    # no internet: read anyway
    assert k.read() is True and k.today("undervoltage") == 1


def test_the_counts_do_not_wait_for_journalctl(pi):
    k = pi.new()
    real = pi.run
    pi_seen = []

    def slow(argv):
        import threading
        t = threading.Thread(target=lambda: pi_seen.append(k.today("usb_drop")))
        t.start(); t.join(2)
        return real(argv)
    k._run = slow
    k.read()
    assert pi_seen == [0]


def test_a_broken_file_starts_again(pi):
    for bad in ("{no", "[]", json.dumps({"boot_id": "a", "day": "", "ports": [], "cursor": None, "kinds": {}})):
        Path(pi.path).write_text(bad)
        assert pi.new().today("usb_drop") == 0
