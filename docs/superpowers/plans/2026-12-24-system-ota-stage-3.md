# System OTA, stage 3 (boot, board and images): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kernel and firmware get updates with one try and a way back, the XVF3800 board gets a button, and a new card starts with everything that is already proved.

**Architecture:** The part `boot` is a lane of stage 2. The satellite puts the new kernel in a folder of its own on the boot partition, starts it one time (`tryboot`), and changes `config.txt` only after the health check. The part `board` is a button only. The image builder takes a release and the newest proved set of each part.

**Tech Stack:** as stages 1 and 2, plus `tryboot`, `raspi-firmware`, `dfu-util`.

**Spec:** `docs/superpowers/specs/2026-12-23-system-ota-design.md` (§8.3, §8.4, §11, §15)

## Why these two stages are one

The spec had images as stage 4. They join here for three reasons:

1. When a new kernel stops before Linux starts, no program can help. **The way back is a new card, so the newest image is part of the safety of `boot`.**
2. The rehearsal needs a spare card. The new image is what goes on it, so one rehearsal proves both.
3. The image must be born with the boot settings that `boot` needs. Two stages would change `customize-chroot.sh` and its checks two times.

## Start conditions

- Stage 2: a Python set and a server set passed their gates.
- **The owner has a spare card of 16 GB or more, and one hour beside one satellite** for Task 2. Without it, stop after Task 1.

## What was read for this plan (24/12)

In the official image of 06/10/2026 and in the documentation of Raspberry Pi:

- The hooks of the kernel packages copy the kernel over the old one in the boot partition. They do nothing when `/etc/default/raspi-firmware` has `KERNEL` and `INITRAMFS` with a value other than `auto`.
- **The package `raspi-firmware` ignores that setting.** Its install script copies `start.elf`, `fixup.dat` and `bootcode.bin` to the boot partition each time.
- "All Raspberry Pi models support `tryboot`". The flag is cleared before the start, so the next start is the normal one. `tryboot.txt` is read **in the place of** `config.txt`, so it must be a complete file.
- `os_prefix` covers the kernel, the initramfs, `cmdline.txt`, the `.dtb` files and the overlays. It does not name `start.elf`.
- **When the kernel or the `.dtb` is not found in the folder, the firmware ignores `os_prefix`, and the old kernel starts with no error.** So "it started" proves nothing: the health check must read the version of the kernel that runs.
- Overlays come from the folder only when `<folder>/overlays/README` exists.
- The documentation does not say if a Pi 3 reads `tryboot.txt` before it loads `start.elf`. Task 2 answers it.
- One kernel folder needs about 30 to 35 MB (estimate from the sizes in the image). The boot partition of 512 MB has room for several.

Sources: [boot options](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/config_txt/boot.adoc), [fail-safe updates](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/raspberry-pi/bootflow-eeprom.adoc).

## Global Constraints

- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md`. A reviewer answers each line of the checklist with evidence.
- Two pull requests: Tasks 1 to 5 (branch `feat/system-ota-boot`), Tasks 6 to 9 (branch `feat/system-ota-images`). Notes go in `docs/release-notes/next.md`.
- **No satellite of the house gets a kernel before Task 2 passed on the spare card.**
- `config.txt` changes only after the health check of the new kernel. The files at the top of the boot partition, which came with the card, are never deleted: they are the last way back.
- Public repository: no address, satellite id, name, installed version or set of a house. Test data is invented.
- New Home Assistant entity: `board_firmware` (update), only on a satellite with the XVF3800. No other. No new setting. The `System` button never writes the board.
- The Jabra firmware stays `notice`.
- Values: health limit 10 min after the start; `panic=10` in the try only; two kernel folders and the files of the card stay; image again after 30 days with an older set.
- Tests as in stage 1.

## Review Focus

1. The firmware ignores the folder and starts the old kernel: the set is **not** installed, and the page says why.
2. A power cut while `config.txt` is written: the partition is FAT, so the old or the new file must be complete.
3. The new kernel works but the Wi-Fi does not: the satellite goes back without a network.
4. A person runs `apt upgrade` by hand: the satellite still starts.
5. A new card starts with a newer set than the alpha satellite has: it must not go back to an older one.

## File Structure

| File | Responsibility |
|---|---|
| `agents/satellite/system/boot.py` | Kernel folder, `tryboot.txt`, confirm, go back |
| `agents/satellite/system/board.py` | Save, write, check and restore the XVF3800 |
| `agents/server/friday_server_agent/system_ota/boot_part.py` | Which packages are a `boot` set, and their tests |
| `satellite/migrations/0013_boot_folders.sh` | Turns off the hooks |
| `satellite/image/apply_sets.sh` | Puts the proved sets in an image |
| `tools/ops/boot_rehearsal.sh` | The cases of Task 2, one command for each |

---

### Task 1: The kernel folder, in tests only

**Files:**
- Create: `agents/satellite/system/boot.py`, `tests/agents/test_system_apply_boot.py`

**Interfaces:**
- `slot_name(kernel: str) -> str` = `friday-` + the first 8 characters of the sha256 of the kernel version.
- `make_slot(kernel, boot, root) -> Slot(path, files: dict[str, sha256])`: `kernel8.img`, `initramfs8`, the `.dtb` files of the Pi 3, `overlays/` with `README`, `cmdline.txt`.
- `render(config: str, slot: str | None) -> str`: the same `config.txt` with one block at the end:

```
# friday-system-ota begin
[all]
os_prefix=friday-1a2b3c4d/
# friday-system-ota end
```

- `write_boot_file(path, text)`: writes `<name>.new`, `fsync`, renames, `sync -f`, reads again and compares.
- `running(proc) -> Running(kernel, tried: bool)`: `/proc/sys/kernel/osrelease` and the `tryboot` flag of the device tree.

- [ ] **Step 1: Write the failing tests** on a false root: `test_a_slot_has_every_file_that_the_prefix_covers`, `test_a_slot_without_the_overlay_readme_is_refused`, `test_the_lines_of_the_owner_in_config_txt_stay` (byte by byte outside the block), `test_two_calls_give_the_same_config`, `test_a_try_has_panic_10_and_the_confirmed_one_does_not`, `test_a_cut_while_writing_leaves_a_complete_file` (one case for each step of `write_boot_file`), `test_no_room_refuses_before_the_first_write`, `test_the_files_of_the_card_are_never_deleted`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): kernel folders on the boot partition`. Nothing uses them yet.

---

### Task 2: Rehearsal on a spare card (with the owner)

**Files:**
- Create: `tools/ops/boot_rehearsal.sh`, `docs/research/<date>-system-ota-boot/README.md`

The owner puts the spare card in one satellite. The card of the house stays out, so nothing in the house can break. The script prepares each case, says what the owner must do, and reads the result after the start.

| Case | How | Pass |
|---|---|---|
| R1 good kernel | another version of the kernel in a folder | The new version runs, the flag is there, and a normal reboot gives the old one |
| R2 after the confirmation | `config.txt` with the folder | Three normal reboots give the new version |
| R3 no kernel in the folder | the folder with no `kernel8.img` | The old version runs, and the check says "not the new kernel" |
| R4 kernel that does not start | a file of zeros | Unplug and plug one time: the old version runs. Write if it came back without the unplug |
| R5 kernel that stops with a panic | `init=/bin/false` in the `cmdline.txt` of the folder | It comes back alone in less than 2 min |
| R6 new kernel without network | the Wi-Fi driver is blocked | The old version runs again, with no help |
| R7 power cut in the try | the owner unplugs it | The old version runs |
| R8 which `start.elf` | `start_file` and `fixup_file` in `tryboot.txt` point to copies in the folder; `vcgencmd version` | Write if the Pi 3 uses the copy |

- [ ] **Step 1: Write the script and its dry run** (`--check` tells what each case would write).
- [ ] **Step 2: Run the cases with the owner.** Write each result, with the time without service.
- [ ] **Step 3: Decide.** R1, R3, R5, R6 or R7 fails: stop this plan and tell the owner; the kernel stays with the image only. R4 needs an unplug: this is a known limit, written on the page. **R8 decides `raspi-firmware`:**
  - The copy is used: the firmware is tried as the kernel (Task 3 as written).
  - The copy is not used: a bad `start.elf` has no way back. Then `raspi-firmware` gets the mode `notice`, and a new version comes only with a new card.
- [ ] **Step 4: Commit** `docs: boot rehearsal on a spare card`.

---

### Task 3: The part `boot`

