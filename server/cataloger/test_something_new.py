"""cd server/cataloger && python3 -m unittest -q test_something_new"""
import json
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path

import run_lucid as rl
import something_new as sn

DAY = date(2027, 3, 11)
ARTICLE = ("O vombate é um marsupial da Austrália.\nOs vombates são os únicos animais que produzem fezes em forma de cubo."
           "\nVivem em tocas.")
PROOF = "Os vombates são os únicos animais que produzem fezes em forma de cubo."
FILL = " e a gente segue firme no café porque a vida pede calma, pão quente e um bom motivo para sair da cama sem reclamar"


def draft(theme="cubo do vombate", text="Bom dia com geometria! O vombate faz fezes em cubo" + FILL + ".", article="Vombate",
          dated=False, facts=True):
    return {"tema": theme, "texto": text, "depende_do_dia": dated,
            "fatos": [{"afirmacao": "fezes em cubo", "artigo": article}] if facts else []}


def verdict(state="confirmada", proof=PROOF, n=1):
    return {"afirmacoes": [{"declarado": 1, "afirmacao": "fezes em cubo", "situacao": state, "prova": proof}] * n}


class FakeWiki:
    def article(self, title):
        return [("pt", title, ARTICLE)] if title else []


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.used = []
        self.addCleanup(setattr, rl, "record_usage", rl.record_usage)
        rl.record_usage = lambda usage, day, started=None, model=None, origin="lucid": self.used.append((model, origin))

    def night(self, answers, day=DAY, **kw):
        self.calls = []

        def call(body, key, model=None, steps=None):
            self.calls.append((model, body["contents"][0]["parts"][0]["text"]))
            a = answers.pop(0) if isinstance(answers, list) else answers(model, len(self.calls))
            if isinstance(a, Exception):
                raise a
            return {"candidates": [{"content": {"parts": [{"text": a if isinstance(a, str) else json.dumps(a)}]}}],
                    "usageMetadata": {}}
        return sn.Night("k", day, self.dir, call=call, wiki=FakeWiki(), **kw)

    def good(self):
        """Different themes and articles for each text; spares have no date."""
        n = [0]

        def answer(model, _):
            if model == sn.CHECKER:
                return verdict()
            n[0] += 1
            names = ("lontra", "girafa", "petricor", "transistor", "festivus", "diamante", "helio", "bocejo", "picole", "corvo",
                     "flamingo", "sanduiche")
            name = names[(n[0] + self.shift) % len(names)]
            return draft(theme=name, article=name, text=f"O {name} é um assunto sério" + FILL + ".")
        return answer
    shift = 0


