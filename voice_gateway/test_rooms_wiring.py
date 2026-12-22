"""The room commands in the voice tools: static checks on bot.py (it cannot be imported in tests) and the pure glue.
cd voice_gateway && python3 -m unittest -q test_rooms_wiring"""
import __future__, ast, asyncio, os, types, unittest

import rooms
import satelite_modo as sm

HERE = os.path.dirname(os.path.abspath(__file__))
SATS = {
    "sat-000001": {"comodo": "Sala"},
    "sat-000002": {"comodo": "Escritório"},
}


def source():
    with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
        return f.read()


def schemas():
    """tool name -> (property names, required) of every FunctionSchema assigned in bot.py."""
    found = {}
    for node in ast.walk(ast.parse(source())):
        if not isinstance(node, ast.Call) or getattr(node.func, "id", None) != "FunctionSchema":
            continue
        kw = {k.arg: k.value for k in node.keywords}
        if isinstance(kw.get("name"), ast.Constant) and isinstance(kw.get("properties"), ast.Dict):
            found[kw["name"].value] = ([k.value for k in kw["properties"].keys], ast.literal_eval(kw["required"]))
    return found


def piece(start, end):
    text = source()
    i = text.index(start)
    return text[i:text.index(end, i)]


class TestSchemas(unittest.TestCase):
    def test_the_room_is_optional_in_the_tools_that_exist(self):
        for name in ("volume_do_satelite", "criar_timer", "consultar_timers", "cancelar_timer", "nao_perturbe"):
            with self.subTest(name=name):
                properties, required = schemas()[name]
                self.assertIn("comodo", properties)
                self.assertNotIn("comodo", required)

    def test_whole_house_is_only_for_do_not_disturb(self):
        properties, required = schemas()["nao_perturbe"]
        self.assertIn("casa_toda", properties)
        self.assertEqual(required, ["ligado"])
        self.assertEqual([n for n, (p, _) in schemas().items() if "casa_toda" in p], ["nao_perturbe"])
        self.assertEqual(schemas()["volume_do_satelite"][0], ["numero", "percentual", "ajuste", "comodo"])

    def test_say_in_room(self):
        self.assertEqual(schemas()["say_in_room"], (["room", "message"], ["room", "message"]))
        satellite_only = piece("standard = [brain] + (", "if apresentacao:")
        self.assertIn("SAY_IN_ROOM_FUNCTION", satellite_only.split("if eh_satelite else")[0])
        self.assertIn('llm.register_function("say_in_room", takeover_session.tool(say_in_room),', source())
        registration = piece('llm.register_function("say_in_room"', 'llm.register_function("aprendizagem')
        self.assertIn("cancel_on_interruption=False", registration)
        self.assertIn("timeout_secs=30", registration)


class TestHandlers(unittest.TestCase):
    def test_the_room_never_reaches_the_satellite_command(self):
        text = source()
        self.assertEqual(text.count("sm.args_volume(rooms.without_room(params.arguments))"), 2)
        self.assertEqual(text.count("sm.args_do_timer(params.function_name, rooms.without_room(params.arguments))"), 2)

    def test_another_room_leaves_the_conversation_state_alone(self):
        for start, end in (("async def volume_in_room", "async def timer_do_satelite"),
                           ("async def dnd_in_rooms", "async def nao_perturbe_tool")):
            body = piece(start, end)
            for name in ("volume_set", "deferred_volume", "nao_perturbe[0]", "comandar_pi"):
                self.assertNotIn(name, body, start)

    def test_work_for_another_room_goes_to_the_end(self):
        for start, end in (("async def volume_in_room", "def record_timer_voice"),
                           ("async def timer_in_room", "async def timer_do_satelite"),
                           ("async def dnd_in_rooms", "async def nao_perturbe_tool"),
                           ("async def nao_perturbe_tool", "async def say_in_room"),
                           ("async def say_in_room", "trava_aprendizagem =")):
            self.assertIn("await rooms.to_the_end(work())", piece(start, end), start)

    def test_a_cancelled_wait_keeps_what_follows_the_command(self):
        work = piece("async def timer_in_room", "async def timer_do_satelite")
        work = work[work.index("async def work():"):work.index("await rooms.to_the_end(work())")]
        for part in ("rooms.send_command(", "timer_rooms.remember(", "record_timer_voice("):
            self.assertIn(part, work)
        house = piece("async def nao_perturbe_tool", "async def say_in_room")
        self.assertIn("await set_own_dnd(ligado)",
                      house[house.index("async def work():"):house.index("await rooms.to_the_end(work())")])

    def test_registered_through_the_room(self):
        text = source()
        for part in ('takeover_session.tool(by_room(volume_do_satelite, volume_in_room, "aplicado"))',
                     "takeover_session.tool(by_room(timer_do_satelite, timer_in_room, remembered=timer_rooms))",
                     "takeover_session.tool(nao_perturbe_tool)", "other_rooms=other_rooms)"):
            self.assertIn(part, text)


