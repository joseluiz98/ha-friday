"""scripts/public_surface.py: the release number and the notes follow docs/releasing.md."""
import contextlib
import importlib.util
import io
import json
import tempfile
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

    def removed_settings(self, base, tree):
        """Removed names between two (keys of _REGRAS, NAMES table or None) pairs."""
        def reader(ref):
            keys, table = tree if ref is None else base
            files = {"satellite/program/configuracao.py":
                     "_REGRAS = {\n" + "".join(f'    "{k}": ((int,), 0, 1),\n' for k in keys) + "}\n"}
            if table is not None:
                files["satellite/program/config_names.py"] = f"NAMES = {table!r}\n"
            return [], lambda path: files.get(path, "")

        with mock.patch.object(ps, "_reader", reader):
            return ps.names("v0.5.2") - ps.names()

    def test_a_renamed_setting_that_keeps_its_old_name_is_not_a_removal(self):
        removed = self.removed_settings((["limiar_palavra", "volume_sons"], None),
                                        (["limiar_palavra"], {"limiar_palavra": "wake_threshold"}))
        self.assertEqual(removed, {"setting:volume_sons"})

    def test_a_changed_english_name_is_a_removal(self):
        removed = self.removed_settings((["mudo"], {"mudo": "mute"}), (["mudo"], {"mudo": "silence"}))
        self.assertEqual(removed, {"setting:mute"})

    def test_a_deleted_english_name_is_a_removal_also_without_a_rule_line(self):
        removed = self.removed_settings(([], {"endereco_friday": "gateway_address"}), ([], {}))
        self.assertEqual(removed, {"setting:gateway_address"})

    def test_every_setting_of_a_line_is_seen(self):
        source = '_REGRAS = {\n    "volume": ((int,), 0, 1), "mudo": ((bool,), None, None),\n}\n'
        read = {"satellite/program/configuracao.py": source}
        with mock.patch.object(ps, "_reader", lambda ref: ([], lambda path: read.get(path, ""))):
            self.assertEqual({n for n in ps.names() if n.startswith("setting:")}, {"setting:volume", "setting:mudo"})

    def test_an_entity_that_becomes_hidden_is_removed(self):
        base = 'out = [_d("beam_lock", "switch", "B"), _d("reply_wait", "number", "R", hidden=True)]\n'
        tree = ('out = [_d("beam_lock", "switch", "B", hidden=True), _d("reply_wait", "number", "R", hidden=True),\n'
                '       s("shown_once", "A"), s("shown_once", "B", hidden=True)]\n')  # one visible declaration counts

        def reader(ref):
            source = tree if ref is None else base
            return ["agents/x/caps.py"], lambda path: source if path == "agents/x/caps.py" else ""

        with mock.patch.object(ps, "_reader", reader):
            self.assertEqual(ps.names("v0.5.3") - ps.names(), {"entity:beam_lock"})
            self.assertEqual({n for n in ps.names() if n.startswith("entity:")}, {"entity:shown_once"})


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

    def test_a_name_inside_a_longer_name_does_not_count(self):
        notes = "## Breaking changes\n- `memory_views_mode` is gone.\n\n" + OK
        for version in ((0, 4, 14), (0, 5, 0)):  # draft and release
            self.assertEqual(len(ps.problems({"setting:mode"}, (0, 4, 14), version, notes)), 1, version)
            self.assertEqual(ps.problems({"entity:sensor.memory_views_mode"}, (0, 4, 14), version, notes), [], version)

    def test_tool_without_a_taught_routine_may_stay_a_patch(self):
        notes = "## Behaviour changes\nNone.\n\n## House side\ntool old_tool: no taught routine uses it\n"
        self.assertEqual(ps.problems({"tool:old_tool"}, (0, 4, 14), (0, 4, 15), notes), [])
        self.assertEqual(len(ps.problems({"tool:old_tool"}, (0, 4, 14), (0, 4, 15), OK)), 1)

    def test_after_1_0_only_major_is_breaking(self):
        self.assertFalse(ps.is_breaking_bump((1, 2, 0), (1, 3, 0)))
        self.assertTrue(ps.is_breaking_bump((1, 2, 0), (2, 0, 0)))


class Draft(unittest.TestCase):
    """main() on a tree of its own: the manifest version decides which notes file counts."""

    def run_main(self, version, files, removed=("entity:sensor.old_one",)):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "custom_components" / "friday").mkdir(parents=True)
            (root / "custom_components" / "friday" / "manifest.json").write_text(json.dumps({"version": version}))
            (root / "docs" / "release-notes").mkdir(parents=True)
            for name, text in files.items():
                (root / "docs" / "release-notes" / name).write_text(text, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(ps, "ROOT", root), \
                    mock.patch.object(ps, "names", lambda ref=None: set(removed) if ref else set()), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = ps.main(["--base", "v0.5.2"])
        return code, out.getvalue(), err.getvalue()

    NAMED = "## Breaking changes\n- `old_one` is gone.\n\n" + OK
    LINE = "draft: the next release needs a breaking number"

    def test_a_removal_that_the_draft_names_passes(self):
        code, out, _ = self.run_main("0.5.2", {"next.md": self.NAMED})
        self.assertEqual(code, 0)
        self.assertIn(self.LINE, out)

    def test_a_removal_that_the_draft_does_not_name_fails(self):
        code, _, err = self.run_main("0.5.2", {"next.md": "## Breaking changes\n- something.\n\n" + OK})
        self.assertEqual(code, 1)
        self.assertIn("name it under Breaking changes in docs/release-notes/next.md", err)

    def test_a_removal_with_no_draft_fails(self):
        code, _, err = self.run_main("0.5.2", {"v0.5.2.md": self.NAMED})  # the released notes do not count
        self.assertEqual(code, 1)
        self.assertIn("entity:sensor.old_one", err)

    def test_a_tool_without_a_taught_routine_needs_no_breaking_number(self):
        notes = "## House side\ntool old_tool: no taught routine uses it\n"
        code, out, _ = self.run_main("0.5.2", {"next.md": notes}, removed=("tool:old_tool",))
        self.assertEqual(code, 0)
        self.assertNotIn(self.LINE, out)

    def test_a_release_with_a_patch_number_still_fails(self):
        code, _, _ = self.run_main("0.5.3", {"v0.5.3.md": self.NAMED, "next.md": self.NAMED})
        self.assertEqual(code, 1)

    def test_a_release_with_the_breaking_number_passes(self):
        code, out, _ = self.run_main("0.6.0", {"v0.6.0.md": self.NAMED})
        self.assertEqual(code, 0)
        self.assertNotIn(self.LINE, out)


if __name__ == "__main__":
    unittest.main()
