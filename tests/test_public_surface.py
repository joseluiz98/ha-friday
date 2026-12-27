"""scripts/public_surface.py: the release number and the notes follow docs/releasing.md."""
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("public_surface",
                                               Path(__file__).resolve().parents[1] / "scripts" / "public_surface.py")
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

OK = "## Behaviour changes\nNone.\n\n## House side\nNone.\n"


class Names(unittest.TestCase):
    def test_the_list_tools_are_public_names(self):
        tools = {f"tool:{n}" for n in ("read_list", "add_to_list", "check_off_list_items", "move_list_items",
                                       "create_list")}
        def read(path):  # the working tree with no git: the test container has none
            return (ps.ROOT / path).read_text(encoding="utf-8") if (ps.ROOT / path).is_file() else ""

        with mock.patch.object(ps, "_reader", lambda ref: ([], read)):
            self.assertEqual(tools - ps.names(), set())

    def test_a_renamed_setting_that_keeps_its_old_name_is_not_a_removal(self):
        def settings(*keys):
            return "_REGRAS = {\n" + "".join(f'    "{k}": ((int,), 0, 1),\n' for k in keys) + "}\n"

        def reader(ref):
            files = {"satellite/program/configuracao.py":
                         settings("wake_threshold") if ref is None else settings("limiar_palavra", "volume_sons"),
                     "satellite/program/config_names.py": 'NAMES = {"limiar_palavra": "wake_threshold"}\n'
                         if ref is None else ""}  # the table of the working tree counts for the base too
            return [], lambda path: files.get(path, "")

        with mock.patch.object(ps, "_reader", reader):
            removed = ps.names("v0.5.2") - ps.names()
        self.assertEqual(removed, {"setting:volume_sons"})


class Problems(unittest.TestCase):
    def test_patch_with_both_sections_passes(self):
        self.assertEqual(ps.problems(set(), (0, 4, 14), (0, 4, 15), OK), [])

    def test_missing_sections_fail(self):
        self.assertEqual(len(ps.problems(set(), (0, 4, 14), (0, 4, 15), "## Fixes\nx\n")), 2)

    def test_removed_entity_in_a_patch_fails_even_if_unused(self):
        found = ps.problems({"entity:sensor.old_one"}, (0, 4, 14), (0, 4, 15), OK)
        self.assertIn("entity:sensor.old_one", found[0])

    def test_removed_entity_with_breaking_bump_and_name_passes(self):
        notes = "## Breaking changes\n- `old_one` is gone.\n\n" + OK
        self.assertEqual(ps.problems({"entity:sensor.old_one"}, (0, 4, 14), (0, 5, 0), notes), [])

    def test_breaking_bump_without_naming_it_fails(self):
        notes = "## Breaking changes\n- something.\n\n" + OK
        self.assertEqual(len(ps.problems({"service:old_call"}, (0, 4, 14), (0, 5, 0), notes)), 1)

    def test_tool_without_a_taught_routine_may_stay_a_patch(self):
        notes = "## Behaviour changes\nNone.\n\n## House side\ntool old_tool: no taught routine uses it\n"
        self.assertEqual(ps.problems({"tool:old_tool"}, (0, 4, 14), (0, 4, 15), notes), [])
        self.assertEqual(len(ps.problems({"tool:old_tool"}, (0, 4, 14), (0, 4, 15), OK)), 1)

    def test_after_1_0_only_major_is_breaking(self):
        self.assertFalse(ps.is_breaking_bump((1, 2, 0), (1, 3, 0)))
        self.assertTrue(ps.is_breaking_bump((1, 2, 0), (2, 0, 0)))


if __name__ == "__main__":
    unittest.main()
