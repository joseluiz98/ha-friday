# Fixed roles for the XVF3800 channels

**Status:** deferred (owner, 18/12/2026). It waits for the MK2 result of the [AGC linearity test](agc-linearity-test.md). Not in v0.5.0.

## What it is

The XVF3800 (MK2) sends two channels. Channel 0 has the AGC and goes to the model in most of a conversation ([which channel goes when](../how-it-works/direction-of-arrival.md#22-channel-of-the-conversation-audio)).
Channel 1 (the ASR output) has no AGC, by the XMOS documentation. The Pi uses it for the wake word, the speech detector and the voice level.
The idea (owner, 16/12) gives each channel one fixed role:

- channel 0: only the audio to the model;
- channel 1: the voice check (ECAPA), the room level and the TV level;
- the AGC gain and the energy of each beam as values the Pi reads, to compare satellites.

## What exists today

- Capture at 48 kHz with 2 channels.
- The TV direction and the listening beam ([direction-of-arrival.md](../how-it-works/direction-of-arrival.md)).
- The level of the other beam (`offbeam_db`) in the turn logs.

## Proposed rule

Not decided. Open points:

1. Is channel 1 linear on the firmware of the MK2? The AGC test answers this.
2. Which channel the voice check must use. A change needs the voice check numbers again on that channel.
3. Can the Pi read the AGC gain and the beam energy at each turn with no cost for the capture?

## Test (required before it ships)

Not decided. It must include the voice check accept tables on the new channel, against the tables of v0.5.0.

## History

- 16/12: idea from the owner.
- 18/12: deferred until the MK2 AGC result (owner).
