"""The tests of a Python set on the VM (spec 2026-12-23 §6). Docker is false: it reads what a step would get (the
libraries of the folder that is mounted, the tests or the clips) and answers like the real container."""
import contextlib
import importlib
import io
import json
import logging
import math
import os
import pickle
import subprocess
import sys
import tarfile
import time
from types import SimpleNamespace

import numpy as np
import pytest

from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import python_tests as pt

OLD = {"lib-one": "1.0", "lib-two": "1.0"}
NEW = {"lib-one": "2.0", "lib-two": "2.0"}
CLIP = "clip-{}.wav"
BAD = "t.py::T::a"
GB = 1024 ** 3
PASSES = "def test_ok():\n    pass\n"
LIBS = """
import json, logging, os, unittest
with open(os.path.join(os.environ["PYTHONPATH"].split(":")[0], "libs.json")) as f:
    TWO = json.load(f)["lib-two"]
"""


class Snap:
    def __init__(self, packages=OLD, python="3.13"):
        self.packages, self.python = dict(packages), python


def wheel(name, version):
    return f"{name.replace('-', '_')}-{version}-py3-none-any.whl"


def record(changes=NEW, depends=None):
    return {"number": "2026.01.05", "depends": depends or {n: [] for n in changes},
            "changes": [{"name": n, "old": "1.0", "new": v} for n, v in changes.items()]}


def args_of(cmd, flag):
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == flag]


