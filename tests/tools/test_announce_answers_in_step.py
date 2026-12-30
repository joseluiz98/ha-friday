"""The satellite translates its announcement answers to English; the gateway translates them for an older satellite.
The two tables are in two programs that cannot import each other: they must say the same."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def table(path, name):
    for node in ast.parse((ROOT / path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not in {path}")


def test_the_two_answer_tables_are_equal():
    assert table("satellite/program/porta_local.py", "ANNOUNCE_ANSWERS") == table("voice_gateway/anuncios.py",
                                                                                  "OLD_ANSWERS")
