"""Satellite root helper friday-system-python (spec 2026-12-23 §8.2; plan stage 2, Task 4), run as real processes in a
fake root with a real venv, a real pip and small invented wheels; systemctl, systemd-run and vcgencmd are fake.

Every name and version is invented (openwakeword only lends its name: its feature models live outside the wheel)."""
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
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SAT = ROOT / "agents" / "satellite"
HELPER = SAT / "friday-system-python"
OTA_HELPER = SAT / "friday-ota-apply"
OLD_OTA_HELPER = Path(__file__).parent / "fixtures" / "friday-ota-apply-v0.5.1"
SET, NEXT_SET = "2027.01.06", "2027.01.13"
OLD = {"alpha-lib": "1.0", "openwakeword": "0.6.0"}
NEW = {"alpha-lib": "1.1", "openwakeword": "0.7.0", "new-tool": "2.0"}
BEFORE = {**OLD, "new-tool": None}
MODELS = ("melspectrogram.onnx", "embedding_model.onnx", "silero_vad.onnx", "melspectrogram.tflite")

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
T = os.environ["FAKE_DIR"]
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(T + "/calls.log", "a") as f:
    f.write(json.dumps({"cmd": name, "args": args}) + "\n")
if name == "systemctl":
    if "is-active" in args and args[-1].startswith("friday-system-"):
        sys.exit(3)
elif name == "vcgencmd":
    print("throttled=0x1" if os.path.exists(T + "/low_voltage") else "throttled=0x0")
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


def wheel(folder, name, version, script=False):
    mod = name.replace("-", "_")
    info = f"{mod}-{version}.dist-info"
    files = {f"{mod}/__init__.py": f"VERSION = {version!r}\n\ndef main():\n    pass\n",
             f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
             f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
             f"{info}/entry_points.txt": f"[console_scripts]\n{name} = {mod}:main\n"}
    if script:  # a `.data/scripts` part: pip puts the path of the venv it installs into in its first line
        files[f"{mod}-{version}.data/scripts/{name}-tool"] = "#!python\nimport sys\nprint(sys.prefix)\n"
    files[f"{info}/RECORD"] = "".join(f"{p},,\n" for p in [*files, f"{info}/RECORD"])
    path = folder / f"{mod}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as z:
        for p, text in files.items():
            z.writestr(p, text)
    return path


def site(venv):
    return next(Path(venv).glob("lib/python3*/site-packages"))


def pip(venv, *wheels):
    subprocess.run([str(Path(venv) / "bin/python"), "-I", "-m", "pip", "install", "-q", "--no-index", "--no-deps",
                    *map(str, wheels)], check=True, capture_output=True)


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    """One venv with the old libraries; each test copies it."""
    base = tmp_path_factory.mktemp("template")
    subprocess.run([sys.executable, "-m", "venv", str(base / "venv")], check=True)
    pip(base / "venv", *(wheel(base, n, v) for n, v in OLD.items()))
    models = site(base / "venv") / "openwakeword" / "resources" / "models"
    models.mkdir(parents=True)
    for n in MODELS:
        (models / n).write_text("invented " + n)
    return base / "venv"


class Health(http.server.BaseHTTPRequestHandler):
    tmp = None

    def do_GET(self):
        body = {"estado": "parada", "palavras_carregadas": ["friday"], "captura_taxa": 1.0, "captura_idade_s": 3.0}
        root, bad = Health.tmp / "root", Health.tmp / "bad_set"
        mark = next(root.glob("opt/friday/current/venv/lib/python3*/site-packages/friday-system-ota.json"), None)
        if bad.exists() and mark and json.loads(mark.read_text())["set"] == bad.read_text():
            body["palavras_carregadas"] = []
        if (Health.tmp / "status.json").exists():
            body.update(json.loads((Health.tmp / "status.json").read_text()))
        data = json.dumps(body).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def make_release(root, tag, venv):
    rel = root / "opt/friday/releases" / tag
    rel.mkdir(parents=True)
    shutil.copytree(venv, rel / "venv", symlinks=True)
    os.symlink(ROOT / "agents" / "common", rel / "agent")  # the real contract module
    return rel


def switch(root, tag):
    link = root / "opt/friday/current"
    link.unlink(missing_ok=True)
    os.symlink(f"releases/{tag}", link)


