"""Satellite root helper friday-ota-apply and migration 0001 (plan 2026-11-10 Task 13), run as real processes in a
fake root (FRIDAY_OTA_ROOT) with fake systemctl/systemd-run/visudo/chown (FRIDAY_OTA_FAKE_BIN)."""
import errno
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "agents" / "satellite" / "friday-ota-apply"
MIGRATION = ROOT / "satellite" / "migrations" / "0001_versioned_layout.sh"


def _add(t, name, data: bytes, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size, info.mode = len(data), mode
    t.addfile(info, io.BytesIO(data))


def package(path: Path, tag: str, lock="L1", migrations=None, system=None, sha="s1"):
    with tarfile.open(path, "w:gz") as t:
        _add(t, "program/friday_satelite.py", b"# program\n")
        _add(t, "program/sons/onboarding/ready.wav", b"RIFF")
        _add(t, "agent/friday_satellite_agent/__main__.py", b"# agent\n")
        _add(t, "agent/friday_agent_core/__init__.py", b"")
        _add(t, "agent/friday_agent_core/ota/__init__.py", b"")
        _add(t, "agent/friday_agent_core/ota/migrations.py",
             (ROOT / "agents/common/friday_agent_core/ota/migrations.py").read_bytes())
        _add(t, "program/requirements.lock", b"")
        _add(t, "agent/requirements.lock", b"")
        _add(t, "manifest.json", json.dumps({"tag": tag, "sha": sha, "lock_sha256": lock}).encode())
        for name, body in (migrations or {}).items():
            _add(t, f"migrations/{name}", body.encode())
        for name, body in (system or {"friday-satelite.service": "[Service]\n"}).items():
            _add(t, f"system/{name}", body.encode())
    return path


class Health(http.server.BaseHTTPRequestHandler):
    status = {"estado": "parada", "palavras_carregadas": ["friday"]}

    def do_GET(self):
        body = (json.dumps(Health.status) if isinstance(Health.status, dict) else Health.status).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def env(tmp_path):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Health.status = {"estado": "parada", "palavras_carregadas": ["friday"]}
    fake = tmp_path / "fakebin"
    fake.mkdir()
    log = tmp_path / "calls.log"
    for name, body in {
        # like systemd: the activation unit is active for the process that runs inside it
        "systemctl": f'echo "systemctl $*" >> {log}; case "$*" in *friday-ota-activate*) '
                     '[ -n "$FRIDAY_OTA_DETACHED" ] && exit 0; exit 3 ;; esac; '
                     f'case "$*" in restart*) [ -f {tmp_path}/drop_snapshots ] && '
                     f'rm -rf {tmp_path}/root/var/lib/friday/ota/system-backup ;; esac; exit 0',
        "udevadm": f'echo "udevadm $*" >> {log}; exit 0',
        "chown": "exit 0",
        "visudo": f'echo "visudo $*" >> {log}; [ -f {tmp_path}/visudo_fails ] && exit 1; exit 0',
        # detaches like systemd-run: drops its own options, exports --setenv, runs the rest in the background
        "systemd-run": f'echo "systemd-run $*" >> {log}\n'
                       'while [ $# -gt 0 ]; do case "$1" in --setenv=*) export "${1#--setenv=}"; shift ;; '
                       '--unit) shift 2 ;; --*) shift ;; *) break ;; esac; done\n'
                       'nohup "$@" >/dev/null 2>&1 &\nexit 0',
    }.items():
        (fake / name).write_text("#!/bin/sh\n" + body + "\n")
        (fake / name).chmod(0o755)
    root = tmp_path / "root"
    (root / "var/lib/friday/ota/downloads").mkdir(parents=True)
    (root / "opt/friday/releases").mkdir(parents=True)
    e = {**os.environ, "FRIDAY_OTA_ROOT": str(root), "FRIDAY_OTA_FAKE_BIN": str(fake),
         "FRIDAY_OTA_STATUS_URL": f"http://127.0.0.1:{srv.server_port}/status",
         "FRIDAY_OTA_AGENT_PORT": str(srv.server_port), "FRIDAY_OTA_HEALTH_TIMEOUT": "3",
         "FRIDAY_OTA_AGENT_STABLE_S": "0"}
    yield {"root": root, "env": e, "log": log, "tmp": tmp_path, "dl": root / "var/lib/friday/ota/downloads"}
    srv.shutdown()


def helper(env, *args, detached=False):
    e = dict(env["env"], **({"FRIDAY_OTA_DETACHED": "1"} if detached else {}))
    return subprocess.run([sys.executable, str(HELPER), *args], env=e, capture_output=True, text=True, timeout=120)


def state(env):
    return json.loads((env["root"] / "var/lib/friday/ota.json").read_text())


def current(env):
    return os.readlink(env["root"] / "opt/friday/current")


def staged(env, tag, **kw):
    pkg = package(env["dl"] / f"{tag}.tar.gz", tag, **kw)
    r = helper(env, "stage", str(pkg), tag)
    assert r.returncode == 0, r.stdout + r.stderr
    return env["root"] / "opt/friday/releases" / tag


def installed_current(env, tag="v0.1.0", lock="L1"):
    """A satellite already on the versioned layout, running `tag`."""
    rel = env["root"] / "opt/friday/releases" / tag
    (rel / "program").mkdir(parents=True)
    (rel / "manifest.json").write_text(json.dumps({"tag": tag, "lock_sha256": lock}))
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(rel / "venv")], check=True)
    sp = next((rel / "venv/lib").glob("python3*/site-packages"))
    (sp / "marker_pkg.py").write_text("X = 1\n")
    (rel / ".complete").touch()
    os.symlink(f"releases/{tag}", env["root"] / "opt/friday/current")
    return rel


