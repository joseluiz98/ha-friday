"""Commands for another room: find the room and talk to its satellite.
cd voice_gateway && python3 -m unittest -q test_rooms"""
import asyncio, unittest
from unittest import mock

import anuncios
import rooms

SATS = {
    "sat-000001": {"comodo": "Sala", "senha": "a" * 43, "ip": "192.0.2.15"},
    "sat-000002": {"comodo": "Escritório", "senha": "b" * 43, "ip": "192.0.2.16"},
    "sat-000003": {"comodo": "Quarto", "senha": "c" * 43, "ip": "192.0.2.17"},
}


def sats(*names):
    return {f"sat-00000{i}": {"comodo": n, "senha": "a" * 43, "ip": f"192.0.2.{i}"} for i, n in enumerate(names, 1)}


class Deps:
    def __init__(self):
        self.satelites = SATS
        self.wifi = {"sat-000001": "192.0.2.5", "sat-000002": "192.0.2.6", "sat-000003": "192.0.2.7"}
        self.commands = []
        self.writes = []
        self.answers = {}   # ip -> dict | Exception
        self.statuses = {}  # ip -> dict | Exception
        self.down = set()   # ips that refuse everything

    async def ip_wifi(self, sid):
        return self.wifi.get(sid)

    def _answer(self, ip, table, default):
        r = ConnectionError(ip) if ip in self.down else table.get(ip, default)
        if isinstance(r, BaseException):
            raise r
        return r

    async def comandar(self, ip, senha, command):
        self.commands.append((ip, command))
        return self._answer(ip, self.answers, {"ok": True})

    async def status(self, ip, senha):
        return self._answer(ip, self.statuses, {"nao_perturbe": False})

    async def mudar_config(self, ip, senha, changes):
        r = self._answer(ip, {}, {"ok": True})
        self.writes.append((ip, changes))
        return r


class TestFindRoom(unittest.TestCase):
    def test_find_room(self):
        for name in (None, "", "Sala", "na sala", "sala de estar"):
            self.assertEqual(rooms.find_room(name, SATS, "sat-000001"), "sat-000001", name)
        for name in ("escritorio", "no Escritório"):
            self.assertEqual(rooms.find_room(name, SATS, "sat-000001"), "sat-000002", name)
        with self.assertRaises(rooms.RoomError) as e:
            rooms.find_room("cozinha", SATS, "sat-000001")
        self.assertEqual(e.exception.rooms, ["Escritório", "Quarto", "Sala"])
        self.assertFalse(e.exception.many)

    def test_equal_name_wins(self):
        two = sats("Quarto", "Quarto de hóspedes")
        self.assertEqual(rooms.find_room("quarto", two, None), "sat-000001")
        self.assertEqual(rooms.find_room("hóspedes", two, None), "sat-000002")
        with self.assertRaises(rooms.RoomError) as e:
            rooms.find_room("quarto", sats("Quarto azul", "Quarto verde"), None)
        self.assertTrue(e.exception.many)

    def test_the_own_room_wins_a_shared_name(self):
        two = sats("Sala", "Sala")
        for own in two:
            for name in ("sala", "sala de estar"):
                self.assertEqual(rooms.find_room(name, two, own), own, name)

    def test_no_own_room_and_no_name_raises(self):
        for name in (None, "  ", "na"):
            with self.assertRaises(rooms.RoomError) as e:
                rooms.find_room(name, SATS, None)
            self.assertFalse(e.exception.many)
        self.assertEqual(rooms.find_room("na", SATS, "sat-000001"), "sat-000001")

    def test_satellite_with_no_room_uses_its_id(self):
        bare = {**SATS, "sat-000002": {"senha": "b" * 43, "ip": "192.0.2.16"}}
        self.assertEqual(rooms.find_room("sat-000002", bare, "sat-000001"), "sat-000002")
        self.assertEqual(rooms.other_rooms(bare, "sat-000001"), ["Quarto", "sat-000002"])

    def test_words(self):
        self.assertEqual(rooms.words("No Escritório, da-casa!"), ("escritorio", "casa"))
        self.assertEqual(rooms.words("o a os as"), ())

    def test_other_rooms(self):
        self.assertEqual(rooms.other_rooms(SATS, "sat-000001"), ["Escritório", "Quarto"])
        self.assertEqual(rooms.other_rooms(SATS, None), ["Escritório", "Quarto", "Sala"])