class TestForm(unittest.TestCase):
    def refused(self, d, past=(), any_day=False):
        with self.assertRaises(sn.Refused) as e:
            sn.check_form(sn.parse_draft(json.dumps(d)), list(past), any_day)
        return str(e.exception)

    def test_a_good_text_passes(self):
        sn.check_form(sn.parse_draft(json.dumps(draft())), [], False)

    def test_length_markup_and_missing_text(self):
        self.assertIn("words", self.refused(draft(text="Curto demais.")))
        self.assertIn("words", self.refused(draft(text="palavra " * 71)))
        self.assertIn("markup", self.refused(draft(text="Bom dia **vombate**" + FILL)))
        self.assertIn("markup", self.refused(draft(text="Bom dia 🎉" + FILL)))
        self.assertIn("missing", self.refused(draft(text="")))
        self.assertIn("missing", self.refused(draft(theme=None)))

    def test_a_spare_has_no_date(self):
        for text in ("Hoje é dia de vombate" + FILL, "Sua quinta-feira vai bem" + FILL, "Em março" + FILL):
            self.assertEqual(self.refused(draft(text=text), any_day=True), "tied to a day")
        self.assertEqual(self.refused(draft(dated=True, text="Oi" + FILL), any_day=True), "tied to a day")

    def test_theme_and_article_do_not_come_back(self):
        self.assertIn("theme", self.refused(draft(), [{"theme": "O cocô em cubo do vombate"}]))
        self.assertIn("article", self.refused(draft(), [{"theme": "bichos quadrados", "articles": ["vombate"]}]))

    def test_the_kind_of_theme_can_come_back(self):
        for new, old in (("origem da palavra sabotagem", "origem da palavra salário"), ("o cheiro do café", "Dia do café"),
                         ("sono das girafas", "sono das lontras")):
            sn.check_form(sn.parse_draft(json.dumps(draft(theme=new))), [{"theme": old}], False)

    def test_what_is_a_date(self):
        for text in ("Hoje tem festa", "sua quinta-feira", "neste sábado", "em maio", "no dia 25", "neste inverno", "é Natal",
                     "Bom Dia do Mágico", "25 de março", "Sua terça promete", "25/12", "Dezembro chegou"):
            self.assertTrue(sn.is_dated(text), text)
        for text in ("Rio de Janeiro", "pela segunda vez", "um marco da ciência", "cidade natal", "hoje em dia", "a quinta parte", "na segunda vez", "de maiô na praia",
                     "Bom dia com café"):
            self.assertFalse(sn.is_dated(text), text)
        self.assertEqual(self.refused(draft(text="Bom dia com vombate" + FILL), any_day=True), "tied to a day")

    def test_two_questions_in_a_row(self):
        q = draft(text="Quer saber do vombate" + FILL + "?")
        self.assertIn("in a row", self.refused(q, [{"theme": "sal", "text": "Quer música?"}]))
        sn.check_form(sn.parse_draft(json.dumps(q)), [{"theme": "sal", "text": "Boa."}], False)


class TestVerdict(unittest.TestCase):
    def test_confirmed_with_a_real_proof(self):
        sn.check_verdict(verdict(), [ARTICLE], self.DRAFT)

    DRAFT = {"text": "fezes em cubo", "facts": [{"claim": "a", "article": "b"}]}

    def test_each_declared_fact_and_each_number_needs_a_proof(self):
        two = dict(self.DRAFT, facts=self.DRAFT["facts"] * 2)
        number = dict(self.DRAFT, text="O vombate faz 100 cubos")
        for d, v in ((two, verdict()), (two, verdict(n=2)), (number, verdict()), (dict(number, facts=[]), verdict(n=0))):
            with self.assertRaises(sn.Refused):
                sn.check_verdict(v, [ARTICLE], d)
        sn.check_verdict(verdict(proof="faz 100 cubos por dia"), ["Ele faz 100 cubos por dia."], number)

    def test_numbers_are_whole_values(self):
        self.assertEqual(sn.numbers("3 106 quilates, 1.500, 1,200 e 621,20 em 1905."), {"3106", "1500", "1200", "621.20", "1905"})
        text = dict(self.DRAFT, text="O polvo tem 3.000 ventosas")
        with self.assertRaises(sn.Refused):
            sn.check_verdict(verdict(proof="tem 3 corações e 2.000 ventosas"), ["tem 3 corações e 2.000 ventosas"], text)
        sn.check_verdict(verdict(proof="tem cerca de 3000 ventosas"), ["tem cerca de 3000 ventosas"], text)

    def test_a_proof_does_not_end_in_the_middle_of_a_word_or_number(self):
        with self.assertRaises(sn.Refused):
            sn.check_verdict(verdict(proof="A lontra dorme 2"), ["A lontra dorme 20 horas."], self.DRAFT)

    def test_everything_else_is_refused(self):
        for v in (verdict("contrariada"), verdict("ausente", ""), verdict(proof="Vombates fazem cubos perfeitos todo dia"),
                  verdict(proof="cubo"), {}, [], {"afirmacoes": [None]}):
            with self.assertRaises(sn.Refused):
                sn.check_verdict(v, [ARTICLE], self.DRAFT)


