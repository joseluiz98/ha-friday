"""Quiet room (spec 2026-12-08 §6): the noise floor of the microphone and the gain for the end-of-speech detector.
Standard library only: the satellite tests run without numpy. PCM is 16 kHz mono S16LE."""
import array
import bisect
import collections
import math


class RoomFloor:
    """20th percentile of the level of the last `window` 80 ms chunks (375 = 30 s). Chunks of digital silence do not
    count. Under `minimum` chunks (100 = 8 s, e.g. right after a restart) there is no floor yet. One thread feeds it.
    A locked beam lowers the channel by about 10 dB: during a lock, and for `window` chunks after it, the floor is not
    lower than the floor before the lock."""

    def __init__(self, window=375, minimum=100):
        self.window, self.minimum = window, minimum
        self._levels, self._sorted = collections.deque(), []  # same values: by age and by level
        self._held, self._hold = None, 0  # floor before the lock; chunks still to enter before the hold ends

    def feed(self, pcm: bytes, locked: bool = False) -> None:
        if locked:
            if not self._hold:
                self._held = self._percentile()
            self._hold = self.window
        if not pcm.strip(b"\0"):
            return
        samples = array.array("h", pcm)
        level = 10 * math.log10(sum(v * v for v in samples) / len(samples) / 32768.0 ** 2)
        self._levels.append(level)
        bisect.insort(self._sorted, level)
        if len(self._levels) > self.window:
            del self._sorted[bisect.bisect_left(self._sorted, self._levels.popleft())]
        if self._hold and not locked:
            self._hold -= 1

    def floor_dbfs(self):
        now = self._percentile()
        if not self._hold:
            return now
        return None if now is None or self._held is None else max(self._held, now)

    def _percentile(self):
        n = len(self._sorted)
        return self._sorted[n // 5] if n >= self.minimum else None


def is_quiet(floor, threshold) -> bool:
    """A floor below the threshold. No threshold = no rule, so everything counts as quiet; no floor = not quiet."""
    if threshold is None:
        return True
    return floor is not None and floor < threshold


def amplify(pcm: bytes, gain_db: float) -> bytes:
    """Gain in dB over int16 samples, clipped at the limits."""
    factor = 10.0 ** (gain_db / 20.0)
    return array.array("h", [32767 if (s := int(v * factor)) > 32767 else -32768 if s < -32768 else s
                             for v in array.array("h", pcm)]).tobytes()
