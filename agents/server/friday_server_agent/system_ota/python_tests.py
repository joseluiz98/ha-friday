"""The tests of a set of Python libraries on the VM (spec 2026-12-23 §6): the program tests of each release in use and
the wake word scores, in emulated arm64 containers without a network.

It runs inside look() of the Python lane, after the packages lane. It can take hours, so each container is a step whose
result is kept: a stop for an OTA, a restart or a set that closes again does not run it twice. `check` gives
{library: why} of what must stay out, and raises NoVerdict when nothing can be said now.

A set opens only after a complete comparison. Without an answer of the libraries of today there is no verdict; when only
the new ones give none (a crash, a time limit, no score), it is their failure.

No clip and no score goes to a record or to the log: only `worst` and `changed`.
"""
from __future__ import annotations

import contextlib
import glob
import hashlib
import io
import json
import logging
import math
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass
from typing import Callable

from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import Version

from friday_agent_core.ota.channels import version_key

from .. import wake_rates
from ..ota.repo import RepoError
from . import packages as pk
from . import proof as pr
from . import server_build as sb
from .packages import NoVerdict, Stopped

LOG = logging.getLogger("friday_server_agent.system_ota")

IMAGE = "friday-system-tests:1"
CONTAINER = "friday-system-tests"           # one name: never two at a time
PYTHON = "3.13"                             # of the image, and of a satellite
DOCKERFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image", "Dockerfile")
SCORES_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_scores.py")
REPORT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_report.py")
BUILD = ["env", "DOCKER_BUILDKIT=0", "docker", "build", "--platform", "linux/arm64", "--cpu-period", "100000",
         "--cpu-quota", "100000", "--cpu-shares", "128", "--memory", "2g"]      # BuildKit has no limits
LIMITS = ["--platform", "linux/arm64", "--cpus", "1", "--memory", "2g", "--cpu-shares", "128"]   # spec §6
TIMEOUT_S = 3 * 3600                        # the program tests took 43 min here
BUILD_TIMEOUT_S = 3600
ASK_S = 5                                   # a container ends this soon after an installation or an image build starts
SCORE_DIFF = 0.01
FAST = "litert"                              # the engine of the feature models that the program wants
CLIPS_MAX, CLIPS_MIN = 60, 20
SCORE_BATCH = 20                            # ~9 min: what a stop loses
GROUPS_MAX = 6
AGAIN = 2                                   # the emulator is slow, and some tests have time limits
ENVS_KEPT = 2
KEPT_S = 30 * 24 * 3600                     # results of steps
# what a test tree takes from the clone; the sounds and the vendor files come from the satellite package
SOURCES = ["satellite", "agents/satellite", "agents/common", "agents/server", "tests/__init__.py", "tests/agents",
           "pyproject.toml", "vault/manifest.json", "ota/release.json"]
# The program looks for the feature models in the folder of openWakeWord. The wheel does not have them, the image does.
WITH_MODELS = ["sh", "-c", '"$@" && if [ -d /env/openwakeword ]; then mkdir -p /env/openwakeword/resources/models && '
               'cp /opt/oww/* /env/openwakeword/resources/models/; fi', "sh"]
SUITES = ("program", "agent")
CRASHED = "(crashed)"
_PIP_REFUSES = "No matching distribution found"     # no wheel of the set is for this machine
_PYTEST_ANSWERS = (0, 1, 5)                 # 5: each module that was asked for skipped itself
_DOCKER_FAILED = (125, 126, 127, 137)       # docker itself, or the memory limit: nothing about the libraries


class TimeLimit(NoVerdict):
    """With the new libraries this is an answer, when the ones of today end the same step in time."""


class NotInstalled(Exception):
    pass


def run_until(cmd: list[str], timeout: float, stop: Callable[[], bool] = lambda: False,
              every: float = ASK_S) -> subprocess.CompletedProcess:
    """subprocess.run that also ends the command, with Stopped, when `stop()` says so."""
    end = time.monotonic() + timeout
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace") as process:
        try:
            while True:
                try:
                    out, err = process.communicate(timeout=min(every, max(0.0, end - time.monotonic())))
                    return subprocess.CompletedProcess(cmd, process.returncode, out, err)
                except subprocess.TimeoutExpired:
                    if stop():
                        raise Stopped("an installation or an image build goes first") from None
                    if time.monotonic() >= end:
                        raise
        except BaseException:
            process.kill()
            raise


