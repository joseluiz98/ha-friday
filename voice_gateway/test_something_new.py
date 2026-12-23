"""cd voice_gateway && python3 -m unittest -q test_something_new"""
import ast
import asyncio
import json
import os
import tempfile
import textwrap
import unittest
from datetime import datetime

import something_new as sn
import voice_skills as vs

HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = ("Bom dia com a geometria da natureza! O vombate, um marsupial australiano fofinho, faz fezes em formato de cubo. "
        "Se até ele é estruturado assim, sua quinta-feira vai ser impecável.")
SPARE = "Sabe aquele aroma de terra molhada quando o temporal bate na calçada quente? O nome chique disso é petricor."


def item(i, day=None, text=SPARE):
    return {"id": i, "day": day, "theme": "x", "text": text}


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def stock(self, *items):
        with open(os.path.join(self.dir, "stock.json"), "w", encoding="utf-8") as f:
            json.dump({"items": list(items)}, f)

    def events(self):
        try:
            with open(os.path.join(self.dir, "events.ndjson"), encoding="utf-8") as f:
                return [(r["event"], r["id"]) for r in map(json.loads, f)]
        except FileNotFoundError:
            return []

    def teller(self, hour=8):
        return sn.Teller(self.dir, now=lambda: datetime(2027, 3, 11, hour, 5, tzinfo=sn.BRT))


class TestChoose(unittest.TestCase):
    def test_the_item_of_today_first(self):
        self.assertEqual(sn.choose([item("a"), item("b", "2027-03-11")], set(), {}, "2027-03-11")["id"], "b")

    def test_another_day_told_given_or_offered_too_often_stay_out(self):
        items = [item("old", "2027-03-10"), item("next", "2027-03-12"), item("told"), item("given"), item("tired"), item("ok")]
        self.assertEqual(sn.choose(items, {"told"}, {"tired": 3}, "2027-03-11", {"given"})["id"], "ok")
        self.assertIsNone(sn.choose(items[:-1], {"told"}, {"tired": 3}, "2027-03-11", {"given"}))

    def test_the_least_offered_and_then_the_oldest(self):
        self.assertEqual(sn.choose([item("a"), item("b"), item("c")], set(), {"a": 1}, "2027-03-11")["id"], "b")


class TestTeller(Base):
    def test_gives_each_item_once_in_a_conversation(self):
        self.stock(item("a"), item("b"))
        t = self.teller()
        self.assertEqual([t.give().get("algo_novo"), t.give().get("algo_novo"), t.give()], [SPARE, SPARE, {"erro": sn.EMPTY}])
        self.assertEqual(self.events(), [("offered", "a"), ("offered", "b")])

    def test_no_stock_or_a_broken_one(self):
        self.assertEqual(self.teller().give(), {"erro": sn.EMPTY})
        for broken in ("{", "[]", '{"items": 3}', '{"items": [1, {"id": "a"}]}'):
            with open(os.path.join(self.dir, "stock.json"), "w") as f:
                f.write(broken)
            self.assertEqual(self.teller().give(), {"erro": sn.EMPTY}, broken)

    def test_an_empty_answer_is_a_failed_step_and_an_item_is_not(self):
        self.assertFalse(vs.call_succeeded({"erro": sn.EMPTY}))
        self.stock(item("a"))
        self.assertTrue(vs.call_succeeded(self.teller().give()))

    def test_the_hour_only_when_a_good_morning_comes_late(self):
        self.stock(item("a", text=TEXT))
        self.assertNotIn("hora", self.teller(8).give())
        self.assertIn("15:05", self.teller(15).give()["hora"])
        self.stock(item("b"))
        self.assertNotIn("hora", self.teller(15).give())

    def test_told_only_after_she_says_it(self):
        self.stock(item("a", text=TEXT))
        t = self.teller()
        self.assertEqual(t.said(TEXT), [])  # before the call it is not this item
        t.give()
        self.assertEqual(t.said("Bom dia! Hoje o tempo fica nublado, com máxima de 32 graus e chuva à tarde."), [])
        self.assertEqual(self.teller().give()["algo_novo"], TEXT)  # not told: still there
        heard = []
        for word in ("Bom dia com geometria! O vombate, marsupial australiano, faz fezes em formato de cubo. "
                     "Se ele é estruturado assim, a sua quinta vai ser impecável.").split():
            heard += t.said(word + " ")
        self.assertEqual(heard, ["a"])
        t.note_told(heard)
        self.assertEqual(self.teller().give(), {"erro": sn.EMPTY})

    def test_cut_at_the_start_or_talk_about_something_else_is_not_told(self):
        for said in ("Sabe aquele aroma de terra molhada", "Tempo quente, com temporal à tarde; a terra ainda está molhada.",
                     "Sabe aquele aroma de terra molhada quando o temporal bate"):
            self.assertFalse(sn.was_told(SPARE, said), said)
        self.assertTrue(sn.was_told(SPARE, "Aquele aroma de terra molhada, quando o temporal bate na calçada, tem nome: petricor!"))

    def test_after_a_person_cuts_her_the_next_answer_does_not_count(self):
        self.stock(item("a"))
        t = self.teller()
        t.give()
        self.assertEqual(t.said("Sabe aquele aroma de terra molhada quando"), [])
        t.cut()
        self.assertEqual(t.said("O temporal bate à tarde na calçada quente; o nome chique é petricor."), [])

    def test_a_note_that_fails_does_not_hide_the_item(self):
        self.stock(item("a"))
        os.mkdir(os.path.join(self.dir, "events.ndjson"))
        self.assertEqual(self.teller().give()["algo_novo"], SPARE)

    def test_only_the_speech_right_after_the_call_counts(self):
        self.stock(item("a"))
        t = self.teller()
        t.said(SPARE)
        t.give()
        self.assertEqual(t.said("outra conversa " * 100), [])
        self.assertEqual(t.said(SPARE), [])

    def test_words_from_before_the_second_item_do_not_count_for_it(self):
        self.stock(item("a", text=TEXT), item("b"))
        t = self.teller()
        t.give()
        t.said(SPARE)
        t.give()
        self.assertEqual(t.said("Pois é."), [])

    def test_a_cut_write_does_not_stop_the_feature(self):
        self.stock(item("a"), item("b"))
        with open(os.path.join(self.dir, "events.ndjson"), "wb") as f:
            f.write(b'{"event": "told\xc3')
        t = self.teller()
        t.give()
        t.note_told(["a"])
        self.assertEqual(self.events_after(), ("told", "a"))
        self.assertEqual(sn.read(self.dir)[1:], ({"a"}, {"a": 1}))

    def test_a_broken_line_of_events_does_not_hide_the_others(self):
        self.stock(item("a"), item("b"))
        with open(os.path.join(self.dir, "events.ndjson"), "w") as f:
            f.write('{"event": "made", "id": "a"}\n{bad\n[]\n{"event": "told", "id": "a"}\n')
        t = self.teller()
        t.give()
        self.assertEqual(self.events_after(), ("offered", "b"))

    def events_after(self):
        with open(os.path.join(self.dir, "events.ndjson"), encoding="utf-8", errors="replace") as f:
            r = json.loads(f.read().splitlines()[-1])
        return r["event"], r["id"]


