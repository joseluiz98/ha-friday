"""Satellite root helper friday-system-apply and migration 0011 (spec 2026-12-23 §8.1; plan Task 8), run as real
processes in a fake root with fake apt-get, dpkg, dpkg-query, dpkg-deb, dpkg-repack, systemctl, vcgencmd and reboot.

The fake dpkg keeps the package database in one JSON file and a ".deb" is a small JSON file, so a test can say what
is installed after each step. Every name and version is invented."""
import ast
import fcntl
import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "agents" / "satellite" / "friday-system-apply"
OTA_HELPER = ROOT / "agents" / "satellite" / "friday-ota-apply"
OLD_OTA_HELPER = Path(__file__).parent / "fixtures" / "friday-ota-apply-v0.5.1"
MIGRATION = ROOT / "satellite" / "migrations" / "0011_system_ota.sh"
SET = "2027.01.06"
STEPS = ["check", "back", "apt", "reboot", "restart", "health", "return", "return_reboot", "return_restart",
         "return_health"]

FAKE = r'''#!/usr/bin/env python3
import json, os, signal, sys, time
T = os.environ["FAKE_DIR"]
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]

def load():
    with open(T + "/db.json") as f:
        return json.load(f)

def save(db):
    with open(T + "/db.json", "w") as f:
        json.dump(db, f)

def flag(n):
    return os.path.exists(T + "/" + n)

def deb(path):
    with open(path) as f:
        return json.load(f)

def reinstreq(p):
    return p.get("status", "ii ")[2:3] == "R"

def cut_unpack(db, flagname, package, version):
    """The power goes while dpkg unpacks this package: half-installed, reinstall required."""
    with open(T + "/" + flagname) as f:
        if f.read() != package:
            return
    os.unlink(T + "/" + flagname)
    db[package] = {"version": db.get(package, {}).get("version", version), "status": "iHR"}
    save(db)
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(100)

with open(T + "/calls.log", "a") as f:
    f.write(json.dumps({"cmd": name, "args": args,
                        "env": {k: os.environ.get(k) for k in ("KERNEL", "INITRAMFS", "DEBIAN_FRONTEND")},
                        "nice": os.nice(0), "threads": os.environ.get("DPKG_DEB_THREADS_MAX")}) + "\n")

if name == "dpkg-query":
    pkg = args[-1]
    p = load().get(pkg)
    if p is None:
        sys.exit(1)
    fmt = next(a for a in args if a.startswith("-f="))[3:]
    conf = "".join(f"\n {k} {v}" for k, v in p.get("conffiles", {}).items())
    for k, v in (("${db:Status-Abbrev}", p.get("status", "ii ")), ("${Version}", p["version"]),
                 ("${Installed-Size}", str(p.get("size", 100))), ("${Architecture}", "arm64"), ("${Conffiles}", conf)):
        fmt = fmt.replace(k, v)
    sys.stdout.write(fmt)
elif name == "dpkg-deb":
    d = deb(args[1])
    for k in args[2:]:
        print(f"{k}: {d[k]}")
elif name == "dpkg-repack":
    pkg = args[-1]
    if flag("card_fills"):  # something else writes on the card: the copy is cut, and dpkg-deb fails
        with open(T + "/card_fills") as f, open(os.environ["FRIDAY_SYSTEM_FREE_BYTES"], "w") as free:
            free.write(f.read())
        open(pkg + ".deb", "w").close()
        print("dpkg-deb: error: failed to write", file=sys.stderr)
        sys.exit(0)
    if flag("repack_fails_" + pkg):
        print("warning: problems found processing " + pkg, file=sys.stderr)
        sys.exit(0)  # the real tool says success too
    p = load()[pkg]
    if flag("by_hand_during_repack"):  # a person's apt replaced it meanwhile
        os.unlink(T + "/by_hand_during_repack")
        db = load()
        db[pkg]["version"] = "1.0-9"
        save(db)
        p = db[pkg]
    with open(f"{pkg}_{p['version']}_arm64.deb", "w") as f:
        json.dump({"Package": pkg, "Version": p["version"], "Architecture": "arm64"}, f)
elif name == "apt-get":
    db = load()
    files = [a for a in args if a.endswith(".deb")]
    removes = [a[:-1] for a in args[args.index("install") + 1:] if a.endswith("-") and not a.endswith(".deb")]
    back = any("/back/" in f for f in files) or (not files and flag("in_back"))
    if "-s" in args:
        for f in files:
            d = deb(f)
            if db.get(d["Package"], {}).get("version") != d["Version"]:
                print(f"Inst {d['Package']} ({d['Version']} fake [arm64])")
        for r in removes:
            if r in db:
                print(f"Remv {r} [{db[r]['version']}]")
        if flag("apt_extra_removal"):
            print("Remv libfriend [1.0]")
        sys.exit(0)
    broken = {k for k, p in db.items() if reinstreq(p)}
    if broken - {deb(f)["Package"] for f in files}:
        print("E: The package needs to be reinstalled, but I can't find an archive for it.", file=sys.stderr)
        sys.exit(100)
    if flag("locked_after_unpack") and not back:  # it says it never got the lock, but a new package is half there
        with open(T + "/locked_after_unpack") as f:
            db["new-tool"] = {"version": "2.0", "status": f.read()}
        os.unlink(T + "/locked_after_unpack")
        save(db)
        print("E: Could not get lock /var/lib/dpkg/lock", file=sys.stderr)
        sys.exit(100)
    if flag("apt_locked"):
        print("E: Unable to acquire the dpkg frontend lock (/var/lib/dpkg/lock-frontend)", file=sys.stderr)
        sys.exit(100)
    if flag("apt_back_fails") and back:
        sys.exit(100)
    cut = "cut_back" if back else "cut_forward"
    for i, f in enumerate(files):
        d = deb(f)
        if d["Package"] in broken and db[d["Package"]]["version"] == d["Version"]:
            continue  # "already the newest version": apt does not reinstall it
        if flag(cut):
            cut_unpack(db, cut, d["Package"], d["Version"])
        conf = db.get(d["Package"], {}).get("conffiles", {})
        if flag("upgrade_drops_conffiles"):
            for path in conf:
                os.remove(os.environ["FRIDAY_OTA_ROOT"] + path)
            conf = {}
        db[d["Package"]] = {"version": d["Version"], "status": "ii ", "conffiles": conf}
        for path in conf:
            if flag("upgrade_replaces_conffiles"):
                with open(os.environ["FRIDAY_OTA_ROOT"] + path, "w") as out:
                    out.write("from the package " + d["Version"])
        if not back and i == 0 and (flag("apt_fails") or flag("apt_killed")):
            db[d["Package"]]["status"] = "iF "
            save(db)
            if flag("apt_killed"):
                os.unlink(T + "/apt_killed")
                os.kill(os.getppid(), signal.SIGKILL)
            sys.exit(100)
    for r in removes:
        db.pop(r, None)
    save(db)
    if flag("net_after.json") and not back:
        with open(T + "/net_after.json") as f:
            for card, carrier in json.load(f).items():
                folder = os.environ["FRIDAY_OTA_ROOT"] + "/sys/class/net/" + card
                if carrier is None:
                    os.rename(folder, T + "/gone-" + card)
                else:
                    for file, text in (("carrier", carrier), ("operstate", "up" if carrier == "1" else "down")):
                        with open(folder + "/" + file, "w") as out:
                            out.write(text)
    open(T + "/changed", "w").close()
elif name == "dpkg":
    db = load()
    if args == ["--print-architecture"]:
        print("arm64")
    elif args == ["--audit"]:
        for k, p in db.items():
            if p.get("status", "ii ")[1] != "i":
                print(f"{k} is half configured")
    elif args[:2] == ["--configure", "-a"]:
        for p in db.values():
            if not reinstreq(p):  # the real one says success and leaves them as they are
                p["status"] = "ii "
        save(db)
    elif "-i" in args:
        if flag("dpkg_i_fails"):
            sys.exit(1)
        for f in [a for a in args if a.endswith(".deb")]:
            d = deb(f)
            db[d["Package"]] = {"version": d["Version"], "status": "ii "}
        save(db)
    elif "--remove" in args:
        failed = False
        for a in [a for a in args[args.index("--remove") + 1:] if not a.startswith("--")]:
            if a in db and reinstreq(db[a]) and "--force-remove-reinstreq" not in args:
                print("package is in a very bad inconsistent state", file=sys.stderr)
                failed = True
            else:
                db.pop(a, None)
        save(db)
        sys.exit(1 if failed else 0)
elif name == "systemctl":
    if "is-active" in args and "friday-system-apply" in args:
        sys.exit(3)
    if "reboot" in args:
        sys.exit(1 if flag("reboot_fails") else 0)
elif name == "vcgencmd":
    print("throttled=0x1" if flag("low_voltage") else "throttled=0x50000")
elif name == "nmcli":
    if flag("nm_stopped"):
        print("Error: NetworkManager is not running.", file=sys.stderr)
        sys.exit(8)
    if args[-2:] == ["con", "show"]:
        print("uuid-cable\nuuid-home")
    elif "con" in args:
        print({"uuid-cable": "", "uuid-home": "home"}[args[-1]])
    elif flag("heard"):
        with open(T + "/heard") as f:
            print(f.read())
elif name == "systemd-run":
    env = dict(os.environ)
    while args and args[0].startswith("--"):
        a = args.pop(0)
        if a.startswith("--setenv="):
            k, v = a[9:].split("=", 1)
            env[k] = v
        elif a == "--unit":
            args.pop(0)
    import subprocess
    if flag("no_spawn"):
        sys.exit(0)
    subprocess.Popen(args, env=env, stdout=open(T + "/detached.log", "a"), stderr=subprocess.STDOUT,
                     start_new_session=True)
'''


