# Delete the old setting names from the satellite file

**Status:** decided (spec 26/12/2026). Planned for a release after `0.6.0`. Not in `0.6.0`.

## What it is

The satellite writes each renamed setting two times in `config.json`: under the English name and under the old name.
The rule is in [satellite-settings.md](../satellite-settings.md#names-of-the-pi-keys-english-and-old).
A later release stops writing the old names.

It waits for this reason: a release before `0.6.0` knows only the old names.
No rollback must be able to reach such a release when the old names go.

## Proposed rule

1. Delete the old names only when no satellite can go back to a release before `0.6.0`.
2. That program writes only the English names.
3. It must still read an old name first, before the English name.
   Reason: a program before `0.6.0` changes only the old name. A satellite can go from it directly to that release.
   Without this rule, that satellite gets older values. The port password also has only its old name in the file.

## Rollback test (required before it ships)

Do the test on the alpha satellite.

1. Change the threshold, mute, do not disturb, the room and the volume.
2. Update the satellite to the release that deletes the old names.
3. Go back to the last release. Change the threshold and mute there. Then update again.

- Pass: after each step, each of the five settings has the last value that you gave it.
- Fail: a setting goes back to its default, or gets an older value.

## History

- 26/12: the spec decided that a later release deletes the old names.
- 27/12: this document.