@dataclass
class Word:
    word: str
    model: str           # the base .onnx that the satellite uses
    verifier: str        # its WakeSense file
    threshold: float


@dataclass
class Difference:
    worst: float
    changed: int


def compare(old: dict[str, float], new: dict[str, float], threshold: float) -> Difference:
    """A clip without a score with the new libraries counts as a changed decision."""
    both = old.keys() & new.keys()
    worst = max((abs(new[c] - old[c]) for c in both), default=0.0)
    changed = len(old.keys() - new.keys()) + sum((old[c] >= threshold) != (new[c] >= threshold) for c in both)
    return Difference(round(worst, 6), changed)


def newest_clips(sat_id: str, incoming: str = wake_rates.INCOMING, most: int = CLIPS_MAX) -> list[str]:
    """Calls and other sounds that the wake word heard on this satellite, newest first."""
    folder = os.path.join(incoming, sat_id, "gravacoes", "ativacoes")
    clips = []
    try:
        with os.scandir(folder) as found:
            for e in found:
                if e.name.endswith(".wav") and not e.name.startswith("contexto_") and e.is_file(follow_symlinks=False):
                    with contextlib.suppress(FileNotFoundError):      # it can go away now
                        clips.append((e.stat().st_mtime, e.path))
    except FileNotFoundError:       # this satellite sent none; another error says nothing about that
        return []
    return [path for _, path in sorted(clips, reverse=True)[:most]]


def wake_words(sat_id: str, queue: str = wake_rates.QUEUE, results: str = wake_rates.RESULTS) -> list[Word]:
    """The models and WakeSense files that the satellite uploaded at its last voice learning, with the threshold that
    the VM last chose. A word of the satellite that it never uploaded has no model: it cannot be compared."""
    out, said = [], set()
    for slot in sorted(glob.glob(os.path.join(glob.escape(queue), f"{sat_id}__*"))):
        word = slot.rsplit("__", 1)[1]
        model, verifier = os.path.join(slot, "model.onnx"), os.path.join(slot, "verifier.pkl")
        if wake_rates.WORD.match(word) and os.path.isfile(model) and os.path.isfile(verifier):
            chosen = (wake_rates.result_of(sat_id, word, results) or {}).get("proposal", {}).get("threshold")
            meta = wake_rates._load(os.path.join(slot, "meta.json"))
            before = meta.get("previous")
            said.update(w for w in meta.get("words") or [] if isinstance(w, str) and wake_rates.WORD.match(w))
            out.append(Word(word, model, verifier, next(
                float(x) for x in (chosen, before, 0.5) if isinstance(x, (int, float)))))
    return out + [Word(w, "", "", 0.0) for w in sorted(said - {w.word for w in out})]


def _sha(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:24]