class Docker:
    def __init__(self):
        self.steps, self.commands, self.finished = [], [], []
        self.broken = lambda libs, suite, release: []       # failed test ids
        self.skipped = lambda libs, suite, release: []
        self.score = lambda libs, word, clip: 0.3           # None: no score of this clip
        self.engine = lambda libs: "litert"                 # what the program of the satellite took for the features
        self.end = lambda what, libs: None                  # how a container ends without a word: a code, or "slow"
        self.pip = lambda libs: ""                          # what pip says when it fails
        self.label = ""
        self.left = False                                   # the container of an agent that was killed
        self.real = False                                   # pytest runs for real, on this machine

    def __call__(self, cmd, **kw):
        self.commands.append(cmd)
        done = lambda rc=0, out="", err="": subprocess.CompletedProcess(cmd, rc, out, err)   # noqa: E731
        if cmd[1:3] == ["image", "inspect"]:
            return done(0 if self.label else 1, self.label)
        if "build" in cmd:
            self.label = args_of(cmd, "--label")[0].split("=", 1)[1]
            return done()
        if cmd[1] == "rm":
            self.left = False
            return done()
        if cmd[1] == "kill":
            return done()
        if self.left:
            return done(125, "", "the name is in use")
        mounts = {inside: outside for outside, inside, *_ in (v.split(":") for v in args_of(cmd, "-v"))}
        if "pip" in cmd:
            libs = dict(a.split("==") for a in cmd if "==" in a)
            if (said := self.pip(libs)) == "slow":
                raise subprocess.TimeoutExpired(cmd, kw["timeout"])
            if said:
                return done(1, "", said)
            with open(os.path.join(mounts["/env"], "libs.json"), "w") as f:
                json.dump(libs, f)
            return done()
        with open(os.path.join(mounts["/env"], "libs.json")) as f:
            libs = json.load(f)
        what = "tests" if "pytest" in cmd else "scores"
        end = self.end(what, libs)
        if what == "tests":
            with open(os.path.join(mounts["/src"], "tag")) as f:
                release = f.read()
            suite = "program" if args_of(cmd, "-w")[0].endswith("program") else "agent"
            asked = [a for a in cmd if "::" in a]
            self.steps.append(("tests", suite, release, libs, asked))
        else:
            with open(os.path.join(mounts["/job"], "request.json")) as f:
                request = json.load(f)
            self.steps.append(("scores", libs, len(request["clips"])))
        if kw.get("stop", lambda: False)():
            raise pt.Stopped("busy")
        if end == "slow":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        self.finished.append(what)
        if end is not None:
            return done(end)
        if what == "tests" and self.real:
            return self.pytest(cmd, mounts)
        if what == "tests":
            failed, skipped = ([t for t in ids(libs, suite, release) if not asked or t in asked]
                               for ids in (self.broken, self.skipped))
            if "/out" in mounts:
                bad = {*failed, *skipped}
                with open(os.path.join(mounts["/out"], "report.json"), "w") as f:
                    json.dump({"complete": True, "collected": [], "not_passed": sorted(bad),
                               "passed": sorted({*(asked or ["t.py::T::ok"])} - bad)}, f)
            return done(1 if failed else 0, "".join(f"FAILED {t} - boom\n" for t in failed))
        out = {w["word"]: {c: got for c in request["clips"] if (got := self.score(libs, w["word"], c)) is not None}
               for w in request["words"]}
        with open(os.path.join(mounts["/job"], "out.json"), "w") as f:
            json.dump({"engine": self.engine(libs), "said": [], "scores": out}, f)
        return done()

    @staticmethod
    def pytest(cmd, mounts):
        mounts["/code"] = os.path.dirname(mounts["/code/env_report.py"])

        def here(path):
            return next((outside + path[len(inside):] for inside, outside in mounts.items()
                         if path == inside or path.startswith(inside + "/")), path)

        env = {k: ":".join(map(here, v.split(":"))) for k, v in (a.split("=", 1) for a in args_of(cmd, "-e"))}
        return subprocess.run([sys.executable, *cmd[cmd.index("-m"):]], cwd=here(args_of(cmd, "-w")[0]), text=True,
                              capture_output=True, env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", **env})

    def tests(self):
        return [s for s in self.steps if s[0] == "tests"]


class Vm:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.docker = Docker()
        self.tags = ["v1.0.0"]
        self.clips = 30
        self.thresholds = {"friday": 0.5}
        self.busy = lambda: False
        self.memory = lambda: 4 * GB
        self.rec = record()
        self.files = {"satellite/program/test_a.py": PASSES, "tests/agents/test_satellite_a.py": PASSES}
        self.set_dir = str(tmp_path / "sets" / "2026.01.05")
        os.makedirs(os.path.join(self.set_dir, "pool"))
        entries = []
        for name, version in NEW.items():
            sha = f"{name}-{version}"
            open(os.path.join(self.set_dir, "pool", sha + ".whl"), "w").close()
            entries.append({"name": name, "version": version, "sha256": sha, "filename": wheel(name, version)})
        with open(os.path.join(self.set_dir, "index.json"), "w") as f:
            json.dump({"packages": entries}, f)

    def release(self, tag):
        folder = self.root / "packages" / tag
        if not folder.exists():
            folder.mkdir(parents=True)
            (self.root / f"empty-{tag}").mkdir()
            with tarfile.open(folder / "wheels.tar.gz", "w:gz") as tar:
                for name, version in OLD.items():
                    info = tarfile.TarInfo(wheel(name, version))
                    tar.addfile(info, io.BytesIO(b""))
            with tarfile.open(folder / "satellite.tar.gz", "w:gz") as tar:
                tar.add(self.root / f"empty-{tag}", arcname="program")
            (folder / "meta.json").write_text(json.dumps(
                {"sha": tag, "satellite": {"wheels": str(folder / "wheels.tar.gz")}}))
        return str(folder)

    def source(self, sha, paths):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for path, data in {"tag": sha, **self.files}.items():
                info = tarfile.TarInfo(path)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data.encode()))
        return buf.getvalue()

    def paths(self, sat_id):
        folder = self.root / "clips" / sat_id
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(self.clips):
            (folder / CLIP.format(i)).write_bytes(b"x")
        return [str(folder / CLIP.format(i)) for i in range(self.clips)]

    def models(self, sat_id):
        out = []
        for word, threshold in self.thresholds.items():
            path = self.root / f"{sat_id}-{word}.onnx"
            path.write_bytes(word.encode())
            out.append(pt.Word(word, str(path), str(path), threshold))
        return out

    def plan(self, snap, set_dir):
        assert set_dir == self.set_dir
        return pk.Plan(install=[SimpleNamespace(name=c["name"], new=c["new"]) for c in self.rec["changes"]
                                if snap.packages.get(c["name"]) != c["new"]])

    def checker(self):
        return pt.Checker(str(self.root / "lane"), lambda: {t: self.release(t) for t in self.tags}, self.paths,
                          plan=self.plan, models=self.models, source=self.source, busy=lambda: self.busy(),
                          run=self.docker, free=lambda: (30 * GB, self.memory()))

    def check(self, rec=None, snaps=None):
        self.rec = rec = rec or record()
        return rec, self.checker().check(rec, self.set_dir, snaps or {"sat-alpha": Snap()})


@pytest.fixture
def vm(tmp_path):
    return Vm(tmp_path)


