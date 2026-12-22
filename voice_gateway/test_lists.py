"""Lists by voice (spec 2026-12-22): matching of list and item names. cd voice_gateway && python3 -m unittest -q test_lists"""
import asyncio
import unittest
from unittest import mock

import lists as ls

I = lambda *t: [ls.Item(str(n), x) for n, x in enumerate(t)]


def found(q, *t):
    m, c = ls.pick(q, I(*t), lambda i: i.text)
    return m and m.text, [x.text for x in c]


class TestMatching(unittest.TestCase):
    def test_words(self):
        self.assertEqual(ls.words("  O Café da Cápsula! "), ("cafe", "capsula"))
        self.assertEqual(ls.words("Pilhas"), ls.words("pilha"))
        self.assertEqual(ls.words("gás"), ("gas",))            # 3 letters: the final s stays
        self.assertEqual(ls.words("o de a"), ())
    def test_plural_pairs_match(self):
        for a, b in (("pão", "pães"), ("limão", "limões"), ("papel", "papéis"), ("flor", "flores"),
                     ("árvore", "árvores"), ("arroz", "arrozes"), ("item", "itens"), ("pilha", "pilhas"),
                     ("sal", "sais"), ("tomate", "tomates")):
            self.assertEqual(ls.words(a), ls.words(b), (a, b))
    def test_equal_text_wins_over_part(self):
        self.assertEqual(found("café", "Café de cápsula", "Café"), ("Café", []))
    def test_part_of_the_name(self):
        self.assertEqual(found("feedback de luz", "Leite", "Feedback na luz do volume"), ("Feedback na luz do volume", []))
    def test_plural(self):
        self.assertEqual(found("pilhas", "Pilha AA", "Leite"), ("Pilha AA", []))
    def test_two_candidates_change_nothing(self):
        self.assertEqual(found("saco", "Saco de lixo", "Leite", "Saco de pão"), (None, ["Saco de lixo", "Saco de pão"]))
    def test_same_text_twice_uses_the_first(self):
        m, c = ls.pick("café", I("Café", "café"), lambda i: i.text)
        self.assertEqual((m.uid, c), ("0", []))
    def test_no_match(self):
        self.assertEqual(found("arroz", "Leite"), (None, []))
        self.assertEqual(found("o", "O leite"), (None, []))    # only an article: no match

class TestLists(unittest.TestCase):
    L = [ls.HouseList("todo.a", "Shopping list", True), ls.HouseList("todo.b", "Ideias de automação"),
         ls.HouseList("todo.c", "Ideias de jardim")]
    def test_find(self):
        for q, want in ((None, "todo.a"), ("", "todo.a"), ("minha lista", "todo.a"), ("lista de compras", "todo.a"),
                        ("shopping list", "todo.a"), ("IDEIAS DE AUTOMACAO", "todo.b"), ("jardim", "todo.c")):
            self.assertEqual(ls.find_list(q, self.L)[0].id, want, q)
    def test_ambiguous_and_unknown(self):
        self.assertEqual([x.id for x in ls.find_list("ideias", self.L)[1]], ["todo.b", "todo.c"])
        self.assertEqual(ls.find_list("viagem", self.L), (None, []))
    def test_no_name_and_no_default(self):
        self.assertEqual(ls.find_list(None, self.L[1:]), (None, []))
    def test_compras_is_an_extra_name_of_the_shopping_list_default(self):
        mercado = ls.HouseList("todo.m", "Mercado", True)
        compras = ls.HouseList("todo.c", "Compras")
        self.assertEqual(ls.find_list("compras", [mercado, compras])[0].id, "todo.c")
        self.assertEqual(ls.find_list("lista de compras", [mercado, compras])[0].id, "todo.c")
        shopping = ls.HouseList("todo.s", "Shopping list", True)
        self.assertEqual(ls.find_list("compras", [shopping, compras])[0].id, "todo.c")
        sitio = ls.HouseList("todo.t", "Compras do sítio")
        self.assertEqual(ls.find_list("compras", [shopping, sitio])[0].id, "todo.s")
        self.assertEqual(ls.find_list("compras do sítio", [shopping, sitio])[0].id, "todo.t")
        self.assertEqual(ls.find_list("compras", [mercado]), (None, []))
    def test_lista_words_are_dropped_from_list_names_too(self):
        lists = [ls.HouseList("todo.v", "Lista de viagem"), ls.HouseList("todo.l", "Viagem longa")]
        self.assertEqual(ls.find_list("lista de viagem", lists)[0].id, "todo.v")
        self.assertEqual(ls.find_list("viagem longa", lists)[0].id, "todo.l")
    def test_a_list_named_only_lista_never_crashes(self):
        self.assertEqual(ls.find_list("viagem", [ls.HouseList("todo.x", "Lista")]), (None, []))
        self.assertEqual(ls.find_list("lista", [ls.HouseList("todo.x", "Lista")]), (None, []))
    def test_as_items(self):
        self.assertEqual(ls.as_items("leite"), ["leite"])
        self.assertEqual(ls.as_items([" leite ", "", None, 3, "pão"]), ["leite", "pão"])
        self.assertEqual(ls.as_items(None), [])


