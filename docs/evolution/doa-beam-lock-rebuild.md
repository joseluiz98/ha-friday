# Beam lock and TV sector built again from the literature

**Status:** deferred (owner, 17/12). Not in v0.5.0.
Two parts are in the code since 22/12: the word window and the release ([direction-of-arrival.md](../how-it-works/direction-of-arrival.md) §1 and §5).

## What it is

The beam lock and the TV sector of the MK2 ([direction-of-arrival.md](../how-it-works/direction-of-arrival.md)) differ from the literature.
The literature chooses the beam during each utterance. It does not lock one beam for a full request.
Amazon learns all sources from how often each beam wins. It tells media from people because media does not move.

Measured on the MK2 (04/12 to 17/12): 64% of wake words did not lock, and re-aims went to the TV or door sector.
Those numbers are for the rule before 22/12. The rule of today is in [direction-of-arrival.md](../how-it-works/direction-of-arrival.md).
The analysis of each source is in [docs/research/2026-12-17-doa-beam-lock-review/](../research/2026-12-17-doa-beam-lock-review/README.md).
The research of 22/12 is in [docs/research/2026-12-22-doa-word-window/](../research/2026-12-22-doa-word-window/README.md).

## Proposed rule

Not decided. Open points:

- Choose the beam for each utterance, or keep one lock for the request. Today one lock stays for the conversation, and the satellite releases it when the caller moves (direction §5).
- Compare the TV direction learning (and PR #66, `feat/tv-learn-traceability`) with the literature.
- A lock on the listen direction (θL) when there are too few readings. The work is on branch `feat/doa-lock-fallback`
  (owner, 17/12). Measured risk (with the rule before 22/12): it acts on about 46% of wake words, with a target a median of 39° from the caller.
- **Re-aim on a confirmed voice (not built).** The satellite releases the beam. It does not move the beam to the new place of the caller.
  The `turn_direction` line gives the data to decide it later. Risk: a wrong re-aim locks on the TV.
- **Second fixed beam at idle (not built).** In sample, the coverage within 45° goes from 54% to 93% of the wake words.
  The spec's approach table (22/12) gives no period or data set for these numbers.
  It is the next step, after seven days of directions from the word window. It needs a 10 min bench with the owner in the room.
  The board selects between the beams, and no one has measured how it selects with a TV on.

## Non-regression test (required before it ships)

Not decided for the deferred parts. The `poll_log` of `wake_direction` and `two_beam_reaim` gives the data for a replay.
The alpha test of direction §9, item 2 tests the two parts in the code.

## History

- 17/12: the review of the beam lock against the literature. The owner deferred the rebuild and kept the θL lock out of v0.5.0.
- 22/12: branch `docs/doa-word-window` adds the word window and the release on a confirmed voice. It removes the re-aim after her answer.
  The re-aim on a confirmed voice and the second fixed beam stay open.