class TestTextsAndWiring(unittest.TestCase):
    def source(self):
        with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
            return f.read()

    def test_spec(self):
        spec = sn.tool_spec()
        self.assertEqual((spec["name"], spec["properties"], spec["required"]), (sn.TOOL, {}, []))

    def test_no_word_of_the_mechanism(self):
        for text in (sn.DESCRIPTION, sn.NOT_TOLD, sn.AFTER_NOON, sn.EMPTY):
            for word in ("satélite", "cérebro", "modelo", "ferramenta", "servidor", "wikipédia"):
                self.assertNotIn(word, text.lower())

    def test_a_routine_can_have_it_as_a_step(self):
        self.assertNotIn(sn.TOOL, vs.FORBIDDEN_STEP_TOOLS)
        skill = {"steps": [{"tool": vs.VOLUME_TOOL, "args": {"numero": 7}}, {"tool": sn.TOOL, "args": {}},
                           {"tool": vs.VOLUME_TOOL, "args": {"numero": 6}}]}
        plan = vs.run_plan(skill, {sn.TOOL})
        self.assertEqual([(p["run"], p["when"]) for p in plan], [(True, "now"), (True, "now"), (True, "after_reply")])

    def test_the_observer_notes_what_was_heard_and_nothing_after_a_takeover(self):
        text = self.source()
        i = text.index("class SomethingNewObserver")
        code = text[i:text.index("\nclass ", i + 1)]

        class Frame:
            text = SPARE

        class Cut:
            pass
        space = {"BaseObserver": object, "TTSTextFrame": Frame, "InterruptionFrame": Cut, "FramePushed": object, "sn": sn}
        exec(compile(code, "bot", "exec"), space)

        class FakeTeller:
            cuts = 0
            def said(self, t): return ["a"] if t == SPARE else []
            def cut(self): FakeTeller.cuts += 1
        push = lambda first=True, frame=None: type("D", (), {"first_push": first, "frame": frame or Frame()})()
        for superseded, data, expected in ((False, push(), [["a"]]), (True, push(), []), (False, push(False), []),
                                           (False, push(frame=object()), [])):
            got = []
            asyncio.run(space["SomethingNewObserver"](FakeTeller(), got.append, lambda s=superseded: s).on_push_frame(data))
            self.assertEqual(got, expected)

        asyncio.run(space["SomethingNewObserver"](FakeTeller(), got.append, lambda: False).on_push_frame(push(frame=Cut())))
        self.assertEqual(FakeTeller.cuts, 1)

    def test_the_step_of_a_routine(self):
        text = self.source()
        i = text.index("        async def call_mcp(step):")
        code = textwrap.dedent(text[i:text.index("        async def set_volume(args):", i)])
        for superseded, answer, expected in ((False, {"algo_novo": "x"}, True), (False, {"erro": "y"}, False), (True, None, False)):
            async def something_new(a=answer):
                self.assertFalse(superseded, "a conversation that another satellite took must not use an item")
                return a
            space = {"sn": sn, "json": json, "mcp": None, "something_new": something_new,
                     "takeover_session": type("T", (), {"superseded": superseded}), "to": type("X", (), {"NOT_RUN_TEXT": "n"})}
            exec(compile(code, "bot", "exec"), space)
            self.assertEqual(asyncio.run(space["call_mcp"]({"tool": sn.TOOL, "args": {}}))[0], expected)

    def test_wiring(self):
        text = self.source()
        ast.parse(text)
        self.assertIn("standard.append(SOMETHING_NEW_FUNCTION)", text)
        self.assertIn("llm.register_function(sn.TOOL, takeover_session.tool(tell_something_new))", text)
        self.assertIn("vs.run_plan(skill, nomes_mcp | {sn.TOOL},", text)
        step = text.index('if step["tool"] == sn.TOOL:')
        self.assertLess(step, text.index('return False, "Home Assistant indisponível"', step))
        self.assertIn("SomethingNewObserver(teller,", text)


if __name__ == "__main__":
    unittest.main()