class Failure(Exception):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


REFUSED, UNKNOWN = Failure("refused"), Failure("unknown")


class FakeClient:
    """In memory, same methods as ListsClient. fail: {(method, list name or item text): exception}."""

    def __init__(self, **stock):
        self.stock = {n: [ls.Item(f"{n}{i}", t.lstrip("~"), t.startswith("~")) for i, t in enumerate(v)]
                      for n, v in stock.items()} or {"Mercado": []}
        self.fail, self.calls, self.serial = {}, [], 0
        self.default = "Mercado"

    def _check(self, method, key=None):
        if (method, key) in self.fail:
            raise self.fail[method, key]

    def _write(self, method, key, *call):
        self.calls.append((method, *call))
        self._check(method, key)

    def _find(self, list_id, uid):
        return next(n for n, i in enumerate(self.stock[list_id]) if i.uid == uid)

    async def lists(self):
        await asyncio.sleep(0)
        self._check("lists")
        return [ls.HouseList(n, n, n == self.default) for n in self.stock]

    async def items(self, list_id):
        await asyncio.sleep(0)
        self._check("items", list_id)
        return list(self.stock[list_id])

    async def add(self, list_id, text):
        self._write("add", text, list_id, text)
        self.serial += 1
        self.stock[list_id].append(ls.Item(f"new{self.serial}", text))

    async def set_done(self, list_id, uid, done):
        n = self._find(list_id, uid)
        text = self.stock[list_id][n].text
        self._write("set_done", text, list_id, uid, done)
        self.stock[list_id][n] = ls.Item(uid, text, done)

    async def remove(self, list_id, uid):
        n = self._find(list_id, uid)
        self._write("remove", self.stock[list_id][n].text, list_id, uid)
        del self.stock[list_id][n]

    async def create(self, name):
        self._write("create", name, name)
        self.stock[name] = []
        return ls.HouseList(name, name)

    def open(self, name):
        return [i.text for i in self.stock[name] if not i.done]


class OpsCase(unittest.IsolatedAsyncioTestCase):
    def house(self, **stock):
        self.client = FakeClient(**stock)
        self.lists = ls.HouseLists(self.client)
        return self.lists

    async def run_tool(self, tool, **args):
        return await self.lists.run(tool, args)

    def methods(self):
        return [c[0] for c in self.client.calls]


THINGS = [f"coisa{n:02}" for n in range(21)]


