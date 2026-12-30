# Speech in a noisy room, cut requests and the wait for the brain: design and plan

Status: built on branch `fix/speech-detector-noise` (28/12/2026). The owner approved the four items on 28/12.

## The failure

MK2, 27/12, 20:37 to 20:39, two fans pointed at the satellite. Five tries and 2 min 40 s for one answer.

| Time | What the person lived | Cause |
|---|---|---|
| 20:37 | 62 s of silence, then "I did not find it" | The brain worked 60 s. Nothing told the person. |
| 20:38:26 | A question with no answer | The end-of-speech detector (Silero 6.2) saw no speech. |
| 20:38:54 | "I turned off the air conditioner" | The detector saw no speech after the word. The turn closed in the middle, and the model guessed. |
| 20:38:34, 20:39:02 | "Friday" refused many times | The voice check of the wake word gave 0.2 to 0.5 (minimum 0.6). Not in this plan. |

## Root cause of the lost speech

Silero keeps a state. The program cleared it at one moment only: when the conversation opened.

- The conversation opens while the person speaks. With no sound before it, the detector gave 0 of 50 speech frames.
  With the 1.28 s before it, the same sound gives 32 of 50.
- After 80 s of a loud room and her answer, the question gave a maximum of 0.35, 0 of 60 frames. With a new state: 40 of 60.
- The noise makes both worse. The floor was −38 dBFS. The median of the other days is −51 to −56 dBFS.

The XVF3800 does suppress noise (read from the board on 28/12: `PP_MIN_NS` 0.15, `PP_MIN_NN` 0.51, `AEC_HPFONOFF` 2 =
125 Hz). XMOS documents that the ASR output has no post-processing. The detector and the wake word hear that output
(`AUDIO_MGR_OP_R` 7 3). Channel 0 has the suppression, but it is weak just after the word (#124), so it is no substitute.

## Measurements (offline, real recordings of the MK2, 18/12 to 27/12)

120 conversations with a clear request in a quiet room. "Lost" = fewer than 2 speech frames from 0.4 s to 3.4 s after the word.

| Room | Before | Warm start | Warm start + filter |
|---|---|---|---|
| As recorded (quiet) | 0 lost | 0 | the filter is off |
| + noise with the spectrum and level of 27/12 | 25 lost | 13 | 6 |
| + one fan of the house, recorded on 28/12 | 16 lost | 6 | 3 |

The numbers are of the module of this branch. Silent moments with speech found: 12 to 13 of 40 before, 12 to 14 of 40 now.

Filters, in 89 conversations with warm start. Lost with the noise of 27/12, then lost in the quiet room:

| Filter | 27/12 | Quiet |
|---|---|---|
| None | 12 | 0 |
| WebRTC level 1 / **2** / 3 / 4 | 8 / **5** / 8 / 13 | 0 |
| SpeexDSP | 5 | 0 |
| RNNoise | 3 | 15 |

- WebRTC level 2: a ready package for the Pi, 1.0 ms for each 80 ms frame on the Pi 3.
- SpeexDSP: as good, but no package for Python 3.13 on the Pi.
- RNNoise: rejected. In a quiet room it removes a third of the speech frames. With the real fan it finds speech in 12% of the silent frames.
- A new state in each silence: rejected. No more requests found, and speech in 2 more of 40 silent moments.
- Channel 0 for the detector: rejected for the start of a conversation. 473 wake words with both channels, 0.24 s to 1.5 s after
  the word, 397 with speech: channel 1 sees 376, channel 1 with the filter 383, channel 0 352. With noise: 75, 79 and 69 of 79.
  With music on the satellite, for the word itself: 23, 23 and 10 of 23. The rest of a conversation has no recording of channel 0.
- Limit: the noise is mixed, so nobody speaks louder because of it. The proof with the fan on is in the promotion gate.

## Design

1. **Detector** (`satellite/program/speech_front.py`). It keeps the last frames, raw and filtered. A conversation starts
   with 1.28 s of them. After each answer of hers, a new state with 0.64 s. From a floor of −45 dBFS, the filtered sound.
   Only the end-of-speech detector hears it. No setting.
2. **Cut request** (`voice_gateway/cut_request.py`). The transcript alone is not enough: of 28 turns with an action and
   an open text (3/11 to 27/12), 27 actions were right. The guard needs also a turn that ended with nothing seen after
   the word. Then no tool runs. The call answers with a fact, and she asks.
3. **Wait** (`voice_gateway/brain_wait.py`). Fixed sentences at 5 s and at 30 s, with her voice, from a cache. In 261 turns
   with the brain: median 24 s, 206 over 8 s, 79 over 35 s. The first one does not play if she spoke less than 4 s before.
   The sentence has its own mark on both sides (`wait_sentence`). Without it, the satellite and the records took it
   for the answer: with music the conversation closed and the answer was lost (desk check, 28/12).
   Music comes back during the wait (owner, 28/12): the state of the wait lowered it for all of the 24 s to 90 s.
4. **Good morning routine:** first volume from 70% to 90%. House side: the taught routine, not the code.

## Not in this plan

- The voice check of the wake word. It has the same weakness. A new state after a silence passes 3 of 5 refused moments,
  but nobody measured it with TV sound, and it can open false conversations.
- A rule for the model about incomplete requests. One wrong action in 1134 does not support a change of the prompt.

## Tasks

- [x] 1. `speech_front.py`, wiring, tests, dependency in the two lock files and in the inventory
- [x] 2. `cut_request.py`, guard in `takeover.Session`, no close after a refused home command, tests
- [x] 3. `brain_wait.py`, wiring, tests, simulation of the satellite with two sentences during the wait
- [x] 4. Pages, release notes
- [x] 5. Desk check (10 findings: 9 fixed; the green button does not stop a sentence, see below), all suites
- [x] 6. House side: volume of the routine (28/12, with a copy of the old file)

The green button cuts her speech, but the request to the brain goes on. A later sentence tells that, so it stays. The
red button cancels the request and the sentences. `scripts/what_she_knows.sh` ran on 28/12 for the routine and the volume.
