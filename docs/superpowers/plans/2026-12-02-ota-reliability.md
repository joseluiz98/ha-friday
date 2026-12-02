# OTA reliability (v0.4.9) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner sees a broken snapshot/rollback path the day it breaks, hears about the first failure of a heavy server update, and the integration stops undoing a version it is ahead with.

**Architecture:** A read-only readiness probe on the existing Proxmox snapshot client feeds (a) a cached sensor value published by the server agent, (b) a gate in `ServerInstaller._apply` before a heavy install, and (c) a new `blocked` result the orchestrator turns into one notification per transition. First-failure notifications hang on the existing `_server_result`. The integration reads an additive `ota_integration_target_kind` key.

**Tech Stack:** Python 3.14 (agents, integration), pytest via `scripts/test.sh` on the VM, Home Assistant custom integration.

**Spec:** `docs/superpowers/specs/2026-12-02-ota-reliability-design.md` (approved 02/12). Notes file: `docs/release-notes/v0.4.9.md`.

## Global Constraints

- Branch `feat/ota-reliability` from a fresh `origin/master` once PR #74 (design, manifest bump, notes) is merged; if it is not merged yet, branch from `docs/v0.4.9-ota-reliability` and rebase after the merge. Never push to master, never force-push.
- Version is already `0.4.9` (#74). **Every task that changes behaviour also edits `docs/release-notes/v0.4.9.md`** with its line(s) and its own `(#N)` (rule in `docs/releasing.md`); fill `(#N)` after `gh pr create`.
- No token, URL, host or node name in any exception message, log line or notification (existing rule of `ota/proxmox.py`).
- Additive state keys only: an older integration ignores them, an older server publishes without them.
- Owner-facing push text in pt-BR in the style of `ota/notify.py`; English in entity names, notes and code. Avoid "train/pitch" and verb "push" in English notes (owner reads them through translation).
- A switch/sensor with no known value is `unavailable`, never `unknown`.
- Tests first. Run on the VM: `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh tests/agents/test_ota_proxmox.py -q` (one folder per worktree). Before the PR: `scripts/test-all.sh` must print `ALL GREEN`.
- Commit messages in English, ending with the attribution line given by the session.

## Review Focus

1. Proxmox unreachable, 401, timeout or malformed JSON: readiness is `ok=None`, never raises, never blocks an install, never leaks the token.
2. `hasFeature` arrives as `1`, `0`, `true`, `false` or `"1"`: all read correctly.
3. Feature ok but the token lacks one privilege: `ok=False`, `reason="missing_privileges"`, `missing` names exactly the absent ones.
4. A manual **Install** press while blocked is still blocked (the snapshot is required either way), no attempt counted.
5. Notification dedupe: blocked, polled repeatedly, recovered, blocked again → exactly two notifications; first failure repeated with the same (tag, stage) → one.
6. `snapshots is None` (no token file): sensor `unavailable`, gate does not block, existing `no proxmox token` failure at the snapshot step is unchanged.
7. Integration older than the server, server older than the integration, key missing: no version is replaced except on an explicit `rollback`.

## File Structure

| File | Responsibility |
|---|---|
| `agents/server/friday_server_agent/ota/proxmox.py` | `Readiness`, `ProxmoxSnapshots.readiness()` |
| `agents/server/friday_server_agent/ota/server_install.py` | preflight gate in `_apply`, `heavy` flag on failure results, `integration_target_kind` in `_published` |
| `agents/server/friday_server_agent/ota/orchestrator.py` | cached `snapshot_readiness()`, `blocked` result, first-failure notification, status field |
| `agents/server/friday_server_agent/ota/notify.py` | `format_blocked`, `format_first_failure` |
| `agents/server/friday_server_agent/collectors.py`, `__main__.py` | **Snapshot available** descriptor, state keys |
| `custom_components/friday/self_update.py`, `tests/integration/test_self_update.py` | explicit rollback marker, `ahead_of_server` |
| `docs/releasing.md`, `docs/claude/friday-producao.md`, `docs/release-notes/v0.4.9.md`, `tests/test_versioning.py`, `.github/workflows/*` | process |

### Task 1: Readiness probe

**Files:** Modify `agents/server/friday_server_agent/ota/proxmox.py`; Test `tests/agents/test_ota_proxmox.py`.

**Interfaces:**
- Produces: `REQUIRED_PRIVILEGES = ("VM.Snapshot", "VM.Snapshot.Rollback", "VM.PowerMgmt", "VM.Audit")`;
  `@dataclass(frozen=True) class Readiness: ok: bool | None; reason: str = ""; missing: tuple[str, ...] = ()`;
  `ProxmoxSnapshots.readiness(self) -> Readiness`. `reason` is `""` when ok, else `snapshot_unsupported`, `missing_privileges` or `unreachable`.

- [ ] **Step 1: Failing tests** (fake `request` callable like the existing tests): `test_readiness_ok`; `test_readiness_no_feature` (`hasFeature` 0 → `ok False`, `snapshot_unsupported`); `test_readiness_accepts_hasfeature_spellings` (`1`, `True`, `"1"` ok; `0`, `False`, `"0"` not); `test_readiness_missing_privilege` (grants all but `VM.PowerMgmt` → `missing == ("VM.PowerMgmt",)`); `test_readiness_unreachable_is_none` (request raises, and malformed body → `Readiness(None, "unreachable")`); `test_readiness_never_leaks_token` (token string absent from `repr` of the result and from captured logs).
- [ ] **Step 2:** Run `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh tests/agents/test_ota_proxmox.py -q`. Expected: FAIL (`readiness` missing).
- [ ] **Step 3:** Implement. Feature question: `qemu/<vmid>/feature?feature=snapshot` → `data.hasFeature`. Rights question: `GET <api root>/access/permissions?path=/vms/<vmid>` where the root is `self.api` without its `/nodes/<node>` suffix (the endpoint is not under nodes); the answer is `{"/vms/<vmid>": {"<priv>": 1, ...}}` for the calling token. Reuse `_call`'s error handling; any failure → `Readiness(None, "unreachable")`; check the feature first and return early when it is 0.
- [ ] **Step 4:** Same command. Expected: PASS, whole file PASS.
- [ ] **Step 5:** Commit `feat(ota): read-only snapshot readiness probe`.

### Task 2: Preflight gate, `blocked` result and notification

**Files:** Modify `ota/server_install.py` (`_apply`), `ota/orchestrator.py` (`_server_result`, `snapshot_readiness`, `status`), `ota/notify.py`; Test `tests/agents/test_ota_server_install.py`, `tests/agents/test_ota_orchestrator.py`, `tests/agents/test_ota_notify.py` (extend the existing file).

**Interfaces:**
- Consumes: `Readiness`, `ProxmoxSnapshots.readiness()` (Task 1).
- Produces: `ServerInstaller._apply` returns `{"result": "blocked", "stage": "preflight", "error": <reason>, "missing": [...], "tag": tag}` when `"container" in comps` and readiness `ok is False` (checked after the heavy-idle wait, before any work dir is created; `ok None/True` proceeds; `self.snapshots is None` proceeds).
  `Orchestrator.snapshot_readiness(self, max_age_s: float = 300) -> Readiness | None` (cached with the injected clock; `None` when the installer has no snapshot client).
  `notify.format_blocked(tag: str, reason: str, missing: list[str]) -> str`.
  `RESULTS` handling: `blocked` never counts an attempt, writes one `blocked`/`preflight` event, queues `format_blocked` once per transition into blocked (state field `so["blocked_reason"]`, cleared when a later result is not `blocked` or `snapshot_readiness` returns `ok True`).

- [ ] **Step 1: Failing tests:** `test_heavy_install_blocked_when_snapshot_impossible` (no work dir, no snapshot taken, result as above); `test_light_install_ignores_readiness`; `test_unknown_readiness_does_not_block`; `test_manual_press_is_still_blocked`; `test_blocked_counts_no_attempt_and_notifies_once` (three polls → one queued message, `attempts` unchanged); `test_blocked_notifies_again_after_recovery`; `test_snapshot_readiness_is_cached` (second call inside `max_age_s` makes no request; `max_age_s=0` does); `test_format_blocked_names_the_cause_in_plain_pt` (contains the tag and "não poderia ser desfeita"; with `missing` lists them).
- [ ] **Step 2:** Run the three files. Expected: FAIL.
- [ ] **Step 3:** Implement per Interfaces. In `_server_result` add the `blocked` branch next to `deferred` (it must not touch `so["attempts"]` nor `install_requested` handling beyond what `deferred` does for a manual press: a manual press while blocked stays consumed and is logged in the event).
- [ ] **Step 4:** Run the three files, then `tests/agents -q`. Expected: PASS.
- [ ] **Step 5:** Notes: add the Fixes line to `docs/release-notes/v0.4.9.md` (fill `(#N)` later). Commit `feat(ota): hold a heavy server install that could not be undone`.

### Task 3: First-failure notification for heavy server updates

**Files:** Modify `ota/server_install.py` (mark failure results with `"heavy": bool(heavy)` in the two failure returns of `_apply` and in `_rollback`'s result), `ota/orchestrator.py` (`_server_result`), `ota/notify.py`; Test `tests/agents/test_ota_orchestrator.py`, `tests/agents/test_ota_server_install.py`.

**Interfaces:**
- Produces: `notify.format_first_failure(tag: str, stage: str, error: str, retry_at: float | None, now: float, staying_on: str | None) -> str` (pt-BR: stage, error, "tenta de novo em ~N min/h", or "aguarda você" when `retry_at is None`, and the version the server stays on). State `so["failure_notified"]` holds `"<tag>:<stage>"`; cleared on `installed`.

- [ ] **Step 1: Failing tests:** `test_first_heavy_failure_notifies_once` (two failures with the same tag and stage → one message); `test_other_stage_notifies_again`; `test_light_failure_is_silent`; `test_rolled_back_heavy_notifies`; `test_exhausted_failure_sends_only_the_exhausted_message` (no double); `test_manual_failure_says_waiting_for_you`; `test_install_clears_failure_marker`; `test_failure_results_carry_heavy_flag` (server_install).
- [ ] **Step 2:** Run both files. Expected: FAIL.
- [ ] **Step 3:** Implement. The notifier already holds a message outside 07:30–22:00; do not change that.
- [ ] **Step 4:** Run both files. Expected: PASS.
- [ ] **Step 5:** Notes: add the New features line; commit `feat(ota): notify the first failure of a heavy server update`.

### Task 4: Snapshot available sensor

**Files:** Modify `agents/server/friday_server_agent/collectors.py` (descriptor list next to `ota_waiting_server`), `agents/server/friday_server_agent/__main__.py` (`ota_entities`); Test `tests/agents/test_server_collectors.py`, `tests/integration/test_entity_placement.py` and the integration test that pins the server descriptor list (grep `ota_waiting_server` in `tests/`).

**Interfaces:**
- Consumes: `Orchestrator.snapshot_readiness()`.
- Produces: descriptor `s("snapshot_ready", "Snapshot available", platform="binary_sensor", icon="mdi:backup-restore", **diag)`; state keys `snapshot_ready` (`True`/`False`/`None`) and `snapshot_ready_attributes` (`{"reason": str, "missing_privileges": list[str]}`); `None` yields `unavailable` in Home Assistant. The entity id is expected to be `binary_sensor.friday_server_snapshot_available`.

- [ ] **Step 1: Failing tests:** descriptor present with the exact name/platform/icon and diagnostic category; `ota_entities` maps `Readiness(True)` / `Readiness(False, "snapshot_unsupported")` / `None` and an orchestrator without a snapshot client to the keys above; integration: the entity state is `on`, `off` and `unavailable` for `True`, `False`, `None`, with the attributes.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; follow the `ota_alpha_promotion` precedent (`docs/superpowers/plans/2026-11-21-alpha-soak-sensor.md`, Task 2).
- [ ] **Step 4:** `bash scripts/test.sh tests/agents tests/integration -q`. Expected: PASS.
- [ ] **Step 5:** Notes: the New features sensor line and the Integration area line. Commit `feat(ota): Snapshot available sensor`.

### Task 5: Explicit rollback marker in the integration self-update

**Files:** Modify `ota/server_install.py` (`_published`), `ota/orchestrator.py` (`status()["server"]["integration_target_kind"]`), `__main__.py` (`ota_entities` key `ota_integration_target_kind`), `custom_components/friday/self_update.py`; Test `tests/agents/test_ota_server_install.py`, `tests/integration/test_self_update.py`.

**Interfaces:**
- Produces: `_published(tag)` also sets `integration_target_kind` to `"rollback"` when `tag` is older than the previous `installed_tag` (use `friday_agent_core.ota.channels.version_key` or the module's `_newer`), else `"install"`.
  `self_update.maybe_self_update(hass, target_tag, installed, kind: str | None = None) -> str` gains result `"ahead"`: an older target with `kind != "rollback"` installs nothing, is logged once at info, and sets `hass.data[DOMAIN]["ahead_of_server"] = target_tag`. `RestartPendingSensor.extra_state_attributes` returns `{"ahead_of_server": <tag or None>}`. `run()` passes `connection.state.get("ota_integration_target_kind")`.

- [ ] **Step 1: Failing tests:** server: `_published` of a newer tag → `install`; of an older tag → `rollback`. Integration: the existing `test_an_older_target_is_installed_rollback` becomes `kind="rollback"` (installs); older target with `kind="install"` and with no kind → `"ahead"`, `installs == []`, logged once; newer target unchanged; sensor attribute `ahead_of_server` set and cleared when the target equals the installed version.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement per Interfaces.
- [ ] **Step 4:** `bash scripts/test.sh tests/agents tests/integration -q`. Expected: PASS.
- [ ] **Step 5:** Notes: the Fixes line, the Integration and Server agent area lines, the gate item with `ahead_of_server`. Commit `fix(integration): never replace a version the server did not ask to go back from`.

### Task 6: Process, docs and guards

**Files:** Modify `docs/releasing.md` ("Heavy release" check), `docs/claude/friday-producao.md` (sensor and what its states mean), `tests/test_versioning.py`, `.github/workflows/` (the PR workflow); finalize `docs/release-notes/v0.4.9.md`.

- [ ] **Step 1: Failing test:** `test_release_notes_exist_for_manifest_version` in `tests/test_versioning.py` (`docs/release-notes/v<manifest>.md` exists and its first heading names `0.4.9`-style version of the manifest). Run it; it passes already for 0.4.9, so first prove it fails with a temporary manifest value, then restore.
- [ ] **Step 2:** Add a PR-only workflow step: when the diff against the base branch touches any path outside `docs/`, `tests/` and `.github/`, `docs/release-notes/v<manifest>.md` must be in the diff; otherwise fail with the sentence from `docs/releasing.md`. Mark it in the PR as the implementer's call (spec silent). Verify on a throwaway branch that it fails without the notes and passes with them.
- [ ] **Step 3:** `docs/releasing.md`: before publishing a pre-release whose diff touches `server/image/` or the OpenClaw pin, the sensor must be on and the last `vzdump` of the VM less than 26 h old; the Promotion gate lists both.
- [ ] **Step 4:** Notes: remove the draft comment and "(draft)" marks only in the release commit; here make every line real, fill `(#N)`, and make `All changes` match `gh pr list --state merged`.
- [ ] **Step 5:** `scripts/test-all.sh` → `ALL GREEN`. Commit `docs(release): heavy-release check and notes guards`.

### Task 7: House side (outside the repo, after the release is installed)

**Files:** `/config/packages/friday_producao.yaml`, test `cd /config/tools/friday_voz && python3 -m unittest -q test_producao`.

- [ ] **Step 1:** Add an automation that notifies the owner when `binary_sensor.friday_server_snapshot_available` stays `off` for 10 minutes (not on `unavailable`), reading only the integration's entity; extend `test_producao` to pin it.
- [ ] **Step 2:** `automation.reload`; force the sensor off is not possible from outside, so verify by the automation trace after a Developer Tools state override only if the owner agrees.
- [ ] **Step 3:** Back up the file first (`.bak.<date>`), commit nothing (not in the repo), note it in `docs/claude/friday-producao.md`.

## Self-review

- Spec coverage: §3.1 Task 1+4; §3.2 Task 2; §3.3 Task 3; §3.4 Task 5; §3.5 Task 6; house alert Task 7; rollout in the notes gate (Task 6).
- Calls beyond the spec: the CI notes guard and the notes-exist test (Task 6) implement the owner's rule of 02/12; the sensor icon; `blocked_reason` as the dedupe state.
- Finding to confirm with the owner: nothing in the orchestrator today publishes an older `integration_target` (a server never goes back by itself), so `kind == "rollback"` is not produced by any current path. Task 5 implements the approved design; replacing it by "integration never installs an older version" would delete the `kind` key and shrink Task 5.
