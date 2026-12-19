# Rehearsal of learned voices with the owner's history

**Status:** deferred (owner, 15/12/2026). Not in v0.5.0. Run it after some days of v0.5.0.

## What it is

Learned voices (AutoVoice Learning, [voice document §4.2](../how-it-works/voice-turns-and-identity.md#42-learned-voices)) make a profile from a voice with no guided enrolment.
This rehearsal runs the real learning code on all the history of the MK2, one day at a time.
It acts as if the owner had no enrolment.
It runs on the VM, with no cost and no Pi.

## Proposed rehearsal

Five runs:

1. Quiet windows only.
2. Quiet windows and artificial room noise.
3. Quiet and moderate windows, with a weight by quality.
4. All windows with the TV on (worst case).
5. Start from the guided enrolment.

Measure by sound band (quiet, moderate, TV, music):

- the day the voice is learned, and the day of the notice to enrol;
- one profile or many for the same person;
- a group that comes from the TV or from another person;
- the share of the owner's speech that the gate accepts, and the share of TV that it accepts, along the days;
- a correct merge when the guided enrolment comes.

## Test (required before it ships)

It is a measurement, not a change. It decides if the learned-voice values of v0.5.0 stay.
Growth of learned voices is a separate idea: [learned-voice-growth.md](learned-voice-growth.md).

## History

- 15/12: taken out of Task 13 (owner). To run at a later time.
- 18/12: deferred to a later session (owner).
