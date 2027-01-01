"""Server-side OTA install and rollback (plan 2026-11-10 Task 10)."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agents" / "server"))
sys.path.insert(0, str(ROOT / "agents" / "common"))
from friday_agent_core.ota.constants import CONTAINER_HEALTH_TIMEOUT_S, HEALTH_TIMEOUT_S  # noqa: E402
from friday_agent_core.ota import manifest as mf  # noqa: E402
from friday_agent_core.ota import channels as ch  # noqa: E402
from friday_server_agent.ota import github as gh, orchestrator as orc, repo as vm  # noqa: E402
from friday_server_agent.ota import server_install as si  # noqa: E402
from friday_server_agent.ota import store as st  # noqa: E402
from friday_server_agent.ota import proxmox as prx  # noqa: E402

OLD = "a" * 40
NEW = "b" * 40
MANIFEST = mf.parse(json.loads((ROOT / "ota" / "release.json").read_text()))
VERSIONED = ("server-agent", "server", "voice-gateway", "wwt")


def _tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, data in {"ota/components.sh": (ROOT / "ota" / "components.sh").read_bytes(),
                           "brain/skills/s1/SKILL.md": b"x", "server/systemd/friday-x.timer": b"x",
                           "ota/self_update.sh": b"#!/bin/sh\n",
                           "agents/server/requirements.lock": b"the lock of the release\n"}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Repo:
    def __init__(self, changed):
        self.changed = changed

    def changed_paths(self, old, new):
        if self.changed is Exception:
            raise RuntimeError("unknown sha")
        return list(self.changed)

    def archive(self, sha, paths):
        return _tar()


class Snaps:
    def __init__(self, world, refuse=False):
        self.w, self.refuse, self.calls, self.desc = world, refuse, [], ""
        self.readiness_value = prx.Readiness(True)

    def readiness(self):
        return self.readiness_value

    def snapshot_name(self, tag):
        return f"friday-ota-{tag}"

    def list(self):
        return [{"name": "friday-ota-v0.1.0", "snaptime": 1}]

    def create(self, name):
        # what the VM disk will hold after a rollback = the state saved when the snapshot is taken
        self.at_snapshot = json.loads(Path(self.w.store.path).read_text())
        self.calls.append(("create", name, self.w.installs_so_far()))
        return "UPID:c"

    def delete(self, name):
        self.calls.append(("delete", name))
        return "UPID:d"

    def wait(self, upid, timeout=900):
        pass

    def annotate(self, name, text):
        self.desc = text
        self.calls.append(("annotate", name, text))

    def rollback(self, name, start=False):
        # what the disk will hold after the rollback = the state saved right now
        self.calls.append(("rollback", name, start))
        if self.refuse:
            raise RuntimeError("403")
        return "UPID:r"

    def describe(self, name):
        return self.desc

    def prune(self, keep_s):
        return []


class World:
    def __init__(self, tmp: Path, changed=("voice_gateway/bot.py",), busy=False, restart_code=202, ready=True,
                 fail_install=(), image_label=OLD, snapshots=True, refuse=False):
        self.tmp, self.busy_flag, self.restart_code, self.ready = tmp, busy, restart_code, ready
        self.fail_install, self.label, self.image = set(fail_install), image_label, "friday:v0.1.0"
        self.cmds, self.now, self.self_running = [], 1_000_000.0, False
        self.logs, self.compose_hangs, self.fail_rollback = "pronto: abra\n", False, False
        self.release_label, self.set_label, self.broken = "", "", set()  # broken: images that never become ready
        self.status, self.gone, self.foreign = "running", set(), set()  # images that are gone, or of another release
        self.paths = {"root": str(tmp / "ota"), "activity": str(tmp / "activity.json"),
                      "image_dir": str(tmp / "image"), "workspace": str(tmp / "ws"),
                      "status_url": "http://status", "evidence": str(tmp / "evidence"),
                      "lock:server-agent": str(tmp / "INSTALLED_LOCK")}
        for c in VERSIONED:
            p = tmp / "v" / c / "FRIDAY_VERSION"
            p.parent.mkdir(parents=True)
            p.write_text(f"v0.1.0 {OLD}\n")
            self.paths[f"version:{c}"] = str(p)
        (tmp / "ws" / "skills" / "s1").mkdir(parents=True)
        (tmp / "ws" / "skills" / "s1" / "FRIDAY_VERSION").write_text(f"v0.1.0 {OLD}\n")
        (tmp / "image").mkdir()
        (tmp / "image" / "docker-compose.yml").write_text("old\n")
        self.write_activity()
        self.store = st.OtaStore(str(tmp / "state.json"), str(tmp / "events.ndjson"), clock=lambda: self.now)
        self.snaps = Snaps(self, refuse) if snapshots else None
        self.inst = si.ServerInstaller(self.store, Repo(changed), self.snaps, lambda: "tok", run=self.run,
                                       http=self.http, log_tail=lambda: "", clock=lambda: self.now,
                                       sleep=self.sleep, paths=self.paths)

    def write_activity(self):
        Path(self.paths["activity"]).write_text(json.dumps(
            {"updated_at": self.now, "sessions": ["s"] if self.busy_flag else [], "brain_turns": 0}))

    def sleep(self, s):
        self.now += s

    def installs_so_far(self):
        return [c[1:] for c in self.cmds if c[0] == "install"]

    def run(self, cmd, **kw):
        ok = subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:2] == ["bash", "-c"]:
            comp, line = cmd[4], kw["env"]["FRIDAY_VERSION_LINE"]
            self.cmds.append(("install", comp, line))
            if comp == "container":  # the recipe copies the sources first, then builds
                (Path(self.paths["image_dir"]) / "docker-compose.yml").write_text(line.split()[0] + "\n")
            if self.fail_rollback and line.startswith("v0.1.0"):
                return subprocess.CompletedProcess(cmd, 1, "", "cannot go back")
            if (comp, line.split()[0]) in self.fail_install or comp in self.fail_install:
                return subprocess.CompletedProcess(cmd, 1, "", "boom")
            if comp in VERSIONED:
                Path(self.paths[f"version:{comp}"]).write_text(line + "\n")
            elif comp == "brain-skills":
                (self.tmp / "ws" / "skills" / "s1" / "FRIDAY_VERSION").write_text(line + "\n")
            elif comp == "container":
                self.built = line.split()[0]
                (Path(self.paths["image_dir"]) / "docker-compose.yml").write_text(line.split()[0] + "\n")
            return ok
        self.cmds.append(tuple(cmd))
        if cmd[:2] == ["systemctl", "is-active"] and "friday-ota-self" in cmd:
            return subprocess.CompletedProcess(cmd, 0 if self.self_running else 3, "", "")
        if cmd[:2] == ["docker", "inspect"]:
            if cmd[2] == "friday" and "friday.set" in cmd[-1]:
                return subprocess.CompletedProcess(cmd, 0, "|".join(
                    (self.status, self.image, self.release_label, self.label or "", self.set_label)) + "\n", "")
            if cmd[2] == "friday":
                return subprocess.CompletedProcess(cmd, 0, self.image + "\n", "")
            if cmd[2] in self.gone:
                return subprocess.CompletedProcess(cmd, 1, "", "No such object")
            if cmd[2] in self.foreign:
                return subprocess.CompletedProcess(cmd, 0, f"{NEW}\n", "")
            if "friday.set" in cmd[-1]:
                return subprocess.CompletedProcess(cmd, 0, self.set_label + "\n", "")
            if "friday.release" in cmd[-1]:
                return subprocess.CompletedProcess(cmd, 0, f"{self.release_label}|{self.label or ''}\n", "")
            return subprocess.CompletedProcess(cmd, 0, (self.label or "") + "\n", "")
        if cmd[:2] == ["docker", "logs"]:
            return subprocess.CompletedProcess(cmd, 0, self.logs, None)
        if cmd[:3] == ["docker", "compose", "up"]:
            if self.compose_hangs and "v0.3.0" in (Path(self.paths["image_dir"]) / ".env").read_text():
                raise subprocess.TimeoutExpired(cmd, 300)
            tag = (Path(self.paths["image_dir"]) / ".env").read_text().strip().partition("=")[2]
            self.image = f"friday:{tag}"
            return ok
        if cmd[:2] == ["docker", "images"]:
            return subprocess.CompletedProcess(cmd, 0, "v0.3.0\nv0.2.0\nv0.1.0\n", "")
        return ok

    def http(self, method, url, token="", timeout=10):
        self.cmds.append(("http", method, url.rsplit("/", 1)[-1]))
        if method == "POST":
            return self.restart_code, None
        return 200, {"ready": self.ready and self.image not in self.broken}

    def installs(self):
        return [c[1:] for c in self.cmds if c[0] == "install"]


def test_plan_installs_only_components_whose_code_changed(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "brain/skills/x/SKILL.md"])
    assert w.inst.plan(NEW, MANIFEST) == ["brain-skills", "voice-gateway"]


def test_plan_reinstalls_when_history_is_unknown(tmp_path):
    w = World(tmp_path, changed=Exception, image_label="")
    assert w.inst.plan(NEW, MANIFEST) == list(si.SERVER_COMPONENTS)


def test_light_components_install_in_order_with_the_release_line(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "brain/skills/x/SKILL.md", "server/status/a.py"])
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] == "installed" and out["installed"] == ["brain-skills", "server", "voice-gateway"]
    assert w.installs() == [(c, f"v0.3.0 {NEW}") for c in ("brain-skills", "server", "voice-gateway")]
    assert ("http", "POST", "restart") in w.cmds
    assert w.store.data["server"]["voice-gateway"] == {"installed_tag": "v0.3.0", "installed_sha": NEW}
    assert "run" not in w.store.data["server_ota"] and w.store.data["server_ota"]["integration_target"] == "v0.3.0"


def test_integration_target_only_after_an_install(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py"], ready=False)
    w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert "integration_target" not in w.store.data["server_ota"]


def test_health_failure_rolls_back_every_touched_component_in_reverse(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "brain/skills/x/SKILL.md"], ready=False)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] == "rolled_back" and out["stage"] == "health" and out["component"] == "voice-gateway"
    assert w.installs()[2:] == [("voice-gateway", f"v0.1.0 {OLD}"), ("brain-skills", f"v0.1.0 {OLD}")]
    assert Path(w.paths["version:voice-gateway"]).read_text().strip() == f"v0.1.0 {OLD}"
    assert "run" not in w.store.data["server_ota"]


def test_install_failure_rolls_back_too(tmp_path):
    w = World(tmp_path, changed=["server/status/a.py"], fail_install=[("server", "v0.3.0")])
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] == "rolled_back" and out["stage"] == "install"
    assert w.installs() == [("server", f"v0.3.0 {NEW}"), ("server", f"v0.1.0 {OLD}")]


def test_conversation_open_defers_without_touching_anything(tmp_path):
    w = World(tmp_path, busy=True)
    assert w.inst.apply("v0.3.0", NEW, MANIFEST) == {"result": "deferred", "stage": "busy"}
    assert w.installs() == []


def test_restart_refused_puts_back_only_the_voice(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "brain/skills/x/SKILL.md"], restart_code=409)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] == "deferred"
    assert w.installs() == [("brain-skills", f"v0.3.0 {NEW}"), ("voice-gateway", f"v0.3.0 {NEW}"),
                            ("voice-gateway", f"v0.1.0 {OLD}")]
    assert w.store.data["server"]["brain-skills"]["installed_tag"] == "v0.3.0"


def test_heavy_waits_for_continuous_idle_unless_manual(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST) == {"result": "deferred", "stage": "heavy_idle"}
    assert w.snaps.calls == [] and w.installs() == []
    w.inst.sample_idle()
    w.now += si.HEAVY_IDLE_S + 1
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"
    w2 = World(tmp_path / "m", changed=["server/image/Dockerfile"])
    assert w2.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "installed"


def test_container_snapshot_before_build_then_switch_and_prune(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "installed"
    assert ("delete", "friday-ota-v0.1.0") in w.snaps.calls  # only the last update's snapshot is kept
    create = [c for c in w.snaps.calls if c[0] == "create"][0]
    assert create[2] == []  # nothing built yet when the snapshot is taken
    assert w.image == "friday:v0.3.0"
    assert (Path(w.paths["image_dir"]) / ".env").read_text() == "FRIDAY_IMAGE_TAG=v0.3.0\n"
    assert ("docker", "rmi", "friday:v0.2.0") in w.cmds and ("docker", "rmi", "friday:v0.1.0") not in w.cmds


def test_container_health_failure_restores_the_snapshot_whose_state_names_it(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "server/status/a.py"], ready=False)
    w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    kinds = [c[0] for c in w.snaps.calls]
    assert kinds.index("create") < kinds.index("annotate") < kinds.index("rollback")
    assert [c for c in w.snaps.calls if c[0] == "create"][0][2] == []  # before the first change of the run
    assert [c for c in w.snaps.calls if c[0] == "rollback"][0][2] is True
    run = w.snaps.at_snapshot["server_ota"]["run"]
    assert run["snapshot"] == "friday-ota-v0.3.0" and run["stage"] == "snapshot" and run["done"] == []
    assert w.snaps.desc.startswith("friday-ota rolling_back health")


def test_snapshot_refused_switches_back_to_the_previous_image(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False, refuse=True)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "rolled_back" and out["component"] == "container"
    assert w.image == "friday:v0.1.0"


def test_build_failure_does_not_restore_the_vm_but_puts_the_sources_back(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], fail_install=["container"])
    (Path(w.paths["image_dir"]) / "stray.txt").write_text("x")  # removed by the failed install? no: kept as before
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["stage"] == "install" and "rollback" not in [c[0] for c in w.snaps.calls]
    assert w.image == "friday:v0.1.0"
    assert (Path(w.paths["image_dir"]) / "docker-compose.yml").read_text() == "old\n"


def test_heavy_without_proxmox_token_fails_before_any_change(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "server/status/a.py"], snapshots=False)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["stage"] == "snapshot" and w.installs() == []


def test_recover_after_a_snapshot_rollback_reads_the_reason_on_the_snapshot(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False)
    w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    # the VM boots with its disk as it was at the snapshot (the snapshot description survives on the host)
    Path(w.store.path).write_text(json.dumps(w.snaps.at_snapshot))
    w2 = World(tmp_path / "after", changed=["server/image/Dockerfile"])
    w2.store = st.OtaStore(w.store.path, str(tmp_path / "e2.ndjson"))
    w2.inst.store, w2.snaps.desc = w2.store, w.snaps.desc
    out = w2.inst.recover()
    assert (out["result"], out["stage"], out["tag"]) == ("rolled_back", "health", "v0.3.0")
    assert "rollback" not in [c[0] for c in w2.snaps.calls]  # never a second rollback
    assert "run" not in w2.store.data["server_ota"] and w2.inst.recover() is None


def test_recover_after_a_crash_mid_run_undoes_it(tmp_path):
    w = World(tmp_path)
    Path(w.paths["version:server"]).write_text(f"v0.3.0 {NEW}\n")  # the run had installed `server`
    w.store.data["server_ota"] = {"run": {"tag": "v0.3.0", "sha": NEW, "work": str(tmp_path / "work"),
                                          "done": ["server"], "component": "server", "stage": "install",
                                          "prev": {"server": f"v0.1.0 {OLD}"}, "prev_image": "friday:v0.1.0",
                                          "snapshot": None, "switched": False}}
    out = w.inst.recover()
    assert (out["result"], out["stage"]) == ("rolled_back", "interrupted")
    assert w.installs() == [("server", f"v0.1.0 {OLD}")] and "run" not in w.store.data["server_ota"]


def test_recover_never_touches_the_container_during_a_conversation(tmp_path):
    w = World(tmp_path, busy=True)
    w.store.data["server_ota"] = {"run": {"tag": "v0.3.0", "sha": NEW, "work": str(tmp_path / "work"),
                                          "done": ["container"], "component": "container", "stage": "switch",
                                          "prev": {}, "prev_image": "friday:v0.1.0", "snapshot": None,
                                          "switched": True}}
    assert w.inst.recover() is None and ("docker", "compose", "up", "-d", "--no-build") not in w.cmds
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["stage"] in ("busy", "pending_run")
    w.busy_flag = False
    w.write_activity()
    assert w.inst.apply("v0.3.0", NEW, MANIFEST) == {"result": "deferred", "stage": "pending_run"}
    assert w.inst.recover()["result"] == "rolled_back" and w.image == "friday:v0.1.0"


def test_unexpected_error_rolls_back_like_any_failure(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], refuse=True)
    w.compose_hangs = True
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "rolled_back" and out["error"] == "TimeoutExpired"
    assert w.image == "friday:v0.1.0" and "run" not in w.store.data["server_ota"]
    assert (Path(w.paths["image_dir"]) / "docker-compose.yml").read_text() == "old\n"


def test_a_failed_way_back_is_reported_as_failed_rollback(tmp_path):
    w = World(tmp_path, changed=["server/status/a.py"], fail_install=[("server", "v0.3.0")])
    w.fail_rollback = True
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert (out["result"], out["stage"]) == ("failed", "rollback") and "server" in out["error"]


def test_voice_health_ignores_the_old_process_shutdown(tmp_path):
    w = World(tmp_path)
    w.logs = "Traceback (most recent call last): CancelledError\npronto: abra\n"
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"
    w2 = World(tmp_path / "b")
    w2.logs = "pronto: abra\nTraceback (most recent call last)\n"
    assert w2.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "rolled_back"


def test_server_agent_goes_last_through_systemd_run(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "agents/server/x.py"])
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] == "handed_off" and out["installed"] == ["voice-gateway"]
    run = [c for c in w.cmds if c[0] == "systemd-run"][0]
    assert run[1:4] == ("--unit", "friday-ota-self", "--collect") and run[-2].endswith("self.json")
    assert run.index(f"v0.3.0 {NEW}") < run.index(f"v0.1.0 {OLD}")
    assert w.store.data["server_ota"]["run"]["stage"] == "handoff"  # kept until the result is absorbed
    w.self_running = True
    assert w.inst.recover() is None  # the agent's own restart is not an interruption


def test_agent_put_back_takes_the_whole_release_back(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "agents/server/x.py"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "handed_off"
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.3.0", "result": "rolled_back", "stage": "health"}')
    assert w.inst.recover() is None
    out = w.inst.absorb_self_result()
    assert (out["result"], out["component"], out["tag"]) == ("rolled_back", "server-agent", "v0.3.0")
    assert w.installs()[-1] == ("voice-gateway", f"v0.1.0 {OLD}") and "run" not in w.store.data["server_ota"]


def test_a_silent_self_update_is_undone(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "agents/server/x.py"])
    w.inst.apply("v0.3.0", NEW, MANIFEST)
    out = w.inst.recover()  # unit gone, no result file
    assert (out["result"], out["stage"]) == ("rolled_back", "handoff")
    assert w.installs()[-1] == ("voice-gateway", f"v0.1.0 {OLD}")


def test_absorb_self_result(tmp_path):
    w = World(tmp_path)
    Path(w.paths["root"]).mkdir(parents=True, exist_ok=True)
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.3.0", "result": "installed", "stage": ""}')
    out = w.inst.absorb_self_result()
    assert out["result"] == "installed" and out["component"] == "server-agent"
    assert w.store.data["server"]["server-agent"]["installed_tag"] == "v0.3.0"
    assert w.store.data["server_ota"]["integration_target"] == "v0.3.0"
    assert w.inst.absorb_self_result() is None


def test_components_recipe_covers_every_server_component():
    for comp in si.SERVER_COMPONENTS:
        r = subprocess.run(["bash", "-c", '. ota/components.sh && friday_component "$1" && echo "$CMD"', "x", comp],
                           cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.startswith("bash "), comp
    assert subprocess.run(["bash", "-c", ". ota/components.sh && friday_component nope"], cwd=ROOT).returncode == 1


def test_nothing_starts_while_the_agent_replaces_itself(tmp_path):
    w = World(tmp_path)
    w.self_running = True
    assert w.inst.apply("v0.3.0", NEW, MANIFEST) == {"result": "deferred", "stage": "self_update"}


# ---- the System OTA (spec 2026-12-23 §9): a new image of the same release, and the libraries of the agent

SET = "v0.1.0-s3"


def system_world(tmp_path, **kw):
    w = World(tmp_path, **kw)
    w.inst.sample_idle()
    w.now += si.HEAVY_IDLE_S + 1
    w.write_activity()
    return w


def ups(w):
    return [c for c in w.cmds if c[:3] == ("docker", "compose", "up")]


def rebooted(w, state):
    """The agent comes back with `state` on disk (after a power cut, or a VM rollback)."""
    Path(w.store.path).write_text(json.dumps(state))
    w.store = w.inst.store = st.OtaStore(w.store.path, str(w.tmp / "e2.ndjson"), clock=lambda: w.now)


def test_a_system_image_is_switched_after_the_snapshot(tmp_path):
    w = system_world(tmp_path)
    assert w.inst.switch_image(SET, "3") == {"result": "installed", "stage": "", "error": ""}
    create = [c for c in w.snaps.calls if c[0] == "create"][0]
    assert w.snaps.at_snapshot["server_ota"]["run"]["switched"] is False and create[2] == []
    assert w.image == f"friday:{SET}" and "run" not in w.store.data["server_ota"]
    assert ("docker", "rmi", "friday:v0.1.0") not in w.cmds and w.inst.system_result() is None
    assert w.installs() == []  # the caller built the image


def test_a_system_run_goes_back_to_the_previous_image_and_keeps_the_conversations(tmp_path):
    w = system_world(tmp_path)
    w.broken = {f"friday:{SET}"}
    out = w.inst.switch_image(SET, "3")
    assert (out["result"], out["stage"]) == ("rolled_back", "health")
    assert w.image == "friday:v0.1.0" and "rollback" not in [c[0] for c in w.snaps.calls]
    assert "run" not in w.store.data["server_ota"]


def test_the_snapshot_is_used_when_the_image_does_not_come_back(tmp_path):
    w = system_world(tmp_path)
    w.broken = {f"friday:{SET}"}
    switch = w.inst._compose_up

    def both_break(tag, recreate=False):  # the old image was healthy until the switch
        if recreate:
            w.broken.add("friday:v0.1.0")
        switch(tag, recreate)

    w.inst._compose_up = both_break
    out = w.inst.switch_image(SET, "3")
    assert [c for c in w.snaps.calls if c[0] == "rollback"][0][2] is True
    assert len(ups(w)) == 2  # the previous image was tried first
    assert (out["result"], out["stage"]) == ("failed", "rollback")  # here the VM did not stop
    # in the house it stops inside the task: it boots with the disk of the snapshot and tells the reason
    rebooted(w, w.snaps.at_snapshot)
    assert w.inst.recover() is None
    got = w.inst.system_result()
    assert (got["result"], got["stage"], got["tag"], got["number"]) == ("rolled_back", "health", SET, "3")


def test_an_ota_still_goes_back_with_the_snapshot_first(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False)
    w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    order = [c[0] for c in w.snaps.calls if c[0] == "rollback"] + [w.image]
    assert order == ["rollback", "friday:v0.1.0"]
    cmds = [c[:3] for c in w.cmds]
    assert cmds.count(("docker", "compose", "up")) == 2 and w.inst.system_result() is None


@pytest.mark.parametrize("how", ["no_client", "not_ready", "create_fails"])
def test_no_snapshot_no_change(tmp_path, how):
    w = system_world(tmp_path, snapshots=how != "no_client")
    if how == "not_ready":
        w.snaps.readiness_value = prx.Readiness(False, "missing_privileges", ("VM.Snapshot",))
    if how == "create_fails":
        def boom(name):
            raise RuntimeError("500")
        w.snaps.create = boom
    out = w.inst.switch_image(SET, "3")
    assert out["result"] == "blocked" and out["error"]
    assert ups(w) == [] and w.image == "friday:v0.1.0" and "run" not in w.store.data["server_ota"]


def test_a_system_switch_waits_for_a_safe_moment(tmp_path):
    w = World(tmp_path)
    assert w.inst.switch_image(SET, "3") == {"result": "deferred", "stage": "heavy_idle", "error": ""}
    assert w.snaps.calls == []
    assert w.inst.switch_image(SET, "3", manual=True)["result"] == "installed"
    w.busy_flag = True
    w.write_activity()
    assert w.inst.switch_image("v0.1.0-s4", "4", manual=True)["stage"] == "busy"
    w.busy_flag = False
    w.write_activity()
    w.self_running = True
    assert w.inst.switch_image("v0.1.0-s4", "4", manual=True)["stage"] == "self_update"
    w.self_running = False
    w.store.data["server_ota"]["run"] = {"tag": "v0.3.0"}
    assert w.inst.switch_image("v0.1.0-s4", "4", manual=True)["stage"] == "pending_run"


def test_a_conversation_during_the_snapshot_defers_the_switch(tmp_path):
    w = system_world(tmp_path)
    create = w.snaps.create

    def talk(name):
        w.busy_flag = True
        w.write_activity()
        return create(name)

    w.snaps.create = talk
    assert w.inst.switch_image(SET, "3")["stage"] == "busy"
    assert ups(w) == [] and "run" not in w.store.data["server_ota"]


class PowerCut(BaseException):
    """Not an Exception: nothing in the installer may catch it, as nothing survives a power cut."""


def cut(*a, **kw):
    raise PowerCut


@pytest.mark.parametrize("step", ["snapshot", "switch", "health", "end", "rolling_back"])
def test_a_power_cut_in_each_step_of_the_switch(tmp_path, step):
    """Also a restart of the agent: when the new image runs and is healthy, nobody undoes it."""
    w = system_world(tmp_path)
    if step == "rolling_back":
        w.broken = {f"friday:{SET}"}

    inst = w.inst
    original = inst._compose_up
    if step == "snapshot":
        w.snaps.create = cut
    elif step == "switch":
        inst._compose_up = cut
    elif step == "health":
        inst.healthy = cut
    elif step == "end":              # healthy, and nobody saved it
        inst._end_system_run = cut
    else:
        inst._compose_up = lambda tag, recreate=False: cut() if recreate else original(tag)
    with pytest.raises(PowerCut):
        inst.switch_image(SET, "3")
    w.inst = si.ServerInstaller(w.store, Repo(()), w.snaps, lambda: "tok", run=w.run, http=w.http,
                                log_tail=lambda: "", clock=lambda: w.now, sleep=w.sleep, paths=w.paths)
    rebooted(w, json.loads(Path(w.store.path).read_text()))
    w.snaps.__dict__.pop("create", None)
    assert w.inst.recover() is None
    got, good = w.inst.system_result(), step in ("health", "end")
    assert (got["result"], got["stage"], got["number"]) == (("installed", "", "3") if good else (
        "rolled_back", "health" if step == "rolling_back" else "interrupted", "3"))
    assert w.image == (f"friday:{SET}" if good else "friday:v0.1.0") and "run" not in w.store.data["server_ota"]
    assert "rollback" not in [c[0] for c in w.snaps.calls]
    assert len(ups(w)) == {"snapshot": 0, "switch": 1, "rolling_back": 2}.get(step, 1)       # no restart for nothing


@pytest.mark.parametrize("trouble", ["it does not work", "it stops the machine"])
def test_after_a_cut_the_new_image_gets_one_more_look(tmp_path, trouble):
    w = system_world(tmp_path)
    w.inst.healthy = cut
    with pytest.raises(PowerCut):
        w.inst.switch_image(SET, "3")
    rebooted(w, json.loads(Path(w.store.path).read_text()))
    if trouble == "it stops the machine":
        with pytest.raises(PowerCut):
            w.inst.recover()
        rebooted(w, json.loads(Path(w.store.path).read_text()))
        w.inst._live = threading.Lock()
    else:
        w.broken = {f"friday:{SET}"}
    del w.inst.healthy
    assert w.inst.recover() is None
    assert w.image == "friday:v0.1.0" and w.inst.system_result()["stage"] == "interrupted"


def test_recover_recreates_the_previous_container_so_that_its_health_is_new(tmp_path):
    w = system_world(tmp_path)
    w.store.data["server_ota"] = {"run": {"tag": SET, "kind": "system", "number": "3", "done": ["container"],
                                          "component": "container", "stage": "switch", "switched": True,
                                          "prev": {}, "prev_image": "friday:v0.1.0", "snapshot": None}}
    w.inst.recover()
    assert ups(w)[-1][-1] == "--force-recreate"  # after a power cut the old one may already run: no new "pronto:"


def test_the_ota_never_hears_of_a_system_run(tmp_path):
    w = system_world(tmp_path)
    w.store.data["server_ota"] = {"run": {"tag": SET, "kind": "system", "number": "3", "done": ["container"],
                                          "component": "container", "stage": "switch", "switched": True,
                                          "prev": {}, "prev_image": "friday:v0.1.0", "snapshot": None}}
    assert w.inst.recover() is None and w.inst.absorb_self_result() is None
    assert w.store.data["server"] == {} and "attempts" not in w.store.data["server_ota"]
    assert "integration_target" not in w.store.data["server_ota"]


def test_the_outcome_survives_a_restart_and_is_given_once(tmp_path):
    w = system_world(tmp_path)
    w.store.data["server_ota"] = {"run": {"tag": SET, "kind": "system", "number": "3", "done": ["container"],
                                          "component": "container", "stage": "switch", "switched": True,
                                          "prev": {}, "prev_image": "friday:v0.1.0", "snapshot": None}}
    w.inst.recover()
    rebooted(w, json.loads(Path(w.store.path).read_text()))
    assert w.inst.system_result()["result"] == "rolled_back"
    rebooted(w, json.loads(Path(w.store.path).read_text()))
    assert w.inst.system_result() is None


def test_the_installed_release_comes_from_the_label(tmp_path):
    w = World(tmp_path)
    w.image, w.release_label, w.set_label = f"friday:{SET}", "v0.1.0", "3"
    assert w.inst.installed_line("container") == f"v0.1.0 {OLD}"
    assert w.inst.system_set() == "3"


def test_an_old_image_without_labels_still_works(tmp_path):
    w = World(tmp_path)
    assert w.inst.installed_line("container") == f"v0.1.0 {OLD}"
    assert w.inst.system_set() is None
    w.label = ""
    assert w.inst.installed_line("container") == ""


def test_an_ota_after_a_system_image_plans_as_before(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py"])
    w.image, w.release_label, w.set_label = f"friday:{SET}", "v0.1.0", "3"
    assert w.inst.plan(NEW, MANIFEST) == ["voice-gateway"]
    assert w.inst.plan(OLD, MANIFEST) == []


# ---- the libraries of the agent

LOCK = "aiohttp==9.9.9\n"


def test_renew_agent_uses_the_same_release_with_another_lock(tmp_path):
    w = World(tmp_path)
    assert w.inst.renew_agent(LOCK, "3") == {"result": "handed_off"}
    run = [c for c in w.cmds if c[0] == "systemd-run"][0]
    new_dir, old_dir = Path(w.paths["root"], "self", "new"), Path(w.paths["root"], "self", "old")
    line = f"v0.1.0 {OLD}"
    assert run[6:12] == (str(new_dir), line, str(old_dir), line, str(Path(w.paths["root"], "self.json")),
                         str(HEALTH_TIMEOUT_S))
    assert (new_dir / "agents/server/requirements.lock").read_text() == LOCK
    assert (old_dir / "agents/server/requirements.lock").read_text() == "the lock of the release\n"
    assert w.store.data["server_ota"]["run"]["kind"] == "system"
    w.self_running = True
    assert w.inst.recover() is None
    assert w.inst.renew_agent(LOCK, "3")["result"] == "deferred"


@pytest.mark.parametrize("result", ["installed", "rolled_back"])
def test_the_ota_never_hears_of_an_agent_renewal(tmp_path, result):
    w = World(tmp_path)
    Path(w.paths["lock:server-agent"]).write_text("installed before\n")  # what an agent put back writes again
    w.inst.renew_agent(LOCK, "3")
    Path(w.paths["root"], "self.json").write_text(json.dumps({"tag": "v0.1.0", "result": result, "stage": ""}))
    assert w.inst.recover() is None and w.inst.absorb_self_result() is None
    assert w.store.data["server"] == {} and "integration_target" not in w.store.data["server_ota"]
    got = w.inst.system_result()
    assert (got["result"], got["component"], got["number"]) == (result, "server-agent", "3")
    assert "run" not in w.store.data["server_ota"] and not Path(w.paths["root"], "self.json").exists()


def test_a_silent_agent_renewal_is_a_failure_for_the_system_ota_only(tmp_path):
    w = World(tmp_path)
    w.inst.renew_agent(LOCK, "3")
    assert w.inst.recover() is None  # unit gone, no result file
    assert (w.inst.system_result() or {})["result"] == "failed" and w.installs() == []


def test_renew_agent_that_cannot_start_changes_nothing(tmp_path):
    w = World(tmp_path)
    Path(w.paths["version:server-agent"]).write_text("unknown\n")
    assert w.inst.renew_agent(LOCK, "3")["result"] == "failed"
    assert "run" not in w.store.data["server_ota"] and w.inst.system_result() is None


def test_the_agent_lock_is_the_hash_of_the_installed_copy(tmp_path):
    w = World(tmp_path)
    assert w.inst.agent_lock() == ""
    Path(w.paths["lock:server-agent"]).write_text(LOCK)
    assert w.inst.agent_lock() == hashlib.sha256(LOCK.encode()).hexdigest()


def test_a_renewal_goes_back_to_the_lock_that_was_installed(tmp_path):
    w = World(tmp_path)
    Path(w.paths["lock:server-agent"]).write_text("of the set before\n")
    w.inst.renew_agent(LOCK, "4")
    old = Path(w.paths["root"], "self", "old", "agents/server/requirements.lock")
    assert old.read_text() == "of the set before\n"


def test_the_ota_hand_off_keeps_the_lock_of_the_release(tmp_path):
    w = World(tmp_path, changed=["agents/server/x.py"])
    Path(w.paths["lock:server-agent"]).write_text("of the set before\n")
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "handed_off"
    old = Path(w.paths["root"], "self", "old", "agents/server/requirements.lock")
    assert old.read_text() == "the lock of the release\n"


@pytest.mark.parametrize("stage", ["health", "install", "interrupted"])
@pytest.mark.parametrize("left", [None, LOCK])
def test_a_renewal_that_went_back_with_other_libraries_is_a_failed_way_back(tmp_path, left, stage):
    w = World(tmp_path)
    Path(w.paths["lock:server-agent"]).write_text("installed before\n")
    w.inst.renew_agent(LOCK, "3")
    Path(w.paths["lock:server-agent"]).unlink()
    if left:
        Path(w.paths["lock:server-agent"]).write_text(left)
    Path(w.paths["root"], "self.json").write_text(
        json.dumps({"tag": "v0.1.0", "result": "rolled_back", "stage": stage}))
    w.inst.absorb_self_result()
    out = w.inst.system_result()
    assert (out["result"], out["stage"]) == ("failed", "rollback")


def test_a_renewal_that_went_back_to_an_agent_with_no_copy_of_its_lock_is_a_way_back(tmp_path):
    """The whole folder goes back, so what was not there before is not there now."""
    w = World(tmp_path)
    w.inst.renew_agent(LOCK, "3")
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.1.0", "result": "rolled_back", "stage": "health"}')
    w.inst.absorb_self_result()
    assert w.inst.system_result()["result"] == "rolled_back"


def test_a_power_cut_in_an_agent_update_takes_the_release_back(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "agents/server/x.py"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "handed_off"
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.3.0", "result": "rolled_back", "stage": "interrupted"}')
    assert w.inst.recover() is None  # what the boot left is the answer
    assert w.inst.absorb_self_result()["stage"] == "interrupted"
    assert w.installs()[-1] == ("voice-gateway", f"v0.1.0 {OLD}") and not w.inst.pending()


def test_a_boot_that_undoes_an_update_of_long_ago_is_no_news(tmp_path):
    """The script was killed, `recover` told it, and only days later a boot found the copy: no release failed now."""
    w = World(tmp_path, changed=["agents/server/x.py"])
    w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert w.inst.recover()["result"] == "rolled_back"
    left = Path(w.paths["root"], "self.json")
    left.write_text('{"tag": "v0.3.0", "result": "rolled_back", "stage": "interrupted"}')
    assert w.inst.recover() is None and w.inst.absorb_self_result() is None and not left.exists()


# ---- one run at a time: the OTA polls in its own thread

def intruders(w, seen):
    busy = []

    def look(*a, **kw):
        if busy:  # the intruder's own steps do not intrude again
            return
        busy.append(True)
        seen.append((w.inst.recover(), w.inst.absorb_self_result(), w.inst.apply("v0.3.0", NEW, MANIFEST)["stage"],
                     w.inst.switch_image("v0.1.0-s9", "9", manual=True)["stage"],
                     w.inst.renew_agent(LOCK, "9")["stage"]))
        busy.clear()
    return look


@pytest.mark.parametrize("where", ["snapshot", "health"])
def test_nothing_touches_a_live_system_run(tmp_path, where):
    w, seen = system_world(tmp_path), []
    look = intruders(w, seen)
    if where == "snapshot":
        create = w.snaps.create
        w.snaps.create = lambda name: (look(), create(name))[1]
    else:
        healthy = w.inst.healthy
        w.inst.healthy = lambda *a: (look(), healthy(*a))[1]
    assert w.inst.switch_image(SET, "3")["result"] == "installed"
    assert seen == [(None, None, "busy_run", "busy_run", "busy_run")]
    assert w.image == f"friday:{SET}" and len(ups(w)) == 1


def test_nothing_touches_a_live_ota(tmp_path):
    w, seen = system_world(tmp_path, changed=["server/status/a.py"]), []
    install = w.inst._install
    w.inst._install = lambda *a: (intruders(w, seen)(), install(*a))[1]
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"
    assert seen == [(None, None, "busy_run", "busy_run", "busy_run")]
    assert w.inst.switch_image(SET, "3", manual=True)["result"] == "installed"  # the lock is free again


# ---- the way back of a system run when things around it fail

def half_switched(w, **kw):
    w.store.data["server_ota"] = {"run": {"tag": SET, "kind": "system", "number": "3", "done": ["container"],
                                          "component": "container", "stage": "switch", "switched": True, "prev": {},
                                          "prev_image": "friday:v0.1.0", "snapshot": "friday-ota-x", **kw}}


@pytest.mark.parametrize("trouble", ["slow_sync", "full_disk"])
def test_bookkeeping_never_skips_the_previous_image(tmp_path, trouble):
    w = system_world(tmp_path)
    w.broken = {f"friday:{SET}"}
    healthy = w.inst.healthy

    def then_the_disk(comp, tree, line, since):
        ok = healthy(comp, tree, line, since)
        if not ok:
            if trouble == "slow_sync":
                def run(cmd, **kw):
                    if cmd == ["sync"]:
                        raise subprocess.TimeoutExpired(cmd, 60)
                    return w.run(cmd, **kw)
                w.inst._run = run
            else:
                def full(*a, **kw):
                    raise OSError(28, "No space left on device")
                w.store.save = w.inst._keep_evidence = full
        return ok

    w.inst.healthy = then_the_disk
    out = w.inst.switch_image(SET, "3")
    assert (out["result"], out["stage"]) == ("rolled_back", "health")
    assert w.image == "friday:v0.1.0" and "rollback" not in [c[0] for c in w.snaps.calls]


def test_a_previous_image_that_is_gone_ends_in_the_snapshot(tmp_path):
    w = system_world(tmp_path)
    w.broken = {f"friday:{SET}"}
    switch = w.inst._compose_up

    def gone(tag, recreate=False):
        if recreate:
            raise si.StepFailed("switch", "No such image: friday:v0.1.0")
        switch(tag, recreate)

    w.inst._compose_up = gone
    out = w.inst.switch_image(SET, "3")
    assert (out["result"], out["stage"]) == ("failed", "rollback")
    assert [c[0] for c in w.snaps.calls].count("rollback") == 1


def test_a_cut_in_the_health_check_of_the_way_back(tmp_path):
    w = system_world(tmp_path)
    w.broken = {f"friday:{SET}"}
    healthy, checks = w.inst.healthy, []

    def cut_the_second(*a):
        checks.append(a)
        if len(checks) == 2:
            raise PowerCut
        return healthy(*a)

    w.inst.healthy = cut_the_second
    with pytest.raises(PowerCut):
        w.inst.switch_image(SET, "3")
    w.inst.healthy = healthy
    w.inst._busy_run = si.threading.Lock()  # a new process
    rebooted(w, json.loads(Path(w.store.path).read_text()))
    assert w.inst.recover() is None
    got = w.inst.system_result()
    assert (got["result"], got["stage"]) == ("rolled_back", "health") and w.image == "friday:v0.1.0"


def test_recover_of_a_system_run_waits_for_the_conversation(tmp_path):
    w = World(tmp_path, busy=True)
    half_switched(w)
    assert w.inst.recover() is None and ups(w) == [] and w.inst.system_result() is None
    w.busy_flag = False
    w.write_activity()
    w.inst.recover()
    assert len(ups(w)) == 1 and w.inst.system_result()["result"] == "rolled_back"


def test_a_system_run_waits_for_the_outcome_to_be_read(tmp_path):
    w = system_world(tmp_path)
    w.store.data["server_ota"] = {"system_result": {"result": "rolled_back"}}
    assert w.inst.switch_image(SET, "3") == {"result": "deferred", "stage": "unread_result", "error": ""}
    assert w.inst.renew_agent(LOCK, "3")["stage"] == "unread_result"
    w.inst.system_result()
    assert w.inst.switch_image(SET, "3")["result"] == "installed"


def test_an_unhealthy_container_is_not_replaced(tmp_path):
    w = system_world(tmp_path)
    w.broken = {"friday:v0.1.0"}
    out = w.inst.switch_image(SET, "3")
    assert (out["result"], out["stage"]) == ("blocked", "preflight")
    assert w.snaps.calls == [] and ups(w) == [] and "run" not in w.store.data["server_ota"]


def test_proxmox_silent_after_a_vm_rollback_is_not_an_interruption(tmp_path):
    w = system_world(tmp_path)
    half_switched(w, stage="snapshot", switched=False)  # what the restored disk holds

    def silent(name):
        raise OSError("unreachable")

    w.snaps.describe = silent
    w.inst.recover()
    assert w.inst.system_result()["stage"] == "unknown"


def test_a_run_that_could_not_be_cleared_stays_installed(tmp_path):
    w = system_world(tmp_path)
    save, full = w.store.save, [True]

    def save_but_the_last():
        if full[0] and "run" not in w.store.data["server_ota"]:
            raise OSError(28, "No space left on device")
        save()

    w.store.save = save_but_the_last
    assert w.inst.switch_image(SET, "3")["result"] == "installed"
    full[0] = False
    assert w.inst.recover() is None
    assert "run" not in json.loads(Path(w.store.path).read_text())["server_ota"]
    assert w.image == f"friday:{SET}" and len(ups(w)) == 1 and w.inst.system_result() is None


def test_an_ota_goes_back_to_an_image_of_a_set(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], refuse=True)
    w.image, w.release_label, w.set_label = f"friday:{SET}", "v0.1.0", "3"
    w.broken = {"friday:v0.3.0"}
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "rolled_back" and w.image == f"friday:{SET}"




# ---- what the server part asks (server_part.py)

def test_an_image_that_is_gone_or_of_another_release_is_not_switched(tmp_path):
    w = system_world(tmp_path)
    w.gone = {f"friday:{SET}"}
    assert w.inst.switch_image(SET, "3") == {"result": "blocked", "stage": "image", "error": "the image is gone"}
    w.gone, w.foreign = set(), {f"friday:{SET}"}      # an OTA came between the build and this moment
    assert w.inst.switch_image(SET, "3")["stage"] == "release"
    assert not ups(w) and not w.snaps.calls and w.inst.recover() is None


def test_a_container_that_is_down_goes_back_without_a_snapshot(tmp_path):
    w = system_world(tmp_path)
    w.image, w.broken = f"friday:{SET}", {f"friday:{SET}"}
    w.snaps.readiness_value = prx.Readiness(False, "missing_privileges", ())
    assert w.inst.switch_image("v0.1.0", "3", manual=True)["result"] == "blocked"     # only a way back may do this
    assert w.inst.switch_image("v0.1.0", "3", manual=True, back=True)["result"] == "installed"
    assert w.image == "friday:v0.1.0" and not w.snaps.calls and len(ups(w)) == 1


def test_a_way_back_that_does_not_help_never_uses_the_snapshot(tmp_path):
    w = system_world(tmp_path)
    w.image, w.broken = f"friday:{SET}", {f"friday:{SET}", "friday:v0.1.0"}
    out = w.inst.switch_image("v0.1.0", "3", manual=True, back=True)
    assert (out["result"], out["stage"]) == ("failed", "health")
    assert w.image == "friday:v0.1.0" and not w.snaps.calls and "run" not in w.store.data["server_ota"]


def test_a_cut_in_the_way_back_of_a_dead_container_ends_on_the_same_image(tmp_path):
    w = system_world(tmp_path)
    w.image, w.broken = f"friday:{SET}", {f"friday:{SET}"}
    seen = []
    healthy = w.inst.healthy

    def cut(*args):
        seen.append(json.loads(Path(w.store.path).read_text()))
        return healthy(*args)

    w.inst.healthy = cut
    w.inst.switch_image("v0.1.0", "3", manual=True, back=True)
    rebooted(w, seen[0])
    w.inst.recover()
    out = w.inst.system_result()
    assert (out["result"], out["stage"]) == ("rolled_back", "interrupted")
    assert w.image == "friday:v0.1.0" and not w.snaps.calls


def test_a_way_back_from_a_container_that_works_is_as_safe_as_a_change(tmp_path):
    w = system_world(tmp_path)
    w.image, w.broken = f"friday:{SET}", {"friday:v0.1.0"}
    assert w.inst.switch_image("v0.1.0", "3", manual=True, back=True)["result"] == "rolled_back"
    assert w.image == f"friday:{SET}" and w.snaps.calls[1][0] == "create"


def test_what_the_container_says_about_itself(tmp_path):
    w = World(tmp_path)
    w.release_label, w.set_label = "v0.1.0", "2026.01.02"
    assert w.inst.container() == {"status": "running", "tag": "v0.1.0", "release": "v0.1.0", "sha": OLD,
                                  "set": "2026.01.02"}
    w.release_label, w.set_label = "", ""
    assert w.inst.container()["release"] == "v0.1.0" and w.inst.container()["set"] is None
    w.inst._run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "docker is away")
    assert w.inst.container() is None


def test_health_is_a_fault_only_when_somebody_can_say(tmp_path):
    w = World(tmp_path)
    assert w.inst.health() is True
    w.ready = False
    assert w.inst.health() is False
    w.status = "exited"                       # stopped by hand: docker starts it again after any other end
    assert w.inst.health() is None
    w.status, w.ready = "running", True
    w.now += 91                               # the voice program writes its activity every 20 s
    assert w.inst.health() is False
    w.write_activity()
    w.inst._http = lambda *a, **kw: (0, None)       # the status port is another program
    assert w.inst.health() is None
    w.inst._http = w.http
    w.store.data["server_ota"]["run"] = {"tag": "v0.2.0"}
    assert w.inst.pending() and w.inst.health() is None


def test_the_tree_of_the_release_that_runs(tmp_path):
    w = World(tmp_path)
    w.inst.release_tree(str(tmp_path / "tree"))
    assert (tmp_path / "tree" / "agents" / "server" / "requirements.lock").exists()
    asked = []
    w.inst.repo.archive = lambda sha, paths: asked.append(sha) or _tar()
    Path(w.paths["version:voice-gateway"]).write_text(f"v0.2.0 {NEW}\n")     # a release that left the image alone
    w.inst.release_tree(str(tmp_path / "gateway"), "voice-gateway")
    w.inst.release_tree(str(tmp_path / "image"))
    assert asked == [NEW, OLD]


def test_the_recipe_that_an_old_release_borrows_stays_the_newest_one(tmp_path):
    """The System OTA reads the tree of a release that can be older than the last OTA."""
    w = World(tmp_path)
    saved = Path(w.paths["root"], "components.sh")
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text("the newest recipe\n")
    w.inst.release_tree(str(tmp_path / "tree"))
    w.inst.renew_agent(LOCK, "3")
    assert saved.read_text() == "the newest recipe\n"
    assert (tmp_path / "tree" / "ota" / "components.sh").read_text() != "the newest recipe\n"


def test_a_renewal_with_no_space_for_the_way_back_does_not_start(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(si.shutil, "disk_usage", lambda path: type("U", (), {"free": si.AGENT_FREE - 1}))
    out = w.inst.renew_agent(LOCK, "3")
    assert (out["result"], out["stage"]) == ("blocked", "disk") and not w.inst.pending()
    assert not [c for c in w.cmds if c[0] == "systemd-run"]


def test_a_live_run_keeps_its_snapshot(tmp_path):
    w = system_world(tmp_path)
    w.snaps.prune = lambda keep_s: ["friday-ota-old"]
    assert w.inst.prune_snapshots() == ["friday-ota-old"]
    seen = []
    healthy = w.inst.healthy
    w.inst.healthy = lambda *args: seen.append(w.inst.prune_snapshots()) or healthy(*args)
    assert w.inst.switch_image(SET, "3")["result"] == "installed" and seen == [[]]


# ---- the orchestrator drives the installer toward the server channel's target
from tests.agents.test_ota_orchestrator import World as OrchWorld, man, rel  # noqa: E402


class FakeInstaller:
    def __init__(self, results):
        self.results, self.calls, self.recovered = list(results), [], 0
        self.snapshots = None

    def recover(self):
        self.recovered += 1
        return None

    def absorb_self_result(self):
        return None

    def prune_snapshots(self):
        return []

    def apply(self, tag, sha, manifest, manual=False):
        self.calls.append((tag, manual))
        return self.results.pop(0) if self.results else {"result": "installed", "installed": []}


def _orch(tmp_path, releases, results=(), alpha=False):
    w = OrchWorld(tmp_path, releases, {r.release.sha: man(server_proto=2) for r in releases})
    w.server_at(None)  # these tests drive the server install itself
    w.orch.installer = FakeInstaller(results)
    if alpha:
        w.store.device("sat-00aa22")["channel"] = "alpha"
    return w


def test_server_follows_alpha_when_an_alpha_device_exists(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0"), rel("v0.4.0", pre=True)], alpha=True)
    w.orch.poll()
    assert w.orch.installer.calls == [("v0.4.0", False)] and w.orch.installer.recovered == 1
    assert w.store.data["server_ota"]["installed_tag"] == "v0.4.0" and w.store.data["server_protocol"] == 2
    w.orch.poll()
    assert len(w.orch.installer.calls) == 1 and w.orch.installer.recovered == 2  # a leftover run, every step


def test_server_rollback_on_alpha_fails_the_soak(tmp_path):
    fail = {"result": "rolled_back", "component": "container", "stage": "health", "error": "x"}
    w = _orch(tmp_path, [rel("v0.3.0"), rel("v0.4.0", pre=True)], results=[fail], alpha=True)
    w.orch.poll()
    assert w.orch.installer.calls == [("v0.4.0", False)]
    assert w.store.data["soak"]["v0.4.0"]["failed"] is True


def test_server_failures_back_off_and_push_once_when_exhausted(tmp_path):
    fail = {"result": "failed", "component": "voice-gateway", "stage": "install", "error": "x"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[fail] * 6)
    w.orch.poll()
    w.orch.poll()  # inside the first back-off: no new try
    assert len(w.orch.installer.calls) == 1
    for _ in range(5):
        w.now += 90000
        w.orch.poll()
    so = w.store.data["server_ota"]
    assert so["attempts"]["exhausted"] and len(w.orch.installer.calls) == 5
    assert len(w.pushed) == 1 and "v0.3.0" in w.pushed[0] and "servidor" in w.pushed[0]


def test_deferred_is_not_an_attempt_and_manual_install_resets(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{"result": "deferred", "stage": "busy"}])
    w.orch.poll()
    assert "attempts" not in w.store.data["server_ota"] or not w.store.data["server_ota"]["attempts"]
    w.store.data["server_ota"]["attempts"] = {"version": "v0.3.0", "failures": 5, "exhausted": True}
    w.orch.install_server()
    w.orch.poll()
    assert w.orch.installer.calls[-1] == ("v0.3.0", True)
    assert w.store.data["server_ota"]["install_requested"] is False


def test_install_request_with_nothing_to_install_is_dropped(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")])
    w.store.data["server_ota"]["installed_tag"] = "v0.3.0"
    w.orch.install_server()
    w.orch.poll()
    assert w.store.data["server_ota"]["install_requested"] is False and w.orch.installer.calls == []


def test_failed_way_back_pushes_at_once_and_stops_trying(tmp_path):
    bad = {"result": "failed", "component": "container", "stage": "rollback", "error": "could not revert container"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[bad])
    w.orch.poll()
    assert len(w.pushed) == 1 and "volta" in w.pushed[0]
    w.now += 10 ** 6
    w.orch.poll()
    assert len(w.orch.installer.calls) == 1


def test_server_never_goes_back_by_itself(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")])
    w.store.data["server_ota"]["installed_tag"] = "v0.4.0"  # an alpha device left the channel
    w.orch.poll()
    assert w.orch.installer.calls == []


def test_handoff_revert_waits_for_the_end_of_the_conversation(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "agents/server/x.py"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "handed_off"
    assert w.store.data["server_ota"]["run"]["switched"] is True
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.3.0", "result": "rolled_back", "stage": "health"}')
    w.busy_flag = True
    w.write_activity()
    assert w.inst.recover() is None and w.inst.absorb_self_result() is None
    assert Path(w.paths["root"], "self.json").exists() and w.image == "friday:v0.3.0"
    w.busy_flag = False
    w.write_activity()
    assert w.inst.absorb_self_result()["result"] == "rolled_back"
    Path(w.paths["root"], "self.json").unlink(missing_ok=True)
    assert "run" not in w.store.data["server_ota"]


def test_failed_way_back_on_alpha_fails_the_soak(tmp_path):
    bad = {"result": "failed", "component": "container", "stage": "rollback", "error": "x"}
    w = _orch(tmp_path, [rel("v0.3.0"), rel("v0.4.0", pre=True)], results=[bad], alpha=True)
    w.orch.poll()
    assert w.store.data["soak"]["v0.4.0"]["failed"] is True


def test_install_request_with_no_target_is_dropped(tmp_path):
    w = _orch(tmp_path, [])
    w.orch.install_server()
    w.orch.poll()
    assert w.store.data["server_ota"]["install_requested"] is False


def test_container_failure_keeps_the_logs_off_the_vm_before_the_restore(tmp_path):
    """FINDING 9 (16/11): the snapshot restore took the logs of the failed try with the disk."""
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False)
    w.paths["evidence"] = w.inst.paths["evidence"] = str(tmp_path / "share" / "logs" / "friday" / "ota")
    w.logs = "schema version 24; run openclaw doctor --fix\n"
    seen = {}
    rollback = w.snaps.rollback

    def check_then_rollback(*a, **kw):
        seen["dirs"] = os.listdir(w.paths["evidence"])
        return rollback(*a, **kw)
    w.snaps.rollback = check_then_rollback
    w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert len(seen["dirs"]) == 1 and seen["dirs"][0].startswith("v0.3.0-")
    d = Path(w.paths["evidence"]) / seen["dirs"][0]
    assert "doctor --fix" in (d / "docker-friday.log").read_text()
    assert "health" in (d / "run.json").read_text()


def test_container_waits_longer_than_a_light_component_for_health(tmp_path):
    # OpenClaw migrates its databases on the first start of a new version (2026.11.3: 69 s on the VM), so the
    # container switch gets CONTAINER_HEALTH_TIMEOUT_S, not the 180 s of a light component.
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False)
    start, http = w.now, w.http

    def late(method, url, token="", timeout=10):
        if method == "GET" and w.now - start > HEALTH_TIMEOUT_S + 60:
            w.ready = True
        return http(method, url, token, timeout)
    w.inst._http = late
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "installed"
    assert CONTAINER_HEALTH_TIMEOUT_S >= 600


@pytest.mark.parametrize("changed", [
    [], ["satellite/program/maestro.py", "custom_components/friday/manifest.json"], ["agents/server/a.py"],
    ["agents/common/b.py"], ["scripts/vault.py"], ["vault/manifest.json"], ["agents/satellite/c.py"], Exception,
])
def test_package_gate_never_disagrees_with_the_installer(tmp_path, changed):
    """26/11 (v0.4.6): the installer kept the agent, the package gate called it too old, and MK1 got nothing. The
    gate accepts an older-labelled agent exactly when the installer would leave it in place."""
    w = World(tmp_path, changed=changed)
    kept = "server-agent" not in w.inst.plan(NEW, MANIFEST)
    info = gh.ReleaseInfo(release=ch.Release("v0.3.0", NEW, 0.0, "green", True), notes="", url="")

    class GateRepo(Repo):
        def manifest(self, sha):
            return MANIFEST

    w.store.set_releases({"v0.3.0": info})
    orch = orc.Orchestrator(w.store, None, None, GateRepo(changed), vault=None, notifier=None,
                            root=str(tmp_path / "o"), own_version=lambda: "v0.1.0", own_sha=lambda: OLD)
    assert orch._agent_matches("v0.3.0", NEW) is kept


def test_changed_paths_lists_both_sides_of_a_rename(tmp_path):
    """With rename detection `git diff --name-only` prints only the new path: a file moved out of the agent would
    look like no change to it."""
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"a.py\n", b"")

    vm.VmRepo(str(tmp_path), run=run).changed_paths(OLD, NEW)
    assert "--no-renames" in seen[0]


# ---- preflight: a heavy install that could not be undone is held before it starts (spec 2026-12-02 §3.2)
BLOCKED = {"result": "blocked", "stage": "preflight", "error": "snapshot_unsupported", "missing": [], "tag": "v0.3.0"}


class CountingSnaps:
    def __init__(self, value):
        self.value, self.n = value, 0

    def readiness(self):
        self.n += 1
        return self.value


def test_heavy_install_blocked_when_snapshot_impossible(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(False, "snapshot_unsupported")
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out == BLOCKED
    assert w.installs() == [] and w.snaps.calls == []


def test_blocked_names_the_missing_privileges(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(False, "missing_privileges", ("VM.PowerMgmt",))
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "blocked" and out["missing"] == ["VM.PowerMgmt"]


def test_light_install_ignores_readiness(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py"])
    w.snaps.readiness_value = prx.Readiness(False, "snapshot_unsupported")
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"


def test_unknown_readiness_does_not_block(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(None, "unreachable")
    assert w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "installed"


def test_blocked_counts_no_attempt_and_notifies_once(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED] * 3)
    for _ in range(3):
        w.orch.poll()
    assert not w.store.data["server_ota"].get("attempts")
    assert len(w.orch.installer.calls) == 3
    assert len(w.pushed) == 1 and "v0.3.0" in w.pushed[0] and "desfeita" in w.pushed[0]


def test_blocked_notifies_again_after_the_gate_was_passed(tmp_path):
    fail = {"result": "failed", "component": "container", "stage": "health", "error": "x"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED, fail, BLOCKED])
    for _ in range(3):
        w.orch.poll()
        w.now += 90000
    assert len([m for m in w.pushed if "desfeita" in m]) == 2


def test_recovery_seen_by_the_probe_rearms_the_notification(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED, BLOCKED])
    w.orch.poll()
    w.orch.installer.snapshots = CountingSnaps(prx.Readiness(True))
    w.orch.snapshot_readiness(max_age_s=0)
    w.orch.poll()
    assert len(w.pushed) == 2


def test_manual_press_while_blocked_is_consumed_and_counts_nothing(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED])
    w.orch.install_server()
    w.orch.poll()
    so = w.store.data["server_ota"]
    assert w.orch.installer.calls == [("v0.3.0", True)]
    assert so["install_requested"] is False and not so.get("attempts")


def test_snapshot_readiness_is_cached_and_none_without_a_client(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")])
    assert w.orch.snapshot_readiness() is None
    snaps = CountingSnaps(prx.Readiness(True))
    w.orch.installer.snapshots = snaps
    assert w.orch.snapshot_readiness().ok is True
    w.orch.snapshot_readiness()
    assert snaps.n == 1
    w.now += 301
    w.orch.snapshot_readiness()
    assert snaps.n == 2
    w.orch.snapshot_readiness(max_age_s=0)
    assert snaps.n == 3


# ---- first-failure notification of a heavy server update (spec 2026-12-02 §3.3)
HEAVY_FAIL = {"result": "failed", "component": "container", "stage": "snapshot", "error": "proxmox task failed",
              "heavy": True}


def test_failure_results_carry_the_heavy_flag(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], snapshots=False)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "failed" and out["heavy"] is True
    (tmp_path / "b").mkdir()
    w2 = World(tmp_path / "b", changed=["voice_gateway/bot.py"], fail_install=("voice-gateway",))
    out2 = w2.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out2["result"] in ("failed", "rolled_back") and out2["heavy"] is False


def test_first_heavy_failure_notifies_once(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, HEAVY_FAIL])
    w.orch.poll()
    w.now += 90000
    w.orch.poll()
    assert len(w.pushed) == 1 and "v0.3.0" in w.pushed[0] and "snapshot" in w.pushed[0] and "de novo" in w.pushed[0]


def test_another_stage_notifies_again(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, {**HEAVY_FAIL, "stage": "health"}])
    w.orch.poll()
    w.now += 90000
    w.orch.poll()
    assert len(w.pushed) == 2


def test_light_failure_is_silent(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{**HEAVY_FAIL, "heavy": False}])
    w.orch.poll()
    assert w.pushed == []


def test_rolled_back_heavy_notifies(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{**HEAVY_FAIL, "result": "rolled_back", "stage": "health"}])
    w.orch.poll()
    assert len(w.pushed) == 1


def test_the_exhausting_failure_sends_only_the_exhausted_message(tmp_path):
    b = {**HEAVY_FAIL, "stage": "health"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL] * 4 + [b])
    for _ in range(5):
        w.now += 90000
        w.orch.poll()
    assert len(w.pushed) == 2 and "5 tentativas" in w.pushed[1] and "5 tentativas" not in w.pushed[0]


def test_failure_with_auto_install_off_says_waiting_for_you(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL])
    w.orch.set_auto(False)
    w.orch.install_server()
    w.orch.poll()
    assert len(w.pushed) == 1 and "aguarda você" in w.pushed[0]


def test_install_clears_the_failure_marker(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, {"result": "installed", "installed": []}])
    w.orch.poll()
    assert w.store.data["server_ota"]["failure_notified"] == "v0.3.0:snapshot"
    w.now += 90000
    w.orch.poll()
    assert "failure_notified" not in w.store.data["server_ota"]


# ---- the heavy flag on every failure path after the plan is known (review G1 I1)
def _no_systemd(w):
    """The hand-off's systemd-run fails; every other command runs as in the fixture."""
    real = w.inst._run

    def run(cmd, **kw):
        if cmd[:1] == ["systemd-run"]:
            return subprocess.CompletedProcess(cmd, 1, "", "no systemd")
        return real(cmd, **kw)
    w.inst._run = run