def handler(name, **env):
    """One nested handler of bot.py, compiled alone with fakes for what it closes over."""
    node = next(n for n in ast.walk(ast.parse(source())) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "bot.py", "exec",
                 flags=__future__.annotations.compiler_flag), env)  # its annotations name pipecat types
    env[name].__annotations__  # 3.11/3.13 evaluate them at def; reading them does the same on 3.14
    return env[name]


def call(function, arguments, *more, tool="x"):
    results = []

    async def result_callback(r):
        results.append(r)

    params = types.SimpleNamespace(arguments=arguments, function_name=tool, result_callback=result_callback)
    asyncio.run(function(params, *more))
    return results


class TestHandlerBehaviour(unittest.TestCase):
    def setUp(self):
        self.done = []
        self.deps = types.SimpleNamespace(satelites=SATS)

    def dnd(self, arguments):
        async def alternar(params):
            self.done.append("here")

        async def in_rooms(params, deps, sids, ligado):
            self.done.append((sids, ligado))

        async def set_own(ligado):
            self.done.append(("own", ligado))
            return {"mudou": True}

        async def set_others(deps, sids, ligado):
            self.done.append(("others", sids, ligado))
            return {"ok": True, "nao_perturbe": ligado}

        fake = types.SimpleNamespace(**{n: getattr(rooms, n) for n in dir(rooms) if not n.startswith("__")})
        fake.set_do_not_disturb = set_others
        log = types.SimpleNamespace(info=lambda *a: None)
        function = handler("nao_perturbe_tool", rooms=fake,
                           rooms_deps=lambda: self.deps, satelite_id="sat-000001",
                           comodo="Sala", set_own_dnd=set_own, alternar_nao_perturbe=alternar, dnd_in_rooms=in_rooms,
                           logger=log, sessao="s")
        return call(function, arguments)

    def test_whole_house_with_a_wrong_room_changes_nothing(self):
        for room in ("cozinha", "varanda"):
            self.done.clear()
            results = self.dnd({"ligado": True, "casa_toda": True, "comodo": room})
            self.assertEqual(results, [{"ok": False, "erro": "nenhum cômodo com esse nome",
                                        "comodos": ["Escritório", "Sala"]}], room)
            self.assertEqual(self.done, [])

    def test_whole_house_wins_over_a_valid_room(self):
        results = self.dnd({"ligado": True, "casa_toda": True, "comodo": "escritório"})
        self.assertEqual(self.done, [("own", True), ("others", ["sat-000002"], True)])
        self.assertEqual(results, [{"ok": True, "nao_perturbe": True, "mudou": ["Sala"]}])

    def test_do_not_disturb_goes_where_it_is_asked(self):
        self.dnd({"ligado": True})
        self.dnd({"ligado": False, "comodo": "escritório"})
        self.assertEqual(self.done, ["here", (["sat-000002"], False)])

    def test_invalid_arguments_in_another_room_name_the_room(self):
        def refuse(*a):
            raise ValueError("inválido")

        log = types.SimpleNamespace(info=lambda *a: None)
        fake_sm = types.SimpleNamespace(args_volume=refuse, args_do_timer=refuse)
        for name, key in (("volume_in_room", "aplicado"), ("timer_in_room", "ok")):
            function = handler(name, rooms=rooms, sm=fake_sm, logger=log, sessao="s")
            self.assertEqual(call(function, {}, self.deps, "sat-000002"),
                             [{key: False, "erro": "inválido", "comodo": "Escritório"}], name)


    def test_no_answer_from_another_room(self):
        async def nobody(deps, sid, command):
            return None

        fake = types.SimpleNamespace(**{n: getattr(rooms, n) for n in dir(rooms) if not n.startswith("__")})
        fake.send_command = nobody
        log = types.SimpleNamespace(info=lambda *a: None)
        for name, tool, key, arguments in (("volume_in_room", "volume_do_satelite", "aplicado", {"numero": 5}),
                                           ("timer_in_room", "criar_timer", "ok", {"duracao_s": 60})):
            env = {"rooms": fake, "sm": sm, "logger": log, "sessao": "s"}
            if name == "timer_in_room":
                env.update(timer_rooms=rooms.TimerRooms(), record_timer_voice=lambda *a: None)
            self.assertEqual(call(handler(name, **env), arguments, self.deps, "sat-000002", tool=tool),
                             [{key: False, "erro": "sem resposta de lá: não se sabe se valeu",
                               "comodo": "Escritório"}], name)


