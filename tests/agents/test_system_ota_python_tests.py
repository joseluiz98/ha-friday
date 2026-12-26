"""The tests of a Python set on the VM (spec 2026-12-23 §6). Docker is false: it reads what a step would get (the
libraries of the folder that is mounted, the tests or the clips) and answers like the real container."""
import io
import json
import logging
import os
import subprocess
import tarfile

import pytest

from friday_server_agent.system_ota import python_tests as pt

OLD = {"lib-one": "1.0", "lib-two": "1.0"}
NEW = {"lib-one": "2.0", "lib-two": "2.0"}
CLIP = "clip-{}.wav"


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
        self.steps, self.commands = [], []
        self.broken = lambda libs, suite, release: []       # failed test ids
        self.score = lambda libs, word, clip: 0.3
        self.code = None                                    # every test container ends with this
        self.label = ""

    def __call__(self, cmd, **kw):
        self.commands.append(cmd)
        done = lambda rc=0, out="": subprocess.CompletedProcess(cmd, rc, out, "")   # noqa: E731
        if cmd[1:3] == ["image", "inspect"]:
            return done(0 if self.label else 1, self.label)
        if cmd[1] == "build":
            self.label = args_of(cmd, "--label")[0].split("=", 1)[1]
            return done()
        if cmd[1] == "kill":
            return done()
        mounts = {inside: outside for outside, inside, *_ in (v.split(":") for v in args_of(cmd, "-v"))}
        if "pip" in cmd:
            with open(os.path.join(mounts["/env"], "libs.json"), "w") as f:
                json.dump(dict(a.split("==") for a in cmd if "==" in a), f)
            return done()
        with open(os.path.join(mounts["/env"], "libs.json")) as f:
            libs = json.load(f)
        if self.code is not None:
            return done(self.code)
        if "pytest" in cmd:
            with open(os.path.join(mounts["/src"], "tag")) as f:
                release = f.read()
            suite = "program" if args_of(cmd, "-w")[0].endswith("program") else "agent"
            asked = [a for a in cmd if "::" in a]
            self.steps.append(("tests", suite, release, libs, asked))
            failed = [t for t in self.broken(libs, suite, release) if not asked or t in asked]
            return done(1 if failed else 0, "".join(f"FAILED {t} - boom\n" for t in failed))
        with open(os.path.join(mounts["/job"], "request.json")) as f:
            request = json.load(f)
        self.steps.append(("scores", libs, len(request["clips"])))
        out = {w["word"]: {c: self.score(libs, w["word"], c) for c in request["clips"]} for w in request["words"]}
        with open(os.path.join(mounts["/job"], "out.json"), "w") as f:
            json.dump(out, f)
        return done()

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
            for path, data in (("tag", sha), ("satellite/program/test_a.py", ""), ("tests/agents/test_satellite_a.py", "")):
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

    def checker(self):
        return pt.Checker(str(self.root / "lane"), lambda: {t: self.release(t) for t in self.tags}, self.paths,
                          models=self.models, source=self.source, busy=lambda: self.busy(), run=self.docker)

    def check(self, rec=None, snaps=None):
        rec = rec or record()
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
    for flag, value in (("--platform", "linux/arm64"), ("--network", "none"), ("--cpus", "1"), ("--memory", "2g"),
                        ("--cpu-shares", "128")):
        assert args_of(test, flag) == [value]


def test_the_base_image_is_built_again_only_when_its_dockerfile_changes(vm):
    vm.check()
    vm.check(record({"lib-one": "2.0"}))
    assert len([c for c in vm.docker.commands if c[1] == "build"]) == 1
    vm.docker.label = "another"
    vm.check(record({"lib-two": "2.0"}))
    assert len([c for c in vm.docker.commands if c[1] == "build"]) == 2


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
    vm.docker.broken = lambda libs, suite, release: ["t.py::T::a"] if libs["lib-two"] == "2.0" else []
    _, bad = vm.check()
    assert set(bad) == {"lib-two"} and bad["lib-two"] == "program tests"


def test_the_scores_name_the_bad_group_too(vm):
    vm.docker.score = lambda libs, word, clip: 0.3 if libs["lib-one"] == "1.0" else 0.4
    assert set(vm.check()[1]) == {"lib-one"}


