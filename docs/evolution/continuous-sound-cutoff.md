# Continuous sound that keeps a conversation open

**Status:** open problem (owner asked for this document, 18/12/2026). Not in v0.5.0.

## What it is

The speech detector of the Pi can take TV, music or noise for a voice.
Sound with no pause then keeps the conversation open.
The continuous sound cutoff closes the conversation after a limit (see [satellite-settings.md](../satellite-settings.md#continuous-sound-cutoff-continuous_speech_limit-pi-key-speech_max_s)).
The same limit can cut a long dictation. On 10/11 it cut a 15 s dictation of a reminder.
Thus the office satellite (MK1) uses 0 (house setting). With 0, a sound that never pauses keeps the conversation open until she ends it.

What already helps, today:

- Two-beam listening (MK2 only, v0.4.7). Speech from the TV beam does not hold the conversation. The cutoff counts only undecided sound.
- Speech that VoiceAnchor drops acts as silence (v0.4.13). This works on all satellites, but only for speech segments that reach the VM.

What is still open:

- The MK1 has no beams. With the cutoff at 0, continuous sound that VoiceAnchor does not judge (music, noise, sound with no speech segment) keeps the conversation open.
- Any satellite with a high limit closes late on such sound.

## Proposed rule

Not decided. Open points:

1. Keep a cutoff on the MK1, but count only sound that VoiceAnchor did not accept as the caller.
2. Or use the end-of-turn decision of the VM to separate a dictation from continuous sound.
3. Which default the MK1 gets after the change.

## Non-regression test (required before it ships)

Not decided. It must show both:

- Pass: a long dictation is not cut.
- Pass: continuous TV or music with no caller closes the conversation within the normal deadlines.

## History

- 25/11/2026: listed as evolution item 25 in the two-beam design (`docs/superpowers/specs/2026-11-26-two-beam-listening-design.md`, D6).
- 18/12/2026: own document (owner).
