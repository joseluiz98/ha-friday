"""cd satellite/program && python3 -m unittest test_music_wake -v"""
import unittest

import music_wake as mw


class Verificador:
    def predict_proba(self, x):
        return [[0.9, 0.1]]


class ModeloFalso:
    def __init__(self, verificadores):
        self.custom_verifier_models = verificadores


class TestEnabled(unittest.TestCase):
    """Auto (None) = on with both boards of the house (the XVF3800 since 26/12); an explicit bool wins on any board."""
    def test_auto_follows_the_board(self):
        self.assertTrue(mw.enabled({"music_relaxed_wake": None}, "jabra"))
        self.assertTrue(mw.enabled({"music_relaxed_wake": None}, "xvf3800"))
        self.assertFalse(mw.enabled({"music_relaxed_wake": None}, "none"))
        self.assertTrue(mw.enabled({}, "jabra"))

    def test_explicit_value_wins(self):
        self.assertFalse(mw.enabled({"music_relaxed_wake": False}, "jabra"))
        self.assertFalse(mw.enabled({"music_relaxed_wake": False}, "xvf3800"))
        self.assertTrue(mw.enabled({"music_relaxed_wake": True}, "none"))


class TestVoiceThreshold(unittest.TestCase):
    def test_relaxed_uses_the_lower_of_the_two(self):
        cfg = {"limiar_voz_palavra": 0.5, "music_voice_threshold": 0.35}
        self.assertEqual(mw.voice_threshold(cfg, False), 0.5)
        self.assertEqual(mw.voice_threshold(cfg, True), 0.35)

    def test_never_stricter_than_the_normal_gate(self):
        cfg = {"limiar_voz_palavra": 0.2, "music_voice_threshold": 0.35}
        self.assertEqual(mw.voice_threshold(cfg, True), 0.2)

    def test_default_music_threshold(self):
        self.assertEqual(mw.voice_threshold({"limiar_voz_palavra": 0.5}, True), mw.MUSIC_VOICE_DEFAULT)


class TestPlayback(unittest.TestCase):
    def test_unknown_is_not_playing(self):
        self.assertFalse(mw.Playback().active(100.0, 5))

    def test_playing_and_hold_after_it_stops(self):
        p = mw.Playback()
        p.update(True, 10.0)
        self.assertTrue(p.active(12.0, 5))
        p.update(False, 13.0)  # last seen playing at 10 (the poll before)
        self.assertTrue(p.active(14.9, 5))
        self.assertFalse(p.active(15.1, 5))

    def test_hold_zero(self):
        p = mw.Playback()
        p.update(True, 10.0)
        p.update(False, 11.0)
        self.assertFalse(p.active(11.0, 0))

    def test_stale_poll_counts_as_not_playing(self):
        """The poller died: after `stale_s` without news the music is not trusted to be playing."""
        p = mw.Playback()
        p.update(True, 10.0)
        self.assertTrue(p.active(10.0 + mw.STALE_S - 0.1, 0))
        self.assertFalse(p.active(10.0 + mw.STALE_S + 0.1, 0))


class TestVerifierBypass(unittest.TestCase):
    def test_removes_and_restores_every_verifier(self):
        v1, v2 = Verificador(), Verificador()
        m = ModeloFalso({"friday": v1, "sexta_feira": v2})
        b = mw.VerifierBypass()
        self.assertTrue(b.set(m, True))
        self.assertEqual(m.custom_verifier_models, {})
        self.assertFalse(b.set(m, True))  # already bypassed: no change
        self.assertTrue(b.set(m, False))
        self.assertIs(m.custom_verifier_models["friday"], v1)
        self.assertIs(m.custom_verifier_models["sexta_feira"], v2)
        self.assertFalse(b.set(m, False))

    def test_model_without_verifier(self):
        m = ModeloFalso({})
        b = mw.VerifierBypass()
        self.assertFalse(b.set(m, True))
        self.assertFalse(b.set(m, False))
        self.assertFalse(b.active)

    def test_new_model_starts_clean(self):
        """After palavra_modelo.criar rebuilds the model, the old removed verifiers never leak into the new one."""
        old = ModeloFalso({"friday": Verificador()})
        b = mw.VerifierBypass()
        b.set(old, True)
        fresh_v = Verificador()
        new = ModeloFalso({"friday": fresh_v})
        b.forget()
        self.assertTrue(b.set(new, True))
        self.assertEqual(new.custom_verifier_models, {})
        b.set(new, False)
        self.assertIs(new.custom_verifier_models["friday"], fresh_v)

    def test_model_without_the_attribute(self):
        b = mw.VerifierBypass()
        self.assertFalse(b.set(object(), True))