class TestNight(Base):
    def test_first_night_fills_the_day_and_the_spares(self):
        ready, tries, refused = self.night(self.good()).run()
        self.assertEqual((ready, tries, refused), (3, 3, []))
        items = sn.read_stock(self.dir)
        self.assertEqual([i.get("made_for") for i in items], ["2027-03-11", None, None])
        self.assertEqual({o for _, o in self.used}, {"something-new"})
        writes = [c for m, c in self.calls if m == sn.WRITER]
        self.assertIn("quinta-feira, 11 de março de 2027", writes[0])
        self.assertIn("qualquer dia", writes[1])
        self.assertIn(items[0]["theme"], writes[1])
        self.assertIn(items[0]["text"], writes[1])

    def test_a_refused_text_is_written_again(self):
        good = self.good()
        first = []

        def answer(model, n):
            if model == sn.CHECKER and not first:
                first.append(1)
                return verdict("contrariada")
            return good(model, n)
        ready, tries, refused = self.night(answer).run()
        self.assertEqual((ready, tries, len(refused)), (3, 4, 1))

    def test_never_more_than_the_limit(self):
        ready, tries, _ = self.night(lambda m, n: draft(text="curto") if m == sn.WRITER else verdict()).run()
        self.assertEqual((ready, tries), (0, sn.MAX_TRIES))

    def test_no_check_of_a_declared_fact_is_a_refusal(self):
        with self.assertRaises(sn.Refused):
            self.night([draft(), verdict(n=0)]).make([], False)

    def test_a_pure_joke_with_no_fact_passes(self):
        self.assertTrue(self.night([draft(facts=False), verdict(n=0)]).make([], False)["text"])

    def test_the_other_writer_takes_over(self):
        good = self.good()
        n = self.night(lambda m, k: rl.LucidCallError("HTTP 404") if m == sn.WRITER else
                       (verdict() if "Trechos da Wikip" in self.calls[-1][1] else good("w", k)))
        self.assertEqual(n.run()[0], 3)
        self.assertEqual([m for m, _ in self.calls].count(sn.WRITER), 1)
        self.assertEqual(sn.read_stock(self.dir)[0]["model"], sn.WRITER_FALLBACK)

    def test_no_answer_at_all_stops_the_night_and_keeps_the_stock(self):
        self.night(self.good()).run()
        ready, tries, refused = self.night(lambda m, n: rl.LucidCallError("down"), day=DAY + timedelta(1)).run()
        self.assertEqual((ready, tries, len(refused)), (3, 1, 1))

    def test_an_item_with_a_date_leaves_after_its_day_and_its_theme_is_free_again(self):
        self.night([draft(dated=True), verdict()], clock=iter([0, 0, 10**6]).__next__).run()
        self.assertEqual(sn.read_stock(self.dir)[0]["day"], "2027-03-11")
        events = sn.read_events(self.dir)
        self.assertEqual(sn.usable(sn.read_stock(self.dir), events, DAY + timedelta(1)), [])
        self.assertEqual(sn.history([], events), [])

    def test_told_items_leave_the_stock_and_stay_in_the_history(self):
        self.night(self.good()).run()
        first = sn.read_stock(self.dir)[0]
        sn.append_event({"event": "told", "id": first["id"], "ts": "x"}, self.dir)
        self.shift = 5
        self.night(self.good(), day=DAY + timedelta(1)).run()
        self.assertNotIn(first["id"], [i["id"] for i in sn.read_stock(self.dir)])
        self.assertIn(first["theme"], self.calls[0][1])

    def test_nobody_listens_the_stock_stops_growing(self):
        for d in range(10):
            self.shift = d * 3
            self.night(self.good(), day=DAY + timedelta(d)).run()
        self.assertEqual(len(sn.read_stock(self.dir)), sn.MAX_UNDATED)
        self.assertEqual(self.calls, [])

    def test_offered_three_times_and_never_told_leaves(self):
        self.night(self.good()).run()
        i = sn.read_stock(self.dir)[0]
        for _ in range(3):
            sn.append_event({"event": "offered", "id": i["id"]}, self.dir)
        self.assertNotIn(i, sn.usable(sn.read_stock(self.dir), sn.read_events(self.dir), DAY))

    def test_another_title_of_an_article_already_used(self):
        n = self.night([draft(theme="tocas", article="Vombates")])
        n.wiki.article = lambda title: [("pt", "Vombate", ARTICLE)]
        with self.assertRaises(sn.Refused):
            n.make([{"theme": "sal", "articles": ["Vombate"]}], False)
        self.assertEqual(len(self.calls), 1)  # refused before the paid check

    def test_an_answer_with_no_text_also_calls_the_other_writer(self):
        self.assertEqual(self.night(["", draft(), verdict()]).make([], False)["model"], sn.WRITER_FALLBACK)

    def test_wikipedia_down_stops_the_night(self):
        n = self.night(self.good())
        n.wiki = sn.Wikipedia(lambda req, timeout=None: (_ for _ in ()).throw(OSError("net")), lambda s: None)
        self.assertEqual(n.run()[:2], (0, 1))

    def test_a_cut_write_does_not_stop_the_feature_nor_swallow_the_next_line(self):
        (self.dir / "events.ndjson").write_bytes('{"event": "maç'.encode()[:-1])
        sn.append_event({"event": "told", "id": "a"}, self.dir)
        self.assertEqual([e["id"] for e in sn.read_events(self.dir)], ["a"])
        self.assertEqual(self.night(self.good()).run()[0], 3)

    def test_one_text_fits_between_the_last_start_and_the_limit_of_the_unit(self):
        one_call = sum(t + w for _, t, w in sn.CALL_STEPS)
        unit = (Path(sn.__file__).parents[1] / "systemd" / "friday-something-new.service").read_text()
        limit = int(unit.split("TimeoutStartSec=")[1].split()[0])
        self.assertLess(sn.DEADLINE_S + 3 * one_call + 600, limit)

    def test_a_broken_stock_starts_again(self):
        (self.dir / "stock.json").write_text("{")
        self.assertEqual(self.night(self.good()).run()[0], 3)


