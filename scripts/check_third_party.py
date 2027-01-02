"""CI check: every third-party item the repository uses is declared in the inventory (spec 2026-12-23 §10).

The inventory is agents/common/friday_agent_core/third_party.json. What the check reads (offline, standard library):
- apt, npm, pip: the `install` commands of shell files and Dockerfiles of the product folders, and the
  dependencies of package.json. A shell file is *.sh, Dockerfile* or a file whose shebang names a shell;
- pip: also every library that satellite/, agents/ or voice_gateway/ import and that is not ours or standard;
- image: the `FROM` images of Dockerfiles (an ARG of the file is read as its default);
- download: the URLs that curl, wget or `git clone` bring to the disk or to a program;
- vault: the entries of vault/manifest.json whose source is a public address or says "upstream";
- the image that the System OTA builds alone (UNATTENDED): each pip and npm install names exact versions.
A declaration covers its own target only. Test folders and tools/ are out. Declared items must be complete, and an
apt, pip, npm or image item must be used (not firmware and not stage 3: nothing installs those yet).
A word that the check cannot read (a variable) is a problem by itself.

Usage: python3 scripts/check_third_party.py     (exit 1 and one line per problem)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = "agents/common/friday_agent_core/third_party.json"

PRODUCT_DIRS = ("satellite", "agents", "server", "scripts", "hypervisor", "voice_gateway", "ota")
IMPORT_DIRS = ("satellite", "agents", "voice_gateway")
OWN_DIRS = ("satellite", "agents", "voice_gateway", "server", "scripts")
SKIP_PARTS = {"tests", "test", "tools", "node_modules", "__pycache__"}

KINDS = ("apt", "pip", "npm", "image", "file", "firmware")
TARGETS = ("satellite", "server")
MODES = ("auto", "button", "notice", "ota")
BOARDS = (None, "jabra", "xvf3800")
FIELDS = ("name", "target", "kind", "source", "mode", "test", "way_back", "board", "stage")

# Where a file runs; the first prefix wins. A file outside these (agents/common, scripts, ota) may run on either.
TARGET_OF = (("satellite/voice_lines/", "server"),  # they generate sounds with the paid voice, off the satellite
             ("satellite/", "satellite"), ("agents/satellite/", "satellite"), ("agents/server/", "server"),
             ("server/", "server"), ("voice_gateway/", "server"), ("hypervisor/", "server"))
# Import name -> distribution name, where the two differ (only the Google library that we use is under `google`).
MODULE_DISTRIBUTION = {"usb": "pyusb", "pipecat": "pipecat-ai", "google": "google-genai",
                       "livekit.local_inference": "livekit-local-inference"}
# Python files of the vault are not in git, so CI cannot read their imports: they are written here.
VAULT_IMPORTS = {"satellite/program/vendor/xvf_host.py": ("usb", "libusb_package")}
# stage.sh writes the satellite's common apt items of the inventory to apt-packages.txt, and this script installs them.
IMAGE_SCRIPT = "satellite/image/customize-chroot.sh"
LIST_RE = re.compile(r"^\s*(\w+)=\$\(cat [^)]*apt-packages\.txt[\"']?\)")
# Words after `pip install` that are not dependencies. `pip` is the installer upgrading itself.
PIP_EXCEPTIONS = {"pip": "the installer upgrades itself, it is not a dependency"}
# Requirements files hold the pins that an install reads with `pip install -r`.
REQUIREMENTS_RE = re.compile(r"^requirements[\w.-]*\.txt$")

# Libraries that are run as programs, so no import shows them: (name, target) -> the file that runs it.
RUN_AS_PROGRAM = {("uv", "server"): "agents/server/friday_server_agent/system_ota/pypi.py"}
# The System OTA builds this image with nobody there, so nothing in it is "the newest" of that moment.
UNATTENDED = "server/image/Dockerfile"
PYTHON_EXCEPTIONS = "agents/common/friday_agent_core/python_exceptions.json"

APT_RE = re.compile(r"\bapt(?:-get)?(?:\s+-o\s+\S+|\s+-\S+)*\s+install\b(.*)")
PIP_RE = re.compile(r"\bpip3?[\"']?(?:\s+-{1,2}[\w-]+)*\s+install\b(.*)")
NPM_RE = re.compile(r"\bnpm(?:\s+-{1,2}[\w-]+)*\s+(?:install|i|add)\b(.*)")
# options whose next word is their value, not a package
VALUE_OPTIONS = {"-o", "-t", "-r", "-c", "-f", "-i", "-C", "--requirement", "--constraint", "--find-links",
                 "--index-url", "--extra-index-url", "--target", "--prefix", "--registry", "--timeout", "--retries",
                 "--cache-dir", "--omit", "--include"}
COMMANDS_RE = re.compile(r"&&|\|\||;")
END_RE = re.compile(r"&&|\|\||;|\||(?:^|\s)(?:\d?>|<|#)")
FROM_RE = re.compile(r"^FROM\s+(\S+)")
ARG_RE = re.compile(r"^ARG\s+(\w+)=(\S+)")
FROM_IMPORT_RE = re.compile(r"^\s*from\s+([A-Za-z_][\w.]*)\s+import\b")
IMPORT_RE = re.compile(r"^\s*import\s+([\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*)\s*(?:[#;].*)?$")
CURL_TO_DISK_RE = re.compile(
    r"\s-[a-zA-Z]*[oO][a-zA-Z]*(?![\w/])(?!\s*/dev/null)|\s--(?:output(?!\s*/dev/null)|remote-name)\b"
    r"|(?<![0-9&=<>-])>>?\s*(?![\s&>]|/dev/null)"
    r"|\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:sh|bash|tar|tee|xz|gunzip|gpg)\b")
WGET_RE = re.compile(r"\bwget\s+(?=.*(?:https?://|\$))(?!.*--spider)")
CLONE_RE = re.compile(r"\bgit(?:\s+-C\s+\S+)?\s+clone\b")
URL_RE = re.compile(r"(?:https?://|git@)[^\s\"'$`)<>|]+")
LOCAL_URL_RE = re.compile(r"https?://(?:localhost|127\.|0\.0\.0\.0|[\w-]+(?:[:/]|$))")
APT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]*$")
PIP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
NPM_NAME_RE = re.compile(r"^(?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*$")
PUBLIC_SOURCE_RE = re.compile(r"https?://|upstream|(?<![\w./-])(?:[a-z0-9-]+\.)+(?:com|org|co|io|net|ai|dev|app)/")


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


def _shebang(path: Path) -> str:
    with path.open("rb") as f:
        first = f.readline(120)
    return first.decode("utf-8", "ignore") if first.startswith(b"#!") else ""


def _is_shell(path: Path) -> bool:
    return (path.suffix == ".sh" or path.name.startswith("Dockerfile")
            or bool(not path.suffix and re.search(r"\b(?:ba|da)?sh\b", _shebang(path))))


def _is_python(path: Path) -> bool:
    return path.suffix == ".py" or (not path.suffix and "python" in _shebang(path))


def _dockerfiles(root: Path):
    return _files(root, PRODUCT_DIRS, lambda p: p.name.startswith("Dockerfile"))


def _commands(root: Path):
    """(file, line number, logical line) of every line of the shell files that is not a comment."""
    for rel in _files(root, PRODUCT_DIRS, _is_shell):
        for number, line in _logical_lines((root / rel).read_text(encoding="utf-8", errors="ignore")):
            if not line.lstrip().startswith("#"):
                yield rel, number, line


def target_of(rel) -> str | None:
    text = Path(rel).as_posix()
    return next((target for prefix, target in TARGET_OF if text.startswith(prefix)), None)


def _words(rest: str):
    """The package words of an install command: up to the next operator, without options and their values."""
    value = False
    for word in END_RE.split(rest, maxsplit=1)[0].split():
        word = word.strip("\"'").rstrip(")\"'")
        if value:
            value = False
        elif word.startswith("-"):
            value = word in VALUE_OPTIONS
        elif word:
            yield word


def image_list_variable(root: Path) -> str | None:
    """The variable of the image script that holds the package list, when the script also installs it."""
    path = root / IMAGE_SCRIPT
    if not path.is_file():
        return None
    lines = [line for _, line in _logical_lines(path.read_text(encoding="utf-8")) if not line.lstrip().startswith("#")]
    for var in (m.group(1) for m in map(LIST_RE.match, lines) if m):
        if any(f"${var}" in _words(m.group(1)) for line in lines for m in APT_RE.finditer(line)):
            return var
    return None


def _apt_name(word: str) -> str | None:
    name = re.split(r"[=/:]", word, maxsplit=1)[0]
    return name if APT_NAME_RE.match(name) else None


def _pip_name(word: str) -> str | None:
    name = re.split(r"[\[=<>!~@]", word, maxsplit=1)[0]
    return norm(name) if PIP_NAME_RE.match(name) and "://" not in word else None


def requirement_uses(root: Path) -> dict[tuple, list[str]]:
    """(name, target) -> the requirements files (file:line) that pin it. Options and comments are not packages."""
    uses: dict[tuple, list[str]] = {}
    for rel in _files(root, PRODUCT_DIRS, lambda p: REQUIREMENTS_RE.match(p.name) is not None):
        for number, line in enumerate((root / rel).read_text(encoding="utf-8").splitlines(), 1):
            word = re.split(r"[\s;#]", line.strip(), maxsplit=1)[0]
            name = _pip_name(word) if word and not word.startswith("-") else None
            if name:
                uses.setdefault((name, target_of(rel)), []).append(f"{rel}:{number}")
    return uses


def _npm_name(word: str) -> str | None:
    name = word[:1] + word[1:].split("@", 1)[0]
    return name if NPM_NAME_RE.match(name) else None


def installed(root: Path, regex, read_name, unreadable: list[str]) -> dict[tuple, list[str]]:
    """(name, target) -> the places (file:line) that install it. A word that gives no name goes to `unreadable`."""
    uses: dict[tuple, list[str]] = {}
    variable = image_list_variable(root)
    for rel, number, line in _commands(root):
        for m in (m for command in COMMANDS_RE.split(line) for m in regex.finditer(command)):
            for word in _words(m.group(1)):
                if variable and word == f"${variable}" and rel.as_posix() == IMAGE_SCRIPT:
                    continue  # the one known list: its names are the inventory itself
                if word in PIP_EXCEPTIONS and regex is PIP_RE:
                    continue
                if "$" not in word and (word.startswith((".", "/")) or word.endswith((".lock", ".txt"))):
                    continue  # a local path or a requirements file
                name = read_name(word)
                if name:
                    uses.setdefault((name, target_of(rel)), []).append(f"{rel}:{number}")
                else:
                    unreadable.append(f"{rel}:{number}: cannot read '{word}' in an install command: name the package")
    return uses


def floating(root: Path) -> list[str]:
    """What the build of UNATTENDED would choose by itself. apt is out: a new package is what that build is for."""
    problems = []
    for rel, number, line in _commands(root):
        if rel.as_posix() != UNATTENDED:
            continue
        if re.search(r"\bnpm(?:\s+-{1,2}[\w-]+)*\s+(?:install|i|add)\b", line):
            problems.append(f"{rel}:{number}: npm install chooses versions: use package.json, its lock and `npm ci`")
        for command in COMMANDS_RE.split(line):
            for m in PIP_RE.finditer(command):
                loose = [w for w in _words(m.group(1)) if "==" not in w and not w.endswith((".lock", ".txt"))]
                problems += [f"{rel}:{number}: pip install of '{w}' has no exact version" for w in loose]
                if not re.search(r"--(?:no-build-isolation|require-hashes)\b", command):
                    problems.append(f"{rel}:{number}: pip fetches the newest build tools for a source package: "
                                    "use --no-build-isolation")
    return problems


def apt_uses(root: Path) -> dict[str, list[str]]:
    """package name -> the places (file:line) that install it."""
    out: dict[str, list[str]] = {}
    for (name, _), places in installed(root, APT_RE, _apt_name, []).items():
        out.setdefault(name, []).extend(places)
    return out


def package_json_uses(root: Path) -> dict[tuple, list[str]]:
    uses: dict[tuple, list[str]] = {}
    for rel in _files(root, PRODUCT_DIRS, lambda p: p.name == "package.json"):
        doc = json.loads((root / rel).read_text(encoding="utf-8"))
        for name in {**doc.get("dependencies", {}), **doc.get("optionalDependencies", {})}:
            uses.setdefault((name, target_of(rel)), []).append(str(rel))
    return uses


def base_images(root: Path) -> dict[tuple, list[str]]:
    """(image reference of each FROM, target) -> the places."""
    uses: dict[tuple, list[str]] = {}
    for rel in _dockerfiles(root):
        args: dict[str, str] = {}
        for number, line in enumerate((root / rel).read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if a := ARG_RE.match(line):
                args[a.group(1)] = a.group(2)
            elif m := FROM_RE.match(line):
                ref = re.sub(r"\$\{(\w+)\}", lambda v: args.get(v.group(1), v.group(0)), m.group(1))
                uses.setdefault((ref, target_of(rel)), []).append(f"{rel}:{number}")
    return uses


def vault_files(root: Path) -> dict[str, dict]:
    manifest = root / "vault" / "manifest.json"
    return json.loads(manifest.read_text(encoding="utf-8")).get("files", {}) if manifest.is_file() else {}


def own_modules(root: Path) -> set[str]:
    """Names that an import can find in our own code: modules, their folders and the Python files of the vault."""
    names = {Path(key).stem for key in vault_files(root) if key.endswith(".py")}
    for rel in _files(root, OWN_DIRS, _is_python):
        names.add(rel.stem)
        names.update(rel.parts[:-1])
    return names


def distribution(module: str, own: set[str]) -> str | None:
    """The distribution that an imported module needs, or None for our code and the standard library."""
    parts = module.split(".")
    for k in range(len(parts), 0, -1):
        if ".".join(parts[:k]) in MODULE_DISTRIBUTION:
            return norm(MODULE_DISTRIBUTION[".".join(parts[:k])])
    return None if parts[0] in own or parts[0] in sys.stdlib_module_names else norm(parts[0])


def _imports(text: str):
    """(line number, module) of each import statement."""
    for number, line in enumerate(text.splitlines(), 1):
        m = FROM_IMPORT_RE.match(line)
        if m:
            yield number, m.group(1)
        elif m := IMPORT_RE.match(line):
            for piece in m.group(1).split(","):
                yield number, piece.split()[0]


def imported_distributions(root: Path, unknown: list[str]) -> dict[tuple, list[str]]:
    """(distribution, target) -> the places that import it."""
    own = own_modules(root)
    found: dict[tuple, list[str]] = {}

    def add(module, rel, place):
        dist = distribution(module, own)
        if dist:
            found.setdefault((dist, target_of(rel)), []).append(place)

    for rel in _files(root, IMPORT_DIRS, _is_python):
        for number, module in _imports((root / rel).read_text(encoding="utf-8", errors="ignore")):
            add(module, rel, f"{rel}:{number}")
    for key in sorted(vault_files(root)):
        if key.endswith(".py"):
            if key not in VAULT_IMPORTS:
                unknown.append(f"vault file {key}: write its imports in VAULT_IMPORTS of this check")
            for module in VAULT_IMPORTS.get(key, ()):
                add(module, key, f"vault file {key}")
    return found


def _url(text: str) -> str:
    return text.rstrip("/.,;:").removesuffix(".git")


def downloads(root: Path) -> dict[tuple, list]:
    """(URL, target) -> the files that bring it: the URLs of a download command, and, in a file that has one, the
    other file URLs (a URL kept in a variable)."""
    lines: dict[Path, list[str]] = {}
    for rel, _, line in _commands(root):
        lines.setdefault(rel, []).append(line)
    found: dict[tuple, list] = {}
    for rel, text in lines.items():
        commands = [c for line in text for c in re.split(r"&&|\|\||;", line)
                    if CLONE_RE.search(c) or WGET_RE.search(c)
                    or (re.search(r"\bcurl\b", c) and CURL_TO_DISK_RE.search(c[c.index("curl"):]))]
        if not commands:
            continue
        urls = {u for c in commands for u in URL_RE.findall(c)}
        for u in URL_RE.findall("\n".join(text)):
            path = _url(u).split("://", 1)[-1]
            if "/" in path and "." in path.rsplit("/", 1)[-1]:  # a file, not a host or an API path
                urls.add(u)
        for u in urls:
            if not LOCAL_URL_RE.match(u):
                found.setdefault((_url(u), target_of(rel)), []).append(rel)
    return found


def _declared(name: str, target: str | None, keys: set) -> bool:
    return any(n == name and target in (None, t) for n, t in keys)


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
        if it.get("kind") == "file":
            paths = it.get("installs")
            if not (isinstance(paths, list) and paths and all(str(p).startswith("/") for p in paths)):
                problems.append(f"{label}: field 'installs' must be a list of absolute paths")
        key = (it.get("kind"), it.get("name"), it.get("target"))
        if key in seen:
            problems.append(f"{label}: declared twice for the same target")
        seen.add(key)
    return problems


def _check_exceptions(root: Path) -> list[str]:
    """An exception of the Python resolver changes what a house gets: each one says why."""
    path = root / PYTHON_EXCEPTIONS
    if not path.is_file():
        return []
    doc = json.loads(path.read_text(encoding="utf-8"))
    return [f"{PYTHON_EXCEPTIONS}: {entry.get('requirement') or entry.get('name')} has no reason"
            for kind in ("overrides", "source_only") for entry in doc.get(kind, [])
            if not str(entry.get("reason", "")).strip()]


def check(root: Path) -> list[str]:
    path = root / INVENTORY
    if not path.is_file():
        return [f"{INVENTORY} is missing"]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"{INVENTORY} is not valid JSON: {exc}"]
    if doc.get("schema") != 1 or not isinstance(doc.get("items"), list):
        return [INVENTORY + " must be {\"schema\": 1, \"items\": [...]}"]
    problems = _check_items(doc["items"]) + _check_exceptions(root) + floating(root)
    items = [it for it in doc["items"] if isinstance(it, dict)]

    def keys(kind, name=lambda it: it.get("name")):
        return {(name(it), it.get("target")) for it in items if it.get("kind") == kind}

    def must_be_used(kind, name=lambda it: it.get("name")):
        return {(name(it), it.get("target")) for it in items if it.get("kind") == kind and it.get("stage") != 3}

    def compare(uses, kind, what, unused, name=lambda it: it.get("name")):
        declared = keys(kind, name)
        for (used, target), places in sorted(uses.items(), key=str):
            if not _declared(used, target, declared):
                problems.append(f"{places[0]}: {what} {used} has no declaration for the {target or 'satellite or server'}")
        for wanted, target in sorted(must_be_used(kind, name), key=str):
            if (wanted, target) not in uses and (wanted, None) not in uses:
                problems.append(f"{unused} {wanted} ({target}) is used by nothing there")

    apt = installed(root, APT_RE, _apt_name, problems)
    if image_list_variable(root):
        for key in must_be_used("apt"):
            if key[1] == "satellite":
                apt.setdefault(key, [IMAGE_SCRIPT])
    compare(apt, "apt", "apt package", "apt item")

    npm = installed(root, NPM_RE, _npm_name, problems)
    npm.update(package_json_uses(root))
    compare(npm, "npm", "npm package", "npm item")

    pip = installed(root, PIP_RE, _pip_name, problems)
    for key, places in requirement_uses(root).items():
        pip.setdefault(key, []).extend(places)
    for key, places in imported_distributions(root, problems).items():
        pip.setdefault(key, []).extend(places)
    for key, runner in RUN_AS_PROGRAM.items():
        if (root / runner).is_file():
            pip.setdefault(key, []).append(runner)
    compare(pip, "pip", "library", "pip item", name=lambda it: norm(str(it.get("name"))))

    # image: every FROM is declared, and every declared image is a FROM or a download
    froms = base_images(root)
    fetched = downloads(root)
    for (ref, target), places in sorted(froms.items(), key=str):
        if not _declared(ref, target, keys("image")):
            problems.append(f"{places[0]}: base image {ref} has no declaration for the {target}")
    for it in items:
        if it.get("kind") == "image" and (it.get("name"), it.get("target")) not in froms:
            if not any(_url(u) in {url for url, _ in fetched} for u in URL_RE.findall(str(it.get("source")))):
                problems.append(f"image item {it.get('name')} is used by no FROM and no download")

    # download: the URL itself must be in the source of an item (a file name can be reused by anyone)
    sources = {(_url(u), it.get("target")) for it in items for u in URL_RE.findall(str(it.get("source")))}
    for (url, target), places in sorted(fetched.items(), key=str):
        if not _declared(url, target, sources):
            problems.append(f"{places[0]}: {url} is downloaded and no item has it in its source")

    # vault: an entry from a public address (or upstream) is declared under its own path
    declared = {(it.get("name"), it.get("target")) for it in items}
    for key, meta in sorted(vault_files(root).items()):
        if PUBLIC_SOURCE_RE.search(str(meta.get("source", ""))) and not _declared(key, target_of(key), declared):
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