**Files:**
- Modify: `agents/satellite/friday-system-apply`, `agents/satellite/system/{boot,common}.py`, `friday_agent_core/system_ota.py` (`PARTS`), `ota/release.json`
- Create: `satellite/migrations/0013_boot_folders.sh`

**Interfaces:**
- Commands of stage 2 with `--part boot`. Steps in `system-ota.json`: `back`, `apt`, `slot`, `try`, `prove`, `confirm`, `return`.
- Order: way back of the Wi-Fi firmware (`dpkg-repack`) → `apt` (the new kernel stays **beside** the old one) → folder → `tryboot.txt` → `reboot '0 tryboot'` → health → `config.txt`.
- Health = health of stage 1 + `running().kernel` is the kernel of the set.

- [ ] **Step 1: Write the failing tests:** `test_a_good_kernel_is_confirmed`, `test_the_old_kernel_that_runs_is_a_failure` (Review Focus 1), `test_a_start_without_the_flag_goes_back`, `test_a_failed_health_reboots_to_the_old_kernel_and_puts_the_wifi_firmware_back`, `test_a_power_cut_in_each_step`, `test_the_running_kernel_is_never_removed`, `test_two_kernels_stay`, `test_apt_by_hand_leaves_the_boot_partition_as_it_was`, `test_the_migration_turns_off_the_hooks_and_changes_no_boot_file`, `test_a_release_that_goes_back_still_starts`, `test_bootcode_that_differs_is_told_before` (spec §8.3).
- [ ] **Step 2: Run them, see them fail. Step 3: Implement.** `raspi-firmware` installs last, after `confirm`, and only when Task 2 R8 allows it: the helper compares `start.elf` of the package with the tried copy (same sha256) before.
- [ ] **Step 4: Run** the new tests and all tests of the helper. Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): a new kernel starts one time before it stays`.

---

### Task 4: The server side of `boot`

**Files:**
- Create: `system_ota/boot_part.py`, `tests/agents/test_system_ota_boot_part.py`
- Modify: `system_ota/{lanes,packages,look}.py`, `ota/notify.py`

**Interfaces:**
- `BOOT_PACKAGES` of stage 1 stays: the lane `packages` never touches them. The lane `boot` takes only them, for the flavour of the kernel that runs (`rpi-v8`).
- Order of the lanes: `packages`, `python`, `player`, `boot`.

- [ ] **Step 1: Write the failing tests:** `test_boot_packages_are_in_one_lane_only`, `test_the_kernel_of_another_board_is_not_in_the_set` (`rpi-2712`), `test_boot_waits_while_another_part_is_in_proof_on_that_satellite`, `test_one_alpha_at_a_time_gets_a_kernel` (two alphas: the second one waits for 1 h of health of the first), `test_no_answer_after_a_kernel_says_unplug_it_once`, `test_a_severe_flaw_of_the_kernel_does_not_wait_for_the_other_lanes`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run** them and the random sequences with four lanes. Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): kernel and firmware sets`.

---

### Task 5: First pull request

- [ ] **Step 1: Page and documents** (`system-ota.md`, `satellite-error-light.md`, `docs/protocol.md`, `next.md`). The page says when a satellite must be unplugged one time.
- [ ] **Step 2: The final helper on the spare card**, cases R1, R3, R6 and R7 again, with a real set.
- [ ] **Step 3:** Desk check, final review, `test-all.sh`, pull request. Gate, on the alpha satellite, **with a person in the house**:
  - [ ] First kernel set. Pass: the page shows it, she answers, and the time out of service is written in the pull request.
  - [ ] Microphone, Wi-Fi and music for 7 days on the new kernel. Pass: capture rate, reconnections and wake word rate in their normal range.
  - [ ] `Go back`. Pass: the previous kernel runs.

---

### Task 6: The button of the XVF3800

**Files:**
- Create: `agents/satellite/system/board.py`, `tests/agents/test_system_apply_board.py`
- Modify: `vault/manifest.json` (the firmware in use and its tool), `third_party.json`, `agents/satellite/friday_satellite_agent/system_ota.py`, `custom_components/friday/update.py`

