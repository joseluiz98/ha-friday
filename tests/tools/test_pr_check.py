"""scripts/pr_check.py against the misses of 22/12/2026."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import pr_check as pc  # noqa: E402

GOOD = """## What she already knows
One taught rule applies, and the new path keeps it.

## Tests
All green.

## Known limits
None known.

## Text for the next release notes

**Behaviour changes**

- She does it.

**House side:** None.

## Promotion gate

- [ ] Ask for it. Pass: the log line says `ok`.
- [x] Ask again.
  Pass: nothing changes.
"""
TOOL = {"voice_gateway/x.py": ["+    name=1", "+    description='x'"]}
PAGE = {"docs/how-it-works/x.md": "# X\n\nStatus: after v1.0.0 (branch `b`). Last change: 01/01/2026.\n"}


def run(body=GOOD, changes=TOOL, pages=PAGE, released=("v1.0.0",), names=()):
    return pc.problems(body, changes, pages, set(released), names)


def test_a_complete_description_passes():
    assert run() == []


def test_each_missing_section_is_reported():
    for title in ("What she already knows", "Tests", "Known limits", "Text for the next release notes", "Promotion gate"):
        assert len(run(GOOD.replace(f"## {title}\n", ""))) >= 1, title
    assert run(GOOD.replace("**House side:** None.", "")) == ['no "House side" section']


def test_an_empty_section_counts_as_missing():
    assert run(GOOD.replace("None known.", "")) == ['no "Limits" section']


def test_a_gate_item_needs_what_counts_as_a_pass():
    out = run(GOOD.replace("  Pass: nothing changes.", ""))
    assert len(out) == 1 and "Ask again" in out[0]


def test_a_released_version_in_the_status_is_wrong():
    page = {"docs/how-it-works/x.md": "Status: v1.0.0 (branch `b`)."}
    assert "after v1.0.0" in run(pages=page)[0]
    assert run(pages=page, released=()) == []


def test_a_change_with_no_page_needs_a_reason():
    assert "No page change" in run(pages={})[0]
    assert run(GOOD + "\nNo page change: same results.", pages={}) == []


def test_house_names_in_the_description_and_in_the_diff():
    assert len(run(GOOD + "\nCopy the list Garagem.", names=["Garagem"])) == 1
    diff = {**TOOL, "voice_gateway/test_x.py": ['+    "ideias de quintal"']}
    out = run(changes=diff, names=["Ideias de quintal"])
    assert len(out) == 1 and "quintal" not in out[0]  # the message never prints the name


def test_the_section_on_what_she_knows_is_only_for_models():
    body = GOOD.replace("## What she already knows\nOne taught rule applies, and the new path keeps it.\n", "")
    assert run(body, {"voice_gateway/gate.py": ["+    x = 1"], "satellite/program/a.py": ["+y"]}) == []
    assert run(body, {"voice_gateway/test_x.py": ["+description"], "server/cost/a.py": ["+y"]}) == []
    for path, line in (("voice_gateway/a.py", '-D_READ = "x"'), ("voice_gateway/a.py", "+MOTIVO_DA_ENTREGA = {"),
                       ("brain/skills/a/SKILL.md", "+x"), ("server/cataloger/lucid_prompt.md", "+x")):
        assert len(run(body, {path: [line]})) == 1, path


def test_a_documentation_change_needs_nothing():
    assert run("Fixes a link.", {"docs/a.md": ["+x"]}, {}) == []
