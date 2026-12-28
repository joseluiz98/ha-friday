"""voice-settings.json written by Home Assistant (Task 15, spec 2026-10-29): read on every conversation.
cd /srv/friday/app && python3 -m unittest test_voice_settings -v"""
import json, os, tempfile, unittest

import voice_settings as vs


class TestVoiceSettings(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.arq = os.path.join(self.dir.name, "voice-settings.json")

    def tearDown(self):
        self.dir.cleanup()

    def escrever(self, d):
        with open(self.arq, "w") as f:
            f.write(d if isinstance(d, str) else json.dumps(d))

    def test_voice_settings_read_per_conversation(self):
        self.assertEqual(vs.ler(self.arq), {})  # missing file: nothing overrides the env defaults
        self.escrever({"voice": "Kore", "model": "models/gemini-3.9-live"})
        self.assertEqual(vs.ler(self.arq)["voice"], "Kore")
        self.escrever({"voice": "Puck"})  # next conversation sees the new file, no cache
        self.assertEqual(vs.ler(self.arq), {"voice": "Puck"})

    def test_invalid_values_are_dropped(self):
        self.escrever({"voice": "Nope", "model": "x y", "speaking_rate": "warp", "brief_mode": "yes"})
        self.assertEqual(vs.ler(self.arq), {})
        self.escrever("{")
        self.assertEqual(vs.ler(self.arq), {})
        self.escrever("[1]")
        self.assertEqual(vs.ler(self.arq), {})

    def test_facts_only_for_non_default_settings(self):
        self.assertEqual(vs.fatos({}), "")
        self.assertEqual(vs.fatos({"speaking_rate": "normal", "brief_mode": False}), "")
        slow = vs.fatos({"speaking_rate": "slow"})
        self.assertIn("lenta", slow)
        self.assertIn("rápida", vs.fatos({"speaking_rate": "fast"}))
        self.assertIn("breve", vs.fatos({"brief_mode": True}))

    def test_facts_state_facts_not_orders(self):
        texto = vs.fatos({"speaking_rate": "slow", "brief_mode": True}).lower()
        for ordem in ("fale ", "responda", "use ", "sempre", "nunca", "deve", "!"):
            self.assertNotIn(ordem, texto)

    def test_one_voice_for_live_and_tts(self):
        self.escrever({"voice": "Kore", "model": "gemini-3.9-live"})
        cfg = vs.ler(self.arq)
        self.assertEqual(vs.voz(cfg, {"FRIDAY_VOICE": "Aoede"}), "Kore")
        self.assertEqual(vs.modelo(cfg, {}), "models/gemini-3.9-live")
        self.assertEqual(vs.voz({}, {"FRIDAY_VOICE": "Aoede"}), "Aoede")  # fail-open: env
        self.assertEqual(vs.voz({}, {}), "Charon")
        self.assertEqual(vs.modelo({}, {"FRIDAY_GEMINI_MODEL": "models/m"}), "models/m")
        self.assertEqual(vs.modelo({}, {}), "models/gemini-4-live")

    def test_tts_one_source_for_voice_model_rate(self):
        self.assertEqual(vs.TTS_MODELO_PADRAO, "models/gemini-3.8-flash-tts")
        self.assertEqual(vs.tts({}, {}), {"voice": "Charon", "model": vs.TTS_MODELO_PADRAO, "rate": "normal"})
        self.assertEqual(vs.tts({"voice": "Kore", "speaking_rate": "slow"}, {}),
                         {"voice": "Kore", "model": vs.TTS_MODELO_PADRAO, "rate": "slow"})
        self.assertEqual(vs.tts({}, {"FRIDAY_VOICE": "Aoede"})["voice"], "Aoede")
        env = {"FRIDAY_WHISPER_TTS_MODEL": "models/old", "FRIDAY_TTS_MODEL": "models/new"}
        self.assertEqual(vs.tts({}, env)["model"], "models/new")  # FRIDAY_TTS_MODEL wins
        self.assertEqual(vs.tts({}, {"FRIDAY_WHISPER_TTS_MODEL": "models/old"})["model"], "models/old")
        # the Live model setting (settings file) never leaks into the TTS model
        self.assertEqual(vs.tts({"model": "models/gemini-3.9-live"}, {})["model"], vs.TTS_MODELO_PADRAO)

    def test_tts_style_carries_the_pace(self):
        # Gemini 3.8 TTS reads the text word for word: the pace goes in speech_metadata.style, never in the text
        self.assertIsNone(vs.tts_style("normal"))
        self.assertEqual(vs.tts_style("slow"), "speaking slowly")
        self.assertEqual(vs.tts_style("fast"), "speaking rapidly")
        self.assertIsNone(vs.tts_style("warp"))
        self.assertEqual(vs.tts_style("normal", "whispers"), "whispers")
        self.assertEqual(vs.tts_style("fast", "whispers"), "whispers, speaking rapidly")

    def test_only_voice_settings_reads_the_tts_env(self):
        base = os.path.dirname(os.path.abspath(__file__))
        for nome in os.listdir(base):
            if nome.endswith(".py") and not nome.startswith("test_") and nome != "voice_settings.py":
                with open(os.path.join(base, nome), encoding="utf-8") as f:
                    src = f.read()
                self.assertNotIn("FRIDAY_WHISPER_TTS_MODEL", src, nome)
                self.assertNotIn("FRIDAY_TTS_MODEL", src, nome)

    def test_bot_reads_the_file_in_the_conversation_setup(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("vs_cfg.ler(", src)
        self.assertIn('vs_cfg.fatos(', src)
        self.assertIn("vs_cfg.voz(cfg_voz)", src)  # the Live session
        self.assertIn("vs_cfg.tts(cfg_voz)", src)  # the whisper TTS

    # --- Gemini 4 Live as the voice model (plan 2026-12-14 Task 3) ---
    def test_default_is_gemini4(self):
        self.assertEqual(vs.MODELO_PADRAO, "models/gemini-4-live")
        self.assertEqual(vs.modelo({}, {}), "models/gemini-4-live")

    def test_saved_38_migrates_once(self):
        for guardado in ("models/gemini-3.8-live", "gemini-3.8-live"):
            novo, mudou = vs.migrate_voice_model({"voice": "Kore", "model": guardado})
            self.assertTrue(mudou)
            self.assertEqual(novo, {"voice": "Kore", "model": "models/gemini-4-live",
                                    "migrated_to_gemini4": True, "model_before_gemini4": guardado})

    def test_choosing_38_after_migration_is_kept(self):
        marcado = {"model": "models/gemini-3.8-live", "migrated_to_gemini4": True}
        novo, mudou = vs.migrate_voice_model(marcado)
        self.assertFalse(mudou)
        self.assertEqual(novo, marcado)

    def test_other_saved_models_stay_and_only_get_the_marker(self):
        for guardado in ("models/gemini-3.9-live", "models/gemini-3.8-live-extended-thinking"):
            novo, mudou = vs.migrate_voice_model({"model": guardado})
            self.assertTrue(mudou)  # the marker is what makes a later choice of 3.8 stick
            self.assertEqual(novo, {"model": guardado, "migrated_to_gemini4": True})
        novo, mudou = vs.migrate_voice_model({"voice": "Kore"})
        self.assertEqual((novo, mudou), ({"voice": "Kore", "migrated_to_gemini4": True}, True))

    def test_migration_does_not_mutate_its_argument(self):
        antes = {"model": "models/gemini-3.8-live"}
        vs.migrate_voice_model(antes)
        self.assertEqual(antes, {"model": "models/gemini-3.8-live"})

    def test_ler_migrates_the_file_once_and_persists(self):
        self.escrever({"voice": "Kore", "model": "models/gemini-3.8-live", "speaking_rate": "slow"})
        self.assertEqual(vs.ler(self.arq)["model"], "models/gemini-4-live")
        with open(self.arq) as f:
            gravado = json.load(f)
        self.assertEqual(gravado, {"voice": "Kore", "model": "models/gemini-4-live", "speaking_rate": "slow",
                                   "migrated_to_gemini4": True, "model_before_gemini4": "models/gemini-3.8-live"})
        # the owner goes back to 3.8 in the select: the agent writes it, the marker is already there
        gravado["model"] = "models/gemini-3.8-live"
        self.escrever(gravado)
        self.assertEqual(vs.ler(self.arq)["model"], "models/gemini-3.8-live")

    def test_ler_without_file_creates_nothing_and_unreadable_file_is_left_alone(self):
        self.assertEqual(vs.ler(self.arq), {})
        self.assertFalse(os.path.exists(self.arq))
        self.escrever("{")
        self.assertEqual(vs.ler(self.arq), {})
        with open(self.arq) as f:
            self.assertEqual(f.read(), "{")

    def test_ler_still_answers_when_the_file_cannot_be_rewritten(self):
        self.escrever({"model": "models/gemini-3.8-live"})

        def falha(caminho, dados):
            raise OSError("read-only")
        original, vs._gravar = vs._gravar, falha
        try:
            self.assertEqual(vs.ler(self.arq)["model"], "models/gemini-4-live")
        finally:
            vs._gravar = original
        with open(self.arq) as f:  # untouched: the next conversation tries again
            self.assertEqual(json.load(f), {"model": "models/gemini-3.8-live"})

if __name__ == "__main__":
    unittest.main()
