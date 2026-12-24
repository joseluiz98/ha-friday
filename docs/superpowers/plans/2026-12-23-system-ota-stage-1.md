# System OTA, stage 1 (packages) and page languages: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The satellites install operating system packages by themselves, alpha first, with a way back, and the owner sees and controls it on a page in his language.

**Architecture:** The VM agent closes a *set*: a frozen package index plus the files. For each satellite it asks `apt` (isolated, on a copy of the satellite's package status) what that set changes there. The satellite agent downloads the files at a safe moment, and a root helper installs, proves the health and goes back. Pure rules (numbering, proof, severity) are apart from the code that does I/O.

**Tech Stack:** Python 3.13 standard library + aiohttp (agents), `apt`/`dpkg`/`dpkg-repack`, Home Assistant custom integration, plain JavaScript modules, pytest, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-23-system-ota-design.md` (§15, stage 1)

## Global Constraints

- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md`. A reviewer answers each line of the checklist with evidence.
- Task 1 is one pull request (branch `feat/page-languages`). Tasks 2 to 12 are a second one (branch `feat/system-ota-packages`), from `origin/master`; Task 11 brings `feat/page-languages` in when it is not merged yet, and the branch is rebased after that merge. Never edit production, push to master, merge or tag.
- Public repository: no address, satellite id, name, installed version or set of a house, in code, tests, docs or commits. Test data is invented.
- No paid model in any test. No new voice tool, and no text that the models read.
- Stage 1 does **not** touch: kernel, Pi firmware, Wi-Fi firmware, Python libraries, Sendspin, server image, XVF3800 firmware. Entities `Board firmware` and `System` of the server belong to later stages.
- Update protocol v1 (`/v1/ota/*`, `tests/contract/update_v1`) does not change.
- New Home Assistant entities in this stage: `system` (update, each satellite) and `system_ota_status` (sensor, server). No other.
- Values: look every 6 h; idle 30 min; no start with a reminder or alarm in the next 60 min; 2 installations a day for each satellite; proof 48 h, severe 24 h; alpha not seen for 7 days does not count; fault during the proof 10 min; health limit 3 min, 10 min after a reboot; no safe moment 3 days; held 14 days; 6 tries to find a guilty package; no answer 15 min after a reboot; VM work 1 core and 2 GB.
- Names: "OTA" is our software. "System OTA" or "sOTA" is this. Telegram texts are in Portuguese and use the room, not the device name.
- Tests: `bash scripts/test.sh <file>` (runs on the VM), `node --test tests/frontend/*.mjs`, and `bash scripts/test-all.sh` before each pull request. Never run two heavy jobs on a Pi.
- Commits in English, one for each task or more, with the attribution line of the session.

## Review Focus

1. The VM is off, or answers with an error, between the download and the end of an installation: the satellite finishes or goes back alone, and reports later.
2. The clock of a Pi 3 starts wrong after a power cut (no clock battery): daily limit, reminder rule and proof must use the VM clock.
3. The owner runs `apt` by hand, or `dpkg` is locked or half configured, when an installation starts: refuse and try later; never kill it.
4. A satellite is removed from the house, or an old record stays in the state: it never counts as a tester and never blocks a set.
5. The card is almost full: refuse before the first change, and tell it.

## File Structure

| File | Responsibility |
|---|---|
| `custom_components/friday/frontend/i18n.js` | Choose language and text (shared by both pages) |
| `custom_components/friday/page_titles.py` | Sidebar titles and their registration |
| `agents/common/friday_agent_core/third_party.json`, `scripts/check_third_party.py` | Inventory and its CI check |
| `agents/common/friday_agent_core/system_ota.py` | Constants, set numbers, wire validation |
| `agents/server/friday_server_agent/system_ota/proof.py` | Pure rules: channels, proof, held, limits |
| `agents/server/friday_server_agent/system_ota/flaws.py` | Security and severe |
| `agents/server/friday_server_agent/system_ota/packages.py` | Isolated `apt`, frozen index, package files |
| `agents/server/friday_server_agent/system_ota/store.py` | State, set records, events, cleaning |
| `agents/server/friday_server_agent/system_ota/orchestrator.py` | Look, close, offer, report, actions, view |
| `agents/server/friday_server_agent/system_ota/http.py` | Routes for satellites and for the page |
| `agents/satellite/friday-system-apply` | Root helper: prepare, install, prove, go back, recover |
| `agents/satellite/friday_satellite_agent/system_ota.py` | Client: status, safe moment, download, reports |
| `agents/satellite/friday-error-light` | Red light without our program |
| `custom_components/friday/system_ota_panel.py`, `frontend/friday-system-ota.js`, `frontend/system-ota-format.js` | The page |

---

### Task 1: Languages of the pages, applied to the label page (own pull request)

**Files:**
- Create: `custom_components/friday/frontend/i18n.js`, `custom_components/friday/page_titles.py`, `tests/frontend/i18n.test.mjs`, `tests/integration/test_page_titles.py`
- Modify: `custom_components/friday/frontend/labels-format.js`, `frontend/friday-labels.js`, `labels_panel.py`, `__init__.py`, `tests/frontend/labels-format.test.mjs`, `tests/frontend/labels-page.test.mjs`, `tests/integration/test_labels_panel.py`, `docs/how-it-works/voice-clip-labels.md`

**Interfaces:**
- Produces (JS): `pickLanguage(language) -> "en" | "pt-BR"`; `translator(texts, language) -> t(key, vars = {})`, where `texts = {en: {...}, "pt-BR": {...}}`, `{name}` is replaced, and a missing key falls back to English and then to the key.
- Produces (Python): `TITLES: dict[str, dict[str, str]]` with `"labels": {"en": "Voice clip labels", "pt-BR": "Rótulos de voz"}`; `page_title(page: str, language: str) -> str`; `async_register_page(hass, *, page, url_path, webcomponent, script, icon, version) -> None` (admin only).
- `labels-format.js` functions that return text take `t` as the last argument: `kindLabel(kind, t)`, `clipTitle(clip, language)`, `clipSubtitle(clip, t, language)`, `errorText(err, t)`, `listenSources(clip, t)`. `KINDS`, `KIND_CHIPS` and `QUESTIONS` keep their values and hold text **keys**.

- [ ] **Step 1: Write the failing tests**

```js
// tests/frontend/i18n.test.mjs
test("Portuguese of any region is pt-BR, everything else is English", () => {
  for (const l of ["pt-BR", "pt", "pt-PT"]) assert.equal(pickLanguage(l), "pt-BR");
  for (const l of ["en", "en-GB", "de", "", undefined]) assert.equal(pickLanguage(l), "en");
});
test("a missing text falls back to English, then to the key", () => {
  const t = translator({ en: { a: "A {n}", b: "B" }, "pt-BR": { a: "Á {n}" } }, "pt");
  assert.equal(t("a", { n: 2 }), "Á 2");
  assert.equal(t("b"), "B");
  assert.equal(t("zzz"), "zzz");
});
test("both languages of the label page have the same keys, none empty", () => {
  assert.deepEqual(Object.keys(TEXTS["pt-BR"]).sort(), Object.keys(TEXTS.en).sort());
  for (const l of ["en", "pt-BR"]) for (const v of Object.values(TEXTS[l])) assert.ok(v.trim());
});
```

In `labels-page.test.mjs`: the page with `hass.language = "pt-BR"` shows `Rótulos de voz` and `Escute e pontue`; with `"en"` it shows `Voice clip labels` and has none of `/Rótulos|Salvar|Não sei|Trecho/`; when `hass.language` changes on an open page, it draws again and keeps the selected clip.

```python
# tests/integration/test_page_titles.py
def test_title_follows_the_system_language():
    assert page_title("labels", "pt-BR") == "Rótulos de voz"
    assert page_title("labels", "pt") == "Rótulos de voz"
    assert page_title("labels", "de") == "Voice clip labels"

async def test_title_changes_with_the_system_language(hass):
    # setup with "en", then hass.config.async_update(language="pt-BR")
    assert panel(hass).sidebar_title == "Rótulos de voz"
    assert panel(hass).require_admin is True
```

- [ ] **Step 2: Run them, see them fail.** `node --test tests/frontend/i18n.test.mjs` and `bash scripts/test.sh tests/integration/test_page_titles.py`. Expected: module not found.
- [ ] **Step 3: Implement.** Move each visible text of `labels-format.js` and `friday-labels.js` (buttons, `aria-label`, errors, notes, summary, empty states) to `export const TEXTS` in `labels-format.js`. The current Portuguese texts do not change by one character. Dates use `toLocaleString(language)`. `page_titles.py` registers with `panel_custom`, listens to `EVENT_CORE_CONFIG_UPDATE`, and when the language changes removes the panel (`frontend.async_remove_panel`) and registers it again. The address `friday-labels` and the websocket commands do not change.
- [ ] **Step 4: Run** the frontend tests, `test_labels_panel.py` and `test_page_titles.py`. Expected: PASS.
- [ ] **Step 5: Documentation.** In `voice-clip-labels.md` (skill `writing-friday-how-it-works`): English name of the page first, Portuguese name in the Names table, one rule on which language the page and the title use.
- [ ] **Step 6: Commit** `feat(integration): label page in English and Portuguese`, run `test-all.sh`, open the pull request.

---

### Task 2: Inventory of third-party items and its CI check

**Files:**
- Create: `agents/common/friday_agent_core/third_party.json`, `scripts/check_third_party.py`, `agents/common/friday_agent_core/third_party.py`, `agents/common/friday_agent_core/base-packages.txt`, `tests/tools/test_check_third_party.py`
- Modify: `.github/workflows/tests.yml` (job `sweep`), `scripts/test-all.sh`, `docs/review-checklist.md`, `satellite/image/customize-chroot.sh`

**Interfaces:**
- Produces: `agents/common/friday_agent_core/third_party.json` (the folder reaches the VM agent and the satellites by every path) = `{"schema": 1, "items": [{"name", "target": "satellite"|"server", "kind": "apt"|"pip"|"npm"|"image"|"file"|"firmware", "source", "mode": "auto"|"button"|"notice"|"ota", "test", "way_back", "board": null|"jabra"|"xvf3800", "stage": 1|2|3}]}`. All fields are required and not empty (`board` can be null). An item of kind `file` also has `installs`: the absolute paths that it puts on its target.
- Produces, in `agents/common/friday_agent_core/third_party.py` (the VM uses it too): `load(path=None) -> list[dict]`; `base_packages() -> set[str]`; `required_packages(items, board: str) -> list[str]` (kind `apt`, target `satellite`, common + that board); `declared_files(items) -> list[str]` (paths that items of kind `file` put on a satellite).
- Produces: `agents/common/friday_agent_core/base-packages.txt`, the package names (no versions) of the public Raspberry Pi OS Lite image that `build.sh` uses. Without it, the list "installed by hand" would show the whole system.
- `check(root: Path) -> list[str]`: one line for each problem; empty = OK. Exit code 1 with problems.

- [ ] **Step 1: Write the failing tests** on a small false repository: `test_new_apt_package_without_declaration_fails`, `test_new_pip_line_in_a_lock_fails_only_when_direct`, `test_curl_of_a_binary_fails`, `test_vault_file_with_a_public_source_fails`, `test_incomplete_item_fails`, `test_declared_item_that_nothing_uses_fails`, `test_the_real_repository_passes` (`assert check(ROOT) == []`).
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement the check.** It reads: `apt-get install` / `apt install` in `*.sh` and `Dockerfile*`; `pip install` names and `FROM` in Dockerfiles; library names that `satellite/`, `agents/` or `voice_gateway/` import and that are in a lock file (a lock also holds indirect libraries, which need no declaration); `curl`/`wget` of a file; vault items whose `source` is a URL or says `upstream`. Test tools under `tools/` and `tests/` are out.
- [ ] **Step 4: Fill `third_party.json`** until the real repository passes. It must have: the packages of `customize-chroot.sh`, `dpkg-repack`, `python3-usb`, `libasound2-plugins`, Sendspin (with its real source address, which the vault manifest does not say today), openWakeWord base models, Silero VAD, `xvf_host.py`, and the server items of spec §4 with their modes. `customize-chroot.sh` reads its package list from the inventory (copied to the payload by `stage.sh`), and `verify_image.sh` checks them.
- [ ] **Step 5: Add to `docs/review-checklist.md`, section 4:** "A new third-party item (package, library, binary, model, firmware) is in `third_party.json` with its mode, test and way back."
- [ ] **Step 6: Run** the tests and `sh -c 'cd satellite/image && python3 -m unittest -q'`. Expected: PASS. **Commit** `feat: inventory of third-party items with a CI check`.

---

### Task 3: Shared contract and pure rules

**Files:**
- Create: `agents/common/friday_agent_core/system_ota.py`, `agents/server/friday_server_agent/system_ota/__init__.py`, `agents/server/friday_server_agent/system_ota/proof.py`, `tests/agents/test_system_ota_core.py`, `tests/agents/test_system_ota_proof.py`

**Interfaces:**
- `system_ota.py`: the constants of Global Constraints (`LOOK_S`, `IDLE_S`, `DAILY_LIMIT`, `PROOF_S`, `PROOF_SEVERE_S`, `ALPHA_SEEN_S`, `FAULT_S`, ...); `BOOT_PACKAGES: tuple[str, ...]` (glob patterns `linux-image-*`, `linux-headers-*`, `linux-base*`, `linux-kbuild-*`, `raspi-firmware`, `firmware-*`, `bluez-firmware`, `rpi-eeprom`); `next_number(day: date, existing: list[str]) -> str`; `number_key(s: str) -> tuple[int, int, int, int]`; `parse_status(d) -> dict`, `parse_report(d) -> dict`, `parse_offer(d) -> dict` (raise `ValueError` with the name of the bad field).
- Wire **status**: `{"sat_id", "channel", "set": str|null, "packages_sha256", "board", "model", "health": "ok"|reason, "installing": bool, "booted_at_boot_id": str}`.
- Wire **report**: `{"id", "sat_id", "set", "part": "packages", "result": "installed"|"went_back"|"failed"|"refused", "stage", "error"}`.
- Wire **offer**: `{"action": "none"|"install"|"go_back", "set", "kind": "set"|"bootstrap", "install": [{"name","version","sha256","size","url"}], "remove": [name], "reboot": bool, "manual": bool, "not_before": seconds_from_now, "reason", "latest", "notes": [...]}`. Times are relative seconds: the satellite clock is not used.
- `proof.py`: `@dataclass Proof(started_at, healthy_s, last_ok_at, failed, stopped, promoted, severe)`; `tick(p, alpha_ok: bool, now) -> Proof` (adds only the time between two healthy reports that are at most 5 min apart); `complete(p) -> bool`; `alphas(devices, now) -> list[str]`; `target_for(channel, sets, proofs, held, now) -> str|None`; `suspects(failed, proofs, sets) -> list[str]`; `split(packages: list[str], deps: dict[str, set[str]]) -> tuple[list[str], list[str]]` (a package stays with what it needs); `may_install(history: list[float], now, severe) -> bool`.

- [ ] **Step 1: Write the failing tests.** Numbers: `next_number(date(2027, 1, 6), []) == "2027.01.06"`, with that one existing `"2027.01.06.1"`, and `number_key("2027.01.06.10") > number_key("2027.01.06.9")`. Proof, one test for each:
  - `test_alpha_off_does_not_count`: healthy 20 h, off 30 h, healthy 20 h -> `healthy_s == 40 * 3600`, not complete.
  - `test_severe_needs_24_h`, `test_newer_set_does_not_restart_the_older_one`.
  - `test_stable_gets_the_newest_complete_proof`, `test_two_alphas_both_get_it_at_once`.
  - `test_no_alpha_waits_until_promoted`: `target_for("stable", ...) is None`; after `promoted=True` it is the set.
  - `test_record_not_seen_for_7_days_is_not_an_alpha`.
  - `test_failure_during_two_proofs_holds_both`, `test_stopped_set_never_reaches_stable`.
  - `test_third_installation_of_the_day_waits` and `test_severe_ignores_the_limit`.
  - `test_split_keeps_a_package_with_its_dependency`.
- [ ] **Step 2: Run, see them fail.** `bash scripts/test.sh tests/agents/test_system_ota_core.py tests/agents/test_system_ota_proof.py`
- [ ] **Step 3: Implement** both modules, without I/O.
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(agent): System OTA contract and proof rules`.

---

### Task 4: Packages on the VM: isolated apt and frozen sets

**Files:**
- Create: `agents/server/friday_server_agent/system_ota/packages.py`, `tests/agents/test_system_ota_packages.py`

**Interfaces:**
- Consumes: `BOOT_PACKAGES`.
- Produces:
  - `@dataclass Snapshot(status: str, extended_states: str, sources: dict[str, str], keyrings: dict[str, bytes], files: list[str])`; `files` = names in `/usr/local/bin`, `/usr/local/sbin` and `/opt`; `snapshot_from_wire(raw: bytes) -> Snapshot` (gzip JSON; limit 4 MB packed and 16 MB open; file names match `^[A-Za-z0-9._-]+$`).
  - `class AptBox(root: str, run=run_limited)`: `refresh(snap) -> list[str]` (errors of each source; official sources use the keyrings of the VM, never the ones that the satellite sent), `candidates(snap, held: set[str]) -> list[Candidate]`, `plan(snap, set_dir, held, required) -> Plan`.
  - `@dataclass Candidate(name, old, new, sha256, size, origin, security: bool, stanza, url)`; `@dataclass Plan(install, remove, missing_required, blocked, reboot)`.
  - `freeze(candidates, pool_dir, set_dir, fetch) -> None`: writes `Packages` with the stanzas and `pool/<sha256>.deb`; a file with a wrong hash raises `PoolError` and the set does not close.
  - `audit(snap, required, declared_files, base) -> dict` = `{"undeclared", "by_hand", "missing"}`. `by_hand`: installed, not marked automatic in `extended_states`, not in the inventory and not in `base`. `undeclared`: a name of `files` that no item declares and no package owns. `missing`: required and not installed.
  - `bootstrap(snap, set_dir) -> Plan`: only `dpkg-repack` and what it needs, and nothing that is already installed changes.
  - `run_limited(cmd, timeout) -> CompletedProcess`: `systemd-run --wait --pipe --collect -p CPUQuota=100% -p MemoryMax=2G -p Nice=19 -p IOSchedulingClass=idle`.
  - `REBOOT_PACKAGES = ("libc6", "systemd", "dbus*", "udev", "libssl3*")`.

- [ ] **Step 1: Write the failing tests** with a small local repository made in the test (`dpkg-deb --build` of empty packages, `file:` source; the test image is Debian and has both tools). The runner is injected without `systemd-run`.
  - `test_upgrade_and_new_dependency_are_in_the_plan`
  - `test_kernel_and_firmware_never_enter`: a newer `linux-image-*` and `raspi-firmware` exist, and `candidates` has neither.
  - `test_held_package_stays_and_the_others_go`
  - `test_plan_that_removes_a_required_package_is_blocked`: `plan.blocked == "removes:<name>"`.
  - `test_missing_required_package_enters_the_set_with_its_dependencies` (a missing package is a candidate with `old == ""`)
  - `test_bootstrap_adds_only_the_repack_tool`, `test_bootstrap_that_would_change_a_package_is_blocked`
  - `test_audit_separates_by_hand_undeclared_and_missing`, `test_audit_does_not_list_the_base_system`
  - `test_frozen_set_ignores_newer_files`: after `freeze`, the source gets a newer version, and `plan` still gives the frozen one.
  - `test_source_with_a_wrong_signature_closes_nothing`
  - `test_failing_extra_source_does_not_stop_the_official_ones`
  - `test_wrong_hash_is_refused`, `test_snapshot_with_a_path_in_a_name_is_refused`, `test_snapshot_that_opens_too_large_is_refused`.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement.** `apt-get` with `Dir::Etc`, `Dir::State`, `Dir::State::status`, `Dir::Cache`, `APT::Architecture=arm64`, `APT::Architectures=arm64`, `Acquire::Languages=none`, `-s full-upgrade`. Boot and held packages get `Pin-Priority: -1` in a preferences file. For `plan`, the only source is `deb [trusted=yes] file:<set_dir> ./`: the hashes were checked in `freeze`.
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): closed package sets for the satellites`.

---

### Task 5: Security and severe flaws

**Files:**
- Create: `agents/server/friday_server_agent/system_ota/flaws.py`, `tests/agents/test_system_ota_flaws.py`

**Interfaces:**
- Produces: `class Flaws(fetch, cache_dir, compare)`: `refresh() -> None` (once a day), `classify(c: Candidate) -> tuple[bool, bool, list[str]]` = security, severe, CVE ids.
- Sources: Debian security tracker (`https://security-tracker.debian.org/tracker/data/json`, reduced to the installed source packages and the Debian release, then dropped from memory), CISA KEV JSON, and `https://api.osv.dev/v1/vulns/<CVE>` only for flaws that the update fixes.
- Rule: **security** = the origin is Debian-Security, or a CVE has a `fixed_version` with `old < fixed <= new`. **Severe** = one of these CVEs is in KEV, or its CVSS 3 vector has `AV:N`, `AC:L`, `PR:N`, `UI:N` and all of `C:H`, `I:H`, `A:H`.

- [ ] **Step 1: Write the failing tests:** `test_raspberry_pi_package_without_a_label_is_security` (origin Raspberry Pi, version suffix `+rpt1`, fixed version between old and new), `test_kev_is_severe`, `test_remote_without_password_is_severe`, `test_local_flaw_is_not_severe`, `test_tracker_away_keeps_the_label_and_is_not_severe`, `test_requests_carry_only_the_cve` (the recorded URLs have no package name and no header with an identity).
- [ ] **Step 2: Run, see them fail. Step 3: Implement.** Version comparison uses `dpkg --compare-versions` (injected as `compare(a, op, b) -> bool`), after the suffix `+rpt\d+` leaves both sides.
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): security and severe updates`.

---

### Task 6: Store, orchestrator and Telegram

**Files:**
- Create: `agents/server/friday_server_agent/system_ota/store.py`, `agents/server/friday_server_agent/system_ota/orchestrator.py`, `tests/agents/test_system_ota_orchestrator.py`
- Modify: `agents/server/friday_server_agent/ota/notify.py` (new texts)

**Interfaces:**
- Consumes: Tasks 3, 4, 5; `Notifier.queue`; `OtaStore.auto_install`; `reminders.sample()["reminders"]`; `satellite_names` for the room.
- Produces: `class SystemOta(store, apt, flaws, notifier, *, auto_install, next_reminder_at, room_of, required_for, ota_busy, clock=time.time)` with `look(full=False)`, `put_packages(sat_id, raw)`, `status(d) -> dict` (saves the status, moves the proof, returns the offer), `report(d) -> dict`, `package_file(sat_id, sha256) -> str|None`, `install(sat_id)`, `action(name, set_number, sat_id=None) -> dict` with name in `promote|stop|resume|go_back`, `view() -> dict`, `overall() -> str`.
- `overall()` = first that applies: `error`, `held`, `no_alpha`, `waiting`, `in_proof`, `current`.
- `view()` = `{"targets": [{"sat_id","name","room","channel","set","state","proof": {"done_s","total_s"}|null,"held": [...],"can_go_back"}], "sets": [{"number","closed_at","state","severe","changes": [{"name","old","new","security","cves"}],"waiting": [...],"blocked": [...],"held": [...]}], "history": [{"at","sat_id","set","part","result","stage","error","trigger"}], "audit": {<sat_id>: {"undeclared","by_hand","missing"}}, "notices": [{"kind": "source_error"|"new_debian"|"no_safe_moment"|"first_of_model"|"held_14_days","sat_id","detail","since"}]}`. State names are keys; the page translates them.
- Files: state `/srv/friday/state/system-ota/state.json`, one record for ever in `sets/<number>.json`, events in `events.ndjson` (inside the backup); package files in `/var/lib/friday-system-ota/pool` (outside `/srv/friday` and thus outside the essentials backup).

- [ ] **Step 1: Write the failing tests**, with false `apt`, `flaws` and clock:
  - `test_nothing_new_closes_no_set`, `test_two_changes_in_one_day_give_two_numbers`.
  - `test_same_set_goes_from_alpha_to_stable_after_48_h`: the offer to stable has the same hashes that alpha installed.
  - `test_first_offer_is_a_bootstrap_when_dpkg_repack_is_missing`: `kind == "bootstrap"`, only `dpkg-repack` and its dependencies, `remove == []`. After it the installed set stays `null`, no proof starts, and it does not count for the daily limit. The other missing packages come with the normal set.
  - `test_reminder_in_the_next_hour_waits` (`not_before` > 0), `test_ota_ready_goes_first`, `test_stopped_ota_does_not_block`.
  - `test_automatic_updates_off_offers_only_by_hand`.
  - `test_failure_in_alpha_holds_for_all_and_splits`, `test_failure_in_stable_holds_only_there`, `test_six_tries_then_held_and_one_telegram`.
  - `test_fault_of_10_min_in_the_proof_goes_back`, `test_fault_that_stays_after_going_back_frees_the_set`.
  - `test_go_back_holds_the_set_for_all_until_a_newer_one`.
  - `test_no_alpha_with_a_severe_set_tells_telegram_once`.
  - `test_no_answer_15_min_after_a_reboot_is_urgent_at_any_hour`, `test_no_safe_moment_for_3_days_is_in_the_view`.
  - `test_source_error_is_in_the_view_after_24_h` and not before; `test_new_debian_is_told_once` (the `Suite`/`Codename` of `stable` in the Debian `Release` file differs from the installed one; no upgrade); `test_first_of_its_model_is_in_the_view`.
  - `test_duplicate_report_counts_once`, `test_wrong_clock_of_the_satellite_changes_nothing` (Review Focus 2).
  - `test_removed_satellite_never_blocks` (Review Focus 4).
  - `test_cleaning_keeps_installed_previous_and_in_proof` and `test_set_records_stay_for_ever`.
  - `test_telegram_uses_the_room`.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement.** One lock for the state; `apt` and downloads run outside it. Texts for Telegram, exact:
  - `F.R.I.D.A.Y.: a atualização do sistema {set} em {room} falhou ({error}) e voltou atrás. O satélite continua funcionando.`
  - `F.R.I.D.A.Y.: {room} não respondeu depois da atualização do sistema {set}. Pode ser preciso religar o satélite na tomada.`
  - `F.R.I.D.A.Y.: {room} não consegue funcionar depois da atualização do sistema {set}, e a volta também falhou.`
  - `F.R.I.D.A.Y.: há uma correção grave no conjunto {set}, mas nenhum satélite está em alpha para prová-la. Promova na página System OTA ou ponha um satélite em alpha.`
  - `F.R.I.D.A.Y.: {items} está retido há 14 dias nas atualizações do sistema. Motivo: {reason}.`
  - `F.R.I.D.A.Y.: saiu um Debian novo ({codename}). Os satélites continuam no atual; a troca precisa de um cartão novo.`
- [ ] **Step 4: Run.** Expected: PASS. **Commit** `feat(server): System OTA orchestrator`.

---

### Task 7: Routes, entities and wiring of the server agent

**Files:**
- Create: `agents/server/friday_server_agent/system_ota/http.py`, `tests/agents/test_system_ota_http.py`
- Modify: `agents/server/friday_server_agent/__main__.py`, `agents/server/friday_server_agent/collectors.py`, `docs/protocol.md`

**Interfaces:**
- Satellites (HTTPS OTA port, their own bearer): `POST /v1/system/status` -> offer; `PUT /v1/system/packages?sat_id=` (gzip body, read in parts, limit 4 MB); `GET /v1/system/file/{sha256}?sat_id=`; `POST /v1/system/report`.
- Home Assistant (agent token, as the label routes): `GET /v1/system/view`; `POST /v1/system/action` `{"action","set","sat_id"}`.
- Descriptor: `s("system_ota_status", "System OTA status", icon="mdi:package-up", **diag)`. The button `Check for updates` also calls `look(True)`.

- [ ] **Step 1: Write the failing tests:** each satellite route refuses a missing token and the token of another satellite (401); `file` serves only hashes of a set that is offered to that satellite (404 for others); an upload over the limit gives 413 and changes nothing; the page routes refuse a satellite token; an unknown action gives 400; the entity placement test passes; the loop goes on after `look` raises.
- [ ] **Step 2: Run, see them fail. Step 3: Implement** the routes and the loop (`otaloop.run`, period `LOOK_S`). An exception in the System OTA never stops the agent or the OTA loop.
- [ ] **Step 4: Document** the routes and the wire formats in `docs/protocol.md`, section "System OTA".
- [ ] **Step 5: Run** `tests/agents`. Expected: PASS. **Commit** `feat(server): System OTA routes and status`.

---

### Task 8: Root helper on the satellite

**Files:**
- Create: `agents/satellite/friday-system-apply`, `agents/satellite/friday-system-recover.service`, `satellite/migrations/0011_system_ota.sh`, `tests/agents/test_system_apply.py`
- Modify: `agents/satellite/friday-ota-apply` (`SYSTEM` table, shared lock), `agents/satellite/sudoers.friday-satellite-agent`, `ota/release.json`, `satellite/image/customize-chroot.sh`

**Interfaces:**
- Commands: `prepare <plan.json>`, `install <set>`, `go-back`, `recover`. `install` and `go-back` run detached, as `friday-ota-apply activate` does.
- Result: `/var/lib/friday/system-ota.json` (0644) = `{"set","previous","state": "installing"|"installed"|"went_back"|"failed","step","error","at","before"}`. `at` is for people only: no rule reads it (the clock of a Pi can be wrong). Exit codes as in `friday-ota-apply`: 0 ok, 2 refused.
- Lock shared with `friday-ota-apply`: `flock` on `/run/friday-update.lock`.
- Files: `/var/lib/friday/system/<set>/new/*.deb`, `/var/lib/friday/system/<set>/back/*.deb`, `back.json` = `{"reinstall": [...], "remove": [...]}`. The two newest sets stay.

Order of `install`: check (lock, space, voltage, `dpkg --audit` empty) -> way back -> `installing` -> `apt` -> reboot or restart -> health -> `installed`. Details that the tests fix:

- **Way back:** `dpkg-repack` for each package that changes or leaves; new packages go to `remove`. A package that cannot be repacked stops the installation before the first change. A `bootstrap` plan needs no `dpkg-repack`, because it only adds.
- **Free space:** 2 x (download + installed size of the changed packages) + 500 MB.
- **apt:** `apt-get -y --allow-downgrades -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=/dev/null -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install <files> <name>-`, with `DEBIAN_FRONTEND=noninteractive`, `KERNEL=no` and `INITRAMFS=no`. The two last ones keep the hooks of `raspi-firmware` away from the boot partition in this stage. No `--no-download`: with it, apt 3.0 refuses a local `.deb`. The installation stays offline because apt gets no source.
- **Reboot:** the step is written before it. `recover` runs at start from `friday-system-recover.service` (`Type=oneshot`, `Before=friday-satelite.service`: it only repairs `dpkg` and then starts the detached health check, so a start is never held for minutes; the health check waits up to 10 min and goes back when it fails).
- **Health:** the check of `friday-ota-apply` + `captura_taxa` between 0.97 and 1.03 with `captura_idade_s` under 30 + the installed versions.

- [ ] **Step 1: Write the failing tests** in a false root with false `apt-get`, `dpkg`, `dpkg-repack`, `systemctl`, `vcgencmd` and `reboot` (the pattern of `test_ota_apply.py`):
  - works; health fails -> goes back, `went_back`; the way back fails -> `failed`.
  - `test_power_cut_at_each_step`: parametrised over every step; after `recover` the state is `installed` or `went_back`, never `installing`.
  - `test_no_network_on_the_way_back`: no command of the way back has a URL.
  - `test_dpkg_locked_is_refused_and_nothing_is_killed` (Review Focus 3), `test_half_configured_dpkg_is_repaired_at_start_only`.
  - `test_full_card_is_refused_before_the_first_change` (Review Focus 5), `test_low_voltage_is_refused`.
  - `test_repack_failure_changes_nothing`, `test_bootstrap_goes_back_by_removing`.
  - `test_ota_and_system_ota_never_run_together`.
  - `test_wrong_hash_or_path_outside_the_folder_is_refused`.
  - `test_kernel_hooks_are_off`: the environment of `apt-get` has both variables.
- [ ] **Step 2: Run, see them fail. Step 3: Implement.** Move the health functions that both helpers use to `agents/common/friday_agent_core/ota/health.py` only if the helper can import it from the active release; if not, copy them and add a test that compares both texts.
- [ ] **Step 4: Migration `0011_system_ota.sh`.** An activation runs with the helper that is **already installed**, and its `SYSTEM` table does not have the new files. So the migration installs `friday-system-apply` (0755, root) and enables `friday-system-recover.service`, and turns off `apt-daily.timer` and `apt-daily-upgrade.timer`. It can run twice. The same lines go in `customize-chroot.sh` (rule of the image README). `SYSTEM` gets the files too, for the next releases. Test: `test_old_helper_with_the_new_release_installs_the_new_files`, with the `friday-ota-apply` of tag `v0.5.1` from git. When the release goes back, the old agent never calls the new helper, and a pending `recover` still works.
- [ ] **Step 5: Run** `test_system_apply.py`, `test_ota_apply.py`, the image tests. Expected: PASS. **Commit** `feat(satellite): install packages with a way back`.

---

### Task 9: Client in the satellite agent

**Files:**
- Create: `agents/satellite/friday_satellite_agent/system_ota.py`, `tests/agents/test_satellite_system_ota.py`
- Modify: `agents/satellite/friday_satellite_agent/__main__.py`, `agents/satellite/friday_satellite_agent/ota.py`

**Interfaces:**
- Consumes: the HTTP client, credentials, `_safe` and ring functions of `OtaClient`.
- Produces: `class SystemOtaClient(sat_id, ota: OtaClient, helper, *, streaming, board, model, clock=time.monotonic)` with `run()`, `step()`, `request_install()`, `entity_state() -> dict`, `descriptors() -> list[dict]` = `[{"key": "system", "platform": "update", "name": "System", "category": "diagnostic"}]`. State of `system`: the update object of `docs/protocol.md` + `"notes": [{"name","old","new","security"}]`.
- `OtaClient` gets `ready_to_install() -> bool` and `other_busy: Callable[[], bool]`.
- `do_ota_install` sends `key == "system"` to `request_install()`.

- [ ] **Step 1: Write the failing tests:** idle 30 min needed; music, timer, alarm, pending message and `moonlight` (process name) block; a conversation between two polls restarts the 30 min; `not_before` is respected; the button and `go_back` run without the 30 min and never in a conversation; an OTA that is ready goes first; an OTA with finished tries does not block; `test_vm_away_after_the_download_still_finishes_and_reports_later` (Review Focus 1); the package list is sent only when its hash changes; the file with a wrong hash is deleted and not installed; the download runs with low priority; the ring shows `update_pending` and `updating` as the OTA does; a 401 follows the rule of the OTA.
- [ ] **Step 2: Run, see them fail. Step 3: Implement.** Idle time uses the monotonic clock. The two clients share one pending light: it is on when either has something.
- [ ] **Step 4: Run** `tests/agents/test_satellite_*.py`. Expected: PASS. **Commit** `feat(satellite): System OTA client`.

---

### Task 10: Red light when the satellite cannot work

**Files:**
- Create: `agents/satellite/friday-error-light`, `agents/satellite/friday-error-light.service`, `tests/agents/test_error_light.py`
- Modify: `satellite/program/ring.py`, `satellite/program/comandos.py`, `agents/satellite/friday-system-apply`, `satellite/migrations/0011_system_ota.sh`, `satellite/image/customize-chroot.sh`, `ota/release.json`, the `SYSTEM` table of `friday-ota-apply` (same delivery rule as Task 8, Step 4), `docs/how-it-works/` page that tells the light of "server down"

**Interfaces:**
- Program command `{"acao": "system_error", "on": bool}`; ring `set_system_error(on: bool)`. Both causes draw the base `net_error`; the light goes off when **both** are off.
- `friday-error-light`: system Python and `python3-usb` only, no library of the release. It runs while the program does not answer and the result is `failed`; it ends, and turns the light off, when the program answers.

- [ ] **Step 1: Write the failing tests:** `test_two_causes_need_both_off`; `test_went_back_never_turns_the_light_on`; `test_standalone_light_writes_the_jabra_report` (0x10, and it writes nothing with the mute button on); `test_standalone_light_writes_the_xvf_colour`; `test_it_ends_when_the_program_answers`; `test_it_imports_nothing_of_ours`.
- [ ] **Step 2: Run, see them fail. Step 3: Implement.** Bytes for the XVF3800 come from `ring.py` and the vendor tool; never write `SAVE_CONFIGURATION`.
- [ ] **Step 4: Run** the ring tests of `satellite/program` and `test_error_light.py`. Expected: PASS. **Commit** `feat(satellite): red light when an update leaves it out of work`.

---

### Task 11: The page and the update entity in Home Assistant

**Files:**
- Create: `custom_components/friday/system_ota_panel.py`, `custom_components/friday/frontend/friday-system-ota.js`, `custom_components/friday/frontend/system-ota-format.js`, `tests/integration/test_system_ota_panel.py`, `tests/frontend/system-ota-format.test.mjs`, `tests/frontend/system-ota-page.test.mjs`
- Modify: `custom_components/friday/__init__.py`, `page_titles.py`, `update.py`, `tests/integration/test_update.py`

**Interfaces:**
- Consumes: Task 1 (`translator`, `async_register_page`), `view()` and `action` of Task 7, `server_connection` of `labels_panel.py`.
- Title: `"system_ota": {"en": "System OTA", "pt-BR": "System OTA"}`. The name is a product name and is the same in both languages. Address `friday-system-ota`, icon `mdi:package-up`, admin only.
- Websocket, admin only: `friday/system_ota/view`; `friday/system_ota/action` with `action` in `promote|stop|resume|go_back`, `set`, optional `sat_id`.
- `FridayUpdate.async_release_notes` builds the text from `notes` in the language of the system: `- openssl 3.5.9 → 3.5.10 (segurança)`.

- [ ] **Step 1: REQUIRED: invoke the skill `frontend-design:frontend-design` with the Skill tool** before any markup, with this brief: page for one administrator, first target a phone in portrait; it must answer in two seconds "is everything current, and is something waiting for me?"; content of spec §13.1; only Home Assistant theme variables, system font and inline SVG; light and dark; same family as `friday-labels.js`; nothing from the web. Save the choices in 5 lines at the top of the file, as `friday-labels.js` does.
- [ ] **Step 2: Write the failing tests.**
  - Integration: a non-administrator gets `unauthorized` in both commands and the agent gets no request; the agent away gives `not_connected`; an unknown action is refused before the agent.
  - Format: both languages have the same keys; each state, reason and result of `view()` has a text (`test_no_raw_key_reaches_the_page`); proof text `31 de 48 h` and `31 of 48 h`.
  - Page: nothing to do; set in proof; no alpha shows the reason and `Promote`; `Go back` and `Promote` send nothing before the confirmation; a double click sends one action; a package name with `<b>` is shown as text; the server away shows an error and keeps the last data.
  - Update: key `system` sends `ota_install` with `key="system"`; notes in Portuguese and English.
- [ ] **Step 3: Run, see them fail. Step 4: Implement.** The page asks for the view when it opens, after each action, and every 60 s while it is visible.
- [ ] **Step 5: Look at it** in a browser with invented data: 390 px and 1280 px wide, light and dark, both languages. Save the screenshots for the owner outside the repository.
- [ ] **Step 6: Run** both suites. Expected: PASS. **Commit** `feat(integration): System OTA page`.

---

### Task 12: Documentation, rehearsal and pull request

**Files:**
- Create: `docs/how-it-works/system-ota.md`
- Modify: `docs/how-it-works/README.md`, `docs/how-it-works/feature-names.md`, `docs/satellite-settings.md` (the channel now covers both), `satellite/image/README.md`

- [ ] **Step 1: Write the page** with the skill `writing-friday-how-it-works`: stage 1 parts are **Done**, stages 2 to 4 are **Planned**. Row **System OTA** (short: sOTA) in `feature-names.md`. Update the row of the label page.
- [ ] **Step 2: Rehearsal of `dpkg-repack` in an arm64 container** of the satellite image on the VM (`--cpus 1 --memory 2g`): repack `openssl`, `dbus` and `sudo`, upgrade, go back, and compare versions, file owners and modes. Expected: equal. A difference stops the plan: report it to the owner.
- [ ] **Step 3: Full rehearsal in the same container**: bootstrap, set, go back, with the real helper. Save the times. Pass also needs: no file of `/boot/firmware` changed.
- [ ] **Step 4:** `bash scripts/test-all.sh`. Expected: `ALL GREEN`.
- [ ] **Step 5: Final review** of the whole branch, then the desk check of the house (`teste-de-mesa.md`, house documentation). The desk check runs for the pull request of Task 1 too.
- [ ] **Step 6: Pull request**, ready, with `scripts/pr_check.py`. Promotion gate, on the alpha satellite:
  - [ ] First set. Pass: `System` shows the set, the page shows the history, and the time out of service is written in the pull request.
  - [ ] `Go back`. Pass: the previous versions are back, and the set is held.
  - [ ] Conversation, music and a reminder after the first set. Pass: as before.
  - [ ] 7 days. Pass: no restart outside a safe moment, and no wake word rate outside its normal range.
  - [ ] VM. Pass: memory and CPU of a look stay inside the limits, and no answer of hers is late during a look.
  - [ ] The owner reads both pages in Portuguese and in English.

## After this plan

Stage 2 (Python, player and server) and stage 3 (boot, board and images) have their own plans of 24/12/2026. Each one says which results of this stage it needs before it starts. Three facts of this stage change them: the time of an installation on a Pi 3, the quality of `dpkg-repack`, and the memory of the tests on the VM.