class TestRead(OpsCase):
    async def test_read_parts(self):
        for count in (0, 1, 5, 6, 10, 11, 21):
            self.house(Mercado=THINGS[:count])
            out = await self.run_tool("read_list")
            self.assertEqual((out["ok"], out["total"], out["remaining"]), (True, count, max(count - 5, 0)))
            if not count:
                self.assertNotIn("items", out)
            heard = out.get("items", [])
            while out["remaining"]:
                out = await self.run_tool("read_list", more=True)
                self.assertLessEqual(len(out["items"]), 5)
                heard += out["items"]
            self.assertEqual(heard, THINGS[:count])

    async def test_read_without_more_starts_again(self):
        self.house(Mercado=THINGS[:7])
        first = await self.run_tool("read_list")
        await self.run_tool("read_list", more=True)
        self.assertEqual(await self.run_tool("read_list", more="true"), first)
        self.assertEqual((await self.run_tool("read_list", more=True))["items"], THINGS[5:7])

    async def test_item_checked_off_between_parts_skips_nothing(self):
        self.house(Mercado=THINGS[:7])
        await self.run_tool("read_list")
        await self.run_tool("check_off_list_items", items=[THINGS[1]])
        self.assertEqual((await self.run_tool("read_list", more=True))["items"], THINGS[5:7])

    async def test_done_items_are_not_read(self):
        self.house(Mercado=["~sal", "arroz"])
        self.assertEqual(await self.run_tool("read_list"),
                         {"ok": True, "list": "Mercado", "total": 1, "items": ["arroz"], "remaining": 0})

    async def test_no_list_name_uses_the_default(self):
        self.house(Jardim=["pá"], Mercado=["sal"])
        self.assertEqual((await self.run_tool("read_list"))["list"], "Mercado")


class TestListProblems(OpsCase):
    async def test_unknown_list_returns_the_names(self):
        self.house(Mercado=[], Jardim=[])
        for tool in ("read_list", "add_to_list", "check_off_list_items"):
            self.assertEqual(await self.run_tool(tool, list="viagem", items=["sal"]),
                             {"ok": False, "reason": ls.R_NO_LIST, "lists": ["Mercado", "Jardim"]})
        self.assertEqual((await self.run_tool("read_list", list=5))["reason"], ls.R_NO_LIST)
        self.assertEqual(self.client.calls, [])

    async def test_ambiguous_list_returns_the_candidates(self):
        self.house(**{"Mercado": [], "Ideias de jardim": [], "Ideias de luz": []})
        self.assertEqual(await self.run_tool("add_to_list", list="ideias", items=["sal"]),
                         {"ok": False, "reason": ls.R_MANY_LISTS, "lists": ["Ideias de jardim", "Ideias de luz"]})
        self.assertEqual(self.client.calls, [])

    async def test_no_name_and_no_default(self):
        self.house(Jardim=[])
        self.assertEqual(await self.run_tool("read_list"),
                         {"ok": False, "reason": ls.R_NO_LIST, "lists": ["Jardim"]})


