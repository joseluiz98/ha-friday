# Linearity test of the voice level (AGC)

**Status:** in progress (owner, 18/12/2026). MK1 measured. MK2 must run again. Not in v0.5.0.

## What it is

Arbitration selects the satellite with the loudest voice level (`voice_dbfs`).
This is correct only if the capture chain has no automatic gain (AGC).
The rule, the validity limits and the decision table are in [satellite-arbitration.md, Open item 1](../how-it-works/satellite-arbitration.md#5-open-items).
This document holds the method with no paid model and the results.

## Method with no paid model (owner, 18/12)

The owner asked for a test with no Gemini cost. Thus the test does not open conversations.

1. Stop the voice program of the satellite. Record on the Pi with `arecord` (the format of the program).
2. Play the test signal from a phone, with all sound effects off. Do not move the phone during the run.
   The test signal starts with 8 s of silence. Then it plays 6 pairs.
   Each pair: 2 s of a recorded F.R.I.D.A.Y. phrase, 4 s of silence, the same 2 s at −6 dB, 4 s of silence.
3. Start the voice program again. Copy the recording to the VM and delete it on the Pi.
4. Calculate the levels with `agc_analysis.py`. It uses 50 ms RMS frames and the median of the 6 windows of each version.
   The room level comes from the first silence.

The test compares a microphone with itself. Thus the distance and the hardware of each satellite do not change the gap.
Distance changes only the level above the room. Put the phone nearer if the run is not valid.

## Results

| Satellite | Date | Gap | −6 dB above room | Valid | Result |
|---|---|---|---|---|---|
| MK1 (Jabra Speak 410), phone at maximum volume | 18/12 | 2.5 dB | 14.5 dB | Yes | AGC |
| MK1, phone at 50 % volume | 18/12 | 2.5 dB | 18.2 dB | Yes | AGC (same result) |
| MK2 (XMOS XVF3800), channel 1, phone at 50 % volume, about 2 m | 18/12 | 3.1 dB | 7.5 dB | No | Not decided |

- MK2: the −6 dB copy was less than 10 dB above the room. A sound truck in the street spoiled the last pair. The first 5 pairs give the gap.
- MK2 channel 0 (with AGC, not used for the voice level) gave about 5.3 dB. Thus the phone does not compress its output.
- The same phone at the same volume reached MK2 channel 1 about 8 dB weaker than the MK1.

## Next step

1. Run the MK2 again: the phone at about 50 cm, 50 % volume, a quiet street.
   The phone plays the test signal from the VM folder below. Put a copy in the Home Assistant `www` folder for the run, and delete it after.
2. Apply the decision table of [Open item 1](../how-it-works/satellite-arbitration.md#5-open-items). The MK1 already fails. Thus the result is AGC or mixed. In both cases the table gives the wake word score as the main rule. The owner decides the change.
3. Write the final result in Open item 1 and in §3 of that page. Move this document to the design history.

## Raw data

On the VM, in `/srv/nobackup/agc-linearity-20261218/` (not in the backup):
the test signal, the three recordings, `SHA256SUMS`, `agc_analysis.py` and `RESULTS.md` (all numbers).
The recordings hold room sound only from the test. They do not go into this repository.

## History

- 16/11: the test was a merge gate of arbitration. Arbitration shipped in v0.3.7 without it.
- 18/12: the owner asked for a test with no paid model. MK1 measured twice. The MK2 run was not valid.
