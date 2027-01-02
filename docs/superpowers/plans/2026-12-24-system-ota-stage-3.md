# System OTA, stage 3 (boot, board and images): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kernel and Wi-Fi firmware get updates with one try and a way back, the XVF3800 board gets a button, and a new card starts with everything that is already proved.

**Architecture:** The part `boot` is one more lane of stage 2. Its box is the `AptBox` of stage 1, limited to the boot packages. Its root helper imports `friday-system-apply` and adds the kernel folder, the one-time start (`tryboot`) and the confirmation. The part `board` is a button with its own helper. The image builder takes a release and the newest proved set of each part.

**Tech Stack:** as stages 1 and 2, plus `tryboot` and `dfu-util`.

**Spec:** `docs/superpowers/specs/2026-12-23-system-ota-design.md` (§8.3, §8.4, §11, §12, §15)

## Why these two stages are one

1. When a new kernel stops before Linux starts, no program can help. **The way back is a new card, so the newest image is part of the safety of `boot`.**
2. The rehearsal needs a spare card. The new image is what goes on it, so one rehearsal proves both.

## Merge conditions (not start conditions)

The code is written on the branch of stage 2. The owner merges this pull request only after:

1. the promotion gate of stage 2 passed;
2. **the boot rehearsal (Task 7) passed on a spare card of 16 GB or more**, with the owner beside one satellite for about one hour. The card of the house stays out, so nothing in the house can break.

## What was read for this plan (24/12)

In the official image of 06/10/2026 and in the documentation of Raspberry Pi:

- "All Raspberry Pi models support `tryboot`". The flag is cleared before the start, so the next start is the normal one. `tryboot.txt` is read **in the place of** `config.txt`, so it must be a complete file.
- `os_prefix` covers the kernel, the initramfs, `cmdline.txt`, the `.dtb` files and the overlays. It does not name `start.elf`. Overlays come from the folder only when `<folder>/overlays/README` exists.
- **When the kernel or the `.dtb` is not in the folder, the firmware ignores `os_prefix`, and the old kernel starts with no error.** So "it started" proves nothing: the health check reads the version of the kernel that runs.
- The hooks of the kernel packages copy the kernel over the old one at the top of the boot partition, and `KERNEL=no INITRAMFS=no` in the environment stops them. `friday-system-apply` sets both already. By hand they still run, but they change only the top of the partition, and our `config.txt` starts from a folder.
- **`raspi-firmware` copies `start.elf`, `fixup.dat` and `bootcode.bin` each time**, whatever the setting. The documentation does not say if a Pi 3 can try a new `start.elf`. So `raspi-firmware` and `rpi-eeprom` are `notice` in this stage. Case R8 of the rehearsal tells if that can change later.
- One kernel folder needs about 30 to 35 MB (estimate). The boot partition of 512 MB has room for several.

Sources: [boot options](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/config_txt/boot.adoc), [fail-safe updates](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/raspberry-pi/bootflow-eeprom.adoc).

## Global Constraints

- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md`. A reviewer answers each line of the checklist with evidence.
- One pull request (branch `feat/system-ota-boot-images`, built on the branch of stage 2). Notes in `docs/release-notes/next.md`.
- `agents/satellite/friday-system-apply` does not change: the new helper imports it, as the one of stage 2 does.
- `config.txt` changes only after the health check of the new kernel. The files at the top of the boot partition, which came with the card, are never deleted and never changed by us, except `config.txt` and `tryboot.txt`: they are the last way back.
- A kernel package that runs, and the one before it, are never removed.
- Public repository: no address, satellite id, name, installed version or set of a house. Test data is invented.
- New Home Assistant entity: `board_firmware` (update), only on a satellite with the XVF3800. No other. No new setting. The `System` button never writes the board.
- The Jabra firmware stays `notice`.
- Values: health limit 10 min after the start; `panic=10` in the try only; two kernel folders and the files of the card stay; an image is built again when its sets are more than 30 days old and a newer proved one exists.
- New code is typed, in English, and small. The satellite helpers use the standard library only.
- Tests as in stage 2.

## Review Focus

1. The firmware ignores the folder and starts the old kernel: the set is **not** installed, and the page says why (Task 2).
2. A power cut while `config.txt` is written: the partition is FAT, so the old or the new file must be complete (Task 1).
3. The new kernel works but the Wi-Fi does not: the satellite goes back without a network, and with its old Wi-Fi firmware (Task 2).
4. A person runs `apt upgrade` by hand: the satellite still starts (Task 1).
5. A new card starts with a newer set than the alpha satellite has: it must not go back to an older one (Task 6).

## File Structure

| File | Responsibility |
|---|---|
| `agents/satellite/friday-system-boot` | Root helper: kernel folder, one-time start, confirmation, way back |
| `agents/satellite/friday-system-board` | Root helper: save, write, check and restore the XVF3800 |
| `agents/server/friday_server_agent/system_ota/boot_box.py` | Which packages are a `boot` set, and when a satellite can have one |
| `satellite/image/apply_sets.sh` | Puts the proved sets in an image |
| `tools/ops/boot_rehearsal.sh` | The cases of Task 7, one command for each |

---

### Task 1: The kernel folder and the boot files

**Files:**
- Create: `agents/satellite/friday-system-boot` (functions only, no command yet), `tests/agents/test_system_boot.py`

**Interfaces:**
- `BOOT = f"{R}/boot/firmware"`; folder of a kernel: `friday-` + the first 8 characters of the sha256 of its version.
- `make_slot(kernel: str) -> str`: copies `/boot/vmlinuz-<kernel>` as `kernel8.img`, `/boot/initrd.img-<kernel>` as `initramfs8`, the `.dtb` files of the Pi 3 family and `overlays/` with `README` from `/usr/lib/linux-image-<kernel>/`, and `cmdline.txt` of the running system. Checks each copy by its sha256. Returns the name of the folder.
- `render(config: str, slot: str | None) -> str`: the same `config.txt` with one block at its end; with `None`, without the block:

```
# friday-system-ota begin
[all]
os_prefix=friday-1a2b3c4d/
# friday-system-ota end
```

- `write_boot_file(name: str, text: str)`: writes `<name>.new`, `fsync`, renames, `sync` of the file system, reads again and compares.
- `running() -> tuple[str, bool]`: `/proc/sys/kernel/osrelease`, and whether `/proc/device-tree/chosen/bootloader/tryboot` says 1.

- [ ] **Step 1: Write the failing tests** on a false root: `test_a_slot_has_every_file_that_the_prefix_covers`, `test_a_slot_without_the_overlay_readme_is_refused`, `test_the_lines_of_the_owner_in_config_txt_stay` (byte by byte outside the block, also with CRLF and with a last line without an end), `test_two_calls_give_the_same_config`, `test_a_config_that_already_has_an_os_prefix_is_refused`, `test_a_try_has_panic_10_and_the_confirmed_one_does_not`, `test_a_cut_while_writing_leaves_a_complete_file` (one case for each step of `write_boot_file`), `test_no_room_refuses_before_the_first_write`, `test_the_files_of_the_card_are_never_touched`, `test_after_apt_by_hand_the_config_still_names_our_folder`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): kernel folders on the boot partition`.

---

### Task 2: The helper of the part `boot`

**Files:**
- Modify: `agents/satellite/friday-system-boot`, `tests/agents/test_system_boot.py`, `agents/satellite/{friday-ota-apply,friday-system-recover.service,sudoers.friday-satellite-agent}`, `ota/release.json`, `satellite/image/{stage.sh,customize-chroot.sh,verify_image.sh}`

**Interfaces:**
- Commands and messages of `friday-system-apply`: `prepare`, `install <set>`, `go-back`, `recover`. State file: `/var/lib/friday/system-ota-boot.json`.
- It loads `friday-system-apply` as a module and replaces, in that module only: `STATE`, `SETS` (`/var/lib/friday/system-boot`), `UNIT`, `reboot`, `healthy` and `way_back`.
- Order of `install`: way back (`dpkg-repack` of the firmware packages; an old kernel package stays installed, so it needs none) → `apt` → folder → `tryboot.txt` → step `reboot` → `systemctl reboot --reboot-argument="0 tryboot"` → health → `config.txt` → delete `tryboot.txt` → `installed`.
- Health = stage 1 + `running()[0]` is the kernel of the set.
- Way back: when the new kernel runs, first a normal reboot (step `return_boot`), then the old packages, restart, health.

- [ ] **Step 1: Write the failing tests:** `test_a_good_kernel_is_confirmed`, `test_the_old_kernel_that_runs_is_a_failure` (Review Focus 1), `test_a_failed_health_starts_the_old_kernel_and_puts_the_wifi_firmware_back`, `test_the_packages_go_back_only_on_the_old_kernel`, `test_a_power_cut_at_each_step`, `test_config_txt_changes_only_after_the_health`, `test_the_running_kernel_is_never_removed`, `test_two_kernels_stay`, `test_go_back_uses_the_previous_folder`, `test_go_back_of_the_first_set_uses_the_files_of_the_card`, `test_a_release_that_goes_back_still_starts`, `test_a_set_with_only_wifi_firmware_needs_no_new_folder`, `test_the_other_parts_wait_for_it`, `test_never_more_than_two_reboots_of_a_way_back`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** the new tests and all tests of the helpers and of the image. Expected: PASS.
- [ ] **Step 5: Commit** `feat(satellite): a new kernel starts one time before it stays`.