class TestAdd(OpsCase):
    async def test_add(self):
        self.house()
        self.assertEqual(await self.run_tool("add_to_list", items=["leite", " pão de LÓ "]),
                         {"ok": True, "list": "Mercado", "added": ["Leite", "Pão de LÓ"], "total": 2})
        self.assertEqual(self.client.open("Mercado"), ["Leite", "Pão de LÓ"])

    async def test_add_open_item_is_not_repeated(self):
        self.house(Mercado=["Pães"])
        self.assertEqual(await self.run_tool("add_to_list", items=["pão"]),
                         {"ok": True, "list": "Mercado", "already_there": ["Pães"], "total": 1})
        self.assertEqual(await self.run_tool("add_to_list", items=["leite", "Leite"]),
                         {"ok": True, "list": "Mercado", "added": ["Leite"], "total": 2})
        self.assertEqual(self.methods(), ["add"])

    async def test_only_a_lower_case_first_word_gets_a_capital(self):
        self.house()
        out = await self.run_tool("add_to_list", items=["iPhone", "eSIM novo", "leite", "pão PITA"])
        self.assertEqual(out["added"], ["iPhone", "eSIM novo", "Leite", "Pão PITA"])

    async def test_items_without_words_are_not_all_the_same(self):
        self.house(Mercado=["🍞"])
        out = await self.run_tool("add_to_list", items=["🥛"])
        self.assertEqual(out["added"], ["🥛"])

    async def test_add_done_item_is_opened_again(self):
        self.house(Mercado=["~Leite"])
        out = await self.run_tool("add_to_list", items=["leite"])
        self.assertEqual((out["ok"], out["added"], out["total"]), (True, ["Leite"], 1))
        self.assertEqual(self.client.calls, [("set_done", "Mercado", "Mercado0", False)])

    async def test_text_length(self):
        self.house()
        out = await self.run_tool("add_to_list", items=["x" * 200, "y" * 201])
        self.assertEqual((out["ok"], out["added"], out["not_changed"]),
                         (False, ["X" + "x" * 199], ["y" * 201]))
        self.assertEqual(self.methods(), ["add"])

    async def test_failed_add_is_not_tried_twice(self):
        self.house()
        self.client.fail["add", "Sal"] = UNKNOWN
        out = await self.run_tool("add_to_list", items=["sal", "sal", "arroz"])
        self.assertEqual((out["not_known"], out["not_changed"]), (["Sal"], ["Arroz"]))
        self.assertNotIn("reason", out)
        self.assertNotIn("total", out)
        self.assertEqual(self.methods(), ["add"])

    async def test_add_stops_after_an_unknown_answer(self):
        self.house(Mercado=["Pão", "~Vinho"])
        self.client.fail["add", "Sal"] = UNKNOWN
        out = await self.run_tool("add_to_list", items=["sal", "pão", "vinho", "mel"])
        self.assertEqual(out, {"ok": False, "list": "Mercado", "already_there": ["Pão"], "not_known": ["Sal"],
                               "not_changed": ["Vinho", "Mel"]})
        self.assertEqual(self.methods(), ["add"])
        del self.client.fail["add", "Sal"]
        self.assertEqual((await self.run_tool("add_to_list", items="mel"))["added"], ["Mel"])

    async def test_create_stops_after_an_unknown_answer(self):
        self.house()
        self.client.fail["add", "Mala"] = UNKNOWN
        out = await self.run_tool("create_list", name="Praia", items=["mala", "sunga"])
        self.assertEqual((out["not_known"], out["not_changed"]), (["Mala"], ["Sunga"]))
        self.assertEqual(self.methods(), ["create", "add"])

    async def test_add_without_items(self):
        self.house()
        for items in (None, [], ["  "], 5):
            self.assertEqual(await self.run_tool("add_to_list", items=items),
                             {"ok": False, "reason": ls.R_NO_ITEMS})