def test_rejects_bad_tag_and_paths(env):
    pkg = package(env["dl"] / "p.tar.gz", "v0.2.0")
    assert helper(env, "stage", str(pkg), "v1").returncode == 2
    assert helper(env, "stage", str(pkg), "../../etc").returncode == 2
    outside = package(env["tmp"] / "p.tar.gz", "v0.2.0")
    assert helper(env, "stage", str(outside), "v0.2.0").returncode == 2
    assert helper(env, "activate", "v0.2.0;rm").returncode == 2
    assert helper(env, "activate", "v9.9.9").returncode == 2  # never staged
    assert not list((env["root"] / "opt/friday/releases").iterdir())


def test_stage_failure_leaves_current_untouched(env):
    installed_current(env)
    wrong = package(env["dl"] / "w.tar.gz", "v0.3.0")  # manifest says another tag
    assert helper(env, "stage", str(wrong), "v0.2.0").returncode == 2
    new_lock = package(env["dl"] / "n.tar.gz", "v0.2.0", lock="L2")  # requirements changed, no wheels
    r = helper(env, "stage", str(new_lock), "v0.2.0")
    assert r.returncode == 2 and "wheels" in r.stdout
    assert sorted(p.name for p in (env["root"] / "opt/friday/releases").iterdir()) == ["v0.1.0"]
    assert current(env) == "releases/v0.1.0"


def test_stage_same_lock_hardlinks_the_running_venv(env):
    old = installed_current(env)
    rel = staged(env, "v0.2.0")
    a = next((old / "venv/lib").glob("python3*/site-packages")) / "marker_pkg.py"
    b = next((rel / "venv/lib").glob("python3*/site-packages")) / "marker_pkg.py"
    assert b.exists() and a.stat().st_ino == b.stat().st_ino
    assert (rel / ".complete").exists() and current(env) == "releases/v0.1.0"


def test_audio_board_file_installed_under_friday_audio(env):
    installed_current(env)
    staged(env, "v0.2.0", system={"friday-satelite.service": "x", "jabra.conf": "pcm.!default {}"})
    r = helper(env, "activate", "v0.2.0")
    assert r.returncode == 0
    d = env["root"] / "etc/friday-audio"
    for _ in range(100):
        if (d / "jabra.conf").exists():
            break
        time.sleep(0.1)
    assert (d / "jabra.conf").read_text() == "pcm.!default {}"
    assert oct((d / "jabra.conf").stat().st_mode & 0o777) == "0o644"
    assert oct(d.stat().st_mode & 0o777) == "0o755"
    assert not (env["root"] / "etc/friday-satelite/asound/jabra.conf").exists()


