"""The tests of a set of Python libraries on the VM (spec 2026-12-23 §6): the program tests of each release in use and
the wake word scores, in emulated arm64 containers without a network.

It runs inside look() of the Python lane, after the packages lane. It can take hours, so each container is a step whose
result is kept: a stop for an OTA, a restart or a set that closes again does not run it twice. `check` gives
{library: why} of what must stay out, and raises NoVerdict when nothing can be said now.

No clip and no score goes to a record or to the log: only `worst` and `changed`.
"""
from __future__ import annotations

import glob
import hashlib
import io
import json
import logging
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

from .. import wake_rates
from ..ota.repo import RepoError
from . import packages as pk
from . import proof as pr

LOG = logging.getLogger("friday_server_agent.system_ota")

IMAGE = "friday-system-tests:1"
CONTAINER = "friday-system-tests"           # one name: never two at a time
PYTHON = "3.13"                             # of the image, and of a satellite
DOCKERFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image", "Dockerfile")
SCORES_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_scores.py")
LIMITS = ["--platform", "linux/arm64", "--cpus", "1", "--memory", "2g", "--cpu-shares", "128"]   # spec §6
TIMEOUT_S = 3 * 3600                        # the program tests took 43 min here
BUILD_TIMEOUT_S = 3600
SCORE_DIFF = 0.01
CLIPS_MAX, CLIPS_MIN = 200, 20
SCORE_BATCH = 50                            # 200 clips take 1.5 h: an OTA gets its turn between batches
GROUPS_MAX = 6
AGAIN = 2                                   # the emulator is slow, and some tests have time limits
ENVS_KEPT = 2
KEPT_S = 30 * 24 * 3600                     # results of steps
# what a test tree takes from the clone; the sounds and the vendor files come from the satellite package
SOURCES = ["satellite", "agents/satellite", "agents/common", "agents/server", "tests/__init__.py", "tests/agents",
           "pyproject.toml", "vault/manifest.json", "ota/release.json"]
SUITES = ("program", "agent")
CRASHED = "(crashed)"
_DOCKER_FAILED = (125, 126, 127, 137)       # docker itself, or the memory limit: nothing about the libraries


class NoVerdict(pk.AptError):
    """A test that could not be run to its end. It runs again at a later look."""


class Stopped(NoVerdict):
    """An OTA installation or an image build goes first."""