class TestCheckOff(OpsCase):
    async def test_check_off_several(self):
        self.house(Mercado=["Café", "Saco de lixo", "Saco de pão", "~Arroz"])
        out = await self.run_tool("check_off_list_items", items=["café", "saco", "arroz"])
        self.assertEqual(out, {"ok": False, "list": "Mercado", "checked_off": ["Café"], "not_found": ["arroz"],
                               "ambiguous": [{"said": "saco", "candidates": ["Saco de lixo", "Saco de pão"],
                                              "total": 2}], "remaining": 2})

    async def test_at_most_5_candidates(self):
        self.house(Mercado=[f"saco {n}" for n in range(7)])
        entry = (await self.run_tool("check_off_list_items", items="saco"))["ambiguous"][0]
        self.assertEqual((len(entry["candidates"]), entry["total"]), (5, 7))

    async def test_each_item_is_matched_after_the_ones_before(self):
        self.house(Mercado=["Saco de lixo", "Saco de pão"])
        out = await self.run_tool("check_off_list_items", items=["saco de lixo", "saco"])
        self.assertEqual((out["ok"], out["checked_off"], out["remaining"]),
                         (True, ["Saco de lixo", "Saco de pão"], 0))

    async def test_check_off_all(self):
        self.house(Mercado=["a1", "b2", "c3", "~d4"])
        out = await self.run_tool("check_off_list_items", all=True)
        self.assertEqual((out["ok"], out["checked_off_count"], out.get("remaining", 0)), (True, 3, 0))
        self.assertNotIn("checked_off", out)
        self.assertEqual(self.methods(), ["set_done"] * 3)

    async def test_check_off_without_items(self):
        self.house(Mercado=["sal"])
        for args in ({}, {"all": "true"}, {"all": 1}, {"items": []}):
            self.assertEqual(await self.run_tool("check_off_list_items", **args),
                             {"ok": False, "reason": ls.R_NO_ITEMS})
        self.assertEqual(self.client.calls, [])

    async def test_failure_in_the_middle(self):
        self.house(Mercado=["sal", "arroz", "feijão"])
        self.client.fail["set_done", "arroz"] = REFUSED
        self.client.fail["set_done", "feijão"] = UNKNOWN
        out = await self.run_tool("check_off_list_items", items=["sal", "arroz", "feijão"])
        self.assertEqual((out["ok"], out["checked_off"], out["not_changed"], out["not_known"]),
                         (False, ["sal"], ["arroz"], ["feijão"]))
        self.assertNotIn("reason", out)
        self.assertNotIn("remaining", out)

    async def test_all_stops_after_an_unknown_answer(self):
        self.house(Mercado=THINGS[:12])
        self.client.fail["set_done", "coisa01"] = UNKNOWN
        out = await self.run_tool("check_off_list_items", all=True)
        self.assertEqual(out, {"ok": False, "list": "Mercado", "checked_off_count": 1, "not_known": ["coisa01"],
                               "not_changed": THINGS[2:7], "not_changed_total": 10})
        self.assertEqual(self.methods(), ["set_done"] * 2)

    async def test_problem_texts_are_at_most_5(self):
        self.house(Mercado=THINGS[:6])
        for thing in THINGS[:6]:
            self.client.fail["set_done", thing] = REFUSED
        out = await self.run_tool("check_off_list_items", items=THINGS[:5])
        self.assertEqual(out["not_changed"], THINGS[:5])
        self.assertNotIn("not_changed_total", out)
        out = await self.run_tool("check_off_list_items", all=True)
        self.assertEqual((out["not_changed"], out["not_changed_total"], out["remaining"]), (THINGS[:5], 6, 6))

    async def test_a_repeated_item_touches_only_one(self):
        for stock in (["Leite", "Leite condensado"], ["Café"]):
            self.house(Mercado=stock)
            said = stock[0].lower()
            out = await self.run_tool("check_off_list_items", items=[said, stock[0]])
            self.assertEqual(out, {"ok": True, "list": "Mercado", "checked_off": stock[:1],
                                   "remaining": len(stock) - 1})
            self.assertEqual(self.client.open("Mercado"), stock[1:])

    async def test_refused_items_keep_the_count(self):
        self.house(Mercado=["sal"])
        self.client.fail["set_done", "sal"] = REFUSED
        self.assertEqual((await self.run_tool("check_off_list_items", items="sal"))["remaining"], 1)
        self.client.fail["add", "Arroz"] = REFUSED
        self.assertEqual((await self.run_tool("add_to_list", items="arroz"))["total"], 1)

    async def test_nothing_open_to_check_off_or_move(self):
        self.house(Mercado=["~sal"], Jardim=[])
        self.assertEqual(await self.run_tool("check_off_list_items", all=True),
                         {"ok": True, "list": "Mercado", "checked_off_count": 0, "remaining": 0})
        self.assertEqual(await self.run_tool("move_list_items", to_list="jardim", all=True),
                         {"ok": True, "from_list": "Mercado", "to_list": "Jardim", "moved_count": 0})