def test_activate_survives_caller_exit(env):
    installed_current(env)
    staged(env, "v0.2.0")
    t0 = time.time()
    r = helper(env, "activate", "v0.2.0")  # the caller (the agent) is restarted: the helper must not need it
    assert r.returncode == 0 and time.time() - t0 < 10
    assert "systemd-run --unit friday-ota-activate --collect --no-block" in env["log"].read_text()
    for _ in range(100):
        p = env["root"] / "var/lib/friday/ota.json"
        if p.exists() and state(env)["state"] != "activating":
            break
        time.sleep(0.1)
    assert state(env)["state"] == "installed" and state(env)["previous"] == "v0.1.0"
    assert current(env) == "releases/v0.2.0"
    assert (env["root"] / "etc/systemd/system/friday-satelite.service").exists()
    assert (env["root"] / "home/jose/satelite/sons/onboarding/ready.wav").exists()
    assert "systemctl restart friday-satelite friday-satellite-agent" in env["log"].read_text()


def test_unhealthy_rolls_back_and_records_stage(env):
    installed_current(env)
    staged(env, "v0.2.0")
    Health.status = {"estado": "parada", "palavras_carregadas": []}
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 2
    s = state(env)
    assert (s["state"], s["stage"], s["error"]) == ("rolled_back", "health", "no wake word loaded")
    assert current(env) == "releases/v0.1.0"


def test_migrations_run_once_before_switch(env):
    installed_current(env)
    seen = env["tmp"] / "seen"
    mig = {"0001_probe.sh": f'readlink "$FRIDAY_OTA_ROOT/opt/friday/current" >> {seen}; echo "$FRIDAY_TAG" >> {seen}'}
    staged(env, "v0.2.0", migrations=mig)
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    staged(env, "v0.3.0", migrations=mig)
    assert helper(env, "activate", "v0.3.0", detached=True).returncode == 0
    assert seen.read_text().split() == ["releases/v0.1.0", "v0.2.0"]  # ran once, before the switch
    assert "0001_probe.sh" in json.loads((env["root"] / "var/lib/friday/migrations.json").read_text())


def test_failed_migration_switches_nothing(env):
    installed_current(env)
    staged(env, "v0.2.0", migrations={"0001_bad.sh": "exit 3"})
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 2
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "migrations")
    assert current(env) == "releases/v0.1.0"


def test_sudoers_checked_before_install(env):
    installed_current(env)
    staged(env, "v0.2.0", system={"sudoers.friday-satellite-agent": "garbage", "friday-satelite.service": "x"})
    (env["tmp"] / "visudo_fails").touch()
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 2
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "system")
    assert not (env["root"] / "etc/sudoers.d/friday-satellite-agent").exists()
    assert not (env["root"] / "etc/systemd/system/friday-satelite.service").exists()
    assert current(env) == "releases/v0.1.0"


def test_prune_keeps_current_and_previous(env):
    rels = env["root"] / "opt/friday/releases"
    for t in ("v0.0.0-legacy", "v0.1.0", "v0.2.0", "v0.3.0", "v0.4.0"):
        (rels / t).mkdir()
    (rels / ".v0.5.0.new").mkdir()
    os.symlink("releases/v0.1.0", env["root"] / "opt/friday/current")
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps({"previous": "v0.0.0-legacy"}))
    assert helper(env, "prune").returncode == 0
    assert sorted(p.name for p in rels.iterdir()) == [".v0.5.0.new", "v0.0.0-legacy", "v0.1.0"]


def test_migration_0001_records_the_legacy_release_once(env):
    root = env["root"]
    prog, agent = root / "home/jose/satelite", root / "opt/friday-satellite-agent"
    (prog / "sons").mkdir(parents=True)
    (prog / "friday_satelite.py").write_text("# old\n")
    (prog / "FRIDAY_VERSION.pending").write_text("v0.2.1 abc\n")
    (agent / "friday_satellite_agent").mkdir(parents=True)
    (agent / "friday_agent_core").mkdir()
    e = dict(env["env"])
    assert subprocess.run(["bash", str(MIGRATION)], env=e).returncode == 0
    leg = root / "opt/friday/releases/v0.0.0-legacy"
    assert current(env) == "releases/v0.0.0-legacy"
    assert (leg / "program/friday_satelite.py").exists() and (leg / "program/FRIDAY_VERSION").read_text() == "v0.2.1 abc\n"
    assert os.readlink(leg / "venv") == "/home/jose/oww" and (leg / "agent/friday_agent_core").is_dir()
    assert (prog / "sons").is_dir() and (prog / "friday_satelite.py").exists()  # data and old code stay put
    (leg / "program/friday_satelite.py").write_text("# touched\n")
    assert subprocess.run(["bash", str(MIGRATION)], env=e).returncode == 0  # idempotent
    assert (leg / "program/friday_satelite.py").read_text() == "# touched\n"


