"""A late, much louder satellite takes over the conversation (spec 2026-12-08-v0415-morning-fixes, section 2).

The arbiter marks the claim of the first winner as superseded. The session opened by that claim keeps its connection
(refusing or dropping it would play the error sound on the satellite) but nothing it heard reaches the model any more,
no tool runs and nothing is spoken. `Superseded` is pure; the rest needs Pipecat, which only exists in the image.
"""
import functools
import importlib.util
import json
import logging
from collections import OrderedDict

# Result of a tool asked by a superseded session. Read by the model: a fact, no order, no mechanism.
NOT_RUN = {"ok": False, "feito": False,
           "situacao": "Nada foi feito: esta conversa terminou, e quem segue é outra, aberta pelo mesmo chamado."}
# The same as the MCP client answers, which is text: wrapped in "result", where `voice_skills.call_succeeded` looks.
NOT_RUN_TEXT = json.dumps({"result": NOT_RUN}, ensure_ascii=False)


class Superseded:
    """Claims that lost their conversation, and the sessions waiting to hear about it. The mark and the session may
    come in either order; the last `max_items` marks are kept."""

    def __init__(self, max_items=64):
        self._max = max_items
        self._marked: OrderedDict = OrderedDict()
        self._callbacks: dict = {}

    def mark(self, claim_id) -> None:
        if not claim_id or claim_id in self._marked:
            return
        self._marked[claim_id] = True
        while len(self._marked) > self._max:
            self._marked.popitem(last=False)
        self._run(self._callbacks.get(claim_id))

    def register(self, claim_id, callback) -> None:
        """`callback()` runs when the claim is marked; at once if it already is."""
        if not claim_id:
            return
        self._callbacks[claim_id] = callback
        if claim_id in self._marked:
            self._run(callback)

    def unregister(self, claim_id) -> None:
        self._callbacks.pop(claim_id, None)

    @staticmethod
    def _run(callback) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception:  # the arbiter's answer must not depend on the session
            logging.exception("takeover: session callback failed")


if importlib.util.find_spec("pipecat") is not None:
    from loguru import logger
    from pipecat.frames.frames import (
        FunctionCallResultProperties,
        InputAudioRawFrame,
        LLMTextFrame,
        OutputAudioRawFrame,
        TTSTextFrame,
        UserStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class Session:
        """One conversation: whether it was superseded, and whether a tool of it had already run by then."""

        def __init__(self, name: str):
            self.name = name
            self.superseded = False
            self._tool_ran = False
            self.running = 0  # tools of this conversation still at work
            self.leaving = False    # one_conversation.py: the person went to another satellite; no new request here
            self.turn_open = False  # a turn of the person is on its way to the model
            self.refuse = None  # 28/12, cut_request.py: async (tool name) -> the fact that answers instead, or None

        def supersede(self) -> None:
            if self.superseded:
                return
            self.superseded = True
            logger.info(f"takeover [{self.name}]: another satellite has the conversation")
            if self._tool_ran:  # left alone: it is not undone
                logger.info(f"takeover [{self.name}]: tool already ran")

        def leave(self, leaving: bool) -> None:
            self.leaving = leaving

        def tool(self, handler):
            """Function-call handler that does not run once the session is superseded."""
            @functools.wraps(handler)
            async def guarded(params):
                if self.superseded:
                    await params.result_callback(NOT_RUN, properties=FunctionCallResultProperties(run_llm=False))
                    return
                refusal = await self.refuse(params.function_name) if self.refuse else None
                if refusal is not None:  # she reads the fact and asks for what is missing
                    logger.info(f"cut request [{self.name}]: {params.function_name} not run")
                    await params.result_callback(refusal)
                    return
                self._tool_ran = True
                self.running += 1
                try:
                    await handler(params)
                finally:
                    self.running -= 1
            return guarded

        def mcp_call(self, call_tool_text):
            """Same guard for the MCP client's `_call_tool_text(name, arguments) -> str`."""
            async def guarded(function_name, arguments):
                if self.superseded:
                    return NOT_RUN_TEXT
                refusal = await self.refuse(function_name) if self.refuse else None
                if refusal is not None:
                    logger.info(f"cut request [{self.name}]: {function_name} not run")
                    return json.dumps({"result": refusal}, ensure_ascii=False)
                self._tool_ran = True
                self.running += 1
                try:
                    return await call_tool_text(function_name, arguments)
                finally:
                    self.running -= 1
            return guarded

    class _DropSuperseded(FrameProcessor):
        """Once the session is superseded, frames of the `DROPPED` types going down stop here."""

        DROPPED: tuple = ()

        def __init__(self, session: Session):
            super().__init__()
            self._session = session

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if self._session.superseded and direction == FrameDirection.DOWNSTREAM and isinstance(frame, self.DROPPED):
                return
            await self.push_frame(frame, direction)

    class DropSupersededInput(_DropSuperseded):
        """Immediately before the model: also stops audio that was being held upstream (PiSpeechTurns, voice gate).
        Without the start frame, what is already in the model's pre-roll is never sent."""

        DROPPED = (InputAudioRawFrame, UserStartedSpeakingFrame, UserStoppedSpeakingFrame)

        async def process_frame(self, frame, direction):
            """A conversation that is leaving hears its open turn to the end, and nothing after it."""
            s = self._session
            if direction == FrameDirection.DOWNSTREAM and isinstance(frame, self.DROPPED):
                if s.leaving and not s.turn_open:
                    await FrameProcessor.process_frame(self, frame, direction)
                    return
                if isinstance(frame, UserStartedSpeakingFrame):
                    s.turn_open = True
                elif isinstance(frame, UserStoppedSpeakingFrame):
                    s.turn_open = False
            await super().process_frame(frame, direction)

    class DropSupersededOutput(_DropSuperseded):
        """Before the transport output: her audio and text. Messages to the satellite still pass."""

        DROPPED = (OutputAudioRawFrame, TTSTextFrame, LLMTextFrame)
