"""Refresh the lock files of the repository from PyPI. A person runs it once for each release.

Each group of lock files is resolved in one `uv pip compile` call: every library gets its version in the lock as a floor
(`name>=version`), so nothing goes down; the `ota` items of the inventory and the libraries that have only source keep
their pin (`name==version`). The new versions are written back into the same lines, with the comments, the order and the
extras of the file. `--check` only prints what would change. Needs `uv` on the PATH.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple

try:
    from packaging.version import Version
except ImportError:  # the uv environment has packaging; a plain Python may not
    Version = None

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = "agents/common/friday_agent_core/third_party.json"
# openwakeword asks for tflite-runtime, which has no build for Python 3.13; the satellite does not use it.
OVERRIDES = "tflite-runtime ; sys_platform == 'never'\n"
# Libraries that have only a source package: uv runs their setup, so they never move here, and only a server lock may
# have one. Their names are the only exception to `--only-binary :all:`.
SOURCE_ONLY = {"docopt": "no wheel is published for it; it is a small pure-Python package"}
PRE_RELEASE_RE = re.compile(r"(?:a|b|c|rc|alpha|beta|dev)\d")


class Group(NamedTuple):
    target: str  # satellite or server: which `ota` items apply to these locks
    platform: str
    locks: tuple[str, ...]  # locks that share one environment resolve together


GROUPS = (
    Group("satellite", "aarch64-manylinux_2_40",
          ("satellite/program/requirements.lock", "satellite/image/requirements.lock",
           "agents/satellite/requirements.lock")),
    Group("server", "x86_64-manylinux_2_40", ("voice_gateway/requirements.lock",)),
    Group("server", "x86_64-manylinux_2_40", ("agents/server/requirements.lock",)),
)

PIN_RE = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?P<extras>\[[^\]]*\])?==(?P<version>[^\s;#]+)")
ANSWER_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;#]+)", re.MULTILINE)

CompileFn = Callable[[str, str, list[str]], str]


class RefreshError(Exception):
    pass


def uv_compile(requirements: str, platform: str, exempt: list[str]) -> str:
    """The answer of uv for these requirements on this platform: the newest versions of 7 days ago or older, except
    the `exempt` names, which may be as new as now (an ota pin that came out this week must still resolve)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    built = sorted(SOURCE_ONLY.keys() & {name for name, _ in ANSWER_RE.findall(requirements)}
                   if platform.startswith("x86_64") else ())
    with tempfile.TemporaryDirectory() as tmp:
        source, overrides = Path(tmp, "requirements.in"), Path(tmp, "overrides.txt")
        source.write_text(requirements, encoding="utf-8")
        overrides.write_text(OVERRIDES, encoding="utf-8")
        done = subprocess.run(
            ["uv", "pip", "compile", str(source), "--override", str(overrides), "--python-version", "3.13",
             "--python-platform", platform, "--exclude-newer", "7 days", "--prerelease", "explicit",
             *[arg for name in sorted(exempt) for arg in ("--exclude-newer-package", f"{name}={now}")],
             "--only-binary", ":all:", *[arg for name in built for arg in ("--no-binary", name)],
             "--no-header", "--no-annotate"],
            capture_output=True, text=True, check=False)
    if done.returncode:
        raise RefreshError(f"uv refused the requirements for {platform}: {done.stderr.strip()}. A floor of a lock "
                           "younger than 7 days makes it fail: wait for it, or make it an ota item")
    return done.stdout


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


PEP440_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?(?:\.post(\d+))?(?:\.dev(\d+))?$")
PRE_RANK = {"a": 0, "b": 1, "rc": 2}


def _fallback_key(version: str) -> tuple:
    """Sort key of PEP 440 for a Python without packaging: dev < a < b < rc < final < post, trailing zeros ignored."""
    m = PEP440_RE.match(version)
    if not m:
        raise RefreshError(f"cannot order the version {version}")
    release = [int(part) for part in m[1].split(".")]
    while len(release) > 1 and release[-1] == 0:
        release.pop()
    if m[2]:
        pre = (PRE_RANK[m[2]], int(m[3]))
    elif m[5] and not m[4]:
        pre = (-1, 0)  # a dev release of the final version comes before the pre-releases
    else:
        pre = (3, 0)
    return (tuple(release), pre, int(m[4]) if m[4] else -1, int(m[5]) if m[5] else float("inf"))