# ---- review round 1 (C1, I2, I3, M1–M4)
def _wheels(env, tag):
    """A wheels tarball whose only content pip will never need (the fake pip below ignores it)."""
    w = env["dl"] / f"{tag}-wheels.tar.gz"
    with tarfile.open(w, "w:gz") as t:
        _add(t, "README", b"x")
    return w


def test_legacy_stage_carries_the_openwakeword_models_from_oww(env):
    oww_sp = env["root"] / "home/jose/oww/lib/python3.11/site-packages"
    (oww_sp / "openwakeword/resources/models").mkdir(parents=True)
    (oww_sp / "openwakeword/resources/models/melspectrogram.onnx").write_bytes(b"M")
    pkg = package(env["dl"] / "v0.3.0.tar.gz", "v0.3.0", lock="NEW")
    # pip is the one from the fresh venv: make it a no-op that creates the openwakeword package folder
    e = dict(env["env"], FRIDAY_OTA_FAKE_PIP="1")
    r = subprocess.run([sys.executable, str(HELPER), "stage", str(pkg), "v0.3.0", "--wheels", str(_wheels(env, "v0.3.0"))],
                       env=e, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    sp = next((env["root"] / "opt/friday/releases/v0.3.0/venv/lib").glob("python3*/site-packages"))
    assert (sp / "openwakeword/resources/models/melspectrogram.onnx").read_bytes() == b"M"


def test_a_crash_in_the_health_check_still_rolls_back(env):
    installed_current(env)
    staged(env, "v0.2.0")
    Health.status = "not a dict"  # the program answers garbage: _program_ok must not raise out
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 2
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"


def test_recover_rolls_back_an_activation_cut_by_a_reboot(env):
    installed_current(env)
    staged(env, "v0.2.0")
    os.remove(env["root"] / "opt/friday/current")
    os.symlink("releases/v0.2.0", env["root"] / "opt/friday/current")  # switched, then the power went
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps(
        {"tag": "v0.2.0", "previous": "v0.1.0", "state": "activating", "at": 1}))
    assert helper(env, "recover", detached=True).returncode == 0
    s = state(env)
    assert (s["state"], s["stage"]) == ("rolled_back", "interrupted") and current(env) == "releases/v0.1.0"
    assert helper(env, "recover", detached=True).returncode == 0 and state(env)["state"] == "rolled_back"


def test_recover_from_the_agent_start_does_the_work_in_its_own_unit(env):
    installed_current(env)
    staged(env, "v0.2.0")
    os.remove(env["root"] / "opt/friday/current")
    os.symlink("releases/v0.2.0", env["root"] / "opt/friday/current")
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps(
        {"tag": "v0.2.0", "previous": "v0.1.0", "state": "activating", "at": 1}))
    assert helper(env, "recover").returncode == 0  # not detached: as the agent calls it
    for _ in range(100):
        if state(env)["state"] != "activating":
            break
        time.sleep(0.1)
    assert (state(env)["state"], state(env)["stage"]) == ("rolled_back", "interrupted")
    assert current(env) == "releases/v0.1.0"


def test_rollback_writes_the_state_before_restarting(env):
    installed_current(env)
    staged(env, "v0.2.0")
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    log_before = env["log"].read_text()
    assert helper(env, "rollback", detached=True).returncode == 0
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"
    assert "systemctl restart" in env["log"].read_text()[len(log_before):]


def test_activating_the_current_release_keeps_previous(env):
    installed_current(env)
    staged(env, "v0.2.0")
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    assert state(env)["previous"] == "v0.1.0"


def test_prune_keeps_only_current_and_previous_and_never_a_stage_in_progress(env):
    rels = env["root"] / "opt/friday/releases"
    for t in ("v0.1.0", "v0.2.0", "v0.3.0", "v0.4.0"):
        (rels / t).mkdir()
    (rels / ".v0.5.0.new").mkdir()
    os.symlink("releases/v0.2.0", env["root"] / "opt/friday/current")
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps({"previous": "v0.1.0"}))
    assert helper(env, "prune").returncode == 0
    assert sorted(p.name for p in rels.iterdir()) == [".v0.5.0.new", "v0.1.0", "v0.2.0"]


