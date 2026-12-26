"""One person, one conversation (26/12/2026): the word on a second satellite ends the conversation left on the first."""
import asyncio
import os
import unittest

import one_conversation as oc

HERE = os.path.dirname(os.path.abspath(__file__))


class Conversation:
    def __init__(self):
        self.working, self.closed, self.leaving = False, 0, []

    def close(self):
        self.closed += 1


class OneConversationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.o = oc.OpenConversations(step_s=0.01, settle_s=0.05, idle_s=0.02)

    def join(self, name, sat):
        c = Conversation()
        self.o.joined(name, sat, busy=lambda: c.working, close=c.close, leave=c.leaving.append)
        return c

    async def test_the_idle_conversation_of_the_other_satellite_ends(self):
        """26/12 10:34: the office answered 4 times to a person who was already talking to the living room."""
        office = self.join("a", "sat-office")
        room = self.join("b", "sat-room")
        self.assertEqual((office.leaving, room.leaving), ([True], []))  # no new request there from now on
        await asyncio.sleep(0.045)
        self.assertEqual((office.closed, room.closed), (1, 0))

    async def test_a_request_just_said_has_time_to_become_a_tool(self):
        """The person asks the office for the light and 1 s later calls the living room: the light still turns on."""
        office = self.join("a", "sat-office")
        self.join("b", "sat-room")
        await asyncio.sleep(0.005)
        office.working = True
        await asyncio.sleep(0.05)
        self.assertEqual(office.closed, 0)

    async def test_the_word_that_cuts_her_brings_the_person_back(self):
        office = self.join("a", "sat-office")
        office.working = True
        room = self.join("b", "sat-room")
        self.o.returned("a")
        office.working = False
        await asyncio.sleep(0.1)
        self.assertEqual((office.closed, office.leaving), (0, [True, False]))
        self.assertEqual((room.closed, room.leaving), (1, [True]))

    async def test_a_cut_in_a_conversation_that_she_opened_changes_nothing(self):
        room = self.join("b", "sat-room")
        self.o.returned("reminder")
        await asyncio.sleep(0.04)
        self.assertEqual((room.closed, room.leaving), (0, []))

    async def test_work_in_progress_ends_first(self):
        office = self.join("a", "sat-office")
        office.working = True
        self.join("b", "sat-room")
        await asyncio.sleep(0.04)
        self.assertEqual(office.closed, 0)
        office.working = False
        await asyncio.sleep(0.03)
        self.assertEqual(office.closed, 0)  # the answer of the brain is about to be spoken
        await asyncio.sleep(0.08)
        self.assertEqual(office.closed, 1)

    async def test_a_pause_between_the_tool_and_her_speech_is_not_the_end(self):
        office = self.join("a", "sat-office")
        office.working = True
        self.join("b", "sat-room")
        await asyncio.sleep(0.02)
        office.working = False
        await asyncio.sleep(0.02)
        office.working = True
        await asyncio.sleep(0.08)
        self.assertEqual(office.closed, 0)

    async def test_the_same_satellite_is_never_closed_by_itself(self):
        first = self.join("a", "sat-room")
        self.join("b", "sat-room")
        await asyncio.sleep(0.02)
        self.assertEqual(first.closed, 0)

    async def test_a_conversation_that_already_ended_is_left_alone(self):
        office = self.join("a", "sat-office")
        office.working = True
        self.join("b", "sat-room")
        self.o.left("a")
        office.working = False
        await asyncio.sleep(0.1)
        self.assertEqual(office.closed, 0)

    async def test_it_closes_only_once_with_three_satellites(self):
        office = self.join("a", "sat-office")
        office.working = True
        self.join("b", "sat-room")
        self.join("c", "sat-bedroom")
        office.working = False
        await asyncio.sleep(0.12)
        self.assertEqual(office.closed, 1)

    async def test_a_failing_conversation_does_not_reach_the_new_one(self):
        def broken():
            raise RuntimeError("x")
        self.o.joined("a", "sat-office", busy=lambda: False, close=broken)
        with self.assertLogs(level="ERROR"):
            self.join("b", "sat-room")
            await asyncio.sleep(0.06)


class WiringTest(unittest.TestCase):
    """bot.py does not boot in tests: the wiring is checked in the source."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
            cls.src = f.read()

    def test_only_conversations_opened_by_a_person_count(self):
        i = self.src.index("CONVERSAS_ABERTAS.joined(")
        self.assertIn("if eh_satelite and not (id_entrega or timer or apresentacao):", self.src[i - 200:i])

    def test_it_joins_when_connected_and_not_after_a_takeover(self):
        body = self.src[self.src.index("async def on_client_connected"):self.src.index("async def on_client_disconnected")]
        self.assertLess(body.index("if takeover_session.superseded:"), body.index("CONVERSAS_ABERTAS.joined("))

    def test_it_stops_hearing_and_the_word_brings_it_back(self):
        i = self.src.index("CONVERSAS_ABERTAS.joined(")
        self.assertIn("leave=takeover_session.leave", self.src[i:i + 200])
        cut = self.src.index('msg.type == "cortar_fala"')
        self.assertIn("CONVERSAS_ABERTAS.returned(chave_aberta)", self.src[cut:cut + 200])

    def test_it_leaves_in_the_finally_block(self):
        run = self.src.index("await runner.run()")
        self.assertIn("CONVERSAS_ABERTAS.left(chave_aberta)", self.src[run:self.src.index("def _registrar_ram")])

    def test_work_is_her_speech_a_tool_or_the_brain(self):
        i = self.src.index("def trabalhando()")
        body = self.src[i:i + 330]
        for fact in ("takeover_session.turn_open", "estado.voz_falando", "takeover_session.running",
                     "pelo_telegram.segurando(na_janela[0] + estado.pendentes)"):
            self.assertIn(fact, body)


if __name__ == "__main__":
    unittest.main()