@pytest.fixture
def env(tmp_path, template):
    Health.tmp = tmp_path
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake = tmp_path / "fakebin"
    fake.mkdir()
    for name in ("systemctl", "systemd-run", "vcgencmd"):
        (fake / name).write_text(FAKE)
        (fake / name).chmod(0o755)
    root = tmp_path / "root"
    (root / "usr/local/sbin").mkdir(parents=True)
    shutil.copy(SAT / "friday-system-apply", root / "usr/local/sbin/friday-system-apply")
    rel = make_release(root, "v0.9.0", template)
    switch(root, "v0.9.0")
    (tmp_path / "dl").mkdir()
    e = {**os.environ, "FRIDAY_OTA_ROOT": str(root), "FRIDAY_OTA_FAKE_BIN": str(fake), "FAKE_DIR": str(tmp_path),
         "FRIDAY_OTA_STATUS_URL": f"http://127.0.0.1:{srv.server_port}/status",
         "FRIDAY_OTA_AGENT_PORT": str(srv.server_port), "FRIDAY_OTA_HEALTH_TIMEOUT": "2",
         "FRIDAY_OTA_AGENT_STABLE_S": "0"}
    yield {"root": root, "env": e, "tmp": tmp_path, "dl": tmp_path / "dl", "rel": rel}
    srv.shutdown()


def make_plan(env, install=NEW, number=SET, script=False, **item_fields):
    items = []
    for name, version in install.items():
        built = wheel(env["tmp"], name, version, script)
        data = built.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        (env["dl"] / f"{sha}.whl").write_bytes(data)
        items.append({"name": name, "version": version, "sha256": sha, "size": len(data),
                      "url": f"/v1/system/file/{sha}", "filename": built.name, **item_fields})
    plan = {"action": "install", "set": number, "kind": "set", "part": "python", "install": items, "remove": [],
            "reboot": False, "manual": False, "not_before": 0, "reason": "test", "latest": number, "notes": []}
    path = env["tmp"] / f"plan-{number}.json"
    path.write_text(json.dumps(plan))
    return path


def helper(env, *args, detached=False, extra=None, script=HELPER):
    e = dict(env["env"], **({"FRIDAY_SYSTEM_DETACHED": "1"} if detached else {}), **(extra or {}))
    return subprocess.run([sys.executable, str(script), *args], env=e, capture_output=True, text=True, timeout=120)


def prepare(env, **kw):
    r = helper(env, "prepare", str(make_plan(env, **kw)), str(env["dl"]))
    assert r.returncode == 0, r.stdout + r.stderr


def install(env, number=SET, **kw):
    prepare(env, number=number, **kw)
    return helper(env, "install", number, detached=True)


def state(env):
    return json.loads((env["root"] / "var/lib/friday/system-ota-python.json").read_text())


def have(venv):
    found = {p.name[:-len(".dist-info")].rsplit("-", 1)[0].replace("_", "-"): p.name[:-len(".dist-info")].rsplit("-", 1)[1]
             for p in site(venv).glob("*.dist-info")}
    return {n: found.get(n) for n in NEW}


def mark(venv):
    path = site(venv) / "friday-system-ota.json"
    return json.loads(path.read_text())["set"] if path.exists() else None


