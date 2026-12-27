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
"""
NOTES = {"docs/release-notes/next.md": ["+- **She does it.** (#1)", "+- [ ] Ask for it. Pass: the log line says `ok`.",
                                        "+- [x] Ask again.", "+  Pass: nothing changes.", "+", "+## All changes"]}
CODE = {"voice_gateway/x.py": ["+    name=1", "+    description='x'"]}
TOOL = {**CODE, **NOTES}
PAGE = {"docs/how-it-works/x.md": "# X\n\nStatus: after v1.0.0 (branch `b`). Last change: 01/01/2026.\n"}


def run(body=GOOD, changes=TOOL, pages=PAGE, released=("v1.0.0",), names=(), model=True):
    return pc.problems(body, changes, pages, set(released), names, model)


def test_a_complete_description_passes():
    assert run() == []


def test_each_missing_section_is_reported():
    for title in ("What she already knows", "Tests", "Known limits"):
        assert len(run(GOOD.replace(f"## {title}\n", ""))) >= 1, title


def test_an_empty_section_counts_as_missing():
    assert run(GOOD.replace("None known.", "")) == ['no "Limits" section']


def test_a_gate_item_needs_what_counts_as_a_pass():
    bad = {"docs/release-notes/next.md": ["+- [ ] Ask again.", "+", "+Later text. Pass: ok."]}
    out = run(changes={**CODE, **bad})
    assert len(out) == 1 and "Ask again" in out[0]


def test_a_product_change_writes_its_release_notes_in_the_same_pr():
    assert ["next.md" in x for x in run(changes=CODE)] == [True]
    assert run(changes={**CODE, "docs/release-notes/v1.2.3.md": ["+- **She does it.**"]}) == []  # the last PR of a release
    assert run(GOOD + "\nNo release note: same results.", changes=CODE) == []
    assert len(run(GOOD + "\nNo release note:\n\nMore text.", changes=CODE)) == 1
    assert len(run(changes={**CODE, "docs/release-notes/next.md": ["-- old line"]})) == 1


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


def test_the_empty_template_fails_in_every_section():
    template = (Path(__file__).resolve().parents[2] / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    assert len([x for x in run(template) if x.startswith('no "')]) == 3


def test_code_blocks_do_not_end_a_section():
    assert run(GOOD.replace("All green.", "```bash\n# run it\npytest\n```\nAll green.")) == []


def test_every_change_of_a_sentence_for_the_models_counts():
    def facing(before, after, path="voice_gateway/a.py"):
        return pc.model_facing({path: ["+x"]}, lambda p: before, lambda p: after)
    assert facing('M = {"a": "chegou um aviso"}', 'M = {"a": "chegou o aviso"}')
    assert facing('D = ("um texto "\n     "longo")', 'D = ("um texto "\n     "curto")')
    assert facing('def f(x):\n    return f"terminou o {x} agora"', 'def f(x):\n    return f"acabou o {x} agora"')
    assert facing("", "R = 'novo texto'")
    assert not facing('def f():\n    "old doc"\n    logger.info("old log")', 'def f():\n    "new doc"\n    logger.info("new log")')
    assert not facing("x = 1", "x = 2  # some comment")
    assert not facing("", "D = 'novo texto'", "voice_gateway/test_a.py")
    assert facing("", "", "brain/skills/a/SKILL.md") and facing("", "", "server/cataloger/lucid_prompt.md")
    body = GOOD.replace("## What she already knows\nOne taught rule applies, and the new path keeps it.\n", "")
    assert run(body, model=False) == [] and len(run(body)) == 1


def test_a_typo_in_a_released_page_is_free():
    page = {"docs/how-it-works/x.md": "Status: v1.0.0 (branch `b`)."}
    assert run("Fixes a typo.", {"docs/how-it-works/x.md": ["+x"]}, page, model=False) == []


def test_a_documentation_change_needs_nothing():
    assert run("Fixes a link.", {"docs/a.md": ["+x"]}, {}, model=False) == []
