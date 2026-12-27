#!/usr/bin/env python3
"""Release-number guard (docs/releasing.md). Compares the public names (entities, services, events, satellite settings,
voice tools) of the working tree with the last released tag, and checks the next release's notes.

Usage: python3 scripts/public_surface.py [--base vX.Y.Z]   (default base: the highest v* tag)
Draft (manifest version = base): docs/release-notes/next.md must name each removed name under "## Breaking changes";
the number is chosen later. Release (version > base): fails when a name disappeared without a breaking bump and a
"## Breaking changes" section naming it, or when vX.Y.Z.md lacks "## Behaviour changes" or "## House side".
An agent's entity that becomes hidden=True counts as removed (s() and _d() calls only). Static reading of the sources: a name built at run time
is not seen, so the author still has to check."""
import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECTIONS_SINCE = (0, 4, 15)
VOICE_FILES = ("voice_gateway/bot.py", "voice_gateway/satelite_modo.py", "voice_gateway/timer_voz.py",
               "voice_gateway/reminders.py", "voice_gateway/something_new.py")


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


def _reader(ref):
    """(list of paths, read function) for a git ref, or for the working tree when ref is None."""
    if ref is None:
        paths = _git("ls-files", "-co", "--exclude-standard").splitlines()
        return paths, lambda p: (ROOT / p).read_text(encoding="utf-8") if (ROOT / p).is_file() else ""
    paths = _git("ls-tree", "-r", "--name-only", ref).splitlines()
    have = set(paths)
    return paths, lambda p: _git("show", f"{ref}:{p}") if p in have else ""


def _english_names(read):
    """The English names in the NAMES table of that tree's config_names.py ({} before the table existed)."""
    for node in ast.parse(read("satellite/program/config_names.py")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "NAMES" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


def _hidden_keys(source):
    """Keys that the agent declares only as hidden=True (s(...) and _d(...) calls): no entity comes from them."""
    shown, hidden = set(), set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("s", "_d") and node.args \
                and isinstance(node.args[0], ast.Constant):
            off = any(k.arg == "hidden" and getattr(k.value, "value", None) is True for k in node.keywords)
            (hidden if off else shown).add(node.args[0].value)
    return hidden - shown


def names(ref=None):
    paths, read = _reader(ref)
    out = set()
    strings = json.loads(read("custom_components/friday/strings.json") or "{}")
    out |= {f"entity:{p}.{k}" for p, v in strings.get("entity", {}).items() for k in v}
    out |= {f"service:{n}" for n in re.findall(r"^([a-z0-9_]+):", read("custom_components/friday/services.yaml"), re.M)}
    out |= {f"event:{n}" for n in re.findall(r'^EVENT_\w+\s*=\s*"([a-z0-9_]+)"',
                                               read("custom_components/friday/const.py"), re.M)}
    for p in paths:
        if p.startswith("agents/") and p.endswith(".py") and "test" not in p:
            source = read(p)
            keys = set(re.findall(r'(?:\b(?:s|_d)\(\s*|"key":\s*)"([a-z0-9_]{4,})"', source))
            out |= {f"entity:{n}" for n in keys - _hidden_keys(source)}
    # both names of a setting are public: the program's, and the English one that this same tree gives to it
    out |= {f"setting:{n}" for n in re.findall(r'"([a-z0-9_]+)":\s*\(\(',
                                                 read("satellite/program/configuracao.py"), re.M)}
    out |= {f"setting:{n}" for n in _english_names(read).values()}
    for p in VOICE_FILES:
        out |= {f"tool:{n}" for n in re.findall(r'\bname="([a-z_]{4,})"', read(p))}
    for block in re.findall(r"^TOOLS\s*=\s*\(([^)]*)\)", read("voice_gateway/lists.py"), re.M):
        out |= {f"tool:{n}" for n in re.findall(r'"([a-z_]+)"', block)}
    return out


def _v(text):
    return tuple(int(x) for x in text.lstrip("v").split("."))


def is_breaking_bump(old, new):
    return new[0] > old[0] if old[0] >= 1 else new[:2] > old[:2]


def section(notes, title):
    m = re.search(rf"^## {re.escape(title)}\s*$(.*?)(?=^## |\Z)", notes, re.M | re.S)
    return None if m is None else m.group(1).strip()


def _excused(item, notes):
    """A voice tool that no taught routine uses may go without a breaking number."""
    kind, name = item.split(":", 1)
    return kind == "tool" and f"tool {name}: no taught routine uses it" in (section(notes, "House side") or "")


def problems(removed, base, version, notes):
    draft = version == base  # no number yet: the last PR of the release chooses it
    out = []
    if version >= SECTIONS_SINCE and version > base:
        for title in ("Behaviour changes", "House side"):
            if not section(notes, title):
                out.append(f'the notes need a "## {title}" section (write "None." if there is nothing)')
    breaking = section(notes, "Breaking changes")
    if is_breaking_bump(base, version) and not breaking:
        out.append('a breaking bump needs a "## Breaking changes" section')
    for item in sorted(removed):
        short = item.split(":", 1)[1].split(".")[-1]
        if _excused(item, notes):
            continue
        named = re.search(rf"(?<![a-z0-9_]){re.escape(short)}(?![a-z0-9_])", breaking or "")  # the whole name
        if not (draft or is_breaking_bump(base, version)) or not named:
            todo = ("name it under Breaking changes in docs/release-notes/next.md" if draft
                    else "bump the breaking number and name it under Breaking changes")
            out.append(f"removed or renamed {item}: {todo}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base")
    base = ap.parse_args(argv).base or _git("tag", "--list", "v*", "--sort=-v:refname").split()[0]
    version = _v(json.loads((ROOT / "custom_components/friday/manifest.json").read_text(encoding="utf-8"))["version"])
    draft = version == _v(base)
    path = ROOT / "docs" / "release-notes" / ("next.md" if draft else f"v{'.'.join(map(str, version))}.md")
    notes = path.read_text(encoding="utf-8") if path.is_file() else ""
    removed = names(base) - names()
    found = problems(removed, _v(base), version, notes)
    for p in found:
        print(p, file=sys.stderr)
    if draft and not found and any(not _excused(item, notes) for item in removed):
        print("draft: the next release needs a breaking number")
    print(f"public surface vs {base}: {'FAIL' if found else 'OK'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
