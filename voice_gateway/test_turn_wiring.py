"""cd /srv/friday/app && python3 -m unittest -q test_turn_wiring  (Task 6 of plan 2026-12-14-turn-arbiter)"""
import asyncio
import os
import tempfile
import unittest

import satelite_modo as sm
from turn_audio import TurnAudio
from turn_session import TurnSession, turn_settings

SAT = {"origem": "satelite", "satelite_id": "sat-1"}


class FakeModel:
    def __init__(self, prob=0.9, fail=False):
        self.calls, self.prob, self.fail, self.threshold = [], prob, fail, 0.3074

    async def predict(self, pcm16, rate=16000):
        self.calls.append(len(pcm16))
        if self.fail:
            raise RuntimeError("boom")
        return self.prob, 12.0


class Harness:
    def __init__(self, model=None, model_on=True):
        self.events = []

        async def stopped():
            self.events.append(("stopped",))

        async def tell_pi(msg):
            self.events.append(("pi", msg))

        self.audio = TurnAudio()
        self.s = TurnSession(model=model if model is not None else FakeModel(), model_on=model_on,
                             audio=self.audio, stopped=stopped, tell_pi=tell_pi, sessao="t")

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)
        await self.s.drain()


def cand(turn_id=1, pause_seq=1, silence_s=0.5, since_open_s=1.0, spoke=True, forced=False):
    return {"turn_id": turn_id, "pause_seq": pause_seq, "silence_s": silence_s, "since_open_s": since_open_s,
            "spoke_after_wake": spoke, "forced": forced, "room": {"floor_dbfs": -60.0, "offbeam_db": None, "music": False}}


class TestScope(unittest.TestCase):
    def test_no_handshake_keeps_server_vad(self):
        st = turn_settings(dict(SAT), whisper=False, opened_by_her=False)  # old MK1: no turn_proposals, no pi_turns
        self.assertFalse(st.in_scope)
        self.assertFalse(st.pi_drives_turns)  # VAD params not disabled: today's server VAD path
        self.assertIsNone(TurnSession.handshake(st))

    def test_handshake_sent_and_vad_disabled_in_scope(self):
        st = turn_settings(dict(SAT, turn_proposals=1), whisper=False, opened_by_her=False)  # MK1 included
        self.assertTrue(st.in_scope)
        self.assertTrue(st.pi_drives_turns)
        self.assertEqual(TurnSession.handshake(st), sm.MSG_TURN_PROTOCOL)

    def test_whisper_and_delivery_out_of_scope(self):
        body = dict(SAT, turn_proposals=1)
        whisper = turn_settings(dict(body, whisper=True), whisper=True, opened_by_her=False)
        self.assertFalse(whisper.in_scope)
        self.assertTrue(whisper.pi_drives_turns)  # whisper keeps today's Pi-driven turns
        self.assertIsNone(TurnSession.handshake(whisper))
        delivery = turn_settings(body, whisper=False, opened_by_her=True)
        self.assertFalse(delivery.in_scope)
        self.assertFalse(delivery.pi_drives_turns)
        self.assertIsNone(TurnSession.handshake(delivery))

    def test_pi_turns_without_handshake_is_unchanged(self):
        st = turn_settings(dict(SAT, pi_turns=True), whisper=False, opened_by_her=False)
        self.assertFalse(st.in_scope)
        self.assertTrue(st.pi_drives_turns)


