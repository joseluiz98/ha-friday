"""Turn arbiter wired to one conversation (spec 2026-12-14 Parts 1-2, plan Task 6).

`turn_settings` decides, from the connection body, whether the conversation uses the turn protocol (both sides speak
it: the Pi sent `turn_proposals`, and the conversation is one a person opened, not whispered). `TurnSession` turns the
Pi's protocol messages and the voice gate's verdicts into arbiter calls and carries out its actions: on `end` it first
closes the turn towards Gemini (`stopped`, the same path today's `speech_stopped` takes) and then tells the Pi. No
pipecat here: bot.py passes the callbacks, the tests pass fakes.
"""
import asyncio
import time
from dataclasses import dataclass

from loguru import logger

import satelite_modo as sm
from turn_arbiter import TurnArbiter
from turn_model import model_mode

DEFAULT_THRESHOLD = 0.3074  # EOT_THRESHOLDS["pt"] of livekit-local-inference 0.3.2; only used when the model is missing
OPENERS = ("wake", "green", "follow")
# voice gate verdicts sent to the Pi (PortaoDeVoz._avisar_veredito) -> arbiter verdict names (gate record actions)
GATE_VERDICTS = {"dropped": "dropped", "ended": "trimmed", "short": "forwarded_short"}


@dataclass(frozen=True)
class TurnSettings:
    in_scope: bool         # the arbiter decides the ends of the caller's turns
    pi_drives_turns: bool  # Gemini's server VAD off; PiSpeechTurns gives start/stop (protocol, whisper or two-beam)


def turn_settings(body, *, whisper: bool, opened_by_her: bool) -> TurnSettings:
    """`opened_by_her` = delivery, timer or presentation conversation. Out of scope everything stays as today."""
    in_scope = sm.turn_proposals(body) and not whisper and not opened_by_her
    return TurnSettings(in_scope, in_scope or whisper or sm.pi_turns(body))


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _turn_id(data):
    t = data.get("turn_id") if isinstance(data, dict) else None
    return t if isinstance(t, int) and not isinstance(t, bool) and t >= 1 else None