class Health(http.server.BaseHTTPRequestHandler):
    tmp = None  # set by the fixture: the answer may depend on what the fake database holds

    def do_GET(self):
        db = json.loads((Health.tmp / "db.json").read_text())
        body = {"estado": "parada", "palavras_carregadas": ["friday"], "captura_taxa": 1.0, "captura_idade_s": 3.0}
        bad, sick = Health.tmp / "bad_version", Health.tmp / "sick.json"
        if bad.exists() and db.get("alpha-lib", {}).get("version") == bad.read_text():
            body.update(json.loads(sick.read_text()) if sick.exists() else {"palavras_carregadas": []})
        after = Health.tmp / "after_change.json"  # broken by the change and the way back does not heal it
        if after.exists() and (Health.tmp / "changed").exists():
            body.update(json.loads(after.read_text()))
        if (Health.tmp / "status.json").exists():
            body.update(json.loads((Health.tmp / "status.json").read_text()))
        data = json.dumps(body).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def env(tmp_path):
    Health.tmp = tmp_path
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake = tmp_path / "fakebin"
    fake.mkdir()
    for name in ("apt-get", "dpkg", "dpkg-query", "dpkg-deb", "dpkg-repack", "nmcli", "systemctl", "systemd-run",
                 "vcgencmd"):
        (fake / name).write_text(FAKE)
        (fake / name).chmod(0o755)
    root = tmp_path / "root"
    (root / "var/lib/dpkg").mkdir(parents=True)
    (root / "opt/friday/current").mkdir(parents=True)
    os.symlink(ROOT / "agents" / "common", root / "opt/friday/current/agent")  # the real contract module
    (tmp_path / "dl").mkdir()
    db = {"alpha-lib": {"version": "1.0-1", "status": "ii "}, "old-thing": {"version": "0.9", "status": "ii "}}
    (tmp_path / "db.json").write_text(json.dumps(db))
    e = {**os.environ, "FRIDAY_OTA_ROOT": str(root), "FRIDAY_OTA_FAKE_BIN": str(fake), "FAKE_DIR": str(tmp_path),
         "FRIDAY_OTA_STATUS_URL": f"http://127.0.0.1:{srv.server_port}/status",
         "FRIDAY_OTA_AGENT_PORT": str(srv.server_port), "FRIDAY_OTA_HEALTH_TIMEOUT": "2",
         "FRIDAY_OTA_AGENT_STABLE_S": "0"}
    yield {"root": root, "env": e, "tmp": tmp_path, "dl": tmp_path / "dl", "db": db}
    srv.shutdown()


def make_plan(env, install=(("alpha-lib", "1.1-1"), ("new-tool", "2.0")), remove=("old-thing",), reboot=False,
              kind="set", number=SET):
    items = []
    for name, version in install:
        data = json.dumps({"Package": name, "Version": version, "Architecture": "arm64"}).encode()
        sha = hashlib.sha256(data).hexdigest()
        (env["dl"] / f"{sha}.deb").write_bytes(data)
        items.append({"name": name, "version": version, "sha256": sha, "size": len(data),
                      "url": f"/v1/system/file/{sha}"})
    plan = {"action": "install", "set": number, "kind": kind, "install": items, "remove": list(remove),
            "reboot": reboot, "manual": False, "not_before": 0, "reason": "test", "latest": number, "notes": []}
    path = env["tmp"] / f"plan-{number}.json"
    path.write_text(json.dumps(plan))
    return path


def helper(env, *args, detached=False, extra=None, script=HELPER):
    e = dict(env["env"], **({"FRIDAY_SYSTEM_DETACHED": "1"} if detached else {}), **(extra or {}))
    return subprocess.run([sys.executable, str(script), *args], env=e, capture_output=True, text=True, timeout=60)


def prepare(env, **kw):
    r = helper(env, "prepare", str(make_plan(env, **kw)), str(env["dl"]))
    assert r.returncode == 0, r.stdout + r.stderr


def install(env, **kw):
    prepare(env, **kw)
    return helper(env, "install", SET, detached=True)


def state(env):
    return json.loads((env["root"] / "var/lib/friday/system-ota.json").read_text())


def db(env):
    return {k: v["version"] for k, v in json.loads((env["tmp"] / "db.json").read_text()).items()}


BEFORE = {"alpha-lib": "1.0-1", "old-thing": "0.9"}
AFTER = {"alpha-lib": "1.1-1", "new-tool": "2.0"}


def calls(env, cmd=None):
    p = env["tmp"] / "calls.log"
    lines = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    return [c for c in lines if cmd in (None, c["cmd"])]


def changes(env):
    """Commands that change the system."""
    return [c for c in calls(env) if (c["cmd"] == "apt-get" and "-s" not in c["args"])
            or (c["cmd"] == "dpkg" and ("-i" in c["args"] or "--remove" in c["args"] or "--configure" in c["args"]))]


def wait_final(env):
    for _ in range(200):
        p = env["root"] / "var/lib/friday/system-ota.json"
        if p.exists() and state(env)["state"] != "installing":
            return state(env)
        time.sleep(0.05)
    raise AssertionError((env["tmp"] / "detached.log").read_text() if (env["tmp"] / "detached.log").exists() else "?")


# ------------------------------------------------------------------------------------------- the three outcomes
def test_it_works(env):
    r = install(env)
    assert r.returncode == 0, r.stdout + r.stderr
    s = state(env)
    assert (s["state"], s["set"], s["previous"], s["error"]) == ("installed", SET, None, "")
    assert s["before"] == {"alpha-lib": "1.0-1", "new-tool": None, "old-thing": "0.9"}
    assert db(env) == AFTER
    back = env["root"] / f"var/lib/friday/system/{SET}/back"
    assert json.loads((back / "back.json").read_text()) == {"reinstall": ["alpha-lib", "old-thing"],
                                                           "remove": ["new-tool"], "before": s["before"]}
    assert sorted(p.name for p in back.glob("*.deb")) == ["alpha-lib.deb", "old-thing.deb"]
    assert oct((env["root"] / "var/lib/friday/system-ota.json").stat().st_mode & 0o777) == "0o644"
    assert any(c["args"] == ["restart", "friday-satelite", "friday-satellite-agent"] for c in calls(env, "systemctl"))
    assert not any("reboot" in c["args"] for c in calls(env, "systemctl"))


def test_install_detaches_and_the_caller_returns_at_once(env):
    prepare(env)
    r = helper(env, "install", SET)
    assert r.returncode == 0, r.stdout + r.stderr
    run = calls(env, "systemd-run")[0]["args"]
    assert run[:4] == ["--unit", "friday-system-apply", "--collect", "--no-block"]
    assert wait_final(env)["state"] == "installed"


def test_apt_command_is_offline_and_exact(env):
    install(env)
    # apt 3.0 refuses a local .deb with this flag
    assert not any("--no-download" in c["args"] for c in calls(env, "apt-get"))
    args = next(c["args"] for c in changes(env) if c["cmd"] == "apt-get")
    head = ["-y", "--allow-downgrades", "-o", "Dir::Etc::sourcelist=/dev/null",
            "-o", "Dir::Etc::sourceparts=/dev/null", "-o", "Dpkg::Options::=--force-confdef",
            "-o", "Dpkg::Options::=--force-confold", "-o", "DPkg::Lock::Timeout=60", "install"]
    assert args[:len(head)] == head
    rest = args[len(head):]
    assert [a for a in rest if not a.endswith(".deb")] == ["old-thing-"]
    assert all(f"/system/{SET}/new/" in a for a in rest if a.endswith(".deb"))


