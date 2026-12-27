"""Quiet room (spec 2026-12-08 §6): the noise floor of the microphone and the gain for the end-of-speech detector.
The arithmetic is in pcm_math (numpy on the Pi, the same results in pure Python for the tests).
PCM is 16 kHz mono S16LE."""
import bisect
import collections
import math

from pcm_math import gain, mean_square


class _Window:
    """The levels of the last `size` chunks. None (digital silence) takes a place and has no level."""

    def __init__(self, size, minimum):
        self.size, self.minimum = size, minimum
        self._levels, self._sorted = collections.deque(), []  # same values: by age and by level

    def add(self, level) -> None:
        self._levels.append(level)
        if level is not None:
            bisect.insort(self._sorted, level)
        if len(self._levels) > self.size:
            old = self._levels.popleft()
            if old is not None:
                del self._sorted[bisect.bisect_left(self._sorted, old)]

    def percentile(self):
        n = len(self._sorted)
        return self._sorted[n // 5] if n >= self.minimum else None


class RoomFloor:
    """20th percentile of the level of the last `window` 80 ms chunks (375 = 30 s). Chunks of digital silence (a mute)
    take their time in the window and have no level. Under `minimum` chunks with a level (100 = 8 s, e.g. right after a
    restart or a long mute) there is no floor. One thread feeds it.
    A locked beam lowers the channel by about 10 dB: during a lock, and for `window` chunks after it, the floor is not
    lower than the floor before the lock, which is the floor of the last `window` chunks fed with no lock."""

    def __init__(self, window=375, minimum=100):
        self.window = window
        self._all, self._free = _Window(window, minimum), _Window(window, minimum)  # every chunk; those with no lock
        self._held, self._hold = None, 0  # floor before the lock; chunks still to enter before the hold ends
        self._locked = False

    def feed(self, pcm: bytes, locked: bool = False) -> None:
        if locked:
            if not self._locked:  # a new lock: the other window is not what its channel heard
                self._held = self._free.percentile()
            self._hold = self.window
        self._locked = locked
        level = None
        if pcm.strip(b"\0"):
            level = 10 * math.log10(mean_square(pcm) / 32768.0 ** 2)
        self._all.add(level)
        if not locked:
            self._free.add(level)
            if self._hold and level is not None:
                self._hold -= 1

    def floor_dbfs(self):
        now = self._all.percentile()
        if not self._hold:
            return now
        return None if now is None or self._held is None else max(self._held, now)


def is_quiet(floor, threshold) -> bool:
    """A floor below the threshold. No threshold = no rule, so everything counts as quiet; no floor = not quiet."""
    if threshold is None:
        return True
    return floor is not None and floor < threshold


def amplify(pcm: bytes, gain_db: float) -> bytes:
    """Gain in dB over int16 samples, clipped at the limits."""
    return gain(pcm, gain_db)
