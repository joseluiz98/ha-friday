# Versioning and releases

F.R.I.D.A.Y. follows [Semantic Versioning 2.0.0](https://semver.org/). One version covers the whole repository:
the Home Assistant integration, the satellite program, agents and image, and the server services move together,
because OTA updates them in sync.

## The public API

SemVer needs a public API to decide what is breaking. Here it is **what the owner has to do by hand after an update**:

- re-flash an SD card or re-provision a device;
- change a configuration (Home Assistant, `config.json`, `local.env`) for things to keep working;
- lose a setting or a stored value;
- lose an entity, service or event, **whether or not anything uses it today** (a rename counts as a removal);
- lose or rename a voice tool that a taught routine uses (routines are stored with the tool's name);
- an `UPDATE_PROTOCOL` change that leaves devices on older stable releases unable to update
  (see `COMPAT_STABLE_RELEASES` in `agents/common/friday_agent_core/ota/constants.py`).

The version number does not replace the compatibility contracts that already exist. `UPDATE_PROTOCOL`, the numbered
satellite migrations (`satellite/migrations/NNNN_*.sh`) and the agent protocol (`docs/protocol.md`) keep their own
numbers. The release version only says what the owner can expect.

**Not breaking, but never silent:**

- **A behaviour change** that needs nothing from the owner stays a PATCH and is listed under `## Behaviour changes`.
- **A step the maintainer does in the house** outside the release (a package, a brain fact, a one-time script) does
  not bump the number and is listed under `## House side`. If the owner has to do it, it is breaking.

`scripts/public_surface.py` enforces what can be read from the sources (the CI `release-notes` job on each PR,
and `scripts/test-all.sh`). It does not see names built at run time, behaviour changes or house steps: those are the
author's and the reviewer's check on every PR.

## Which number to bump

From 1.0.0 on:

| Bump | When |
|---|---|
| MAJOR | anything from the public API list above |
| MINOR | a new capability: entity, setting, service, supported hardware, or a migration that runs on its own |
| PATCH | fixes only, with no new entity or setting |

Before 1.0.0 (now), the leftmost non-zero number takes the major's role, like Cargo:

| Bump | When |
|---|---|
| `0.MINOR` | a breaking change (from the list above) |
| `0.x.PATCH` | everything else: new capabilities and fixes |

1.0.0 is a milestone, not a date: it ships after the owner's final test of the integration against its three
anti-goals (plan 2026-10-29, Task 20 Step 4). From then on the 1.0.0+ table applies strictly.

## Tags and channels

- Tags are exactly `vMAJOR.MINOR.PATCH` (regex `^v\d+\.\d+\.\d+$`). The OTA code ignores anything else, so a tag
  without the `v` or with a suffix is never installed.
- **No SemVer pre-release suffix** (`-alpha.1`, `-rc.1`). The channel comes from the GitHub release flag:
  a pre-release goes to the alpha channel, and the **same tag** is promoted to stable after the alpha soak
  (`SOAK_S`, 48 h) or by hand on GitHub. A suffix would force a second tag on promotion and lose the soak record,
  which is kept per tag.
- `custom_components/friday/manifest.json` carries the same version without the `v`. CI fails on a tag push whose
  name does not match it (`tests/test_versioning.py`), and a red check run keeps OTA from offering that release.
- Merge and tag only after the owner's OK.

## Release notes

Release notes follow the Home Assistant style, in this order:

1. **Breaking changes**: what the owner must do, step by step. Always present when the major (or `0.MINOR`)
   is bumped; omitted otherwise.
2. **Behaviour changes**: what acts differently with nothing to do. Always present; "None." when empty.
3. **New features**.
4. **Fixes**.
5. **House side**: steps done by the maintainer outside the release. Always present; "None." when empty.
6. **Promotion gate (stable)**, on a pre-release: what has to be proven in alpha before promotion.

## Heavy release

A release whose diff touches `server/image/` or the OpenClaw pin changes the server container in a way that cannot be
undone without the snapshot. Before publishing it as a pre-release:

- `binary_sensor.friday_server_snapshot_ready` (**Snapshot available**) must be on (for the first release that carries the sensor, read `hasFeature` and the token's permissions on the Proxmox host instead), and
- the last `vzdump` of the VM must be less than 26 h old.

The release's Promotion gate lists both. The server agent also holds a container update by itself when the Proxmox host says the
snapshot is not ready. It does not hold it when the host does not answer, and it does not look at the diff. It is the
last line of defence, not the check.

## Why not CalVer

Home Assistant uses CalVer (`YYYY.M.PATCH`) because it ships on a monthly train with a beta week and a six-month
deprecation policy; its release notes carry the breaking-change information that the number does not. This project
ships continuously (ten releases in four days in November 2026) and the owner's question about any update is "do I
have to do something?", which the SemVer major answers. The OTA regex would accept a CalVer tag, so a switch stays
possible later; the opposite is not (2026 is greater than any major this project will reach).

## Every PR belongs to the next release

By construction, every PR merged into `master` ships in the next release. Therefore:

- The **first PR after a tag** opens the next version: it bumps `custom_components/friday/manifest.json` to that
  version (following the table above) and creates `docs/release-notes/vX.Y.Z.md`.
- **Every later PR** for that version updates the same notes file with its delta: its line under New features or
  Fixes, its line under Changes by area, its Promotion gate item if any, its entry in All changes, always ending with
  its own `(#N)`. A PR that changes behaviour without touching the notes is not ready to merge.
- CI enforces the file's presence: a PR that changes anything outside `docs/`, `tests/` and `.github/` fails the
  `release-notes` job unless `docs/release-notes/v<manifest version>.md` is in its diff.
- A change that turns out to need a bigger bump (for example a breaking change in a patch release) edits the
  manifest and the notes' title in that PR; it never opens a second notes file for the same unpublished version.
- The release commit only publishes: it removes the draft comment and `(draft)` marks, checks `All changes` against
  `gh pr list --state merged`, and tags.
