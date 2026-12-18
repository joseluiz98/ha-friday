"""Gemini Live version branches on 3.8 and 4 (spec 2026-12-14 Part 7, audit in docs/notes/pipecat-gemini-version-branches.md).

Run in the friday image: /opt/pc/bin/python -m unittest test_gemini_version_paths -v
Each branch of Pipecat's Gemini Live service that depends on the model version is driven with a fake session that
records what would go over the socket. Gemini 4 must take the same path as 3.8, never the 2.5 one.
"""
import asyncio
import importlib.util
import unittest

import gemini_compat as gc

IN_CONTAINER = importlib.util.find_spec("pipecat") is not None  # pipecat only exists in the friday image

MODELS_3X = ("gemini-3.8-live", "models/gemini-3.8-live", "gemini-4-live", "models/gemini-4-live")


class TestIsGemini3OrLater(unittest.TestCase):
    def test_3x_and_later(self):
        for m in MODELS_3X + ("gemini-3.0-flash-live", "gemini-5-live", "gemini-4.1-live-thinking"):
            self.assertTrue(gc.is_gemini_3_or_later(m), m)

    def test_older_or_unknown(self):
        for m in ("gemini-2.5-flash-native-audio-preview-12-2025", "gemini-2.0-flash-live-001", "", "live-model"):
            self.assertFalse(gc.is_gemini_3_or_later(m), m)


class FakeSession:
    def __init__(self):
        self.calls = []

    async def send_client_content(self, **kw):
        self.calls.append(("client_content", kw))

    async def send_realtime_input(self, **kw):
        self.calls.append(("realtime_input", kw))


@unittest.skipUnless(IN_CONTAINER, "needs pipecat (friday image)")
class TestVersionBranches(unittest.TestCase):
    def _llm(self, model, cls=None):
        from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService, GeminiVADParams

        cls = cls or gc.FridayGeminiLiveLLMService
        return cls(api_key="fake", settings=GeminiLiveLLMService.Settings(
            model=model, vad=GeminiVADParams(disabled=True)))

    def _seeded(self, model, for_reconnect=False):
        from pipecat.processors.aggregators.llm_context import LLMContext

        llm = self._llm(model)
        llm._session = FakeSession()
        llm._context = LLMContext(messages=[{"role": "user", "content": "oi"},
                                            {"role": "assistant", "content": "Olá"}])
        llm._inference_on_context_initialization = True
        asyncio.run(llm._create_initial_response(for_reconnect=for_reconnect))
        return llm

    def test_stock_service_treats_4_as_2_5(self):
        """Documents why the override exists: if this fails, Pipecat fixed `== 3` and the override can go."""
        from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

        self.assertTrue(self._llm("gemini-3.8-live", GeminiLiveLLMService)._is_gemini_3)
        self.assertFalse(self._llm("gemini-4-live", GeminiLiveLLMService)._is_gemini_3)

    def test_is_gemini_3_gate(self):
        for m in MODELS_3X:
            self.assertTrue(self._llm(m)._is_gemini_3, m)
        self.assertFalse(self._llm("gemini-2.5-flash-native-audio-preview-12-2025")._is_gemini_3)

    def test_seed_not_padded_and_inference_by_realtime_text(self):
        for m in MODELS_3X:
            llm = self._seeded(m)
            kind, kw = llm._session.calls[0]
            self.assertEqual(kind, "client_content", m)
            self.assertTrue(kw["turn_complete"], m)
            self.assertEqual(len(kw["turns"]), 2, f"{m}: seed padded with a ' ' user turn (2.5 path)")
            self.assertEqual(llm._session.calls[1], ("realtime_input", {"text": " "}), m)
            self.assertFalse(llm._needs_initial_turn_complete_message, m)
            self.assertTrue(llm._ready_for_realtime_input, m)

    def test_reconnect_does_not_force_inference(self):
        for m in MODELS_3X:
            llm = self._seeded(m, for_reconnect=True)
            self.assertEqual(len(llm._session.calls), 1, m)
            _, kw = llm._session.calls[0]
            self.assertFalse(kw["turn_complete"], m)
            self.assertFalse(llm._needs_initial_turn_complete_message, f"{m}: 2.5 workaround armed")

    def test_single_response_sends_realtime_text(self):
        for m in MODELS_3X:
            llm = self._llm(m)
            llm._session = FakeSession()
            asyncio.run(llm._create_single_response([{"role": "user", "content": "oi"}]))
            self.assertEqual(llm._session.calls[-1], ("realtime_input", {"text": " "}), m)

    def test_tool_gates_follow_3_8(self):
        for m in MODELS_3X:
            llm = self._llm(m)
            self.assertTrue(llm._supports_non_blocking_tools, m)
            self.assertTrue(llm._tools_default_to_non_blocking, m)
            self.assertFalse(llm._expects_interaction_status, m)
            self.assertTrue(llm._supports_blocking_tools, m)

    def test_setup_uses_3x_fields(self):
        """Setup message: activity handling with VAD disabled, compression, resumption, no affective/proactivity."""
        for m in MODELS_3X:
            llm = self._llm(m)
            captured = []

            def fake_create_task(coro, *a, **k):
                captured.append(coro.cr_frame.f_locals["config"])
                coro.close()

            llm.create_task = fake_create_task
            asyncio.run(llm._connect())
            self.assertEqual(len(captured), 1, m)
            cfg = captured[0]
            self.assertTrue(cfg.realtime_input_config.automatic_activity_detection.disabled, m)
            self.assertIsNotNone(cfg.session_resumption, m)
            self.assertFalse(cfg.enable_affective_dialog, m)
            self.assertIsNone(cfg.proactivity, f"{m}: 3.8 rejects proactive_audio=False")


if __name__ == "__main__":
    unittest.main()
