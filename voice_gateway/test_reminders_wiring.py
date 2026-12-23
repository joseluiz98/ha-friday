"""The reminder tools: what the voice reads and the static wiring in bot.py (it cannot be imported in tests).
cd voice_gateway && python3 -m unittest -q test_reminders_wiring"""
import __future__, ast, asyncio, os, types, unittest

import reminders
import satelite_modo as sm

HERE = os.path.dirname(os.path.abspath(__file__))


def source():
    with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
        return f.read()


def piece(start, end):
    text = source()
    i = text.index(start)
    return text[i:text.index(end, i)]


def specs():
    return {spec["name"]: spec for spec in reminders.tool_specs()}


class TestSpecs(unittest.TestCase):
    def test_the_four_tools(self):
        self.assertEqual([spec["name"] for spec in reminders.tool_specs()], list(reminders.TOOLS))

    def test_required(self):
        self.assertEqual({name: spec["required"] for name, spec in specs().items()},
                         {"create_reminder": ["text"], "list_reminders": [], "change_reminder": ["which"],
                          "cancel_reminder": ["which"]})

    def test_properties_and_types(self):
        times = {"in_minutes": "integer", "date": "string", "time": "string", "weekdays": "array",
                 "month_day": "integer"}
        expected = {"create_reminder": {"text": "string", **times, "room": "string"},
                    "list_reminders": {"about": "string", "more": "boolean"},
                    "change_reminder": {"which": "string", "text": "string", **times, "room": "string"},
                    "cancel_reminder": {"which": "string"}}
        self.assertEqual({name: {key: prop["type"] for key, prop in spec["properties"].items()}
                          for name, spec in specs().items()}, expected)
        for name in ("create_reminder", "change_reminder"):
            properties = specs()[name]["properties"]
            self.assertEqual(properties["weekdays"]["items"], {"type": "string"})
            self.assertEqual(properties["room"]["description"],
                             "Cômodo onde toca, quando o pedido cita outro; sem ele, toca aqui.")
        for key in ("text", *times):
            self.assertEqual(specs()["create_reminder"]["properties"][key],
                             specs()["change_reminder"]["properties"][key], key)

    def test_every_property_has_the_argument_that_run_reads(self):
        time_keys = set(reminders._DAY_KEYS) | {"time"}
        self.assertLessEqual(time_keys, set(specs()["create_reminder"]["properties"]))
        self.assertLessEqual(time_keys, set(specs()["change_reminder"]["properties"]))

    def test_descriptions(self):
        self.assertEqual(specs()["create_reminder"]["description"], (
            "Cria um lembrete, que na hora marcada é falado em casa e chega pelo Telegram com o texto pedido. O "
            "resultado traz o dia e a hora que ficaram valendo. Sem hora no pedido, não há lembrete: a hora é uma "
            "informação da pessoa. Um lembrete que precise pesquisar ou fazer algo na hora marcada é com "
            "perguntar_ao_cerebro."))
        self.assertEqual(specs()["list_reminders"]["description"], (
            "Lista os lembretes marcados, os mais próximos primeiro, até 5 por vez. O resultado traz o total e "
            "quantos ainda faltam."))
        self.assertEqual(specs()["change_reminder"]["description"], (
            "Muda o texto, o dia, a hora, a repetição ou o cômodo de um lembrete que já existe. O que não for "
            "informado fica como está."))
        self.assertEqual(specs()["cancel_reminder"]["description"], (
            "Cancela um lembrete. Se mais de um combinar com o pedido, nenhum é cancelado e o resultado traz os "
            "candidatos."))

    def test_no_word_of_the_mechanism(self):
        for name, spec in specs().items():
            texts = [spec["description"], *[p["description"] for p in spec["properties"].values()]]
            for text in texts:
                text = text.lower().replace("perguntar_ao_cerebro", "") if name == "create_reminder" else text.lower()
                for word in ("satélite", "cérebro", "cerebro", "modelo", "ferramenta", "servidor"):
                    self.assertNotIn(word, text, name)

    def test_not_a_house_command(self):
        for name in reminders.TOOLS:
            self.assertFalse(sm.e_comando_da_casa(name), name)