class TestRoute(unittest.TestCase):
    """The satellite a call goes to; None is the own room."""

    def setUp(self):
        self.built = 0
        self.memory = rooms.TimerRooms()
        self.memory.remember({"timer": {"id": "t000001"}}, "sat-000002")
        self.memory.remember({"timer": {"id": "t000009"}}, "sat-000009")  # left the registry

    def make_deps(self):
        self.built += 1
        return Deps()

    def route(self, args, remembered=None):
        return rooms.route(args, "sat-000001", self.make_deps, remembered)

    def test_a_named_room_is_the_other_one(self):
        deps, sid = self.route({"comodo": "no escritório"})
        self.assertEqual(sid, "sat-000002")
        self.assertIs(deps.satelites, SATS)

    def test_the_own_room_by_name(self):
        self.assertIsNone(self.route({"comodo": "na sala"})[1])

    def test_a_room_that_does_not_match(self):
        with self.assertRaises(rooms.RoomError):
            self.route({"comodo": "cozinha"}, self.memory)

    def test_the_name_wins_over_the_remembered_timer(self):
        self.assertIsNone(self.route({"comodo": "sala", "id": "t000001"}, self.memory)[1])
        self.assertEqual(self.route({"comodo": "quarto", "id": "t000001"}, self.memory)[1], "sat-000003")

    def test_a_remembered_timer_keeps_its_room(self):
        for args in ({"id": "t000001"}, {"id": "t000001", "comodo": ""}):
            self.assertEqual(self.route(args, self.memory)[1], "sat-000002", args)

    def test_a_remembered_satellite_that_left_is_the_own_room(self):
        self.assertIsNone(self.route({"id": "t000009"}, self.memory)[1])

    def test_no_room_and_no_remembered_id_reads_nothing(self):
        for args, remembered in (({}, None), ({"comodo": ""}, None), ({"id": "t000001"}, None),
                                 ({"id": "t999999"}, self.memory), ({"numero": 5}, self.memory)):
            self.assertEqual(self.route(args, remembered), (None, None), args)
        self.assertEqual(self.built, 0)


