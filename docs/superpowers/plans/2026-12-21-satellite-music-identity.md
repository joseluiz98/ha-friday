# Satellite Music Identity and Settings Restore: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each satellite keeps the same Music Assistant (MA) player for good, and gets its settings back if that player is ever created again.

**Architecture:** The satellite writes a fixed `id` (a MAC) in `/etc/sendspin-cli.conf`: a migration for the satellites in use, the first boot for new ones. In the Home Assistant (HA) integration, `music_link.py` finds the player by the MAC in its device identifiers, and a new module `music_settings.py` copies and restores the player settings through the MA client that HA already has.

**Tech Stack:** bash (migration), Python 3.13 with unittest (satellite), Python 3.14 with pytest-homeassistant-custom-component (integration), music-assistant-client 1.8.1, MA 2.11.1.

**Spec:** `docs/superpowers/specs/2026-12-21-satellite-music-identity-design.md`

## Global Constraints

- Work in the worktree `/homeassistant/dev/ha-friday-wt-musicid`, branch `feat/satellite-music-identity`. Nothing is edited in production. Merge and tag only after the owner's OK.
- Every wake word, room and satellite gets the same treatment: no satellite id, MAC or room name in the code.
- Code, comments, commits and docs in English. End each commit message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Settings copied, exact MA keys: `name`, `icon`, `volume_control`, `mute_control`, `min_volume`, `max_volume`. `name` is a root field of the config; the others are in `values`.
- Never write a setting to a player that is still the same one (same MA player id) unless a restore of that value is pending.
- No failure may leave the music modules. Nothing here is a provisioning step.
- Never print tokens, and never read `/share/friday/satellites.json` directly (use `sh /share/friday/sat_info.sh`).
- Integration tests run on the VM: `FRIDAY_TEST_DIR=ha-friday-musicid bash scripts/test.sh <pytest args>`. Satellite tests run here: `cd satellite/program && python3 -m unittest -q <module>`.

## Review Focus

1. MA is starting and the volume control is not loaded yet: the copy must keep the owner's volume control (Task 5).
2. MA goes away in the middle of a restore: the values not written stay pending, also after an HA restart (Task 5).
3. `player` in the catalog points by hand to the TV: its settings are never copied nor written (Task 6).
4. The cable interface shows up some seconds after the first boot starts: the first boot waits for it (Task 3).
5. The owner cleaned the MA settings of a player on purpose: the old value does not come back (Task 5).

## File Structure

| File | Responsibility |
|---|---|
| `satellite/migrations/0010_music_id.sh` (new) | fixes the id of satellites in use, removes the old `name` |
| `satellite/program/firstboot.py`, `friday-firstboot.service` | fixes the id of a new satellite, before the player starts |
| `satellite/sendspin/sendspin-cli.conf`, `satellite/image/verify_image.sh`, `satellite/image/README.md` | template without `id`/`name`, image check |
| `custom_components/friday/music_settings.py` (new) | copy, restore and store of the player settings; no HA registry logic |
| `custom_components/friday/music_link.py` | finds the player; calls `music_settings`; notices |
| tests: `tests/agents/test_migration_0010.py`, `satellite/program/test_firstboot.py`, `tests/integration/test_music_settings.py`, `tests/integration/test_music_link.py` | |

---

### Task 1: House cleanup and probe (controller only, not a subagent)

Runs before any code, on the live house. The owner approved the deletion on 21/12.

**Files:** Create, then remove: `/config/pyscript/tmp_music_probe.py` (not in the repo).

