"""A new image of the release that runs, made and tested on the VM (spec 2026-12-23 §6, §9): the work of server_part.py
that takes minutes. It never touches the container of the voice.

Two kinds of failure: SetFailed is a verdict about the set, and pk.AptError says nothing about it (no network, no answer,
a limit of the machine), so the same set is tried again later.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from typing import Callable

from packaging.requirements import Requirement
from packaging.version import Version

from . import packages as pk
from . import pypi
from .look import _OUR_PATH

LOG = logging.getLogger("friday_server_agent.system_ota")
# No dash in the name: systemd puts `a-b.slice` inside `a.slice`, and docker then uses another group, with no limits.
SLICE = "friday_sota.slice"
MEMORY_MIN = 3 * 1024 ** 3          # this build, or a test of the satellites, may use 2 GB, and the VM has no swap
MEMORY_LOW = 1024 ** 3              # under this, another program needs it more than a build
NO_MEMORY = "memory: less than 3 GB free on the VM"
LIMITS = ("CPUQuota=100%", "MemoryMax=2G", "CPUWeight=10", "IOWeight=10")
RUN_NAME = "friday-system-run"       # one container at a time
IMAGES = re.compile(r".+-s\d{4}\.\d{2}\.\d{2}(\.\d+)?")    # the tags of our images; a release has its own
ANSWER_TIMEOUT_S = 900
TESTS_TIMEOUT_S = 3600
BUILD_TIMEOUT_S = 2 * 3600           # 4 min on a free machine; much more on one core that others use
PIP = ("/opt/pc/bin/python", "-m", "pip", "--disable-pip-version-check")
_PIN = re.compile(r"(?m)^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[([^\]]*)\])?==([^\s;#\\]+)")
_BAD_TEST = re.compile(r"(?m)^(?:FAIL|ERROR): \S+ \((?:unittest\.loader\._FailedTest\.)?([\w.]+)\)")
_RAN = re.compile(r"(?m)^Ran ([1-9]\d*) tests? in")
# what a build says when the network or the machine failed, and not the set
_NO_VERDICT = re.compile(
    r"(?i)temporary failure|could not resolve|failed to resolve source|failed to fetch|name resolution|timed out"
    r"|(?:read|connect)timeouterror|(?:i/o|handshake|network) timeout|timeout was reached|deadline exceeded|\betimedout\b"
    r"|connection (?:reset|refused|broken|aborted)|network is unreachable|\beconnreset\b|\beai_again\b|\benotfound\b|bad"
    r" gateway|service unavailable|too many requests|no space left|exit code: 137|cannot connect to the docker daemon")


# Every module of the agent, and the libraries that it loads only when it needs them (a name that is not installed is one
# of our own, found by its folder at that moment: what a library lacks is for `pip check`).
# `env_*` run only inside the test container of the satellites, with its libraries.
IMPORT_AGENT = """
import ast, importlib, importlib.util, pathlib, pkgutil
import friday_agent_core, friday_server_agent
for root in (friday_agent_core, friday_server_agent):
    for m in pkgutil.walk_packages(root.__path__, root.__name__ + "."):
        if not m.name.rpartition(".")[2].startswith("env_"):
            importlib.import_module(m.name)
    for path in pathlib.Path(root.__path__[0]).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \\
                [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
            for name in {n.partition(".")[0] for n in names}:
                if importlib.util.find_spec(name):
                    importlib.import_module(name)
"""


class SetFailed(Exception):
    """This set does not work: it is not built again with the same versions."""


class Stopped(pk.AptError):
    """Something else needs the machine: neither a verdict nor a try."""


def run_docker(cmd: list[str], timeout: float, stop: threading.Event) -> subprocess.CompletedProcess:
    """A child of the agent, so the end of the agent also ends a build. The limits are those of SLICE."""
    child = subprocess.Popen(["nice", "-n", "19", "ionice", "-c", "3", *cmd], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
    end = time.monotonic() + timeout
    while True:
        try:
            out, err = child.communicate(timeout=1)
            return subprocess.CompletedProcess(cmd, child.returncode, out, err)
        except subprocess.TimeoutExpired:
            if not stop.is_set() and time.monotonic() < end:
                continue
        os.killpg(child.pid, signal.SIGTERM)        # docker is more than one process, and it then ends the build
        try:
            child.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout)


def free() -> tuple[int, int]:
    """(bytes free on the disk of the images, bytes of memory that can be used)."""
    with open("/proc/meminfo", encoding="ascii") as f:
        memory = re.search(r"MemAvailable:\s+(\d+) kB", f.read())
    return shutil.disk_usage("/var/lib/docker").free, int(memory[1]) * 1024 if memory else 0


def pins(lock: str) -> dict[str, str]:
    """name -> version of a lock file."""
    return {pypi.name_of(name): str(Version(version)) for name, _, version in _PIN.findall(lock)}


def extras_of(requirements: str) -> dict[str, set[str]]:
    """name -> the extras that a requirements file asks for."""
    return {pypi.name_of(name): {e.strip() for e in extras.split(",")}
            for name, extras, _ in _PIN.findall(requirements) if extras}


def lock_of(wheels: dict[str, pypi.Wheel]) -> str:
    """With the hash of each file: pip then takes the file that waited its week, and not one that was added later to the
    same version."""
    return "".join(f"{w.name}=={w.version} --hash=sha256:{w.sha256}\n" for _, w in sorted(wheels.items()))


def _why(text: str) -> str:
    """The first line that names the error, without our paths."""
    lines = [re.sub(r"^#\d+ (?:[\d.]+ )?", "", line).strip() for line in text.splitlines()]
    found = [line for line in lines if re.match(r"(?i)(npm )?error\b|E: ", line)] or [line for line in lines if line]
    return _OUR_PATH.sub("(file)", found[0] if found else "no message")[:200]


class ServerBuild:
    def __init__(self, folder: str, run: Callable = run_docker):
        self.folder, self._start = folder, run        # the output of the last build stays there, for a person
        self.stop = threading.Event()                 # ends what runs now; look() clears it

    def _run(self, cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
        try:
            if not self.stop.is_set():
                out = self._start(cmd, timeout, self.stop)
                # systemd ends the children of the agent with it: a command can fail before the stop is said
                if not (out.returncode and self.stop.wait(1)):
                    return out
        except subprocess.TimeoutExpired:
            if not self.stop.is_set():
                raise
        raise Stopped("the machine is needed for another update")

    def _docker(self, *args: str, timeout: float = ANSWER_TIMEOUT_S) -> str:
        try:
            out = self._run(["docker", *args], timeout)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise pk.AptError(f"docker {args[0]}: {type(err).__name__}") from None
        if out.returncode:
            raise pk.AptError(f"docker {args[0]}: {_why(out.stderr)}")
        return out.stdout

    def limit(self) -> None:
        """One core, 2 GB and the last place in the queue, for all that runs in our images."""
        for cmd in (["systemctl", "set-property", "--runtime", SLICE, *LIMITS], ["systemctl", "start", SLICE]):
            try:
                if self._run(cmd, 60).returncode:
                    raise OSError
            except (OSError, subprocess.TimeoutExpired):
                raise pk.AptError("limits: systemd did not make the group") from None

    def _inside(self, image: str, *cmd: str, network: bool = False, options: tuple[str, ...] = (),
                timeout: float = ANSWER_TIMEOUT_S) -> subprocess.CompletedProcess:
        """Runs `cmd` in a container that is thrown away. Nothing of the house is in it."""
        self._forget_run()
        try:
            out = self._run(["docker", "run", "--rm", "--init", "--name", RUN_NAME, "--cgroup-parent", SLICE,
                             *(() if network else ("--network", "none")), *options, "--entrypoint", cmd[0], image,
                             *cmd[1:]], timeout)
        except Stopped:
            self._forget_run()              # the end of the client does not end the container
            raise
        except (OSError, subprocess.TimeoutExpired) as err:
            self._forget_run()
            raise pk.AptError(f"{cmd[0].rsplit('/', 1)[-1]} in the image: {type(err).__name__}") from None
        if out.returncode in (125, 137):    # docker could not start it, or the memory limit ended it
            raise pk.AptError(f"{cmd[0].rsplit('/', 1)[-1]} in the image: ended with {out.returncode}")
        return out

    def _forget_run(self) -> None:
        try:
            self._start(["docker", "rm", "-f", RUN_NAME], 60, threading.Event())      # also after a stop
        except (OSError, subprocess.TimeoutExpired):
            pass

    # ---- what there is

    def base(self, name: str, known: dict | None) -> dict:
        """{"digest", "layers"} of the newest base image. Downloaded only when it is not the `known` one."""
        found = re.search(r"sha256:[0-9a-f]{64}", self._docker(
            "buildx", "imagetools", "inspect", name, "--format", "{{.Manifest.Digest}}"))
        if not found:
            raise pk.AptError(f"docker buildx: no digest of {name}")
        if known and known["digest"] == found[0]:
            return known
        ref = f"{name}@{found[0]}"
        self._docker("pull", "-q", ref)
        if known:
            try:
                self._docker("rmi", f"{name}@{known['digest']}")
            except pk.AptError:         # somebody removed it, or uses it
                pass
        return {"digest": found[0], "layers": self.layers(ref)}

    def layers(self, image: str) -> list[str]:
        return json.loads(self._docker("image", "inspect", image, "--format", "{{json .RootFS.Layers}}"))

    def libraries(self, image: str) -> dict[str, str]:
        """name -> version of the voice gateway, without what only builds it (server/image/requirements-build.txt)."""
        out = self._inside(image, *PIP, "list", "--format", "json")
        if out.returncode:
            raise pk.AptError(f"pip in the image: {_why(out.stderr)}")
        return {pypi.name_of(p["name"]): str(Version(p["version"])) for p in json.loads(out.stdout)
                if p["name"] not in ("pip", "setuptools", "wheel")}

    def packages(self, image: str) -> dict[str, tuple[str, str, str]]:
        """name -> (version, source package, its version) of the Debian packages."""
        out = self._inside(image, "dpkg-query", "-W", "-f",
                           "${Package} ${Version} ${source:Package} ${source:Version}\\n")
        found = {parts[0]: tuple(parts[1:]) for line in out.stdout.splitlines() if len(parts := line.split()) == 4}
        if out.returncode or not found:
            raise pk.AptError(f"dpkg in the image: {_why(out.stderr)}")
        return found

    def upgrades(self, image: str) -> dict[str, tuple[str, str, str]]:
        """name -> (old, new, origin) of what `apt-get upgrade` of the Dockerfile would change now."""
        # without the option, a source that does not answer looks like "nothing new"
        out = self._inside(image, "sh", "-c", "apt-get -qq -o APT::Update::Error-Mode=any update "
                                              "&& apt-get -s upgrade", network=True)
        if out.returncode:
            raise pk.AptError(f"apt: {_why(out.stderr)}")
        return {m[1]: (m[2] or "", m[3], m[4].strip())
                for line in out.stdout.splitlines() if (m := pk._INST.match(line))}

    # ---- a new image

    def build(self, image: str, tree: str, *, base: str, number: str, release: str, sha: str, lock: str) -> None:
        """Builds `image` from the files of the release in `tree`, with another base and another lock."""
        context = os.path.join(os.path.dirname(tree), "context")
        shutil.rmtree(context, ignore_errors=True)
        recipe = ["env", "FRIDAY_NO_BUILD=1", f"FRIDAY_IMAGE_DIR={context}", f"FRIDAY_VERSION_LINE={release} {sha}",
                  "bash", os.path.join(tree, "server", "image", "install.sh")]
        try:
            out = self._run(recipe, 60)
            if out.returncode:
                raise pk.AptError(f"sources: {_why(out.stderr)}")
            with open(os.path.join(context, "requirements.lock"), "w", encoding="utf-8") as f:
                f.write(lock)
            labels = {"sha": sha, "release": release, "set": number, "lock": hashlib.sha256(lock.encode()).hexdigest()}
            out = self._run(["docker", "build", "--progress", "plain", "--cgroup-parent", SLICE,
                             "--build-arg", f"BASE={base}", "--build-arg", f"SYSTEM_SET={number}",
                             *(arg for name, value in labels.items() for arg in ("--label", f"friday.{name}={value}")),
                             "-t", image, context], BUILD_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise pk.AptError(f"build: {type(err).__name__}") from None
        finally:
            shutil.rmtree(context, ignore_errors=True)
        if out.returncode:
            said = out.stderr + out.stdout
            with open(os.path.join(self.folder, "build.log"), "w", encoding="utf-8") as f:
                f.write(said)
            raise (pk.AptError if _NO_VERDICT.search(said) else SetFailed)(f"build: {_why(said)}")

    def test(self, image: str, today: str, tree: str, gateway: str, stay: set[str]) -> None:
        """The tests of the release in the new image, with no network. `today`: the image that runs; `gateway`: the
        files of the voice gateway that runs, which can be of a newer release than the image."""
        old, new = self.libraries(today), self.libraries(image)
        for name in sorted(old.keys() & new.keys()):
            if name in stay and new[name] != old[name] or Version(new[name]) < Version(old[name]):
                raise SetFailed(f"versions: {name} {old[name]} became {new[name]}")
        broken = self._inside(image, *PIP, "check")
        declared = {Requirement(item["requirement"]).name for item in pypi.exceptions()["overrides"]}
        lines = [line for line in broken.stdout.splitlines() if not any(name in line for name in declared)]
        if broken.returncode and lines:
            raise SetFailed(f"pip check: {lines[0]}"[:200])
        for script in ("test_openclaw_pin.sh", "test_python_version.sh"):
            out = self._inside(image, "bash", f"/release/server/image/{script}", options=("-v", f"{tree}:/release:ro"))
            if out.returncode:
                failed = [line for line in out.stdout.splitlines() if line.startswith("FALHA")]
                raise SetFailed(f"{script}: {failed[0] if failed else 'failed'}"[:200])
        # Only a new failure counts: some tests ask for the machine of a developer, and one with a time limit can fail once
        if failed := self._gateway(image, gateway):
            failed = self._gateway(image, gateway, failed)
        if failed and (failed := failed - self._gateway(today, gateway, failed)):
            raise SetFailed(f"gateway tests: {', '.join(sorted(failed))}"[:200])

    def test_agent(self, folder: str, tree: str, lock: str) -> None:
        """The libraries of `lock` with the agent of `tree`, in a venv of its own in `folder`. On the machine and not in an
        image: the Python and the system libraries are then those that the agent has."""
        venv, limits = os.path.join(folder, "agent-venv"), ["systemd-run", "--scope", "--quiet", "--slice", SLICE]
        recipe = os.path.join(folder, "agent.lock")
        pk._write(recipe, lock)
        steps = ((["python3", "-m", "venv", "--clear", venv], "venv"),
                 ([f"{venv}/bin/pip", "--disable-pip-version-check", "install", "-q", "--no-cache-dir", "-r", recipe], "pip"),
                 ([f"{venv}/bin/pip", "--disable-pip-version-check", "check"], "pip check"),
                 (["env", f"PYTHONPATH={tree}/agents/server:{tree}/agents/common", "PYTHONDONTWRITEBYTECODE=1",
                   f"{venv}/bin/python", "-c", IMPORT_AGENT], "import"))
        try:
            for cmd, what in steps:
                out = self._run([*limits, *cmd], ANSWER_TIMEOUT_S)
                if out.returncode:
                    said = out.stdout + out.stderr
                    if what == "import":        # the last line of a traceback is the error
                        said = said.strip().rpartition("\n")[2]
                    no_answer = what == "venv" or out.returncode in (-9, 137) or what == "pip" and _NO_VERDICT.search(said)
                    raise (pk.AptError if no_answer else SetFailed)(f"agent {what}: {_why(said)}")
        except (OSError, subprocess.TimeoutExpired) as err:
            raise pk.AptError(f"agent: {type(err).__name__}") from None
        finally:
            shutil.rmtree(venv, ignore_errors=True)

    def _gateway(self, image: str, tree: str, only: set[str] = frozenset()) -> set[str]:
        """The tests of the voice gateway that fail."""
        out = self._inside(image, "/opt/pc/bin/python", "-m", "unittest", "-q", *sorted(only), options=(
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "FRIDAY_LOCAL_CONFIG=/w/local.example.env",
            "-v", f"{tree}/voice_gateway:/w", "-w", "/w"), timeout=TESTS_TIMEOUT_S)
        said = out.stderr + out.stdout
        found = set(_BAD_TEST.findall(said))
        if not _RAN.search(said) or out.returncode and not found:
            raise SetFailed(f"gateway tests: {_why(said)}")
        return found if out.returncode else set()

    # ---- the disk

    def tidy(self, keep: set[str]) -> None:
        """Removes our images that are not in `keep` (tags), and what the builder kept. An image of a release is not
        ours. The builder cannot say which build a part of its cache is of, so the limit is its age: what no build used
        for a day. What an image still uses stays, and a set builds everything again in any case."""
        try:
            for tag in self._docker("images", "friday", "--format", "{{.Tag}}").split():
                if IMAGES.fullmatch(tag) and tag not in keep:
                    try:
                        self._docker("rmi", f"friday:{tag}")
                    except pk.AptError as err:      # a container of somebody uses it: the others still go
                        LOG.warning("System OTA: old image not removed: %s", err)
            self._docker("builder", "prune", "-f", "--filter", "until=24h")
        except pk.AptError as err:
            LOG.warning("System OTA: disk not cleaned: %s", err)
