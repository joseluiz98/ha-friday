<!-- DRAFT. The version is not decided: the release owner chooses it from all merged changes (docs/releasing.md),
     renames this file to vX.Y.Z.md and replaces each X.Y.Z. Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the satellite listens with less processor time (draft)

The satellites with a Raspberry Pi 3 use less processor time for the wake word.

## Behaviour changes

- **The wake word runs its feature models in LiteRT on the satellites.** The decision of the wake word does not change. If LiteRT cannot load or gives other numbers, the satellite keeps the old way, and it prints one line. (feature models, branch `feat/litert-feature-models`)

## House side

None.