def test_kernel_hooks_are_off(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")  # so that the way back runs too
    install(env)
    for c in calls(env, "apt-get") + calls(env, "dpkg"):
        assert c["env"] == {"KERNEL": "no", "INITRAMFS": "no", "DEBIAN_FRONTEND": "noninteractive"}, c


def test_health_failure_goes_back(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    r = install(env)
    assert r.returncode == 2, r.stdout
    s = state(env)
    assert (s["state"], s["error"]) == ("went_back", "no wake word loaded")
    assert db(env) == BEFORE


@pytest.mark.parametrize("status", [{"captura_taxa": 0.9}, {"captura_taxa": 1.04}, {"captura_taxa": None},
                                    {"captura_idade_s": 31}, {"captura_idade_s": None}])
def test_microphone_not_at_real_time_is_unhealthy(env, status):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "sick.json").write_text(json.dumps(status))
    install(env)
    assert (state(env)["state"], state(env)["error"]) == ("went_back", "microphone not at real time")
    assert db(env) == BEFORE


def test_installed_versions_are_part_of_the_health(env):
    prepare(env, install=(("alpha-lib", "1.1-1"),), remove=())
    (env["tmp"] / "fakebin" / "apt-get").write_text("#!/bin/sh\nexit 0\n")  # says yes, changes nothing
    helper(env, "install", SET, detached=True)
    assert (state(env)["state"], state(env)["error"]) == ("went_back", "versions differ")


def test_the_way_back_fails(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "apt_back_fails").touch()
    (env["tmp"] / "dpkg_i_fails").touch()
    conf = owned_conffile(env)
    (env["tmp"] / "upgrade_replaces_conffiles").touch()
    r = install(env)
    assert r.returncode == 2
    assert (state(env)["state"], state(env)["step"]) == ("failed", "return")
    # the owner's file is back and our programs run again, whatever the packages are
    assert conf.read_text() == "ours"
    cmds = calls(env)
    last_dpkg = max(i for i, c in enumerate(cmds) if c["cmd"] == "dpkg" and "-i" in c["args"])
    assert any(c["args"][:1] == ["restart"] for c in cmds[last_dpkg:])


def test_dpkg_is_the_last_resort_when_apt_refuses_the_way_back(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "apt_back_fails").touch()
    install(env)
    assert state(env)["state"] == "went_back" and db(env) == BEFORE
    last = next(c["args"] for c in calls(env, "dpkg") if "-i" in c["args"])
    assert "--force-downgrade" in last


def test_apt_fails_in_the_middle(env):
    (env["tmp"] / "apt_fails").touch()
    r = install(env)
    assert r.returncode == 2
    assert (state(env)["state"], state(env)["error"]) == ("went_back", "apt failed")
    assert db(env) == BEFORE
    order = [c["args"][:2] for c in changes(env)]
    assert order[1] == ["--configure", "-a"]  # repaired before the way back


def test_reboot_is_written_before_it_happens_and_recover_proves_it(env):
    r = install(env, reboot=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (state(env)["state"], state(env)["step"]) == ("installing", "reboot")
    assert any(c["args"] == ["reboot"] for c in calls(env, "systemctl"))
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env)["state"] == "installed"


def test_going_back_reboots_at_most_once_more(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    install(env, reboot=True)
    helper(env, "recover", detached=True)  # health after the reboot fails: back, and reboot again
    assert (state(env)["state"], state(env)["step"]) == ("installing", "return_reboot")
    (env["tmp"] / "status.json").write_text(json.dumps({"palavras_carregadas": []}))  # still broken
    helper(env, "recover", detached=True)
    assert state(env)["state"] == "failed"
    assert len([c for c in calls(env, "systemctl") if c["args"] == ["reboot"]]) == 2


def test_a_health_check_cut_again_and_again_ends(env):
    install(env, reboot=True)
    for step in ["health"] * 4 + ["return_health"] * 4:  # the power goes at the same place, start after start
        helper(env, "recover", detached=True, extra={"FRIDAY_SYSTEM_CUT": step})
    helper(env, "recover", detached=True)
    assert state(env)["state"] in ("went_back", "failed")
    assert len([c for c in calls(env, "systemctl") if c["args"] == ["reboot"]]) <= 2


# ------------------------------------------------------------------------------------------- power cuts
@pytest.mark.parametrize("step", STEPS)
def test_power_cut_at_each_step(env, step):
    reboot = step not in ("restart", "return_restart")
    if step.startswith("return"):
        (env["tmp"] / "bad_version").write_text("1.1-1")
    prepare(env, reboot=reboot)
    cut = {"FRIDAY_SYSTEM_CUT": step}
    r = helper(env, "install", SET, detached=True, extra=cut)
    for _ in range(4):
        if r.returncode == 99:
            break
        r = helper(env, "recover", detached=True, extra=cut)
    assert r.returncode == 99, f"the step {step} was never reached: {r.stdout}{r.stderr}"
    assert (state(env)["state"], state(env)["step"]) == ("installing", step)
    for _ in range(3):  # each start runs recover, until the state is final
        helper(env, "recover", detached=True)
    s = state(env)
    if step in ("check", "back"):
        assert s["state"] == "refused" and db(env) == BEFORE, s
        return
    assert s["state"] in ("installed", "went_back"), s
    assert db(env) == (AFTER if s["state"] == "installed" else BEFORE)


def test_apt_killed_in_the_middle_is_repaired_at_start(env):
    (env["tmp"] / "apt_killed").touch()
    r = install(env)
    assert r.returncode == -9 and state(env)["state"] == "installing"
    r = helper(env, "recover")  # what the unit runs: repair, then the detached part
    assert r.returncode == 0, r.stdout + r.stderr
    assert wait_final(env)["state"] == "went_back" and db(env) == BEFORE


def test_recover_at_start_does_not_wait_for_the_health_check(env):
    install(env, reboot=True)
    t0 = time.monotonic()
    assert helper(env, "recover", extra={"FRIDAY_OTA_STATUS_URL": "http://127.0.0.1:1/x",
                                        "FRIDAY_OTA_HEALTH_TIMEOUT": "30"}).returncode == 0
    assert time.monotonic() - t0 < 10
    assert calls(env, "systemd-run")


def test_half_configured_dpkg_is_repaired_at_start_only(env):
    prepare(env)
    d = dict(env["db"], broken={"version": "1", "status": "iF "})
    (env["tmp"] / "db.json").write_text(json.dumps(d))
    r = helper(env, "install", SET)
    assert r.returncode == 2 and "dpkg" in r.stdout
    assert not changes(env)
    assert helper(env, "recover").returncode == 0
    for _ in range(100):
        if changes(env):
            break
        time.sleep(0.05)
    assert [c["args"][:2] for c in changes(env)] == [["--configure", "-a"]]


# ------------------------------------------------------------------------------------------- cut inside an unpack
@pytest.mark.parametrize("package", ["new-tool", "alpha-lib"])
def test_cut_while_dpkg_unpacks_on_the_way_there(env, package):
    (env["tmp"] / "cut_forward").write_text(package)
    r = install(env)
    assert r.returncode == -9 and state(env)["step"] == "apt", r.stdout
    assert helper(env, "recover", detached=True).returncode == 2
    assert (state(env)["state"], db(env)) == ("went_back", BEFORE), state(env)
    if package == "new-tool":
        assert any("--force-remove-reinstreq" in c["args"] for c in calls(env, "dpkg"))


@pytest.mark.parametrize("package", ["old-thing", "alpha-lib"])  # unpacked anew, and downgraded
def test_cut_while_dpkg_unpacks_on_the_way_back(env, package):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "cut_back").write_text(package)
    r = install(env)
    assert r.returncode == -9 and state(env)["step"] == "return", r.stdout
    helper(env, "recover", detached=True)
    assert (state(env)["state"], db(env)) == ("went_back", BEFORE), state(env)


# ------------------------------------------------------------------------------------------- health before and after
@pytest.mark.parametrize("status,why", [({"palavras_carregadas": []}, "wake word"), ({"net_exhausted": True}, "network"),
                                        ({"captura_taxa": 0.9}, "microphone")])
def test_an_unwell_satellite_is_not_touched(env, status, why):
    prepare(env)
    (env["tmp"] / "status.json").write_text(json.dumps(status))
    refused(env, why)


def test_no_agent_is_refused(env):
    prepare(env)
    env["env"]["FRIDAY_OTA_AGENT_PORT"] = "1"
    refused(env, "agent port closed")


def test_a_network_fault_alone_after_the_way_back_is_not_failed(env):
    (env["tmp"] / "after_change.json").write_text(json.dumps({"net_exhausted": True}))
    install(env)
    assert (state(env)["state"], state(env)["error"], db(env)) == ("went_back", "no network", BEFORE)


@pytest.mark.parametrize("status", [{"palavras_carregadas": []}, {"net_exhausted": True, "captura_taxa": 0.5}])
def test_a_program_that_does_not_work_after_the_way_back_is_failed(env, status):
    (env["tmp"] / "after_change.json").write_text(json.dumps(status))
    install(env)
    assert (state(env)["state"], state(env)["step"], db(env)) == ("failed", "health", BEFORE)


# ------------------------------------------------------------------------------------------- the network after a set
def net(env, **cards):
    """The interfaces of the board: "1" a link, "0" none, "" one that is down and does not say."""
    for card, carrier in cards.items():
        folder = env["root"] / "sys/class/net" / card
        (folder / "device").mkdir(parents=True, exist_ok=True)
        (folder / "carrier").write_text(carrier)
        (folder / "operstate").write_text("up" if carrier == "1" else "down")
    (env["root"] / "sys/class/net/lo").mkdir(exist_ok=True)  # no hardware: never looked at


def after_set(env, heard="", **cards):
    (env["tmp"] / "net_after.json").write_text(json.dumps(cards))
    (env["tmp"] / "heard").write_text(heard)


def end_of(env, reboot):
    """The end of an installation, over its reboot when it has one."""
    install(env, reboot=reboot)
    if reboot:
        assert state(env)["step"] == "reboot"
        helper(env, "recover", detached=True)
        if state(env)["step"] == "return_reboot":
            helper(env, "recover", detached=True)
    return state(env)["state"], state(env)["error"], db(env)


@pytest.mark.parametrize("reboot", [False, True])
@pytest.mark.parametrize("before,after,heard,error", [
    ({"wlan0": "1"}, {"wlan0": "0"}, "neighbour\nhome", "no network link"),
    ({"wlan0": "1"}, {"wlan0": ""}, "", "no network link"),  # nothing heard: the radio itself may be the fault
    ({"wlan0": "1"}, {"wlan0": None}, "", "network interface missing"),
    ({"wlan0": "1", "eth0": ""}, {"eth0": None}, "", "network interface missing"),
    ({"wlan0": "0", "eth0": "1"}, {"eth0": "0"}, "neighbour", "no network link"),  # a cable has no router to hear
    ({"wlan0": "1", "eth0": "1"}, {"wlan0": "0", "eth0": "0"}, "neighbour", "no network link"),
])
def test_a_set_that_breaks_the_network_goes_back(env, reboot, before, after, heard, error):
    """The program is well, and nobody could ask this satellite to go back."""
    net(env, **before)
    after_set(env, heard, **after)
    assert end_of(env, reboot) == ("went_back", error, BEFORE)


@pytest.mark.parametrize("reboot", [False, True])
@pytest.mark.parametrize("before,after,heard", [
    ({"wlan0": "1"}, {"wlan0": "0"}, "neighbour\nother"),  # our router is off
    ({"wlan0": "1", "eth0": "1"}, {"eth0": "0"}, "home"),    # the cable is out, the Wi-Fi works
    ({"wlan0": "0", "eth0": "0"}, {"wlan0": "0"}, "home"),   # there was no link before
    ({"wlan0": "1", "eth0": ""}, {}, ""),
])
def test_a_network_that_is_not_the_fault_of_the_set_keeps_it(env, reboot, before, after, heard):
    net(env, **before)
    after_set(env, heard, **after)
    assert end_of(env, reboot) == ("installed", "", AFTER)


@pytest.mark.parametrize("how", ["nm_stopped", "no_profiles_before"])
def test_without_the_names_of_our_networks_a_lost_link_goes_back(env, how):
    """`Only others are heard` needs a name to compare. One that the set lost must not look like a router that is off."""
    net(env, wlan0="1")
    after_set(env, "neighbour", wlan0="0")
    prepare(env, reboot=True)
    if how == "no_profiles_before":
        (env["tmp"] / "nm_stopped").touch()
    helper(env, "install", SET, detached=True)
    (env["tmp"] / "nm_stopped").unlink(missing_ok=True)
    if how == "nm_stopped":
        (env["tmp"] / "nm_stopped").touch()
    helper(env, "recover", detached=True)
    assert (state(env)["step"], state(env)["error"]) == ("return_reboot", "no network link")


def test_a_link_that_comes_back_in_time_is_enough(env):
    """NetworkManager starts again when its package changes: some seconds with no link."""
    env["env"]["FRIDAY_OTA_HEALTH_TIMEOUT"] = "20"
    net(env, wlan0="1")
    after_set(env, "home", wlan0="0")
    prepare(env)
    child = subprocess.Popen([sys.executable, str(HELPER), "install", SET],
                             env={**env["env"], "FRIDAY_SYSTEM_DETACHED": "1"}, stdout=subprocess.DEVNULL)
    for _ in range(200):
        if (env["root"] / "var/lib/friday/system-ota.json").exists() and state(env)["step"] == "health":
            break
        time.sleep(0.05)
    time.sleep(1)
    assert child.poll() is None and state(env)["state"] == "installing"
    net(env, wlan0="1")
    assert child.wait(timeout=15) == 0 and state(env)["state"] == "installed"


def test_the_health_and_the_link_share_one_time_limit(env, monkeypatch):
    """The caller and the VM count on it: a satellite silent for 15 min is told to the owner."""
    module = load_module(env, monkeypatch)
    now = [0.0]
    module.time = types.SimpleNamespace(monotonic=lambda: now[0], time=time.time,
                                        sleep=lambda s: now.__setitem__(0, now[0] + s))
    module.HEALTH_TIMEOUT_S = 0
    module.unwell = lambda network=True: "" if now[0] > 100 else "program not answering"
    module.matches = lambda want: True
    net(env, wlan0="0")
    links = env["root"] / f"var/lib/friday/system/{SET}/links.json"
    links.parent.mkdir(parents=True)
    links.write_text(json.dumps({"links": {"wlan0": True}, "ssids": ["home"]}))
    assert module.proved(SET, {}, 600) == (False, "no network link")
    assert 600 <= now[0] < 610


def timed(env, monkeypatch, card):
    """`proved` on a clock of its own. `card(seconds)` says what the kernel tells of wlan0: (carrier, operstate)."""
    module, now = load_module(env, monkeypatch), [0.0]

    def sleep(seconds):
        now[0] += seconds
        for file, text in zip(("carrier", "operstate"), card(now[0])):
            (env["root"] / "sys/class/net/wlan0" / file).write_text(text)

    module.time = types.SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=sleep)
    module.HEALTH_TIMEOUT_S, module.AGENT_STABLE_S = 0, 20
    module.unwell, module.matches = (lambda network=True: ""), (lambda want: True)
    net(env, wlan0="0")
    after_set(env, "home")
    links = env["root"] / f"var/lib/friday/system/{SET}/links.json"
    links.parent.mkdir(parents=True)
    links.write_text(json.dumps({"links": {"wlan0": True}, "ssids": ["home"]}))
    return module.proved(SET, {}, 180), now[0]