- [ ] **Step 1: Read.** A temporary pyscript service with `supports_response="only"` that takes `hass.config_entries.async_loaded_entries("music_assistant")[0].runtime_data.mass` (`lg_ac_som.py` shows how `hass` is reached). For each player with model `sendspin-cli` it returns `player_id`, `available`, `device_info.identifiers`, `output_protocols` (id, domain), and from `await mass.send_command("config/players/get", player_id=...)` the `name` and the six keys with `value` and `default_value`. No other field is returned.
- [ ] **Step 2: Check the premise of Task 4.** Expected: `output_protocol_id == "native"` on the available players and a `mac_address` identifier equal to a MAC of the satellite. If `output_protocol_id` is a MAC, the spec's "Regression" paragraph is wrong: correct the spec and keep Task 4 (it accepts both shapes). If there is no `mac_address` identifier, stop and tell the owner.
- [ ] **Step 3: Save** the output to `docs/superpowers/sdd/2026-12-21-satellite-music-identity/players-before.json` in `/config` (not in the repo: it has MACs).
- [ ] **Step 4: Copy.** For each key that has an own value on `up46a291bf` and the default on `upda90172e`: `config/players/save` with `values={key: value}` on `upda90172e`. Its name must be `F.R.I.D.A.Y. Living Room`. If both have different own values, ask the owner. Read again and compare.
- [ ] **Step 5: Delete the dead ones.** A player is deleted only if all are true: model `sendspin-cli`, not available, its MAC is of MK1 or MK2, and it is not the `player` of any satellite in `sat_info.sh`. Expected list: only `up46a291bf`. Any other id: ask first. Command: `config/players/remove`.
- [ ] **Step 6: Verify.** `media_player.friday_living_room_2` is gone from HA, `media_player.friday_living_room` is available with the right name, and the catalog still points to it. Delete the probe file and check that the service is gone.

---

### Task 2: Migration 0010 fixes the id of the satellites in use

**Files:**
- Create: `satellite/migrations/0010_music_id.sh` (mode 0755)
- Test: `tests/agents/test_migration_0010.py`

**Interfaces:** Produces: a line `id = <mac, lowercase, with colons>` in `$R/etc/sendspin-cli.conf`, `R=${FRIDAY_OTA_ROOT:-}`.

- [ ] **Step 1: Write the failing tests.** Follow `tests/agents/test_migration_0009.py`. A fake `ip` in a temporary `bin` placed first in `PATH` prints the given lines; the MACs are files under `$R/sys/class/net/<if>/address`.

```python
CABLE, WIFI = (":".join(["02", "00", "5e", "00", "00", last]) for last in ("01", "02"))  # a literal MAC fails the sweep
ETH = "2: eth0    inet 192.0.2.25/24 brd 192.0.2.255 scope global dynamic eth0"
WLAN = "3: wlan0    inet 192.0.2.34/24 brd 192.0.2.255 scope global dynamic wlan0"
OLD = "# comment\nname = Escritório\nbuffer-ms = 200\noutput = music_vol\n"

def test_cable_and_wifi_uses_the_first_interface(...):   # ip prints ETH, WLAN
    assert conf == f"# comment\nbuffer-ms = 200\noutput = music_vol\nid = {CABLE}\n"
def test_wifi_only(...):                                 # ip prints WLAN
    assert f"id = {WIFI}\n" in conf and "name =" not in conf
def test_an_existing_id_is_kept(...):                    # OLD + "id = custom\n"
    assert conf.count("id =") == 1 and "id = custom" in conf and "name =" not in conf
def test_running_twice_changes_nothing(...): assert first == second
def test_a_name_given_by_a_person_is_kept(...):          # "name = Jukebox"
    assert "name = Jukebox" in conf
def test_no_player_installed_is_ok(...):                 # no conf file
    assert r.returncode == 0 and not conf_path.exists()
def test_no_active_interface_fails_and_touches_nothing(...):
    assert r.returncode != 0 and conf == OLD
def test_uppercase_mac_is_written_in_lowercase(...)
def test_file_mode_is_0644_and_no_restart_under_a_test_root(...): assert '[ -z "$R" ]' in MIG.read_text()
```

- [ ] **Step 2:** Run `FRIDAY_TEST_DIR=ha-friday-musicid bash scripts/test.sh tests/agents/test_migration_0010.py`. Expected: FAIL (file missing).
- [ ] **Step 3: Implement.** Interface = the first field `<if>` of `ip -o addr show up scope global` (kernel order: the same choice sendspin-cpp makes). Remove only the exact line `name = Escritório`. Write to `.new`, `chmod 0644`, `mv -f`. With an existing `id`, no interface is needed. On the real system only (`[ -z "$R" ]`): `systemctl try-restart sendspin-cli`, never failing the migration. The header comment tells why (spec, two lines).
- [ ] **Step 4:** Same command. Expected: PASS. Run also `bash -n satellite/migrations/0010_music_id.sh`.
- [ ] **Step 5:** Commit `feat(satellite): migration 0010 fixes the music player id`.

---

### Task 3: A new satellite fixes its id on the first boot

**Files:**
- Modify: `satellite/program/firstboot.py`, `satellite/program/friday-firstboot.service`, `satellite/sendspin/sendspin-cli.conf`, `satellite/image/verify_image.sh`, `satellite/image/README.md`
- Test: `satellite/program/test_firstboot.py`