def test_a_different_package_under_a_staged_tag_is_staged_again(env):
    installed_current(env)
    staged(env, "v0.2.0")
    (env["root"] / "opt/friday/releases/v0.2.0/program/marker").write_text("old")
    pkg = package(env["dl"] / "v0.2.0b.tar.gz", "v0.2.0", sha="other")
    assert helper(env, "stage", str(pkg), "v0.2.0").returncode == 0
    assert not (env["root"] / "opt/friday/releases/v0.2.0/program/marker").exists()


def test_rollback_without_a_way_back_is_refused_to_the_caller(env):
    installed_current(env)
    r = helper(env, "rollback")
    assert r.returncode == 2 and "no previous release" in r.stdout
    assert "systemd-run" not in (env["log"].read_text() if env["log"].exists() else "")


def test_activating_the_current_release_never_touches_previous(env):
    installed_current(env)
    staged(env, "v0.2.0")
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    s = json.loads((env["root"] / "var/lib/friday/ota.json").read_text())
    s["state"] = "rolled_back"  # whatever happened after: the running release is not activated again
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps(s))
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0
    assert state(env)["previous"] == "v0.1.0"


def test_prune_drops_a_stage_left_by_a_crash_hours_ago(env):
    # Task 13 minor: a `.<tag>.new` of a stage cut by a power cut was never removed unless that tag was staged again
    rels = env["root"] / "opt/friday/releases"
    (rels / "v0.2.0").mkdir()
    (rels / ".v0.5.0.new").mkdir()
    (rels / ".v0.6.0.new").mkdir()
    old = time.time() - 7 * 3600
    os.utime(rels / ".v0.5.0.new", (old, old))
    os.symlink("releases/v0.2.0", env["root"] / "opt/friday/current")
    assert helper(env, "prune").returncode == 0
    assert sorted(p.name for p in rels.iterdir()) == [".v0.6.0.new", "v0.2.0"]


# ---- 2026-11-18 package contract, Task 4: a rollback is whole
SNAP = "var/lib/friday/ota/system-backup"


def _activate_unhealthy(env, tag="v0.2.0"):
    Health.status = {}
    r = helper(env, "activate", tag, detached=True)
    assert r.returncode == 2, r.stdout + r.stderr
    return r


def test_rollback_restores_overwritten_and_removes_created(env):
    root = env["root"]
    installed_current(env)
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/friday-satelite.service").write_text("old")
    (root / "usr/local/sbin").mkdir(parents=True)
    (root / "usr/local/sbin/friday-agent-apply").write_text("old-apply")
    staged(env, "v0.2.0", system={"friday-satelite.service": "new", "friday-agent-apply": "new-apply",
                                  "friday-audio-select": "#!/bin/sh\n"})
    _activate_unhealthy(env)
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"
    assert (root / "etc/systemd/system/friday-satelite.service").read_text() == "old"
    assert (root / "usr/local/sbin/friday-agent-apply").read_text() == "old-apply"
    assert not (root / "usr/local/sbin/friday-audio-select").exists()
    calls = env["log"].read_text().splitlines()
    restarts = [i for i, c in enumerate(calls) if c.startswith("systemctl restart")]
    assert len(restarts) == 2  # the activation, then the way back
    between = calls[restarts[0] + 1:restarts[1]]
    # the restore reloads units before the switch, then the restart reloads again: without _restore only one
    assert between.count("systemctl daemon-reload") == 2, between


def test_rollback_removes_files_created_by_a_migration(env):
    root = env["root"]
    installed_current(env)
    mig = {"0001_audio.sh": 'mkdir -p "$FRIDAY_OTA_ROOT/usr/local/sbin" && '
                            'echo x > "$FRIDAY_OTA_ROOT/usr/local/sbin/friday-audio-select"'}
    staged(env, "v0.2.0", migrations=mig)
    _activate_unhealthy(env)
    assert state(env)["state"] == "rolled_back"
    assert not (root / "usr/local/sbin/friday-audio-select").exists()


def test_rollback_without_snapshot_behaves_as_before(env):
    installed_current(env)
    staged(env, "v0.2.0", system={"friday-satelite.service": "new"})
    (env["tmp"] / "drop_snapshots").touch()  # as if an older apply had done the activation
    r = _activate_unhealthy(env)
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"
    assert "Traceback" not in r.stderr
    assert (env["root"] / "etc/systemd/system/friday-satelite.service").read_text() == "new"  # unchanged behavior


