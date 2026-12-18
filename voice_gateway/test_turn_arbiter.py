"""Tests for the pure turn arbiter core (no asyncio, no I/O)."""
import unittest

from turn_arbiter import Action, TurnArbiter

THRESHOLD = 0.3074


def arbiter(model_on=True):
    return TurnArbiter(model_on=model_on, threshold=THRESHOLD)


def cand(a, silence, *, turn=1, seq=1, since_open=3.0, spoke=True, forced=False):
    return a.on_candidate(turn, seq, silence, since_open, spoke, forced)


class TurnArbiterTest(unittest.TestCase):
    def test_first_candidate_asks_model_once(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5), [Action("ask_model", 1, pause_seq=1)])
        self.assertEqual(cand(a, 0.75), [])

    def test_model_above_threshold_ends(self):
        a = arbiter()
        a.open_turn(1, "wake")
        cand(a, 0.5)
        self.assertEqual(a.on_model_result(1, 1, 0.31), [Action("end", 1, "model", 1)])
        self.assertTrue(a.ended(1))

    def test_model_below_threshold_waits_until_guardrail(self):
        a = arbiter()
        a.open_turn(1, "wake")
        cand(a, 0.5)
        self.assertEqual(a.on_model_result(1, 1, 0.2), [])
        self.assertEqual(cand(a, 1.0), [])
        self.assertEqual(cand(a, 1.2), [Action("end", 1, "guardrail", 1)])  # owner, 14/12

    def test_candidate_from_older_pause_is_ignored(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5), [Action("ask_model", 1, pause_seq=1)])
        a.on_speech_resumed(1)
        self.assertEqual(cand(a, 1.5, seq=1), [])
        self.assertEqual(a.on_model_result(1, 1, 0.9), [])
        self.assertFalse(a.ended(1))
        self.assertEqual(cand(a, 0.5, seq=2), [Action("ask_model", 1, pause_seq=2)])

    def test_old_turn_id_is_ignored(self):
        a = arbiter()
        a.open_turn(1, "wake")
        cand(a, 0.5)
        a.open_turn(2, "follow")
        self.assertEqual(cand(a, 1.5, turn=1), [])
        self.assertEqual(a.on_model_result(1, 1, 0.9), [])
        self.assertEqual(a.on_gate(1, "dropped", True), [])
        self.assertEqual(a.on_hard_end(1, "hard"), [])
        self.assertFalse(a.ended(2))

    def test_grace_holds_until_speech_after_wake(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5, since_open=0.9, spoke=False), [])

    def test_grace_expires_empty(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5, since_open=2.9, spoke=False), [])  # owner, 15/12: grace 3 s
        self.assertEqual(cand(a, 0.75, since_open=3.0, spoke=False),
                         [Action("end", 1, "grace_empty", 1)])

    def test_short_command_in_wake_segment_leaves_grace(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5, since_open=0.6, spoke=True),
                         [Action("ask_model", 1, pause_seq=1)])

    def test_green_opened_turn_has_grace(self):
        a = arbiter()
        a.open_turn(1, "green")
        self.assertEqual(cand(a, 0.5, since_open=0.9, spoke=False), [])

    def test_follow_turn_has_no_grace(self):
        a = arbiter()
        a.open_turn(1, "follow")
        self.assertEqual(cand(a, 0.5, since_open=0.6, spoke=False),
                         [Action("ask_model", 1, pause_seq=1)])

    def test_green_forced_ends_now(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.25, forced=True), [Action("end", 1, "green", 1)])
        self.assertEqual(cand(a, 0.5), [])

    def test_model_off_ends_at_point_eight(self):
        a = arbiter(model_on=False)
        a.open_turn(1, "wake")
        self.assertEqual(cand(a, 0.5), [])
        self.assertEqual(cand(a, 0.75), [])
        self.assertEqual(cand(a, 1.0), [Action("end", 1, "model_off", 1)])

    def test_model_error_fails_open_at_point_eight(self):
        a = arbiter()
        a.open_turn(1, "wake")
        cand(a, 0.5)
        self.assertEqual(a.on_model_result(1, 1, None), [])
        self.assertEqual(cand(a, 0.75), [])
        self.assertEqual(cand(a, 1.0), [Action("end", 1, "fail_open", 1)])

    def test_gate_ended_turn_ends(self):
        for verdict, source in (("dropped", "gate_drop"), ("trimmed", "gate_trim"),
                                ("forwarded_short", "gate_short")):
            a = arbiter()
            a.open_turn(1, "wake")
            self.assertEqual(a.on_gate(1, verdict, True), [Action("end", 1, source)])

    def test_gate_without_turn_end_or_other_verdict_does_nothing(self):
        a = arbiter()
        a.open_turn(1, "wake")
        self.assertEqual(a.on_gate(1, "dropped", False), [])
        self.assertEqual(a.on_gate(1, "forwarded", True), [])
        self.assertFalse(a.ended(1))

    def test_hard_end_wins_and_only_once(self):
        a = arbiter()
        a.open_turn(1, "wake")
        cand(a, 0.5)
        self.assertEqual(a.on_hard_end(1, "pi_fallback"), [Action("end", 1, "pi_fallback")])
        self.assertEqual(a.on_hard_end(1, "hard"), [])
        self.assertEqual(a.on_model_result(1, 1, 0.9), [])
        self.assertEqual(cand(a, 1.5), [])
        self.assertEqual(a.on_gate(1, "dropped", True), [])


if __name__ == "__main__":
    unittest.main()
