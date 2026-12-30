"""USB watchdog for the XVF3800 (spec 2026-11-17-xvf3800-support): capture slow or stopped, or a new kernel `error -71`
-> reboot the Pi, at most 3 per hour; after the boot one event says what happened and whether capture came back."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))
from friday_satellite_agent import usb_watch as uw  # noqa: E402


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def ok(clock, rate=1.0):
    clock.t += 10.0  # a new window each time, as in the loop
    return {"captura_taxa": rate, "captura_idade_s": 2.0}


def watch(tmp_path, clock):
    return uw.UsbWatch(str(tmp_path / "usb.json"), now=clock, mono=clock)


def test_three_slow_windows_reboot(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    assert w.observe("xvf3800", ok(c, 0.5), 0) is None
    assert w.observe("xvf3800", ok(c, 0.4), 0) is None
    assert w.observe("xvf3800", ok(c, 0.2), 0) == "reboot"
    assert w.reason == "capture_slow"


def test_two_slow_then_ok_no_reboot(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    w.observe("xvf3800", ok(c, 0.5), 0); w.observe("xvf3800", ok(c, 0.5), 0)
    assert w.observe("xvf3800", ok(c, 1.0), 0) is None
    assert w.observe("xvf3800", ok(c, 0.5), 0) is None


def test_stale_capture_reboots(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    assert w.observe("xvf3800", {"captura_taxa": 1.0, "captura_idade_s": 31.0}, 0) == "reboot"
    assert w.reason == "capture_stopped"


def test_kernel_71_reboots(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    assert w.observe("xvf3800", ok(c), 1) == "reboot"
    assert w.reason == "usb_error_71"


def test_jabra_never_reboots(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    for _ in range(5):
        assert w.observe("jabra", ok(c, 0.1), 1) is None


def test_program_stopped_on_purpose_never_reboots(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    for _ in range(5):
        assert w.observe("xvf3800", None, 0) is None  # program not answering (switch off, OTA, restart)


def test_rate_unknown_yet_is_not_a_stall(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    for _ in range(5):
        assert w.observe("xvf3800", {"captura_taxa": None, "captura_idade_s": None}, 0) is None


def test_max_three_per_hour_then_exhausted(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    for i in range(3):
        assert w.observe("xvf3800", ok(c), 1) == "reboot"
        w.record_reboot()
        c.t += 600
        w = watch(tmp_path, c)  # every reboot is a new agent
    assert w.observe("xvf3800", ok(c), 1) == "exhausted"
    assert w.observe("xvf3800", ok(c), 1) is None  # said once
    c.t += 3600
    assert w.observe("xvf3800", ok(c), 1) == "reboot"


def test_after_boot_event_and_count_persist(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    w.observe("xvf3800", ok(c), 1); w.record_reboot()
    assert w.count == 1
    c.t += 120
    w2 = watch(tmp_path, c)
    assert w2.count == 1
    ev = w2.after_boot(ok(c))
    assert ev == {"reason": "usb_error_71", "at": 1010.0, "rate": 1.0, "recovered": True}
    assert w2.after_boot(ok(c)) is None  # only once


def test_after_boot_not_recovered_after_five_minutes(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    w.observe("xvf3800", ok(c), 1); w.record_reboot()
    c.t += 60
    w2 = watch(tmp_path, c)
    assert w2.after_boot(None) is None  # still waiting for the program
    c.t += 300
    assert w2.after_boot(None)["recovered"] is False


def test_a_program_that_crashes_in_a_loop_never_reboots_the_pi(tmp_path):
    # 07/12: one slow window in each run of a program that crashed made three, and the Pi rebooted
    c = Clock(); w = watch(tmp_path, c)
    for _ in range(6):
        assert w.observe("xvf3800", ok(c, 0.5), 0) is None
        c.t += 10
        assert w.observe("xvf3800", {"captura_taxa": None, "captura_idade_s": None}, 0) is None


def test_the_same_window_read_twice_counts_once(tmp_path):
    c = Clock(); w = watch(tmp_path, c)
    for age in (2.0, 12.0, 22.0):
        assert w.observe("xvf3800", {"captura_taxa": 0.5, "captura_idade_s": age}, 0) is None
        c.t += 10


def test_capture_that_never_starts_reboots(tmp_path):
    # 29/12: with the USB controller stuck the program answers, and no window ever closes
    c = Clock(); w = watch(tmp_path, c)
    none = {"captura_taxa": None, "captura_idade_s": None}
    seen = []
    for _ in range(20):
        seen.append(w.observe("xvf3800", none, 0)); c.t += 10
    assert seen.index("reboot") == 18 and w.reason == "capture_stopped"


def test_a_clock_jump_after_the_boot_is_not_a_capture_that_never_starts(tmp_path):
    c, m = Clock(), Clock()
    w = uw.UsbWatch(str(tmp_path / "usb.json"), now=c, mono=m)
    none = {"captura_taxa": None, "captura_idade_s": None}
    assert w.observe("xvf3800", none, 0) is None
    c.t += 5000; m.t += 10  # NTP
    assert w.observe("xvf3800", none, 0) is None


def test_the_sensor_shows_today_and_the_total(tmp_path):
    c = Clock(1_800_000_000.0); w = watch(tmp_path, c)
    assert w.state() == {"usb_recoveries": 0, "usb_recoveries_attributes": {
        "first_today_at": None, "last_at": None, "last_reason": None, "total": 0, "drops_today": 0}}
    for _ in range(2):
        w.observe("xvf3800", ok(c), 1); w.record_reboot()
    s = watch(tmp_path, c).state()
    a = s["usb_recoveries_attributes"]
    assert s["usb_recoveries"] == 2 and a["total"] == 2 and a["last_reason"] == "usb_error_71"
    assert a["first_today_at"] < a["last_at"]
    c.t += 86400
    s = watch(tmp_path, c).state()
    assert s["usb_recoveries"] == 0 and s["usb_recoveries_attributes"]["total"] == 2
    assert s["usb_recoveries_attributes"]["first_today_at"] is None and s["usb_recoveries_attributes"]["last_at"]


def test_the_sensor_tells_the_drops_of_the_board(tmp_path):
    w = uw.UsbWatch(str(tmp_path / "usb.json"), drops=lambda: 4)
    assert w.state()["usb_recoveries_attributes"]["drops_today"] == 4


def test_the_state_file_of_the_release_before_keeps_its_total(tmp_path):
    (tmp_path / "usb.json").write_text('{"count": 30, "reboots": [1.0], "pending": null, "exhausted_at": 5.0}')
    s = watch(tmp_path, Clock()).state()
    assert s["usb_recoveries"] == 0 and s["usb_recoveries_attributes"]["total"] == 30


def test_descriptors_only_on_the_xvf():
    from friday_satellite_agent import capabilities as cap
    keys = lambda b: {d["key"]: d for d in cap.controls_from_config({}, [], board=b)}
    x = keys("xvf3800")
    assert x["usb_recoveries"]["state_class"] == "total_increasing" and x["usb_recoveries"]["category"] == "diagnostic"
    assert x["usb_recovery"]["platform"] == "event" and set(x["usb_recovery"]["event_types"]) == {"rebooted", "exhausted"}
    assert x["usb_recoveries"]["name"] == "USB recoveries today"
    assert "usb_recoveries" not in keys("jabra") and "usb_recovery" not in keys("jabra")


class Core:
    def __init__(self, connected=True):
        self.states, self.events, self.logs, self._connected = [], [], [], connected

    def connected(self):
        return self._connected

    async def push_state(self, changes, origin):
        self.states.append(changes)

    async def push_event(self, key, etype, data):
        self.events.append((key, etype, data))

    async def push_log(self, message, data):
        self.logs.append(message)


class Program:
    def __init__(self, statuses):
        self.statuses = list(statuses)

    async def status(self):
        return self.statuses.pop(0) if self.statuses else {"captura_taxa": 1.0, "captura_idade_s": None}


def test_loop_reboots_on_new_kernel_71(tmp_path):
    import asyncio
    c = Clock()
    counts = iter([5, 5, 6])  # baseline 5 (old lines of this boot), then one new -71
    reboots = []

    async def reboot():
        reboots.append(1)
        raise asyncio.CancelledError  # the Pi goes down here

    async def nosleep(_s):
        return None

    core = Core()
    w = uw.UsbWatch(str(tmp_path / "usb.json"), now=c, mono=c)
    try:
        asyncio.run(uw.run("xvf3800", Program([ok(c), ok(c)]), core, lambda: next(counts), w, reboot, sleep=nosleep))
    except asyncio.CancelledError:
        pass
    assert reboots == [1] and w.count == 1
    assert core.states[0]["usb_recoveries"] == 0 and core.states[-1]["usb_recoveries"] == 1
    assert any("usb_error_71" in m for m in core.logs)


def loop(board, core, rounds, w):
    import asyncio
    n = {"n": 0}

    async def sleep(_s):
        n["n"] += 1
        if n["n"] > rounds:
            raise asyncio.CancelledError
    try:
        asyncio.run(uw.run(lambda: board(n["n"]), Program([]), core, lambda: 0, w, None, sleep=sleep))
    except asyncio.CancelledError:
        pass


def test_loop_does_nothing_on_the_jabra(tmp_path):
    core = Core()
    loop(lambda n: "jabra", core, 5, uw.UsbWatch(str(tmp_path / "u.json")))
    assert core.states == [] and core.events == []


def test_an_xvf_plugged_in_later_is_watched(tmp_path):
    # 28/12: the agent started with the Jabra, and the watchdog stayed off for the XVF3800 of the swap
    core = Core()
    loop(lambda n: "jabra" if n < 3 else "xvf3800", core, 5, uw.UsbWatch(str(tmp_path / "u.json")))
    assert [s["usb_recoveries"] for s in core.states] == [0]


def test_wall_clock_jump_is_not_a_stall(tmp_path):
    # review I5: only the program's monotonic age counts; no epoch is compared any more
    c = Clock(); w = watch(tmp_path, c)
    c.t += 3600  # NTP stepped the wall clock forward
    assert w.observe("xvf3800", {"captura_taxa": 1.0, "captura_idade_s": 2.0}, 0) is None


def test_count_goes_in_the_hello_state_and_event_waits_for_ha(tmp_path):
    # review I4: the count must be in the state HA reads on connect; the after-boot event waits for HA
    import asyncio
    c = Clock()
    w = uw.UsbWatch(str(tmp_path / "usb.json"), now=c, mono=c)
    w.observe("xvf3800", ok(c), 1); w.record_reboot()
    c.t += 30
    w2 = uw.UsbWatch(str(tmp_path / "usb.json"), now=c, mono=c)
    memo = {}
    core = Core(connected=False)
    sleeps = {"n": 0}

    async def sleep(_s):
        sleeps["n"] += 1
        if sleeps["n"] == 2:
            core._connected = True
        if sleeps["n"] > 3:
            raise asyncio.CancelledError

    try:
        asyncio.run(uw.run(lambda: "xvf3800", Program([ok(c)] * 5), core, lambda: 0, w2, None, sleep=sleep,
                           state=memo))
    except asyncio.CancelledError:
        pass
    assert memo["usb_recoveries"] == 1
    assert [e[1] for e in core.events] == ["rebooted"]


def test_no_reboot_while_an_update_installs_and_the_count_starts_again_after_it(tmp_path):
    # 24/12: apt loads the Pi and the USB bus, and a reboot of ours would cut dpkg in the middle
    import asyncio
    c = Clock()
    rounds, reboots = [], []
    counts = iter([5, 6, 7, 8, 8, 8, 8])                    # -71 lines only while it installs
    slow = ok(c, 0.5)

    async def sleep(_s):
        rounds.append(1)
        c.t += 10

    async def reboot():
        reboots.append(len(rounds) - 1)                    # the pause before the reboot is no round
        raise asyncio.CancelledError

    w = uw.UsbWatch(str(tmp_path / "usb.json"), now=c, mono=c)
    try:
        asyncio.run(uw.run("xvf3800", Program([slow] * 6), Core(), lambda: next(counts), w, reboot, sleep=sleep,
                           installing=lambda: len(rounds) <= 3))
    except asyncio.CancelledError:
        pass
    assert reboots == [6] and w.reason == "capture_slow"   # three slow windows of its own after the end
