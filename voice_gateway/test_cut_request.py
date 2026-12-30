import types
import unittest

import cut_request as cr


async def no_sleep(_):
    pass


def message(text):
    return types.SimpleNamespace(server_content=types.SimpleNamespace(
        input_transcription=types.SimpleNamespace(text=text)))


class TestText(unittest.TestCase):
    def test_a_text_that_stops_in_the_middle(self):
        for text in ("Como eu faço para apagar o abajur do", "acender a luz da ", "Ligar o...", "", "  ", "colocar o ar no"):
            self.assertTrue(cr.ends_open(text), text)

    def test_a_complete_text(self):
        for text in ("desligar o ventilador", "Friday, para", "Friday", "apaga essa", "volume máximo", "desliga a TV.", "timer de 5"):
            self.assertFalse(cr.ends_open(text), text)

    def test_the_piece_of_a_message(self):
        self.assertEqual(cr.piece_of(message(" luz")), " luz")
        for other in (types.SimpleNamespace(), types.SimpleNamespace(server_content=None), message(None),
                      types.SimpleNamespace(server_content=types.SimpleNamespace(input_transcription=None))):
            self.assertEqual(cr.piece_of(other), "")

    def test_the_answer_is_a_fact_with_what_was_heard(self):
        f = cr.fact("Como eu faço para apagar o abajur do")
        self.assertIs(f["feito"], False)
        self.assertIn("apagar o abajur do", f["situacao"])
        for word in ("satélite", "cérebro", "modelo", "ferramenta", "servidor", "transcri"):
            self.assertNotIn(word, f["situacao"] + cr.fact("")["situacao"])


class TestGuard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.c = cr.CutRequest(sleep=no_sleep)
        self.c.turn_started()

    async def test_a_turn_closed_in_the_middle_turns_nothing_off(self):
        self.c.turn_ended(nothing_seen=True)
        for piece in ("Como eu faço", " para apagar", " o abajur do"):
            self.c.heard(piece)
        self.assertIsNotNone(await self.c.refuse("intent__HassTurnOff"))
        self.assertEqual(self.c.refused, {"intent__HassTurnOff"})

    async def test_an_open_text_alone_is_not_a_cut_request(self):
        # 27 right actions of 28 had such a text: the transcript lost the last word, the model heard it
        self.c.heard("ligar a luminária de")
        self.assertIsNone(await self.c.refuse("intent__HassTurnOff"))
        self.c.turn_ended(nothing_seen=False)
        self.assertIsNone(await self.c.refuse("intent__HassTurnOff"))

    async def test_a_complete_text_runs_also_when_the_satellite_saw_nothing(self):
        self.c.turn_ended(nothing_seen=True)
        self.c.heard("Friday, para")
        self.assertIsNone(await self.c.refuse("parar_timers"))
        self.assertEqual(self.c.refused, set())

    async def test_reading_and_the_brain_are_never_refused(self):
        self.c.turn_ended(nothing_seen=True)
        for tool in cr.HARMLESS:
            self.assertIsNone(await self.c.refuse(tool))

    async def test_it_waits_a_moment_for_a_late_text(self):
        late = iter(("", "", "acender a luz da cozinha"))

        async def sleep(_):
            self.c.heard(next(late, ""))
        self.c._sleep = sleep
        self.c.turn_ended(nothing_seen=True)
        self.assertIsNone(await self.c.refuse("intent__HassTurnOn"))

    async def test_no_text_at_all_and_nothing_seen_runs_nothing(self):
        naps = []

        async def sleep(s):
            naps.append(s)
        self.c._sleep = sleep
        self.c.turn_ended(nothing_seen=True)
        self.assertIsNotNone(await self.c.refuse("intent__HassTurnOn"))
        self.assertLessEqual(sum(naps), cr.TRANSCRIPT_WAIT_S + 0.1)

    async def test_the_next_turn_starts_clean(self):
        self.c.turn_ended(nothing_seen=True)
        self.c.heard("ligar o")
        await self.c.refuse("intent__HassTurnOn")
        self.c.turn_started()
        self.c.heard("o ventilador")
        self.assertIsNone(await self.c.refuse("intent__HassTurnOn"))
        self.assertEqual(self.c.refused, set())


if __name__ == "__main__":
    unittest.main()