UP, DOWN, WAITS = ("1", "up"), ("0", "down"), ("1", "dormant")


@pytest.mark.parametrize("card", [lambda t: UP if t % 30 < 6 else DOWN, lambda t: WAITS,
                                  lambda t: UP if 170 <= t < 184 else DOWN], ids=["flaps", "no_key", "last_moment"])
def test_a_link_that_does_not_hold_is_no_link(env, monkeypatch, card):
    """Wi-Fi that joins and then fails the key exchange has a carrier each time, and the kernel says `dormant`."""
    end, seconds = timed(env, monkeypatch, card)
    assert end == (False, "no network link") and 180 <= seconds <= 202


@pytest.mark.parametrize("comes,up", [(100, UP), (100, ("1", "unknown")), (175, UP)])
def test_a_link_that_comes_late_and_holds_is_a_link(env, monkeypatch, comes, up):
    """`unknown`: the driver does not report it, and then the kernel documentation says to use the interface."""
    end, seconds = timed(env, monkeypatch, lambda t: up if t >= comes else DOWN)
    assert end == (True, "") and comes + 20 <= seconds <= comes + 24


@pytest.mark.parametrize("content", [None, "", "[]", '{"links": 3, "ssids": []}', '{"links": {"wlan0": true}}'])
def test_a_set_with_no_record_of_the_network_is_not_checked_and_the_log_says_so(env, content):
    """An installation that the helper before this one started has no links.json."""
    net(env, wlan0="1")
    after_set(env, "home", wlan0="0")
    install(env, reboot=True)
    links = env["root"] / f"var/lib/friday/system/{SET}/links.json"
    links.unlink() if content is None else links.write_text(content)
    r = helper(env, "recover", detached=True)
    assert state(env)["state"] == "installed" and "network not checked" in r.stdout, r.stdout


@pytest.mark.parametrize("how", ["sick", "go-back"])
def test_the_way_back_never_waits_for_a_network(env, how):
    net(env, wlan0="1")
    if how == "sick":
        (env["tmp"] / "bad_version").write_text("1.1-1")
    else:
        assert install(env).returncode == 0
    n = len(calls(env))
    net(env, wlan0="0")
    (env["tmp"] / "nm_stopped").touch()
    env["env"]["FRIDAY_OTA_HEALTH_TIMEOUT"] = "2" if how == "sick" else "60"
    t0 = time.monotonic()
    install(env) if how == "sick" else helper(env, "go-back", detached=True)
    assert (state(env)["state"], db(env)) == ("went_back", BEFORE) and time.monotonic() - t0 < 30
    assert not [c for c in calls(env, "nmcli") if "wifi" in c["args"]] and (how == "sick" or not [
        c for c in calls(env)[n:] if c["cmd"] == "nmcli"])


def test_the_names_of_our_networks_are_for_root_only(env):
    net(env, wlan0="1")
    install(env)
    links = env["root"] / f"var/lib/friday/system/{SET}/links.json"
    assert json.loads(links.read_text()) == {"links": {"wlan0": True}, "ssids": ["home"]}
    assert links.stat().st_mode & 0o777 == 0o600


# ------------------------------------------------------------------------------------------- the red light
LIGHT = ["start", "--no-block", "friday-error-light.service"]


def lights(env):
    return [c["args"] for c in calls(env, "systemctl") if c["args"] == LIGHT]


@pytest.mark.parametrize("how", ["apt_back_fails", "after_change.json"])
def test_a_failed_end_starts_the_error_light_and_so_does_each_start_after(env, how):
    if how == "apt_back_fails":
        (env["tmp"] / "bad_version").write_text("1.1-1")
        (env["tmp"] / "apt_back_fails").touch()
        (env["tmp"] / "dpkg_i_fails").touch()
    else:
        (env["tmp"] / how).write_text(json.dumps({"palavras_carregadas": []}))
    install(env)
    assert state(env)["state"] == "failed" and len(lights(env)) == 1
    assert helper(env, "recover").returncode == 0
    assert len(lights(env)) == 2


def test_a_way_back_that_works_starts_no_light(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    install(env)
    assert state(env)["state"] == "went_back"
    assert helper(env, "recover").returncode == 0
    assert not lights(env)


# ------------------------------------------------------------------------------------------- recover never blocks
def test_recover_at_start_leaves_dpkg_to_the_detached_unit(env):
    """A postinst that starts a later unit would wait for a job that waits for this unit."""
    (env["tmp"] / "apt_killed").touch()
    install(env)
    (env["tmp"] / "no_spawn").touch()
    n = len(changes(env))
    assert helper(env, "recover").returncode == 0
    assert len(changes(env)) == n and calls(env, "systemd-run")[-1]["args"][-1] == "recover"
    unit = (ROOT / "agents/satellite/friday-system-recover.service").read_text()
    assert "\nTimeoutStartSec=2min\n" in unit


# ------------------------------------------------------------------------------------------- a real failure stays
def test_after_a_failed_way_back_nothing_new_starts(env):
    (env["tmp"] / "after_change.json").write_text(json.dumps({"palavras_carregadas": []}))
    install(env)
    assert state(env)["state"] == "failed"
    before = (env["root"] / "var/lib/friday/system-ota.json").read_text()
    r = helper(env, "prepare", str(make_plan(env, number="2027.01.07")), str(env["dl"]))
    assert r.returncode == 2 and "failed" in r.stdout
    for number in (SET, "2027.01.07"):
        for detached in (False, True):
            r = helper(env, "install", number, detached=detached)
            assert r.returncode == 2 and "failed" in r.stdout, r.stdout
    assert (env["root"] / "var/lib/friday/system-ota.json").read_text() == before
    lock = hold_update_lock(env)  # even a refusal for the lock leaves it
    try:
        assert helper(env, "install", SET, detached=True).returncode == 2
    finally:
        lock.close()
    assert (env["root"] / "var/lib/friday/system-ota.json").read_text() == before


def test_a_later_attempt_after_a_refusal_works(env):
    prepare(env)
    (env["tmp"] / "low_voltage").touch()
    helper(env, "install", SET, detached=True)
    assert state(env)["state"] == "refused"
    (env["tmp"] / "low_voltage").unlink()
    prepare(env)
    assert helper(env, "install", SET, detached=True).returncode == 0 and state(env)["state"] == "installed"


def test_apt_that_never_gets_the_lock_is_a_refusal(env):
    (env["tmp"] / "apt_locked").touch()
    r = install(env)
    s = state(env)
    assert r.returncode == 2 and (s["state"], s["step"], s["error"]) == ("refused", "apt", "dpkg is in use"), s
    assert db(env) == BEFORE and [c["cmd"] for c in changes(env)] == ["apt-get"]
    assert not any(c["args"][:1] == ["restart"] for c in calls(env, "systemctl"))


@pytest.mark.parametrize("status", ["iHR", "iU "])
def test_refused_after_apt_only_when_it_is_true(env, status):
    (env["tmp"] / "locked_after_unpack").write_text(status)
    install(env)
    assert (state(env)["state"], db(env)) == ("went_back", BEFORE), state(env)


# ------------------------------------------------------------------------------------- the caller was told ok
@pytest.mark.parametrize("how", ["low_voltage", "no_files"])
def test_a_detached_go_back_that_is_refused_writes_a_result(env, how):
    install(env)
    if how == "low_voltage":
        (env["tmp"] / "low_voltage").touch()
    else:
        (env["root"] / f"var/lib/friday/system/{SET}/back/old-thing.deb").rename(env["tmp"] / "kept.deb")
    at = state(env)["at"]
    assert helper(env, "go-back", detached=True).returncode == 2
    s = state(env)
    assert (s["state"], s["step"], s["set"], s["previous"]) == ("refused", "check", SET, SET) and s["at"] != at, s
    assert s["error"] and s["last"]["set"] == SET and db(env) == AFTER


def test_a_detached_go_back_with_nothing_to_undo_writes_a_result(env):
    old = "2027.01.05"
    prepare(env, install=(("alpha-lib", "1.0-2"),), remove=(), number=old)
    assert helper(env, "install", old, detached=True).returncode == 0
    assert install(env).returncode == 0
    assert helper(env, "go-back", detached=True).returncode == 0
    assert helper(env, "go-back", detached=True).returncode == 2
    s = state(env)
    assert (s["state"], s["set"], s["previous"]) == ("refused", old, old), s


# ------------------------------------------------------------------------------------- a failed one looks again
def failed_by_health(env):
    (env["tmp"] / "after_change.json").write_text(json.dumps({"palavras_carregadas": []}))
    install(env)
    assert state(env)["state"] == "failed"


def test_a_start_that_finds_health_back_turns_failed_into_went_back(env):
    failed_by_health(env)
    (env["tmp"] / "after_change.json").unlink()
    n = len(changes(env))
    assert helper(env, "recover").returncode == 0  # what the unit runs: it only detaches
    for _ in range(200):
        if state(env)["state"] != "failed":
            break
        time.sleep(0.05)
    assert state(env)["state"] == "went_back" and len(changes(env)) == n, state(env)
    prepare(env, number="2027.01.07")  # nothing holds new installations back


def test_a_start_finishes_a_failed_dpkg_and_then_looks(env):
    """Unplug and plug in is the way out of a red light, so a start tries to repair."""
    failed_by_health(env)
    (env["tmp"] / "after_change.json").unlink()
    d = json.loads((env["tmp"] / "db.json").read_text())
    d["alpha-lib"]["status"] = "iF "
    (env["tmp"] / "db.json").write_text(json.dumps(d))
    n = len(changes(env))
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env)["state"] == "went_back" and db(env) == BEFORE, state(env)
    assert [c["cmd"] for c in changes(env)[n:]] == ["dpkg"]