class NotInstalled(Exception):
    pass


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
    try:
        with os.scandir(folder) as found:
            clips = [(e.stat().st_mtime, e.path) for e in found if e.name.endswith(".wav")
                     and not e.name.startswith("contexto_") and e.is_file(follow_symlinks=False)]
    except OSError:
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
    def __init__(self, folder: str, releases: Callable[[], dict[str, str]], clips: Callable[[str], list[str]] = newest_clips,
                 *, source: Callable[[str, list], bytes], busy: Callable[[], bool],
                 models: Callable[[str], list[Word]] = wake_words, run=subprocess.run):
        """`folder`: <files>/lanes/python. `releases()`: tag -> folder of the satellite package (meta.json,
        satellite.tar.gz), for the releases in use. `source(sha, paths)`: a tar from the clone of the repository.
        `busy()`: an OTA installation or an image build runs."""
        self.root = os.path.abspath(folder)
        self.envs = os.path.join(self.root, "envs")
        self._releases, self._clips, self._models = releases, clips, models
        self._source, self._busy, self._run = source, busy, run
        self._image = ""
        self._verdicts: dict[str, list] = {}

    def check(self, record: dict, set_dir: str, snaps: dict) -> dict[str, str]:
        """Also writes `scores` in the record: {sat_id, word, worst, changed} or {sat_id, [word], not_compared}."""
        os.makedirs(self.envs, exist_ok=True)
        self._verdicts = wake_rates._load(os.path.join(self.root, "verdicts.json"))
        record["scores"] = []
        job = tempfile.mkdtemp(prefix=".job-", dir=self.root)
        try:
            releases = self._trees(job)
            wheels = self._wheelhouse(job, set_dir, releases)
            bad: dict[str, str] = {}
            lists = []
            for sat_id, snap in sorted(snaps.items()):
                old = dict(snap.packages)
                new = self._after(record, old)
                if new == old:
                    continue
                if snap.python != PYTHON:
                    raise NoVerdict(f"a satellite has Python {snap.python}, the test image has {PYTHON}")
                groups = [{n: new[n] for n in g} for g in pr.components(
                    [n for n in new if old.get(n) != new[n]], record["depends"])]
                if (old, new) not in lists:      # satellites with the same libraries need one run of the program
                    lists.append((old, new))
                    self._hold(bad, old, new, groups, self._program(job, releases, wheels, old, new))
                self._scores(job, record, wheels, sat_id, old, new, groups, bad)
            return bad
        finally:
            shutil.rmtree(job, ignore_errors=True)
            self._prune()

    @staticmethod
    def _after(record: dict, old: dict) -> dict:
        versions: dict[str, str] = {}
        for c in record["changes"]:
            if c["name"] not in versions or Version(c["new"]) > Version(versions[c["name"]]):
                versions[c["name"]] = c["new"]
        new = dict(old)
        new.update({n: v for n, v in versions.items() if n in old and Version(v) > Version(old[n])})
        todo = [n for n in new if new[n] != old[n]]
        while todo:
            for name in record["depends"].get(todo.pop(), ()):
                if name not in new and name in versions:
                    new[name] = versions[name]
                    todo.append(name)
        return new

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

    def _trees(self, job: str) -> list[dict]:
        """One source tree for each release in use: the tests from the clone, what a satellite installs on top."""
        out = []
        for tag, folder in sorted(self._releases().items()):
            meta = wake_rates._load(os.path.join(folder, "meta.json"))
            tree = os.path.join(job, f"tree-{len(out)}")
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

    def _program(self, job: str, releases: list[dict], wheels: dict, old: dict, new: dict):
        """A probe: a test that fails with these libraries, not with the old ones, and fails each time."""
        failed: list[tuple[dict, str, list[str]]] = []      # what failed with the whole set: the search runs only that

        def probe(libs: dict) -> str | None:
            if libs == new:
                for release in releases:
                    for suite in SUITES:
                        found = self._tests(wheels, release, suite, libs, [])
                        found = self._new_only(wheels, release, suite, libs, old, found)
                        if found:
                            failed.append((release, suite, found))
                return "program tests" if failed else None
            self._env(wheels, libs, False)      # a group that does not install has no test to run
            for release, suite, ids in failed:
                if self._new_only(wheels, release, suite, libs, old, self._tests(wheels, release, suite, libs, ids)):
                    return "program tests"
            return None

        return probe

    def _new_only(self, wheels: dict, release: dict, suite: str, libs: dict, old: dict, found: list[str]) -> list[str]:
        if found:
            found = sorted(set(found) - set(self._tests(wheels, release, suite, old, found, old=True)))
        for again in range(1, AGAIN + 1):
            if found:
                found = sorted(set(found) & set(self._tests(wheels, release, suite, libs, found, again=again)))
        return found

    def _tests(self, wheels: dict, release: dict, suite: str, libs: dict, ids: list[str], *, again: int = 0,
               old: bool = False) -> list[str]:
        """The tests that failed; `ids` empty: the whole suite."""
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
                    return []
            asked = everything if not ids or CRASHED in ids else ids
            env = self._env(wheels, libs, old)
            got = self._docker(["--network", "none", "-v", f"{tree}:/src", "-v", f"{env}:/env:ro", "-w", where,
                                "-e", "PYTHONPATH=/env", "-e", "PYTHONDONTWRITEBYTECODE=1", IMAGE,
                                "python", "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider",
                                "--continue-on-collection-errors", *what, *asked])
            if got.returncode == 0:
                return []
            failed = [line.split(" ", 1)[1].split(" - ")[0] for line in got.stdout.split("\n")
                      if line.startswith(("FAILED ", "ERROR "))]
            # any other end is of the libraries: they can crash Python
            return sorted(set(failed)) if got.returncode == 1 and failed else [CRASHED]

        return self._kept(_sha("tests", self._image_id(), release["sha"], suite, libs, ids, again), step)

    # ---- the wake word scores

    def _scores(self, job: str, record: dict, wheels: dict, sat_id: str, old: dict, new: dict, groups: list[dict],
                bad: dict) -> None:
        def not_compared(why: str) -> None:
            record["scores"].append({"sat_id": sat_id, "not_compared": why})
            LOG.info("System OTA python: scores of %s not compared: %s", sat_id, why)

        clips, words = self._clips(sat_id), self._models(sat_id)
        if len(clips) < CLIPS_MIN:
            return not_compared("few clips")
        for w in words:
            if not w.model:
                record["scores"].append({"sat_id": sat_id, "word": w.word,
                                         "not_compared": "no wake word model on the VM"})
        words = [w for w in words if w.model]
        if not words:
            return not_compared("no wake word model on the VM")
        inputs = [(w.word, _file_sha(w.model), _file_sha(w.verifier)) for w in words]
        names = [os.path.basename(c) for c in clips]

        def batch(libs: dict, is_old: bool, some: list[str]) -> dict | None:
            def step():
                out = tempfile.mkdtemp(prefix="scores-", dir=job)
                request = {"clips": some, "words": []}
                for w in words:
                    _link(w.model, os.path.join(out, f"{w.word}.onnx"))
                    _link(w.verifier, os.path.join(out, f"{w.word}.pkl"))
                    request["words"].append({"word": w.word, "model": f"/job/{w.word}.onnx",
                                             "verifier": f"/job/{w.word}.pkl"})
                with open(os.path.join(out, "request.json"), "w", encoding="utf-8") as f:
                    json.dump(request, f)
                env = self._env(wheels, libs, is_old)
                got = self._docker(["--network", "none", "-v", f"{out}:/job", "-v", f"{os.path.dirname(clips[0])}:/clips:ro",
                                    "-v", f"{env}:/env:ro", "-v", f"{SCORES_SCRIPT}:/code/env_scores.py:ro",
                                    "-e", "PYTHONPATH=/env", "-e", "OMP_NUM_THREADS=1", "-e", "OPENBLAS_NUM_THREADS=1",
                                    IMAGE, "python", "/code/env_scores.py", "/job/request.json", "/job/out.json"])
                if got.returncode != 0:
                    return None
                return wake_rates._load(os.path.join(out, "out.json")) or None

            return self._kept(_sha("scores", self._image_id(), _file_sha(SCORES_SCRIPT), libs, inputs, some), step)

        def scores(libs: dict, is_old: bool = False) -> dict | None:
            found: dict[str, dict] = {}
            for i in range(0, len(names), SCORE_BATCH):
                part = batch(libs, is_old, names[i:i + SCORE_BATCH])
                if part is None:
                    return None
                for word, values in part.items():
                    found.setdefault(word, {}).update(values)
            return found

        before = scores(old, True)
        if before is None:
            return not_compared("the libraries of today give no score")
        worst: dict[str, Difference] = {}

        def probe(libs: dict) -> str | None:
            after = scores(libs)
            if after is None:
                return "no wake word score"
            found = {w.word: compare(before.get(w.word, {}), after.get(w.word, {}), w.threshold) for w in words}
            if libs == new:
                worst.update(found)
            over = [d for d in found.values() if d.worst > SCORE_DIFF or d.changed]
            if not over:
                return None
            return (f"wake word score: worst {max(d.worst for d in over):.3f}, "
                    f"changed {sum(d.changed for d in over)}")

        self._hold(bad, old, new, groups, probe)
        for word, d in sorted(worst.items()):
            record["scores"].append({"sat_id": sat_id, "word": word, "worst": d.worst, "changed": d.changed})
            LOG.info("System OTA python: %s on %s: worst %.3f, changed %d", word, sat_id, d.worst, d.changed)

    # ---- containers and folders

    def _kept(self, key: str, step):
        """The result of a step that ran to its end, this time or an earlier one. None is not kept."""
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
        if self._image == want:
            return
        got = self._run(["docker", "image", "inspect", "-f", '{{index .Config.Labels "dockerfile"}}', IMAGE],
                        capture_output=True, text=True, timeout=60)
        if got.returncode != 0 or got.stdout.strip() != want:
            self._go_on()
            built = self._run(["docker", "build", "--platform", "linux/arm64", "--label", f"dockerfile={want}",
                               "-t", IMAGE, os.path.dirname(DOCKERFILE)],
                              capture_output=True, text=True, timeout=BUILD_TIMEOUT_S)
            if built.returncode != 0:
                raise NoVerdict("the test image did not build")
        self._image = want

    def _docker(self, args: list[str]) -> subprocess.CompletedProcess:
        self._go_on()
        self._build()
        self._go_on()       # a build takes minutes
        try:
            got = self._run(["docker", "run", "--rm", "--name", CONTAINER, *LIMITS, *args],
                            capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as err:   # ending the client leaves the container
            self._run(["docker", "kill", CONTAINER], capture_output=True, timeout=60)
            raise NoVerdict("a test reached the time limit") from err
        if got.returncode in _DOCKER_FAILED:
            raise NoVerdict(f"a container ended with {got.returncode}")
        return got

    def _wheelhouse(self, job: str, set_dir: str, releases: list[dict]) -> dict:
        """(library, version) -> a wheel that the VM has: the bundles of the releases and the frozen sets."""
        out = {}
        for i, release in enumerate(releases):
            folder = os.path.join(job, f"bundle-{i}")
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
                out[library, version] = (os.path.join(folder, name), name)
        for index in glob.glob(os.path.join(glob.escape(os.path.dirname(set_dir)), "*", "index.json")):
            for e in wake_rates._load(index).get("packages", []):
                path = os.path.join(os.path.dirname(index), "pool", e["sha256"] + ".whl")
                if os.path.isfile(path):
                    out[e["name"], Version(e["version"])] = (path, e["filename"])
        return out

    def _env(self, wheels: dict, libs: dict, old: bool) -> str:
        """A folder with exactly these libraries. One for each list; a wheel that the VM has not comes from PyPI."""
        folder = os.path.join(self.envs, _sha(self._image_id(), libs))
        done = os.path.join(folder, ".complete")
        if os.path.exists(done):
            os.utime(done)
            return folder
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        house = tempfile.mkdtemp(prefix=".wheels-", dir=self.root)
        try:
            missing = False
            for name, version in libs.items():
                if found := wheels.get((name, Version(version))):
                    _link(found[0], os.path.join(house, found[1]))
                else:
                    missing = True
            source = ["--only-binary=:all:"] if missing else ["--no-index"]
            got = self._docker([*([] if missing else ["--network", "none"]), "-v", f"{house}:/wheels:ro",
                                "-v", f"{folder}:/env", IMAGE, "pip", "install", "-q", "--no-deps", "--no-cache-dir",
                                *source, "--find-links", "/wheels", "--target", "/env",
                                *(f"{n}=={v}" for n, v in sorted(libs.items()))])
        finally:
            shutil.rmtree(house, ignore_errors=True)
        if got.returncode != 0:
            shutil.rmtree(folder, ignore_errors=True)
            if old or missing:      # the old libraries run on a satellite, and the network can fail
                raise NoVerdict("a folder of libraries could not be made")
            raise NotInstalled
        open(done, "w").close()
        return folder

    def _prune(self) -> None:
        def used(name: str) -> float:
            try:
                return os.path.getmtime(os.path.join(self.envs, name, ".complete"))
            except OSError:
                return 0.0

        for name in sorted(os.listdir(self.envs), key=used, reverse=True)[ENVS_KEPT:]:
            shutil.rmtree(os.path.join(self.envs, name), ignore_errors=True)