class TurnSession:
    def __init__(self, *, model, model_on: bool, audio, stopped, tell_pi, sessao: str = "", after_end=None,
                 clock=time.monotonic, reset_gate=None, on_empty=None):
        self.model = model
        threshold = DEFAULT_THRESHOLD
        if model is not None:
            try:
                threshold = float(model.threshold)
            except Exception:  # noqa: BLE001 - not loaded: predictions fail, the arbiter fails open
                pass
        self.arbiter = TurnArbiter(model_on=model_on, threshold=threshold)
        self._audio, self._stopped, self._tell_pi = audio, stopped, tell_pi
        self._after_end = after_end
        self._reset_gate = reset_gate  # async; the voice gate drops the old turn's held audio and pending scores
        self._on_empty = on_empty  # called with the turn id when it ends with nothing said after the word
        self._opened = {}  # turn id -> "wake", "green" or "follow"
        self._sessao, self._clock = sessao, clock
        self._turn = None
        self._lock = asyncio.Lock()
        self._tasks = set()
        self._last = None      # (monotonic at receipt, silence_s) of the current pause's latest candidate
        self._model_info = None  # (prob, call_ms) of the latest model call for this turn
        self.room = None       # latest room report of the current turn (Parts 5-6)
        self._rooms = {}       # turn id -> its latest room report (kept for the conversation reference, Task 12)

    @property
    def current_turn(self):
        """The Pi's turn id now (None before the first one): the voice gate tags each of its turns with it (Task 13)."""
        return self._turn

    def opened_by_wake(self, turn_id: int) -> bool:
        """True when the word or the green button opened this turn."""
        return self._opened.get(turn_id) in ("wake", "green")

    @staticmethod
    def handshake(settings: TurnSettings):
        return sm.MSG_TURN_PROTOCOL if settings.in_scope else None

    @staticmethod
    def read_mode(path=None) -> bool:
        return model_mode(path) if path else model_mode()

    async def drain(self):
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- Pi messages ---------------------------------------------------------
    async def on_message(self, kind: str, data) -> None:
        tid = _turn_id(data)
        if tid is None:
            return
        if kind == "speech_started":
            if self._turn is None or tid > self._turn:
                opened = data.get("opened_by")
                if opened not in OPENERS:
                    opened = "wake" if tid == 1 else "follow"
                old_open = self._turn is not None and not self.arbiter.ended(self._turn)
                if old_open and self._reset_gate is not None:
                    await self._reset_gate()
                self._turn, self._last, self._model_info, self.room = tid, None, None, None
                self._opened[tid] = opened
                self.arbiter.open_turn(tid, opened)
                self._audio.start_turn()
        elif kind == "speech_resumed":
            self.arbiter.on_speech_resumed(tid)
            if tid == self._turn:
                self._last = None
        elif kind == "end_candidate":
            silence, since = _num(data.get("silence_s")), _num(data.get("since_open_s"))
            pause = data.get("pause_seq")
            if silence is None or since is None or not isinstance(pause, int) or isinstance(pause, bool):
                return
            if tid == self._turn:
                self._last = (self._clock(), silence)
                if isinstance(data.get("room"), dict):
                    self.room = self._rooms[tid] = data["room"]
            await self._run(self.arbiter.on_candidate(tid, pause, silence, since, data.get("spoke_after_wake") is True,
                                                      data.get("forced") is True))
        elif kind == "speech_stopped":
            if tid == self._turn and isinstance(data.get("room"), dict):
                self.room = self._rooms[tid] = data["room"]
            if self._on_empty is not None and self.arbiter.nothing_said(tid):
                self._on_empty(tid)  # the Pi's own limit came just before the end of the grace
            await self._run(self.arbiter.on_hard_end(tid, "pi_fallback"))

    def final_room(self, turn_id: int):
        """The last room report of turn `turn_id`, only once that turn is over (the arbiter ended it, or a newer turn
        exists), else None. The conversation reference asks for turn 1 (spec 2026-12-14 C4: a TV that starts during the
        turn must show). None also when the Pi sent no report: that is "not proved quiet", never "quiet"."""
        return self._rooms.get(turn_id) if self.arbiter.ended(turn_id) else None

    async def on_gate(self, verdict: str, turn_ended: bool) -> None:
        """Voice gate verdict. `turn_ended` = the Pi had already stopped that gate turn: not the current one."""
        mapped = GATE_VERDICTS.get(verdict)
        if mapped is None or turn_ended or self._turn is None:
            return
        await self._run(self.arbiter.on_gate(self._turn, mapped, True))

    # ---- actions -------------------------------------------------------------
    async def _run(self, actions) -> None:
        for a in actions:
            if a.kind == "ask_model":
                t = asyncio.get_running_loop().create_task(self._ask(a.turn_id, a.pause_seq))
                self._tasks.add(t)
                t.add_done_callback(self._tasks.discard)
            elif a.kind == "end":
                await self._end(a.turn_id, a.source)

    async def _ask(self, turn_id: int, pause_seq: int) -> None:
        prob = None
        try:
            if self.model is None:
                raise RuntimeError("turn model not loaded")
            prob, ms = await self.model.predict(self._audio.snapshot())
            if turn_id == self._turn:
                self._model_info = (prob, ms)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - a failure is a failure: the arbiter fails open
            logger.warning(f"turn [{self._sessao}] id={turn_id} model call failed: {e}")
            prob = None
        await self._run(self.arbiter.on_model_result(turn_id, pause_seq, prob))

    async def _end(self, turn_id: int, source: str) -> None:
        async with self._lock:
            if source == "grace_empty" and self._on_empty is not None:
                self._on_empty(turn_id)  # before the stop: the gate must know it when the turn closes
            await self._stopped()
            if source != "pi_fallback":  # the Pi closed that turn itself
                await self._tell_pi(sm.msg_turn_decision(turn_id, source))
        prob, ms = self._model_info if self._model_info and turn_id == self._turn else (None, None)
        silence, delay = "-", "-"
        if self._last is not None and turn_id == self._turn:
            got, s = self._last
            silence, delay = f"{s:.2f}", f"{(s + self._clock() - got) * 1000:.0f}"
        logger.info(f"turn [{self._sessao}] id={turn_id} source={source} "
                    f"prob={'-' if prob is None else f'{prob:.3f}'} call_ms={'-' if ms is None else f'{ms:.0f}'} "
                    f"silence_s={silence} delay_ms={delay}")
        if self._after_end is not None:
            try:
                self._after_end(turn_id, source)
            except Exception:  # noqa: BLE001
                logger.exception("turn: after_end failed")