@pytest.mark.parametrize("why", ["program", "versions", "audit"])
def test_a_start_keeps_failed_when_something_is_still_wrong_and_changes_nothing(env, why):
    failed_by_health(env)
    if why != "program":
        (env["tmp"] / "after_change.json").unlink()
        d = json.loads((env["tmp"] / "db.json").read_text())
        if why == "versions":
            d["alpha-lib"]["version"] = "1.1-1"
        else:
            d["broken"] = {"version": "1", "status": "iHR"}  # `dpkg --configure` leaves it
        (env["tmp"] / "db.json").write_text(json.dumps(d))
    n, before = len(changes(env)), state(env)
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env) == before
    # the only thing a start does to a failed one is to finish what is unpacked
    assert [c["args"][:2] for c in changes(env)[n:]] == ([["--configure", "-a"]] if why == "audit" else [])


# ------------------------------------------------------------------------------------------- the card is full
# runs the real helper with a write_json that finds the card full: always, or until our downloads are gone
FULL_CARD = '''import errno, glob, importlib.machinery, importlib.util, os, sys
helper, mode = os.environ["FULL_HELPER"], os.environ["FULL_MODE"]
loader = importlib.machinery.SourceFileLoader("on_a_full_card", helper)
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)
real = m.write_json

def write_json(path, data, mode_=0o644):
    changed = os.path.exists(os.environ["FAKE_DIR"] + "/changed")
    if (mode == "from_the_start" or changed and (mode == "for_ever" or glob.glob(m.SETS + "/*/new/*.deb"))):
        raise OSError(errno.ENOSPC, "No space left on device")
    real(path, data, mode_)

m.write_json = write_json
sys.exit(m.main(sys.argv[1:]))
'''


def on_full_card(env, mode, *args):
    script = env["tmp"] / "full_card.py"
    script.write_text(FULL_CARD)
    return helper(env, *args, detached=True, script=script, extra={"FULL_HELPER": str(HELPER), "FULL_MODE": mode})


def files_of(env, what):
    return sorted(p.name for p in (env["root"] / f"var/lib/friday/system/{SET}/{what}").glob("*.deb"))


def restarts(env):
    return [c for c in calls(env, "systemctl") if c["args"][:1] == ["restart"]]


def reboots(env):
    return [c for c in calls(env, "systemctl") if c["args"] == ["reboot"]]


@pytest.mark.parametrize("sick", [False, True])
def test_a_card_that_fills_in_apt_gets_its_space_back_and_a_written_end(env, sick):
    if sick:
        (env["tmp"] / "bad_version").write_text("1.1-1")
    prepare(env)
    on_full_card(env, "until_freed", "install", SET)
    assert (state(env)["state"], db(env)) == (("went_back", BEFORE) if sick else ("installed", AFTER)), state(env)
    assert not files_of(env, "new") and files_of(env, "back") == ["alpha-lib.deb", "old-thing.deb"]