def test_interrupted_before_switch_restores_snapshot(env):
    root = env["root"]
    installed_current(env)
    staged(env, "v0.2.0")
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/friday-satelite.service").write_text("new")
    (root / "usr/local/sbin").mkdir(parents=True)
    (root / "usr/local/sbin/friday-audio-select").write_text("new")
    snap = root / SNAP / "v0.2.0"
    (snap / "files/etc/systemd/system").mkdir(parents=True)
    (snap / "files/etc/systemd/system/friday-satelite.service").write_text("old")
    (snap / "snapshot.json").write_text(json.dumps({"saved": ["etc/systemd/system/friday-satelite.service"],
                                                    "created": ["usr/local/sbin/friday-audio-select"]}))
    (root / "var/lib/friday/ota.json").write_text(json.dumps(
        {"tag": "v0.2.0", "previous": "v0.1.0", "state": "activating", "at": 1}))
    assert helper(env, "recover", detached=True).returncode == 0
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "interrupted")
    assert current(env) == "releases/v0.1.0"
    assert (root / "etc/systemd/system/friday-satelite.service").read_text() == "old"
    assert not (root / "usr/local/sbin/friday-audio-select").exists()


def test_prune_keeps_only_current_snapshot(env):
    root = env["root"]
    installed_current(env)
    staged(env, "v0.2.0")
    old = root / SNAP / "v0.1.0"
    old.mkdir(parents=True)
    (old / "snapshot.json").write_text("{}")
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0  # success prunes
    assert sorted(p.name for p in (root / SNAP).iterdir()) == ["v0.2.0"]
    (root / SNAP / "v0.0.9").mkdir()
    assert helper(env, "prune").returncode == 0
    assert sorted(p.name for p in (root / SNAP).iterdir()) == ["v0.2.0"]


# ---- desk check 2026-12: a rollback cut by a power loss is finished, not forgotten
class PowerCut(BaseException):
    pass


def _module(env, monkeypatch):
    """The helper as a module, to cut it at a chosen point."""
    monkeypatch.setenv("PATH", os.environ["PATH"])  # the helper prepends the fake bin folder
    for k, v in env["env"].items():
        if k.startswith("FRIDAY_OTA_"):
            monkeypatch.setenv(k, v)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    loader = importlib.machinery.SourceFileLoader("friday_ota_apply_under_test", str(HELPER))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def _cut(*_a, **_k):
    raise PowerCut


def _activated_with_old_system_files(env):
    root = env["root"]
    installed_current(env)
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/friday-satelite.service").write_text("old")
    (root / "usr/local/sbin").mkdir(parents=True)
    (root / "usr/local/sbin/friday-ota-apply").write_text("old-helper")
    staged(env, "v0.2.0", system={"friday-satelite.service": "new", "friday-ota-apply": "new-helper"})
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 0


def _finished(env):
    root = env["root"]
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"
    assert (root / "etc/systemd/system/friday-satelite.service").read_text() == "old"
    assert (root / "usr/local/sbin/friday-ota-apply").read_text() == "old-helper"


def test_a_rollback_cut_before_the_switch_is_finished_by_recover(env, monkeypatch):
    _activated_with_old_system_files(env)
    cut = _module(env, monkeypatch)
    monkeypatch.setattr(cut, "_switch", _cut)
    with pytest.raises(PowerCut):
        cut._back("v0.2.0", "v0.1.0", "health", "no wake word loaded")
    assert state(env)["state"] == "activating"
    assert (env["root"] / "usr/local/sbin/friday-ota-apply").read_text() == "new-helper"
    assert helper(env, "recover", detached=True).returncode == 0
    _finished(env)
    assert state(env)["error"] == "no wake word loaded"


def test_a_rollback_cut_after_the_switch_still_reports_rolled_back(env, monkeypatch):
    _activated_with_old_system_files(env)
    cut = _module(env, monkeypatch)
    write = cut.write_state

    def power_goes(**fields):
        if fields["state"] == "rolled_back":
            raise PowerCut
        write(**fields)

    monkeypatch.setattr(cut, "write_state", power_goes)
    with pytest.raises(PowerCut):
        cut._back("v0.2.0", "v0.1.0", "health", "x")
    assert state(env)["state"] == "activating" and current(env) == "releases/v0.1.0"
    # the old helper is not back yet: the one on the card must be able to finish
    assert (env["root"] / "usr/local/sbin/friday-ota-apply").read_text() == "new-helper"
    assert helper(env, "recover", detached=True).returncode == 0
    _finished(env)


