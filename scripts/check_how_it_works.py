#!/usr/bin/env python3
"""Mechanical checks for the F.R.I.D.A.Y. how-it-works and evolution pages.

    python3 -I scripts/check_how_it_works.py                      # every page in docs/how-it-works/ and docs/evolution/
    python3 -I scripts/check_how_it_works.py <page.md> [...]      # the pages given

`scripts/test-all.sh` runs it with no argument. The skill `writing-friday-how-it-works` uses this file; its own
`check_page.py` is a copy for branches that do not have it yet. Change both together.

Reports (never edits): header lines, Names table first, numbered sections, Done/Planned leads,
sentences over 25 words, words the owner misreads through translation, satellite ids, IPs.
Judgement items (owner credit, measured vs target, STE wording) stay with the writer.
Exit 1 when a check fails, 0 otherwise. Household names: run the repo sweep too
(`python3 scripts/sweep.py <path>` in the repo, it reads the private list).
"""
import glob
import os
import re
import sys

MAX_WORDS = 25
MISREAD = re.compile(r"\b(train|trains|trained|trainer|pitch|pitches|push(?:es|ed)? (?:it|the|a)\b)", re.I)
SAT_ID = re.compile(r"\bsat-[0-9a-f]{4,}\b", re.I)
IP = re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b")
LEAD = re.compile(r"^\*\*(Done|Planned)\b|^\*\*Done in the code|^\*\*Status:\*\*|^Status:", re.M)


def sentences(text):
    """Units = list items and paragraphs (continuation lines joined), then split into sentences."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    units, cur = [], []
    for line in text.splitlines():
        st = line.strip()
        if not st or st.startswith(("|", "#", ">")):
            if cur:
                units.append(" ".join(cur)); cur = []
            continue
        if re.match(r"([-*]|\d+\.)\s+", st):
            if cur:
                units.append(" ".join(cur))
            cur = [re.sub(r"^([-*]|\d+\.)\s+", "", st)]
        else:
            cur.append(st)
    if cur:
        units.append(" ".join(cur))
    out = []
    for u in units:
        u = re.sub(r"\]\([^)]*\)", "]", u)
        u = re.sub(r"`[^`]*`", "X", u)
        u = re.sub(r"\b(e\.g|i\.e|etc|vs|approx)\.", r"\1", u)
        # a colon that opens a list or a semicolon also ends a unit of meaning
        for part in re.split(r"(?:(?<=[.!?;])|(?<=[.!?;]\))|(?<=[.!?;]\*\*))\s+(?=[A-Z*\"(0-9θ])", u):
            if part.strip():
                out.append(part.strip())
    return out


def check(path):
    text = open(path, encoding="utf-8").read()
    fails = []
    head = text.split("\n## ", 1)[0]
    is_index = path.endswith("README.md") or "feature-names" in path
    if not is_index and "/evolution/" not in path:
        for label in ("Status:", "Last change:", "Code:"):
            if label not in head:
                fails.append(f"header: no '{label}' line before the first section")
        if not re.search(r"^Specs?:", head, re.M):
            fails.append("header: no 'Spec:' line (write 'Spec: none' if there is none)")
        sections = re.findall(r"^## (.+)$", text, re.M)
        if not sections or sections[0].strip() != "Names":
            fails.append(f"first section is {sections[:1]}, not 'Names'")
        numbered = [s for s in sections[1:] if re.match(r"\d+\.", s)]
        if len(numbered) < len(sections[1:]) - 0:
            fails.append("sections after Names are not all numbered: " + ", ".join(s for s in sections[1:] if not re.match(r"\d+\.", s)))
        if not any(re.search(r"(Limits|Open items)", s) for s in sections) and "Limits:" not in text:
            fails.append("no 'Limits' or 'Open items'")
        for block in re.split(r"^## ", text, flags=re.M)[2:]:
            title, _, body = block.partition("\n")
            if re.search(r"Open items|Names", title):
                continue
            first = next((l for l in body.splitlines() if l.strip() and not l.startswith("#")), "")
            if not LEAD.search(first) and not first.startswith("|"):
                fails.append(f"section '{title.strip()}' does not open with **Done** / **Planned** / **Done in the code...")
    for s in sentences(text):
        n = len(re.findall(r"[\wÀ-ÿ°%≥≤±θ.,/–-]+", s))
        if n > MAX_WORDS:
            fails.append(f"{n} words: {s[:110]}...")
    for rx, what in ((MISREAD, "misread through translation"), (SAT_ID, "satellite id"), (IP, "house IP")):
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            fails.append(f"line {line}: {what}: '{m.group(0)}'")
    return fails


def main(paths):
    if not paths:
        print("no page found: give the pages, or run it from the repo (scripts/check_how_it_works.py)")
        return 2
    bad = 0
    for p in paths:
        fails = check(p)
        print(f"== {p}: {'OK' if not fails else str(len(fails)) + ' finding(s)'}")
        for f in fails:
            print("  - " + f)
        bad += bool(fails)
    return 1 if bad else 0


def default_pages():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")
    return sorted(glob.glob(os.path.join(root, "how-it-works", "*.md")) + glob.glob(os.path.join(root, "evolution", "*.md")))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or default_pages()))
