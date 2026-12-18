"""Gemini Live across model generations (spec 2026-12-14 Part 7).

Pipecat 1.12 to 1.18 (the newest on PyPI on 14/12/2026) decide the 3.x path with `version[0] == 3`, so `gemini-4-live`
falls into the Gemini 2.5 path: the seed gets a padding user turn, a reconnect forces an inference, the 2.5
turn-complete workaround is armed, and content sent with `turn_complete=True` never gets the realtime nudge 3.x needs.
Every other version gate in the service already compares tuples (`>= (3, 8)`) and treats 4 like 3.8.

The override below is that one gate. Audit: docs/notes/pipecat-gemini-version-branches.md. When a Pipecat release
compares `>= 3`, `test_stock_service_treats_4_as_2_5` fails and this subclass can go.
"""
import re

_VERSION = re.compile(r"gemini(?:-[a-z]+)*-(\d+)(?:\.(\d+))?")  # same pattern as Pipecat's `_gemini_version`


def is_gemini_3_or_later(model: str) -> bool:
    m = _VERSION.search(model or "")
    return bool(m) and int(m.group(1)) >= 3


try:
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
except ImportError:  # outside the friday image: only the pure function is usable
    GeminiLiveLLMService = None

if GeminiLiveLLMService is not None:

    class FridayGeminiLiveLLMService(GeminiLiveLLMService):
        @property
        def _is_gemini_3(self) -> bool:
            return is_gemini_3_or_later(self._settings.model or "")
