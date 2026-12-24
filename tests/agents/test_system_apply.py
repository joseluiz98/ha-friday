"""Satellite root helper friday-system-apply and migration 0011 (spec 2026-12-23 §8.1; plan Task 8), run as real
processes in a fake root with fake apt-get, dpkg, dpkg-query, dpkg-deb, dpkg-repack, systemctl, vcgencmd and reboot.

The fake dpkg keeps the package database in one JSON file and a ".deb" is a small JSON file, so a test can say what
is installed after each step. Every name and version is invented."""
import ast
import fcntl
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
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
import json, os, signal, sys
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

with open(T + "/calls.log", "a") as f:
    f.write(json.dumps({"cmd": name, "args": args,
                        "env": {k: os.environ.get(k) for k in ("KERNEL", "INITRAMFS", "DEBIAN_FRONTEND")}}) + "\n")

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
    if flag("repack_fails_" + pkg):
        print("warning: problems found processing " + pkg, file=sys.stderr)
        sys.exit(0)  # the real tool says success too
    p = load()[pkg]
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
    if flag("apt_back_fails") and back:
        sys.exit(100)
    for i, f in enumerate(files):
        d = deb(f)
        conf = db.get(d["Package"], {}).get("conffiles", {})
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
        for a in args[args.index("--remove") + 1:]:
            db.pop(a, None)
        save(db)
elif name == "systemctl":
    if "is-active" in args and "friday-system-apply" in args:
        sys.exit(3)
    if "reboot" in args:
        sys.exit(1 if flag("reboot_fails") else 0)
elif name == "vcgencmd":
    print("throttled=0x1" if flag("low_voltage") else "throttled=0x50000")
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
    subprocess.Popen(args, env=env, stdout=open(T + "/detached.log", "a"), stderr=subprocess.STDOUT,
                     start_new_session=True)
'''


class Health(http.server.BaseHTTPRequestHandler):
    tmp = None  # set by the fixture: the answer may depend on what the fake database holds

    def do_GET(self):
        db = json.loads((Health.tmp / "db.json").read_text())
        body = {"estado": "parada", "palavras_carregadas": ["friday"], "captura_taxa": 1.0, "captura_idade_s": 3.0}
        bad = Health.tmp / "bad_version"
        if bad.exists() and db.get("alpha-lib", {}).get("version") == bad.read_text():
            body["palavras_carregadas"] = []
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
    for name in ("apt-get", "dpkg", "dpkg-query", "dpkg-deb", "dpkg-repack", "systemctl", "systemd-run", "vcgencmd"):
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
                                                           "remove": ["new-tool"]}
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
            "-o", "Dpkg::Options::=--force-confold", "install"]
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
    (env["tmp"] / "status.json").write_text(json.dumps(status))
    install(env)
    assert state(env)["state"] == "failed"  # the way back does not heal it either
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
    r = install(env)
    assert r.returncode == 2
    assert (state(env)["state"], state(env)["step"]) == ("failed", "return")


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
    assert [c["args"][:2] for c in changes(env)] == [["--configure", "-a"]]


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
    assert r.returncode == 2 and state(env)["state"] == "failed" and state(env)["step"] == "check"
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


def test_repack_failure_changes_nothing(env):
    (env["tmp"] / "repack_fails_old-thing").touch()
    r = install(env)
    assert r.returncode == 2
    assert (state(env)["state"], state(env)["step"]) == ("failed", "back")
    assert "old-thing" in state(env)["error"] and not changes(env) and db(env) == BEFORE


def test_no_repack_tool_refuses_a_set(env):
    prepare(env)
    (env["tmp"] / "fakebin" / "dpkg-repack").unlink()
    if shutil.which("dpkg-repack"):
        pytest.skip("the test host has dpkg-repack")
    refused(env, "dpkg-repack")


def test_bootstrap_goes_back_by_removing(env):
    (env["tmp"] / "fakebin" / "dpkg-repack").unlink()
    (env["tmp"] / "status.json").write_text(json.dumps({"palavras_carregadas": []}))
    install(env, install=(("new-tool", "2.0"),), remove=(), kind="bootstrap")
    assert db(env) == BEFORE and state(env)["state"] == "failed"  # unhealthy either way, but the tool is gone
    assert any("new-tool-" in c["args"] for c in calls(env, "apt-get"))


def test_bootstrap_never_changes_an_installed_package(env):
    prepare(env, install=(("alpha-lib", "1.1-1"),), remove=(), kind="bootstrap")
    refused(env, "bootstrap")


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
    (env["tmp"] / how).write_text("1.2-1")
    helper(env, "install", "2027.01.07", detached=True)
    assert state(env)["state"] in ("failed", "went_back") and db(env) == AFTER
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


def test_conffiles_changed_by_the_owner_stay(env):
    """dpkg-repack packs the changed file as it is, so after a way back dpkg takes it for the package's own file and
    the next upgrade would replace it."""
    conf = env["root"] / "etc/alpha.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("ours")
    d = dict(env["db"])
    d["alpha-lib"] = dict(d["alpha-lib"], conffiles={"/etc/alpha.conf": hashlib.md5(b"theirs").hexdigest()})
    (env["tmp"] / "db.json").write_text(json.dumps(d))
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


def test_the_worker_holds_the_lock_not_the_starter(env):
    prepare(env)
    (env["tmp"] / "status.json").write_text(json.dumps({"palavras_carregadas": []}))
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
             "etc/systemd/system/friday-system-recover.service": ("friday-system-recover.service", 0o644)}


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
    assert r.returncode == 0 and state(env)["state"] == "went_back", r.stdout + r.stderr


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
    for name in ("friday-system-apply", "friday-system-recover.service"):
        assert f"agents/satellite/{name}" in release["paths"] and f"agents/satellite/{name}" in release["system"]
        assert name in chroot
    for timer in ("apt-daily.timer", "apt-daily-upgrade.timer"):
        assert timer in chroot
    assert "/usr/local/sbin/friday-system-apply" in (ROOT / "agents/satellite/sudoers.friday-satellite-agent").read_text()
    unit = (ROOT / "agents/satellite/friday-system-recover.service").read_text()
    assert "Type=oneshot" in unit and "Before=friday-satelite.service" in unit
