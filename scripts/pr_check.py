#!/usr/bin/env python3
"""Checks the description of a pull request against what the change touches (docs/review-checklist.md).

  python3 scripts/pr_check.py --body FILE [--base origin/master]

Run it before `gh pr create`; CI runs it on every edit of the description. In the house it also looks for the names of
the owner's lists (read from Home Assistant, never printed). Exit 1 when something is missing."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sweep  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = ("voice_gateway/", "satellite/", "agents/", "server/", "brain/", "custom_components/", "vault/")
MODEL_PATHS = re.compile(r"^(brain/|server/cataloger/.*\.md$)")
MODEL_LINE = re.compile(r"""FunctionSchema|description|^.\s*(?:_?[A-Z]+_)*(?:D|P|DESCRICAO|MOTIVO|FATO|ERRO|R)_[A-Z_]+\s*=
                            |SYSTEM_INSTRUCTION|BRAIN_PREFIX|"role":\s*"developer\"""", re.X)
STATUS = re.compile(r"^Status: (.*)$", re.M)
KNOWS = "What she already knows"


def git(*args, root=ROOT):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def is_test(path):
    name = os.path.basename(path)
    return name.startswith("test_") or "/tests/" in f"/{path}" or name.endswith((".test.mjs", "_test.py"))


def section(body, title):
    """Text under `## title`, or after `**title:**`; None when the title is absent."""
    m = re.search(rf"^#+ (?:Known )?{re.escape(title)}\b[^\n]*\n(.*?)(?=^#+ |\Z)", body, re.M | re.S | re.I)
    if m:
        return m.group(1).strip()
    m = re.search(rf"^\*\*{re.escape(title)}:?\*\*:?(.*?)(?=^\*\*[A-Z][^\n]*\*\*|^#+ |\Z)", body, re.M | re.S)
    return m.group(1).strip() if m else None


def model_facing(changes):
    """changes: {path: [added and removed lines, with their sign]}. True when a text or tool of the models changes."""
    return any(not is_test(p) and (MODEL_PATHS.match(p) or (p.startswith("voice_gateway/")
                                                          and any(MODEL_LINE.search(x) for x in lines)))
               for p, lines in changes.items())


def problems(body, changes, pages, released, house_names=()):
    """pages: {path: text} of the changed how-it-works pages; released: version tags that do not hold this change."""
    out = []
    product = [p for p in changes if p.startswith(PRODUCT) and not is_test(p)]
    need = ["Tests", "Limits"] if product else []
    if product:
        need += ["Text for the next release notes", "House side", "Promotion gate"]
    if model_facing(changes):
        need.append(KNOWS)
    for title in need:
        if not section(body, title):
            out.append(f'no "{title}" section' + (": run scripts/what_she_knows.sh TERM... and tell what it changed"
                                                  if title == KNOWS else ""))
    items = re.split(r"^- \[[ x]\] ", section(body, "Promotion gate") or "", flags=re.M)[1:]
    if product and section(body, "Promotion gate") and not items and "None" not in section(body, "Promotion gate"):
        out.append('the promotion gate has no "- [ ]" item')
    out += [f'gate item without "Pass:" (where to look, and what counts): {i.strip()[:70]}' for i in items if "Pass:" not in i]
    if product and not pages and "No page change:" not in body:
        out.append('no page of docs/how-it-works changed: change it, or write "No page change: <reason>"')
    for path, text in pages.items():
        m = STATUS.search(text)
        version = re.match(r"(v\d+\.\d+\.\d+)\b", m.group(1)) if m else None
        if version and version.group(1) in released:
            out.append(f'{path}: Status says {version.group(1)}, a release without this change (write "after {version.group(1)}")')
    if sweep._scan_text("body", body, sweep._private(_private_list()), []):
        out.append("the description has a secret, an address or a house name (scripts/sweep.py rules)")
    added = "\n".join(x[1:] for lines in changes.values() for x in lines if x.startswith("+"))
    for name in house_names:
        rx = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)
        if rx.search(body):
            out.append(f"the description names a list of the house ({name[0]}…)")
        if " " in name and rx.search(added):  # one common word alone is not proof in Portuguese test data
            out.append(f"the diff names a list of the house ({name[0]}…): use an invented name")
    return out


def _private_list():
    path = os.environ.get("FRIDAY_SENSITIVE_LIST", sweep.DEFAULT_LIST)
    return sweep.scan.load_known(path) if os.path.exists(path) else []


def house_lists():
    """Names of the owner's to-do lists, or [] outside the house."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return []
    req = urllib.request.Request("http://supervisor/core/api/states", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            states = json.load(r)
    except (OSError, ValueError):
        print("warning: Home Assistant did not answer, so the list names were not checked", file=sys.stderr)
        return []
    names = {re.sub(r"^Alexa Account \([^)]*\) ", "", s["attributes"].get("friendly_name") or "")
             for s in states if s["entity_id"].startswith("todo.")}
    return sorted(n for n in names if n and n.lower() not in ("shopping list", "to-do list"))


def read_changes(base, root=ROOT, head="HEAD"):
    changes, path = {}, None
    for line in git("diff", "--no-color", "--no-renames", "-U0", f"{base}...{head}", root=root).splitlines():
        if line.startswith("diff --git "):
            path = line.split(" b/", 1)[1]
            changes[path] = []
        elif path and line[:1] in "+-" and not line.startswith(("+++", "---")):
            changes[path].append(line)
    return changes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True)
    ap.add_argument("--base", default="origin/master")
    ap.add_argument("--head", default="HEAD")
    a = ap.parse_args(argv)
    changes = read_changes(a.base, head=a.head)
    have = set(git("ls-tree", "-r", "--name-only", a.head, "docs/how-it-works").splitlines())
    pages = {p: git("show", f"{a.head}:{p}") for p in changes if p in have and not p.endswith("README.md")}
    released = set(git("tag", "--list", "v*").split()) - set(git("tag", "--list", "v*", "--contains", a.head).split())
    found = problems(Path(a.body).read_text(encoding="utf-8"), changes, pages, released, house_lists())
    for f in found:
        print(f"  - {f}")
    print(f"PR description: {'FAIL' if found else 'OK'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