def test_a_full_card_during_the_system_install_restores_the_files(env, monkeypatch):
    root = env["root"]
    installed_current(env)
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/friday-satelite.service").write_text("old")
    staged(env, "v0.2.0", system={"friday-satelite.service": "new", "zeta.service": "new"})
    module = _module(env, monkeypatch)
    real, installed = module.shutil.copyfile, []

    def card_fills_up(src, dest, **kw):
        if str(dest).endswith(".service.new"):  # not the snapshot, which uses copyfile too
            installed.append(dest)
            if len(installed) == 2:
                Path(dest).write_text("")
                raise OSError(errno.ENOSPC, "no space")
        return real(src, dest, **kw)

    monkeypatch.setattr(module.shutil, "copyfile", card_fills_up)
    assert module.activate("v0.2.0", detached=True) == 2
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "activate")
    assert (root / "etc/systemd/system/friday-satelite.service").read_text() == "old"
    assert not (root / "etc/systemd/system/zeta.service").exists()
    assert not (root / "etc/systemd/system/zeta.service.new").exists()
    assert current(env) == "releases/v0.1.0"


def test_a_failed_migration_takes_back_what_an_earlier_one_wrote(env):
    root = env["root"]
    installed_current(env)
    mig = {"0001_audio.sh": 'mkdir -p "$FRIDAY_OTA_ROOT/usr/local/sbin" && '
                            'echo x > "$FRIDAY_OTA_ROOT/usr/local/sbin/friday-audio-select"',
           "0002_bad.sh": "exit 3"}
    staged(env, "v0.2.0", migrations=mig)
    assert helper(env, "activate", "v0.2.0", detached=True).returncode == 2
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "migrations")
    assert not (root / "usr/local/sbin/friday-audio-select").exists()


def test_a_failure_after_the_switch_goes_back(env, monkeypatch):
    root = env["root"]
    installed_current(env)
    staged(env, "v0.2.0")
    module = _module(env, monkeypatch)
    calls = []
    real = module._restart

    def first_fails():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("no systemctl")
        real()

    monkeypatch.setattr(module, "_restart", first_fails)
    assert module.activate("v0.2.0", detached=True) == 2
    assert state(env)["state"] == "rolled_back" and current(env) == "releases/v0.1.0"
    assert not (root / "etc/systemd/system/friday-satelite.service").exists()


def _snapshot_cut_at_the_helper(env, monkeypatch, error):
    """An update whose safety copy of the helper stops half way."""
    root = env["root"]
    installed_current(env)
    (root / "usr/local/sbin").mkdir(parents=True)
    (root / "usr/local/sbin/friday-ota-apply").write_text("old-helper")
    staged(env, "v0.2.0", system={"friday-ota-apply": "new-helper"})
    module = _module(env, monkeypatch)
    real = module.shutil.copyfile

    def cut(src, dest, **kw):
        if "system-backup" in str(dest):
            Path(dest).write_text("old-")
            raise error
        return real(src, dest, **kw)

    monkeypatch.setattr(module.shutil, "copyfile", cut)
    return module


def test_a_full_card_during_the_snapshot_keeps_the_helper(env, monkeypatch):
    module = _snapshot_cut_at_the_helper(env, monkeypatch, OSError(errno.ENOSPC, "no space"))
    assert module.activate("v0.2.0", detached=True) == 2
    assert state(env)["state"] == "failed" and state(env)["previous"] == "v0.1.0"
    assert (env["root"] / "usr/local/sbin/friday-ota-apply").read_text() == "old-helper"


def test_a_power_cut_during_the_snapshot_keeps_the_helper(env, monkeypatch):
    module = _snapshot_cut_at_the_helper(env, monkeypatch, PowerCut())
    with pytest.raises(PowerCut):
        module.activate("v0.2.0", detached=True)
    assert helper(env, "recover", detached=True).returncode == 0
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "interrupted")
    assert (env["root"] / "usr/local/sbin/friday-ota-apply").read_text() == "old-helper"


def _full_card(module, monkeypatch, *states):
    """`write_state` fails for these states (none given: for all)."""
    write = module.write_state

    def full(**fields):
        if not states or fields["state"] in states:
            raise OSError(errno.ENOSPC, "no space")
        write(**fields)

    monkeypatch.setattr(module, "write_state", full)


