"""Testes estáticos da ligação das habilidades ensinadas no bot.py (o bot não sobe nos testes).
cd /srv/friday/app && python3 -m unittest test_voice_skills_wiring -v"""
import os, py_compile, re, tempfile, unittest

AQUI = os.path.dirname(os.path.abspath(__file__))


def bot_py():
    with open(os.path.join(AQUI, "bot.py"), encoding="utf-8") as f:
        return f.read()


class TestFiacao(unittest.TestCase):
    def test_rotas_existem(self):
        t = bot_py()
        for r in ('@app.get("/voice_skills")', '@app.get("/voice_skills/tools")', '@app.post("/voice_skills")',
                  '@app.delete("/voice_skills/{key}")'):
            self.assertIn(r, t)

    def test_ferramentas_de_habilidade_condicionais(self):
        t = bot_py()
        self.assertIn("skill_tools=bool(habilidades)", t)
        self.assertIn("search_tool=cortou", t)

    def test_frase_de_grupo_sai_sempre(self):
        self.assertIn("ic.sem_frase_de_grupo(", bot_py())

    def test_diretrizes_pela_vista(self):
        t = bot_py()
        self.assertIn("vd.load()", t)
        self.assertNotIn("pv.ler()", t)

    def test_demonstracao_vai_ao_cerebro(self):
        self.assertIn("vs.demonstration_block(chamadas)", bot_py())

    def test_rotas_exigem_token(self):
        t = bot_py()
        trecho = t[t.index('@app.get("/voice_skills")'):t.index('@app.post("/reminder")')]
        self.assertEqual(trecho.count("_autorizado(request)"), 4)

    def piece(self, start, end):
        t = bot_py()
        i = t.index(start)
        return t[i:t.index(end, i)]

    def test_run_skill_takes_the_asked_volume(self):
        t = self.piece("RUN_SKILL_FUNCTION = FunctionSchema", "SEARCH_SKILLS_FUNCTION =")
        self.assertIn('"volume_numero": {"type": "integer"', t)
        self.assertIn('"Volume pedido pela pessoa para esta execução, na escala de 1 a 10; ausente quando ela não pediu."',
                      re.sub(r'"\s*\n\s*"', "", t))
        self.assertIn('"volume_percentual": {"type": "integer", "description": "O mesmo, de 0 a 100."}', t)
        self.assertIn('required=["id"]', t)

    def test_run_skill_runs_volume_steps(self):
        t = self.piece("async def run_skill(params", "async def search_skills")
        for part in ("vs.requested_volume(params.arguments)", "volume_already_set=volume_set[0]",
                     "can_set_volume=eh_satelite", "sm.args_volume(", 'acao="volume"', "vs.execute_plan(",
                     "deferred_volume.add(", "takeover_session.superseded", 'skill.get("description"'):
            self.assertIn(part, t)
        self.assertNotIn("portao_fala", t)  # a resposta silenciosa da ferramenta de volume seguraria a fala dela

    def test_volume_asked_through_run_skill_is_remembered(self):
        t = self.piece("if asked is not None:", "plano = vs.run_plan(")
        self.assertIn("volume_set[0] = True", t)
        self.assertIn("deferred_volume.clear()", t)

    def test_failed_volume_step_gives_a_neutral_fact(self):
        t = self.piece("async def set_volume(args):", "def defer_volume(args):")
        self.assertEqual(t.count("return False, vs.UNCONFIRMED_VOLUME_DETAIL"), 2)
        self.assertNotIn("str(e)", t)
        self.assertNotIn('return False, r["erro"]', t)
        import voice_skills as vs
        self.assertEqual(vs.UNCONFIRMED_VOLUME_DETAIL, "o volume não foi confirmado")

    def test_person_volume_call_wins_from_its_start(self):
        t = self.piece("async def volume_do_satelite(params", "try:")
        self.assertIn("volume_set[0] = True", t)
        self.assertIn("deferred_volume.clear()", t)
        self.assertNotIn("await", t)

    def test_reply_complete_beside_resposta_completa(self):
        t = self.piece("if speech_cut.turn_complete(message):", "llm._handle_server_message = _mensagem_vigiada")
        self.assertIn("apply_deferred_volume_later(deferred_volume.reply_complete())", t)
        self.assertLess(t.index("deferred_volume.reply_complete()"), t.index("try:"))

    def test_voice_observer_registered_on_satellites(self):
        t = bot_py()
        self.assertIn("[DeferredVolumeObserver(deferred_volume, apply_deferred_volume_later)] if eh_satelite", t)
        o = self.piece("class DeferredVolumeObserver", "\nclass ")
        for part in ("data.first_push", "BotStartedSpeakingFrame", "voice_started()", "voice_stopped()",
                     "InterruptionFrame", "self._apply(self._deferred.cut())"):
            self.assertIn(part, o)

    def test_closing_volume_gives_way_to_a_hand_change(self):
        run = self.piece("async def run_skill(params", "async def search_skills")
        self.assertIn("started = time.monotonic()", run)
        self.assertLess(run.index("started = time.monotonic()"), run.index("vs.execute_plan("))
        self.assertIn("deferred_volume.add(dict(sm.args_volume(args), since=started))", run)
        apply = self.piece("async def apply_deferred_volume(", "def apply_deferred_volume_later")
        self.assertIn("vs.closing_command(args, time.monotonic())", apply)

    def test_deferred_volume_guarded_and_dropped_at_the_end(self):
        t = self.piece("async def apply_deferred_volume(", "def apply_deferred_volume_later")
        for part in ("takeover_session.superseded", "estado.aberta", "volume_set[0]", "except Exception"):
            self.assertIn(part, t)
        for start, end in (("def on_superseded():", "@transport.event_handler"),
                           ("async def on_client_disconnected(", "claim = sm.claim_id"),
                           ("await runner.run()", "def _registrar_ram")):
            self.assertIn("deferred_volume.clear()", self.piece(start, end), start)

    def test_bot_compila(self):
        with tempfile.TemporaryDirectory() as d:
            py_compile.compile(os.path.join(AQUI, "bot.py"), cfile=os.path.join(d, "bot.pyc"), doraise=True)


if __name__ == "__main__":
    unittest.main()
