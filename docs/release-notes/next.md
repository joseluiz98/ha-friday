<!-- DRAFT opened 26/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     Then write the title, the intro and the summary again. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: a wake word threshold that does not move with noise (draft)

This release changes the wake word threshold only when the room data clearly point one way.

## Behaviour changes

- **She changes the wake word threshold only when the room data clearly point one way.** A move that is inside the noise of the nightly measure keeps the value, with no notice. (#123)

## Changes by area

- **Satellite program:** the wake word threshold changes only when the room data clearly point one way. (#123)
- **Server agent:** the nightly wake word measure says how firmly the data support the threshold that it proposes. (#123)

## Known limits

- The certainty rule of the wake word threshold was tested with invented room data. No morning in the house ran it yet. (#123)

## Promotion gate

- [ ] **The wake word threshold holds.** Read the morning of an alpha satellite after the first night with the new server. Pass: the line `wake_threshold` of the VM decision log has the shares in `support`, and the Pi applies a new value only when the shares on that side of its value add up to 0.9 or more (else its journal says that the difference is inside the noise).

## All changes

- fix(wake-word): change the threshold only when the room data clearly point one way (#123)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.2...vX.Y.Z
