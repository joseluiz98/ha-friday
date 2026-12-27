"""Which microphone channel of the XVF3800 goes to the voice during a conversation (26/12/2026)."""
import unittest

import conversation_channel as cc

ASR, CONF = b"asr", b"conference"


class TestConversationChannel(unittest.TestCase):
    def setUp(self):
        self.c = cc.ConversationChannel()

    def test_the_request_said_right_after_the_word_comes_from_the_asr_channel(self):
        """26/12, 10:34:49: "Friday, parar a música": channel 0 was silent while the board moved its beams, and the
        voice heard only "Friday"."""
        self.c.opened(100.0)
        self.assertEqual(self.c.pick(ASR, CONF, 100.0), ASR)
        self.assertEqual(self.c.pick(ASR, CONF, 100.0 + cc.BRIDGE_S - 0.01), ASR)

    def test_after_the_bridge_the_conference_channel_as_before(self):
        self.c.opened(100.0)
        self.assertEqual(self.c.pick(ASR, CONF, 100.0 + cc.BRIDGE_S), CONF)

    def test_with_music_the_whole_conversation_uses_the_asr_channel(self):
        self.c.opened(100.0)
        self.c.music(True)
        self.assertEqual(self.c.pick(ASR, CONF, 130.0), ASR)

    def test_music_that_stops_gives_the_conference_channel_back(self):
        self.c.opened(100.0)
        self.c.music(True)
        self.c.music(False)
        self.assertEqual(self.c.pick(ASR, CONF, 130.0), CONF)

    def test_her_own_voice_never_leaves_by_the_asr_channel(self):
        """Only channel 0 removes the residual echo: with an open mic her answer would come back as an interruption."""
        self.c.opened(100.0)
        self.c.music(True)
        self.assertEqual(self.c.pick(ASR, CONF, 100.1, her_voice_at=100.0), CONF)
        self.assertEqual(self.c.pick(ASR, CONF, 100.0 + cc.VOICE_TAIL_S), ASR)

    def test_beams_moved_in_the_middle_of_a_conversation_bridge_again(self):
        self.c.opened(100.0)
        self.c.beams_moved(110.0)
        self.assertEqual(self.c.pick(ASR, CONF, 110.2), ASR)
        self.assertEqual(self.c.pick(ASR, CONF, 110.0 + cc.BRIDGE_S), CONF)

    def test_a_board_with_one_channel_has_no_choice(self):
        self.c.opened(100.0)
        self.assertEqual(self.c.pick(ASR, None, 100.1), ASR)
        self.assertEqual(self.c.pick(ASR, None, 130.0, her_voice_at=130.0), ASR)
        self.assertIsNone(self.c.closed())

    def test_a_new_conversation_forgets_the_music_of_the_last_one(self):
        self.c.opened(100.0)
        self.c.music(True)
        self.c.closed()
        self.c.opened(200.0)
        self.assertEqual(self.c.pick(ASR, CONF, 230.0), CONF)

    def test_a_late_music_answer_after_the_close_does_not_reach_the_next_conversation(self):
        self.c.opened(100.0)
        self.c.closed()
        self.c.music(True)
        self.c.opened(200.0)
        self.assertEqual(self.c.pick(ASR, CONF, 230.0), CONF)

    def test_an_answer_that_crosses_into_the_next_conversation_is_ignored(self):
        self.c.opened(100.0)
        first = self.c.conversation
        self.c.closed()
        self.c.opened(101.0)
        self.c.music(True, self.c.conversation)
        self.c.music(False, first)  # the question of the first one timed out
        self.assertEqual(self.c.pick(ASR, CONF, 130.0), ASR)

    def test_the_regular_check_counts_until_the_answer_comes(self):
        self.c.opened(100.0, music=True)
        self.assertEqual(self.c.pick(ASR, CONF, 101.5), ASR)
        self.c.music(False, self.c.conversation)
        self.assertEqual(self.c.pick(ASR, CONF, 101.6), CONF)

    def test_the_summary_tells_the_music_that_the_request_stopped(self):
        self.c.opened(100.0, music=True)
        self.c.pick(ASR, CONF, 100.0)
        self.c.music(False)
        self.assertTrue(self.c.closed()["music"])

    def test_the_summary_counts_what_was_sent(self):
        self.c.opened(100.0)
        self.c.pick(ASR, CONF, 100.0)
        self.c.pick(ASR, CONF, 100.08)
        self.c.pick(ASR, CONF, 105.0)
        self.assertEqual(self.c.closed(), {"asr_s": 0.16, "conference_s": 0.08, "music": False})
        self.assertIsNone(self.c.closed())


if __name__ == "__main__":
    unittest.main()
