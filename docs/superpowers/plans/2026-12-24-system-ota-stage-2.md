# System OTA, stage 2 (Python and server): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Python libraries of the satellites, and the packages and libraries of the server, get updates by themselves, with the proof and the way back of stage 1.

**Architecture:** Each *part* is a *lane*: one `SystemOta` of stage 1 with its own store and its own *box* (what says which versions exist, what a target has, and what to install). `Lanes` joins them: numbers, daily limit, one installation at a time, guilty part, one view. On the satellite a new root helper makes the new folder of libraries beside the old one and exchanges them. On the VM a set of the server is a new image of the same release.

**Tech Stack:** as stage 1, plus `uv` and `packaging` (only on the VM), Docker with arm64 emulation, OSV (ecosystem PyPI).

**Spec:** `docs/superpowers/specs/2026-12-23-system-ota-design.md` (§4, §5, §6, §8.2, §8.5, §9, §13, §15). Stage 1: `docs/superpowers/plans/2026-12-23-system-ota-stage-1.md`.

## Merge condition (not a start condition)

The owner merges this pull request only after stage 1 ran 7 days on the alpha satellite with no fault. If stage 1 shows a defect in the rules, it is corrected there first and merged here, because each lane uses the same rules.

## What was measured for this plan (24/12)

- `pip` alone chose `openwakeword` 0.4.0 for an installed 0.6.0, with no error (0.6.0 asks for `tflite-runtime`, which has no build for Python 3.13). `uv` with the installed versions as the floor and one override resolves the 45 libraries of a satellite in 0.6 s, all with arm64 wheels. 29 would change.
- By default `uv` chose a release candidate (`sympy` 1.15.0rc3), and `--prerelease disallow` refuses the gateway, which has three libraries that exist only as pre-releases. `--prerelease explicit` is right for both: a pre-release only where one is installed today.
- The gateway needs one library that has only a source package (`docopt`). It must be declared.
- In an arm64 container: copy with hard links + `pip install --no-index --no-deps` of the changed wheels = 42 s emulated; the old folder did not change; `renameat2` with `RENAME_EXCHANGE` exchanged the two folders, and both `python` work after it.
- Music player 0.4.0 refuses `id =`, needs a pairing and changes the identity of the player. So the player is `notice` (spec §8.5).
- Time and memory of the satellite tests in emulated arm64: 43 min for 2141 tests on 1 core, 1.25 GB at the peak, so the limit of 2 GB is enough. Two tests failed there because of the container, not of the libraries. So a set is judged by its **new** failures only, and the search for the bad library runs only the tests that failed.

## Global Constraints

- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md`. A reviewer answers each line of the checklist with evidence.
- One pull request (branch `feat/system-ota-python-server`). Notes in `docs/release-notes/next.md`.
- Public repository: no address, satellite id, name, installed version or set of a house. Test data is invented.
- No paid model in any test. No new voice tool, and no text that the models read.
- Update protocol v1 (`/v1/ota/*`, `tests/contract/update_v1`) does not change.
- **`agents/satellite/friday-system-apply` does not change.** It is in its proof period. The new helper imports it. **One exception (26/12):** the link check (spec §8). Without it, a set that breaks NetworkManager or `wpa_supplicant` counts as good, and no `Go back` can reach the satellite. The parts `packages` and `boot` use it. The part `python` does not: it cannot break the link. Stage 2 ships after the proof period of stage 1.
- Accepted limits of the link check: our router off and no neighbour heard = a good set goes back; a hidden SSID, or a 5 GHz network that the new firmware does not hear while it hears others, counts as a router that is off; a link with no traffic passes; an installation that the old helper started has no `links.json`, so its network is not checked, and the log says so; a library that the network programs share with others (`libglib2.0-0t64`, `libgnutls30t64`, ...) in a set with no reboot shows its fault only at the next start. The network programs and their own libraries are in `REBOOT_PACKAGES` since 27/12.
- New Home Assistant entity: `system` (update) on the server. No other. No new setting.
- `ota` items keep their versions: OpenClaw, mcporter, Pipecat, `google-genai`, `livekit-local-inference`, `aiosendspin`, the announcement player, and the libraries of the audio job images. `notice` items never change by themselves: the music player, the base models of openWakeWord, Silero VAD, `xvf_host.py`.
- Never a version lower than the installed one (an exception is a way back), and a pre-release only for a library whose installed version is one.
- Values: a Python version waits 7 days; one that fixes a known flaw does not wait; 2 installations in 24 h for each satellite, all parts together; the server changes at most one time in 24 h; wake word score difference 0.01 or less and no decision that changes; VM work 1 core and 2 GB.
- New code is typed, in English, and small. Comments say why, not what. The satellite helpers use the standard library only.
- Tests: `bash scripts/test.sh <file>` (runs on the VM), `node --test tests/frontend/*.mjs`, and `bash scripts/test-all.sh` before the pull request.

## Review Focus

1. A satellite of stage 1 with a server of stage 2, and the reverse: only `packages` moves, and nobody shows an error (test in Task 1 and Task 5).
2. A fault starts when two parts changed in the same day: only the guilty one is held (Task 1).
3. An OTA after a Python set: with the same lock the set stays; with a new lock the satellite says "no set" and gets it again (Task 4 and Task 5).
4. A power cut at each step of the exchange: the program starts, with the old or the new libraries (Task 4).
5. The house talks to her, or the brain works, when the new server image is ready: nothing changes until 30 min without use (Task 7).

## File Structure

| File | Responsibility |
|---|---|
| `agents/server/friday_server_agent/system_ota/lanes.py` | One `SystemOta` for each part; what they share; one view |
| `agents/server/friday_server_agent/system_ota/python_box.py` | Which versions a satellite can have, the frozen files, the plan |
| `agents/server/friday_server_agent/system_ota/pypi.py` | Reads PyPI and OSV, with a cache; runs `uv` |
| `agents/server/friday_server_agent/system_ota/python_tests.py` | Program tests and wake word scores in emulated arm64 |
| `agents/server/friday_server_agent/system_ota/server_part.py` | Look, build, test, switch and way back of the server |
| `agents/satellite/friday-system-python` | Root helper: new folder, exchange, health, way back |
| `agents/common/friday_agent_core/python_exceptions.json` | Declared exceptions of the resolver, each with its reason |
| `scripts/refresh_locks.py` | Updates the lock files of the repository from public sources |

---

### Task 1: Boxes and lanes

**Files:**
- Create: `system_ota/lanes.py`, `tests/agents/test_system_ota_lanes.py`
- Modify: `system_ota/{orchestrator,rules,look,suspects,store,view}.py`, `agents/common/friday_agent_core/system_ota.py`, `tests/agents/test_system_ota_core.py`

**Interfaces:**
- A **box** has what `SystemOta` calls today on `self.apt` and on `pk`. `AptBox` gets the missing ones as thin methods, with no change of behaviour:
  `part: str`; `snapshot(raw: bytes)`; `installed(snap) -> dict[str, str]`; `audit(snap, board) -> dict | None`; `sources_of(snap) -> set[str]`; `depends(c: Candidate) -> list[str]`; `newer(a, b) -> bool`; `freeze(candidates, pool_dir, set_dir, fetch) -> list[tuple[str, str]]`; `tool: str | None` (`dpkg-repack`, or `None`); `refresh`, `candidates`, `plan`, `bootstrap` as today; `check(record: dict, set_dir: str, snaps: dict) -> dict[str, str]` (`{name: reason}` of what must stay out; `AptBox` returns `{}`).
- `PARTS = ("packages", "python")` in `friday_agent_core/system_ota.py`. **status** gets an optional `parts: {"python": {"set": str | None, "sha256": str, "can_back": bool}}`; **report**.`part` accepts `PARTS`; **offer** gets `part` (default `"packages"`) and `send: list[str]` (parts whose list the VM needs; default `[]`). The parsers accept messages without the new fields.
- An item of `install` gets an optional `filename` (`pip` needs the name of a wheel). Pattern `[A-Za-z0-9_.+!-]+\.whl`, at most 200 characters; only for `python`. `Candidate` gets `filename: str = ""`. A box has `suffix: str`: the pool file is `<sha256><suffix>`, `.deb` for `packages` and `.whl` for `python`.
- `class Lanes: __init__(self, lanes: dict[str, SystemOta], clock=time.time)`, with every method that `service.py` and `http.py` use on a `SystemOta` today: `status(data)`, `report(data)`, `put_packages(sat_id, raw, part="packages")`, `package_file(sat_id, sha256)`, `action(name, set_number, sat_id=None, part=None)`, `view()`, `overall()`, `look(full)`, `watch()`, `blind`, `store.damaged` (as `damaged`).
- `SystemOta.__init__` gets two optional callables: `taken() -> list[str]` (set numbers of all lanes, for `next_number`) and `others(sat_id) -> dict` (`{"history": [...], "busy": bool}` of the other lanes on this satellite).
- Store: lane `packages` keeps the folders of today. Lane X uses `<root>/lanes/<X>` and `<files>/lanes/<X>`.

**Rules of `Lanes`:**
- One message, one offer. `status()` asks the lanes in the order of `PARTS`. A lane with a way back pending goes first. While one lane has an open offer or an installation on a satellite, the others see `busy` there.
- `installing` in a status belongs to the lane with the open offer or the way back; the others get `installing=False` and the health `voice_off` (no proof, no fault).
- A fault (health not `ok` and not `voice_off`) goes only to the suspect: see the ownership rule of a fault below. The others get `voice_off`.
- Owner of a fault: the part that goes back already; else a part that is broken there; else the newest unproven set that can go back; else the newest unproven set; else `packages`. Until the verdict, no unproven set that this alpha has, of any part, gains proof, goes to stable or stops being a suspect.
- The view keeps the shape of stage 1. `targets[]` stays one for each satellite: the worst state, and `parts: [{part, set, state, proof, held, can_go_back, reason, blocked}]`. Each entry of `sets`, `history` and `notices` gets `part`.

- [ ] **Step 1: Boxes, with no new behaviour.** Move the calls, run all `tests/agents/test_system_ota_*.py`: PASS with no edit except the false `Apt` of `test_system_ota_orchestrator.py`, which gets the new thin methods. Commit `refactor(server): the System OTA rules ask a box`.
- [ ] **Step 2: Write the failing tests** with two false boxes and the real rules: `test_a_satellite_of_stage_1_gets_packages_only`, `test_a_message_without_the_new_fields_is_accepted`, `test_numbers_are_unique_over_the_lanes`, `test_two_installations_a_day_over_all_lanes`, `test_a_severe_flaw_ignores_the_shared_limit`, `test_one_offer_at_a_time`, `test_a_way_back_goes_before_an_installation`, `test_the_state_of_stage_1_stays_where_it_is`, `test_a_failed_python_set_does_not_hold_a_packages_set`, `test_an_installation_of_one_part_is_no_silence_of_the_other`, `test_the_view_has_one_target_for_each_satellite`, and:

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

- [ ] **Step 3: See them fail. Step 4: Implement. Step 5: Run** the new tests, all `test_system_ota_*.py`, and the random sequences (`test_system_ota_random.py`) also with two lanes (invariants: never two installations at the same time on one satellite, never more than 2 in 24 h without a severe flaw, a stable satellite never gets an unproven set of any part). Expected: PASS.
- [ ] **Step 6: Commit** `feat(server): System OTA parts, each with its own sets and proof`.

---

### Task 2: The Python box

**Files:**
- Create: `system_ota/{pypi,python_box}.py`, `agents/common/friday_agent_core/python_exceptions.json`, `tests/agents/test_system_ota_python_box.py`, `tests/agents/test_system_ota_pypi.py`
- Modify: `agents/server/requirements.lock` (`uv`, `packaging`), `third_party.json` (items `uv`, `packaging`: server, pip, `ota`), `scripts/check_third_party.py`

**Interfaces:**
- `python_exceptions.json`: `{"schema": 1, "overrides": [{"requirement": "tflite-runtime ; sys_platform == 'never'", "reason": "..."}], "source_only": [{"name": "docopt", "reason": "..."}]}`. The check refuses an entry with no reason.
- Wire list of a satellite (gzip JSON, sent to `PUT /v1/system/packages?sat_id=..&part=python`): `{"schema": 1, "python": "3.13", "platform": "aarch64", "packages": {"<normalized name>": "<version>"}}`.
- `pypi.Target(python: str, platform: str)`; satellite = `("3.13", "aarch64-manylinux_2_40")`, server = `("3.13", "x86_64-manylinux_2_40")`.
- `pypi.resolve(floor: dict[str, str], fixed: set[str], target, now, *, urgent: set[str] = frozenset(), run=run_limited) -> dict[str, Wheel]`; `Wheel(name, version, url, sha256, size, uploaded)`. Raises `ResolveError(reason)`.
- `pypi.Index(fetch, cache_dir)`: `newest(name, now) -> str | None` (final versions, not yanked, at least 7 days old), `requires(name, version, target) -> list[Requirement]`.
- `pypi.PythonFlaws(fetch, cache_dir)`: the two methods of `Flaws` (`refresh(names)`, `classify(candidate)`), and `fixes(installed) -> dict[str, str]` (name → lowest version that ends its known flaws).
- `python_box.PythonBox(folder, index, flaws, pinned: Callable[[], set[str]], checker=None)`: a box with `part = "python"`. `pinned()` = `pip` items of the inventory for the satellite with a mode other than `auto`.

- [ ] **Step 1: Write the failing tests** with a false index of invented packages and a false `uv` that records its arguments; one more test runs the real `uv` on a local index when `uv` is present: `test_a_version_waits_seven_days`, `test_a_version_that_fixes_a_flaw_does_not_wait`, `test_never_lower_than_installed`, `test_a_pre_release_is_never_chosen`, `test_a_yanked_version_is_never_chosen`, `test_a_held_library_stays_and_the_others_go_on`, `test_a_pinned_library_stays`, `test_the_set_says_who_blocks` (`{"name": "pillow", "reason": "blocked by pipecat-ai"}`), `test_a_new_dependency_is_in_the_plan`, `test_a_library_of_another_board_is_not_in_the_plan`, `test_a_plan_that_breaks_a_requirement_is_blocked`, `test_each_file_has_the_hash_of_the_index`, `test_the_wheel_fits_the_machine` (of several wheels, the first in the tag order of the target), `test_no_answer_of_the_index_is_an_error_and_not_nothing_to_do`, `test_an_exception_without_a_reason_fails_the_check`.
- [ ] **Step 2: See them fail. Step 3: Implement.** Command: `uv pip compile in.txt --override overrides.txt --python-version 3.13 --python-platform <p> --exclude-newer "7 days" --prerelease explicit --only-binary :all: --no-header --no-annotate --format pylock.toml -o pylock.<name>.toml`, each installed library as one line (`name>=installed`, or `==` when fixed or held). A flaw adds `--exclude-newer-package <name>=<now>` for that name only. `candidates()` = the resolved versions that are higher than the installed ones, and the new dependencies that they bring. `depends()` comes from `Index.requires`. `freeze()` writes `index.json` in the folder of the set and the files in the pool, with the checks of `pk.freeze` (size, sha256, 3 GB free).
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): choose and freeze the Python libraries of a satellite`.

---

### Task 3: Tests of a Python set on the VM

**Files:**
- Create: `system_ota/python_tests.py`, `system_ota/env_scores.py`, `tests/agents/test_system_ota_python_tests.py`
- Modify: `system_ota/look.py` (calls `box.check` between the freeze and the opening of a set)

**Interfaces:**
- `Checker(releases: Callable[[], dict[str, str]], clips: Callable[[str], list[str]], run=...)`; `releases()` = tag → folder of the satellite package, for the releases in use; `check(record, set_dir, snaps) -> dict[str, str]`.
- `env_scores.py <request.json> <out.json>` runs inside the container: the highest score of each clip for each wake word, with its WakeSense file.
- `compare(old, new, threshold) -> Difference(worst: float, changed: int)`.

- [ ] **Step 1: Write the failing tests** (false `run`): `test_each_release_in_use_is_tested`, `test_a_difference_over_the_limit_holds_the_set` (0.011 fails, 0.010 passes), `test_one_changed_decision_holds_the_set` (0.499 → 0.501 with threshold 0.5), `test_a_failure_tries_each_group_alone_and_holds_only_the_bad_one`, `test_the_search_runs_only_the_tests_that_failed` (the whole suite takes 43 min), `test_more_than_six_groups_hold_all`, `test_only_a_new_failure_counts` (a test that also fails with the libraries of today says nothing about the set), `test_a_new_failure_runs_alone_two_more_times` (it counts only when it fails each time: the emulator is slow, and some tests have time limits), `test_the_limit_of_memory_is_no_verdict`, `test_no_clip_and_no_score_leave_the_vm` (record and log have only `worst` and `changed`), `test_never_together_with_an_image_build_or_an_ota`, `test_few_clips_are_told` (under 20 clips: the program test decides, and the record says that the scores were not compared).
- [ ] **Step 2: See them fail. Step 3: Implement.** One container for each step: `docker run --rm --platform linux/arm64 --network none --cpus 1 --memory 2g --cpu-shares 128`, with the wheels of the pool (the ones of today come from `wheels.build` of the release). Folder of libraries of today: one for each list, kept in `<files>/lanes/python/envs/`, the two newest. Program tests: `satellite/program` and `agents/satellite` of each release. Scores: the newest 60 clips of each satellite (200 would take ~3 h for each satellite in the emulator).
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): a Python set passes the program tests and the wake word scores`.

---

### Task 4: The root helper of the Python part

**Files:**
- Create: `agents/satellite/friday-system-python`, `tests/agents/test_system_python.py`
- Modify: `agents/satellite/friday-ota-apply` (`SYSTEM`, `check_no_system_install` reads the state of every part), `agents/satellite/friday-error-light` (a `failed` state of any part), `agents/satellite/friday-system-recover.service` (one more `ExecStart=-` line), `sudoers.friday-satellite-agent`, `ota/release.json`, `satellite/image/{stage.sh,customize-chroot.sh,verify_image.sh}`

**Interfaces:**
- Commands: `prepare <plan.json> <folder>`, `install <set>`, `go-back`, `recover`, with the exit codes and the messages of `friday-system-apply` (`refused at <step>: <error>`).
- It loads `/usr/local/sbin/friday-system-apply` as a module (`importlib`, `SourceFileLoader`), and sets its `STATE` to `/var/lib/friday/system-ota-python.json` before any call. It uses its lock, `save`, `unwell`, `healthy`, `restart`, `check_machine`, `free_bytes` and `start_error_light`. It never edits it; the file has one change of its own (the link check, see Global Constraints), and this helper does not use it.
- `prepare` reads `<sha256>.whl` files from the folder of the caller, and gives each one its `filename` in a folder of root before `pip` sees it.
- Folders, in the release that runs: `venv` (in use), `venv.next` (prepared), `venv.back` (way back).
- Mark, inside the libraries: `site-packages/friday-system-ota.json` = `{"set": "2027.01.06"}`.
- State file: the fields of stage 1 (`set, previous, state, step, error, at, last`), and `release` (the folder that it changed).

**Order of `install`:** check (voltage, health, space, `venv.next` has the set) → `step=swap` → remove an old `venv.back` → exchange `venv` and `venv.next` (`renameat2`, `RENAME_EXCHANGE`) → rename `venv.next` to `venv.back` → `sync` → restart → health (stage 1, plus the versions of the set) → `installed`. A failure exchanges back.

- [ ] **Step 1: Write the failing tests** (the harness of `test_system_apply.py`: false root, false commands): `test_prepare_copies_with_hard_links_and_changes_nothing`, `test_a_wrong_hash_is_refused`, `test_install_exchanges_and_restarts`, `test_a_failed_health_goes_back_with_no_network`, `test_go_back_exchanges_again`, `test_a_power_cut_at_each_step_leaves_a_venv` (parameter: every value of `step`; after `recover`, `venv` has one whole set, old or new, and the state says which), `test_the_feature_models_of_openwakeword_stay` (four files), `test_the_mark_names_the_set`, `test_after_an_ota_there_is_no_way_back` (another release runs: refused, nothing changed), `test_an_ota_with_the_same_lock_keeps_the_mark`, `test_an_ota_with_a_new_lock_has_no_mark`, `test_no_space_refuses_before_the_first_change`, `test_it_waits_for_the_lock_of_the_other_updates`, `test_the_ota_waits_for_a_pending_python_installation`, `test_a_helper_of_stage_1_that_came_back_still_works_with_it`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** the new tests, `test_system_apply.py`, `test_satellite_ota.py`, the tests of `friday-ota-apply` and the image tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): new Python libraries beside the old ones, with a way back`.

---

### Task 5: The satellite client with parts

**Files:**
- Modify: `agents/satellite/friday_satellite_agent/system_ota.py`, `tests/agents/test_satellite_system_ota.py`

**Interfaces:**
- `PART_FILES = {"packages": (HELPER, RESULT), "python": ("/usr/local/sbin/friday-system-python", "/var/lib/friday/system-ota-python.json")}`.
- The status has `parts.python` only when its helper exists: `set` = the mark of the folder in use; `sha256` = hash of its list; `can_back` = the state has a `last` of the release that runs.
- A download is saved as `<sha256>` + the suffix of the part.
- One installation at a time: `activating`, `preparing`, `prepared`, `refused` and each queued report get `part` (without it: `packages`, for a state file of stage 1).
- The `System` entity stays one. While something waits, it shows the part that waits (`installed` = the set of that part or `base`, `latest` = the offered number). With nothing waiting, it shows the newest installed number of all parts.

- [ ] **Step 1: Write the failing tests:** `test_an_offer_without_a_part_is_packages`, `test_a_state_file_of_stage_1_is_read`, `test_the_part_of_the_offer_reaches_its_helper`, `test_the_list_of_libraries_goes_when_the_vm_asks`, `test_the_list_changes_only_when_the_folder_changes`, `test_one_entity_for_all_parts`, `test_one_press_installs_each_part_that_waits`, `test_the_red_light_of_any_part`, `test_the_ota_and_the_watchdogs_wait_for_any_part`, `test_without_the_python_helper_nothing_changes`, `test_after_an_ota_with_a_new_lock_the_part_has_no_set`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** all tests of the satellite agent. Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): the System OTA client handles more than one part`.

---

### Task 6: Service, routes and the notice of the music player

**Files:**
- Modify: `system_ota/{service,http,look,view}.py`, `agents/server/friday_server_agent/__main__.py`, `agents/server/friday_server_agent/ota/packages.py`, `third_party.json` (music player: `notice`), `tests/agents/{test_system_ota_http,test_system_ota_orchestrator}.py`
- Create: `system_ota/watched.py`, `tests/agents/test_system_ota_watched.py`

**Interfaces:**
- `service.build(...) -> Lanes`. A lane that cannot start (no `uv`, for example) is left out, the log says it, and the others work.
- `PUT /v1/system/packages` gets `part` (default `packages`; another value: 400). `POST /v1/system/action` gets an optional `part`.
- `watched.Watched(fetch, state_path, clock)`; `look(items) -> None`; `notices() -> list[dict]` with `kind="new_version"`, `detail="<name> <version>"`. It reads the public releases of the items that have `"watch": "<owner>/<repo>"` in the inventory, once a day. In this stage: the music player.

- [ ] **Step 1: Write the failing tests:** `test_a_lane_that_cannot_start_leaves_the_others`, `test_an_unknown_part_is_refused`, `test_a_file_is_only_for_the_satellite_of_its_offer` (both parts), `test_a_new_player_is_a_notice_and_never_an_offer`, `test_the_notice_ends_when_the_release_has_that_version`, `test_a_pre_release_is_no_notice`, `test_two_looks_never_run_at_the_same_time_over_the_lanes`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** all `test_system_ota_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): the Python part runs, and a new music player is told`.

---

### Task 7: The server part

**Files:**
- Create: `system_ota/server_part.py`, `tests/agents/test_system_ota_server_part.py`, `voice_gateway/requirements-ota.txt` (the pins of the `ota` items)
- Modify: `agents/server/friday_server_agent/ota/server_install.py`, `tests/agents/test_ota_server_install.py`, `server/image/{Dockerfile,install.sh}`, `system_ota/lanes.py` (the server is one more target of the view, and `Go back`, `Promote` and `Install` reach it), `ota/release.json`, `scripts/check_third_party.py`

**Interfaces:**
- `ServerInstaller.switch_image(tag: str, reason: str) -> dict` (results of `apply()`), `ServerInstaller.system_result() -> dict | None` (what `recover` found for a run of this kind). The run has `kind: "system"`. `_rollback` of this kind: previous image first, then its health, and the snapshot only when that fails (spec §9.5). `recover()` gives nothing to the OTA for it.
- `ServerPart(store, installer, index, flaws, *, alpha: Callable[[], bool], auto, taken, clock, run)`: `look()`, `watch()`, `action(name)`, `target() -> dict`, `sets() -> list[dict]`, `entity() -> dict`.
- Image: `friday:<release>-s<number>`, labels `friday.sha`, `friday.release`, `friday.set`, `friday.lock`. `installed_line("container")` reads the release from the label, and from the tag for an older image. Dockerfile arguments: `BASE` (default `node:24-trixie-slim`) and `SYSTEM_SET` (changes the `apt` layers, which also run `apt-get -y upgrade`).

**Flow:** once a day, and not while an OTA or an image build runs: base digest, `apt-get -s upgrade` in the image of today, `pypi.resolve` with the libraries of today (`ota` items fixed). Something changed → build → tests → `ready`. `ready`, a satellite in alpha (or `Promote`), automatic updates on (or `Install`), 30 min without use, no brain work, no reminder in the next hour, 24 h after the last change → `switch_image`. Its own 48 h of health is its proof. After an OTA the image has no `friday.set`: the next look makes the set again.

- [ ] **Step 1: Write the failing tests** for `server_install.py`: `test_a_system_run_goes_back_to_the_previous_image_and_keeps_the_conversations` (no snapshot rollback is asked), `test_the_snapshot_is_used_when_the_image_does_not_come_back`, `test_an_ota_still_goes_back_with_the_snapshot_first`, `test_no_snapshot_no_change`, `test_a_power_cut_in_the_switch`, `test_the_ota_never_hears_of_a_system_run`, `test_the_installed_release_comes_from_the_label`, `test_an_old_image_without_labels_still_works`; and for `server_part.py`: `test_nothing_new_builds_nothing`, `test_the_ota_items_keep_their_versions`, `test_a_build_that_fails_holds_the_set`, `test_it_waits_30_min_without_use`, `test_one_change_a_day`, `test_with_no_alpha_it_waits_for_the_button`, `test_a_severe_flaw_ignores_the_daily_limit`, `test_48_h_of_health_is_its_proof`, `test_a_failed_set_is_not_built_again_with_the_same_versions`, `test_after_an_ota_the_set_is_made_again`, `test_an_ota_that_waits_goes_first`, `test_the_two_newest_images_and_the_previous_one_stay`, `test_no_build_with_less_than_10_gb_free`, `test_go_back_uses_the_previous_image`.
- [ ] **Step 2: See them fail. Step 3: Implement.** Tests of the new image, with no network: `pip check` (declared exceptions only), the gateway tests of the release, `test_openclaw_pin.sh`, `test_python_version.sh`. **Step 4: Run** them and all `test_ota_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): the System OTA renews the container and goes back without losing conversations`.

---

### Task 8: The libraries of the VM agent

**Files:**
- Modify: `system_ota/server_part.py`, `agents/server/friday_server_agent/ota/server_install.py`, `agents/server/install.sh`, `ota/{self_update.sh,test_self_update.sh}`, `tests/agents/test_system_ota_server_part.py`

**Interfaces:**
- `ServerInstaller.renew_agent(lock_text: str, number: str) -> dict`: the tree of the release of today with another `agents/server/requirements.lock`, given to `self_update.sh` as in `_hand_off`; old tree = the same release with its own lock. The run has `kind: "system"`.
- `agents/server/install.sh` writes the hash of the lock that it installed to `friday_agent_core/LOCK_SHA256`. That file tells if the agent has the set.

- [ ] **Step 1: Write the failing tests:** `test_the_agent_changes_after_the_container`, `test_an_agent_that_does_not_answer_gets_its_old_libraries_back` (in `ota/test_self_update.sh`), `test_the_agent_set_is_resolved_with_its_own_floor`, `test_uv_itself_is_never_changed_by_a_set`, `test_the_ota_never_hears_of_it`, `test_no_change_while_a_satellite_installs`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run.** Expected: PASS. **Step 5: Commit** `feat(server): the libraries of the agent get updates`.

---

### Task 9: Page and `System` entity of the server

**Files:**
- Modify: `custom_components/friday/frontend/{friday-system-ota.js,system-ota-format.js}`, `custom_components/friday/{update.py,system_ota*.py}`, `agents/server/friday_server_agent/capabilities.py`, `tests/frontend/system-ota-*.mjs`, `tests/integration/test_system_ota*.py`

- [ ] **Step 1: Read** how the page shows a target and a set, and the skill `frontend-design`. Keep the look of stage 1.
- [ ] **Step 2: Write the failing tests**, English and Portuguese: each set shows its part; a satellite shows one line for each part with its own `Go back`; the server is a target; `new_version`, "blocked by NAME" and "scores were not compared" have a text; a view of a server of stage 1 (no `parts`) still shows; `Install` on the `System` entity of the server.
- [ ] **Step 3: Implement. Step 4: Run** `node --test tests/frontend/*.mjs` and the integration tests. Expected: PASS. Screenshots in both languages, light and dark, at 375 and 1280 px.
- [ ] **Step 5: Commit** `feat(integration): the parts of the System OTA and the server on the page`.

---

### Task 10: Documents, locks and Dependabot

**Files:**
- Create: `scripts/refresh_locks.py`, `tests/tools/test_refresh_locks.py`, `server/aec/requirements.txt`, `server/asr/requirements.txt`
- Modify: `.github/dependabot.yml`, `server/{aec,asr}/Dockerfile`, `third_party.json`, `scripts/check_third_party.py`, `docs/how-it-works/system-ota.md`, `docs/protocol.md`, `docs/releasing.md`, `docs/release-notes/next.md`, `server/essentials/*` (folder `lanes/` in the backup, if the list names folders)

- [ ] **Step 1: Failing tests, then the script:** `test_it_reads_only_public_sources` (no path of the VM and no address of a house in the script), `test_the_pins_of_the_ota_items_do_not_move`, `test_a_library_never_goes_down`.
- [ ] **Step 2: Dependabot** (`pip`: `/voice_gateway`, `/server/aec`, `/server/asr`), and a test that each `ota` item of the inventory with kind `pip` is in a file that Dependabot reads.
- [ ] **Step 3: Documents** with the skills `writing-friday-how-it-works` and `writing-friday-release-notes`.
- [ ] **Step 4: Run** `check_how_it_works.py`, `check_third_party.py`, `public_surface.py`, `sweep.py`. Expected: OK. **Commit** `docs: Python and server parts of the System OTA`.

---

### Task 11: Rehearsal, reviews and pull request

- [ ] **Step 1: Satellite rehearsal** in the arm64 container of stage 1 with real wheels: prepare, install, way back, `kill -9` in the exchange, OTA with the same lock, OTA with a new lock. Pass: the wake word model loads each time, and the versions are the ones of the state.
- [ ] **Step 2: Server rehearsal on the VM**: look, build and image tests with the real sources, with another image name. Never the container `friday`, its folders or its `.env`. The switch is tested with a second container of a false compose project.
- [ ] **Step 3:** Desk check (house agent `executor-teste-de-mesa`), final review, `test-all.sh`, pull request. Promotion gate:
  - [ ] First Python set on the alpha satellite. Pass: the page shows it, and the time out of service is written in the pull request.
  - [ ] Wake word. Pass: 20 calls from the usual places, the same number of answers as in the 20 calls of the day before.
  - [ ] An OTA after it. Pass: the page shows the same Python set, at once or in some hours.
  - [ ] `Go back` of the Python set. Pass: she answers, and the set is held.
  - [ ] First server set. Pass: she answers by voice and on Telegram, opens a web page, and the time without voice is written in the pull request.
  - [ ] **Ten real conversations of the house**, with music, a timer and a reminder. Pass: the owner finds no difference (spec §17).
  - [ ] `Go back` of the server. Pass: the last conversation before it is still in her memory.
  - [ ] 7 days. Pass: no fault, and no restart in a conversation.

## After this plan

Stage 3 (boot, board and images) is built on this branch. The owner merges it after the gate above.