def test_hand_off_failure_of_a_heavy_plan_carries_heavy(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "agents/server/x.py"])
    _no_systemd(w)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] in ("failed", "rolled_back") and out["heavy"] is True


def test_hand_off_failure_of_a_light_plan_carries_no_heavy(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py", "agents/server/x.py"])
    _no_systemd(w)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out["result"] in ("failed", "rolled_back") and out["heavy"] is False


def test_recover_of_a_heavy_handoff_carries_heavy(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "agents/server/x.py"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "handed_off"
    out = w.inst.recover()  # unit gone, no result file: the run is undone
    assert (out["result"], out["stage"]) == ("rolled_back", "handoff") and out["heavy"] is True


def test_absorb_of_a_heavy_agent_put_back_carries_heavy(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile", "agents/server/x.py"])
    assert w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "handed_off"
    Path(w.paths["root"], "self.json").write_text('{"tag": "v0.3.0", "result": "rolled_back", "stage": "health"}')
    out = w.inst.absorb_self_result()
    assert out["result"] == "rolled_back" and out["heavy"] is True


def test_three_blocked_polls_write_one_blocked_event(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED] * 3)
    for _ in range(3):
        w.orch.poll()
    lines = [json.loads(x) for x in Path(w.store.events_path).read_text().splitlines()]
    assert len([e for e in lines if e["event"] == "blocked"]) == 1


def test_voice_health_survives_a_corrupt_rotated_log(tmp_path):
    """07/12: NUL bytes left by a power cut made `docker logs --since` exit 1, and a healthy v0.4.12 was rolled back."""
    w = World(tmp_path)
    real = w.inst._run

    def run(cmd, **kw):
        if cmd[:2] == ["docker", "logs"] and "--tail" not in cmd:
            return subprocess.CompletedProcess(cmd, 1, "error from daemon in stream: invalid character", None)
        return real(cmd, **kw)

    w.inst._run = run
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"


def test_evidence_keeps_the_container_log_when_an_old_file_is_corrupt(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], ready=False)
    w.paths["evidence"] = w.inst.paths["evidence"] = str(tmp_path / "share" / "logs" / "friday" / "ota")
    w.logs = "schema version 24; run openclaw doctor --fix\n"
    real = w.inst._run

    def run(cmd, **kw):
        if cmd[:2] == ["docker", "logs"] and "--tail" not in cmd:
            return subprocess.CompletedProcess(cmd, 1, "error from daemon in stream", None)
        return real(cmd, **kw)

    w.inst._run = run
    w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    d = next(Path(w.paths["evidence"]).iterdir())
    assert "doctor --fix" in (d / "docker-friday.log").read_text()


@pytest.mark.parametrize("kind, shown", [(None, True), ("system", False)])
def test_the_update_entity_shows_only_an_ota_in_progress(tmp_path, kind, shown):
    w = _orch(tmp_path, [rel("v0.3.0")])
    w.store.data["server_ota"]["run"] = {"tag": "v0.3.0", "stage": "switch", **({"kind": kind} if kind else {})}
    assert w.orch.server_entity()["in_progress"] is shown


def test_an_ota_that_waits_for_the_server_goes_before_a_system_set(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{"result": "deferred", "stage": "heavy_idle"}] * 9)
    w.orch.poll()
    assert w.orch.server_waits()
    known = dict(w.orch._manifests)
    w.orch._manifests = dict.fromkeys(known)        # it cannot be installed: it would stop the System OTA for ever
    assert not w.orch.server_waits()
    w.orch._manifests = known
    w.orch.set_auto(False)
    assert not w.orch.server_waits()          # nobody asked for it: it would stop the System OTA for ever
    w.orch.install_server()
    assert w.orch.server_waits()
    w.store.data["server_ota"].update(install_requested=False, installed_tag="v0.3.0")
    w.orch.set_auto(True)
    assert not w.orch.server_waits()
    w.store.data["server_ota"].update(
        installed_tag="v0.2.0", attempts={"version": "v0.3.0", "failures": 5, "exhausted": True})
    assert not w.orch.server_waits()