class TestMove(OpsCase):
    async def move(self, **args):
        return await self.run_tool("move_list_items", from_list="mercado", to_list="jardim", **args)

    async def test_move_adds_before_removing(self):
        self.house(Mercado=["terra", "sal"], Jardim=[])
        self.assertEqual(await self.move(items=["terra"]),
                         {"ok": True, "from_list": "Mercado", "to_list": "Jardim", "moved": ["terra"]})
        self.assertEqual(self.methods(), ["add", "remove"])
        self.assertEqual((self.client.open("Mercado"), self.client.open("Jardim")), (["sal"], ["terra"]))

    async def test_move_all(self):
        self.house(Mercado=["terra", "vaso", "~sal"], Jardim=["Vaso"])
        out = await self.move(all=True)
        self.assertEqual((out["ok"], out["moved_count"]), (True, 2))
        self.assertNotIn("moved", out)
        self.assertEqual((self.client.open("Mercado"), self.client.open("Jardim")), ([], ["Vaso", "terra"]))

    async def test_move_of_an_item_open_there_only_removes(self):
        self.house(Mercado=["vaso"], Jardim=["Vaso"])
        self.assertEqual((await self.move(items="vaso"))["moved"], ["vaso"])
        self.assertEqual(self.methods(), ["remove"])

    async def test_move_opens_a_done_item_there(self):
        self.house(Mercado=["vaso"], Jardim=["~Vaso"])
        await self.move(items="vaso")
        self.assertEqual(self.methods(), ["set_done", "remove"])

    async def test_move_whose_remove_fails(self):
        for failure, key in ((REFUSED, "in_both"), (UNKNOWN, "not_known")):
            self.house(Mercado=["terra"], Jardim=[])
            self.client.fail["remove", "terra"] = failure
            out = await self.move(items=["terra"])
            self.assertEqual(out, {"ok": False, "from_list": "Mercado", "to_list": "Jardim", key: ["terra"]})
            self.assertEqual(self.client.open("Mercado"), ["terra"])

    async def test_move_whose_add_fails_removes_nothing(self):
        for failure, key in ((REFUSED, "not_changed"), (UNKNOWN, "not_known")):
            self.house(Mercado=["terra", "Terra"], Jardim=[])
            self.client.fail["add", "terra"] = failure
            out = await self.move(all=True)
            self.assertEqual((out["ok"], out[key], out["moved_count"]), (False, ["terra", "Terra"], 0))
            self.assertEqual(self.methods(), ["add"])

    async def test_a_repeated_item_moves_only_one(self):
        for stock in (["Leite", "Leite condensado"], ["Café"]):
            self.house(Mercado=stock, Jardim=[])
            out = await self.move(items=[stock[0].lower(), stock[0]])
            self.assertEqual(out, {"ok": True, "from_list": "Mercado", "to_list": "Jardim", "moved": stock[:1]})
            self.assertEqual((self.client.open("Mercado"), self.client.open("Jardim")), (stock[1:], stock[:1]))

    async def test_move_stops_after_an_unknown_answer(self):
        for method, key in (("add", "not_known"), ("remove", "not_known")):
            self.house(Mercado=["terra", "vaso", "pá"], Jardim=["Vaso"])
            self.client.fail[method, "terra"] = UNKNOWN
            out = await self.move(all=True)
            self.assertEqual((out[key], out["not_changed"], out["moved_count"]), (["terra"], ["vaso", "pá"], 0))
            self.assertEqual(self.methods(), ["add"] if method == "add" else ["add", "remove"])

    async def test_move_to_the_same_list(self):
        self.house(Mercado=["sal"])
        out = await self.run_tool("move_list_items", to_list="mercado", items=["sal"])
        self.assertEqual(out, {"ok": False, "reason": ls.R_SAME_LIST})
        self.assertEqual(self.client.calls, [])