---

### Task 3: The server and the client side of `boot`

**Files:**
- Create: `system_ota/boot_box.py`, `tests/agents/test_system_ota_boot_box.py`
- Modify: `system_ota/{lanes,packages,service}.py`, `agents/server/friday_server_agent/ota/notify.py`, `agents/common/friday_agent_core/{system_ota.py,third_party.json}`, `agents/satellite/friday_satellite_agent/system_ota.py`, their tests

**Interfaces:**
- `PARTS = ("packages", "python", "boot")`. `BOOT_PACKAGES` of stage 1 stays: the lane `packages` never touches them. `NOTICE_PACKAGES = ("raspi-firmware", "rpi-eeprom")`: no lane installs them; a new version is a `new_version` notice.
- `AptBox(..., only: tuple[str, ...] | None = None, never: tuple[str, ...] = BOOT_PACKAGES)`; `BootBox(AptBox)`: `part = "boot"`, `only` = the boot packages without `NOTICE_PACKAGES`, and only the flavour of the kernel that the satellite runs. Its sets always end with a reboot.
- The package list of the lane is the one of `packages`: the satellite sends it one time, and both lanes read it.
- The status has `parts.boot` = `{"set", "sha256", "can_back", "kernel"}`.

- [ ] **Step 1: Write the failing tests:** `test_a_boot_package_is_in_one_lane_only`, `test_the_kernel_of_another_board_is_not_in_the_set` (`rpi-2712`), `test_raspi_firmware_is_a_notice_and_never_installs`, `test_boot_waits_while_another_part_is_in_proof_on_that_satellite`, `test_one_alpha_at_a_time_gets_a_kernel` (the second one waits for 1 h of health of the first), `test_a_model_that_is_not_a_pi_3_waits_for_the_button`, `test_no_answer_after_a_kernel_says_unplug_it_once`, `test_a_severe_flaw_of_the_kernel_does_not_wait_for_the_other_lanes`, `test_a_satellite_of_stage_2_gets_no_boot_set`, and in the client `test_the_boot_part_reaches_its_helper`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** them and the random sequences with three lanes. Expected: PASS.
- [ ] **Step 5: Commit** `feat: kernel and Wi-Fi firmware sets`.

---

### Task 4: The button of the XVF3800

**Files:**
- Create: `agents/satellite/friday-system-board`, `tests/agents/test_system_board.py`
- Modify: `third_party.json` (the firmware: public address, sha256, version, variant, of the one in use; `dfu-util` for the board `xvf3800`), `agents/satellite/friday_satellite_agent/{system_ota.py,capabilities.py}`, `agents/server/friday_server_agent/system_ota/{http,service}.py`, `custom_components/friday/update.py`, their tests

**Interfaces:**
- The offered version is the one that the inventory of the release names: the maker signs nothing, so a person looks before a pull request brings a new one. The VM downloads it one time, checks the sha256, and gives it by `GET /v1/system/board/{sha256}` to a satellite with that board. A newer release of the maker is a `new_version` notice (`watch`).
- Commands: `write <file.json> <folder>`, `recover`. State file: `/var/lib/friday/system-ota-board.json`.
- Order of `write`: refuse with low voltage, in a conversation, with another variant or without the file of the version in use → save the parameters (`xvf_host.py`) → stop the program → `dfu-util`, alternative setting 1 → wait for the USB → version, microphone at real time, parameters. A failure writes the file of the version in use again.

