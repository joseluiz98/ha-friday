"""Cheap network check, once a minute (spec 2026-12-26, Pi 3 hardware-use task 5).

friday-netwatch.timer starts this every minute. The complete check (netwatch.py: 3 pings and the recovery ladder) costs
about 1 s of CPU on a Pi 3, and nearly every run finds nothing to record. `quiet()` answers that case with one nmcli,
one `ip route` and one ping, and reads only the state file. In any other case this process execs netwatch.py, which
does the complete check as before. Only json, os, subprocess and sys are imported: the unit runs with -S -E, and a test
reads this file to keep it so."""
import json, os, subprocess, sys

STATE_PATH = "/var/lib/friday-netwatch/state.json"  # = net_recovery.STATE_PATH (a test checks it)
BOOT_PATH = "/proc/sys/kernel/random/boot_id"
FULL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "netwatch.py")


def _at_rest(state_path, boot_path) -> bool:
    """The state that a healthy run with nothing to record leaves (net_recovery.fresh_state, this boot)."""
    with open(boot_path) as f:
        bid = f.read().strip()
    with open(state_path) as f:
        st = json.load(f)
    if not isinstance(st, dict) or not bid:
        return False
    want = {"boot_id": bid, "failed_rounds": 0, "step": 0, "failing_since": None, "last_round": None,
            "exhausted": False, "announced": False, "chain_reboots": []}
    # type() too: 0.0 or False in place of 0 is a state the full check must look at
    return all(k in st and type(st[k]) is type(v) and st[k] == v for k, v in want.items())


def quiet(run=subprocess.run, state_path=STATE_PATH, boot_path=BOOT_PATH) -> bool:
    """True when a complete check would record nothing new and do nothing. Any doubt or error: False."""
    try:
        if not _at_rest(state_path, boot_path):  # the cheapest test first: a dirty state runs no command
            return False
        r = run(["nmcli", "-t", "-f", "STATE", "general"], capture_output=True, text=True, timeout=15)
        lines = (r.stdout or "").strip().splitlines()
        if r.returncode != 0 or not lines or lines[0] != "connected":
            return False
        r = run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True, timeout=10)
        parts = (r.stdout or "").split()  # as netwatch.gateway
        if "via" not in parts[:-1]:
            return False
        r = run(["ping", "-c", "1", "-W", "2", parts[parts.index("via") + 1]], capture_output=True, text=True,
                timeout=20)
        return r.returncode == 0
    except Exception:  # noqa: BLE001 - a doubt is a complete check
        return False


def main(run=subprocess.run, state_path=STATE_PATH, boot_path=BOOT_PATH) -> None:
    if quiet(run, state_path, boot_path):
        return  # silent: the journal keeps the lines of a real check only
    os.execv(sys.executable, [sys.executable, "-u", FULL])


if __name__ == "__main__":
    main()