def _file_sha(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _link(source: str, target: str) -> None:
    """A real file at `target`: a symlink would not be there inside a container."""
    try:
        os.link(os.path.realpath(source), target)
    except OSError:
        shutil.copyfile(source, target)


class Checker:
    def __init__(self, folder: str, releases: Callable[[], dict[str, str]],
                 clips: Callable[[str], list[str]] = newest_clips, *, plan: Callable[..., pk.Plan],
                 source: Callable[[str, list], bytes], busy: Callable[[], bool],
                 models: Callable[[str], list[Word]] = wake_words, run=run_until,
                 free: Callable[[], tuple[int, int]] = sb.free):
        """`folder`: <files>/lanes/python. `releases()`: tag -> folder of the satellite package (meta.json,
        satellite.tar.gz), for the releases in use. `plan(snap, set_dir)`: what the satellite installs of this set, by
        the code that makes the offer (PythonBox.plan). `source(sha, paths)`: a tar from the clone of the repository.
        `busy()`: an OTA installation or an image build runs. `free()`: as for the image of the server."""
        self.root = os.path.abspath(folder)
        self.envs = os.path.join(self.root, "envs")
        self._releases, self._clips, self._models = releases, clips, models
        self._plan, self._source, self._busy, self._run, self._free = plan, source, busy, run, free
        self._verdicts: dict[str, list] = {}
        self._job = ""                                            # the folder of the check that runs now
        self._wheels: dict[tuple, dict[str, str]] = {}            # (library, version) -> {file name: path}

    def check(self, record: dict, set_dir: str, snaps: dict) -> dict[str, str]:
        """Also writes `scores` in the record: {sat_id, word, worst, changed} or {sat_id, [word], not_compared}."""
        try:
            return self._check(record, set_dir, snaps)
        except (OSError, subprocess.SubprocessError) as err:      # the disk or docker: nothing about the libraries
            raise NoVerdict(type(err).__name__) from err

    def _check(self, record: dict, set_dir: str, snaps: dict) -> dict[str, str]:
        os.makedirs(self.envs, exist_ok=True)
        for left in glob.glob(os.path.join(glob.escape(self.root), ".job-*")):   # of an agent that was killed
            shutil.rmtree(left, ignore_errors=True)
        self._verdicts = wake_rates._load(os.path.join(self.root, "verdicts.json"))
        record["scores"] = []
        self._job = tempfile.mkdtemp(prefix=".job-", dir=self.root)
        try:
            releases = self._trees()
            self._wheels = self._wheelhouse(set_dir, releases)
            bad: dict[str, str] = {}
            lists = []
            for sat_id, snap in sorted(snaps.items()):
                old = dict(snap.packages)
                new = {**old, **{c.name: c.new for c in self._plan(snap, set_dir).install}}
                if new == old:
                    continue
                if snap.python != PYTHON:
                    raise NoVerdict(f"a satellite has Python {snap.python}, the test image has {PYTHON}")
                groups = [{n: new[n] for n in g} for g in pr.components(
                    [n for n in new if old.get(n) != new[n]], record["depends"])]
                if (old, new) not in lists:      # satellites with the same libraries need one run of the program
                    lists.append((old, new))
                    self._hold(bad, old, new, groups, self._program(releases, old, new))
                self._scores(record, sat_id, old, new, groups, bad, os.path.join(releases[-1]["tree"], "satellite", "program"))
            if not lists:
                raise NoVerdict("no satellite would install a library of this set")
            return bad
        finally:
            shutil.rmtree(self._job, ignore_errors=True)
            self._prune()

    @staticmethod
    def _hold(bad: dict, old: dict, new: dict, groups: list[dict], probe) -> None:
        """`probe(libs)` -> why these libraries are worse than the old ones, or None. When the whole set is, each group
        is tried alone on top of the old ones. More than GROUPS_MAX groups, or none that fails alone, hold all."""
        def says(libs: dict) -> str | None:
            try:
                return probe(libs)
            except NotInstalled:
                return "does not install"

        whole = says(new)
        if not whole:
            return
        found = {}
        if 1 < len(groups) <= GROUPS_MAX:
            for group in groups:
                if reason := says({**old, **group}):
                    found.update(dict.fromkeys(group, reason))
        for name, reason in (found or {n: whole for g in groups for n in g}).items():
            bad.setdefault(name, reason)

    # ---- the program tests

    def _trees(self) -> list[dict]:
        """One source tree for each release in use: the tests from the clone, what a satellite installs on top."""
        out = []
        for tag, folder in sorted(self._releases().items(), key=lambda item: version_key(item[0])):
            meta = wake_rates._load(os.path.join(folder, "meta.json"))
            tree = os.path.join(self._job, f"tree-{len(out)}")
            try:
                with tarfile.open(fileobj=io.BytesIO(self._source(meta["sha"], SOURCES))) as tar:
                    tar.extractall(tree, filter="data")
                with tarfile.open(os.path.join(folder, "satellite.tar.gz")) as tar:
                    program = [m for m in tar.getmembers() if m.name.startswith("program/")]
                    tar.extractall(os.path.join(tree, "satellite"), members=program, filter="data")
                wheels = meta["satellite"]["wheels"]
            except (OSError, KeyError, tarfile.TarError, RepoError) as err:
                raise NoVerdict(f"release {tag}: {type(err).__name__}") from err
            os.makedirs(os.path.join(tree, "satellite", "program"), exist_ok=True)
            out.append({"sha": meta["sha"], "tree": tree, "wheels": wheels})
        if not out:
            raise NoVerdict("no release is in use")
        return out

    def _program(self, releases: list[dict], old: dict, new: dict):
        """A probe: a test that never passes with these libraries, and passes with the old ones."""
        failed: list[tuple[dict, str, list[str]]] = []      # what failed with the whole set: the search runs only that

        def worse(release: dict, suite: str, libs: dict, ids: list[str]) -> list[str]:
            key = self._key("fails", release, suite, libs, ids)
            found = self._verdicts[key][1] if key in self._verdicts else self._fails(release, suite, libs, ids)
            if not found:
                return []
            before = self._fails(release, suite, old, ids if found == [CRASHED] else found, today=True)
            if before:
                LOG.info("System OTA python: %d tests of %s do not pass with the libraries of today either, so they "
                         "say nothing", len(before), suite)
            self._kept(key, lambda: found)      # also "no answer": the old ones have theirs, and it can take hours
            return sorted(set(found) - set(before))

        def probe(libs: dict) -> str | None:
            if libs == new:
                for release in releases:
                    for suite in SUITES:
                        if found := worse(release, suite, libs, []):
                            failed.append((release, suite, found))
                return "program tests" if failed else None
            self._env(libs, False)      # a group that does not install has no test to run
            for release, suite, ids in failed:
                if worse(release, suite, libs, [] if ids == [CRASHED] else ids):
                    return "program tests"
            return None

        return probe

    def _key(self, what: str, release: dict, suite: str, libs: dict, ids: list[str]) -> str:
        return _sha(what, self._image_id(), _file_sha(REPORT_SCRIPT), release["sha"], suite, libs, ids)

    def _fails(self, release: dict, suite: str, libs: dict, ids: list[str], today: bool = False) -> list[str]:
        """The tests that pass in none of 1 + AGAIN runs, or [CRASHED] when no run gave an answer. For the libraries of
        today that is no verdict."""
        found = [CRASHED]
        for again in range(1 + AGAIN):
            try:
                got = self._tests(release, suite, libs, ids, again, today)
            except TimeLimit:
                if today:
                    raise
                break                   # hours: one time says enough
            if got is not None:
                found = ids = got
            if not found:
                break
        if today and found == [CRASHED]:
            raise NoVerdict("the program tests give no answer with the libraries of today")
        return found

    def _tests(self, release: dict, suite: str, libs: dict, ids: list[str], again: int,
               today: bool) -> list[str] | None:
        """The tests that did not pass; `ids` empty: of the whole suite. None: not each of them has an answer."""
        def step():
            tree = release["tree"]
            if suite == "program":
                where, what = "/src/satellite/program", ["-c", "/dev/null", "--rootdir", "."]
                everything = ["."]
            else:
                where, what = "/src", []
                everything = sorted(os.path.relpath(p, tree) for p in glob.glob(
                    os.path.join(glob.escape(tree), "tests", "agents", "test_satellite*.py")))
                if not everything:
                    return None
            env, out = self._env(libs, today), tempfile.mkdtemp(prefix="report-", dir=self._job)
            got = self._docker(["--network", "none", "-v", f"{tree}:/src:ro", "-v", f"{env}:/env:ro",
                                "-v", f"{out}:/out", "-v", f"{REPORT_SCRIPT}:/code/env_report.py:ro", "-w", where,
                                "-e", "PYTHONPATH=/env:/code", "-e", "FRIDAY_REPORT=/out/report.json",
                                "-e", "PYTHONDONTWRITEBYTECODE=1", IMAGE,
                                "python", "-m", "pytest", "-q", "-p", "env_report", "-p", "no:cacheprovider",
                                "--continue-on-collection-errors", *what, *(ids or everything)])
            report = wake_rates._load(os.path.join(out, "report.json"))
            if got.returncode not in _PYTEST_ANSWERS or not report.get("complete"):
                return None
            passed, not_passed = report["passed"], report["not_passed"]
            # a module or a class can be asked for too
            answered = set(ids) <= {*passed, *not_passed, *report["collected"]} if ids else passed
            return not_passed if answered and (not_passed or got.returncode == 0) else None

        return self._kept(self._key(f"tests {again}", release, suite, libs, ids), step)

    # ---- the wake word scores

    def _scores(self, record: dict, sat_id: str, old: dict, new: dict, groups: list[dict], bad: dict,
                program: str) -> None:
        """`program`: of the newest release in use. It chooses the engine of the feature models. A satellite with an older
        one, from before that choice, has no LiteRT in its list, so the answer is the same."""
        def not_compared(why: str, **word) -> None:
            record["scores"].append({"sat_id": sat_id, **word, "not_compared": why})
            LOG.info("System OTA python: scores of %s not compared: %s", sat_id, why)

        clips, words = self._chosen(sat_id, old, new), self._models(sat_id)
        if not clips:
            return not_compared("few clips")
        for w in words:
            if not w.model:
                not_compared("no wake word model on the VM", word=w.word)
        words = [w for w in words if w.model]
        if not words:
            return not_compared("no wake word model on the VM")
        models = tempfile.mkdtemp(prefix="models-", dir=self._job)      # a voice learning can change them meanwhile
        for w in words:
            shutil.copyfile(w.model, os.path.join(models, f"{w.word}.onnx"))
            shutil.copyfile(w.verifier, os.path.join(models, f"{w.word}.pkl"))
        inputs = {name: _file_sha(os.path.join(models, name)) for name in sorted(os.listdir(models))}
        request = [{"word": w.word, "model": f"/models/{w.word}.onnx", "verifier": f"/models/{w.word}.pkl"}
                   for w in words]
        names = [os.path.basename(c) for c in clips]

        chooses = os.path.join(program, "feature_engine.py")
        inputs["program"] = _file_sha(chooses) if os.path.isfile(chooses) else ""

        def batch(libs: dict, today: bool, some: list[str]) -> dict | None:
            def step():
                out = tempfile.mkdtemp(prefix="scores-", dir=self._job)
                with open(os.path.join(out, "request.json"), "w", encoding="utf-8") as f:
                    json.dump({"clips": some, "words": request}, f)
                env = self._env(libs, today)
                args = ["--network", "none", "-v", f"{out}:/job", "-v", f"{os.path.dirname(clips[0])}:/clips:ro",
                        "-v", f"{models}:/models:ro", "-v", f"{env}:/env:ro",
                        "-v", f"{SCORES_SCRIPT}:/code/env_scores.py:ro", "-v", f"{program}:/program:ro",
                        "-e", "PYTHONPATH=/env", "-e", "OMP_NUM_THREADS=1", "-e", "OPENBLAS_NUM_THREADS=1",
                        IMAGE, "python", "/code/env_scores.py", "/job/request.json", "/job/out.json"]
                for _ in range(1 + AGAIN):
                    try:
                        if self._docker(args).returncode == 0:
                            return wake_rates._load(os.path.join(out, "out.json")) or None
                    except TimeLimit:
                        if today:
                            raise
                        break
                return None if today else {}      # kept: the old ones have their scores, and it can take hours

            return self._kept(_sha("scores", self._image_id(), _file_sha(SCORES_SCRIPT), sat_id, libs, inputs, some),
                              step)

        def scores(libs: dict, today: bool = False) -> tuple[dict[str, dict[str, float]], bool] | None:
            """({word: {clip: score}}, the fast engine did all of it)"""
            found: dict[str, dict[str, float]] = {w.word: {} for w in words}
            fast = True
            for i in range(0, len(names), SCORE_BATCH):
                part = batch(libs, today, names[i:i + SCORE_BATCH])
                if not all(map(os.path.isfile, clips)):
                    raise NoVerdict("a recording went away during the test")
                if not part:
                    return None
                if part["engine"] != FAST:
                    fast = False
                    LOG.info("System OTA python: the features of %s ran in %s: %s", sat_id, part["engine"], part["said"])
                for word, values in found.items():
                    values.update({c: v for c, v in part["scores"].get(word, {}).items() if math.isfinite(v)})
            return found, fast

        today = scores(old, True)
        if today is None:
            raise NoVerdict("the libraries of today give no wake word score")
        before, was_fast = today
        for word, values in before.items():
            if len(values) < CLIPS_MIN:
                not_compared("few clips", word=word)
        words = [w for w in words if len(before[w.word]) >= CLIPS_MIN]
        if not words:
            return
        worst: dict[str, Difference] = {}

        def probe(libs: dict) -> str | None:
            answer = scores(libs)
            if answer is None:
                return "no wake word score"
            after, fast = answer
            found = {w.word: compare(before[w.word], after[w.word], w.threshold) for w in words}
            if libs == new:
                worst.update(found)
            if was_fast and not fast:
                return "wake word engine"       # the program went back to onnx, with 40% more work for the processor
            over = [d for d in found.values() if d.worst > SCORE_DIFF or d.changed]
            if not over:
                return None
            return (f"wake word score: worst {max(d.worst for d in over):.3f}, "
                    f"changed {sum(d.changed for d in over)}")

        self._hold(bad, old, new, groups, probe)
        for word, d in sorted(worst.items()):
            record["scores"].append({"sat_id": sat_id, "word": word, "worst": d.worst, "changed": d.changed})
            LOG.info("System OTA python: %s on %s: worst %.3f, changed %d", word, sat_id, d.worst, d.changed)

    def _chosen(self, sat_id: str, old: dict, new: dict) -> list[str]:
        """The same recordings at each look while this set is tested: a new one would move each batch, and all would run
        again. Empty: too few."""
        key = _sha("clips", sat_id, old, new)
        if key in self._verdicts and not all(map(os.path.isfile, self._verdicts[key][1])):
            del self._verdicts[key]
        return self._kept(key, lambda: clips if len(clips := self._clips(sat_id)) >= CLIPS_MIN else None) or []

    # ---- containers and folders

    def _kept(self, key: str, step):
        """The answer of a step, of this time or an earlier one. None, no answer, is not kept."""
        if key in self._verdicts:
            return self._verdicts[key][1]
        value = step()
        if value is not None:
            self._verdicts[key] = [time.time(), value]
            self._verdicts = {k: v for k, v in self._verdicts.items() if time.time() - v[0] < KEPT_S}
            wake_rates._save(os.path.join(self.root, "verdicts.json"), self._verdicts)
        return value

    def _go_on(self) -> None:
        if self._busy():
            raise Stopped("an installation or an image build goes first")

    def _image_id(self) -> str:
        return _file_sha(DOCKERFILE)

    def _build(self) -> None:
        want = self._image_id()
        got = self._run(["docker", "image", "inspect", "-f", '{{index .Config.Labels "dockerfile"}}', IMAGE],
                        timeout=60)
        if got.returncode == 0 and got.stdout.strip() == want:
            return
        built = self._run([*BUILD, "--label", f"dockerfile={want}", "-t", IMAGE, os.path.dirname(DOCKERFILE)],
                          timeout=BUILD_TIMEOUT_S, stop=self._busy)
        if built.returncode != 0:
            raise NoVerdict("the test image did not build")

    def _remove(self) -> None:
        self._run(["docker", "rm", "-f", CONTAINER], timeout=60)

    def _docker(self, args: list[str]) -> subprocess.CompletedProcess:
        self._remove()          # of an agent that was killed
        self._go_on()
        if self._free()[1] < sb.MEMORY_MIN:
            raise NoVerdict(sb.NO_MEMORY)
        self._build()
        self._go_on()           # a build takes minutes
        try:
            got = self._run(["docker", "run", "--rm", "--name", CONTAINER, *LIMITS, *args], timeout=TIMEOUT_S,
                            stop=self._busy)
        except subprocess.TimeoutExpired as err:
            self._remove()      # ending the client leaves the container
            raise TimeLimit("a test reached the time limit") from err
        except Stopped:
            self._remove()
            raise
        if got.returncode in _DOCKER_FAILED:
            raise NoVerdict(f"a container ended with {got.returncode}")
        return got

    def _wheelhouse(self, set_dir: str, releases: list[dict]) -> dict[tuple, dict[str, str]]:
        """(library, version) -> the wheels that the VM has: the bundles of the releases and the frozen sets. A set can
        have a file for each Python: pip takes the right one."""
        out: dict[tuple, dict[str, str]] = {}
        for i, release in enumerate(releases):
            folder = os.path.join(self._job, f"bundle-{i}")
            try:
                with tarfile.open(release["wheels"]) as tar:
                    tar.extractall(folder, filter="data")
                names = os.listdir(folder)
            except (OSError, tarfile.TarError) as err:
                raise NoVerdict(f"the wheels of a release: {type(err).__name__}") from err
            for name in names:
                try:
                    library, version, *_ = parse_wheel_filename(name)
                except InvalidWheelFilename:
                    continue
                out.setdefault((library, version), {})[name] = os.path.join(folder, name)
        for index in glob.glob(os.path.join(glob.escape(os.path.dirname(set_dir)), "*", "index.json")):
            for e in wake_rates._load(index).get("packages", []):
                path = os.path.join(os.path.dirname(index), "pool", e["sha256"] + ".whl")
                if os.path.isfile(path):
                    out.setdefault((e["name"], Version(e["version"])), {})[e["filename"]] = path
        return out

    def _env(self, libs: dict, today: bool) -> str:
        """A folder with exactly these libraries. One for each list; a wheel that the VM has not comes from PyPI."""
        folder = os.path.join(self.envs, _sha(self._image_id(), libs))
        done = os.path.join(folder, ".complete")
        if os.path.exists(done):
            os.utime(done)
            return folder
        shutil.rmtree(folder, ignore_errors=True)
        if shutil.disk_usage(self.root).free < pk.FREE_MIN:
            raise NoVerdict("less than 3 GB is free on the disk of the VM")
        os.makedirs(folder)
        house = tempfile.mkdtemp(prefix="wheels-", dir=self._job)
        missing = False
        for name, version in libs.items():
            found = self._wheels.get((name, Version(version)), {})
            missing = missing or not found
            for filename, path in found.items():
                _link(path, os.path.join(house, filename))
        source = ["--only-binary=:all:"] if missing else ["--no-index"]
        try:
            got = self._docker([*([] if missing else ["--network", "none"]), "-v", f"{house}:/wheels:ro",
                                "-v", f"{folder}:/env", IMAGE, *WITH_MODELS, "pip", "install", "-q", "--no-deps", "--no-cache-dir",
                                *source, "--find-links", "/wheels", "--target", "/env",
                                *(f"{n}=={v}" for n, v in sorted(libs.items()))])
        except TimeLimit as err:
            raise NoVerdict("pip reached the time limit") from err
        if got.returncode != 0:
            # the old libraries run on a satellite; the network, the disk and docker can fail
            if today or missing or _PIP_REFUSES not in got.stderr:
                raise NoVerdict("a folder of libraries could not be made")
            raise NotInstalled
        os.sync()       # a cut of the power must not leave the mark without the files
        open(done, "w").close()
        return folder

    def _prune(self) -> None:
        def used(name: str) -> float:
            try:
                return os.path.getmtime(os.path.join(self.envs, name, ".complete"))
            except OSError:
                return 0.0

        for name in sorted(os.listdir(self.envs), key=used, reverse=True)[ENVS_KEPT:]:
            with contextlib.suppress(FileNotFoundError):      # first: a stop in the middle leaves a part of the files
                os.remove(os.path.join(self.envs, name, ".complete"))
            shutil.rmtree(os.path.join(self.envs, name), ignore_errors=True)