**Interfaces:**
- The offered version is the one in the vault of the release. A new version of the maker gives a notice on the page, and a pull request brings it. Reason: the maker signs nothing, so a person must look.
- `board.write(new, current) -> Result`: refuse with low voltage or in a conversation; save the parameters; write with `dfu-util`, alternative setting 1, the same variant; wait for the USB; check version, capture at real time, and parameters. A failure writes `current` again.

- [ ] **Step 1: Write the failing tests** (false `dfu-util`): `test_no_button_without_the_board`, `test_the_system_button_never_writes_the_board`, `test_low_voltage_refuses`, `test_another_variant_refuses`, `test_a_failed_check_writes_the_old_firmware`, `test_a_board_that_does_not_come_back_is_told_as_urgent`, `test_the_usb_watchdog_does_not_reboot_meanwhile`, `test_the_same_version_shows_nothing_to_install`.
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: firmware of the XVF3800 by the button, with a way back`.

---

### Task 7: Images with the proved sets

**Files:**
- Create: `satellite/image/apply_sets.sh`, `tests/agents/test_ota_image_sets.py`
- Modify: `agents/server/friday_server_agent/ota/image.py`, `satellite/image/{build.sh,customize-chroot.sh,verify_image.sh,smoke_boot.sh,make_manifest.py}`

**Interfaces:**
- `ImageBuilder.start(tag, sha, sets: dict[str, str] | None)`. Name: `friday-satellite-<tag>-s<number>`, where the number is the newest of the sets. `retain()` keeps the two newest builds.
- `Lanes.proved() -> dict[str, str]`: the newest set of each part that a stable satellite can have now.
- The image has `system-ota.json` with the set of each part, the hooks of Task 3 turned off, and one kernel folder, confirmed.

- [ ] **Step 1: Write the failing tests:** `test_the_image_takes_the_newest_proved_set_of_each_part`, `test_a_set_in_proof_never_enters_an_image`, `test_with_no_proved_set_the_image_is_as_today`, `test_an_image_older_than_30_days_with_a_newer_set_is_built_again`, `test_no_build_while_a_set_is_tested_or_installed`, `test_the_name_has_both_numbers`, `test_the_list_in_home_assistant_reads_old_and_new_names`, `test_the_image_has_no_list_of_the_house` (sweep of the image).
- [ ] **Step 2: Run them, see them fail. Step 3: Implement.** The sets install in the chroot from the frozen files, with `apt` offline, as on a satellite. `verify_image.sh` compares each installed version with the set. **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(image): a new card starts with the proved sets`.

---

### Task 8: New satellite and new hardware

**Files:**
- Modify: `system_ota/{lanes,rules}.py`, `tests/agents/test_system_ota_rules.py`, `docs/how-it-works/system-ota.md`, `satellite/image/README.md`

- [ ] **Step 1: Write the failing tests:** `test_a_new_card_says_its_sets_and_gets_only_newer_ones`, `test_a_new_card_goes_directly_to_the_newest_proved_set`, `test_a_card_with_a_set_that_the_server_does_not_know_gets_the_next_one` (server restored from a backup), `test_a_card_never_goes_to_an_older_set`, `test_the_first_satellite_of_a_model_is_told_as_the_first`, `test_a_model_without_a_test_gets_no_kernel_by_itself` (a Pi that is not a Pi 3: `boot` waits for the button).
- [ ] **Step 2: Run them, see them fail. Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): new cards join the System OTA at their own sets`.

---

### Task 9: Second pull request

- [ ] **Step 1: Documents:** the stage table of `system-ota.md` is all **Done**; the steps for a new card in `satellite/image/README.md`; `next.md`.
- [ ] **Step 2: Real image on the spare card**, with the owner: write it, start, pair it with a test name, and remove it. Pass: the page shows the sets of the image, and nothing is offered again.
- [ ] **Step 3:** Desk check, final review, `test-all.sh`, pull request. Gate:
  - [ ] `Board firmware` writes **the same version** again on the XVF3800, with the owner beside it. Pass: version, microphone and light as before.
  - [ ] The image of the release has both numbers in its name, and its smoke test passes.
  - [ ] A new card at the next opportunity. Pass: it needs no first set of 110 packages.

## Known limits that stay

- A kernel that stops before Linux starts needs a person to unplug the satellite one time (R4).
- `bootcode.bin` of a Pi 3 is read first and may have no way back. It changes rarely, and the page tells it before.
- The Jabra firmware has no way back and stays a notice.