**Interfaces:** Produces: `fixar_id_musica(root: str, espera_s: float = 15, dormir=time.sleep) -> str | None` (returns the MAC written, or None when nothing was written). `run()` calls it before it writes `.firstboot-done` and adds `"music_id"` to `created` when it is not None. `run()` gets a new last parameter `dormir=time.sleep`, passed on.

- [ ] **Step 1: Write the failing tests** (class `TestIdMusica`, files under the temporary root):

```python
def test_usa_o_mac_do_cabo_mesmo_sem_cabo(self):      # eth0 and wlan0 addresses present
    self.assertIn(f"id = {CABO}\n", self.conf())
def test_espera_a_placa_de_cabo_aparecer(self):       # `dormir` creates eth0 on its 3rd call
    self.assertIn(f"id = {CABO}\n", self.conf())
def test_sem_placa_de_cabo_usa_o_wifi_depois_da_espera(self):  # only wlan0; sum of `dormir` calls >= 15
    self.assertIn(f"id = {WIFI}\n", self.conf())
def test_id_existente_fica(self)                      # returns None, file unchanged
def test_sem_player_instalado_nao_espera_nem_falha(self)  # no conf: returns None, `dormir` never called
def test_sem_nenhuma_placa_o_primeiro_boot_termina(self)  # .firstboot-done exists, conf unchanged
def test_mac_de_zeros_nao_serve(self)
def test_unidade_roda_antes_do_player(self):
    self.assertRegex(service_text, r"(?m)^Before=.*sendspin-cli\.service")
```

- [ ] **Step 2:** `cd satellite/program && python3 -m unittest -q test_firstboot`. Expected: FAIL. The existing tests must pass a `dormir` that does not sleep.
- [ ] **Step 3: Implement.** Poll `sys/class/net/eth0/address` every 0.5 s. Append the `id` line; keep mode 0644. An `OSError` prints one line and never stops the first boot. Add `sendspin-cli.service` to `Before=`.
- [ ] **Step 4: Template and image check.** In `sendspin-cli.conf` replace the three `No name` / `TODO` lines by a comment: no `id` here (migration 0010 or the first boot writes it), no `name` here (HA names the player after the room). In `verify_image.sh`, "files" group, when `/etc/sendspin-cli.conf` exists: `bad` if a line matches `^name *=` or `^id *=`; and `bad` if the first boot unit has no `Before=.*sendspin-cli.service`. In the README "O que validar depois de gravar", add one line: `/etc/sendspin-cli.conf` has `id = <MAC da placa de cabo>`.
- [ ] **Step 5:** Run the unittest again, `bash -n satellite/image/verify_image.sh`, and the image tests (`cd satellite/image && python3 -m unittest -q tests.test_payload_check tests.test_make_manifest tests.test_vault_payload tests.test_build_download`). Expected: OK.
- [ ] **Step 6:** Commit `feat(satellite): the first boot fixes the music player id`.

---

### Task 4: Find the player on MA 2.11

**Files:** Modify `custom_components/friday/music_link.py` (`_matching_player_ids`, module docstring); Test `tests/integration/test_music_link.py`

**Interfaces:** Produces: `_mass(hass) -> client | None` (the `runtime_data.mass` of the first loaded MA entry; None on `AttributeError`). `_matching_player_ids(hass, macs)` keeps its signature.

- [ ] **Step 1: Failing tests.** `ma_player(player_id, mac, native=True)` builds the 2.11 shape: `output_protocol_id="native"`, `protocol_domain="sendspin"`, `device_info=SimpleNamespace(identifiers={"mac_address": mac.upper()})`. With `native=False` it builds the old shape: the MAC as output id and `identifiers={}`. All existing tests now use the 2.11 shape. Add:

```python
async def test_the_old_music_assistant_shape_still_links(hass, house): ... == "linked"
async def test_a_player_of_another_provider_with_the_same_mac_is_ignored(hass, house):
    # protocol_domain="airplay", identifiers with CABLE
    assert await link(hass, house) == "not_found"
async def test_a_player_without_device_info_does_not_hide_the_others(hass, house): ... == "linked"
```

- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-musicid bash scripts/test.sh tests/integration/test_music_link.py`. Expected: FAIL with `not_found`.
- [ ] **Step 3: Implement.** A player matches when it has a `sendspin` output **and** (its `mac_address` identifier or that output id) is in `macs`.
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5:** Commit `fix(integration): find the satellite player on Music Assistant 2.11`.

---

### Task 5: Copy and restore the settings (`music_settings.py`)

**Files:** Create `custom_components/friday/music_settings.py`; Test `tests/integration/test_music_settings.py`

**Interfaces:** Produces:

```python
VALUE_KEYS = ("icon", "volume_control", "mute_control", "min_volume", "max_volume")
STORE_KEY = "friday.music_settings"   # Store version 1

@dataclass(frozen=True)
class SyncResult:
    restored: tuple[str, ...] = ()   # keys applied in this call
    pending: tuple[str, ...] = ()    # keys still to apply
    has_volume_control: bool = False # the player has an own volume control now

def own_values(config: dict) -> dict          # {"name": ..., "icon": ...}: only what differs from the default
async def async_sync(hass, mass, sat_id: str, player_id: str, room: str, known_ids: set[str],
                     *, person_changed: bool = False) -> SyncResult
async def async_name_if_unnamed(mass, player_id: str, name: str) -> bool
```

Stored record, by satellite id: `{"player_id": str, "room": str, "values": {key: value}, "pending": [key, ...]}`.

MA calls: `await mass.send_command("config/players/get", player_id=...)` and `("config/players/save", player_id=..., values={key: value})`. Both return the config as a dict: `{"name": str | None, "values": {key: {"value": ..., "default_value": ...}}}`.

Rules of `async_sync`, in order:
1. No record: look for a record of a satellite that is not in `known_ids`, with the same `room`. If found, take it over under `sat_id`: delete the old one, and in `volume_control`/`mute_control` replace the old satellite id by the new one (`-` written as `_`, as in entity ids). If not found, save `own_values` and return.
2. The record has another `player_id`: set the new id and `pending = all keys of values`, and **save the store before any write to MA**.
3. For each pending key: if the player already has an own value, the owner's value wins and the key leaves `pending`. Else save it alone. It is restored only if the returned config shows that value. An exception or another value: it stays pending, one log line (`info`), go on with the next key.
4. Update `values` from `own_values`, never for a pending key. Without `person_changed`, a key absent from the player stays in the copy. With `person_changed`, it leaves the copy.
5. Save the store only when the record changed.

- [ ] **Step 1: Failing tests.** `FakeMass`: holds configs by player id, records `saves`, has `refuse: set[str]` (raises) and `ignore: set[str]` (accepts but does not keep). `hass_storage` checks the file.

```python
async def test_first_sync_copies_only_own_values      # default icon absent from the record; no save to MA
async def test_same_player_is_never_written           # MA value changed: record follows, saves == []
async def test_new_player_gets_the_settings           # restored == all keys; one save call for each key
async def test_a_value_the_owner_set_on_the_new_player_wins
async def test_a_refused_value_stays_pending_and_the_others_go_on   # refuse={"volume_control"}
    # then refuse.clear() and a second sync: restored == ("volume_control",), pending == ()
async def test_a_value_accepted_but_not_kept_stays_pending          # ignore={"volume_control"}
async def test_pending_survives_a_home_assistant_restart            # new Store read, same file
async def test_ma_going_away_in_the_middle_loses_nothing            # all saves raise after the first
async def test_a_pass_never_drops_a_value_that_looks_unset          # MA starting: volume_control == default
async def test_a_person_clearing_a_value_drops_it                   # person_changed=True
async def test_a_new_pi_in_the_same_room_takes_the_old_copy         # number.friday_sat_0a1b2c_volume -> new id
async def test_a_copy_of_a_known_satellite_is_never_taken
async def test_get_failure_changes_nothing_and_returns_an_empty_result
async def test_name_if_unnamed                                      # sets when None; keeps a person's name
```

- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-musicid bash scripts/test.sh tests/integration/test_music_settings.py`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** One `asyncio.Lock` in `hass.data[DOMAIN]` protects the store file, because two satellites can sync at once.
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5:** Commit `feat(integration): keep and restore the music player settings`.

---

### Task 6: Connect the restore to the link

**Files:** Modify `custom_components/friday/music_link.py`; Test `tests/integration/test_music_link.py`

**Interfaces:** Consumes: Task 4 `_mass`, Task 5 `async_sync`, `async_name_if_unnamed`, `SyncResult`. Produces: `async_sync_settings(hass, entry, sat_id, *, person_changed=False) -> SyncResult | None`.

