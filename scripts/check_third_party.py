#!/usr/bin/env python3
"""CI check: every third-party item the repository uses is declared in third_party.json (spec 2026-12-23 §10).

What it reads (offline, standard library only):
- apt: `apt-get install` / `apt install` in *.sh and Dockerfile* files of the product folders;
- pip: the names of `pip install` in Dockerfiles, and the libraries that satellite/, agents/ and voice_gateway/
  import and that a lock file of those folders pins (a lock also holds indirect libraries: those need no declaration);
- image: the `FROM` images of Dockerfiles;
- download: the file that a curl/wget call with an output option fetches (its URL is in the same file);
- vault: the entries of vault/manifest.json whose source is a public address or says "upstream".
Test folders and tools/ are out. Declared items must be complete, and an apt, pip or image item must be used.

Usage: python3 scripts/check_third_party.py     (exit 1 and one line per problem)
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PRODUCT_DIRS = ("satellite", "agents", "server", "scripts", "hypervisor", "voice_gateway", "ota")
IMPORT_DIRS = ("satellite", "agents", "voice_gateway")
SKIP_PARTS = {"tests", "test", "tools", "vendor", "__pycache__"}

KINDS = ("apt", "pip", "npm", "image", "file", "firmware")
TARGETS = ("satellite", "server")
MODES = ("auto", "button", "notice", "ota")
BOARDS = (None, "jabra", "xvf3800")
FIELDS = ("name", "target", "kind", "source", "mode", "test", "way_back", "board", "stage")

# Import name -> distribution name, where the two differ (a dotted prefix that is not listed is tried as
# distribution name with "." and "_" read as "-": google.genai -> google-genai).
MODULE_DISTRIBUTION = {"usb": "pyusb", "pipecat": "pipecat-ai"}
# stage.sh writes the satellite's common apt items of the inventory to this list, and customize-chroot.sh installs it:
# those items are installed by the image, though no install line names them.
APT_LIST_FILE = "apt-packages.txt"
# Words after `pip install` that are not dependencies. `pip` is the installer upgrading itself.
PIP_EXCEPTIONS = {"pip": "the installer upgrades itself, it is not a dependency"}

APT_RE = re.compile(r"\bapt(?:-get)?\s+install\b(.*)")
PIP_RE = re.compile(r"\bpip3?\s+install\b(.*)")
FROM_RE = re.compile(r"^FROM\s+(\S+)")
IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][\w.]*)")
DOWNLOAD_RE = re.compile(r"\b(?:curl|wget)\b.*(?:\s-[a-zA-Z]*[oO]\b|\s--output\b)")
URL_RE = re.compile(r"https?://[^\s\"'$`)<>]+")
LOCK_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==")
APT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]*$")
PIP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _skipped(rel: Path) -> bool:
    return bool(SKIP_PARTS & set(rel.parts)) or rel.name.startswith("test_") or rel.name.endswith("_test.py")


def _files(root: Path, dirs, pattern):
    for d in dirs:
        base = root / d
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            rel = path.relative_to(root)
            if path.is_file() and not _skipped(rel) and pattern(path):
                yield rel


def _logical_lines(text: str):
    """(line number, text) with each `\\` continuation joined to the line it continues."""
    out, start, parts = [], 0, []
    for number, line in enumerate(text.splitlines(), 1):
        if not parts:
            start = number
        if line.rstrip().endswith("\\"):
            parts.append(line.rstrip()[:-1])
            continue
        parts.append(line)
        out.append((start, " ".join(parts)))
        parts = []
    if parts:
        out.append((start, " ".join(parts)))
    return out


def _words_until_operator(rest: str) -> list[str]:
    rest = re.split(r"&&|\|\||;|\||\s#", rest, maxsplit=1)[0]
    return rest.split()


def _shell_files(root: Path):
    return _files(root, PRODUCT_DIRS, lambda p: p.suffix == ".sh" or p.name.startswith("Dockerfile"))


def _dockerfiles(root: Path):
    return _files(root, PRODUCT_DIRS, lambda p: p.name.startswith("Dockerfile"))


def apt_uses(root: Path) -> dict[str, list[str]]:
    """package name -> the places (file:line) that install it."""
    uses: dict[str, list[str]] = {}
    for rel in _shell_files(root):
        for number, line in _logical_lines((root / rel).read_text(encoding="utf-8", errors="ignore")):
            for m in APT_RE.finditer(line):
                for word in _words_until_operator(m.group(1)):
                    if not word.startswith("-") and APT_NAME_RE.match(word):
                        uses.setdefault(word, []).append(f"{rel}:{number}")
    return uses


def pip_uses(root: Path) -> dict[str, list[str]]:
    """distribution name (normalised) -> the places that install it with `pip install` in a Dockerfile."""
    uses: dict[str, list[str]] = {}
    for rel in _dockerfiles(root):
        for number, line in _logical_lines((root / rel).read_text(encoding="utf-8", errors="ignore")):
            for m in PIP_RE.finditer(line):
                for word in _words_until_operator(m.group(1)):
                    word = word.strip("\"'")
                    if word.startswith("-") or "/" in word or word.endswith((".lock", ".txt")):
                        continue
                    if word in PIP_EXCEPTIONS:
                        continue
                    name = re.split(r"[\[=<>!~@]", word, maxsplit=1)[0]
                    if PIP_NAME_RE.match(name):
                        uses.setdefault(norm(name), []).append(f"{rel}:{number}")
    return uses


def base_images(root: Path) -> dict[str, list[str]]:
    """image reference of each FROM -> the places."""
    uses: dict[str, list[str]] = {}
    for rel in _dockerfiles(root):
        for number, line in enumerate((root / rel).read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            m = FROM_RE.match(line)
            if m:
                uses.setdefault(m.group(1), []).append(f"{rel}:{number}")
    return uses


def lock_names(root: Path) -> set[str]:
    names: set[str] = set()
    for rel in _files(root, IMPORT_DIRS, lambda p: p.suffix == ".lock"):
        for line in (root / rel).read_text(encoding="utf-8").splitlines():
            m = LOCK_RE.match(line)
            if m:
                names.add(norm(m.group(1)))
    return names


def imported_distributions(root: Path, locked: set[str]) -> dict[str, list[str]]:
    """direct libraries: a module imported from a product folder whose distribution a lock pins."""
    found: dict[str, list[str]] = {}
    for rel in _files(root, IMPORT_DIRS, lambda p: p.suffix == ".py"):
        for number, line in enumerate((root / rel).read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            m = IMPORT_RE.match(line)
            if not m:
                continue
            parts = m.group(1).split(".")
            for k in range(len(parts), 0, -1):
                prefix = ".".join(parts[:k])
                dist = norm(MODULE_DISTRIBUTION.get(prefix) or prefix)
                if dist in locked:
                    found.setdefault(dist, []).append(f"{rel}:{number}")
                    break
    return found


def download_urls(root: Path):
    """(file, basename) of each file URL in a file that also downloads something to disk."""
    for rel in _shell_files(root):
        lines = (root / rel).read_text(encoding="utf-8", errors="ignore").splitlines()
        if not any(DOWNLOAD_RE.search(line) for line in lines):
            continue
        for url in sorted(set(URL_RE.findall("\n".join(lines)))):
            base = url.rstrip("/").rsplit("/", 1)[-1]
            if "." in base:  # a file (with an extension), not a host or an API path
                yield rel, base, url


def _covered(basename: str, items) -> bool:
    return any(isinstance(it, dict) and (basename in str(it.get("name", "")) or basename in str(it.get("source", "")))
               for it in items)


def _check_items(items) -> list[str]:
    problems: list[str] = []
    seen = set()
    for index, it in enumerate(items):
        if not isinstance(it, dict):
            problems.append(f"item {index}: not an object")
            continue
        label = it.get("name") or f"item {index}"
        for field in FIELDS:
            if field not in it:
                problems.append(f"{label}: field '{field}' is missing")
            elif field != "board" and (it[field] in ("", None) or it[field] == []):
                problems.append(f"{label}: field '{field}' is empty")
        if it.get("kind") not in KINDS:
            problems.append(f"{label}: kind '{it.get('kind')}' is not one of {', '.join(KINDS)}")
        if it.get("target") not in TARGETS:
            problems.append(f"{label}: target '{it.get('target')}' is not satellite or server")
        if it.get("mode") not in MODES:
            problems.append(f"{label}: mode '{it.get('mode')}' is not one of {', '.join(MODES)}")
        if it.get("board") not in BOARDS:
            problems.append(f"{label}: board '{it.get('board')}' is not null, jabra or xvf3800")
        if it.get("stage") not in (1, 2, 3):
            problems.append(f"{label}: stage '{it.get('stage')}' is not 1, 2 or 3")
        key = (it.get("kind"), it.get("name"), it.get("target"))
        if key in seen:
            problems.append(f"{label}: declared twice for the same target")
        seen.add(key)
    return problems


def check(root: Path) -> list[str]:
    path = root / "third_party.json"
    if not path.is_file():
        return ["third_party.json is missing"]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"third_party.json is not valid JSON: {exc}"]
    if doc.get("schema") != 1 or not isinstance(doc.get("items"), list):
        return ["third_party.json must be {\"schema\": 1, \"items\": [...]}"]
    items = doc["items"]
    problems = _check_items(items)
    by_kind: dict[str, list[dict]] = {}
    for it in items:
        if isinstance(it, dict):
            by_kind.setdefault(it.get("kind"), []).append(it)

    # apt: every installed package is declared, and every declared apt item is installed by some script
    apt = apt_uses(root)
    declared_apt = {it.get("name") for it in by_kind.get("apt", [])}
    for pkg, places in sorted(apt.items()):
        if pkg not in declared_apt:
            problems.append(f"{places[0]}: apt package {pkg} has no declaration in third_party.json")
    installed = set(apt)
    if any(APT_LIST_FILE in (root / rel).read_text(encoding="utf-8", errors="ignore") for rel in _shell_files(root)):
        installed |= {it.get("name") for it in by_kind.get("apt", []) if it.get("target") == "satellite"}
    for pkg in sorted(declared_apt - installed):
        problems.append(f"apt item {pkg} is installed by no apt-get install line")

    # pip: direct libraries of the product folders and the packages of Dockerfile pip installs
    pip = pip_uses(root)
    direct = imported_distributions(root, lock_names(root))
    used_pip = {**direct, **pip}
    declared_pip = {norm(str(it.get("name"))) for it in by_kind.get("pip", [])}
    for dist, places in sorted(used_pip.items()):
        if dist not in declared_pip:
            problems.append(f"{places[0]}: library {dist} has no declaration in third_party.json")
    for dist in sorted(declared_pip - set(used_pip)):
        problems.append(f"pip item {dist} is used by no import, lock or Dockerfile")

    # image: every FROM is declared, and every declared image is a FROM or a file URL of a download
    froms = base_images(root)
    downloads = list(download_urls(root))
    declared_images = by_kind.get("image", [])
    for ref, places in sorted(froms.items()):
        if not any(it.get("name") == ref for it in declared_images):
            problems.append(f"{places[0]}: base image {ref} has no declaration in third_party.json")
    for it in declared_images:
        used = it.get("name") in froms or any(_covered(base, [it]) for _, base, _ in downloads)
        if not used:
            problems.append(f"image item {it.get('name')} is used by no FROM and no download")

    # download: a file fetched by curl or wget is declared (by the basename of its URL)
    for rel, base, _ in downloads:
        if not _covered(base, items):
            problems.append(f"{rel}: file {base} is downloaded and has no declaration in third_party.json")

    # vault: an entry from a public address (or upstream) is declared
    manifest = root / "vault" / "manifest.json"
    if manifest.is_file():
        for key, meta in sorted(json.loads(manifest.read_text(encoding="utf-8")).get("files", {}).items()):
            source = str(meta.get("source", ""))
            if re.search(r"https?://", source) or "upstream" in source.lower():
                if not _covered(os.path.basename(key), items):
                    problems.append(f"vault file {key} comes from a public source and has no declaration")
    return problems


def main(argv: list[str]) -> int:
    problems = check(ROOT)
    for line in problems:
        print(f"third_party: {line}")
    if problems:
        print(f"{len(problems)} problem(s): declare the item in third_party.json (mode, test, way back)")
        return 1
    print("third_party: every third-party item is declared")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