def test_each_release_in_use_is_tested(vm):
    vm.tags = ["v1.0.0", "v1.1.0"]
    _, bad = vm.check()
    assert bad == {}
    assert sorted((s[1], s[2]) for s in vm.docker.tests()) == [
        ("agent", "v1.0.0"), ("agent", "v1.1.0"), ("program", "v1.0.0"), ("program", "v1.1.0")]
    assert all(s[3] == NEW for s in vm.docker.tests())
    test = next(c for c in vm.docker.commands if "pytest" in c)
    assert all(v.endswith(":ro") for v in args_of(test, "-v") if ":/out" not in v)      # no run changes the next one
    for flag, value in (("--platform", "linux/arm64"), ("--network", "none"), ("--cpus", "1"), ("--memory", "2g"),
                        ("--cpu-shares", "128")):
        assert args_of(test, flag) == [value]


def test_the_base_image_is_built_again_only_when_its_dockerfile_changes(vm):
    vm.check()
    vm.check(record({"lib-one": "2.0"}))
    assert len([c for c in vm.docker.commands if "build" in c]) == 1
    vm.docker.label = "another"
    vm.check(record({"lib-two": "2.0"}))
    assert len([c for c in vm.docker.commands if "build" in c]) == 2


def test_no_container_starts_with_less_than_3_gb_of_memory(vm):
    """The VM has no swap: what the kernel then ends can be the voice. The steps that have an answer stay."""
    vm.memory = lambda: 3 * GB - 1
    with pytest.raises(pt.NoVerdict, match="less than 3 GB"):
        vm.check()
    assert not [c for c in vm.docker.commands if "run" in c or "build" in c]
    vm.memory = lambda: 2 * GB if "tests" in vm.docker.finished else 3 * GB      # another job began meanwhile
    with pytest.raises(pt.NoVerdict, match="less than 3 GB"):
        vm.check()
    assert vm.docker.finished == ["tests"]
    vm.memory = lambda: 3 * GB
    assert vm.check()[1] == {} and vm.docker.finished.count("tests") == 2        # the program and the agent


def test_a_difference_over_the_limit_holds_the_set(vm):
    vm.docker.score = lambda libs, word, clip: 0.3 if libs == OLD else 0.310
    assert vm.check()[1] == {}
    other = Vm(vm.root / "other")
    other.docker.score = lambda libs, word, clip: 0.3 if libs == OLD else 0.311
    assert set(other.check()[1]) == set(NEW)


def test_one_changed_decision_holds_the_set(vm):
    vm.docker.score = lambda libs, word, clip: (0.499 if libs == OLD else 0.501) if clip == CLIP.format(3) else 0.1
    rec, bad = vm.check()
    assert set(bad) == set(NEW) and "changed 1" in bad["lib-one"]


def test_a_failure_tries_each_group_alone_and_holds_only_the_bad_one(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD] if libs["lib-two"] == "2.0" else []
    _, bad = vm.check()
    assert set(bad) == {"lib-two"} and bad["lib-two"] == "program tests"


def test_the_scores_name_the_bad_group_too(vm):
    vm.docker.score = lambda libs, word, clip: 0.3 if libs["lib-one"] == "1.0" else 0.4
    assert set(vm.check()[1]) == {"lib-one"}


@pytest.mark.parametrize("today, held", [("litert", {"lib-two": "wake word engine"}), ("onnx", {})])
def test_a_set_that_loses_the_fast_engine_is_held(vm, today, held):
    """The program goes back to the slow engine by itself, with the same scores: only the processor of the satellite
    would tell."""
    vm.docker.engine = lambda libs: today if libs["lib-two"] == "1.0" else "onnx"
    assert vm.check()[1] == held


def test_the_engine_is_the_choice_of_the_newest_program_in_use(vm):
    vm.tags = ["v0.10.0", "v0.9.0"]
    seen = set()
    real = vm.docker.__call__

    def run(cmd, **kw):
        for mount in args_of(cmd, "-v"):
            if mount.endswith(":/program:ro"):
                with open(os.path.join(mount.split(":")[0], "..", "..", "tag")) as f:
                    seen.add(f.read())
        return real(cmd, **kw)

    checker = vm.checker()
    checker._run = run
    checker.check(vm.rec, vm.set_dir, {"sat-alpha": Snap()})
    assert seen == {"v0.10.0"}


def test_a_library_stays_with_what_it_needs(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD] if libs["lib-two"] == "2.0" else []
    _, bad = vm.check(record(depends={"lib-one": ["lib-two"], "lib-two": []}))
    assert set(bad) == set(NEW)


def test_the_search_runs_only_the_tests_that_failed(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD] if libs["lib-two"] == "2.0" else []
    vm.check()
    whole = [s for s in vm.docker.tests() if not s[4]]
    assert [s[1] for s in whole] == ["program", "agent"] and all(s[3] == NEW for s in whole)
    assert all(s[4] == [BAD] for s in vm.docker.tests() if s[4])


