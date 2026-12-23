"""List tools in the voice gateway (spec 2026-12-22). bot.py does not start in tests, so its wiring is read as text.
cd voice_gateway && python3 -m unittest -q test_lists_wiring"""
import os, re, unittest
from types import SimpleNamespace

import lists as ls
import satelite_modo as sm

HERE = os.path.dirname(os.path.abspath(__file__))
FORBIDDEN = ("você deve", "sempre", "nunca", "satélite", "cérebro", "modelo", "ferramenta", "servidor",
             "home assistant")


def bot_py():
    with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
        return f.read()


def piece(start, end):
    t = bot_py()
    i = t.index(start)
    return t[i:t.index(end, i)]


def texts(specs):
    for s in specs:
        yield s["description"]
        for p in s["properties"].values():
            yield p["description"]


class TestLists(unittest.TestCase):
    def test_specs(self):
        specs = ls.tool_specs(["Mercado"])
        self.assertEqual(tuple(s["name"] for s in specs), ls.TOOLS)
        self.assertTrue(specs[0]["description"].endswith("Listas que existem agora: Mercado."))
        self.assertNotIn("Listas que existem", ls.tool_specs([])[0]["description"])
        self.assertIn("agora: Mercado, Oficina.", ls.tool_specs(["Mercado", "Oficina"])[0]["description"])

    def test_parameters(self):
        specs = {s["name"]: s for s in ls.tool_specs([])}
        self.assertEqual({n: (sorted(s["properties"]), s["required"]) for n, s in specs.items()}, {
            "read_list": (["list", "more"], []),
            "add_to_list": (["items", "list"], ["items"]),
            "check_off_list_items": (["all", "items", "list"], []),
            "move_list_items": (["all", "from_list", "items", "to_list"], ["from_list", "to_list"]),
            "create_list": (["items", "name"], ["name"])})
        items = specs["add_to_list"]["properties"]["items"]
        self.assertEqual((items["type"], items["items"]), ("array", {"type": "string"}))

    def test_texts_are_facts(self):
        reasons = [v for k, v in vars(ls).items() if k.startswith("R_")]
        for text in [*texts(ls.tool_specs(["Mercado"])), *reasons]:
            for word in FORBIDDEN:
                self.assertNotIn(word, text.lower())

    def test_old_tools_leave_the_voice(self):
        tools = [SimpleNamespace(name=n) for n in ("todo__get_items", "todo__HassListAddItem", "light__HassLightSet")]
        self.assertEqual([t.name for t in ls.without_old_tools(tools)], ["light__HassLightSet"])

    def test_log_summary_has_counts_only(self):
        r = {"ok": False, "list": "Mercado", "added": ["Leite", "Pão"], "not_found": ["café"], "total": 9,
             "not_changed": ["a"] * 5, "not_changed_total": 7, "checked_off_count": 3}
        self.assertEqual(ls.log_summary(r), "ok=False added=2 not_found=1 not_changed=7 checked_off=3")
        self.assertEqual(ls.log_summary({"ok": False, "reason": ls.R_NO_LIST, "lists": ["Mercado"]}),
                         f"ok=False lists=1 reason={ls.R_NO_LIST}")


class TestWiring(unittest.TestCase):
    def test_build_tools(self):
        t = piece("async def build_tools(", "class TextoDigitadoParaGemini")
        for part in ("house_lists: ls.HouseLists | None = None", "asyncio.wait_for(house_lists.names(), 2)",
                     "ls.without_old_tools(ha_tools.standard_tools)", "ls.tool_specs(names)"):
            self.assertIn(part, t)
        # the names are asked for before the MCP answers, and the list tools are declared when it does not
        self.assertLess(t.index("create_task("), t.index("await mcp.tools()"))
        self.assertGreater(t.index("ls.tool_specs(names)"), t.index("MCP do HA indisponível"))

    def test_routines_keep_the_old_tools(self):
        t = bot_py()
        self.assertIn("nomes_mcp = {t.name for t in ha_tools.standard_tools}", t)
        self.assertIn("build_tools(True)", piece("async def _ferramentas_e_inventario", "def _autorizado"))

    def test_conversation_passes_the_lists(self):
        t = bot_py()
        self.assertEqual(t.count("ls.HouseLists("), 1)
        self.assertLess(t.index("ls.HouseLists("), t.index("= await asyncio.gather(\n        build_tools("))
        self.assertIn("house_lists=listas", t)

    def test_registered(self):
        t = bot_py()
        loop = re.search(r"\n    for (\w+) in ls\.TOOLS:[^\n]*\n((?:        .*\n)+)", t)
        self.assertIsNotNone(loop)  # at function level: on a satellite and on the page
        name, body = loop.group(1), " ".join(loop.group(2).split())
        self.assertIn(f"llm.register_function({name}, takeover_session.tool(listas_da_casa)", body)
        self.assertIn(f'cancel_on_interruption={name} == "read_list"', body)
        self.assertIn("timeout_secs=30", body)

    def test_not_a_house_command(self):
        for name in ls.TOOLS:
            self.assertFalse(sm.e_comando_da_casa(name), name)


if __name__ == "__main__":
    unittest.main()
