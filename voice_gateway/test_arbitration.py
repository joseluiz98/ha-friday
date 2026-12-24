import asyncio, os, tempfile, time, unittest

from arbitration import Arbiter, load_offsets


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def claim(cid, voice, score=0.8, **extra):
    return {"claim_id": cid, "wake_word": "friday", "score": score, "voice_dbfs": voice, **extra}


class ArbiterTest(unittest.IsolatedAsyncioTestCase):
    def make(self, sids=("A", "B"), window_s=0.05, **kw):
        self.clock = FakeClock()
        self.logs = []
        arb = Arbiter(clock=self.clock, window_s=window_s, log=self.logs.append, **kw)
        for s in sids:
            arb.presence(s)
        return arb

    async def test_alone_goes_immediately(self):
        arb = self.make(sids=("A",), window_s=0.2)
        t0 = time.monotonic()
        r = await arb.claim("A", claim("a1", -30))
        self.assertLess(time.monotonic() - t0, 0.05)
        self.assertEqual((r["verdict"], r["reason"]), ("go", "alone"))
        self.assertTrue(r["round_id"])

    async def test_presence_counts_only_others(self):
        arb = self.make(sids=("A", "B"))
        self.assertEqual(arb.presence("A"), 1)
        self.assertEqual(arb.presence("C"), 2)

    async def test_two_claims_best_score_wins(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -24)))
        self.assertEqual((b["verdict"], b["reason"]), ("go", "best"))
        self.assertEqual((a["verdict"], a["reason"]), ("lost", "best"))
        self.assertEqual(a["round_id"], b["round_id"])

    async def test_offset_changes_winner(self):
        arb = self.make(offsets={"A": 8})
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -24)))
        self.assertEqual(a["verdict"], "go")
        self.assertEqual(b["verdict"], "lost")

    async def test_tie_under_1db_uses_score(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -24.0, score=0.7)),
                                    arb.claim("B", claim("b1", -24.6, score=0.9)))
        self.assertEqual(b["verdict"], "go")
        self.assertEqual(a["verdict"], "lost")

    async def test_gap_over_1db_ignores_score(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -24.0, score=0.1)),
                                    arb.claim("B", claim("b1", -25.5, score=0.99)))
        self.assertEqual(a["verdict"], "go")

    async def test_only_one_heard_after_window(self):
        arb = self.make()
        r = await arb.claim("A", claim("a1", -30))
        self.assertEqual((r["verdict"], r["reason"]), ("go", "only_one_heard"))

    async def test_window_closes_early_when_all_online_claimed(self):
        arb = self.make(window_s=1.0)
        t0 = time.monotonic()
        await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -24)))
        self.assertLess(time.monotonic() - t0, 0.3)

    async def test_late_claim_lost(self):
        arb = self.make()
        r = await arb.claim("A", claim("a1", -30))
        self.assertEqual(r["reason"], "only_one_heard")
        self.clock.advance(0.5)
        late = await arb.claim("B", claim("b1", -25))
        self.assertEqual((late["verdict"], late["reason"]), ("lost", "late"))
        self.assertEqual(late["round_id"], r["round_id"])

    async def test_late_claim_is_logged_with_its_delay(self):
        arb = self.make()
        r = await arb.claim("A", claim("a1", -30))
        self.clock.advance(0.35)
        await arb.claim("B", claim("b1", -25, score=0.47))
        rec = [l for l in self.logs if l.get("event") == "late_claim"]
        self.assertEqual(len(rec), 1)
        rec = rec[0]
        self.assertEqual((rec["sid"], rec["winner"], rec["round_id"]), ("B", "A", r["round_id"]))
        self.assertEqual(rec["delay_ms"], 350)
        self.assertEqual((rec["score"], rec["voice_dbfs"]), (0.47, -25))
        self.assertIn("ts", rec)

    async def won_by_a(self, **kw):
        """A wins a round alone at -40 dBFS; the clock then sits 0.59 s after the round opened."""
        self.taken = []
        arb = self.make(on_takeover=lambda sid, cid: self.taken.append((sid, cid)), **kw)
        first = await arb.claim("A", claim("a1", -40))
        self.clock.advance(0.59)
        return arb, first

    def events(self, name):
        return [l for l in self.logs if l.get("event") == name]

    async def test_late_claim_much_louder_takes_over(self):
        arb, first = await self.won_by_a()
        late = await arb.claim("B", claim("b1", -34, lag_ms=410))
        self.assertEqual((late["verdict"], late["reason"]), ("go", "takeover"))
        self.assertEqual(late["round_id"], first["round_id"])
        self.assertEqual(late["late_ms"], 590)
        self.assertEqual(self.taken, [("A", "a1")])
        (rec,) = self.events("takeover")
        self.assertEqual((rec["round_id"], rec["sid"], rec["loser"], rec["delay_ms"], rec["gap_db"]),
                         (first["round_id"], "B", "A", 590, 6.0))
        (notice,) = self.events("late_claim")  # the notice itself is logged as any late one
        self.assertEqual((notice["winner"], notice["voice_dbfs"], notice["lag_ms"]), ("A", -34, 410))

    async def test_late_claim_under_margin_still_loses(self):
        arb, _ = await self.won_by_a()
        late = await arb.claim("B", claim("b1", -34.5))
        self.assertEqual((late["verdict"], late["reason"]), ("lost", "late"))
        self.assertNotIn("late_ms", late)
        self.assertEqual((self.taken, self.events("takeover")), ([], []))

    async def test_takeover_margin_counts_the_offsets(self):
        arb, _ = await self.won_by_a(offsets={"A": 5})  # A counts as -35: B at -30 is only 5 dB above it
        self.assertEqual((await arb.claim("B", claim("b1", -30)))["verdict"], "lost")
        self.assertEqual(self.taken, [])

    async def test_only_one_takeover_per_round(self):
        arb, first = await self.won_by_a()
        await arb.claim("B", claim("b1", -34))
        again = await arb.claim("B", claim("b2", -34))
        self.assertEqual(len(self.taken), 1)
        self.assertEqual((again["verdict"], again["reason"]), ("go", "same_activation"))  # the taker repeats: no new round
        self.assertEqual(again["round_id"], first["round_id"])

    async def test_a_third_satellite_cannot_take_a_round_already_taken(self):
        arb, _ = await self.won_by_a(sids=("A", "B", "C"), window_s=0.05)
        await arb.claim("B", claim("b1", -34))
        third = await arb.claim("C", claim("c1", -10))
        self.assertEqual((third["verdict"], third["reason"]), ("lost", "late"))
        self.assertEqual(self.taken, [("A", "a1")])

    async def test_busy_late_claim_never_takes_over(self):
        arb, _ = await self.won_by_a()
        late = await arb.claim("B", claim("b1", -10, busy=True))
        self.assertEqual((late["verdict"], late["reason"]), ("lost", "late"))
        self.assertEqual(self.taken, [])

    async def test_a_busy_winner_is_never_taken_over(self):
        # A won inside its own open conversation: nothing could close it, so two conversations would be left
        self.taken = []
        arb = self.make(on_takeover=lambda sid, cid: self.taken.append((sid, cid)))
        await arb.claim("A", claim("a1", -40, busy=True))
        self.clock.advance(0.59)
        late = await arb.claim("B", claim("b1", -10))
        self.assertEqual((late["verdict"], late["reason"]), ("lost", "late"))
        self.assertEqual((self.taken, self.events("takeover")), ([], []))
        self.assertEqual(len(self.events("late_claim")), 1)

    async def test_a_claim_after_a_record_only_is_late(self):
        for voice, expected, takeovers in ((-28, ("lost", "late"), []), (-23, ("go", "takeover"), [("A", "a1")])):
            with self.subTest(voice=voice):
                self.taken = []
                arb = self.make(on_takeover=lambda sid, cid: self.taken.append((sid, cid)))
                alone = await arb.claim("A", claim("a1", -30, record_only=True))
                self.clock.advance(0.59)
                late = await arb.claim("B", claim("b1", voice))
                self.assertEqual(alone["verdict"], "go")
                self.assertEqual((late["verdict"], late["reason"]), expected)
                self.assertEqual(late["round_id"], alone["round_id"])
                self.assertEqual(self.taken, takeovers)

    async def test_record_only_does_not_replace_a_recent_round(self):
        arb, first = await self.won_by_a()
        await arb.claim("B", claim("b1", -10, record_only=True))
        again = await arb.claim("A", claim("a2", -40))
        self.assertEqual((again["reason"], again["round_id"]), ("same_activation", first["round_id"]))

    async def test_record_only_never_takes_over(self):
        arb, _ = await self.won_by_a()
        late = await arb.claim("B", claim("b1", -10, record_only=True))
        self.assertEqual((late["verdict"], late["reason"]), ("go", "record_only"))
        self.assertEqual(self.taken, [])

    async def test_takeover_after_same_activation_window_is_a_new_round(self):
        arb, first = await self.won_by_a()
        self.clock.advance(1.5)
        arb.presence("A")
        new = await arb.claim("B", claim("b1", -10))
        self.assertEqual((new["verdict"], new["reason"]), ("go", "only_one_heard"))
        self.assertNotEqual(new["round_id"], first["round_id"])
        self.assertEqual(self.taken, [])

    async def test_a_failing_takeover_callback_still_answers(self):
        def boom(sid, cid):
            raise RuntimeError("callback")
        arb = self.make(on_takeover=boom)
        await arb.claim("A", claim("a1", -40))
        with self.assertLogs(level="ERROR"):
            late = await arb.claim("B", claim("b1", -34))
        self.assertEqual(late["verdict"], "go")

    async def test_lag_ms_goes_into_the_candidate_record(self):
        arb = self.make()
        await asyncio.gather(arb.claim("A", claim("a1", -30, lag_ms=120)), arb.claim("B", claim("b1", -24, lag_ms="x")))
        (rec,) = [l for l in self.logs if "candidates" in l]
        by_sid = {c["sid"]: c for c in rec["candidates"]}
        self.assertEqual(by_sid["A"]["lag_ms"], 120)
        self.assertNotIn("lag_ms", by_sid["B"])

    async def test_default_window_fits_the_satellites_old_budget(self):
        # satellites up to v0.4.4 give up after 0.3 s and act as `go`; a window near that budget would double-wake
        self.assertGreater(Arbiter().window_s, 0.2)
        self.assertLessEqual(Arbiter().window_s, 0.25)

    async def test_claim_after_same_activation_window_opens_new_round(self):
        arb = self.make()
        r = await arb.claim("A", claim("a1", -30))
        self.clock.advance(2.0)
        arb.presence("A")
        new = await arb.claim("B", claim("b1", -20))
        self.assertEqual((new["verdict"], new["reason"]), ("go", "only_one_heard"))
        self.assertNotEqual(new["round_id"], r["round_id"])

    async def test_winner_repeating_in_the_same_activation_keeps_its_win(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -30)))
        self.clock.advance(0.5)
        again = await arb.claim("A", claim("a2", -20))
        self.assertEqual((again["verdict"], again["reason"]), ("go", "same_activation"))
        self.assertEqual(again["round_id"], a["round_id"])

    async def test_loser_repeating_in_the_same_activation_stays_lost(self):
        # 20/12/2026: the MK2 fired from two beams 0.24 s apart. The second claim opened a round with only the MK2
        # in it, and the round gave it `go` while the MK1 was answering: two conversations for one word.
        arb = self.make(window_s=0.3)
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -49, score=0.39)))
        self.assertEqual(b["verdict"], "lost")
        self.clock.advance(0.24)
        t0 = time.monotonic()
        again = await arb.claim("B", claim("b2", -49, score=0.5))
        self.assertLess(time.monotonic() - t0, 0.05)  # answered at once: no round, no window to wait for
        self.assertEqual((again["verdict"], again["reason"]), ("lost", "same_activation"))
        self.assertEqual(again["round_id"], b["round_id"])
        self.assertEqual([l for l in self.logs if l.get("event") == "round_opened"].__len__(), 1)

    async def test_repeat_claim_is_logged_with_its_delay(self):
        arb = self.make()
        await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -30)))
        self.clock.advance(0.24)
        await arb.claim("B", claim("b2", -30, score=0.5, lag_ms=69))
        (rec,) = [l for l in self.logs if l.get("event") == "repeat_claim"]
        self.assertEqual((rec["sid"], rec["winner"], rec["delay_ms"], rec["verdict"]), ("B", "A", 240, "lost"))
        self.assertEqual((rec["score"], rec["lag_ms"]), (0.5, 69))

    async def test_repeat_never_takes_over_even_when_much_louder(self):
        self.taken = []
        arb = self.make(on_takeover=lambda sid, cid: self.taken.append((sid, cid)))
        await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -30)))
        again = await arb.claim("B", claim("b2", -10))
        self.assertEqual((again["verdict"], again["reason"]), ("lost", "same_activation"))
        self.assertEqual((self.taken, self.events("takeover")), ([], []))

    async def test_repeat_after_a_takeover_follows_the_new_winner(self):
        self.taken = []
        arb = self.make(on_takeover=lambda sid, cid: self.taken.append((sid, cid)))
        await arb.claim("A", claim("a1", -50))  # B was too late for the round: A wins it alone
        self.clock.advance(0.6)
        self.assertEqual((await arb.claim("B", claim("b1", -10)))["reason"], "takeover")
        self.clock.advance(0.1)
        again_a = await arb.claim("A", claim("a2", -50))
        self.assertEqual((again_a["verdict"], again_a["reason"]), ("lost", "same_activation"))
        self.assertEqual((await arb.claim("B", claim("b2", -10)))["verdict"], "go")

    async def test_same_sid_after_the_activation_window_is_a_new_activation(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -30)))
        self.clock.advance(2.0)
        arb.presence("A"); arb.presence("B")
        again = await asyncio.gather(arb.claim("B", claim("b2", -20)), arb.claim("A", claim("a2", -30)))
        self.assertEqual([r["verdict"] for r in again], ["go", "lost"])
        self.assertNotEqual(again[0]["round_id"], b["round_id"])

    async def test_a_repeat_with_record_only_is_not_a_repeat(self):
        arb = self.make()
        await asyncio.gather(arb.claim("A", claim("a1", -20)), arb.claim("B", claim("b1", -30)))
        again = await arb.claim("B", claim("b2", -30, record_only=True))
        self.assertEqual((again["verdict"], again["reason"]), ("go", "record_only"))

    async def test_stale_presence_not_counted(self):
        arb = self.make(sids=("A",))
        arb.presence("B")
        self.clock.advance(31)
        arb.presence("A")
        r = await arb.claim("A", claim("a1", -30))
        self.assertEqual((r["verdict"], r["reason"]), ("go", "alone"))

    async def test_busy_does_not_weigh(self):
        arb = self.make()
        a, b = await asyncio.gather(arb.claim("A", claim("a1", -20, busy=True)), arb.claim("B", claim("b1", -26)))
        self.assertEqual(a["verdict"], "go")
        self.assertEqual(b["verdict"], "lost")
        self.clock.advance(5)
        arb.presence("A"); arb.presence("B")
        a, b = await asyncio.gather(arb.claim("A", claim("a2", -26, busy=True)), arb.claim("B", claim("b2", -20)))
        self.assertEqual(b["verdict"], "go")
        self.assertEqual(a["verdict"], "lost")

    async def test_record_only_never_joins_round(self):
        arb = self.make(window_s=0.1)
        task_a = asyncio.ensure_future(arb.claim("A", claim("a1", -30)))
        await asyncio.sleep(0)
        r = await arb.claim("C", claim("c1", -10, record_only=True))
        self.assertEqual((r["verdict"], r["reason"]), ("go", "record_only"))
        b = await arb.claim("B", claim("b1", -24))
        a = await task_a
        self.assertEqual((b["verdict"], a["verdict"]), ("go", "lost"))
        rounds = [l for l in self.logs if l.get("reason") == "best"]
        self.assertEqual(len(rounds[0]["candidates"]), 2)

    async def test_same_satellite_twice_keeps_best(self):
        arb = self.make()
        a1, a2, b = await asyncio.gather(arb.claim("A", claim("a1", -40, score=0.5)),
                                         arb.claim("A", claim("a2", -20, score=0.9)),
                                         arb.claim("B", claim("b1", -24)))
        self.assertEqual(a1["verdict"], "go")
        self.assertEqual(a2["verdict"], "go")
        self.assertEqual(b["verdict"], "lost")
        closed = [l for l in self.logs if "candidates" in l and l["reason"] == "best"][0]
        self.assertEqual(len(closed["candidates"]), 2)
        self.assertEqual([c["claim_id"] for c in closed["candidates"] if c["sid"] == "A"], ["a2"])

    async def test_same_satellite_twice_counts_once_for_early_close(self):
        arb = self.make(window_s=0.15)
        t0 = time.monotonic()
        await asyncio.gather(arb.claim("A", claim("a1", -40)), arb.claim("A", claim("a2", -20)))
        self.assertGreaterEqual(time.monotonic() - t0, 0.12)

    async def test_round_is_logged(self):
        arb = self.make(offsets={"A": 2})
        await asyncio.gather(arb.claim("A", claim("a1", -30, busy=True)), arb.claim("B", claim("b1", -24)))
        rec = [l for l in self.logs if "candidates" in l][0]
        self.assertEqual(rec["winner"], "B")
        self.assertEqual(rec["reason"], "best")
        self.assertIn("ts", rec)
        self.assertIn("window_ms", rec)
        self.assertTrue(rec["round_id"])
        by = {c["sid"]: c for c in rec["candidates"]}
        self.assertEqual(set(by), {"A", "B"})
        self.assertEqual(by["A"], {"sid": "A", "claim_id": "a1", "wake_word": "friday", "score": 0.8,
                                   "voice_dbfs": -30, "offset_db": 2, "busy": True, "other_busy": False})
        self.assertFalse(by["B"]["busy"])

    async def test_round_opened_is_logged(self):
        arb = self.make()
        await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -24)))
        opened = [l for l in self.logs if l.get("event") == "round_opened"]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["sid"], "A")
        self.assertIn("ts", opened[0])
        closed = [l for l in self.logs if "candidates" in l][0]
        self.assertEqual(opened[0]["round_id"], closed["round_id"])

    async def test_alone_and_record_only_are_logged(self):
        arb = self.make(sids=("A",))
        await arb.claim("A", claim("a1", -30))
        await arb.claim("A", claim("a2", -30, record_only=True))
        self.assertEqual([l["reason"] for l in self.logs], ["alone", "record_only"])
        self.assertEqual(self.logs[0]["candidates"][0]["claim_id"], "a1")
        self.assertFalse([l for l in self.logs if l.get("event") == "round_opened"])

    async def test_bad_numbers_do_not_wedge_the_arbiter(self):
        arb = self.make()
        guard = 2.0
        a, b = await asyncio.wait_for(asyncio.gather(
            arb.claim("A", {"claim_id": "a1", "wake_word": "friday", "score": "high", "voice_dbfs": None}),
            arb.claim("B", {"claim_id": "b1", "wake_word": "friday", "score": None, "voice_dbfs": "loud"})), guard)
        self.assertEqual(sorted([a["verdict"], b["verdict"]]), ["go", "lost"])
        self.assertIsNone(arb._round)
        self.clock.advance(5)
        arb.presence("A"); arb.presence("B")
        a, b = await asyncio.wait_for(asyncio.gather(
            arb.claim("A", claim("a2", -30)), arb.claim("B", claim("b2", -24))), guard)
        self.assertEqual((b["verdict"], a["verdict"]), ("go", "lost"))
        rec = [l for l in self.logs if "candidates" in l][0]
        self.assertEqual({c["voice_dbfs"] for c in rec["candidates"]}, {-120.0})

    async def test_pick_failure_still_closes_round(self):
        import arbitration
        arb = self.make()
        orig = arbitration.pick
        arbitration.pick = lambda *a, **k: 1 / 0
        try:
            with self.assertLogs(level="ERROR"):
                a, b = await asyncio.wait_for(asyncio.gather(
                    arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -24))), 2.0)
        finally:
            arbitration.pick = orig
        self.assertEqual(sorted([a["verdict"], b["verdict"]]), ["go", "lost"])
        self.assertEqual([l["reason"] for l in self.logs if "candidates" in l], ["error"])
        self.clock.advance(5)
        arb.presence("A"); arb.presence("B")
        r = await asyncio.wait_for(arb.claim("A", claim("a2", -30)), 2.0)
        self.assertEqual(r["verdict"], "go")

    async def test_log_failure_does_not_break_claim(self):
        arb = self.make(sids=("A",))
        arb._log = lambda rec: 1 / 0
        with self.assertLogs(level="ERROR"):
            r = await arb.claim("A", claim("a1", -30))
        self.assertEqual(r["verdict"], "go")