def test_more_than_six_groups_hold_all(vm):
    names = {f"lib-{i}": "2.0" for i in range(7)}
    with open(os.path.join(vm.set_dir, "index.json"), "w") as f:
        entries = []
        for name in names:
            open(os.path.join(vm.set_dir, "pool", name + ".whl"), "w").close()
            entries.append({"name": name, "version": "2.0", "sha256": name, "filename": wheel(name, "2.0")})
            open(os.path.join(vm.set_dir, "pool", name + "-old.whl"), "w").close()
            entries.append({"name": name, "version": "1.0", "sha256": name + "-old", "filename": wheel(name, "1.0")})
        json.dump({"packages": entries}, f)
    vm.docker.broken = lambda libs, suite, release: [BAD] if libs["lib-0"] == "2.0" else []
    _, bad = vm.check(record(names), {"sat-alpha": Snap({n: "1.0" for n in names})})
    assert set(bad) == set(names)
    assert not [s for s in vm.docker.tests() if sorted(s[3].values()).count("2.0") == 1]


def test_only_a_new_failure_counts(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD]
    assert vm.check()[1] == {}
    program = [s[3] for s in vm.docker.tests() if s[1] == "program"]
    assert program == [NEW] * 3 + [OLD] * 3 and all(s[4] == [BAD] for s in vm.docker.tests() if s[3] == OLD)


def test_a_new_failure_runs_alone_two_more_times(vm):
    seen = []

    def flaky(libs, suite, release):
        seen.append(libs)
        return [BAD] if suite == "program" and len(seen) == 1 else []

    vm.docker.broken = flaky
    assert vm.check()[1] == {}
    assert [(s[3], s[4]) for s in vm.docker.tests() if s[4]] == [(NEW, [BAD])]


def test_the_limit_of_memory_is_no_verdict(vm):
    vm.docker.end = lambda what, libs: 137
    with pytest.raises(pt.NoVerdict):
        vm.check()
    vm.docker.end = lambda what, libs: None
    assert vm.check()[1] == {}


def test_no_clip_and_no_score_leave_the_vm(vm, caplog):
    vm.docker.score = lambda libs, word, clip: 0.123456 if libs == OLD else 0.2
    caplog.set_level(logging.INFO)
    rec, bad = vm.check()
    assert rec["scores"] == [{"sat_id": "sat-alpha", "word": "friday", "worst": 0.076544, "changed": 0}]
    for text in (json.dumps(rec), json.dumps(bad), caplog.text):
        assert "clip-" not in text and "0.123" not in text


def test_never_together_with_an_image_build_or_an_ota(vm):
    vm.busy = lambda: True
    with pytest.raises(pt.Stopped):
        vm.check()
    assert not [c for c in vm.docker.commands if "run" in c or "build" in c]


def test_it_goes_on_later_without_losing_the_results(vm):
    vm.busy = lambda: vm.docker.finished.count("tests") == 1
    with pytest.raises(pt.Stopped):
        vm.check()
    vm.busy = lambda: False
    assert vm.check()[1] == {}
    assert [s[1] for s in vm.docker.tests()] == ["program", "agent"]


def test_many_clips_go_in_batches_so_an_installation_can_go_first(vm):
    vm.clips = 50
    vm.check()
    assert [s[2] for s in vm.docker.steps if s[0] == "scores"] == [20, 20, 10] * 2


def test_few_clips_are_told(vm):
    vm.clips = 19
    rec, bad = vm.check()
    assert bad == {} and not [s for s in vm.docker.steps if s[0] == "scores"]
    assert rec["scores"] == [{"sat_id": "sat-alpha", "not_compared": "few clips"}]


def test_a_word_without_its_model_on_the_vm_is_told(vm):
    vm.thresholds = {}
    rec, _ = vm.check()
    assert rec["scores"] == [{"sat_id": "sat-alpha", "not_compared": "no wake word model on the VM"}]


def test_a_word_of_the_satellite_without_a_model_is_told_and_the_others_are_compared(vm):
    real = vm.models
    vm.models = lambda sat_id: real(sat_id) + [pt.Word("sexta_feira", "", "", 0.0)]
    rec, _ = vm.check()
    assert rec["scores"] == [
        {"sat_id": "sat-alpha", "word": "sexta_feira", "not_compared": "no wake word model on the VM"},
        {"sat_id": "sat-alpha", "word": "friday", "worst": 0.0, "changed": 0}]


def test_libraries_that_do_not_install_are_held(vm):
    vm.docker.pip = lambda libs: ("ERROR: No matching distribution found for lib-one==2.0"
                                  if libs["lib-one"] == "2.0" else "")
    assert vm.check()[1] == {"lib-one": "does not install"}