- [ ] **Step 1: Write the failing tests** (false `dfu-util` and `xvf_host.py`): `test_no_button_without_the_board`, `test_the_system_button_never_writes_the_board`, `test_low_voltage_refuses`, `test_another_variant_refuses`, `test_without_a_file_of_the_version_in_use_nothing_starts`, `test_a_failed_check_writes_the_old_firmware`, `test_the_parameters_come_back`, `test_a_board_that_does_not_come_back_is_told_as_urgent`, `test_the_usb_watchdog_does_not_reboot_meanwhile`, `test_the_same_version_shows_nothing_to_install`, `test_a_power_cut_in_the_write_is_told_at_the_next_start`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: firmware of the XVF3800 by the button, with a way back`.

---

### Task 5: Images with the proved sets

**Files:**
- Create: `satellite/image/apply_sets.sh`, `tests/agents/test_ota_image_sets.py`
- Modify: `agents/server/friday_server_agent/ota/{image,orchestrator}.py`, `system_ota/lanes.py`, `satellite/image/{build.sh,stage.sh,verify_image.sh,smoke_boot.sh,make_manifest.py}`

**Interfaces:**
- `Lanes.proved() -> dict[str, str]`: for each part, the newest set that a stable satellite can have now. The server is not part of it.
- `ImageBuilder.start(tag, sha, sets: dict[str, str] | None = None)`. Name with sets: `friday-satellite-<tag>-s<number>`, the number being the newest of them. `retain()` keeps the two newest builds, of both name forms.
- `apply_sets.sh <payload>` runs in the chroot after `customize-chroot.sh`: `apt` offline from the frozen files for `packages` and `boot`, the wheels for `python`, one kernel folder with its confirmed `config.txt`, and the state file of each part (`installed`, no way back).

- [ ] **Step 1: Write the failing tests:** `test_the_image_takes_the_newest_proved_set_of_each_part`, `test_a_set_in_proof_never_enters_an_image`, `test_with_no_proved_set_the_image_is_as_today`, `test_an_image_older_than_30_days_with_a_newer_set_is_built_again`, `test_no_build_while_a_set_is_tested_or_installed`, `test_the_name_has_both_numbers`, `test_retention_reads_old_and_new_names`, `test_home_assistant_shows_old_and_new_names`, `test_verify_compares_each_version_with_its_set`, `test_the_image_has_no_list_of_the_house`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Run** them and the image tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(image): a new card starts with the proved sets`.

---

### Task 6: New satellite and new hardware

**Files:**
- Modify: `system_ota/{lanes,rules}.py`, `tests/agents/test_system_ota_lanes.py`, `satellite/image/README.md`

- [ ] **Step 1: Write the failing tests:** `test_a_new_card_says_its_sets_and_gets_only_newer_ones`, `test_a_new_card_goes_directly_to_the_newest_proved_set`, `test_a_card_with_a_set_that_the_server_does_not_know_gets_the_next_one` (server restored from a backup), `test_a_card_never_goes_to_an_older_set`, `test_the_first_satellite_of_a_model_is_told_as_the_first`.
- [ ] **Step 2: See which ones fail** (some rules of stage 1 can cover them already: then the test stays and no code changes). **Step 3: Implement. Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): new cards join the System OTA at their own sets`.

---

### Task 7: The rehearsal script (the owner runs it with us before the merge)

**Files:**
- Create: `tools/ops/boot_rehearsal.sh`, `tests/tools/test_boot_rehearsal.py`, `docs/research/2026-12-24-system-ota-boot/README.md` (a table with empty results)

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
| R9 real set | the helper installs a real set, then `go-back` | Both work, and the time out of service is written |

- [ ] **Step 1: The script**: `boot_rehearsal.sh <case> [--check]`. `--check` tells what the case would write. It refuses on a card without the mark file that the rehearsal card gets (`/etc/friday-rehearsal`), so it can never run on a card of the house. Tests: `test_it_refuses_without_the_mark`, `test_check_writes_nothing`, `test_every_case_of_the_table_exists`.
- [ ] **Step 2: Commit** `test(satellite): boot rehearsal for a spare card`.

R1, R3, R5, R6 or R7 fails: the part `boot` does not ship, and the kernel comes only with a new card. R4 needs an unplug: this is a known limit, written on the page.

---

### Task 8: Page, documents, reviews and pull request

- [ ] **Step 1: Page** (skill `frontend-design`): `boot` as one more part, "unplug it once", the board and its version. Tests in both languages, first failing.
- [ ] **Step 2: Documents:** `docs/how-it-works/{system-ota,satellite-error-light}.md`, `docs/protocol.md`, `satellite/image/README.md`, `docs/release-notes/next.md`.
- [ ] **Step 3: Image build on the VM** with invented proved sets, into a work folder and never into the share: verify and smoke test pass.
- [ ] **Step 4:** Desk check (house agent `executor-teste-de-mesa`), final review, `test-all.sh`, pull request with both merge conditions at its top. Promotion gate, on the alpha satellite, **with a person in the house**:
  - [ ] First kernel set. Pass: the page shows it, she answers, and the time out of service is written in the pull request.
  - [ ] Microphone, Wi-Fi and music for 7 days on the new kernel. Pass: capture rate, reconnections and wake word rate in their normal range.
  - [ ] `Go back`. Pass: the previous kernel runs.
  - [ ] `Board firmware` writes **the same version** again on the XVF3800, with the owner beside it. Pass: version, microphone and light as before.
  - [ ] The image of the release has both numbers in its name, and its smoke test passes.

## Known limits that stay

- A kernel that stops before Linux starts needs a person to unplug the satellite one time (R4).
- A new Pi firmware (`raspi-firmware`) comes only with a new card.
- The Jabra firmware has no way back and stays a notice.
