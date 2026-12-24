# System OTA, stage 2 (Python, music player and server): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Python libraries and the music player of the satellites, and the packages and libraries of the server, get updates by themselves, with the proof and the way back of stage 1.

**Architecture:** Each *part* (`packages`, `python`, `player`, `server`) is a *lane*: its own sets, proof, holds and search, with the rules of stage 1 unchanged. A thin layer over the lanes shares the set numbers, the daily limit, the safe moment and the answer to "which part is guilty". On the satellite, the libraries move from the release to a folder of their own, and a link points to it. On the VM, a set of the server is a new image of the same release.

**Tech Stack:** as stage 1, plus `uv` (only on the VM, to choose versions), Docker with arm64 emulation, OSV for the flaws of Python.

**Spec:** `docs/superpowers/specs/2026-12-23-system-ota-design.md` (§5, §6, §8.2, §8.5, §9, §15). Stage 1: `docs/superpowers/plans/2026-12-23-system-ota-stage-1.md`.

## Start conditions

Do not start Task 2 before stage 1 has these results in its pull request. Each one can change this plan:

| Result of stage 1 | If it is bad |
|---|---|
| Time of the first preparation on a Pi 3 | Over 60 min: the folder of libraries is built on the VM and only unpacked on the Pi (Task 5, option B). |
| No reboot by the USB watchdog during a preparation | It happened: the preparation gets a lower CPU share before this stage adds work to it. |
| 7 days of the alpha satellite with no fault | A fault in the rules is corrected first: this stage uses the same rules four times. |

## What was measured for this plan (24/12)

- **`pip` alone is dangerous here.** With the direct libraries of the satellite as input, it chose `openwakeword` 0.4.0, older than the 0.6.0 in use, and gave no error. Reason: 0.6.0 asks for `tflite-runtime`, which has no build for Python 3.13. The satellites install it without that library.
- `uv` refuses the same input with a clear error. With one declared exception it gives 45 libraries, `openwakeword` 0.6.0, all with an arm64 build, in less than 1 s. It also has the wait of 7 days (`--exclude-newer`).
- For the server, with Pipecat, `google-genai`, `livekit-local-inference` and `aiosendspin` pinned: 132 libraries, no conflict. Pillow stays inside the limit of Pipecat, as spec §5.1 expects.
- Time and memory of the satellite test suite in emulated arm64: @@QEMU@@

## Global Constraints

- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md`. A reviewer answers each line of the checklist with evidence.
- One pull request for Tasks 2 to 8 (branch `feat/system-ota-python`), and one for Tasks 9 to 12 (branch `feat/system-ota-server`). Each one is a release that is useful alone. Notes go in `docs/release-notes/next.md`.
- Public repository: no address, satellite id, name, installed version or set of a house. Test data is invented.
- No paid model in any test. No new voice tool, and no text that the models read.
- Update protocol v1 (`/v1/ota/*`, `tests/contract/update_v1`) does not change.
- New Home Assistant entity: `system` (update) on the server. No other. No new setting.
- `ota` items keep their versions: OpenClaw, mcporter, Pipecat, `google-genai`, `livekit-local-inference`, `aiosendspin`, and the announcement player. `notice` items are never changed: base models of openWakeWord, Silero VAD, `xvf_host.py`.
- The System OTA never installs a version lower than the installed one. An exception is a way back.
- Values: Python and player versions wait 7 days; a version that fixes a known flaw does not wait; 2 installations a day for each satellite, all parts together; the server changes at most one time a day; score difference 0.01 or less and no decision that changes; VM work 1 core and 2 GB.
- Tests: `bash scripts/test.sh <file>` (runs on the VM), `node --test tests/frontend/*.mjs`, and `bash scripts/test-all.sh` before each pull request. Never two heavy jobs on a Pi.

## Review Focus

1. A satellite with stage 1 only talks to a server with stage 2, and the reverse: only `packages` moves, and nobody shows an error.
2. A fault starts when two parts changed in the same day: only the guilty one is held.
3. An OTA arrives while the satellite uses libraries newer than the lock of the release: the fixes stay (spec §8.2).
4. An OTA goes back to a release whose folder of libraries was cleaned: the folder of each release on the card must still exist.
5. The house talks to her, or the brain works, when the new server image is ready: nothing changes until 30 min without use.

## File Structure

| File | Responsibility |
|---|---|
| `agents/server/friday_server_agent/system_ota/lanes.py` | One `SystemOta` for each part; numbers, daily limit, guilty part, one view |
| `agents/server/friday_server_agent/system_ota/python_env.py` | Choose the libraries of a satellite, freeze the files |
| `agents/server/friday_server_agent/system_ota/python_flaws.py` | Flaws of Python libraries (OSV, by package) |
| `agents/server/friday_server_agent/system_ota/python_tests.py` | Program tests and wake word scores in emulated arm64 |
| `agents/server/friday_server_agent/system_ota/player.py` | Music player releases |
| `agents/server/friday_server_agent/system_ota/server_part.py` | Look, build, test and switch of the server image |
| `agents/satellite/system/` → `/usr/local/lib/friday-system/` | `common.py`, `packages.py`, `python.py`, `player.py` of the root helper |
| `agents/common/friday_agent_core/python_exceptions.txt` | Declared exceptions of the resolver, with the reason of each |
| `scripts/refresh_locks.py` | Updates the lock files of the repository from public sources |

---

### Task 1: Rehearsals that decide the design (no product code)

**Files:**
- Create: `docs/research/2026-12-system-ota-stage-2/README.md` (format of `writing-friday-how-it-works` §6)

- [ ] **Step 1: A venv behind a link.** In an arm64 container with Python 3.13: make a venv in `/opt/friday/python/<id>`, link `releases/<tag>/venv` to it, and start `python -m friday_satellite_agent --help` through `/opt/friday/current/venv/bin/python`. Pass: `sys.prefix` finds the libraries, and `pip check` names only the declared exception.
- [ ] **Step 2: Scores.** With 200 recordings that are already on the VM and all wake words of each satellite: compute the score of each one with the current and with the new libraries, in arm64. Pass: the same input gives the same score two times (difference 0), so the limit of 0.01 has a meaning. Write the time for 200 recordings.
- [ ] **Step 3: Player.** Read the notes of each release of `sendspin-cpp-cli` between the version of the music player and the newest one. Write what changed in the options that `sendspin-cli.conf`, `ducking.py` and `music_link.py` use.
- [ ] **Step 4: Decide and record.** Option A (the Pi installs the wheels) or option B (the VM builds the folder in arm64 and the Pi unpacks it). Rule: B when stage 1 shows more than 60 min for the first preparation. Commit `docs: rehearsals for stage 2 of the System OTA`.

---

### Task 2: Lanes

**Files:**
- Create: `agents/server/friday_server_agent/system_ota/lanes.py`, `tests/agents/test_system_ota_lanes.py`
- Modify: `system_ota/{service,store,http,view,orchestrator}.py`, `agents/common/friday_agent_core/system_ota.py`, `tests/agents/test_system_ota_core.py`

**Interfaces:**
- `PARTS = ("packages", "python", "player")` for satellites, plus `"server"`, in `friday_agent_core/system_ota.py`.
- Wire **status** gets an optional `parts: {part: {"set": str|null, "sha256": str}}`. Without it the satellite has stage 1: only `packages`. **report**.`part` accepts `PARTS`. **offer** gets `part`, and one offer has one part.
- `class Lanes: __init__(self, lanes: dict[str, SystemOta], shared: Shared)`; `status(data) -> dict` (one offer: the first part in the order `packages`, `python`, `player` that has something); `report(data)`; `action(name, number=None, sat_id=None)`; `view(language) -> dict`; `overall() -> str`; `look(full) -> bool`; `watch()`.
- `class Shared: next_number(day) -> str` (unique over all lanes); `may_install(sat_id, now, severe) -> bool` (2 in 24 h over all lanes); `suspect(sat_id) -> str | None` (the lane that must go back first).
- Store: lane `packages` keeps today's folders. Any other lane uses `<root>/lanes/<part>/` and `<files>/lanes/<part>/`.

- [ ] **Step 1: Write the failing tests:** `test_a_satellite_of_stage_1_gets_packages_only`, `test_numbers_are_unique_over_the_lanes`, `test_two_installations_a_day_over_all_lanes`, `test_a_severe_flaw_ignores_the_shared_limit`, `test_one_offer_has_one_part_in_the_order_of_the_spec`, `test_the_state_of_stage_1_stays_where_it_is`, `test_a_failed_python_set_does_not_hold_a_packages_set`, and for the guilty part:

```python
def test_a_fault_after_two_parts_goes_back_from_the_newest_first(house):
    house.installs("alpha", "packages", at=0)
    house.installs("alpha", "python", at=hours(3))
    house.fault("alpha", at=hours(30))
    assert house.offer("alpha") == ("go_back", "python")
    house.goes_back("alpha", "python"); house.healthy("alpha", minutes(11))
    assert house.failed("python") and not house.failed("packages")

def test_a_fault_that_stays_goes_back_from_the_next_part(house):
    # as above, but the fault stays after the first way back
    assert house.offer("alpha") == ("go_back", "packages")
    house.goes_back("alpha", "packages"); house.healthy("alpha", minutes(11))
    assert house.failed("packages") and not house.failed("python")
```

- [ ] **Step 2: Run them, see them fail.** `bash scripts/test.sh tests/agents/test_system_ota_lanes.py`
- [ ] **Step 3: Implement.** The rules (`rules.py`, `proof.py`, `suspects.py`) do not change: a lane is one `SystemOta` with its own store. `Lanes` holds back the fault from the lanes that are not the suspect: they get the health `voice_off` semantics (no proof, no fault) until the suspect has its verdict.
- [ ] **Step 4: Run** the new tests, all `test_system_ota_*.py` and the random sequences (`test_system_ota_random.py`) with two lanes. Expected: PASS. **Commit** `feat(server): System OTA parts, each with its own sets and proof`.

---

### Task 3: Choose the libraries of a satellite

**Files:**
- Create: `system_ota/python_env.py`, `system_ota/python_flaws.py`, `agents/common/friday_agent_core/python_exceptions.txt`, `tests/agents/test_system_ota_python_env.py`, `tests/agents/test_system_ota_python_flaws.py`
- Modify: `third_party.json` (item `uv`, server, pip, `ota`), `agents/server/requirements.lock` (`uv`)

**Interfaces:**
- `python_exceptions.txt`, one line for each: `tflite-runtime ; sys_platform == 'never'  # no build for Python 3.13; the program uses onnxruntime`. `scripts/check_third_party.py` refuses a line without a reason.
- `direct(items, board, release_locks) -> list[str]`: the `pip` items of the inventory with the mode `auto`, the pins of the `ota` and `notice` items, and the limits that a release in use declares in `ota/release.json` under `"python": {"limits": ["numpy<3"]}`.
- `resolve(direct, installed: dict[str, str], now, run) -> Resolution(frozen: dict[str, str], waiting: dict[str, date], blocked: dict[str, str])`.
- `freeze(frozen, set_dir) -> list[File(name, version, filename, sha256, size)]`; `env_id(files) -> str` = first 16 characters of the sha256 of the sorted `name==version sha256` lines.
- `flaws_of(installed: dict[str, str]) -> dict[str, Flaw(ids, fixed_in, severe)]` from `https://api.osv.dev/v1/querybatch`, ecosystem `PyPI`.

- [ ] **Step 1: Write the failing tests** with a local index of invented packages: `test_a_version_waits_seven_days`, `test_a_version_that_fixes_a_flaw_does_not_wait`, `test_never_lower_than_installed` (the resolver offers 0.4.0 for an installed 0.6.0: the item is `blocked`, and the set closes without it), `test_a_library_with_no_arm64_build_is_blocked`, `test_a_declared_limit_wins_and_names_who_blocks` (`blocked == {"pillow": "pipecat-ai"}`), `test_an_exception_without_a_reason_fails_the_check`, `test_a_pre_release_is_never_chosen`, `test_a_yanked_version_is_never_chosen`.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement.** `uv pip compile --generate-hashes --python-version 3.13 --python-platform aarch64-manylinux_2_28 --exclude-newer <7 days> --override <exceptions>`, through `run_limited`. For a flaw, a second run with `--exclude-newer-package <name>=<now>` for that name only. The hash of the public index is checked for each file.
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): choose and freeze the Python libraries of a set`.

---

### Task 4: Tests of a Python set on the VM

**Files:**
- Create: `system_ota/python_tests.py`, `tools/wakeword/training/env_scores.py`, `tests/agents/test_system_ota_python_tests.py`
- Modify: `system_ota/look.py` (hook `test_set(number) -> Verdict` before a set opens; the lane `packages` has none)

**Interfaces:**
- `test_env(files, releases: list[str], satellites) -> Verdict(ok: bool, stage: "program"|"scores"|"limit", error: str)`.
- `env_scores.py <clips.json> <out.json>`: the score of each clip for each wake word with its WakeSense file.
- `compare(old, new, threshold) -> Difference(worst: float, changed: int)`.

- [ ] **Step 1: Write the failing tests** (false `run`): `test_each_release_in_use_is_tested`, `test_a_difference_over_the_limit_holds_the_set` (0.011 fails, 0.010 passes), `test_one_changed_decision_holds_the_set` (0.499 → 0.501 with threshold 0.5), `test_the_limit_of_memory_is_no_verdict` (the test runs again later; after 3 times the owner sees a notice), `test_no_clip_and_no_score_leave_the_vm` (the report has only the numbers `worst` and `changed`), `test_never_together_with_an_image_build_or_an_ota`.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement.** One container for each step: `--network none --cpus 1 --memory 2g --cpu-shares 128`. The program tests are those of `satellite/program` and `agents/satellite` from the package of each release in use. Scores: at most 200 clips for each satellite, the newest first, with at least 20 calls and 20 other sounds; fewer clips give a notice, not a pass.
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): a Python set passes the program tests and the wake word scores`.

---

### Task 5: The root helper in modules, and the `python` part

**Files:**
- Create: `agents/satellite/system/{__init__,common,packages,python}.py`, `tests/agents/test_system_apply_python.py`, `satellite/migrations/0012_python_folders.sh`, `tests/agents/fixtures/friday-ota-apply-stage1`
- Modify: `agents/satellite/friday-system-apply` (entry only), `friday-ota-apply` (`_venv`, `prune`, `_complete_system`), `ota/release.json`, `agents/server/friday_server_agent/ota/packages.py` (`SYSTEM_SOURCES`), `satellite/image/{stage.sh,customize-chroot.sh,verify_image.sh}`

**Interfaces:**
- Commands: `prepare <plan.json> <folder>`, `install <set> [--part P]`, `go-back [--part P]`, `recover`. Without `--part` it is `packages`: an agent of stage 1 works with the new helper.
- `system-ota.json` gets `part`, and `last` becomes `{part: {...}}`. A file of stage 1 is read as `packages`.
- `/opt/friday/python/<env_id>/` (root, read only) with `env.json` = `{"env_id", "set", "frozen"}`. `releases/<tag>/venv` is a link to it.
- `friday-ota-apply`: `choose_env(release_lock, set_env, needs) -> env_id | None`: the rule "the set wins" of spec §8.2.

- [ ] **Step 1: Move only.** Split the helper with no change of behaviour. Pass: all of `test_system_apply.py` passes without an edit. Commit alone: `refactor(satellite): the System OTA helper in modules`.
- [ ] **Step 2: Write the failing tests:** `test_prepare_builds_the_folder_and_changes_nothing`, `test_install_moves_the_link_and_restarts`, `test_a_failed_health_moves_the_link_back_with_no_network`, `test_a_power_cut_in_each_step` (as in stage 1, one case for each step), `test_the_feature_models_of_openwakeword_come_along` (four files, same sha256), `test_an_ota_keeps_the_newer_libraries`, `test_an_ota_that_needs_a_new_library_refuses_without_it`, `test_an_ota_that_goes_back_uses_its_own_folder`, `test_prune_keeps_the_folder_of_each_release_on_the_card`, `test_the_migration_moves_a_venv_and_goes_back`, `test_a_full_card_refuses_before_the_first_change`.
- [ ] **Step 3: Run them, see them fail.**
- [ ] **Step 4: Implement.** Order of `install`: save the step, make the link beside the old one, `os.replace`, `sync`, restart, health. The folder is made in `prepare`, at low priority, as the way back of stage 1. The migration moves the folder with a rename and leaves a link, so a release that goes back finds its path.
- [ ] **Step 5: Run** the new tests, `test_system_apply.py`, `test_satellite_ota.py` and the image tests. Expected: PASS. **Commit** `feat(satellite): Python libraries in their own folder, with a way back`.

---

### Task 6: The server offers the folder before a release that needs it

**Files:**
- Modify: `agents/server/friday_server_agent/ota/{orchestrator,wheels}.py`, `system_ota/lanes.py`, `tests/agents/test_ota_orchestrator.py`, `tests/agents/test_system_ota_lanes.py`

**Interfaces:**
- `Lanes.env_for_release(sat_id, tag) -> "ready" | "wait" | None`: `None` = the libraries of the satellite are enough. `wait` = an env is on its way.
- An OTA offer with `wait` is held with the reason `waiting_libraries`. A satellite without stage 2 gets `wheels.tar.gz` as today.

- [ ] **Step 1: Write the failing tests:** `test_a_release_with_a_new_library_waits_for_its_folder`, `test_the_folder_has_the_approved_versions_plus_the_new_library`, `test_a_folder_that_fails_keeps_the_current_release_and_tells_it`, `test_a_satellite_of_stage_1_still_gets_wheels`, `test_a_minimum_that_the_set_does_not_reach_uses_the_lock`, `test_a_waiting_release_does_not_block_a_packages_set`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run** them and all `test_ota_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ota): a release waits for the libraries that it needs`.

---

### Task 7: The satellite client and the player

**Files:**
- Create: `system_ota/player.py`, `agents/satellite/system/player.py`, `tests/agents/test_system_ota_player.py`
- Modify: `agents/satellite/friday_satellite_agent/system_ota.py`, `tests/agents/test_satellite_system_ota.py`, `third_party.json`

**Interfaces:**
- `player.releases(fetch) -> list[Release(version, url, sha256, published)]` from the public GitHub releases, with the `SHA256SUMS` file of the release.
- The client sends `parts` and handles an offer of any part with the code of stage 1 (`_prepare`, `_install`, `_go_back`).
- The `System` entity stays one. `installed` = the newest set number of all parts on the satellite; `latest` = the newest number that is offered; `notes` = the changes of the offered part. `Install` installs what waits, one part after the other.
- Health of the part `player`: the health of stage 1, `sendspin-cli.service` active for 20 s, and its log has a connection to Music Assistant in 60 s. With Music Assistant off, the connection is not checked.

- [ ] **Step 1: Write the failing tests:** `test_the_part_of_the_offer_reaches_the_helper`, `test_one_entity_for_all_parts`, `test_one_press_installs_each_part_that_waits`, `test_a_player_with_a_wrong_hash_is_refused`, `test_the_configuration_of_the_player_stays` (`/etc/sendspin-cli.conf` equal, `id` included), `test_the_player_goes_back`, `test_music_that_plays_is_no_safe_moment`, `test_music_assistant_off_is_no_failure`, `test_the_announcement_player_is_not_touched`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement**, with the result of Task 1 Step 3: a release that changes an option that we use is held for a person. **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: the music player gets updates from the System OTA`.

---

### Task 8: Page, notices, documents, rehearsal and first pull request

**Files:**
- Modify: `custom_components/friday/frontend/{friday-system-ota.js,system-ota-format.js}`, `tests/frontend/system-ota-*.mjs`, `ota/notify.py`, `docs/how-it-works/system-ota.md`, `docs/how-it-works/satellite-music.md`, `docs/protocol.md`, `docs/release-notes/next.md`
- Create: `scripts/refresh_locks.py`, `tests/tools/test_refresh_locks.py`

- [ ] **Step 1: Page** (skill `frontend-design`): each set shows its part; "waits until DATE", "blocked by NAME". Tests in both languages, first failing.
- [ ] **Step 2: `refresh_locks.py`**: `test_it_reads_only_public_sources` (the script has no path of the VM and no address of the house), `test_the_pins_of_the_ota_items_do_not_move`.
- [ ] **Step 3: Rehearsal** in the arm64 container of stage 1: set of `python`, way back, power cut, OTA over a newer folder, OTA that goes back. Pass: versions equal, wake word model loads each time.
- [ ] **Step 4:** Desk check (house agent `executor-teste-de-mesa`), final review, `test-all.sh`, pull request. Gate, on the alpha satellite:
  - [ ] First Python set. Pass: the page shows it, and its time out of service is written in the pull request.
  - [ ] Wake word. Pass: 20 calls from the usual places, the same number of answers as in the 20 calls of the day before.
  - [ ] An OTA after it. Pass: the libraries of the set stay.
  - [ ] `Go back` of the Python set. Pass: she answers, and the set is held.
  - [ ] Music and an announcement after a player set. Pass: as before.

---

### Task 9: The server part: look and build

**Files:**
- Create: `system_ota/server_part.py`, `tests/agents/test_system_ota_server_part.py`
- Modify: `server/image/{Dockerfile,install.sh}`, `voice_gateway/requirements-ota.txt` (new: the pins of the `ota` items), `.github/dependabot.yml`, `scripts/check_third_party.py`

**Interfaces:**
- `look() -> list[Change(part, name, old, new, security)]`: digest of the base image, `apt-get -s upgrade` in a container of the current image, libraries by `python_env.resolve`.
- `build(number) -> tag`: `friday:<release>-s<number>`, labels `friday.sha`, `friday.release`, `friday.set`. `ServerInstaller.installed_line` reads the labels, and the tag only for an old image.
- The build gets the lock of the set in the place of `requirements.lock`, and `BASE` as a build argument with the digest.

- [ ] **Step 1: Write the failing tests:** `test_the_ota_items_keep_their_versions` (fails the build when `openclaw --version` or `pipecat-ai` differ), `test_an_image_that_does_not_build_holds_the_set`, `test_the_installed_release_comes_from_the_label`, `test_an_old_image_without_labels_still_works`, `test_an_ota_builds_with_the_libraries_of_the_set`, `test_dependabot_reads_the_pins_of_the_ota_items`, `test_no_build_with_less_than_10_gb_free`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement.** Tests of the image, in the new image and with no network: `pip check` (only declared exceptions), the gateway tests, `test_openclaw_pin.sh`, `test_python_version.sh`. **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): a new image of the same release with the updates`.

---

### Task 10: The server part: switch and go back

**Files:**
- Modify: `agents/server/friday_server_agent/ota/server_install.py`, `system_ota/server_part.py`, `tests/agents/test_ota_server_install.py`, `tests/agents/test_system_ota_server_part.py`

**Interfaces:**
- `ServerInstaller.switch_image(tag, reason) -> dict` with the results of `apply()`. It uses `_snapshot`, `_compose_up`, `healthy("container")` and `recover` of today.
- `run["kind"] = "system"`: `_rollback` tries the previous image first, and the snapshot only when that fails (spec §9.5).

- [ ] **Step 1: Write the failing tests:** `test_it_waits_30_min_without_use_and_without_work_of_the_brain`, `test_no_snapshot_no_change_and_it_is_told`, `test_a_bad_image_goes_back_to_the_previous_image_and_keeps_the_conversations` (no snapshot rollback is asked), `test_the_snapshot_is_used_when_the_image_does_not_come_back`, `test_an_ota_still_goes_back_with_the_snapshot_first`, `test_a_power_cut_in_the_switch`, `test_one_change_a_day`, `test_the_two_newest_images_and_the_previous_one_stay`, `test_with_no_alpha_it_waits_for_the_button`, `test_the_health_of_48_h_is_its_proof`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run** them and all `test_ota_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): the System OTA changes the container and goes back without losing conversations`.

---

### Task 11: The agent of the VM and the audio job images

**Files:**
- Create: `server/jobs/build.sh`, `server/jobs/check_clip.py`
- Modify: `server/aec/Dockerfile`, `server/asr/Dockerfile`, `server_part.py`, `agents/server/install.sh`, `ota/self_update.sh`, `agents/server/friday_server_agent/wake_rates.py`

**Interfaces:**
- `FRIDAY_SERVER_LOCK` tells `agents/server/install.sh` which lock to use. Without it: the lock of the release.
- Job images get the tag of the set and the tag `:1` after they pass. `check_clip.py` compares the result of a fixed clip, made by a program, with the expected one.

- [ ] **Step 1: Write the failing tests:** `test_the_agent_changes_last`, `test_an_agent_that_does_not_answer_gets_its_old_libraries_back` (extends `ota/test_self_update.sh`), `test_a_job_image_with_another_result_keeps_the_old_one`, `test_the_nightly_job_never_runs_during_the_change`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run.** Expected: PASS. **Step 5: Commit** `feat(server): the agent and the audio jobs get updates`.

---

### Task 12: `System` entity of the server, documents and second pull request

**Files:**
- Modify: `collectors.py`, `custom_components/friday/update.py`, the page and its tests, `docs/how-it-works/system-ota.md`, `docs/protocol.md`, `docs/release-notes/next.md`, `essentials_backup.sh` (folder `lanes/`)

- [ ] **Step 1: Failing tests, then the entity**: key `system` on the server, the same fields as on a satellite. The page shows the server as a target, with `Go back`.
- [ ] **Step 2: Rehearsal on the VM** with a copy of the image and of the state, on other ports, and never the container of the house. Pass: build, switch, bad image, way back.
- [ ] **Step 3:** Desk check, final review, `test-all.sh`, pull request. Gate:
  - [ ] First server set. Pass: she answers by voice and on Telegram, opens a web page, and the time without voice is written in the pull request.
  - [ ] **Ten real conversations of the house**, with music, a timer and a reminder. Pass: the owner finds no difference. The free tests do not cover how she answers (spec §17).
  - [ ] `Go back` of the server. Pass: the last conversation before it is still in her memory.
  - [ ] 7 days. Pass: memory of the container inside its normal range, and no restart in a conversation.

## After this plan

Stage 3 (boot, board and images) starts when a Python set and a server set passed their gates. Its images carry the sets of all parts.