def test_a_library_stays_with_what_it_needs(vm):
    vm.docker.broken = lambda libs, suite, release: ["t.py::T::a"] if libs["lib-two"] == "2.0" else []
    _, bad = vm.check(record(depends={"lib-one": ["lib-two"], "lib-two": []}))
    assert set(bad) == set(NEW)


def test_the_search_runs_only_the_tests_that_failed(vm):
    vm.docker.broken = lambda libs, suite, release: ["t.py::T::a"] if libs["lib-two"] == "2.0" else []
    vm.check()
    whole = [s for s in vm.docker.tests() if not s[4]]
    assert [s[1] for s in whole] == ["program", "agent"] and all(s[3] == NEW for s in whole)
    assert all(s[4] == ["t.py::T::a"] for s in vm.docker.tests() if s[4])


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
    vm.docker.broken = lambda libs, suite, release: ["t.py::T::a"] if libs["lib-0"] == "2.0" else []
    _, bad = vm.check(record(names), {"sat-alpha": Snap({n: "1.0" for n in names})})
    assert set(bad) == set(names)
    assert not [s for s in vm.docker.tests() if sorted(s[3].values()).count("2.0") == 1]


def test_only_a_new_failure_counts(vm):
    vm.docker.broken = lambda libs, suite, release: ["t.py::T::a"]
    assert vm.check()[1] == {}
    assert [s[3] for s in vm.docker.tests() if s[4]] == [OLD, OLD]


def test_a_new_failure_runs_alone_two_more_times(vm):
    seen = []

    def flaky(libs, suite, release):
        seen.append(libs)
        return ["t.py::T::a"] if suite == "program" and len(seen) == 1 else []

    vm.docker.broken = flaky
    assert vm.check()[1] == {}
    assert [(s[3], s[4]) for s in vm.docker.tests() if s[4]] == [(OLD, ["t.py::T::a"]), (NEW, ["t.py::T::a"])]


def test_the_limit_of_memory_is_no_verdict(vm):
    vm.docker.code = 137
    with pytest.raises(pt.NoVerdict):
        vm.check()
    vm.docker.code = None
    assert vm.check()[1] == {}


def test_a_timeout_ends_the_container_and_is_no_verdict(vm):
    real = vm.docker.__call__

    def slow(cmd, **kw):
        if "pytest" in cmd:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return real(cmd, **kw)

    checker = vm.checker()
    checker._run = slow
    with pytest.raises(pt.NoVerdict):
        checker.check(record(), vm.set_dir, {"sat-alpha": Snap()})
    assert ["docker", "kill", pt.CONTAINER] in vm.docker.commands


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
    assert vm.docker.commands == []


def test_it_goes_on_later_without_losing_the_results(vm):
    vm.busy = lambda: len(vm.docker.tests()) == 1
    with pytest.raises(pt.Stopped):
        vm.check()
    vm.busy = lambda: False
    assert vm.check()[1] == {}
    assert [s[1] for s in vm.docker.tests()] == ["program", "agent"]


def test_many_clips_go_in_batches_so_an_installation_can_go_first(vm):
    vm.clips = 120
    vm.check()
    assert [s[2] for s in vm.docker.steps if s[0] == "scores"] == [50, 50, 20] * 2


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
    real = vm.docker.__call__

    def cannot(cmd, **kw):
        if "pip" in cmd and "lib-one==2.0" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return real(cmd, **kw)

    checker = vm.checker()
    checker._run = cannot
    assert checker.check(record(), vm.set_dir, {"sat-alpha": Snap()}) == {"lib-one": "does not install"}


def test_the_two_newest_folders_of_libraries_stay(vm):
    for name in NEW:
        vm.check(record({name: "2.0"}))
    vm.check(record())
    assert len(os.listdir(vm.root / "lane" / "envs")) == 2


def test_the_newest_recordings_of_a_satellite_and_never_the_context(tmp_path):
    folder = tmp_path / "sat-alpha" / "gravacoes" / "ativacoes"
    folder.mkdir(parents=True)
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
