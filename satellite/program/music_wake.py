"""Music-tolerant wake word (27/11/2026). With music playing, the Jabra Speak 410's echo processing chops the
caller's voice (the "d" of "Friday" disappears): the base model still crosses the verifier threshold, but the personal
verifier (trained on clean speech) and the VAD voice gate reject it. Evidence: MK1 27/11 11:41:46, 11:41:54 and
11:47:21, three real "Friday" barred (verifier 0.06-0.08; voice 0.42-0.82) while Whisper heard no speech at all.

While music plays (and for `music_hold_s` after it stops) a word passes in one of two ways: a sure base score
(sure_score), with the voice gate at `music_voice_threshold` and no verifier; or the rule of every other time.
Off = exactly the detector of before. `music_relaxed_wake`: None = auto (on), or an explicit bool for any board.

26/12: on with the XVF3800 too. Four of five refused "Friday" of that morning came with music: base 0.68 to 0.99,
verifier 0.04 to 0.20. All 2.4 h of room audio of the MK2 with music (15/12 to 26/12), scored again: 24 wakes before,
31 now, none lost, and the 7 new ones are calls. With the verifier only set aside (the rule of 27/11), 1 to 13 of the
24 were lost: the voice there has a low base score and a good verifier score.

Pure logic; the program polls Sendspin and feeds `Playback`. Tests: test_music_wake.py."""

MUSIC_VOICE_DEFAULT = 0.35  # voice of the chopped attempts: 0.42-0.47 (11:41:54), 0.50 (11:47:21)
HOLD_DEFAULT_S = 5.0
SURE_SCORE = 0.5  # XVF3800: base score that needs no verifier with music; 0.25 to 0.5 gave the same wakes (26/12)
POLL_S = 3.0  # `sendspin-cli status` costs ~80 ms on the Pi 3
STALE_S = 15.0  # no answer from the poller for this long = do not trust "playing"


def enabled(cfg: dict, board: str | None) -> bool:
    v = cfg.get("music_relaxed_wake")
    if isinstance(v, bool):
        return v
    return board in ("jabra", "xvf3800")


def voice_threshold(cfg: dict, relaxed: bool) -> float:
    normal = cfg["limiar_voz_palavra"]
    if not relaxed:
        return normal
    return min(normal, cfg.get("music_voice_threshold", MUSIC_VOICE_DEFAULT))


class Playback:
    """Last Sendspin answer. `active` = playing now, or played within `hold_s` (the poll before the stop)."""
    def __init__(self):
        self._last_playing = None  # monotonic time of the last poll that said "playing"
        self._last_poll = None

    def update(self, playing: bool, now: float):
        self._last_poll = now
        if playing:
            self._last_playing = now

    def active(self, now: float, hold_s: float) -> bool:
        if self._last_playing is None or self._last_poll is None:
            return False
        if now - self._last_poll > STALE_S:
            return False
        if self._last_poll == self._last_playing:
            return True
        return now - self._last_playing <= hold_s


def sure_score(board: str) -> float:
    """Lowest base score that needs no verifier with music; a word's own threshold wins when it is higher. The Jabra
    keeps its rule of 27/11 (the threshold alone): its echo processing also lowers the base score of a call."""
    return SURE_SCORE if board == "xvf3800" else 0.0


class VerifierBypass:
    """Sets aside every verifier of the openWakeWord model (`custom_verifier_models`, which predict consults) and
    puts the same objects back (the spy of palavra_modelo.espiar included, so barred-word logging survives).
    `set` returns True when it changed something. Call `forget` when the model is rebuilt."""
    def __init__(self):
        self._removed, self._sure = {}, set()
        self.active = False

    def forget(self):
        self._removed, self._sure, self.active = {}, set(), False

    def set(self, model, bypass: bool) -> bool:
        vs = getattr(model, "custom_verifier_models", None)
        if vs is None:
            return False
        if bypass and not self.active:
            if not vs:
                return False
            self._removed = dict(vs)
            vs.clear()
            self.active = True
            return True
        if not bypass and self.active:
            vs.update(self._removed)
            self._removed, self._sure, self.active = {}, set(), False
            return True
        return False

    def judge(self, model, scores: dict, entry, thresholds: dict, floor: float = SURE_SCORE):
        """(scores, sure words) of one frame with the verifiers aside. A sure word keeps its base score and takes the
        relaxed voice gate; for the others the verifier is asked from `entry` on, as openWakeWord does. `thresholds`:
        word -> its own threshold. A sure word stays sure until its score falls under `entry`: the score of the verifier
        in the middle of one "Friday" would re-arm the detector and wake twice."""
        out = dict(scores)
        for word, score in scores.items():
            verifier, own = self._removed.get(word), thresholds.get(word, 1.0)
            if score >= (own if verifier is None else max(own, floor)):
                self._sure.add(word)
            elif entry is None or score < entry:
                self._sure.discard(word)
            if word in self._sure:
                continue
            if verifier is not None and entry is not None and score >= entry:
                try:
                    features = model.preprocessor.get_features(model.model_inputs[word])
                    out[word] = float(verifier.predict_proba(features)[0][-1])
                except Exception:  # never the capture thread: an unsure word without its verifier does not wake
                    out[word] = 0.0
        return out, set(self._sure)