def test_on_a_card_that_stays_full_the_old_packages_still_come_back(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    conf = owned_conffile(env)
    (env["tmp"] / "upgrade_replaces_conffiles").touch()
    prepare(env)
    r = on_full_card(env, "for_ever", "install", SET)
    assert r.returncode == 2 and db(env) == BEFORE and conf.read_text() == "ours", r.stdout
    assert restarts(env) and "not written" in r.stdout
    assert state(env)["state"] == "installing"  # the next start writes it
    assert helper(env, "recover", detached=True).returncode == 2
    assert state(env)["state"] == "went_back"


def test_no_reboot_on_a_way_back_that_cannot_write_it(env):
    prepare(env, reboot=True)
    on_full_card(env, "for_ever", "install", SET)
    assert len(reboots(env)) == 1  # the forward one: after it the state says `apt`, so it goes back
    for _ in range(3):
        on_full_card(env, "for_ever", "recover")
    assert len(reboots(env)) == 1 and db(env) == BEFORE and restarts(env)


def test_a_way_back_that_fails_on_a_full_card_ends_within_one_start(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "apt_back_fails").touch()
    (env["tmp"] / "dpkg_i_fails").touch()
    prepare(env)
    r = on_full_card(env, "for_ever", "install", SET)
    assert r.returncode == 2 and restarts(env) and lights(env), r.stdout
    assert len([c for c in calls(env, "dpkg") if "-i" in c["args"]]) == 1


def test_leftovers_of_ours_are_removed_before_the_way_back(env):
    (env["tmp"] / "bad_version").write_text("1.1-1")
    conf = owned_conffile(env)
    prepare(env)
    left = [env["root"] / "var/lib/friday/system-ota.json.tmp", env["root"] / "etc/alpha.conf.friday-new",
            env["root"] / f"var/lib/friday/system/{SET}/plan.json.tmp"]
    for f in left[:]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    install_result = helper(env, "install", SET, detached=True)
    assert state(env)["state"] == "went_back" and conf.read_text() == "ours", install_result.stdout
    assert not [f for f in left if f.exists()]


@pytest.mark.parametrize("command", ["install", "go-back"])
def test_a_card_full_before_the_first_change_refuses(env, command):
    if command == "go-back":
        install(env)
    else:
        prepare(env)
    n = len(changes(env))
    r = on_full_card(env, "from_the_start", *(["install", SET] if command == "install" else ["go-back"]))
    assert r.returncode == 2 and "refused at" in r.stdout and "OSError" in r.stdout, r.stdout
    assert len(changes(env)) == n


def test_a_failed_that_is_written_late_starts_the_error_light_again(env):
    """The first start of the light finds no `failed` on the card and ends."""
    (env["tmp"] / "bad_version").write_text("1.1-1")
    (env["tmp"] / "apt_back_fails").touch()
    (env["tmp"] / "dpkg_i_fails").touch()
    prepare(env)
    script = env["tmp"] / "late.py"
    script.write_text(FULL_CARD.replace('''    real(path, data, mode_)''', '''    once = os.environ["FAKE_DIR"] + "/full_once"
    if data.get("state") == "failed" and not os.path.exists(once):
        open(once, "w").close()
        raise OSError(errno.ENOSPC, "No space left on device")
    real(path, data, mode_)'''))
    helper(env, "install", SET, detached=True, script=script, extra={"FULL_HELPER": str(HELPER), "FULL_MODE": "never"})
    assert state(env)["state"] == "failed" and len(lights(env)) == 2


def test_a_go_back_cut_at_its_first_write_is_finished_at_the_next_start(env):
    install(env)
    script = env["tmp"] / "cut_first.py"
    script.write_text(FULL_CARD.replace('''    real(path, data, mode_)''', '''    real(path, data, mode_)
    if path == m.STATE:
        os._exit(99)'''))
    r = helper(env, "go-back", detached=True, script=script, extra={"FULL_HELPER": str(HELPER), "FULL_MODE": "never"})
    assert r.returncode == 99, r.stdout + r.stderr
    helper(env, "recover", detached=True)
    assert (state(env)["state"], state(env)["set"], db(env)) == ("went_back", SET, BEFORE), state(env)


def test_a_set_whose_downloads_were_freed_is_not_prepared(env):
    prepare(env)
    for f in (env["root"] / f"var/lib/friday/system/{SET}/new").glob("*.deb"):
        f.unlink()
    r = helper(env, "install", SET)
    assert r.returncode == 2 and "set not prepared" in r.stdout, r.stdout


# ------------------------------------------------------------------------------------------- small ones
def test_a_conffile_that_the_new_version_dropped_is_not_brought_back(env):
    conf = owned_conffile(env)
    (env["tmp"] / "upgrade_drops_conffiles").touch()
    install(env)
    assert state(env)["state"] == "installed" and not conf.exists()


def load_module(env, monkeypatch):
    for k, v in env["env"].items():
        monkeypatch.setenv(k, v)
    loader = importlib.machinery.SourceFileLoader("system_apply_under_test", str(HELPER))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def test_a_prune_error_never_undoes_a_success(env, monkeypatch):
    module = load_module(env, monkeypatch)

    def broken(*a):
        raise OSError("disk")
    monkeypatch.setattr(module, "prune", broken)
    monkeypatch.setattr(module, "healthy", lambda *a, **k: (True, ""))
    st = {"set": SET, "state": "installing", "step": "", "error": "", "before": {}}
    plan = {"install": [], "remove": []}
    assert module.guarded(st, lambda: module.prove(st, plan, 1)) == 0
    assert state(env)["state"] == "installed"


@pytest.mark.parametrize("detached", [False, True])
def test_the_ota_waits_while_a_system_installation_is_pending(env, detached):
    rel = env["root"] / "opt/friday/releases/v0.9.0"
    rel.mkdir(parents=True)
    (rel / ".complete").touch()
    (env["root"] / "var/lib/friday").mkdir(parents=True, exist_ok=True)
    (env["root"] / "var/lib/friday/system-ota.json").write_text(json.dumps({"state": "installing", "set": SET}))
    r = helper(env, "activate", "v0.9.0", script=OTA_HELPER,
               extra={"FRIDAY_OTA_DETACHED": "1"} if detached else {})
    assert r.returncode == 2 and "refused at lock" in r.stdout, r.stdout
    assert not calls(env, "systemd-run") and not (env["root"] / "var/lib/friday/ota.json").exists()


# ------------------------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("lockfile", ["lock-frontend", "lock"])
def test_dpkg_locked_is_refused_and_nothing_is_killed(env, lockfile):
    prepare(env)
    path = env["root"] / "var/lib/dpkg" / lockfile
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl,sys,time\n"
                               "f=open(sys.argv[1],'w'); fcntl.lockf(f, fcntl.LOCK_EX); print('ok', flush=True)\n"
                               "time.sleep(60)", str(path)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline() == "ok\n"
        r = helper(env, "install", SET)
        assert r.returncode == 2 and "dpkg is in use" in r.stdout, r.stdout
        assert holder.poll() is None and not changes(env) and not calls(env, "systemd-run")
        assert not (env["root"] / "var/lib/friday/system-ota.json").exists()
    finally:
        holder.kill()
        holder.wait()


def refused(env, text):
    r = helper(env, "install", SET)
    assert r.returncode == 2 and text in r.stdout, r.stdout
    assert not changes(env) and not calls(env, "systemd-run")
    r = helper(env, "install", SET, detached=True)  # the same rule inside the detached part
    assert r.returncode == 2 and state(env)["state"] == "refused" and state(env)["step"] == "check"
    assert not changes(env)


def test_full_card_is_refused_before_the_first_change(env):
    prepare(env)
    env["env"]["FRIDAY_SYSTEM_FREE_BYTES"] = str(500 * 1024 * 1024)  # the margin alone, nothing for the files
    refused(env, "space")


def test_low_voltage_is_refused(env):
    prepare(env)
    (env["tmp"] / "low_voltage").touch()
    refused(env, "voltage")


def test_apt_that_wants_more_than_the_plan_is_refused(env):
    prepare(env)
    (env["tmp"] / "apt_extra_removal").touch()
    refused(env, "libfriend")


def drop_back(env, number=SET):
    """The preparation could not make the way back: `install` makes it."""
    shutil.rmtree(env["root"] / f"var/lib/friday/system/{number}/back")


def test_repack_failure_changes_nothing(env):
    prepare(env)
    drop_back(env)
    (env["tmp"] / "repack_fails_old-thing").touch()
    r = helper(env, "install", SET, detached=True)
    assert r.returncode == 2
    assert (state(env)["state"], state(env)["step"]) == ("refused", "back")
    assert "old-thing" in state(env)["error"] and not changes(env) and db(env) == BEFORE


def test_no_repack_tool_refuses_a_set(env):
    prepare(env)
    (env["tmp"] / "fakebin" / "dpkg-repack").unlink()
    if shutil.which("dpkg-repack"):
        pytest.skip("the test host has dpkg-repack")
    refused(env, "dpkg-repack")


def test_bootstrap_goes_back_by_removing(env):
    (env["tmp"] / "fakebin" / "dpkg-repack").unlink()
    (env["tmp"] / "after_change.json").write_text(json.dumps({"palavras_carregadas": []}))
    install(env, install=(("new-tool", "2.0"),), remove=(), kind="bootstrap")
    assert db(env) == BEFORE and state(env)["state"] == "failed"  # unhealthy either way, but the tool is gone
    assert any("new-tool-" in c["args"] for c in calls(env, "apt-get"))


def test_bootstrap_never_changes_an_installed_package(env):
    prepare(env, install=(("alpha-lib", "1.1-1"),), remove=(), kind="bootstrap")
    refused(env, "bootstrap")


# ------------------------------------------------------------------------------------------- the way back, made before
def repacked(env):
    return [c["args"][-1] for c in calls(env, "dpkg-repack")]


def test_the_way_back_is_made_in_the_preparation_with_low_priority(env):
    """Spec §7: she hears while it is made. `install` turns the wake words off."""
    prepare(env)
    made = calls(env, "dpkg-repack")
    assert [c["args"][-1] for c in made] == ["alpha-lib", "old-thing"]
    assert all(c["nice"] == 19 and c["threads"] == "1" for c in made)
    assert not (env["root"] / "var/lib/friday/system-ota.json").exists() and not changes(env)
    assert helper(env, "install", SET, detached=True).returncode == 0
    assert len(repacked(env)) == 2
    assert helper(env, "go-back", detached=True).returncode == 0 and db(env) == BEFORE


@pytest.mark.parametrize("how", ["version", "gone", "new", "file_missing"])
def test_a_way_back_that_does_not_fit_is_made_again(env, how):
    prepare(env)
    now = json.loads((env["tmp"] / "db.json").read_text())
    if how == "version":
        now["alpha-lib"]["version"] = "1.0-5"
    elif how == "gone":
        del now["old-thing"]
    elif how == "new":
        now["new-tool"] = {"version": "1.5", "status": "ii "}
    else:
        os.remove(env["root"] / f"var/lib/friday/system/{SET}/back/old-thing.deb")
    (env["tmp"] / "db.json").write_text(json.dumps(now))
    before = db(env)
    assert helper(env, "install", SET, detached=True).returncode == 0, state(env)
    assert len(repacked(env)) > 2
    assert helper(env, "go-back", detached=True).returncode == 0 and db(env) == before


def test_a_package_without_a_way_back_is_found_in_the_preparation(env):
    (env["tmp"] / "repack_fails_old-thing").touch()
    r = helper(env, "prepare", str(make_plan(env)), str(env["dl"]))
    assert r.returncode == 2 and "refused at back: cannot repack old-thing" in r.stdout, r.stdout
    assert not [p for p in (env["root"] / "var/lib/friday/system").iterdir()]  # nothing half made stays


@pytest.mark.parametrize("path", ["prepare", "install"])
@pytest.mark.parametrize("left", [0, 500 * 1024 * 1024 - 1, 500 * 1024 * 1024])
def test_a_card_that_fills_during_the_copy_does_not_blame_the_package(env, path, left):
    """The server holds a package that cannot be repacked, for all satellites. A full card says nothing about it."""
    free = env["tmp"] / "free_bytes"
    free.write_text(str(10 ** 12))
    env["env"]["FRIDAY_SYSTEM_FREE_BYTES"] = str(free)
    wanted = "refused at check: no space" if left < 500 * 1024 * 1024 else "refused at back: cannot repack alpha-lib"
    if path == "install":
        prepare(env)
        drop_back(env)
    (env["tmp"] / "card_fills").write_text(str(left))
    if path == "prepare":
        r = helper(env, "prepare", str(make_plan(env)), str(env["dl"]))
    else:
        r = helper(env, "install", SET, detached=True)
        assert (state(env)["state"], wanted) == ("refused", f"refused at {state(env)['step']}: {state(env)['error']}")
    assert r.returncode == 2 and wanted in r.stdout, r.stdout
    assert not changes(env) and db(env) == BEFORE
    assert not list((env["root"] / "var/lib/friday/system").rglob("back.new"))  # its room is given back
    (env["tmp"] / "card_fills").unlink()
    free.write_text(str(10 ** 12))
    if path == "prepare":
        prepare(env)
    assert helper(env, "install", SET, detached=True).returncode == 0, state(env)


def test_what_a_cut_preparation_left_is_removed_by_the_next_one(env):
    sets = env["root"] / "var/lib/friday/system"
    (sets / ".2027.01.05.new" / "new").mkdir(parents=True)
    lock = hold_update_lock(env)  # it may be the one in use
    try:
        assert helper(env, "prepare", str(make_plan(env)), str(env["dl"])).returncode == 2
        assert (sets / ".2027.01.05.new").exists()
    finally:
        lock.close()
    prepare(env)
    assert [p.name for p in sets.iterdir()] == [SET]


@pytest.mark.parametrize("why", ["low_voltage", "space", "by_hand_during_repack"])
def test_what_can_pass_leaves_the_way_back_to_the_installation(env, why):
    """The files of the set are kept: a refusal here would download them again."""
    if why == "space":
        env["env"]["FRIDAY_SYSTEM_FREE_BYTES"] = "1"
    else:
        (env["tmp"] / why).touch()
    prepare(env)
    base = env["root"] / f"var/lib/friday/system/{SET}"
    assert (base / "plan.json").exists() and not (base / "back").exists() and not (base / "back.new").exists()
    env["env"].pop("FRIDAY_SYSTEM_FREE_BYTES", None)
    (env["tmp"] / "low_voltage").unlink(missing_ok=True)
    assert helper(env, "install", SET, detached=True).returncode == 0, state(env)


# ------------------------------------------------------------------------------------------- bootstrap, then its set
@pytest.mark.parametrize("earlier", [False, True])
def test_a_bootstrap_is_not_an_installed_set(env, earlier):
    """It only brings dpkg-repack; the set of the same number comes right after it."""
    old = "2027.01.05"
    if earlier:
        prepare(env, install=(("alpha-lib", "1.0-2"),), remove=(), number=old)
        assert helper(env, "install", old, detached=True).returncode == 0
    start = db(env)
    previous = old if earlier else None
    last = state(env)["last"] if earlier else None
    assert install(env, install=(("dpkg-repack", "1.54"),), remove=(), kind="bootstrap").returncode == 0
    s = state(env)
    assert (s["state"], s["set"], s["previous"], s.get("last")) == ("installed", SET, previous, last), s
    assert install(env).returncode == 0, state(env)  # the normal set of the same number
    s = state(env)
    assert (s["state"], s["previous"], s["last"]["set"]) == ("installed", previous, SET), s
    assert db(env) == {**AFTER, "dpkg-repack": "1.54"}
    assert helper(env, "go-back", detached=True).returncode == 0, state(env)
    assert db(env) == {**start, "dpkg-repack": "1.54"}


# ------------------------------------------------------------------------------------------- go-back
def test_no_network_on_the_way_back(env):
    install(env)
    n = len(calls(env))
    assert helper(env, "go-back", detached=True).returncode == 0, state(env)
    assert (state(env)["state"], state(env)["set"], db(env)) == ("went_back", SET, BEFORE)
    back = calls(env)[n:]
    assert any(c["cmd"] == "apt-get" for c in back)
    assert not any("://" in a for c in back for a in c["args"])
    for c in [c for c in back if c["cmd"] == "apt-get"]:
        assert "Dir::Etc::sourcelist=/dev/null" in c["args"] and "Dir::Etc::sourceparts=/dev/null" in c["args"]


def test_go_back_is_only_for_the_last_installed_set_with_its_files(env):
    assert helper(env, "go-back").returncode == 2
    install(env)
    os.remove(env["root"] / f"var/lib/friday/system/{SET}/back/old-thing.deb")
    r = helper(env, "go-back")
    assert r.returncode == 2 and "files" in r.stdout
    assert state(env)["state"] == "installed"


@pytest.mark.parametrize("how", ["low_voltage", "repack_fails_alpha-lib", "bad_version"])
def test_a_later_attempt_that_changes_nothing_keeps_the_way_back(env, how):
    install(env)
    prepare(env, install=(("alpha-lib", "1.2-1"),), remove=(), number="2027.01.07")
    drop_back(env, "2027.01.07")
    (env["tmp"] / how).write_text("1.2-1")
    helper(env, "install", "2027.01.07", detached=True)
    s = state(env)
    assert s["state"] == ("went_back" if how == "bad_version" else "refused") and db(env) == AFTER
    assert s["last"]["set"] == SET and s["previous"] == SET  # what the agent reports as installed
    (env["tmp"] / how).unlink()
    assert helper(env, "go-back", detached=True).returncode == 0, state(env)
    assert (state(env)["set"], state(env)["state"], db(env)) == (SET, "went_back", BEFORE)
    assert helper(env, "go-back").returncode == 2  # once


def test_installing_the_installed_set_again_changes_nothing(env):
    install(env)
    n = len(changes(env))
    assert helper(env, "install", SET, detached=True).returncode == 0
    assert len(changes(env)) == n and state(env)["state"] == "installed"
    assert helper(env, "go-back", detached=True).returncode == 0 and db(env) == BEFORE


def test_the_two_newest_sets_stay(env):
    for number, version in (("2027.01.06", "1.1-1"), ("2027.01.06.1", "1.2-1"), ("2027.01.07", "1.3-1")):
        prepare(env, install=(("alpha-lib", version),), remove=(), number=number)
        assert helper(env, "install", number, detached=True).returncode == 0
    assert sorted(p.name for p in (env["root"] / "var/lib/friday/system").iterdir() if p.is_dir()) == [
        "2027.01.06.1", "2027.01.07"]
    assert state(env)["previous"] == "2027.01.06.1"


def owned_conffile(env):
    """A configuration file of alpha-lib that the owner changed."""
    conf = env["root"] / "etc/alpha.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("ours")
    d = dict(env["db"])
    d["alpha-lib"] = dict(d["alpha-lib"], conffiles={"/etc/alpha.conf": hashlib.md5(b"theirs").hexdigest()})
    (env["tmp"] / "db.json").write_text(json.dumps(d))
    return conf


def test_conffiles_changed_by_the_owner_stay(env):
    """dpkg-repack packs the changed file as it is, so after a way back dpkg takes it for the package's own file and
    the next upgrade would replace it."""
    conf = owned_conffile(env)
    (env["tmp"] / "upgrade_replaces_conffiles").touch()
    install(env)
    assert state(env)["state"] == "installed" and conf.read_text() == "ours"
    helper(env, "go-back", detached=True)
    assert conf.read_text() == "ours"
    d = json.loads((env["tmp"] / "db.json").read_text())  # as dpkg sees it now: the md5 of our own file
    d["alpha-lib"]["conffiles"] = {"/etc/alpha.conf": hashlib.md5(b"ours").hexdigest()}
    (env["tmp"] / "db.json").write_text(json.dumps(d))
    prepare(env, install=(("alpha-lib", "1.2-1"),), remove=(), number="2027.01.07")
    assert helper(env, "install", "2027.01.07", detached=True).returncode == 0
    assert conf.read_text() == "ours"


# ------------------------------------------------------------------------------------------- prepare
def test_wrong_hash_or_path_outside_the_folder_is_refused(env):
    plan = make_plan(env)
    first = sorted(env["dl"].iterdir())[0]
    good = first.read_bytes()
    first.write_bytes(good + b" ")
    assert helper(env, "prepare", str(plan), str(env["dl"])).returncode == 2
    first.unlink()
    outside = env["tmp"] / "outside.deb"
    outside.write_bytes(good)
    first.symlink_to(outside)  # the right bytes, but outside the folder
    assert helper(env, "prepare", str(plan), str(env["dl"])).returncode == 2
    bad = json.loads(plan.read_text())
    for number in ("../../etc", "2027.01.06/.."):
        bad["set"] = number
        plan.write_text(json.dumps(bad))
        assert helper(env, "prepare", str(plan), str(env["dl"])).returncode == 2
        assert helper(env, "install", number).returncode == 2
    assert not (env["root"] / "var/lib/friday/system" / SET).exists()


@pytest.mark.parametrize("field,value", [("Package", "other"), ("Version", "9"), ("Architecture", "amd64")])
def test_the_inside_of_each_file_is_checked(env, field, value):
    meta = {"Package": "new-tool", "Version": "2.0", "Architecture": "arm64", field: value}
    plan = make_plan(env, install=(("new-tool", "2.0"),), remove=())
    data = json.dumps(meta).encode()
    sha = hashlib.sha256(data).hexdigest()
    (env["dl"] / f"{sha}.deb").write_bytes(data)
    p = json.loads(plan.read_text())
    p["install"][0].update(sha256=sha, size=len(data), url=f"/v1/system/file/{sha}")
    plan.write_text(json.dumps(p))
    r = helper(env, "prepare", str(plan), str(env["dl"]))
    assert r.returncode == 2 and "new-tool" in r.stdout


def test_wrong_size_is_refused(env):
    plan = make_plan(env)
    p = json.loads(plan.read_text())
    p["install"][0]["size"] += 1
    plan.write_text(json.dumps(p))
    assert helper(env, "prepare", str(plan), str(env["dl"])).returncode == 2


def test_after_prepare_the_download_folder_is_not_read(env):
    prepare(env)
    shutil.rmtree(env["dl"])
    assert helper(env, "install", SET, detached=True).returncode == 0


def test_prepare_never_replaces_the_files_of_the_installed_set(env):
    install(env)
    r = helper(env, "prepare", str(make_plan(env)), str(env["dl"]))
    assert r.returncode == 2
    assert (env["root"] / f"var/lib/friday/system/{SET}/back/back.json").exists()


# ------------------------------------------------------------------------------------------- the shared lock
def hold_update_lock(env):
    (env["root"] / "run").mkdir(exist_ok=True)
    f = open(env["root"] / "run/friday-update.lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def test_ota_and_system_ota_never_run_together(env):
    prepare(env)
    rel = env["root"] / "opt/friday/releases/v0.9.0"
    rel.mkdir(parents=True)
    (rel / ".complete").touch()
    lock = hold_update_lock(env)  # somebody is updating
    try:
        for script, args in ((HELPER, ("install", SET)), (OTA_HELPER, ("activate", "v0.9.0"))):
            r = helper(env, *args, script=script)
            assert r.returncode == 2 and "another update" in r.stdout, r.stdout
        assert not calls(env, "systemd-run")
        assert helper(env, "install", SET, detached=True).returncode == 2 and not changes(env)
        # the detached parts of the OTA wait: the work starts only when the lock is free
        child = subprocess.Popen([sys.executable, str(OTA_HELPER), "activate", "v0.9.0"],
                                 env=dict(env["env"], FRIDAY_OTA_DETACHED="1"), stdout=subprocess.DEVNULL)
        time.sleep(1.5)
        assert child.poll() is None and not (env["root"] / "var/lib/friday/ota.json").exists()
    finally:
        lock.close()
    child.wait(timeout=60)
    assert (env["root"] / "var/lib/friday/ota.json").exists()


@pytest.mark.parametrize("args,detached", [(("prepare",), False), (("install", SET), False),
                                           (("install", SET), True), (("go-back",), False), (("go-back",), True)])
def test_a_held_lock_is_refused_at_lock(env, args, detached):
    install(env)
    prepare(env, install=(("alpha-lib", "1.2-1"),), remove=(), number="2027.01.07")
    if args == ("prepare",):
        args = ("prepare", str(make_plan(env, number="2027.01.08")), str(env["dl"]))
    elif args[0] == "install":
        args = ("install", "2027.01.07")
    state_file = env["root"] / "var/lib/friday/system-ota.json"
    before, n = state_file.read_text(), len(changes(env))
    lock = hold_update_lock(env)
    try:
        r = helper(env, *args, detached=detached)
    finally:
        lock.close()
    assert r.returncode == 2 and "refused at lock: another update is running" in r.stdout, r.stdout
    assert len(changes(env)) == n
    if not detached:  # the caller reads the exit code
        assert state_file.read_text() == before
        return
    s = state(env)  # the caller was told ok before: it waits for a result
    assert (s["state"], s["step"], s["set"]) == ("refused", "lock", "2027.01.07" if args[0] == "install" else SET), s
    assert s["last"]["set"] == SET and s["previous"] == SET


def test_the_worker_holds_the_lock_not_the_starter(env):
    prepare(env)
    (env["tmp"] / "bad_version").write_text("1.1-1")
    env["env"]["FRIDAY_OTA_HEALTH_TIMEOUT"] = "4"
    assert helper(env, "install", SET).returncode == 0  # the starter is gone
    for _ in range(100):
        if (env["root"] / "var/lib/friday/system-ota.json").exists() and state(env).get("step") == "health":
            break
        time.sleep(0.05)
    with pytest.raises(OSError):
        hold_update_lock(env)


# ------------------------------------------------------------------------------------------- health copy
def _function(path, name):
    src = path.read_text()
    node = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(src, node)


@pytest.mark.parametrize("name", ["_status", "_program_ok", "_agent_port_ok"])
def test_both_helpers_use_the_same_health_functions(name):
    assert _function(HELPER, name) == _function(OTA_HELPER, name)


# ------------------------------------------------------------------------------------------- old helper, migration
def test_the_old_helper_fixture_is_the_released_one():
    r = subprocess.run(["git", "-C", str(ROOT), "show", "v0.5.1:agents/satellite/friday-ota-apply"],
                       capture_output=True) if shutil.which("git") else None
    if r is None or r.returncode != 0:
        pytest.skip("no git history here")
    assert r.stdout == OLD_OTA_HELPER.read_bytes()


NEW_FILES = {"usr/local/sbin/friday-system-apply": ("friday-system-apply", 0o755),
             "etc/systemd/system/friday-system-recover.service": ("friday-system-recover.service", 0o644),
             "usr/local/sbin/friday-error-light": ("friday-error-light", 0o755),
             "etc/systemd/system/friday-error-light.service": ("friday-error-light.service", 0o644)}


def _release(env, tag):
    rel = env["root"] / "opt/friday/releases" / tag
    (rel / "system").mkdir(parents=True)
    for _dest, (name, _mode) in NEW_FILES.items():
        shutil.copy(ROOT / "agents/satellite" / name, rel / "system" / name)
    (rel / "migrations").mkdir()
    shutil.copy(MIGRATION, rel / "migrations" / MIGRATION.name)
    shutil.copytree(ROOT / "agents/common/friday_agent_core", rel / "agent/friday_agent_core")
    (rel / "manifest.json").write_text(json.dumps({"tag": tag}))
    (rel / ".complete").touch()


def test_old_helper_with_the_new_release_installs_the_new_files(env):
    root = env["root"]
    shutil.rmtree(root / "opt/friday/current")
    (root / "opt/friday/releases/v0.5.1").mkdir(parents=True)
    os.symlink("releases/v0.5.1", root / "opt/friday/current")
    _release(env, "v0.9.0")
    r = helper(env, "activate", "v0.9.0", script=OLD_OTA_HELPER, extra={"FRIDAY_OTA_DETACHED": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    for dest, (name, mode) in NEW_FILES.items():
        assert (root / dest).read_bytes() == (ROOT / "agents/satellite" / name).read_bytes()
        assert (root / dest).stat().st_mode & 0o777 == mode
    sysd = [c["args"] for c in calls(env, "systemctl")]
    assert ["enable", "friday-system-recover.service"] in sysd
    for timer in ("apt-daily.timer", "apt-daily-upgrade.timer"):
        assert ["disable", "--now", timer] in sysd
    # the release goes back: the old helper's way, then a pending recover of the new helper still works
    assert helper(env, "rollback", script=OLD_OTA_HELPER, extra={"FRIDAY_OTA_DETACHED": "1"}).returncode == 0
    assert (root / "usr/local/sbin/friday-system-apply").exists()
    shutil.rmtree(root / "opt/friday/current/agent", ignore_errors=True)  # the old agent has no contract module
    (root / "var/lib/friday/system-ota.json").write_text(json.dumps(
        {"set": SET, "previous": None, "state": "installing", "step": "check", "before": {}}))
    r = helper(env, "recover", detached=True, script=root / "usr/local/sbin/friday-system-apply")
    assert r.returncode == 0 and state(env)["state"] == "refused", r.stdout + r.stderr


def test_a_release_after_one_that_went_back_brings_its_own_helper(env):
    """Migration 0011 is done and the helper of v0.5.1 does not know the new files: `prune` of the new release, which
    the agent calls after an installation, puts them."""
    root = env["root"]
    shutil.rmtree(root / "opt/friday/current")
    (root / "opt/friday/releases/v0.5.1").mkdir(parents=True)
    os.symlink("releases/v0.5.1", root / "opt/friday/current")
    old = {"extra": {"FRIDAY_OTA_DETACHED": "1"}, "script": OLD_OTA_HELPER}
    new_files = ("friday-system-apply", "friday-error-light")
    _release(env, "v0.9.0")
    for name in new_files:
        (root / "opt/friday/releases/v0.9.0/system" / name).write_text("# with a fault\n")
    assert helper(env, "activate", "v0.9.0", **old).returncode == 0
    assert helper(env, "rollback", **old).returncode == 0
    _release(env, "v0.9.1")
    shutil.copy(OTA_HELPER, root / "opt/friday/releases/v0.9.1/system/friday-ota-apply")
    assert helper(env, "activate", "v0.9.1", **old).returncode == 0
    sbin = root / "usr/local/sbin"
    assert (sbin / "friday-system-apply").read_text() == "# with a fault\n"  # the old helper left it
    lock = hold_update_lock(env)
    child = subprocess.Popen([sys.executable, str(sbin / "friday-ota-apply"), "prune"], env=env["env"])
    try:
        time.sleep(1)
        assert child.poll() is None  # never beside an installation
    finally:
        lock.close()
    assert child.wait(timeout=60) == 0
    for name in new_files:
        assert (sbin / name).read_bytes() == (ROOT / "agents/satellite" / name).read_bytes()
        assert (sbin / name).stat().st_mode & 0o777 == 0o755


@pytest.mark.parametrize("why", ["not_installed", "cannot_write"])
def test_a_prune_that_cannot_put_the_files_harms_nothing(env, why):
    root = env["root"]
    shutil.rmtree(root / "opt/friday/current")
    _release(env, "v0.9.1")
    (root / "opt/friday/releases/v0.1.0").mkdir()
    os.symlink("releases/v0.9.1", root / "opt/friday/current")
    (root / "var/lib/friday").mkdir(parents=True, exist_ok=True)
    result = {"tag": "v0.9.1", "previous": None, "state": "installed" if why == "cannot_write" else "rolled_back"}
    (root / "var/lib/friday/ota.json").write_text(json.dumps(result))
    if why == "cannot_write":
        (root / "usr/local/sbin/friday-system-apply.new").mkdir(parents=True)  # the copy cannot be written
    r = helper(env, "prune", script=OTA_HELPER)
    assert (r.returncode == 0) is (why == "not_installed"), r.stdout
    assert not (root / "usr/local/sbin/friday-system-apply").exists()
    assert json.loads((root / "var/lib/friday/ota.json").read_text()) == result
    assert os.readlink(root / "opt/friday/current") == "releases/v0.9.1"
    assert not (root / "opt/friday/releases/v0.1.0").exists()  # the old releases go all the same


def test_migration_runs_twice(env):
    rel = env["tmp"] / "rel"
    (rel / "system").mkdir(parents=True)
    for _dest, (name, _mode) in NEW_FILES.items():
        shutil.copy(ROOT / "agents/satellite" / name, rel / "system" / name)
    e = dict(env["env"], FRIDAY_RELEASE_DIR=str(rel), PATH=env["env"]["FRIDAY_OTA_FAKE_BIN"] + os.pathsep + os.environ["PATH"])
    for _ in range(2):
        r = subprocess.run(["bash", str(MIGRATION)], env=e, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    assert (env["root"] / "usr/local/sbin/friday-system-apply").exists()


def test_image_and_release_carry_the_new_files():
    release = json.loads((ROOT / "ota/release.json").read_text())["package"]["satellite"]
    chroot = (ROOT / "satellite/image/customize-chroot.sh").read_text()
    for name, _mode in NEW_FILES.values():
        assert f"agents/satellite/{name}" in release["paths"] and f"agents/satellite/{name}" in release["system"]
        assert name in chroot
    for timer in ("apt-daily.timer", "apt-daily-upgrade.timer"):
        assert timer in chroot
    assert "/usr/local/sbin/friday-system-apply" in (ROOT / "agents/satellite/sudoers.friday-satellite-agent").read_text()
    unit = (ROOT / "agents/satellite/friday-system-recover.service").read_text()
    assert "Type=oneshot" in unit and "Before=friday-satelite.service" in unit