`async_sync_settings` does nothing (returns None) when: HA is not `running`; the catalog has no `player`; the entity is not of platform `music_assistant`; its device model is not `sendspin-cli`; the entity is `unavailable`; the satellite has no area. Player id = the entity's `unique_id`; room = the area name; `known_ids` = the keys of the catalog.

- [ ] **Step 1: Failing tests** (the `house` fixture gets a `FakeMass` with `players`, `send_command` and `subscribe`):

```python
async def test_a_replaced_player_gets_its_settings_back          # link, sync, old unavailable, new player: settings on new
async def test_the_notice_lists_what_was_restored                # "name, icon, volume_control" in the text; no manual step
async def test_the_manual_step_shows_only_without_a_volume_control
async def test_a_new_satellite_is_named_after_the_room_in_music_assistant   # save(name="F.R.I.D.A.Y. Living Room")
async def test_a_kept_player_is_synced_in_the_pass               # async_link == "kept" and the copy exists
async def test_a_player_pointed_by_hand_at_the_tv_is_never_read_nor_written
async def test_a_settings_change_in_music_assistant_updates_the_copy        # PLAYER_CONFIG_UPDATED, object_id = player id
async def test_the_subscription_follows_a_reloaded_music_assistant          # new mass object: old unsubscribed, new subscribed
async def test_unload_removes_the_subscription
async def test_a_settings_failure_does_not_stop_the_link         # send_command raises: "linked" and recorded
```

- [ ] **Step 2:** Run the file as in Task 4. Expected: FAIL.
- [ ] **Step 3: Implement.** After `linked`: sync first, then `async_name_if_unnamed(mass, player_id, f"F.R.I.D.A.Y. {area.name}")`, then the notice. In each pass and on reconnect, sync also when the link returns `kept`. In `_pass`, subscribe to `EventType.PLAYER_CONFIG_UPDATED` (string value `player_config_updated`; import `EventType` inside the function, because MA is optional) when the `mass` object is not the one already subscribed. The event starts a sync with `person_changed=True` for the satellite whose player has that id. All of it runs under the satellite's `_lock` and inside `_safely`. Notice: `Settings restored: <keys>.` when there are any; `Still to restore: <keys>.` when pending; the manual "Volume control" sentence only when `has_volume_control` is false and it is not pending.
- [ ] **Step 4:** Run `test_music_link.py`, `test_music_settings.py` and `test_provisioning.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(integration): restore the music settings when a player is replaced`.

---

### Task 7: Documentation, release notes, full suite, PR

**Files:** Create `docs/how-it-works/satellite-music.md`, `docs/release-notes/v0.5.1.md`; Modify `docs/how-it-works/README.md` (table), `custom_components/friday/manifest.json` (`0.5.1`). If master already opened v0.5.1, add to its notes instead.

- [ ] **Step 1:** Invoke the skill `writing-friday-how-it-works` and write the page: identity, link, copy and restore, new Pi, names, what stays manual.
- [ ] **Step 2:** Invoke the skill `writing-friday-release-notes`. Behaviour changes: fixed identity, restore, MA name after the room. Fixes: link on MA 2.11. Known limits: "Todo Lugar" group, EQ, first Volume control by hand. Promotion gate: the three items of the spec, plus "a reboot with the cable plugged later". Read `docs/releasing.md` first.
- [ ] **Step 3:** Update `origin/master` and rebase. Run `bash scripts/test-all.sh`. Expected: `ALL GREEN`. Paste failures as they are.
- [ ] **Step 4:** Push and open the PR as **ready**. Check every CI job, not only the summary.

---

### Task 8: Alpha and promotion gate (with the owner)

- [ ] **Step 1:** After the owner's OK: merge, tag, alpha on both satellites. Run the Task 1 read probe before and after. Expected: MK1 `upcc62ee3a` and MK2 `upda90172e`, no new player, and `id` in both `/etc/sendspin-cli.conf` files.
- [ ] **Step 2:** MK2 without the cable: reboot, check the player; plug the cable, restart MA, check again. Same player, same settings.
- [ ] **Step 3:** With a separate OK: delete the MK2 player in MA. It comes back with name, icon and volume control, and the voice plays music on it.
- [ ] **Step 4:** Repeat Task 1 Step 5 if a dead satellite player is left. Remove the probe. Update the memories `pitfall_satellite_sem_player` and `project_satellite_media`.
