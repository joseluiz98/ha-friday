"""Lists by voice (spec 2026-12-22): matching of list and item names. cd voice_gateway && python3 -m unittest -q test_lists"""
import unittest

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


if __name__ == "__main__":
    unittest.main()
