"""The current caller turn's audio for the turn model (spec 2026-12-14 Part 2, rule 5).

Mono 16-bit PCM. Before a turn starts only the last `pre_s` are kept; `start_turn()` keeps those and then everything
of the turn, up to `max_s` (the Pi's turn cap is 60 s). `snapshot()` = from `pre_s` before the turn start until now.
"""

TURN_MAX_S = 60.0


class TurnAudio:
    def __init__(self, rate: int = 16000, pre_s: float = 0.5, max_s: float = TURN_MAX_S):
        self._pre = int(rate * pre_s) * 2
        self._cap = self._pre + int(rate * max_s) * 2
        self._buf = bytearray()
        self._in_turn = False
        self._odd = b""

    def add(self, pcm: bytes) -> None:
        pcm = self._odd + bytes(pcm)
        cut = len(pcm) - (len(pcm) % 2)
        self._odd = pcm[cut:]
        self._buf += pcm[:cut]
        limit = self._cap if self._in_turn else self._pre
        if len(self._buf) > limit:
            del self._buf[:len(self._buf) - limit]

    def start_turn(self) -> None:
        if len(self._buf) > self._pre:
            del self._buf[:len(self._buf) - self._pre]
        self._in_turn = True

    def snapshot(self) -> bytes:
        return bytes(self._buf)