class TestGlue(unittest.TestCase):
    def test_without_room(self):
        args = {"numero": 5, "comodo": "Sala"}
        self.assertEqual(rooms.without_room(args), {"numero": 5})
        self.assertIn("comodo", args)

    def test_other_room(self):
        for name in (None, "", "na sala"):
            self.assertIsNone(rooms.other_room(name, SATS, "sat-000001"), name)
        self.assertEqual(rooms.other_room("no escritório", SATS, "sat-000001"), "sat-000002")
        with self.assertRaises(rooms.RoomError):
            rooms.other_room("cozinha", SATS, "sat-000001")

    def test_a_required_room_is_never_the_own_one_by_omission(self):
        for name in (None, "", "na"):
            with self.assertRaises(rooms.RoomError):
                rooms.other_room(name, SATS, "sat-000001", required=True)
        self.assertIsNone(rooms.other_room("sala", SATS, "sat-000001", required=True))

    def test_a_room_that_is_not_text_is_no_room(self):
        with self.assertRaises(rooms.RoomError):
            rooms.other_room(7, SATS, "sat-000001")

    def test_room_error(self):
        self.assertEqual(rooms.room_error(rooms.RoomError(["Sala", "Escritório"])),
                         {"ok": False, "erro": "nenhum cômodo com esse nome", "comodos": ["Escritório", "Sala"]})
        self.assertEqual(rooms.room_error(rooms.RoomError(["Sala"], many=True), "aplicado"),
                         {"aplicado": False, "erro": "mais de um cômodo combina", "comodos": ["Sala"]})

    def test_from_room(self):
        unknown = "sem resposta de lá: não se sabe se valeu"
        self.assertEqual(rooms.from_room(sm.resultado_volume, None), {"aplicado": False, "erro": unknown})
        self.assertEqual(rooms.from_room(sm.resultado_timer, None), {"ok": False, "erro": unknown})
        refused = {"ok": False, "erro": "volume de 1 a 10"}
        self.assertEqual(rooms.from_room(sm.resultado_timer, refused), refused)
        self.assertEqual(sm.resultado_volume(None)["erro"], "o satélite não confirmou")  # the own room
        self.assertEqual(sm.resultado_timer(None)["erro"], "o satélite não confirmou")

    def test_in_room(self):
        here = sm.resultado_volume({"ok": True, "volume": 5, "posicao": 5, "percentual": 50})
        self.assertEqual(rooms.in_room(here, SATS, "sat-000002"),
                         {"aplicado": True, "volume": 5, "posicao": 5, "percentual": 50, "comodo": "Escritório"})

    def test_with_own_room(self):
        others = {"ok": False, "nao_perturbe": True, "sem_resposta": ["Escritório"]}
        self.assertEqual(rooms.with_own_room(others, "Sala", True),
                         {"ok": True, "nao_perturbe": True, "mudou": ["Sala"], "sem_resposta": ["Escritório"]})
        self.assertEqual(others["ok"], False)
        self.assertEqual(rooms.with_own_room({"ok": True, "ja_estava": ["Quarto"]}, "Sala", False),
                         {"ok": True, "ja_estava": ["Quarto", "Sala"]})

    def test_timer_rooms_remembers_every_id(self):
        memory = rooms.TimerRooms()
        memory.remember({"ok": True, "timer": {"id": "t000001"}}, "sat-000002")
        memory.remember({"ok": False, "timers": [{"id": "t000002"}]}, "sat-000002")
        memory.remember({"ok": True, "cancelados": [{"id": "t000003"}]}, "sat-000002")
        memory.remember({"ok": False, "erro": "o satélite não confirmou"}, "sat-000002")
        for tid in ("t000001", "t000002", "t000003"):
            self.assertEqual(memory.sid_for(tid, SATS), "sat-000002")
        for tid in ("t999999", None, ["t000001"]):
            self.assertIsNone(memory.sid_for(tid, SATS))
        self.assertIsNone(memory.sid_for("t000001", {}))  # the satellite left the registry
        self.assertTrue(memory.knows("t000001"))
        self.assertFalse(memory.knows(None))


if __name__ == "__main__":
    unittest.main()