def test_the_two_newest_folders_of_libraries_stay(vm):
    for name in NEW:
        vm.check(record({name: "2.0"}))
    vm.check(record())
    assert len(os.listdir(vm.root / "lane" / "envs")) == 2


def test_the_newest_recordings_of_a_satellite_and_never_the_context(tmp_path):
    folder = tmp_path / "sat-alpha" / "gravacoes" / "ativacoes"
    folder.mkdir(parents=True)
    assert pt.CLIPS_MAX == 60
    for i, name in enumerate(["a.wav", "barrada_b.wav", "contexto_a.wav", "c.json", "d.wav"]):
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (i, i))
    got = pt.newest_clips("sat-alpha", str(tmp_path), most=2)
    assert [os.path.basename(p) for p in got] == ["d.wav", "barrada_b.wav"]


def test_the_models_are_what_the_satellite_uploaded(tmp_path):
    slot = tmp_path / "queue" / "sat-alpha__friday"
    slot.mkdir(parents=True)
    (slot / "model.onnx").write_bytes(b"m")
    (slot / "verifier.pkl").write_bytes(b"v")
    (slot / "meta.json").write_text(json.dumps({"previous": 0.42, "words": ["friday", "sexta_feira"]}))
    (tmp_path / "results").mkdir()
    words = pt.wake_words("sat-alpha", str(tmp_path / "queue"), str(tmp_path / "results"))
    assert [(w.word, w.threshold, bool(w.model)) for w in words] == [("friday", 0.42, True), ("sexta_feira", 0.0, False)]
    (tmp_path / "results" / "sat-alpha__friday.json").write_text(json.dumps({"proposal": {"threshold": 0.3}}))
    assert pt.wake_words("sat-alpha", str(tmp_path / "queue"), str(tmp_path / "results"))[0].threshold == 0.3


def test_compare_counts_a_clip_without_a_new_score_as_a_changed_decision():
    assert pt.compare({"a": 0.1, "b": 0.2}, {"a": 0.105}, 0.5) == pt.Difference(0.005, 1)


# ---- only a real, complete comparison opens a set