class TestJudge(unittest.TestCase):
    """26/12: with music a word passes by the normal rule or by a sure base score. Scores of real calls of that day."""

    class Personal:
        def __init__(self, score):
            self.score, self.asked = score, 0

        def predict_proba(self, x):
            self.asked += 1
            return [[1 - self.score, self.score]]

    class Model(ModeloFalso):
        model_inputs = {"friday": 16, "sexta_feira": 16}

        class preprocessor:
            @staticmethod
            def get_features(n):
                return ["features", n]

    def judge(self, base, personal, thresholds=None):
        v = self.Personal(personal)
        b, m = mw.VerifierBypass(), self.Model({"friday": v})
        b.set(m, True)
        return *b.judge(m, {"friday": base}, 0.2, thresholds or {"friday": 0.25}), v

    def test_a_sure_word_passes_over_the_personal_verifier(self):
        """10:34:23: the word at 0.99, the verifier at 0.06: refused three times in a row."""
        scores, sure, v = self.judge(0.99, 0.06)
        self.assertEqual((scores, sure, v.asked), ({"friday": 0.99}, {"friday"}, 0))

    def test_an_unsure_word_still_has_the_verifier(self):
        """10:32:33: the word at 0.21 and the verifier at 0.77: today it wakes, with music it still does."""
        scores, sure, v = self.judge(0.21, 0.77)
        self.assertEqual((scores, sure, v.asked), ({"friday": 0.77}, set(), 1))

    def test_an_unsure_word_that_the_verifier_refuses_stays_refused(self):
        self.assertEqual(self.judge(0.4, 0.1)[:2], ({"friday": 0.1}, set()))

    def test_below_the_entry_nobody_is_asked(self):
        scores, sure, v = self.judge(0.1, 0.9)
        self.assertEqual((scores, sure, v.asked), ({"friday": 0.1}, set(), 0))

    def test_a_threshold_above_the_sure_score_wins(self):
        self.assertEqual(self.judge(0.6, 0.1, {"friday": 0.7})[:2], ({"friday": 0.1}, set()))

    def test_a_sure_word_stays_sure_until_it_ends(self):
        """One "Friday": 0.6, 0.45, 0.7. The verifier (0.06) in the middle re-armed the detector: two wakes."""
        v = self.Personal(0.06)
        b, m = mw.VerifierBypass(), self.Model({"friday": v})
        b.set(m, True)
        seen = [b.judge(m, {"friday": s}, 0.2, {"friday": 0.25}) for s in (0.6, 0.45, 0.7, 0.1, 0.45)]
        self.assertEqual([s["friday"] for s, _ in seen], [0.6, 0.45, 0.7, 0.1, 0.06])
        self.assertEqual([bool(c) for _, c in seen], [True, True, True, False, False])

    def test_the_jabra_keeps_the_threshold_of_the_word_as_its_floor(self):
        """27/11: a chopped "Friday" at 0.40, verifier 0.06, wakes the office satellite with music."""
        b, m = mw.VerifierBypass(), self.Model({"friday": self.Personal(0.06)})
        b.set(m, True)
        self.assertEqual(b.judge(m, {"friday": 0.4}, 0.2, {"friday": 0.25}, mw.sure_score("jabra"))[1], {"friday"})
        self.assertEqual(mw.sure_score("xvf3800"), mw.SURE_SCORE)

    def test_a_word_without_verifier_keeps_its_own_threshold(self):
        b, m = mw.VerifierBypass(), self.Model({"friday": self.Personal(0.1)})
        b.set(m, True)
        scores, sure = b.judge(m, {"friday": 0.0, "sexta_feira": 0.45}, 0.2, {"friday": 0.25, "sexta_feira": 0.4})
        self.assertEqual((scores["sexta_feira"], sure), (0.45, {"sexta_feira"}))

    def test_a_broken_verifier_refuses_only_the_unsure_word(self):
        class Broken:
            def predict_proba(self, x):
                raise ValueError("x")
        b, m = mw.VerifierBypass(), self.Model({"friday": Broken()})
        b.set(m, True)
        self.assertEqual(b.judge(m, {"friday": 0.4}, 0.2, {"friday": 0.25}), ({"friday": 0.0}, set()))
        self.assertEqual(b.judge(m, {"friday": 0.9}, 0.2, {"friday": 0.25}), ({"friday": 0.9}, {"friday"}))


if __name__ == "__main__":
    unittest.main()