class TestCreate(OpsCase):
    async def test_create_with_items(self):
        self.house()
        self.assertEqual(await self.run_tool("create_list", name=" Viagem ", items=["mala", "mala"]),
                         {"ok": True, "created": True, "list": "Viagem", "added": ["Mala"], "total": 1})
        self.assertEqual(await self.run_tool("create_list", name="Praia"),
                         {"ok": True, "created": True, "list": "Praia"})

    async def test_create_existing_adds_to_it(self):
        self.house(**{"Mercado": [], "Lista de viagem": ["Mala"]})
        out = await self.run_tool("create_list", name="VIAGEM", items=["sunga"])
        self.assertEqual(out, {"ok": True, "created": False, "list": "Lista de viagem",
                               "added": ["Sunga"], "total": 2})
        self.assertEqual(await self.run_tool("create_list", name="viagem"),
                         {"ok": True, "created": False, "list": "Lista de viagem"})
        self.assertNotIn("create", self.methods())

    async def test_create_with_a_failed_item_has_no_total(self):
        self.house()
        self.client.fail["add", "Mala"] = UNKNOWN
        self.assertEqual(await self.run_tool("create_list", name="Praia", items=["mala"]),
                         {"ok": False, "created": True, "list": "Praia", "not_known": ["Mala"]})

    async def test_create_compras_is_the_default_shopping_list(self):
        self.house(**{"Shopping list": []})
        self.client.default = "Shopping list"
        self.assertEqual(await self.run_tool("create_list", name="Compras", items=["sal"]),
                         {"ok": True, "created": False, "list": "Shopping list", "added": ["Sal"], "total": 1})
        self.assertNotIn("create", self.methods())

    async def test_create_part_of_a_name_is_a_new_list(self):
        self.house(**{"Mercado": [], "Compras do sítio": []})
        self.assertTrue((await self.run_tool("create_list", name="Compras"))["created"])

    async def test_create_bad_name(self):
        self.house()
        for name in ("", "   ", "x" * 41, 5, None):
            self.assertEqual(await self.run_tool("create_list", name=name),
                             {"ok": False, "reason": ls.R_BAD_NAME}, name)
        self.assertEqual(self.client.calls, [])
        self.assertTrue((await self.run_tool("create_list", name="x" * 40))["created"])

    async def test_create_that_fails(self):
        for failure, reason in ((REFUSED, ls.R_NOT_CHANGED), (UNKNOWN, ls.R_NOT_KNOWN)):
            self.house()
            self.client.fail["create", "Praia"] = failure
            self.assertEqual(await self.run_tool("create_list", name="Praia", items=["mala"]),
                             {"ok": False, "reason": reason})
            self.assertEqual(self.methods(), ["create"])


