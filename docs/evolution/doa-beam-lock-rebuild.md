# Beam lock and TV sector built again from the literature

**Status:** deferred (owner, 17/12). Not in v0.5.0.

## What it is

The beam lock and the TV sector of the MK2 ([direction-of-arrival.md](../how-it-works/direction-of-arrival.md)) differ from the literature.
The literature chooses the beam during each utterance. It does not lock one beam for a full request.
Amazon learns all sources from how often each beam wins. It tells media from people because media does not move.

Measured on the MK2 (04/12 to 17/12): 64% of wake words did not lock, and re-aims went to the TV or door sector.
The numbers are in [direction-of-arrival.md](../how-it-works/direction-of-arrival.md) §1 and §5.
The analysis of each source is in [docs/research/2026-12-17-doa-beam-lock-review/](../research/2026-12-17-doa-beam-lock-review/README.md).

## Proposed rule

Not decided. Open points:

- Choose the beam for each utterance, or keep one lock for the request.
- Compare the TV direction learning (and PR #66, `feat/tv-learn-traceability`) with the literature.
- A lock on the listen direction (θL) when there are too few readings. The work is on branch `feat/doa-lock-fallback`
  (owner, 17/12). Measured risk: it acts on about 46% of wake words, with a target a median of 39° from the caller.
- Re-aim or release during the request. If it is added:
  - release to factory auto-select (not re-aim);
  - require 5 or more polls over 1 s or more while the Pi detects speech;
  - use it only with a TV direction.

## Non-regression test (required before it ships)

Not decided. The `poll_log` of `wake_direction` and `two_beam_reaim` (since 17/12) gives the data for a replay.

## History

- 17/12: the review of the beam lock against the literature. The owner deferred the rebuild and kept the θL lock out of v0.5.0.