class TestOtherTexts(unittest.TestCase):
    def test_a_long_timer_is_a_reminder_made_here(self):
        self.assertIn("é lembrete, e lembrete é com create_reminder.", sm.DESCRICAO_CRIAR_TIMER)
        self.assertNotIn("é lembrete, e lembrete é com o cérebro.", sm.DESCRICAO_CRIAR_TIMER)

    def test_the_instruction(self):
        self.assertIn("Guardar uma informação na memória também\né com o cérebro; um lembrete com hora é com "
                      "create_reminder.", source())
        self.assertNotIn("para você lembrar de algo, passe o pedido ao cérebro.", source())


class TestWiring(unittest.TestCase):
    def test_declared_for_a_satellite_and_for_the_page(self):
        self.assertIn("REMINDER_FUNCTIONS = [FunctionSchema(**spec) for spec in reminders.tool_specs()]", source())
        build = piece("async def build_tools(", "mcp, nomes_mcp = None, set()")
        self.assertIn("\n    if TELEGRAM_JOSE:  # a reminder also goes to Telegram\n"
                      "        standard[0] = _brain_function(mv.without_reminders(brain_desc or mv.BRAIN_DESCRIPTION_DEFAULT))\n"
                      "        standard += REMINDER_FUNCTIONS\n", build)

    def test_registered_outside_the_satellite_block(self):
        registration = piece("    if TELEGRAM_JOSE:\n        lembretes = ", "    async def instalar_atualizacao")
        self.assertIn('reminders.Reminders(reminders_client.Scheduler(), TELEGRAM_JOSE, REGISTRO_SATELITES.current,\n'
                      '                                        satelite_id if eh_satelite else None)', registration)
        self.assertIn("for name in reminders.TOOLS:", registration)
        self.assertIn("llm.register_function(name, takeover_session.tool(reminder_tool),", registration)
        self.assertIn('cancel_on_interruption=name == "list_reminders", timeout_secs=30)', registration)
        self.assertNotIn("if eh_satelite:", registration)
        self.assertNotIn('llm.register_function("create_reminder"', source())


class TestHandler(unittest.TestCase):
    def call(self, tool, arguments, answer):
        ran, logged, results = [], [], []

        async def run(name, args):
            ran.append((name, args))
            return answer

        async def result_callback(r):
            results.append(r)

        node = next(n for n in ast.walk(ast.parse(source()))
                    if isinstance(n, ast.AsyncFunctionDef) and n.name == "reminder_tool")
        env = {"lembretes": types.SimpleNamespace(run=run), "sessao": "s",
               "logger": types.SimpleNamespace(info=logged.append)}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "bot.py", "exec",
                     flags=__future__.annotations.compiler_flag), env)
        asyncio.run(env["reminder_tool"](types.SimpleNamespace(
            function_name=tool, arguments=arguments, result_callback=result_callback)))
        self.assertEqual(ran, [(tool, arguments)])
        self.assertEqual(results, [answer])
        return logged

    def test_the_log_has_the_id_and_no_text(self):
        made = {"ok": True, "reminder": {"id": "abcdef01", "text": "segredo"}}
        self.assertEqual(self.call("create_reminder", {"text": "segredo"}, made),
                         ["[s] create_reminder ok=True id=abcdef01"])
        gone = {"ok": True, "cancelled": {"id": "abcdef02", "text": "segredo"}}
        self.assertEqual(self.call("cancel_reminder", {"which": "segredo"}, gone),
                         ["[s] cancel_reminder ok=True id=abcdef02"])
        many = {"ok": False, "reason": "x", "candidates": [{"id": "a", "text": "segredo"}]}
        self.assertEqual(self.call("change_reminder", {"which": "segredo"}, many),
                         ["[s] change_reminder ok=False id=None"])


if __name__ == "__main__":
    unittest.main()
