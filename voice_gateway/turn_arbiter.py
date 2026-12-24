"""Turn arbiter core: decides when a caller's turn ends (spec 2026-12-14, Part 2).

Pure state machine, no asyncio and no I/O. The gateway feeds it the Pi's end-of-turn
candidates, speech resumptions, model results, gate verdicts and hard ends, and carries
out the returned actions. One `end` per turn at most; messages for any turn other than
the open one, or for a pause other than the current one, are ignored.
"""
from __future__ import annotations

from dataclasses import dataclass

# Gate actions (voice_gate.py, record "action") that end the turn on the Pi side.
GATE_SOURCES = {
    "dropped": "gate_drop",
    "trimmed": "gate_trim",
    "forwarded_short": "gate_short",
}

GRACE_OPENERS = ("wake", "green")


@dataclass(frozen=True)
class Action:
    kind: str  # "ask_model" | "end"
    turn_id: int
    source: str = ""
    pause_seq: int = 0


class TurnArbiter:
    def __init__(self, *, model_on: bool, threshold: float, grace_s: float = 3.0,
                 guardrail_s: float = 1.2, fallback_pause_s: float = 0.8):
        self._model_on = model_on
        self._threshold = threshold
        self._grace_s = grace_s
        self._guardrail_s = guardrail_s
        self._fallback_pause_s = fallback_pause_s
        self._turn_id: int | None = None
        self._ended = False
        self._in_grace = False
        self._pause_seq = 1
        self._asked = False
        self._model_failed = False
        self._quiet = False  # the Pi's latest proposal said that nothing was said after the word

    def nothing_said(self, turn_id: int) -> bool:
        """The turn is still waiting for a request after the word, and the Pi has said so."""
        return self._live(turn_id) and self._in_grace and self._quiet

    def open_turn(self, turn_id: int, opened_by: str) -> None:
        self._turn_id = turn_id
        self._ended = self._quiet = False
        self._in_grace = opened_by in GRACE_OPENERS
        self._pause_seq = 1
        self._asked = False
        self._model_failed = False

    def ended(self, turn_id: int) -> bool:
        if turn_id == self._turn_id:
            return self._ended
        # A turn that was superseded by a newer one is over.
        return self._turn_id is not None and turn_id < self._turn_id

    def _live(self, turn_id: int) -> bool:
        return turn_id == self._turn_id and not self._ended

    def _end(self, source: str, pause_seq: int = 0) -> list[Action]:
        self._ended = True
        return [Action("end", self._turn_id, source, pause_seq)]

    def on_speech_resumed(self, turn_id: int) -> None:
        if not self._live(turn_id):
            return
        self._pause_seq += 1
        self._quiet = False
        self._asked = False
        self._model_failed = False

    def on_candidate(self, turn_id: int, pause_seq: int, silence_s: float, since_open_s: float,
                     spoke_after_wake: bool, forced: bool) -> list[Action]:
        if not self._live(turn_id) or pause_seq != self._pause_seq:
            return []
        if forced:
            return self._end("green", pause_seq)
        if self._in_grace:
            if spoke_after_wake:
                self._in_grace = False
            elif since_open_s >= self._grace_s:
                return self._end("grace_empty", pause_seq)
            else:
                self._quiet = True
                return []
        if not self._model_on:
            return self._end("model_off", pause_seq) if silence_s >= self._fallback_pause_s else []
        if self._model_failed and silence_s >= self._fallback_pause_s:
            return self._end("fail_open", pause_seq)
        if silence_s >= self._guardrail_s:
            return self._end("guardrail", pause_seq)
        if not self._asked:
            self._asked = True
            return [Action("ask_model", turn_id, pause_seq=pause_seq)]
        return []

    def on_model_result(self, turn_id: int, pause_seq: int, prob: float | None) -> list[Action]:
        if not self._live(turn_id) or pause_seq != self._pause_seq:
            return []
        if prob is None:
            self._model_failed = True
            return []
        if prob >= self._threshold:
            return self._end("model", pause_seq)
        return []

    def on_gate(self, turn_id: int, verdict: str, turn_ended: bool) -> list[Action]:
        if not self._live(turn_id) or not turn_ended:
            return []
        source = GATE_SOURCES.get(verdict)
        return self._end(source) if source else []

    def on_hard_end(self, turn_id: int, source: str) -> list[Action]:
        if not self._live(turn_id):
            return []
        return self._end(source)
