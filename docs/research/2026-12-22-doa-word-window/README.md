# Wake direction window and release on a confirmed voice, 22/12/2026

Raw research and the first notes on the wake direction window and the release on a confirmed voice. Kept as found.

| File | Content |
|---|---|
| [community_field_reports.md](community_field_reports.md) | Field reports and project code on direction, beam lock and TV rejection for the XVF3800 and sibling chips, each source labelled. |
| [keyword_direction_literature.md](keyword_direction_literature.md) | Literature on the direction of the wake-word talker with a small array, and on steering a beam from it. |
| [spatial_tv_rejection.md](spatial_tv_rejection.md) | Literature on spatial rejection of TV and background speech without a TV reference. |
| [xmos_documentation.md](xmos_documentation.md) | XMOS and Seeed documentation and user reports on beamforming, DoA and beam selection of the XVF3800. |

The result for the current code is in [docs/how-it-works/direction-of-arrival.md](../../how-it-works/direction-of-arrival.md).

The 99 wake words are a test fixture with invented times (`satellite/program/fixtures/wake_polls.json`). The replay scripts of 22/12 are not in this repository. Derived numbers are on the VM in `/srv/nobackup/tmp-cache/doa/20261222/` (no audio, no transcripts).
