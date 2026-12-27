<!-- DRAFT opened 26/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     Then write the title, the intro and the summary again. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: satellites that listen with less processor time and memory (draft)

The satellites with a Raspberry Pi 3 use less processor time to listen. The wake word threshold changes only when the room data
clearly point one way.

## Behaviour changes

- **She changes the wake word threshold only when the room data clearly point one way.** A move that is inside the noise of the nightly measure keeps the value, with no notice. (#123)
- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. The gain and the level of the audio also run in numpy on the Pi, with the same bytes. (#127, #128)

## Changes by area

- **Satellite program:** the wake word threshold changes only when the room data clearly point one way. (#123)
- **Server agent:** the nightly wake word measure says how firmly the data support the threshold that it proposes. (#123)
- **Satellite program:** the wake word models run in LiteRT. (#127)
- **Satellite program:** gain and level of the audio in numpy. (#128)

## Known limits

- The certainty rule of the wake word threshold was tested with invented room data. No morning in the house ran it yet. (#123)
- The MK2 has two listening processes. It was not measured with this change.

## Promotion gate

- [ ] **The wake word threshold holds.** Read the morning of an alpha satellite after the first night with the new server. Pass: the line `wake_threshold` of the VM decision log has the shares in `support`, and the Pi applies a new value only when the shares on that side of its value add up to 0.9 or more (else its journal says that the difference is inside the noise).
- [ ] **The feature models run in LiteRT.** Pass: the satellite log has `{"wake_engine": "litert"}` after each start, no line `{"wake_engine": "onnx"}` in the 48 h, no `overrun` line in the same log, and the wake word answers as before in the same rooms. A satellite with a listening beam has two listening processes: both must print `litert`.

## All changes

- fix(wake-word): change the threshold only when the room data clearly point one way (#123)
- feat(satellite): the feature models of the wake word run in LiteRT (#127)
- perf(satellite): gain and level of the audio in numpy (#128)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.2...vX.Y.Z
