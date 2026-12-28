import asyncio
import tempfile
import unittest

import anuncios
import brain_wait as bw

TTS = {"voice": "V", "model": "m", "rate": "normal"}


class Clock:
    """Time that only `sleep` moves; `events` run when their moment comes."""

    def __init__(self, events=()):
        self.now, self.events = 100.0, sorted(((100.0 + t, i, f) for i, (t, f) in enumerate(events)))

    def __call__(self):
        return self.now

    async def sleep(self, s):
        self.now += s
        while self.events and self.events[0][0] <= self.now:
            self.events.pop(0)[2]()
        await asyncio.sleep(0)


class TestAccompany(unittest.IsolatedAsyncioTestCase):
    async def run_it(self, answer_at, events=(), last_spoke=lambda: None, fail=False):
        task = asyncio.get_running_loop().create_future()
        self.speaking, self.mute, said = False, False, []
        clock = Clock([(answer_at, lambda: task.done() or task.set_result("x")), *events])

        async def audio(text):
            if fail:
                raise RuntimeError("no service")
            return text.encode()

        async def say(text, pcm):
            self.assertEqual(pcm, text.encode())
            said.append((round(clock.now - 100.0), text))
        await bw.accompany(task, audio=audio, say=say, quiet=lambda: not self.speaking, muted=lambda: self.mute,
                           last_spoke=last_spoke, sleep=clock.sleep, clock=clock)
        return said

    def set(self, name, value):
        return lambda: setattr(self, name, value)

    async def test_a_quick_answer_has_no_sentence(self):
        self.assertEqual(await self.run_it(4.5), [])

    async def test_one_sentence_at_five_seconds(self):
        self.assertEqual(await self.run_it(24), [(5, bw.NOTICES[0][1])])

    async def test_a_second_one_at_thirty_and_no_third(self):
        self.assertEqual(await self.run_it(62), [(5, bw.NOTICES[0][1]), (30, bw.NOTICES[1][1])])

    async def test_it_never_speaks_over_anybody(self):
        said = await self.run_it(24, [(4, self.set("speaking", True)), (9, self.set("speaking", False))])
        self.assertEqual([t for t, _ in said], [9])

    async def test_the_answer_comes_while_somebody_speaks(self):
        self.assertEqual(await self.run_it(8, [(4, self.set("speaking", True))]), [])

    async def test_she_said_it_herself_a_moment_ago(self):
        self.assertEqual(await self.run_it(62, last_spoke=lambda: 102.5), [(30, bw.NOTICES[1][1])])

    async def test_what_she_said_before_the_request_does_not_count(self):
        self.assertEqual(len(await self.run_it(24, last_spoke=lambda: 90.0)), 1)

    async def test_a_conversation_that_closes_is_silent(self):
        self.assertEqual(await self.run_it(62, [(10, self.set("mute", True))]), [(5, bw.NOTICES[0][1])])

    async def test_audio_that_takes_too_long_leaves_only_the_second(self):
        task = asyncio.get_running_loop().create_future()
        clock, said = Clock([(60, lambda: task.set_result("x"))]), []

        async def audio(text):
            if text == bw.NOTICES[0][1]:
                await clock.sleep(31)
            return b"x"

        async def say(text, pcm):
            said.append(text)
        await bw.accompany(task, audio=audio, say=say, quiet=lambda: True, muted=lambda: False,
                           last_spoke=lambda: None, sleep=clock.sleep, clock=clock)
        self.assertEqual(said, [bw.NOTICES[1][1]])

    async def test_no_audio_no_sentence_and_no_error(self):
        self.assertEqual(await self.run_it(62, fail=True), [])


def named(name, i=0, twin=None, **extra):
    f = type(name, (), {})()
    f.id, f.broadcast_sibling_id = i, twin
    f.__dict__.update(extra)
    return f


class TestSentence(unittest.TestCase):
    def test_all_its_frames_and_nothing_of_the_answer(self):
        s = bw.Sentence()
        mine = [named("TTSTextFrame", 1, wait_sentence=True), named("BotStartedSpeakingFrame", 2, 3),
                named("BotStartedSpeakingFrame", 3, 2), named("BotStoppedSpeakingFrame", 4, 5),
                named("BotStoppedSpeakingFrame", 5, 4)]
        answer = [named("TTSTextFrame", 6), named("BotStartedSpeakingFrame", 7, 8), named("BotStartedSpeakingFrame", 8, 7),
                  named("BotStoppedSpeakingFrame", 9, 10), named("BotStoppedSpeakingFrame", 10, 9)]
        self.assertEqual([s.owns(f) for f in answer + mine + answer], [False] * 5 + [True] * 5 + [False] * 5)

    def test_a_call_during_it_is_still_seen(self):
        s = bw.Sentence()
        s.owns(named("TTSTextFrame", 1, wait_sentence=True))
        self.assertFalse(s.owns(named("FunctionCallInProgressFrame", 2)))

    def test_a_cut_during_it_ends_with_its_own_stop(self):
        s = bw.Sentence()
        s.owns(named("TTSTextFrame", 1, wait_sentence=True)), s.owns(named("BotStartedSpeakingFrame", 2))
        self.assertFalse(s.owns(named("InterruptionFrame", 3)))
        self.assertTrue(s.owns(named("BotStoppedSpeakingFrame", 4)))

    def test_a_cut_before_its_first_sound_leaves_the_next_stop_alone(self):
        s = bw.Sentence()
        s.owns(named("TTSTextFrame", 1, wait_sentence=True)), s.owns(named("InterruptionFrame", 3))
        self.assertFalse(s.owns(named("BotStoppedSpeakingFrame", 4)))


class TestAudio(unittest.IsolatedAsyncioTestCase):
    async def test_the_service_is_called_once_for_each_voice(self):
        calls = []

        async def make(tts, text):
            calls.append((tts["voice"], text))
            return b"\x01\x00" * 480
        with tempfile.TemporaryDirectory() as folder:
            cache = anuncios.Cache(folder)
            first = await bw.audio_of("oi", TTS, cache, make)
            self.assertEqual(first, await bw.audio_of("oi", TTS, cache, make))
            await bw.audio_of("oi", {**TTS, "voice": "W"}, cache, make)
            self.assertIsNone(cache.ler(anuncios.chave(TTS, "oi")))  # an announcement never plays this file
        self.assertEqual(calls, [("V", "oi"), ("W", "oi")])

    def test_the_sentences_do_not_show_the_mechanism(self):
        for _, text in bw.NOTICES:
            for word in ("satélite", "cérebro", "modelo", "ferramenta", "servidor"):
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
