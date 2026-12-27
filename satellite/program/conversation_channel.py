"""Which microphone channel of the XVF3800 goes to the voice during a conversation (26/12/2026).

Channel 0 (conference: echo suppression, AGC) is the conversation audio since 18/11. Channel 1 (ASR: no suppressor, no
AGC) feeds the wake word, the VAD and the recordings. Measured on 433 wake words of the MK2 (07/12 to 26/12), both
channels recorded: of the speech right after the word, channel 0 was silent in 9.8% of the frames (21% when the beam
locked, 32% with music on the satellite), channel 1 in 0.1%. Two causes:
  - the board is told to move its beams when the conversation opens, and channel 0 comes back up to 1.2 s after the word;
  - with music the suppressor of channel 0 takes the voice of the person for echo.
So channel 1 carries the start of each conversation, and all of it while music plays on the satellite. While she speaks
channel 0 always goes: it is the only one without the rest of her own voice. The sounds of the satellite do not count as
her voice: the start sound plays exactly over the bridge.

Pure logic, no clock and no I/O. The asyncio loop writes, the capture thread reads and picks."""

# From the beam command, which goes out 0.3 s or more after the word. 26/12, 419 wake words, speech with channel 0 more than
# 10 dB below channel 1: 36% of the frames from 0.5 to 0.95 s after the word. At 1.0 s the bridge ended with channel 0
# still down in 11 of the 212 conversations with speech there (14% of the frames at 1.36 s with a beam lock).
BRIDGE_S = 1.3
FRAME_S = 0.08
VOICE_TAIL_S = 0.5  # her voice can still sound this long after the last write (the buffer of aplay holds 0.4 s)


class ConversationChannel:
    def __init__(self):
        self._open, self._bridge_until, self._music, self._had_music = False, 0.0, False, False
        self.conversation = 0  # an answer about the music belongs to the conversation that asked
        self._asr = self._conference = 0

    def opened(self, now: float, music: bool = False) -> None:
        """`music`: what the last regular check said, until the check of this conversation answers."""
        self.conversation += 1
        self._music = self._had_music = bool(music)
        self._asr = self._conference = 0
        self._bridge_until, self._open = now + BRIDGE_S, True

    def beams_moved(self, now: float) -> None:
        """The board got new beams in an open conversation (the word cut her, or the lock was released)."""
        if self._open:
            self._bridge_until = now + BRIDGE_S

    def music(self, playing: bool, conversation=None) -> None:
        if self._open and conversation in (None, self.conversation):
            self._music = bool(playing)
            self._had_music = self._had_music or self._music

    def pick(self, asr, conference, now: float, her_voice_at=None):
        """The frame to send. `conference` is None on a board (or a capture) with one channel. `her_voice_at`: when the
        last piece of her voice went to the speaker (None = none, or it was cut)."""
        if not conference:
            return asr
        she_speaks = her_voice_at is not None and now - her_voice_at < VOICE_TAIL_S
        if not she_speaks and (self._music or now < self._bridge_until):
            self._asr += 1
            return asr
        self._conference += 1
        return conference

    def closed(self):
        """The journal record of the conversation, or None when there is nothing to tell."""
        self._open = False
        if not (self._asr or self._conference):
            return None
        record = {"asr_s": round(self._asr * FRAME_S, 2), "conference_s": round(self._conference * FRAME_S, 2),
                  "music": self._had_music}
        self._asr = self._conference = 0
        return record