def imports(venv):
    """The venv is whole: its python runs and each library says the version of its folder."""
    r = subprocess.run([str(venv / "bin/python"), "-I", "-c", "import alpha_lib, openwakeword; "
                        "print(alpha_lib.VERSION, openwakeword.VERSION)"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def snapshot(folder):
    out = {}
    for p in sorted(Path(folder).rglob("*")):
        if p.is_symlink():
            out[str(p.relative_to(folder))] = os.readlink(p)
        elif p.is_file():
            out[str(p.relative_to(folder))] = (p.stat().st_ino, p.stat().st_mtime_ns,
                                               hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def calls(env, cmd):
    p = env["tmp"] / "calls.log"
    lines = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    return [c["args"] for c in lines if c["cmd"] == cmd]


def restarts(env):
    return [a for a in calls(env, "systemctl") if a[:1] == ["restart"]]


# ------------------------------------------------------------------------------------------- prepare
def test_prepare_copies_with_hard_links_and_changes_nothing(env):
    venv, nxt = env["rel"] / "venv", env["rel"] / "venv.next"
    before = snapshot(venv)
    prepare(env)
    # every file of the folder in use: same inode, same time of writing, same content. pip wrote into none of them
    assert snapshot(venv) == before
    assert have(venv) == BEFORE and have(nxt) == NEW and mark(nxt) == SET and mark(venv) is None
    kept = [p for p in site(nxt).rglob("*") if p.is_file() and p.parent.name.startswith("pip-")]
    assert kept and all(p.stat().st_nlink == 2 for p in kept)  # what did not change takes no room
    # a script that pip wrote runs from the name that the folder will have
    assert (nxt / "bin/alpha-lib").read_text().splitlines()[0] == f"#!{venv}/bin/python"
    assert not calls(env, "systemd-run") and not restarts(env)
    assert not list((env["root"] / "var/lib/friday/system-python").iterdir())


def test_a_script_of_the_data_part_of_a_wheel_runs_after_the_exchange(env):
    assert install(env, install={"alpha-lib": "1.1"}, script=True).returncode == 0
    venv = env["rel"] / "venv"
    tool = venv / "bin/alpha-lib-tool"
    assert tool.read_text().splitlines()[0] == f"#!{venv}/bin/python"
    r = subprocess.run([str(tool)], capture_output=True, text=True)
    assert r.stdout.strip() == str(venv), r.stderr


def fake_cp(env, body):
    path = env["tmp"] / "fakebin" / "cp"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return path


def test_a_cut_inside_prepare_leaves_a_folder_that_is_made_again(env):
    install(env)  # `venv` has a mark: the half copy may carry it
    cp = fake_cp(env, '/bin/mkdir "$3" && /bin/cp -al "$2/lib" "$3/"\nkill -9 $PPID')
    path = str(make_plan(env, install={"alpha-lib": "1.2"}, number=NEXT_SET))
    assert helper(env, "prepare", path, str(env["dl"])).returncode == -9
    nxt = env["rel"] / "venv.next"
    assert nxt.is_dir() and not (nxt / "bin").exists()
    r = helper(env, "install", NEXT_SET, detached=True)
    assert r.returncode == 2 and "set not prepared" in r.stdout, r.stdout
    cp.unlink()
    assert helper(env, "prepare", path, str(env["dl"])).returncode == 0
    assert helper(env, "install", NEXT_SET, detached=True).returncode == 0
    assert mark(env["rel"] / "venv") == NEXT_SET


def test_a_cut_inside_the_removal_of_a_folder_leaves_none_that_passes_for_a_set(env, monkeypatch):
    prepare(env)
    loader = importlib.machinery.SourceFileLoader("friday_system_python", str(HELPER))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    mod.S = type("S", (), {"read_json": staticmethod(lambda p: json.loads(Path(p).read_text()))})

    def cut(*_a, **_kw):
        raise KeyboardInterrupt

    nxt = env["rel"] / "venv.next"
    with monkeypatch.context() as m:
        m.setattr(shutil, "rmtree", cut)
        with pytest.raises(KeyboardInterrupt):
            mod.drop(str(nxt))
    assert nxt.is_dir() and mark(nxt) is None
    r = helper(env, "install", SET, detached=True)
    assert r.returncode == 2 and "set not prepared" in r.stdout, r.stdout
    prepare(env)
    assert mark(nxt) == SET


def test_a_second_set_leaves_the_mark_of_the_first_alone(env):
    install(env)
    prepare(env, install={"alpha-lib": "1.2"}, number=NEXT_SET)
    assert mark(env["rel"] / "venv") == SET and mark(env["rel"] / "venv.next") == NEXT_SET


@pytest.mark.parametrize("field,value,why", [
    ("sha256", "0" * 64, "alpha-lib"),
    ("filename", "other_lib-1.1-py3-none-any.whl", "alpha-lib"),
    ("filename", "alpha_lib-9.9-py3-none-any.whl", "alpha-lib"),
    # the contract of the release refuses these before the helper looks
    ("filename", "../alpha_lib-1.1-py3-none-any.whl", "bad plan (filename)"),
    ("filename", "alpha_lib-1.1-" + "x" * 200 + ".whl", "bad plan (filename)"),
    ("filename", None, "bad plan (filename)")])
def test_a_wrong_hash_is_refused(env, field, value, why):
    path = make_plan(env, install={"alpha-lib": "1.1"})
    plan = json.loads(path.read_text())
    item = plan["install"][0]
    if field == "sha256":  # the file under that name has other bytes
        shutil.copy(env["dl"] / f"{item['sha256']}.whl", env["dl"] / f"{value}.whl")
        item["url"] = f"/v1/system/file/{value}"
    item[field] = value
    path.write_text(json.dumps(plan))
    r = helper(env, "prepare", str(path), str(env["dl"]))
    assert r.returncode == 2 and f"refused at args: {why}" in r.stdout, r.stdout
    assert not (env["rel"] / "venv.next").exists() and have(env["rel"] / "venv") == BEFORE


def test_a_wheel_that_pip_refuses_leaves_no_prepared_folder(env):
    path = make_plan(env, install={"alpha-lib": "1.1"})
    plan = json.loads(path.read_text())
    data = b"not a wheel"
    sha = hashlib.sha256(data).hexdigest()
    (env["dl"] / f"{sha}.whl").write_bytes(data)
    plan["install"][0].update(sha256=sha, size=len(data), url=f"/v1/system/file/{sha}")
    path.write_text(json.dumps(plan))
    r = helper(env, "prepare", str(path), str(env["dl"]))
    assert r.returncode == 2 and "refused at pip" in r.stdout, r.stdout
    assert not (env["rel"] / "venv.next").exists()


def test_without_the_packages_helper_it_refuses(env):
    (env["root"] / "usr/local/sbin/friday-system-apply").unlink()
    r = helper(env, "recover")
    assert r.returncode == 2 and "refused at check: friday-system-apply cannot be loaded" in r.stdout


# ------------------------------------------------------------------------------------------- install and go back
def test_install_exchanges_and_restarts(env):
    r = install(env)
    assert r.returncode == 0, r.stdout + r.stderr
    venv, back = env["rel"] / "venv", env["rel"] / "venv.back"
    s = state(env)
    assert (s["state"], s["set"], s["previous"], s["error"]) == ("installed", SET, None, "")
    assert s["release"] == str(env["rel"]) and s["last"]["release"] == str(env["rel"]) and s["last"]["set"] == SET
    assert have(venv) == NEW and imports(venv) == ["1.1", "0.7.0"]
    assert have(back) == BEFORE and not (env["rel"] / "venv.next").exists()
    assert restarts(env) == [["restart", "friday-satelite", "friday-satellite-agent"]]
    assert not (env["root"] / "usr/local/sbin/__pycache__").exists()


def test_the_mark_names_the_set(env):
    install(env)
    assert mark(env["rel"] / "venv") == SET and mark(env["rel"] / "venv.back") is None
    r = helper(env, "install", SET)
    assert r.returncode == 0 and "already installed" in r.stdout and len(restarts(env)) == 1


def test_install_detaches_and_the_caller_returns_at_once(env):
    prepare(env)
    r = helper(env, "install", SET)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls(env, "systemd-run")[0][:4] == ["--unit", "friday-system-python", "--collect", "--no-block"]
    for _ in range(400):
        p = env["root"] / "var/lib/friday/system-ota-python.json"
        if p.exists() and state(env)["state"] != "installing":
            break
        time.sleep(0.05)
    assert state(env)["state"] == "installed", (env["tmp"] / "detached.log").read_text()


def test_the_feature_models_of_openwakeword_stay(env):
    install(env)
    models = site(env["rel"] / "venv") / "openwakeword" / "resources" / "models"
    assert {p.name: p.read_text() for p in models.iterdir()} == {n: "invented " + n for n in MODELS}


def test_a_failed_health_goes_back_with_no_network(env):
    (env["tmp"] / "bad_set").write_text(SET)
    env["env"]["http_proxy"] = env["env"]["https_proxy"] = "http://127.0.0.1:1"
    env["env"]["no_proxy"] = "127.0.0.1"
    prepare(env)
    shutil.rmtree(env["dl"])  # the way back reads nothing that was downloaded
    r = helper(env, "install", SET, detached=True)
    assert r.returncode == 2, r.stdout
    s = state(env)
    assert (s["state"], s["error"]) == ("went_back", "no wake word loaded")
    assert have(env["rel"] / "venv") == BEFORE and imports(env["rel"] / "venv") == ["1.0", "0.6.0"]
    assert mark(env["rel"] / "venv.next") == SET and not (env["rel"] / "venv.back").exists()
    assert len(restarts(env)) == 2 and not s.get("last")


def test_go_back_exchanges_again(env):
    install(env)
    prepare(env, install={"alpha-lib": "1.2"}, number=NEXT_SET)  # something waits: it is in the way of the exchange
    r = helper(env, "go-back", detached=True)
    assert r.returncode == 0, r.stdout + r.stderr
    s = state(env)
    assert (s["state"], s["set"], s["error"]) == ("went_back", SET, "go-back")
    assert not s.get("last") and have(env["rel"] / "venv") == BEFORE and mark(env["rel"] / "venv.next") == SET
    r = helper(env, "go-back", detached=True)
    assert r.returncode == 2 and "refused at check" in r.stdout and have(env["rel"] / "venv") == BEFORE


@pytest.mark.parametrize("how,why", [("status.json", "no wake word loaded"), ("low_voltage", "low voltage"),
                                     ("space", "no space"), ("prepared", "set not prepared"),
                                     ("packages", "an installation is pending")])
def test_no_space_refuses_before_the_first_change(env, how, why):
    prepare(env)
    extra = {}
    if how == "status.json":
        (env["tmp"] / how).write_text(json.dumps({"palavras_carregadas": []}))
    elif how == "low_voltage":
        (env["tmp"] / how).touch()
    elif how == "space":
        extra = {"FRIDAY_SYSTEM_FREE_BYTES": "1000"}
    elif how == "prepared":
        (site(env["rel"] / "venv.next") / "friday-system-ota.json").unlink()
    else:
        (env["root"] / "var/lib/friday").mkdir(parents=True, exist_ok=True)
        (env["root"] / "var/lib/friday/system-ota.json").write_text(json.dumps({"state": "installing"}))
    r = helper(env, "install", SET, detached=True, extra=extra)
    assert r.returncode == 2, r.stdout
    assert (state(env)["state"], state(env)["error"]) == ("refused", why)
    assert have(env["rel"] / "venv") == BEFORE and not restarts(env)


def test_no_space_refuses_the_preparation(env):
    r = helper(env, "prepare", str(make_plan(env)), str(env["dl"]), extra={"FRIDAY_SYSTEM_FREE_BYTES": "1000"})
    assert r.returncode == 2 and "refused at check: no space" in r.stdout
    assert not (env["rel"] / "venv.next").exists()


def test_it_waits_for_the_lock_of_the_other_updates(env):
    install(env)
    prepare(env, install={"alpha-lib": "1.2"}, number=NEXT_SET)
    lock = open(env["root"] / "run/friday-update.lock", "a")  # noqa: SIM115
    fcntl.flock(lock, fcntl.LOCK_EX)
    for args in (["prepare", str(make_plan(env)), str(env["dl"])], ["install", NEXT_SET], ["go-back"]):
        r = helper(env, *args)
        assert r.returncode == 2 and "refused at lock" in r.stdout, r.stdout
    assert mark(env["rel"] / "venv") == SET and state(env)["state"] == "installed"
    path = env["root"] / "var/lib/friday/system-ota-python.json"
    path.write_text(json.dumps(dict(state(env), state="installing", step="health")))
    child = subprocess.Popen([sys.executable, str(HELPER), "recover"], env={**env["env"], "FRIDAY_SYSTEM_DETACHED": "1"},
                             stdout=subprocess.DEVNULL)
    try:
        time.sleep(1)
        assert child.poll() is None
    finally:
        lock.close()
    assert child.wait(timeout=60) == 0


@pytest.mark.parametrize("st", [None, "installed", "refused", "went_back"])
def test_recover_with_nothing_pending_does_nothing(env, st):
    if st:
        (env["root"] / "var/lib/friday").mkdir(parents=True)
        (env["root"] / "var/lib/friday/system-ota-python.json").write_text(json.dumps({"state": st}))
    assert helper(env, "recover").returncode == 0
    assert not calls(env, "systemctl") and not calls(env, "systemd-run")


# ------------------------------------------------------------------------------------------- power cuts
STEPS = ["check", "swap", "restart", "health", "return", "return_restart", "return_health"]


def cut_at(env, step):
    if step.startswith("return"):
        (env["tmp"] / "bad_set").write_text(SET)
    prepare(env)
    r = helper(env, "install", SET, detached=True, extra={"FRIDAY_SYSTEM_CUT": step})
    assert r.returncode == 99, f"the step {step} was never reached: {r.stdout}{r.stderr}"
    assert (state(env)["state"], state(env)["step"]) == ("installing", step)


def one_whole_set(env, expected):
    venv = env["rel"] / "venv"
    assert state(env)["state"] == expected, state(env)
    assert have(venv) == (NEW if expected == "installed" else BEFORE)
    assert imports(venv) == (["1.1", "0.7.0"] if expected == "installed" else ["1.0", "0.6.0"])
    assert mark(venv) == (SET if expected == "installed" else None)


@pytest.mark.parametrize("step,end", [("check", "refused"), ("swap", "refused"), ("restart", "installed"),
                                      ("health", "installed"), ("return", "went_back"),
                                      ("return_restart", "went_back"), ("return_health", "went_back")])
def test_a_power_cut_at_each_step_leaves_a_venv(env, step, end):
    cut_at(env, step)
    imports(env["rel"] / "venv")  # what the start finds, before recover
    r = helper(env, "recover", detached=True)
    assert r.returncode in (0, 2), r.stdout + r.stderr
    one_whole_set(env, end)


@pytest.mark.parametrize("renamed", [False, True])
def test_a_power_cut_right_after_the_exchange_is_finished(env, renamed):
    cut_at(env, "swap")
    rel = env["rel"]
    os.rename(rel / "venv", rel / "venv.tmp")
    os.rename(rel / "venv.next", rel / "venv")
    os.rename(rel / "venv.tmp", rel / ("venv.back" if renamed else "venv.next"))
    assert helper(env, "recover", detached=True).returncode == 0
    one_whole_set(env, "installed")
    assert have(rel / "venv.back") == BEFORE and restarts(env)


@pytest.mark.parametrize("name", ["venv.back", "venv.next"])
def test_a_power_cut_inside_the_way_back_is_finished(env, name):
    cut_at(env, "return")
    rel = env["rel"]
    os.rename(rel / "venv", rel / "venv.tmp")
    os.rename(rel / "venv.back", rel / "venv")
    os.rename(rel / "venv.tmp", rel / name)  # exchanged; the folder of the set renamed or not
    helper(env, "recover", detached=True)
    one_whole_set(env, "went_back")
    assert mark(rel / "venv.next") == SET


def test_a_health_check_cut_again_and_again_ends(env):
    cut_at(env, "health")  # first check of the set
    for step in ("health", "return_health", "return_health"):  # second one, then both checks of the way back
        assert helper(env, "recover", detached=True, extra={"FRIDAY_SYSTEM_CUT": step}).returncode == 99
    assert helper(env, "recover", detached=True).returncode == 2
    s = state(env)
    assert (s["state"], s["error"], s["checks"], s["return_checks"]) == ("failed", "the health check never ended", 2, 2)
    assert have(env["rel"] / "venv") == BEFORE


def test_a_failed_set_is_seen_by_the_light_and_looked_at_again(env):
    (env["tmp"] / "bad_set").write_text(SET)
    (env["tmp"] / "status.json").write_text("{}")
    prepare(env)
    helper(env, "install", SET, detached=True, extra={"FRIDAY_SYSTEM_CUT": "return"})
    (env["tmp"] / "status.json").write_text(json.dumps({"palavras_carregadas": []}))  # broken after the way back too
    helper(env, "recover", detached=True)
    light = ["start", "--no-block", "friday-error-light.service"]
    assert state(env)["state"] == "failed" and light in calls(env, "systemctl")
    r = helper(env, "prepare", str(make_plan(env)), str(env["dl"]))
    assert r.returncode == 2 and "failed" in r.stdout
    (env["tmp"] / "status.json").write_text("{}")
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env)["state"] == "went_back" and have(env["rel"] / "venv") == BEFORE


def test_a_failed_set_that_changed_no_version_is_cleared_by_a_healthy_start(env):
    (env["tmp"] / "bad_set").write_text(SET)
    prepare(env, install=OLD)
    helper(env, "install", SET, detached=True, extra={"FRIDAY_SYSTEM_CUT": "return"})
    (env["tmp"] / "status.json").write_text(json.dumps({"palavras_carregadas": []}))
    helper(env, "recover", detached=True)
    assert state(env)["state"] == "failed" and state(env)["before"] == {}
    helper(env, "recover", detached=True)  # still sick
    assert state(env)["state"] == "failed"
    (env["tmp"] / "status.json").write_text("{}")
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env)["state"] == "went_back"


@pytest.mark.parametrize("detached", [False, True])
def test_install_after_a_failure_is_refused_even_for_the_set_in_use(env, detached):
    install(env)
    path = env["root"] / "var/lib/friday/system-ota-python.json"
    path.write_text(json.dumps(dict(state(env), state="failed")))
    r = helper(env, "install", SET, detached=detached)
    assert r.returncode == 2 and "failed" in r.stdout and "already installed" not in r.stdout, r.stdout
    assert state(env)["state"] == "failed"


# ------------------------------------------------------------------------------------------- beside the OTA
def stage(env, tag, lock, wheels=()):
    """The real `stage` of friday-ota-apply, on a release of its own."""
    root = env["root"]
    src = env["tmp"] / f"src-{tag}"
    for name in ("program", "agent/friday_satellite_agent"):
        (src / name).mkdir(parents=True, exist_ok=True)  # a release may be staged twice
    shutil.copytree(ROOT / "agents/common/friday_agent_core", src / "agent/friday_agent_core", dirs_exist_ok=True)
    (src / "program/friday_satelite.py").touch()
    (src / "agent/friday_satellite_agent/__main__.py").touch()
    (src / "program/requirements.lock").write_text("".join(f"{n}=={v}\n" for n, v in wheels))
    (src / "agent/requirements.lock").write_text("")
    (src / "manifest.json").write_text(json.dumps({"tag": tag, "sha": tag, "lock_sha256": lock}))
    downloads = root / "var/lib/friday/ota/downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    with tarfile.open(downloads / f"{tag}.tar.gz", "w:gz") as t:
        t.add(src, arcname=".")
    args = ["stage", str(downloads / f"{tag}.tar.gz"), tag]
    if wheels:
        with tarfile.open(downloads / f"{tag}-wheels.tar.gz", "w:gz") as t:
            for n, v in wheels:
                built = wheel(env["tmp"], n, v)
                t.add(built, arcname=built.name)
        args += ["--wheels", str(downloads / f"{tag}-wheels.tar.gz")]
    r = helper(env, *args, script=OTA_HELPER)
    assert r.returncode == 0, r.stdout + r.stderr
    return root / "opt/friday/releases" / tag


def test_an_ota_with_the_same_lock_keeps_the_mark(env):
    (env["rel"] / "manifest.json").write_text(json.dumps({"lock_sha256": "one"}))
    install(env)
    new = stage(env, "v0.9.1", "one")
    assert mark(new / "venv") == SET and have(new / "venv") == NEW
    switch(env["root"], "v0.9.1")
    # no bin/pip in this venv; the next set installs all the same, and only in this release
    assert not (new / "venv/bin/pip").exists()
    before = snapshot(env["rel"] / "venv")
    assert install(env, number=NEXT_SET, install={"alpha-lib": "1.2"}).returncode == 0
    assert mark(new / "venv") == NEXT_SET and snapshot(env["rel"] / "venv") == before


def test_an_ota_with_a_new_lock_has_no_mark(env):
    install(env)
    new = stage(env, "v0.9.1", "two", wheels=(("alpha-lib", "1.0"),))
    assert mark(new / "venv") is None
    switch(env["root"], "v0.9.1")
    # the same set comes again, although the state file calls it installed
    r = helper(env, "install", SET, detached=True)
    assert r.returncode == 2 and "set not prepared" in r.stdout


@pytest.mark.parametrize("lock", ["one", "two"])
def test_after_an_ota_there_is_no_way_back(env, lock):
    (env["rel"] / "manifest.json").write_text(json.dumps({"lock_sha256": "one"}))
    install(env)
    new = stage(env, "v0.9.1", lock, wheels=() if lock == "one" else (("alpha-lib", "1.0"),))
    switch(env["root"], "v0.9.1")
    before = snapshot(new), snapshot(env["rel"])
    r = helper(env, "go-back", detached=True)
    assert r.returncode == 2 and "refused at check: the way back is not there" in r.stdout, r.stdout
    assert (snapshot(new), snapshot(env["rel"])) == before and len(restarts(env)) == 1



def with_lock(env, lock="one"):
    (env["rel"] / "manifest.json").write_text(json.dumps({"lock_sha256": lock}))


def activate(env, tag="v0.9.1"):
    return helper(env, "activate", tag, script=OTA_HELPER, extra={"FRIDAY_OTA_DETACHED": "1"})


def ota_state(env):
    return json.loads((env["root"] / "var/lib/friday/ota.json").read_text())


def test_a_release_staged_during_a_proof_that_went_back_gets_the_libraries_of_today(env):
    with_lock(env)
    cut_at(env, "health")
    new = stage(env, "v0.9.1", "one")
    assert mark(new / "venv") == SET
    (env["tmp"] / "bad_set").write_text(SET)
    helper(env, "recover", detached=True)
    assert state(env)["state"] == "went_back"
    before = snapshot(env["rel"])
    r = activate(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert have(new / "venv") == BEFORE and mark(new / "venv") is None and imports(new / "venv") == ["1.0", "0.6.0"]
    assert (new / ".complete").exists() and ota_state(env)["state"] == "installed"
    assert snapshot(env["rel"]) == before  # the running release is only read


@pytest.mark.parametrize("first", [False, True])
def test_a_release_staged_before_a_set_gets_the_set(env, first):
    with_lock(env)
    if not first:  # the staged copy has the mark of the set before
        install(env)
    new = stage(env, "v0.9.1", "one")
    install(env, number=NEXT_SET, install={"alpha-lib": "1.2", "openwakeword": "0.7.0"})
    r = activate(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert mark(new / "venv") == NEXT_SET and have(new / "venv")["alpha-lib"] == "1.2"
    models = site(new / "venv") / "openwakeword" / "resources" / "models"
    assert sorted(p.name for p in models.iterdir()) == sorted(MODELS)
    assert not (new / "venv.back").exists()


@pytest.mark.parametrize("lock", ["one", "two"])
def test_activate_keeps_a_staged_copy_with_the_same_mark_or_of_another_lock(env, lock):
    with_lock(env)
    install(env)
    new = stage(env, "v0.9.1", lock, wheels=() if lock == "one" else (("alpha-lib", "1.0"),))
    before = snapshot(new / "venv")
    r = activate(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert snapshot(new / "venv") == before


def test_a_cut_while_the_libraries_are_copied_again_leaves_a_release_that_is_not_staged(env):
    with_lock(env)
    new = stage(env, "v0.9.1", "one")
    install(env)
    cp = fake_cp(env, "kill -9 $PPID")
    before = snapshot(env["rel"])
    assert activate(env).returncode == -9
    assert not (new / ".complete").exists() and os.readlink(env["root"] / "opt/friday/current") == "releases/v0.9.0"
    assert snapshot(env["rel"]) == before
    cp.unlink()
    # "args" is what makes the agent forget its stage and ask for it again
    r = activate(env)
    assert r.returncode == 2 and "refused at args: release not staged" in r.stdout, r.stdout
    stage(env, "v0.9.1", "one")
    assert activate(env).returncode == 0 and mark(new / "venv") == SET


def test_a_copy_that_fails_is_reported_and_nothing_switches(env):
    with_lock(env)
    new = stage(env, "v0.9.1", "one")
    install(env)
    fake_cp(env, "exit 1")
    r = activate(env)
    assert r.returncode == 2, r.stdout
    s = ota_state(env)
    assert (s["state"], s["stage"], s["tag"], s["previous"]) == ("failed", "args", "v0.9.1", "v0.9.0")
    assert "hardlink copy failed" in s["error"]
    assert not (new / ".complete").exists() and os.readlink(env["root"] / "opt/friday/current") == "releases/v0.9.0"


def test_a_full_card_does_not_lose_the_result_of_a_copy_that_failed(env):
    with_lock(env)
    stage(env, "v0.9.1", "one")
    install(env)
    fake_cp(env, "exit 1")
    (env["root"] / "var/lib/friday/ota.json.tmp").mkdir()  # the state cannot be written
    r = activate(env)
    assert r.returncode == 2 and "state not written" in r.stdout, r.stdout


def test_a_rollback_to_a_release_that_a_cut_left_half_copied_is_refused(env):
    with_lock(env)
    (env["rel"] / ".complete").touch()  # as `stage`, migration 0001 and the image build leave every release
    stage(env, "v0.9.1", "one")
    assert activate(env).returncode == 0
    install(env)
    fake_cp(env, "kill -9 $PPID")
    assert activate(env, "v0.9.0").returncode == -9  # by hand, back to the previous one: its libraries are old
    for detached in ({}, {"FRIDAY_OTA_DETACHED": "1"}):
        r = helper(env, "rollback", script=OTA_HELPER, extra=detached)
        assert r.returncode == 2 and "refused at rollback: no previous release" in r.stdout, r.stdout
    assert os.readlink(env["root"] / "opt/friday/current") == "releases/v0.9.1"


@pytest.mark.parametrize("part", ["system-ota.json", "system-ota-python.json"])
def test_the_ota_waits_for_a_pending_python_installation(env, part):
    (env["root"] / "var/lib/friday").mkdir(parents=True)
    (env["root"] / "var/lib/friday" / part).write_text(json.dumps({"state": "installing"}))
    (env["root"] / "opt/friday/releases/v0.9.1").mkdir()
    (env["root"] / "opt/friday/releases/v0.9.1/.complete").touch()
    r = helper(env, "activate", "v0.9.1", script=OTA_HELPER)
    assert r.returncode == 2 and "a system installation is pending" in r.stdout, r.stdout


@pytest.mark.parametrize("step", ["health", "swap"])
def test_a_helper_of_stage_1_that_came_back_still_works_with_it(env, step):
    """The helper of an older release does not know this state file and activates over a pending installation. The
    release that was changed gets its old libraries back."""
    cut_at(env, step)
    pending_release = env["rel"]
    new = env["root"] / "opt/friday/releases/v0.9.1"
    (new / "agent").mkdir(parents=True)
    shutil.copytree(ROOT / "agents/common/friday_agent_core", new / "agent/friday_agent_core")
    (new / "manifest.json").write_text(json.dumps({"tag": "v0.9.1"}))
    (new / ".complete").touch()
    r = helper(env, "activate", "v0.9.1", script=OLD_OTA_HELPER, extra={"FRIDAY_OTA_DETACHED": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert helper(env, "recover", detached=True).returncode == 0
    assert state(env)["state"] == "went_back" and state(env)["error"] == "another release runs"
    assert have(pending_release / "venv") == BEFORE


def test_the_new_files_reach_a_satellite_and_an_image():
    release = json.loads((ROOT / "ota/release.json").read_text())["package"]["satellite"]
    assert "agents/satellite/friday-system-python" in release["paths"]
    assert "agents/satellite/friday-system-python" in release["system"]
    for name in ("customize-chroot.sh", "verify_image.sh"):
        assert "friday-system-python" in (ROOT / "satellite/image" / name).read_text()
    assert "/usr/local/sbin/friday-system-python" in (SAT / "sudoers.friday-satellite-agent").read_text()
    unit = (SAT / "friday-system-recover.service").read_text()
    assert "ExecStart=-/usr/local/sbin/friday-system-python recover" in unit
    # a failure of the first one does not skip the second
    assert "ExecStart=-/usr/local/sbin/friday-system-apply recover" in unit


def test_the_new_ota_helper_puts_the_file_that_an_older_one_left(env):
    rel = env["rel"]
    (rel / "system").mkdir()
    shutil.copy(HELPER, rel / "system/friday-system-python")
    (env["root"] / "var/lib/friday").mkdir(parents=True)
    (env["root"] / "var/lib/friday/ota.json").write_text(json.dumps({"tag": "v0.9.0", "state": "installed"}))
    assert helper(env, "prune", script=OTA_HELPER).returncode == 0
    dest = env["root"] / "usr/local/sbin/friday-system-python"
    assert dest.read_bytes() == HELPER.read_bytes() and dest.stat().st_mode & 0o777 == 0o755