class TestSendCommand(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.deps = Deps()

    async def test_send_command_uses_wifi_when_the_cable_fails(self):
        self.deps.down = {"192.0.2.16"}
        self.assertEqual(await rooms.send_command(self.deps, "sat-000002", {"acao": "x"}), {"ok": True})
        self.assertEqual([c[0] for c in self.deps.commands], ["192.0.2.6"])

    async def test_a_command_that_was_sent_is_never_sent_again(self):
        self.deps.answers = {"192.0.2.16": ConnectionError("the answer was lost")}
        self.assertIsNone(await rooms.send_command(self.deps, "sat-000002", {"acao": "x"}))
        self.assertEqual([c[0] for c in self.deps.commands], ["192.0.2.16"])

    async def test_nobody_answers_the_status_so_nothing_is_sent(self):
        self.deps.down = {"192.0.2.16", "192.0.2.6"}
        self.assertIsNone(await rooms.send_command(self.deps, "sat-000002", {"acao": "x"}))
        self.assertEqual(self.deps.commands, [])

    async def test_the_search_for_the_address_has_its_own_limit(self):
        self.assertEqual(rooms.ADDRESS_TIMEOUT_S, 2.5)

        async def slow(*a):
            await asyncio.sleep(5)
        self.deps.status = slow
        with mock.patch.object(rooms, "ADDRESS_TIMEOUT_S", 0.05):
            self.assertIsNone(await asyncio.wait_for(rooms.send_command(self.deps, "sat-000002", {"acao": "x"}), 1))
        self.assertEqual(self.deps.commands, [])

    async def test_send_command_no_answer_is_none(self):
        self.deps.down = {"192.0.2.16", "192.0.2.6"}
        self.assertIsNone(await rooms.send_command(self.deps, "sat-000002", {"acao": "x"}))

    async def test_send_command_respects_the_limit(self):
        self.deps.comando_timeout_s = 0.05

        async def slow(*a):
            await asyncio.sleep(5)
        self.deps.comandar = slow
        self.assertIsNone(await rooms.send_command(self.deps, "sat-000002", {"acao": "x"}))

    async def test_cancellation_passes_through(self):
        self.deps.answers = {"192.0.2.16": asyncio.CancelledError()}
        with self.assertRaises(asyncio.CancelledError):
            await rooms.send_command(self.deps, "sat-000002", {"acao": "x"})


class TestToTheEnd(unittest.IsolatedAsyncioTestCase):
    async def abandoned(self, work):
        caller = asyncio.create_task(rooms.to_the_end(work))
        await asyncio.sleep(0)
        caller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await caller

    async def test_cancelling_the_caller_does_not_cancel_the_work(self):
        gate, done = asyncio.Event(), []

        async def work():
            await gate.wait()
            done.append(True)

        await self.abandoned(work())
        self.assertEqual(len(rooms._running), 1)
        gate.set()
        await asyncio.gather(*rooms._running)
        self.assertEqual(done, [True])
        self.assertEqual(rooms._running, set())

    async def test_the_result_passes_through(self):
        async def work():
            return 7
        self.assertEqual(await rooms.to_the_end(work()), 7)

    async def test_an_exception_passes_through(self):
        async def work():
            raise KeyError("x")
        with self.assertRaises(KeyError):
            await rooms.to_the_end(work())

    async def test_an_exception_nobody_waits_for_is_logged(self):
        gate = asyncio.Event()

        async def work():
            await gate.wait()
            raise KeyError("lost")

        await self.abandoned(work())
        asyncio.get_running_loop().set_exception_handler(lambda *a: None)  # shield reports it too, on newer Pythons
        with self.assertLogs(level="WARNING") as logs:
            gate.set()
            await asyncio.wait(rooms._running)
            await asyncio.sleep(0)
        self.assertIn("lost", "".join(logs.output))


class TestDoNotDisturb(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.deps = Deps()

    async def test_dnd_writes_only_what_changes(self):
        self.deps.statuses = {"192.0.2.15": {"nao_perturbe": True}}
        r = await rooms.set_do_not_disturb(self.deps, list(SATS), True)
        self.assertEqual(r, {"ok": True, "nao_perturbe": True, "mudou": ["Escritório", "Quarto"], "ja_estava": ["Sala"]})
        self.assertEqual(sorted(self.deps.writes), [("192.0.2.16", {"nao_perturbe": True}),
                                                    ("192.0.2.17", {"nao_perturbe": True})])

    async def test_dnd_one_satellite_off(self):
        self.deps.down = {"192.0.2.17", "192.0.2.7"}
        r = await rooms.set_do_not_disturb(self.deps, list(SATS), True)
        self.assertEqual(r, {"ok": True, "nao_perturbe": True, "mudou": ["Sala", "Escritório"],
                             "sem_resposta": ["Quarto"]})

    async def test_dnd_a_failed_write_is_no_answer(self):
        async def refuse(*a):
            raise ConnectionError("x")
        self.deps.mudar_config = refuse
        r = await rooms.set_do_not_disturb(self.deps, ["sat-000002"], True)
        self.assertEqual(r, {"ok": False, "nao_perturbe": True, "sem_resposta": ["Escritório"]})

    async def test_dnd_nobody_answers(self):
        self.deps.down = {f"192.0.2.{n}" for n in (15, 16, 17, 5, 6, 7)}
        r = await rooms.set_do_not_disturb(self.deps, list(SATS), False)
        self.assertEqual(r, {"ok": False, "nao_perturbe": False, "sem_resposta": ["Sala", "Escritório", "Quarto"]})


class TestSayInRoom(unittest.IsolatedAsyncioTestCase):
    async def test_message_table(self):
        lost = "o recado não tocou"
        table = [
            ("playing", True, "o recado está tocando agora"),
            ("queued", True, "o recado toca assim que terminar o que está em curso lá"),
            ("do_not_disturb", False, "o não perturbe está ligado lá: o recado não tocou"),
            ("retrying", False, "ainda sem confirmação de que o recado tocou; novas tentativas seguem por até 5 minutos"),
            ("expired", False, lost),
            ("error", False, lost),
            (ValueError("x"), False, lost),
        ]
        deps = Deps()
        for answer, ok, text in table:
            fake = mock.AsyncMock(side_effect=answer) if isinstance(answer, Exception) else \
                mock.AsyncMock(return_value={"satelites": {"sat-000002": answer}})
            with self.subTest(answer=answer), mock.patch.object(anuncios, "anunciar", fake):
                r = await rooms.say_in_room(deps, "sat-000002", "o almoço está pronto")
                self.assertEqual(r, {"ok": ok, "comodo": "Escritório", "situacao": text})
                fake.assert_awaited_once_with({"text": "o almoço está pronto", "satellites": ["sat-000002"]}, deps)


if __name__ == "__main__":
    unittest.main()