def version_key(version: str):
    return Version(version) if Version else _fallback_key(version)


def pins(lines: list[str]) -> dict[int, tuple[str, str, str]]:
    """line index -> (normalized name, extras, version) of each pinned line."""
    out = {}
    for index, line in enumerate(lines):
        m = PIN_RE.match(line)
        if m:
            out[index] = (norm(m["name"]), m["extras"] or "", m["version"])
    return out


def ota_names(root: Path, target: str) -> set[str]:
    doc = json.loads((root / INVENTORY).read_text(encoding="utf-8"))
    return {norm(it["name"]) for it in doc["items"]
            if it["kind"] == "pip" and it["mode"] == "ota" and it["target"] == target}


def plan_group(root: Path, group: Group, compile_fn: CompileFn) -> tuple[list[str], dict[str, str]]:
    """The changes of one group, and the new text of each lock file that changes. Writes nothing."""
    ota = ota_names(root, group.target)
    pinned = ota | SOURCE_ONLY.keys()
    texts = {lock: (root / lock).read_text(encoding="utf-8").splitlines(keepends=True) for lock in group.locks}
    floors: dict[str, tuple[str, str]] = {}  # name -> (extras, the highest version in any lock of the group)
    for lines in texts.values():
        for name, extras, version in pins(lines).values():
            if name not in floors or version_key(version) > version_key(floors[name][1]):
                floors[name] = (extras, version)
    request = "".join(f"{name}{extras}=={version}\n" if name in pinned else f"{name}{extras}>={version}\n"
                      for name, (extras, version) in sorted(floors.items()))
    answer = {norm(name): version
              for name, version in ANSWER_RE.findall(compile_fn(request, group.platform, sorted(ota & set(floors))))}
    added = sorted(f"{name}=={version}" for name, version in answer.items() if name not in floors)
    if added:
        raise RefreshError(f"needs new libraries: {', '.join(added)} (add them to the lock)")

    changes, new_texts = [], {}
    for lock, lines in texts.items():
        original = "".join(lines)
        for index, (name, _, version) in pins(lines).items():
            if name in pinned or name not in answer:
                continue
            new = answer[name]
            if version_key(new) < version_key(version):
                raise RefreshError(f"{lock}: {name} {version} would go down to {new}")
            if PRE_RELEASE_RE.search(new) and not PRE_RELEASE_RE.search(version):
                raise RefreshError(f"{lock}: {name} {version} would become the pre-release {new}")
            if new != version:
                m = PIN_RE.match(lines[index])
                lines[index] = lines[index][:m.start("version")] + new + lines[index][m.end("version"):]
                changes.append(f"{lock}: {name} {version} -> {new}")
        if "".join(lines) != original:
            new_texts[lock] = "".join(lines)
    return changes, new_texts


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Refresh the lock files from PyPI (run once for each release).")
    parser.add_argument("--check", action="store_true", help="print what would change; write nothing")
    args = parser.parse_args(argv)
    if shutil.which("uv") is None:
        print("refresh_locks: uv is not installed (see https://docs.astral.sh/uv/). No lock was changed.",
              file=sys.stderr)
        return 2
    changes, new_texts = [], {}
    try:
        for group in GROUPS:
            group_changes, group_texts = plan_group(ROOT, group, uv_compile)
            changes.extend(group_changes)
            new_texts.update(group_texts)
    except RefreshError as exc:
        print(f"refresh_locks: {exc}. No lock was changed.", file=sys.stderr)
        return 1
    for change in changes:
        print(change)
    if not args.check:
        for lock, text in new_texts.items():
            (ROOT / lock).write_text(text, encoding="utf-8")
    suffix = " (check only, nothing written)" if args.check else ""
    print(f"refresh_locks: {len(changes)} change(s){suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