def _restarts(env):
    return env["log"].read_text().count("systemctl restart") if env["log"].exists() else 0


@pytest.mark.parametrize("states", [(), ("rolled_back", "failed")])
def test_a_full_card_does_not_stop_the_way_back(env, monkeypatch, states):
    _activated_with_old_system_files(env)
    module, before = _module(env, monkeypatch), _restarts(env)
    _full_card(module, monkeypatch, *states)
    assert module._back("v0.2.0", "v0.1.0", "health", "x") == 2
    assert current(env) == "releases/v0.1.0" and _restarts(env) > before
    assert (env["root"] / "etc/systemd/system/friday-satelite.service").read_text() == "old"
    # the state still asks for `recover`, so the helper that knows how to do it stays
    assert (env["root"] / "usr/local/sbin/friday-ota-apply").read_text() == "new-helper"


def test_recover_with_the_card_still_full_does_not_restart_without_end(env, monkeypatch):
    _activated_with_old_system_files(env)
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps(
        {"tag": "v0.2.0", "previous": "v0.1.0", "state": "activating", "stage": "rollback", "at": 1}))
    module = _module(env, monkeypatch)
    _full_card(module, monkeypatch)
    module.recover(detached=True)  # switches back and restarts
    before = _restarts(env)
    module.recover(detached=True)  # what the restarted agent asks for
    assert _restarts(env) == before


def test_a_failed_activation_restores_before_it_writes_the_state(env, monkeypatch):
    root = env["root"]
    installed_current(env)
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/friday-satelite.service").write_text("old")
    staged(env, "v0.2.0", system={"friday-satelite.service": "new"})
    module = _module(env, monkeypatch)
    monkeypatch.setattr(module, "_switch", lambda _t: (_ for _ in ()).throw(OSError(errno.ENOSPC, "no space")))
    write = module.write_state
    monkeypatch.setattr(module, "write_state", lambda **f: _cut() if f["state"] == "failed" else write(**f))
    with pytest.raises(PowerCut):
        module.activate("v0.2.0", detached=True)
    assert (root / "etc/systemd/system/friday-satelite.service").read_text() == "old"


def test_recover_before_the_switch_restarts_with_the_old_units(env, monkeypatch):
    installed_current(env)
    staged(env, "v0.2.0")
    module = _module(env, monkeypatch)
    monkeypatch.setattr(module, "_switch", _cut)
    with pytest.raises(PowerCut):
        module.activate("v0.2.0", detached=True)
    before = _restarts(env)
    assert helper(env, "recover", detached=True).returncode == 0
    assert (state(env)["state"], state(env)["stage"]) == ("failed", "interrupted")
    assert _restarts(env) > before


def test_recover_before_the_switch_with_a_full_card_does_not_restart(env, monkeypatch):
    installed_current(env)
    staged(env, "v0.2.0")
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps(
        {"tag": "v0.2.0", "previous": "v0.1.0", "state": "activating", "stage": "system", "at": 1}))
    module = _module(env, monkeypatch)
    _full_card(module, monkeypatch)
    module.recover(detached=True)
    module.recover(detached=True)
    assert _restarts(env) == 0


def test_a_way_back_finished_later_restarts_with_the_files_it_brought_back(env, monkeypatch):
    _activated_with_old_system_files(env)
    module = _module(env, monkeypatch)
    copy = module._copy_back
    with monkeypatch.context() as full:
        full.setattr(module, "_copy_back", lambda *_a: (_ for _ in ()).throw(OSError(errno.ENOSPC, "no space")))
        _full_card(module, full, "rolled_back", "failed")
        module._back("v0.2.0", "v0.1.0", "health", "x")
    assert module._copy_back is copy
    before = _restarts(env)
    module.recover(detached=True)
    _finished(env)
    assert _restarts(env) == before + 1


def test_a_healthy_release_survives_a_state_refused_once(env, monkeypatch):
    installed_current(env)
    staged(env, "v0.2.0")
    module = _module(env, monkeypatch)
    write, refused = module.write_state, []

    def once(**fields):
        if fields["state"] == "installed" and not refused:
            refused.append(1)
            raise OSError(errno.ENOSPC, "no space")
        write(**fields)

    monkeypatch.setattr(module, "write_state", once)
    assert module.activate("v0.2.0", detached=True) == 0
    assert state(env)["state"] == "installed" and current(env) == "releases/v0.2.0"