class SetBusyTest(unittest.IsolatedAsyncioTestCase):
    async def test_set_busy_marks_candidate(self):
        clock = FakeClock()
        logs = []
        arb = Arbiter(clock=clock, window_s=0.05, log=logs.append)
        arb.presence("A")
        arb.presence("B")
        arb.set_busy("A", True)
        await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -20)))
        rec = next(r for r in logs if "candidates" in r)
        busy = {c["sid"]: c["busy"] for c in rec["candidates"]}
        self.assertEqual(busy, {"A": True, "B": False})
        self.assertEqual(rec["winner"], "B")  # busy never weighs in
        arb.set_busy("A", False)
        logs.clear()
        clock.advance(5)  # past same_activation_s
        arb.presence("B")
        await asyncio.gather(arb.claim("A", claim("a2", -30)), arb.claim("B", claim("b2", -20)))
        rec = next(r for r in logs if "candidates" in r)
        self.assertFalse(any(c["busy"] for c in rec["candidates"]))


class OtherBusyTest(unittest.IsolatedAsyncioTestCase):
    """Spec §5.3 `outro_falando` (log name `other_busy`): at claim time, is ANY other satellite in a conversation?
    Log only: never changes the winner or the verdict."""

    def make(self, sids=("A", "B")):
        self.clock, self.logs = FakeClock(), []
        arb = Arbiter(clock=self.clock, window_s=0.05, log=self.logs.append)
        for s in sids:
            arb.presence(s)
        return arb

    def record(self):
        return next(r for r in self.logs if "candidates" in r)

    async def test_round_marks_other_busy_per_candidate(self):
        arb = self.make()
        arb.set_busy("A", True)
        ra, rb = await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -20)))
        flags = {c["sid"]: c["other_busy"] for c in self.record()["candidates"]}
        self.assertEqual(flags, {"A": False, "B": True})  # A's own conversation does not count for A
        self.assertEqual((ra["verdict"], rb["verdict"]), ("lost", "go"))  # unchanged: the loudest wins
        self.assertNotIn("other_busy", ra)

    async def test_none_busy_is_false(self):
        arb = self.make()
        await asyncio.gather(arb.claim("A", claim("a1", -30)), arb.claim("B", claim("b1", -20)))
        self.assertEqual({c["other_busy"] for c in self.record()["candidates"]}, {False})

    async def test_alone_record_carries_other_busy(self):
        arb = self.make(sids=("B",))
        arb.set_busy("A", True)  # A has a conversation but stopped sending presence
        r = await arb.claim("B", claim("b1", -20))
        self.assertEqual(r["reason"], "alone")
        self.assertTrue(self.record()["candidates"][0]["other_busy"])

    async def test_record_only_carries_other_busy(self):
        arb = self.make(sids=("B",))
        await arb.claim("B", claim("b1", -20, record_only=True))
        self.assertFalse(self.record()["candidates"][0]["other_busy"])
        self.logs.clear()
        arb.set_busy("A", True)
        await arb.claim("B", claim("b2", -20, record_only=True))
        self.assertTrue(self.record()["candidates"][0]["other_busy"])

    async def test_other_busy_is_taken_at_claim_time(self):
        arb = self.make()
        arb.set_busy("A", True)
        tb = asyncio.ensure_future(arb.claim("B", claim("b1", -20)))
        await asyncio.sleep(0)
        arb.set_busy("A", False)  # A's conversation closed during the window
        await asyncio.gather(tb, arb.claim("A", claim("a1", -30)))
        flags = {c["sid"]: c["other_busy"] for c in self.record()["candidates"]}
        self.assertEqual(flags, {"A": False, "B": True})


class LoadOffsetsTest(unittest.TestCase):
    def test_load_offsets_missing_file_is_empty(self):
        self.assertEqual(load_offsets("/nonexistent/offsets.json"), {})

    def test_load_offsets_reads_and_ignores_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o.json")
            with open(p, "w") as f:
                f.write('{"A": 8, "B": -2.5, "C": "x"}')
            self.assertEqual(load_offsets(p), {"A": 8.0, "B": -2.5})
            with open(p, "w") as f:
                f.write("not json")
            self.assertEqual(load_offsets(p), {})
            with open(p, "w") as f:
                f.write("[1,2]")
            self.assertEqual(load_offsets(p), {})


if __name__ == "__main__":
    unittest.main()