class TestDeadline(OpsCase):
    """A request stops writing after DEADLINE_S, so that its result arrives before the tool times out."""

    def slow(self, seconds, **stock):
        """A house where each write takes that long on a fake clock."""
        self.now = 0.0
        self.client = FakeClient(**stock)
        write = self.client._write

        def timed(*call):
            self.now += seconds
            write(*call)

        self.client._write = timed
        self.lists = ls.HouseLists(self.client, clock=lambda: self.now)

    async def test_all_stops_at_the_deadline(self):
        self.assertEqual(ls.DEADLINE_S, 20)
        self.slow(6, Mercado=THINGS[:12])
        out = await self.run_tool("check_off_list_items", all=True)
        self.assertEqual(out, {"ok": False, "list": "Mercado", "checked_off_count": 4, "not_changed": THINGS[4:9],
                               "not_changed_total": 8, "remaining": 8})
        self.assertEqual(self.methods(), ["set_done"] * 4)
        # the next request has its own time
        self.assertTrue((await self.run_tool("add_to_list", items="sal"))["ok"])

    async def test_delete_not_tried_after_the_deadline_is_in_both(self):
        self.slow(25, Mercado=["terra", "vaso"], Jardim=[])
        out = await self.run_tool("move_list_items", to_list="jardim", all=True)
        self.assertEqual(out, {"ok": False, "from_list": "Mercado", "to_list": "Jardim", "moved_count": 0,
                               "in_both": ["terra"], "not_changed": ["vaso"]})
        self.assertEqual(self.methods(), ["add"])

    async def test_lock_wait_past_the_deadline(self):
        for tool, args, reason in (("add_to_list", {"items": "mel"}, ls.R_NOT_CHANGED),
                                   ("check_off_list_items", {"all": True}, ls.R_NOT_CHANGED),
                                   ("move_list_items", {"to_list": "jardim", "all": True}, ls.R_NOT_CHANGED),
                                   ("create_list", {"name": "Praia"}, ls.R_NOT_CHANGED),
                                   ("read_list", {}, ls.R_UNREADABLE)):
            self.slow(25, Mercado=["pá"], Jardim=[])
            first, second = await asyncio.gather(self.run_tool("add_to_list", items="sal"),
                                                 self.run_tool(tool, **args))
            self.assertTrue(first["ok"])
            self.assertEqual(second, {"ok": False, "reason": reason}, tool)
            self.assertEqual(self.methods(), ["add"], tool)

    async def test_no_creation_after_the_deadline(self):
        self.slow(0, Mercado=[])
        read = self.client.lists

        async def slow_read():
            self.now += 25
            return await read()

        self.client.lists = slow_read
        self.assertEqual(await self.run_tool("create_list", name="Praia", items=["mala"]),
                         {"ok": False, "reason": ls.R_NOT_CHANGED})
        self.assertEqual(self.client.calls, [])


class TestRun(OpsCase):
    async def test_unreadable_lists(self):
        self.house()
        self.client.fail["lists", None] = REFUSED
        for tool in ls.TOOLS:
            out = await self.run_tool(tool, name="Praia", to_list="x", items=["sal"])
            self.assertEqual(out, {"ok": False, "reason": ls.R_UNREADABLE}, tool)
        self.assertEqual(await self.lists.names(), [])

    async def test_unreadable_items(self):
        self.house(Mercado=[], Jardim=[])
        self.client.fail["items", "Jardim"] = UNKNOWN
        for tool, args in (("read_list", {"list": "jardim"}),
                           ("move_list_items", {"to_list": "jardim", "items": ["sal"]})):
            self.assertEqual(await self.run_tool(tool, **args), {"ok": False, "reason": ls.R_UNREADABLE})

    async def test_names(self):
        self.assertEqual(await self.house(Mercado=[], Jardim=[]).names(), ["Mercado", "Jardim"])

        async def hang():
            await asyncio.sleep(60)

        self.client.lists = hang
        with mock.patch.object(ls, "NAMES_TIMEOUT_S", 0.01):
            self.assertEqual(await self.lists.names(), [])

    async def test_run_never_raises(self):
        self.house(Mercado=["sal"])
        for tool in ls.TOOLS:
            for args in (None, [], {"items": 5}, {"all": "true"}):
                self.assertIn("ok", await self.lists.run(tool, args))
        self.assertEqual(self.client.calls, [])
        self.assertEqual(await self.run_tool("delete_list"), {"ok": False, "reason": ls.R_NOT_KNOWN})
        self.assertEqual(await self.run_tool("_read_list"), {"ok": False, "reason": ls.R_NOT_KNOWN})

    async def test_cancel_passes_through(self):
        self.house()
        self.client.fail["add", "Sal"] = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.run_tool("add_to_list", items=["sal"])
        self.client.fail.clear()
        out = await asyncio.wait_for(self.run_tool("add_to_list", items=["sal"]), 1)
        self.assertEqual(out["added"], ["Sal"])

    async def test_one_operation_at_a_time(self):
        self.house()
        a, b = await asyncio.gather(self.run_tool("add_to_list", items=["sal"]),
                                    self.run_tool("add_to_list", items=["sal"]))
        self.assertEqual((a["added"], b["already_there"]), (["Sal"], ["Sal"]))


if __name__ == "__main__":
    unittest.main()