class TestWikipedia(unittest.TestCase):
    def test_search_english_and_wait_on_429(self):
        slept, urls = [], []
        pages = [urllib.error.HTTPError("u", 429, "busy", {}, None), {"pages": [{"title": "X", "missing": True}]},
                 {"search": [{"title": "Vombate"}]},
                 {"pages": [{"title": "Vombate", "extract": "pt", "langlinks": [{"title": "Wombat"}]}]},
                 {"pages": [{"title": "Wombat", "extract": "en"}]}]

        class R:
            def __init__(self, d): self.d = d
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"query": self.d}).encode()

        def urlopen(req, timeout=None):
            urls.append(req.full_url)
            p = pages.pop(0)
            if isinstance(p, Exception):
                raise p
            return R(p)
        w = sn.Wikipedia(urlopen, slept.append)
        expected = [("pt", "Vombate", "pt"), ("en", "Wombat", "en")]
        self.assertEqual(w.article("Vombates"), expected)
        self.assertEqual(w.article("Vombates"), expected)
        self.assertIn(20, slept)
        self.assertEqual(len(urls), 5)
        self.assertEqual(w.article(None), [])

    def test_relevant_keeps_the_start_and_the_paragraph_of_the_claim(self):
        text = "\n".join(["Início do artigo."] + ["enchimento " * 50] * 40 + ["O sono dura 2 horas por dia."])
        cut = sn.relevant(text, "o sono dura 2 horas", 2000)
        self.assertLessEqual(len(cut), 2100)
        self.assertTrue(cut.startswith("Início") and cut.endswith("2 horas por dia."))


class TestTexts(unittest.TestCase):
    def test_the_prompts_and_the_unit(self):
        here = Path(sn.__file__).parent
        for name in ("something_new_prompt.md", "something_new_check_prompt.md"):
            self.assertIn("Responda só com JSON", (here / name).read_text(encoding="utf-8"))
        units = here.parent / "systemd"
        self.assertIn("/opt/friday/cataloger/something_new.py", (units / "friday-something-new.service").read_text())
        self.assertIn("friday-something-new.timer", (here.parent / "install.sh").read_text())

    def test_each_model_has_a_price(self):
        prices = json.loads((Path(sn.__file__).parents[1] / "cost" / "prices.json").read_text())
        for model in (sn.WRITER, sn.WRITER_FALLBACK, sn.CHECKER):
            self.assertIn(model, prices)


if __name__ == "__main__":
    unittest.main()
