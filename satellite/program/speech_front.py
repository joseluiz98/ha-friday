"""What the end-of-speech detector hears, and how fresh its memory is (28/12/2026).

Silero keeps an internal state: each answer depends on the sound that came before. Two failures of 27/12 come from it:
- The state was cleared when the conversation opened, in the middle of "Friday, <request>". With no sound before it,
  the detector missed the whole request.
- After a minute of a loud room and her own answer, the state was so far off that a clear question gave no speech.
So a conversation starts with the sound that came just before it (`WARM_FRAMES`), and after each answer of hers the
state is made new from the last `RENEW_FRAMES` frames. A renewal in each silence was also measured: it found no more
requests, and it found speech in more silent moments.

A steady noise (a fan) also hides the voice. Channel 1 of the XVF3800 has no noise suppression (only the processed
output of the board has it), so in a noisy room the detector hears the sound after the WebRTC noise suppressor.
Nothing else hears the filtered sound: not the wake word, not the recordings, not the voice service.

Pure: the detector and the suppressor come from outside. One thread (the capture thread) uses an object of this class,
except `renew_soon`, which only sets a flag."""
import collections

WARM_FRAMES = 16          # 1.28 s, about 0.2 s of work on the Pi 3, once per conversation
RENEW_FRAMES = 8          # 0.64 s, once per answer of hers
NOISY_FLOOR_DBFS = -45.0  # from this noise floor up, the detector hears the filtered sound
SUPPRESSION_LEVEL = 2     # WebRTC: 0 (off) to 4. 3 and 4 also remove speech (bench of 28/12)


def is_noisy(floor_dbfs) -> bool:
    return floor_dbfs is not None and floor_dbfs >= NOISY_FLOOR_DBFS


class WebrtcSuppressor:
    """The WebRTC noise suppressor over 80 ms frames (it takes 10 ms at a time)."""

    STEP = 320

    def __init__(self, processor=None):
        if processor is None:
            from webrtc_noise_gain import AudioProcessor
            processor = AudioProcessor(0, SUPPRESSION_LEVEL)  # 0: no automatic gain
        self._processor = processor

    def clean(self, pcm: bytes) -> bytes:
        step = self.STEP
        return b"".join(self._processor.Process10ms(pcm[i:i + step]).audio for i in range(0, len(pcm), step))


def create_suppressor(log, factory=WebrtcSuppressor):
    """None (and one log line) when the library does not load: the detector then hears the raw sound."""
    try:
        suppressor = factory()
    except Exception as err:  # noqa: BLE001 - the program must start without the library
        log({"noise_filter": "unavailable", "error": type(err).__name__})
        return None
    log({"noise_filter": "webrtc", "level": SUPPRESSION_LEVEL})
    return suppressor


class SpeechFront:
    def __init__(self, suppressor=None, log=lambda line: None):
        self._suppressor, self._log = suppressor, log
        size = max(WARM_FRAMES, RENEW_FRAMES) + 1  # and the frame of now
        self._raw, self._clean = collections.deque(maxlen=size), collections.deque(maxlen=size)
        self.filtered = False   # this conversation hears the filtered sound
        self._renew = False

    def use(self, suppressor) -> None:
        """The suppressor, loaded by the capture thread before its first frame (the library takes a moment to load).
        None: from now on nothing is filtered, and the log says so."""
        self._suppressor = suppressor
        if suppressor is None:
            self.filtered = False
            self._clean.clear()

    def feed(self, pcm: bytes) -> None:
        """Each captured frame, also outside a conversation: the suppressor must know the noise before a request comes."""
        self._raw.append(pcm)
        if self._suppressor is None:
            return
        try:
            self._clean.append(self._suppressor.clean(pcm))
        except Exception as err:  # noqa: BLE001 - never takes the capture thread down
            self._suppressor, self.filtered = None, False
            self._clean.clear()
            self._log({"noise_filter": "failed", "error": type(err).__name__})

    def open(self, floor_dbfs) -> None:
        """A conversation opens: the noise floor of the room decides what the detector hears until it closes."""
        self.filtered = self._suppressor is not None and is_noisy(floor_dbfs)

    def renew_soon(self) -> None:
        """Her answer just ended: the state must not carry it. Any thread."""
        self._renew = True

    def _frames(self):
        return self._clean if self.filtered and self._clean else self._raw

    def _restart(self, vad, prepare, count) -> None:
        self._renew = False  # first: an answer that ends during the replay asks for one more
        vad.reset_states()
        for pcm in list(self._frames())[-count - 1:-1]:
            vad.predict(prepare(pcm), frame_size=640)

    def start(self, vad, prepare) -> None:
        """The first frame of a conversation: the detector hears the sound before it first."""
        self._restart(vad, prepare, WARM_FRAMES)

    def probability(self, vad, prepare) -> float:
        """The detector's answer for the frame given to the last `feed`. `prepare` turns PCM bytes into its input."""
        if self._renew:
            self._restart(vad, prepare, RENEW_FRAMES)
        return float(vad.predict(prepare(self._frames()[-1]), frame_size=640))