def test_a_failure_that_also_writes_an_error_to_the_log_is_held(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_a.py"] = LIBS + """
def test_sound():
    logging.getLogger("x.y").error("boom happened")
    assert TWO == "1.0", "a - b"
"""
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_a_test_that_is_skipped_only_with_the_new_libraries_is_a_failure(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_a.py"] = LIBS + """
def test_ok():
    pass

@unittest.skipUnless(TWO == "1.0", "the library does not load")
class T(unittest.TestCase):
    def test_it(self):
        pass

@unittest.skip("on both")
def test_other():
    pass
"""
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_a_module_that_does_not_load_only_with_the_new_libraries_is_a_failure(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_b.py"] = LIBS + """
if TWO != "1.0":
    raise ImportError("no such name")

def test_it():
    pass
"""
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_a_crash_of_python_with_the_new_libraries_is_a_failure(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_a.py"] = LIBS + """
def test_ok():
    pass

def test_it():
    if TWO != "1.0":
        os._exit(0)
"""
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_a_suite_without_a_test_is_no_verdict(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_a.py"] = ""
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_a_class_whose_tests_all_fail_in_setup_with_both_is_no_verdict(vm):
    vm.docker.real = True
    vm.files["satellite/program/test_a.py"] = """
class TestSound:
    def setup_method(self):
        raise OSError("no such device")

    def test_it(self):
        pass
"""
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_a_release_without_agent_tests_is_no_verdict(vm):
    del vm.files["tests/agents/test_satellite_a.py"]
    with pytest.raises(pt.NoVerdict):
        vm.check()


@pytest.mark.parametrize("code", [2, 3, 4, 5, 139])
def test_tests_that_end_so_with_the_libraries_of_today_too_are_no_verdict(vm, code):
    vm.docker.end = lambda what, libs: code if what == "tests" else None
    with pytest.raises(pt.NoVerdict):
        vm.check()
    vm.docker.end = lambda what, libs: None      # it was not kept as an answer
    assert vm.check()[1] == {}


def test_a_failure_that_the_libraries_of_today_cannot_answer_is_no_verdict(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD]
    vm.docker.end = lambda what, libs: 139 if what == "tests" and libs == OLD else None
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_a_crash_in_a_later_run_does_not_clear_a_failure(vm):
    vm.docker.broken = lambda libs, suite, release: [BAD] if libs["lib-two"] == "2.0" else []
    vm.docker.end = lambda what, libs: (4 if what == "tests" and libs["lib-two"] == "2.0" and vm.docker.tests()
                                        else None)
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_one_bad_run_with_the_libraries_of_today_does_not_hide_a_failure(vm):
    old_runs = []

    def broken(libs, suite, release):
        if libs == OLD:
            old_runs.append(suite)
        return [BAD] if libs["lib-two"] == "2.0" or len(old_runs) == 1 else []

    vm.docker.broken = broken
    assert vm.check()[1] == {"lib-two": "program tests"}


def test_a_time_limit_only_with_the_new_libraries_is_a_failure_of_the_smallest_group(vm):
    vm.docker.end = lambda what, libs: "slow" if what == "tests" and libs["lib-two"] == "2.0" else None
    assert vm.check()[1] == {"lib-two": "program tests"}
    other = Vm(vm.root / "other")
    other.docker.end = lambda what, libs: "slow" if what == "scores" and libs["lib-one"] == "2.0" else None
    assert other.check()[1] == {"lib-one": "no wake word score"}


def test_a_time_limit_of_pip_is_no_verdict(vm):
    vm.docker.pip = lambda libs: "slow" if libs == NEW else ""
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_a_folder_of_libraries_that_is_deleted_in_part_is_made_again(vm, monkeypatch):
    vm.check()
    monkeypatch.setattr(pt, "ENVS_KEPT", 0)
    monkeypatch.setattr(pt.shutil, "rmtree", lambda path, ignore_errors=False: None)      # stopped before the files
    vm.checker()._prune()
    assert not list((vm.root / "lane" / "envs").glob("*/.complete"))


@pytest.mark.parametrize("what", ["tests", "scores"])
def test_a_time_limit_with_the_libraries_of_today_is_no_verdict(vm, what):
    vm.docker.end = lambda step, libs: "slow" if step == what else None
    with pytest.raises(pt.NoVerdict):
        vm.check()
    assert vm.docker.commands[-1] == ["docker", "rm", "-f", pt.CONTAINER]      # ending the client leaves it


def test_libraries_of_today_that_give_no_score_are_no_verdict(vm):
    vm.docker.end = lambda what, libs: 1 if what == "scores" and libs == OLD else None
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_new_libraries_that_give_no_score_are_a_failure(vm):
    vm.docker.end = lambda what, libs: 1 if what == "scores" and libs["lib-one"] == "2.0" else None
    assert vm.check()[1] == {"lib-one": "no wake word score"}


def test_clips_that_give_no_score_are_never_equal(vm):
    vm.docker.score = lambda libs, word, clip: 0.3 if clip == CLIP.format(3) else None
    rec, bad = vm.check()
    assert bad == {} and rec["scores"] == [{"sat_id": "sat-alpha", "word": "friday", "not_compared": "few clips"}]


@pytest.mark.parametrize("got", [None, float("nan")])
def test_a_clip_that_only_the_new_libraries_cannot_score_is_a_failure(vm, got):
    vm.docker.score = lambda libs, word, clip: got if libs["lib-one"] == "2.0" and clip == CLIP.format(3) else 0.1
    rec, bad = vm.check()
    assert set(bad) == {"lib-one"} and "changed 1" in bad["lib-one"]


def test_each_satellite_is_compared_with_its_own_clips(vm):
    seen = []
    vm.docker.score = lambda libs, word, clip: seen.append(clip) or 0.3
    vm.check(snaps={"sat-alpha": Snap(), "sat-beta": Snap()})
    assert len(seen) == 2 * 2 * vm.clips


def test_a_recording_that_goes_away_in_the_middle_is_no_verdict(vm):
    def score(libs, word, clip):
        gone = vm.root / "clips" / "sat-alpha" / CLIP.format(3)
        if libs == NEW:
            gone.unlink(missing_ok=True)
            return None if clip == gone.name else 0.3
        return 0.3

    vm.docker.score = score
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_the_container_of_a_killed_agent_is_removed_first(vm):
    vm.docker.left = True
    assert vm.check()[1] == {}


def test_an_installation_that_starts_in_the_middle_of_a_test_ends_it(vm):
    vm.busy = lambda: bool(vm.docker.tests())
    with pytest.raises(pt.Stopped):
        vm.check()
    assert vm.docker.commands[-1] == ["docker", "rm", "-f", pt.CONTAINER]


def test_a_stop_between_two_batches_keeps_the_scores_when_a_new_clip_came(vm):
    vm.clips = 45
    vm.busy = lambda: vm.docker.finished.count("scores") == 1
    with pytest.raises(pt.Stopped):
        vm.check()
    vm.busy, vm.clips = lambda: False, 46
    real = vm.paths
    vm.paths = lambda sat_id: list(reversed(real(sat_id)))      # the newest first: each batch would be another
    assert vm.check()[1] == {}
    assert vm.docker.finished.count("scores") == 2 * 3


@pytest.mark.parametrize("what,before,reason", [("tests", 1, "program tests"), ("scores", 2, "no wake word score")])
def test_a_stop_in_the_group_search_does_not_repeat_a_time_limit(vm, what, before, reason):
    """`before`: how many containers of today's libraries answer next to the slow one."""
    vm.docker.end = lambda step, libs: "slow" if step == what and libs["lib-two"] == "2.0" else None
    vm.busy = lambda: vm.docker.finished.count(what) == before + 1
    with pytest.raises(pt.Stopped):
        vm.check()
    vm.busy = lambda: False
    assert vm.check()[1] == {"lib-two": reason}
    slow = [s for s in vm.docker.steps if s[0] == what and NEW in s and (what == "scores" or s[1] == "program")]
    assert len(slow) == 1


def test_what_a_killed_run_left_goes_away(vm):
    (vm.root / "lane" / ".job-old").mkdir(parents=True)
    vm.check()
    assert sorted(os.listdir(vm.root / "lane")) == ["envs", "verdicts.json"]


def test_a_full_disk_is_no_verdict(vm, monkeypatch):
    monkeypatch.setattr(pt.shutil, "disk_usage", lambda path: SimpleNamespace(free=pk.FREE_MIN - 1))
    with pytest.raises(pt.NoVerdict):
        vm.check()
    assert not [c for c in vm.docker.commands if "pip" in c]


def test_docker_that_does_not_answer_is_no_verdict(vm):
    checker = vm.checker()

    def away(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    checker._run = away
    with pytest.raises(pt.NoVerdict):
        checker.check(record(), vm.set_dir, {"sat-alpha": Snap()})


def test_only_an_answer_of_pip_about_the_library_holds_it(vm):
    vm.docker.pip = lambda libs: "ERROR: [Errno 28] No space left on device" if libs == NEW else ""
    with pytest.raises(pt.NoVerdict):
        vm.check()


def test_an_image_that_went_away_is_built_again(vm):
    checker = vm.checker()
    checker.check(record(), vm.set_dir, {"sat-alpha": Snap()})
    vm.docker.label = ""
    vm.docker.score = lambda libs, word, clip: 0.3
    os.remove(vm.root / "lane" / "verdicts.json")
    checker.check(record(), vm.set_dir, {"sat-alpha": Snap()})
    assert len([c for c in vm.docker.commands if "build" in c]) == 2


def test_a_set_that_no_satellite_gets_is_no_verdict(vm):
    with pytest.raises(pt.NoVerdict):
        vm.check(snaps={"sat-alpha": Snap(NEW)})


def test_a_recording_that_goes_away_while_the_folder_is_read_leaves_the_others(tmp_path, monkeypatch):
    folder = tmp_path / "sat-alpha" / "gravacoes" / "ativacoes"
    folder.mkdir(parents=True)
    (folder / "a.wav").write_bytes(b"x")
    (folder / "gone.wav").write_bytes(b"x")
    real = os.scandir

    @contextlib.contextmanager
    def scandir(path):
        with real(path) as found:
            entries = list(found)
        (folder / "gone.wav").unlink()
        yield entries

    monkeypatch.setattr(pt.os, "scandir", scandir)
    assert [os.path.basename(p) for p in pt.newest_clips("sat-alpha", str(tmp_path))] == ["a.wav"]


def test_a_command_ends_when_something_goes_first_or_at_its_time_limit():
    long = [sys.executable, "-c", "import time; print('x' * 100000, flush=True); time.sleep(60)"]
    began = time.monotonic()
    asked = []
    with pytest.raises(pt.Stopped):
        pt.run_until(long, 60, lambda: asked.append(1) or len(asked) > 1, every=0.2)
    with pytest.raises(subprocess.TimeoutExpired):
        pt.run_until(long, 0.5, every=0.2)
    assert time.monotonic() - began < 20
    short = "import time; print('x' * 100000, flush=True); time.sleep(1); print('end')"
    got = pt.run_until([sys.executable, "-c", short], 60, every=0.2)
    assert got.returncode == 0 and got.stdout.endswith("end\n") and len(got.stdout) > 100000


# ---- inside the container: the scores


class WakeSense:
    """0.1 more than the word; no number for a feature of 0.9."""

    def predict_proba(self, feats):
        return np.array([[0.0, float("nan") if abs(f[0] - 0.9) < 0.01 else f[0] + 0.1] for f in feats])


class Heard:
    """A word model that hears the first value of each chunk, in hundredths."""

    def __init__(self, wakeword_models, **kw):
        self.model_inputs = {os.path.splitext(os.path.basename(m))[0]: 1 for m in wakeword_models}
        self.preprocessor = SimpleNamespace(feature_buffer=np.zeros(1), get_features=lambda n: [[self.now]])

    def reset(self):
        self.now = 0.0

    def predict(self, chunk):
        self.now = float(chunk[0]) / 100
        return dict.fromkeys(self.model_inputs, self.now)


@pytest.fixture
def env_scores(monkeypatch):
    def read(f):
        data = f.read()
        if data == b"damaged":
            raise ValueError("not a wav")
        return 16000, np.frombuffer(data, dtype=np.int16)

    wavfile = SimpleNamespace(read=read)
    for name, module in (("scipy", SimpleNamespace(io=SimpleNamespace(wavfile=wavfile))), ("scipy.io", wavfile),
                         ("scipy.io.wavfile", wavfile), ("openwakeword", SimpleNamespace()),
                         ("openwakeword.model", SimpleNamespace(Model=Heard))):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "friday_server_agent.system_ota.env_scores", raising=False)
    yield importlib.import_module("friday_server_agent.system_ota.env_scores")
    sys.modules.pop("friday_server_agent.system_ota.env_scores", None)


def test_the_score_of_a_clip_is_its_highest_and_wakesense_answers_from_the_entry_up(env_scores, tmp_path):
    def clip(name, *heard):
        (tmp_path / name).write_bytes(np.repeat(np.array(heard, dtype=np.int16), 1280).tobytes())

    clip("call.wav", 5, 50, 30)
    clip("quiet.wav", 5, 19)
    clip("no-number.wav", 50, 90, 30)
    (tmp_path / "damaged.wav").write_bytes(b"damaged")
    (tmp_path / "friday.pkl").write_bytes(pickle.dumps(WakeSense()))
    request = {"clips": ["call.wav", "quiet.wav", "no-number.wav", "damaged.wav"],
               "words": [{"word": "friday", "model": "/models/friday.onnx", "verifier": str(tmp_path / "friday.pkl")}]}
    (tmp_path / "request.json").write_text(json.dumps(request))
    env_scores.main(str(tmp_path / "request.json"), str(tmp_path / "out.json"), str(tmp_path))
    got = json.loads((tmp_path / "out.json").read_text())
    assert got["engine"] == "onnx"          # a program of before v0.5.3 has no other
    out = got["scores"]["friday"]
    assert math.isnan(out.pop("no-number.wav"))
    assert out == {"call.wav": pytest.approx(0.6, abs=1e-3), "quiet.wav": 0.19}

    request["clips"] = ["gone.wav"]
    (tmp_path / "request.json").write_text(json.dumps(request))
    with pytest.raises(FileNotFoundError):
        env_scores.main(str(tmp_path / "request.json"), str(tmp_path / "out.json"), str(tmp_path))


@pytest.mark.parametrize("end, engine", [("", "litert"), ("    warn('it does not load')\n    return 'onnx'\n", "onnx"),
                                         ("    model.late = lambda: warn('it stopped')\n", "onnx")])
def test_the_program_of_the_satellite_says_the_engine(env_scores, monkeypatch, tmp_path, end, engine):
    """The last one loads, and goes back to the slow one in the middle of the clips."""
    (tmp_path / "feature_engine.py").write_text(f"def attach(model, warn):\n{end}    return 'litert'\n")
    # other test files leave the real program in the path, and the script puts its folder last
    monkeypatch.setattr(sys, "path", [p for p in sys.path if not os.path.exists(os.path.join(p, "feature_engine.py"))])
    monkeypatch.delitem(sys.modules, "feature_engine", raising=False)
    predict = Heard.predict
    monkeypatch.setattr(Heard, "predict", lambda self, chunk: getattr(self, "late", int)() and 0 or predict(self, chunk))
    (tmp_path / "a.wav").write_bytes(np.zeros(1280, dtype=np.int16).tobytes())
    (tmp_path / "friday.pkl").write_bytes(pickle.dumps(WakeSense()))
    (tmp_path / "request.json").write_text(json.dumps({"clips": ["a.wav"], "words": [
        {"word": "friday", "model": "/models/friday.onnx", "verifier": str(tmp_path / "friday.pkl")}]}))
    env_scores.main(str(tmp_path / "request.json"), str(tmp_path / "out.json"), str(tmp_path), str(tmp_path))
    sys.modules.pop("feature_engine", None)
    got = json.loads((tmp_path / "out.json").read_text())
    assert got["engine"] == engine and got["scores"]["friday"] == {"a.wav": 0.0}
