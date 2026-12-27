"""Hardware/network readings, mute and turn-sounds mapping of the satellite agent."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))

from friday_agent_core.cpu import CpuUsage  # noqa: E402
from friday_satellite_agent import capabilities as cap  # noqa: E402
from friday_satellite_agent import hardware as hw  # noqa: E402

NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)


def test_cpu_temperature_parse():
    assert hw.parse_cpu_temperature("48312\n") == 48.3
    assert hw.parse_cpu_temperature("garbage") is None


def test_memory_usage_like_windows():
    pct, attrs = hw.parse_memory_usage(FILES[hw.MEMINFO])
    assert pct == 41.5 and attrs == {"available_mb": 531, "total_mb": 907}
    assert hw.parse_memory_usage("") is None


def test_throttled_parse():
    assert hw.parse_throttled("throttled=0x0\n") is False
    assert hw.parse_throttled("throttled=0x50005") is True
    assert hw.parse_throttled("") is None


def test_boot_time_rounded_to_minute():
    assert hw.parse_boot_time("3600.52 100.0", NOW) == "2026-10-29T11:00:00+00:00"
    assert hw.parse_boot_time("3600.52 100.0", NOW) == hw.parse_boot_time("3610.0 1.0", NOW)
    assert hw.parse_boot_time("", NOW) is None


def test_signal_dbm():
    text = "Inter-|\n face |\n wlan0: 0000   70.  -52.  -256   0 0 0 0 0 0\n"
    assert hw.parse_signal_dbm(text, "wlan0") == -52
    assert hw.parse_signal_dbm(text, "wlan1") is None


def test_signal_nonsense_is_rejected_and_falls_back_to_percent():
    bad = " wlan0: 0000 70. -11. -256 0 0 0 0 0 0"
    assert hw.parse_signal_dbm(bad, "wlan0") is None
    assert hw.dbm_from_percent("60") == -70 and hw.dbm_from_percent("x") is None


FILES = {hw.THERMAL: "51000", hw.UPTIME: "3600.0 1.0", hw.LOADAVG: "2.00 1.50 1.00 3/250 999",
         hw.WIRELESS: " wlan0: 0000 70. -48. -256 0 0 0 0 0 0",
         hw.MEMINFO: "MemTotal:         929456 kB\nMemFree:  100 kB\nMemAvailable:     543744 kB\n"}
ST = type("St", (), {"f_blocks": 1000, "f_bfree": 550, "f_bavail": 500, "f_frsize": 4096})()
LEGACY = {"undervoltage_now": False, "undervoltage_since_boot": False, "heat_limited": False, "cpu_clock": 1200,
          "sd_usage": 47}


def fake_run(devices):
    def run(argv):
        if argv == ["vcgencmd", "measure_clock", "arm"]:
            return "frequency(48)=1200000000"
        if argv[0] == "vcgencmd":
            return "throttled=0x0"
        if argv[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE"]:
            return devices
        if "IP4.ADDRESS" in argv:
            return "192.0.2.15/24\n"
        if "GENERAL.HWADDR" in argv:
            return "B8\\:27\\:EB\\:00\\:00\\:01\n"
        if argv[:4] == ["nmcli", "-t", "-f", "ACTIVE,SIGNAL"]:
            return "yes:80\n"
        if argv[:4] == ["nmcli", "-t", "-f", "ACTIVE,SSID"]:
            return "no:Other\nyes:ExampleNet\n"
        raise AssertionError(argv)
    return run


def test_sample_wifi_only():
    out = hw.sample(read=FILES.__getitem__, run=fake_run("eth0:ethernet:unavailable\nwlan0:wifi:connected\n"),
                    now=lambda: NOW, statvfs=lambda: ST)
    assert out == {"cpu_temperature": 51.0, "throttled": False, "memory_usage": 41.5,
                   "memory_usage_attributes": {"available_mb": 531, "total_mb": 907},
                   "uptime_since": "2026-10-29T11:00:00+00:00", **LEGACY,
                   "network_interface": "wifi", "ip_address": "192.0.2.15", "wifi_ip_address": "192.0.2.15",
                   "mac_address": "B8:27:EB:00:00:01", "wifi_ssid": "ExampleNet", "wifi_signal": -48}


def test_sample_cpu_usage_needs_two_samples():
    files = dict(FILES, **{hw.STAT: "cpu  100 0 100 700 100 0 0 0 0 0\n"})
    u = CpuUsage()
    first = hw.sample(read=files.__getitem__, run=fake_run(""), now=lambda: NOW, cpu=u, with_network=False)
    assert "cpu_usage" not in first and "cpu_usage_attributes" not in first
    files[hw.STAT] = "cpu  150 0 150 750 150 0 0 0 0 0\n"
    second = hw.sample(read=files.__getitem__, run=fake_run(""), now=lambda: NOW, cpu=u, with_network=False)
    assert second["cpu_usage"] == 50.0
    assert second["cpu_usage_attributes"] == {"load_1m": 2.0, "load_5m": 1.5, "load_15m": 1.0}


def test_sample_signal_falls_back_to_nmcli_percent():
    files = dict(FILES, **{hw.WIRELESS: " wlan0: 0000 70. -11. -256 0 0 0 0 0 0"})
    out = hw.sample(read=files.__getitem__, run=fake_run("wlan0:wifi:connected\n"), now=lambda: NOW)
    assert out["wifi_signal"] == -60


def test_sample_ethernet_wins_and_has_no_wifi_keys():
    out = hw.sample(read=FILES.__getitem__, run=fake_run("eth0:ethernet:connected\nwlan0:wifi:connected\n"),
                    now=lambda: NOW)
    assert out["network_interface"] == "ethernet" and "wifi_ssid" not in out and "wifi_signal" not in out
    assert out["wifi_ip_address"] == "192.0.2.15"  # the doorbell's fallback when the cable does not answer


def test_throttle_flags_like_the_old_status_page():
    assert hw.parse_throttle_flags("throttled=0x50005") == {
        "undervoltage_now": True, "undervoltage_since_boot": True, "heat_limited": True}
    assert hw.parse_throttle_flags("throttled=0x10000") == {
        "undervoltage_now": False, "undervoltage_since_boot": True, "heat_limited": False}
    assert hw.parse_throttle_flags("throttled=0x2")["heat_limited"] is True
    assert hw.parse_throttle_flags("nonsense") == {}


def test_clock_memory_and_disk_parse():
    assert hw.parse_clock_mhz("frequency(48)=600117000") == 600 and hw.parse_clock_mhz("x") is None
    assert hw.parse_meminfo_mb(FILES[hw.MEMINFO], "MemAvailable") == 531
    assert hw.parse_meminfo_mb("", "MemAvailable") is None
    assert hw.disk_usage_pct(ST) == 47


def test_sample_survives_missing_sources():
    def read(path):
        raise OSError(path)

    def run(argv):
        raise FileNotFoundError(argv[0])

    try:
        hw.sample(read=read, run=run, now=lambda: NOW)
    except FileNotFoundError:
        pass  # nmcli missing is handled by with_network=False
    def statvfs():
        raise OSError("/")

    assert hw.sample(read=read, run=run, now=lambda: NOW, with_network=False, statvfs=statvfs) == {}


def test_descriptors_network_only_with_nmcli():
    keys = {d["key"] for d in hw.descriptors(network=False)}
    assert keys == {"cpu_temperature", "cpu_usage", "throttled", "uptime_since", "undervoltage_now",
                    "undervoltage_since_boot", "heat_limited", "cpu_clock", "memory_usage", "sd_usage",
                    "undervoltage_events"}
    d = {x["key"]: x for x in hw.descriptors(network=True)}
    assert d["throttled"]["platform"] == "binary_sensor" and d["throttled"]["device_class"] == "problem"
    assert d["wifi_signal"]["device_class"] == "signal_strength" and d["wifi_signal"]["unit"] == "dBm"
    assert d["mac_address"]["category"] == "diagnostic"
    assert d["wifi_set"]["hidden"] is True
    assert d["wifi_change"]["options"] == ["idle", "running", "ok", "rolled_back"]


def test_mute_and_turn_sounds_mapping():
    m = cap.Mapper()
    st = m.state({"mudo": True, "sons_turno": False}, [], None)
    assert st["mute"] is True and st["turn_sounds"] is False
    default = m.state({}, [], None)  # older program config: today's behaviour
    assert default["mute"] is False and default["turn_sounds"] is True
    assert m.to_program({}, "mute", True) == {"config": {"mudo": True}}
    assert m.to_program({}, "turn_sounds", False) == {"config": {"sons_turno": False}}
    caps = {d["key"]: d for d in cap.controls_from_config({}, [])}
    assert caps["mute"]["platform"] == "switch" and caps["mute"].get("category") is None
    assert caps["turn_sounds"]["platform"] == "switch" and caps["turn_sounds"]["category"] == "config"


def test_wifi_ssid_is_diagnostic_and_disabled_by_default():
    d = {x["key"]: x for x in hw.descriptors(network=True)}
    assert d["wifi_ssid"]["category"] == "diagnostic" and d["wifi_ssid"]["enabled_default"] is False
    assert d["wifi_signal"].get("enabled_default", True) is True


def test_hardware_descriptors_names_and_categories():
    d = {x["key"]: x for x in hw.descriptors(network=True)}
    assert d["cpu_usage"]["name"] == "CPU Usage" and d["cpu_usage"]["unit"] == "%"
    assert d["cpu_usage"]["state_class"] == "measurement"
    assert d["memory_usage"]["name"] == "Memory Usage" and d["memory_usage"]["unit"] == "%"
    assert not {"cpu_load", "memory_available", "memory_total"} & set(d)
    shown = [x for x in d.values() if not x.get("hidden")]  # the hidden Wi-Fi button is a command, not a sensor
    assert all(x.get("category") in ("config", "diagnostic") for x in shown)


J1 = "x\nhwmon hwmon1: Undervoltage detected!\ny\nhwmon hwmon1: Undervoltage detected!\n-- cursor: s=1;i=10\n"
J2 = "hwmon hwmon1: Undervoltage detected!\n-- cursor: s=1;i=11\n"
BASE = ["journalctl", "-k", "-b", "-o", "cat", "--no-pager", "--show-cursor"]


def journal(*outputs):
    """A fake `run` that answers each call with the next output and records the argv."""
    calls, queue = [], list(outputs)

    def run(argv):
        calls.append(argv)
        out = queue.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    run.calls = calls
    return run


def counter(tmp_path, run, boot="boot-a"):
    return hw.UndervoltageCounter(run=run, read=lambda p: boot, path=str(tmp_path / "uv.json"))


def test_parse_journal():
    assert hw.parse_journal(J1) == (2, "s=1;i=10")
    assert hw.parse_journal("") == (0, None)


def test_counts_incrementally_after_cursor(tmp_path):
    run = journal(J1, J2)
    c = counter(tmp_path, run)
    assert c.sample() == 2
    assert c.sample() == 3
    assert run.calls[0] == BASE
    assert run.calls[1] == BASE + ["--after-cursor", "s=1;i=10"]


def test_no_new_lines_keeps_count_and_cursor(tmp_path):
    run = journal(J1, "", "")
    c = counter(tmp_path, run)
    assert c.sample() == 2
    assert c.sample() == 2
    assert c.sample() == 2
    assert run.calls[2] == BASE + ["--after-cursor", "s=1;i=10"]
    assert json.loads((tmp_path / "uv.json").read_text()) == {"boot_id": "boot-a", "cursor": "s=1;i=10", "count": 2}


def test_unreadable_kernel_log_is_none_not_zero(tmp_path):
    # no permission to read the kernel log (user without the adm group): empty output and no cursor
    c = counter(tmp_path, journal(""))
    assert c.sample() is None
    assert not (tmp_path / "uv.json").exists()


def test_resumes_after_agent_restart(tmp_path):
    assert counter(tmp_path, journal(J1)).sample() == 2
    run = journal(J2)
    assert counter(tmp_path, run).sample() == 3  # never re-reads from boot
    assert run.calls[0] == BASE + ["--after-cursor", "s=1;i=10"]


def test_new_boot_starts_from_zero(tmp_path):
    counter(tmp_path, journal(J1), boot="boot-a").sample()
    run = journal(J2)
    assert counter(tmp_path, run, boot="boot-b").sample() == 1
    assert run.calls[0] == BASE


def test_corrupt_state_file_starts_over(tmp_path):
    (tmp_path / "uv.json").write_text("{not json")
    run = journal(J1)
    assert counter(tmp_path, run).sample() == 2
    assert run.calls[0] == BASE


def test_run_failure_is_none(tmp_path):
    counter(tmp_path, journal(J1)).sample()
    before = (tmp_path / "uv.json").read_text()
    assert counter(tmp_path, journal(OSError("journalctl"))).sample() is None
    assert (tmp_path / "uv.json").read_text() == before


def test_sample_reports_undervoltage_events(tmp_path):
    out = hw.sample(read=FILES.__getitem__, run=fake_run(""), now=lambda: NOW, with_network=False,
                    undervoltage=counter(tmp_path, journal(J1)))
    assert out["undervoltage_events"] == 2
    out = hw.sample(read=FILES.__getitem__, run=fake_run(""), now=lambda: NOW, with_network=False,
                    undervoltage=counter(tmp_path / "x", journal("")))
    assert "undervoltage_events" not in out


def test_undervoltage_events_descriptor():
    d = {x["key"]: x for x in hw.descriptors(network=False)}
    assert d["undervoltage_events"] == {
        "key": "undervoltage_events", "platform": "sensor", "name": "Undervoltage events",
        "state_class": "total_increasing", "icon": "mdi:flash-alert", "category": "diagnostic"}


ROUTE_TEXT = "wlan0\t00000000\t0100A8C0\n"
FIB_TEXT = ("Main:\n  +-- 0.0.0.0/0 3 0 5\n     |-- 0.0.0.0\n        /0 universe UNICAST\n"
            "     +-- 192.0.2.0/24 2 0 2\n        |-- 192.0.2.0\n           /24 link UNICAST\n"
            "        |-- 192.0.2.15\n           /32 host LOCAL\n")
NET_FILES = dict(FILES, **{hw.ROUTE: ROUTE_TEXT, hw.FIB_TRIE: FIB_TEXT})
NET_KEYS = {"network_interface", "ip_address", "mac_address", "wifi_ip_address", "wifi_ssid", "wifi_signal"}


class CountingRun:
    """fake_run that counts the nmcli calls; `devices` and `ip` can change between samples. `fail_on` makes the
    next call whose text contains it time out (once); `hook` runs once, before the first nmcli call."""

    def __init__(self, devices, ip="192.0.2.15/24\n"):
        self.devices, self.ip, self.nmcli = devices, ip, 0
        self.fail_on, self.hook = None, None

    def __call__(self, argv):
        if argv[0] == "nmcli":
            if self.hook is not None:
                hook, self.hook = self.hook, None
                hook()
            self.nmcli += 1
        if self.fail_on is not None and self.fail_on in " ".join(argv):
            self.fail_on = None
            raise subprocess.TimeoutExpired(argv, 5)
        if "IP4.ADDRESS" in argv:
            return self.ip
        return fake_run(self.devices)(argv)


def sample_net(files, run, facts):
    return hw.sample(read=files.__getitem__, run=run, now=lambda: NOW, statvfs=lambda: ST, network=facts)


def test_second_sample_runs_no_nmcli():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    first = sample_net(files, run, facts)
    after_first = run.nmcli
    second = sample_net(files, run, facts)
    assert after_first > 0 and run.nmcli == after_first
    assert second == first


def test_a_new_route_reads_again():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    sample_net(files, run, facts)
    after_first = run.nmcli
    sample_net(files, run, facts)  # unchanged: the cache answers
    assert run.nmcli == after_first
    files[hw.ROUTE] = "eth0\t00000000\t0100A8C0\n"
    run.devices = "eth0:ethernet:connected\n"
    out = sample_net(files, run, facts)
    assert run.nmcli > after_first and out["network_interface"] == "ethernet"


def test_after_ttl_reads_again():
    clock = [0.0]
    files, run = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n")
    facts = hw.NetworkFacts(ttl_s=300, clock=lambda: clock[0])
    sample_net(files, run, facts)
    after_first = run.nmcli
    clock[0] = 299.0
    sample_net(files, run, facts)
    assert run.nmcli == after_first
    clock[0] = 300.0
    sample_net(files, run, facts)
    assert run.nmcli > after_first


def test_no_connection_is_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("eth0:ethernet:unavailable\n"), hw.NetworkFacts(clock=lambda: 0.0)
    down = sample_net(files, run, facts)
    assert "network_interface" not in down
    run.devices = "wlan0:wifi:connected\n"
    up = sample_net(files, run, facts)
    assert up["network_interface"] == "wifi" and up["ip_address"] == "192.0.2.15"


def test_signal_is_read_each_time():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    assert sample_net(files, run, facts)["wifi_signal"] == -48
    after_first = run.nmcli
    files[hw.WIRELESS] = " wlan0: 0000 70. -55. -256 0 0 0 0 0 0"
    assert sample_net(files, run, facts)["wifi_signal"] == -55
    assert run.nmcli == after_first  # the level of the file is read; no nmcli call
    del files[hw.WIRELESS]  # no usable level: the nmcli reading taken with the cache stands in (80% = -60 dBm)
    assert sample_net(files, run, facts)["wifi_signal"] == -60


def test_a_new_address_in_the_same_subnet_reads_again():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    assert sample_net(files, run, facts)["ip_address"] == "192.0.2.15"
    after_first = run.nmcli
    sample_net(files, run, facts)  # unchanged: the cache answers
    assert run.nmcli == after_first
    # DHCP gave a new address in the same subnet: the route table is the same, only the local addresses change
    files[hw.FIB_TRIE] = FIB_TEXT.replace("192.0.2.15", "192.0.2.16")
    run.ip = "192.0.2.16/24\n"
    assert sample_net(files, run, facts)["ip_address"] == "192.0.2.16"


def test_unreadable_route_reads_each_time():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    del files[hw.ROUTE]
    sample_net(files, run, facts)
    after_first = run.nmcli
    sample_net(files, run, facts)
    assert run.nmcli > after_first
    files[hw.ROUTE] = ROUTE_TEXT
    del files[hw.FIB_TRIE]  # an unreadable fib_trie also reads every time: no old address is kept
    sample_net(files, run, facts)
    after_second = run.nmcli
    sample_net(files, run, facts)
    assert run.nmcli > after_second


def test_get_gives_the_same_keys_as_sample():
    files = dict(NET_FILES)
    full = hw.sample(read=files.__getitem__, run=fake_run("wlan0:wifi:connected\n"), now=lambda: NOW,
                     statvfs=lambda: ST)
    net = hw.NetworkFacts().get(fake_run("wlan0:wifi:connected\n"), files.__getitem__)
    assert net == {k: v for k, v in full.items() if k in NET_KEYS}


def test_a_reading_missing_its_ip_address_is_returned_but_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("eth0:ethernet:connected\nwlan0:wifi:connected\n"), \
        hw.NetworkFacts(clock=lambda: 0.0)
    run.fail_on = "show eth0"  # the one call for ip_address times out
    first = sample_net(files, run, facts)
    assert "ip_address" not in first and first["network_interface"] == "ethernet"
    after_first = run.nmcli
    second = sample_net(files, run, facts)  # the old value is not merged: the next sample reads again
    assert run.nmcli > after_first and second["ip_address"] == "192.0.2.15"


def test_a_reading_missing_its_wifi_ssid_is_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    run.fail_on = "ACTIVE,SSID"
    first = sample_net(files, run, facts)
    assert "wifi_ssid" not in first
    after_first = run.nmcli
    assert sample_net(files, run, facts)["wifi_ssid"] == "ExampleNet"
    assert run.nmcli > after_first


def test_a_reading_missing_its_wifi_ip_address_is_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    run.fail_on = "show wlan0"  # the first call for wlan0 is the wifi_ip_address
    first = sample_net(files, run, facts)
    assert "wifi_ip_address" not in first
    after_first = run.nmcli
    sample_net(files, run, facts)
    assert run.nmcli > after_first


def test_a_second_device_still_connecting_is_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("eth0:ethernet:connected\nwlan0:wifi:connecting\n"), \
        hw.NetworkFacts(clock=lambda: 0.0)
    sample_net(files, run, facts)
    after_first = run.nmcli
    sample_net(files, run, facts)
    assert run.nmcli > after_first


def test_forget_makes_the_next_sample_read_again():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    first = sample_net(files, run, facts)
    after_first = run.nmcli
    facts.forget()  # a Wi-Fi change can keep the address and the route: the key alone would not notice
    second = sample_net(files, run, facts)
    assert run.nmcli > after_first and second == first


def test_a_forget_during_a_reading_is_not_kept():
    files, run, facts = dict(NET_FILES), CountingRun("wlan0:wifi:connected\n"), hw.NetworkFacts(clock=lambda: 0.0)
    run.hook = facts.forget  # the change ends while the reading that started before it is still running
    sample_net(files, run, facts)
    after_first = run.nmcli
    sample_net(files, run, facts)
    assert run.nmcli > after_first
