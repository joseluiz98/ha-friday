# Satellite Music Link Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (or subagent-driven-development).

**Goal:** a new satellite gets its own Music Assistant player linked, named, placed and exposed with no manual step.

**Architecture:** the satellite agent reports its MACs; a new integration module `music_link.py` matches them against
the MA client inside HA and keeps the satellite catalog's `player` right. Event driven plus a 10 min pass.

**Spec:** `docs/superpowers/specs/2026-11-29-satellite-music-link-design.md`

## Global Constraints
- Never a provisioning step; no failure here may reach onboarding or the rest of the integration.
- An available recorded player is never replaced or touched. The catalog is written only through
  `provisioning.write_registry` and only for an entry that already exists.
- English names in code, tests, commits. `python3 scripts/sweep.py` before pushing. Tests run with `scripts/test.sh`
  (`FRIDAY_TEST_DIR=ha-friday-musiclink`). No live MK2 changes.

## Review Focus
- Two triggers at once rename twice (`_2`): lock, tested in Task 2.
- MA integration internals change or MA absent: returns `no_ma`, tested in Task 2.
- Person renames the player entity: catalog follows, no second naming, tested in Task 2.
- Another satellite's player never matches (MAC based), tested in Task 2.
- Satellite offline while its player is dangling: nothing changes, tested in Task 2.

### Task 1: the agent reports its MACs
**Files:** `agents/satellite/friday_satellite_agent/provision.py`, `docs/protocol.md`,
`tests/agents/test_satellite_provision.py`
**Produces:** `interface_macs(sys_net: str = "/sys/class/net") -> list[str]` (lowercase, sorted; only interfaces with a
`device` entry; no all-zero); `provision_info` data gains `"macs": list[str]`.
- [ ] Failing test with a fake sys tree (eth0, wlan0 physical; lo, docker0 without `device`; one all-zero).
- [ ] Implement, inject into the provisioner as `macs: Callable[[], list[str]] = interface_macs`.
- [ ] Tests pass; commit.

### Task 2: `custom_components/friday/music_link.py`
**Files:** create it; modify `custom_components/friday/__init__.py` (call `music_link.async_setup(hass, entry)`);
create `tests/integration/test_music_link.py`.
**Consumes:** `provision_info["macs"]`; `provisioning.write_registry`, `provisioning.SATELLITES_JSON`,
`provisioning.satellite_id`.
**Produces:**
- `async_link(hass, entry, sat_id) -> str`: `no_registry | kept | no_ma | no_area | offline | no_macs | not_found |
  linked`.
- `async_follow_area(hass, sat_id) -> None`
- `async_player_renamed(hass, old, new) -> None`
- `async_link_all(hass, entry) -> None`, `async_setup(hass, entry) -> None` (satellite availability, friday device
  area change, MA media_player entity created/renamed, every 10 min; delayed 10 s after an entity is created).
- [ ] Failing tests: new satellite linked + renamed `media_player.friday_living_room` + device name + area + exposed;
  taken id gives `_2`; existing `friday_` id and user device name kept; valid player kept without asking the satellite;
  dangling/unavailable relinked; dangling with no candidate or offline unchanged; foreign MAC ignored; no MA / no area /
  old agent / unknown satellite; concurrent calls rename once; area follow; rename follow; notification once.
- [ ] Implement; tests pass; commit.

### Task 3: image name and docs
**Files:** `satellite/sendspin/sendspin-cli.conf` (remove `name =`), `docs/satellite-settings.md` (Music Assistant:
what is automatic, what stays manual).
- [ ] Edit, run image tests, commit.

### Task 4: full verification, review, PR
- [ ] `scripts/test-all.sh` green; secret sweep; push; PR with merge gate (next fresh satellite onboarding or relink).
- [ ] House (outside the repo): `/config/tools/friday_exposicao/classificar.py` accepts `media_player.friday_*`.
