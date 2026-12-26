# Equalizer on the satellite

**Status:** deferred (owner, 26/12/2026). Not in 1.0.0, and it does not stop 1.0.0. Wanted with the final speaker of the MK2.

## What it is

An equalizer in the audio output of the satellite. It works after the mix, so it changes music, her voice, alarms and announcements together.
The code of a simple one (bass, mid, treble) is there. No satellite has the audio plugin that it needs.

Music Assistant also has an equalizer for each player. It can correct the music today, but only the music.

| Sound | Music Assistant equalizer | Equalizer on the satellite |
|---|---|---|
| Music from Music Assistant | Yes | Yes |
| Her voice, alarms, timers, announcements | No | Yes |

## Why the final speaker needs it

- The speaker report of 20/12 recommends a small driver in a closed box. It is not bought yet.
- That driver needs a high-pass filter of 120 to 150 Hz on the Pi. The filter keeps low sounds away from the driver.
- Her voice and the alarms do not go through Music Assistant. Only a filter on the satellite covers all sounds.
- The report permits a bass increase of 3 dB at most. More bass makes distortion, and the echo cancellation cannot remove distortion.

## Proposed rule

1. A fixed high-pass filter for each speaker model, on the satellite. It is part of the audio files of the board, with no control on the screen.
2. The tone of the music in the Music Assistant equalizer, after a measurement in the room.
3. The controls bass, mid and treble only if 1 and 2 are not enough.

The owner did not decide this order yet.

## Test (required before it ships)

The first live test is in [SPIKE.md](../../agents/satellite/eq/SPIKE.md). It must run again on the MK2 with the final speaker.

- Pass: with all bands flat, the sound is the same as without the equalizer.
- Pass: 30 minutes of music with one conversation have no audio gap, and the equalizer uses less than 5 % of one core.
- Pass: the wake word and the first request work with music as before. The echo cancellation must get the filtered sound as its reference.
- Fail: an audio gap, more echo in her input, or a loss of sync between two satellites.

## History

- 29/10: the simple equalizer is in the spec of the integration (§4.3).
- 30/10: the code is ready, and the live test waits.
- 26/12: the owner takes it out of 1.0.0 and wants it for the music on the final speaker of the MK2.
