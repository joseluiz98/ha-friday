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
anti-goals (plan 2026-10-29, Task 20 Step 4). The test is in [final-test-1.0.0.md](final-test-1.0.0.md). The names to change
before it are in [names-before-1.0.0.md](evolution/names-before-1.0.0.md). From then on the 1.0.0+ table applies strictly.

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

## Pinned versions

Once for each release, run `python3 scripts/refresh_locks.py` (it needs `uv`; `--check` only prints the changes). It moves
the libraries of the satellite, voice gateway and server agent lock files to versions from PyPI that are 7 days old.
It does not move the pins that only a person changes: Dependabot proposes them, and also the pins of `server/aec` and
`server/asr`. When the script says that a new library is needed, add it to the lock and run it again. Then run the
tests.

A release build of the server image also upgrades its Debian packages.

## Heavy release

A release whose diff touches `server/image/`, `voice_gateway/requirements.lock`, `voice_gateway/requirements-ota.txt`
or the OpenClaw pin changes the server container in a way that cannot be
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

## Every PR and the next release

Every merged PR is a candidate for the next release, but no PR is required to choose or bump the release version.
The notes of the next release are written as the changes arrive (owner, 24/12):

- **Each PR that changes the product adds its text to `docs/release-notes/next.md`**, in the sections above, with
  `(#N)`. It does not choose a version: the title stays `X.Y.Z` and the draft comment stays. When the file does not
  exist (the first PR after a release), the PR creates it. The description of the PR does not repeat this text. A PR
  with nothing for the notes writes `No release note: <reason>` in its description.
  Until the number is chosen, a PR that removes a name names it under `## Breaking changes` there, and
  `scripts/public_surface.py` accepts it.
- **The last PR of the release gives the number.** It chooses the version from all the changes in the file, bumps
  `custom_components/friday/manifest.json`, renames `next.md` to `vX.Y.Z.md`, replaces each `X.Y.Z`, removes the draft
  comment and the `(draft)` mark, and checks `All changes` against `gh pr list --state merged`.
- The tag comes after that PR, with the owner's OK.