class TestSession(unittest.IsolatedAsyncioTestCase):
    async def test_end_calls_stopped_then_tells_pi(self):
        h = Harness(FakeModel(prob=0.9))
        await h.s.on_message("speech_started", {"turn_id": 1})
        h.audio.add(b"\x01\x00" * 16000)
        await h.s.on_message("end_candidate", cand())
        await h.settle()
        self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(1, "model"))])
        self.assertEqual(h.s.model.calls, [32000])

    async def test_gate_drop_ends_turn_on_pi_side(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_gate("dropped", False)
        await h.settle()
        self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(1, "gate_drop"))])

    async def test_gate_verdict_of_a_closed_turn_is_ignored(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_gate("dropped", True)  # the Pi already stopped that turn: not the current one
        await h.s.on_gate("accepted", False)
        await h.settle()
        self.assertEqual(h.events, [])

    async def test_gate_end_short_and_drop_end_the_current_turn_when_the_pi_has_not_stopped(self):
        for verdict, source in (("dropped", "gate_drop"), ("ended", "gate_trim"), ("short", "gate_short")):
            h = Harness()
            await h.s.on_message("speech_started", {"turn_id": 1})
            await h.s.on_gate(verdict, False)
            await h.settle()
            self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(1, source))], verdict)

    async def test_new_turn_id_resets_the_gate_when_the_old_turn_is_open(self):
        h = Harness()
        resets = []

        async def reset():
            resets.append(h.s._turn)
        h.s._reset_gate = reset
        await h.s.on_message("speech_started", {"turn_id": 1})
        self.assertEqual(resets, [])  # first turn: nothing to reset
        await h.s.on_message("speech_started", {"turn_id": 2})  # autonomous cut on the Pi: turn 1 never ended
        self.assertEqual(resets, [1])
        await h.s.on_message("end_candidate", cand(turn_id=2, silence_s=1.6))
        await h.settle()
        await h.s.on_message("speech_started", {"turn_id": 3})  # turn 2 ended by the arbiter: the gate already closed it
        self.assertEqual(resets, [1])

    async def test_pi_fallback_stopped_is_honoured(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("speech_stopped", {"turn_id": 1, "fallback": True})
        await h.settle()
        self.assertEqual(h.events, [("stopped",)])  # the Pi closed it: no decision back
        await h.s.on_message("end_candidate", cand(silence_s=1.6))
        await h.settle()
        self.assertEqual(h.events, [("stopped",)])

    async def test_model_off_file_skips_model(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "turn-model-mode")
            with open(path, "w") as f:
                f.write("off\n")
            model = FakeModel()
            h = Harness(model, model_on=TurnSession.read_mode(path))
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(silence_s=0.5))
        await h.s.on_message("end_candidate", cand(silence_s=0.75))
        await h.settle()
        self.assertEqual(h.events, [])
        await h.s.on_message("end_candidate", cand(silence_s=1.0))
        await h.settle()
        self.assertEqual(model.calls, [])
        self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(1, "model_off"))])

    async def test_model_error_fails_open(self):
        h = Harness(FakeModel(fail=True))
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(silence_s=0.5))
        await h.settle()
        await h.s.on_message("end_candidate", cand(silence_s=1.0))
        await h.settle()
        self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(1, "fail_open"))])

    async def test_no_model_loaded_fails_open(self):
        h = Harness()
        h.s.model = None
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(silence_s=0.5))
        await h.settle()
        await h.s.on_message("end_candidate", cand(silence_s=1.0))
        await h.settle()
        self.assertEqual(h.events[-1], ("pi", sm.msg_turn_decision(1, "fail_open")))

    async def test_new_turn_id_opens_a_new_turn_and_old_messages_are_ignored(self):
        h = Harness(FakeModel(prob=0.0))
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("speech_started", {"turn_id": 2})
        await h.s.on_message("end_candidate", cand(turn_id=1, silence_s=1.6))
        await h.settle()
        self.assertEqual(h.events, [])
        await h.s.on_message("end_candidate", cand(turn_id=2, silence_s=1.6))
        await h.settle()
        self.assertEqual(h.events, [("stopped",), ("pi", sm.msg_turn_decision(2, "guardrail"))])

    async def test_first_turn_is_in_grace(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(spoke=False, since_open_s=0.9))
        await h.settle()
        self.assertEqual(h.events, [])
        self.assertEqual(h.s.model.calls, [])

    async def test_speech_resumed_then_new_pause_asks_again(self):
        h = Harness(FakeModel(prob=0.0))
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand())
        await h.settle()
        await h.s.on_message("speech_resumed", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(pause_seq=2))
        await h.settle()
        self.assertEqual(len(h.s.model.calls), 2)
        self.assertEqual(h.events, [])

    async def test_malformed_messages_are_ignored(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": "x"})
        await h.s.on_message("end_candidate", None)
        await h.s.on_message("end_candidate", {"turn_id": 1})
        await h.settle()
        self.assertEqual(h.events, [])


class TestEmptyWake(unittest.IsolatedAsyncioTestCase):
    async def test_grace_empty_tells_the_gate_before_the_turn_stops(self):
        h = Harness()
        h.s._on_empty = lambda tid: h.events.append(("empty", tid))
        await h.s.on_message("speech_started", {"turn_id": 1, "opened_by": "wake"})
        await h.s.on_message("end_candidate", cand(since_open_s=3.1, spoke=False))
        await h.settle()
        self.assertEqual(h.events[:2], [("empty", 1), ("stopped",)])

    async def test_the_limit_of_the_pi_inside_the_grace_is_empty_too(self):
        """Silence from the first moment: the Pi stops at 2.9 s, before the 3.0 s of the grace."""
        for spoke, expected in ((False, [("empty", 1), ("stopped",)]), (True, [("stopped",)])):
            with self.subTest(spoke=spoke):
                h = Harness()
                h.s._on_empty = lambda tid: h.events.append(("empty", tid))
                await h.s.on_message("speech_started", {"turn_id": 1, "opened_by": "wake"})
                await h.s.on_message("end_candidate", cand(silence_s=0.72, since_open_s=2.9, spoke=spoke))
                await h.settle()
                await h.s.on_message("speech_stopped", {"turn_id": 1})
                await h.settle()
                self.assertEqual([e for e in h.events if e[0] in ("empty", "stopped")], expected)

    async def test_an_end_with_speech_is_not_empty(self):
        h = Harness()
        h.s._on_empty = lambda tid: h.events.append(("empty", tid))
        await h.s.on_message("speech_started", {"turn_id": 1, "opened_by": "wake"})
        await h.s.on_message("end_candidate", cand(silence_s=1.3, since_open_s=3.1))
        await h.settle()
        self.assertNotIn(("empty", 1), h.events)

    async def test_opened_by_wake_or_button(self):
        h = Harness()
        for tid, who, expected in ((1, "wake", True), (2, "follow", False), (3, "green", True), (4, "wake", True)):
            await h.s.on_message("speech_started", {"turn_id": tid, "opened_by": who})
            self.assertIs(h.s.opened_by_wake(tid), expected, who)
        self.assertFalse(h.s.opened_by_wake(9))


class TestBotWiring(unittest.TestCase):
    def test_the_gate_and_the_session_know_about_each_other(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py"), encoding="utf-8") as f:
            bot = f.read()
        self.assertIn("on_empty=lambda t: portao.turno_vazio(t) if portao else None", bot)
        self.assertIn("aberto_pela_palavra=lambda t: bool(sessao_turnos and sessao_turnos.opened_by_wake(t))", bot)
        self.assertIn("sessao_turnos.final_room(portao.turno_do_primeiro)", bot)


class TestFinalRoom(unittest.IsolatedAsyncioTestCase):
    """Task 12: the room report of a turn reaches the conversation reference only once that turn is over."""

    async def test_final_room_is_none_while_the_turn_is_open(self):
        h = Harness(FakeModel(prob=0.1))  # unfinished: the arbiter keeps the turn open
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("end_candidate", cand(silence_s=0.5))
        await h.settle()
        self.assertEqual(h.s.room["floor_dbfs"], -60.0)
        self.assertIsNone(h.s.final_room(1))

    async def test_final_room_survives_the_next_turn(self):
        h = Harness(FakeModel(prob=0.9))
        await h.s.on_message("speech_started", {"turn_id": 1})
        h.audio.add(b"\x01\x00" * 16000)
        await h.s.on_message("end_candidate", cand())
        await h.settle()
        self.assertEqual(h.s.final_room(1), {"floor_dbfs": -60.0, "offbeam_db": None, "music": False})
        await h.s.on_message("speech_started", {"turn_id": 2})  # `room` is reset for turn 2; turn 1's stays
        self.assertIsNone(h.s.room)
        self.assertEqual(h.s.final_room(1)["floor_dbfs"], -60.0)
        self.assertIsNone(h.s.final_room(2))
        self.assertIsNone(h.s.final_room(7))

    async def test_final_room_of_a_hard_end_uses_the_stop_report(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("speech_stopped", {"turn_id": 1, "fallback": True,
                                                "room": {"floor_dbfs": -42.0, "offbeam_db": 31.0, "music": True}})
        await h.settle()
        self.assertEqual(h.s.final_room(1), {"floor_dbfs": -42.0, "offbeam_db": 31.0, "music": True})

    async def test_no_report_means_no_final_room(self):
        h = Harness()
        await h.s.on_message("speech_started", {"turn_id": 1})
        await h.s.on_message("speech_stopped", {"turn_id": 1, "fallback": True})
        await h.settle()
        self.assertIsNone(h.s.final_room(1))


class TestTurnAudio(unittest.TestCase):
    def test_keeps_half_second_before_the_turn(self):
        a = TurnAudio(rate=16000)
        a.add(b"\x01\x00" * 16000)  # 1 s before the turn
        a.start_turn()
        a.add(b"\x02\x00" * 1600)
        snap = a.snapshot()
        self.assertEqual(len(snap), (8000 + 1600) * 2)
        self.assertEqual(snap[:2], b"\x01\x00")
        self.assertEqual(snap[-2:], b"\x02\x00")

    def test_turn_is_capped(self):
        a = TurnAudio(rate=100, pre_s=0.5, max_s=1.0)
        a.start_turn()
        a.add(b"\x00\x00" * 500)
        self.assertEqual(len(a.snapshot()), 150 * 2)

    def test_odd_bytes_never_break_samples(self):
        a = TurnAudio(rate=100, pre_s=0.5, max_s=1.0)
        a.add(b"\x00" * 3)
        self.assertEqual(len(a.snapshot()) % 2, 0)


if __name__ == "__main__":
    unittest.main()
