# OTA reliability (v0.4.9) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task, with the model split in "Execution process" below. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A heavy server update no longer dies on a stale OpenClaw lock (the real cause of the v0.4.8 rollback of 02/12), the owner sees a broken snapshot/rollback path the day it breaks, hears about the first failure of a heavy server update, and the integration stops undoing a version it is ahead with.

**Architecture:** A read-only readiness probe on the Proxmox snapshot client feeds (a) a cached value the server agent publishes as a sensor, (b) a gate in `ServerInstaller._apply` before a heavy install, and (c) a new `blocked` result the orchestrator turns into one notification per transition. First-failure notifications hang on the existing `_server_result`. The integration's self-update ignores any target older than itself.

**Tech Stack:** Python 3.14, pytest on the VM through `scripts/test.sh`, Home Assistant custom integration.

**Spec:** `docs/superpowers/specs/2026-12-02-ota-reliability-design.md` (approved 02/12; §3.4 is the simple rule). Notes file: `docs/release-notes/v0.4.9.md`.

## Execution process (the owner's documented process; do not improvise)

- **Branch and PR:** everything lands in **PR #74** (`docs/v0.4.9-ota-reliability`, worktree `/config/dev/ha-friday-wt-v049`), which is already out of draft. The version is already `0.4.9`. Never push to master, never force-push; commit after every task, push after every group review.
- **Models, always passed explicitly in each Agent call:** implementers **haiku** (one subagent per task); task and group reviewers **sonnet**; the final review of the whole branch **opus**. Task 6 needs judgment (CI workflow): implementer **sonnet**. A task a Haiku cannot finish after one retry is not silently escalated: stop and tell the owner first.
- **Review groups** (a fresh Sonnet reviews each group's diff against its tasks and this plan before the next group starts): G1 = Tasks 0–3, G2 = Tasks 4–5, G3 = Task 6. After G3: one Opus review of `git diff origin/master...HEAD`, written to the ledger.
- **Ledger:** `/config/docs/superpowers/sdd/2026-12-02-ota-reliability/` with `progress.md` (one line per task: status, commit, test counts), `task-N-report.md` (implementer reports) and `final-review.md`.
- **Every implementer prompt** carries: the task text, "Global Constraints", the file contents it must edit, and these stop rules: (1) a test in this plan that fails for a reason that is a fixture detail, not behaviour: stop and report, never weaken an assertion; (2) anything the task does not pin: stop and ask, never guess; (3) never read or print a secret (`local.env`, tokens); (4) never run anything outside `scripts/test.sh` and git in the worktree.
- **Every behaviour-changing task also edits `docs/release-notes/v0.4.9.md`** (its line plus its `(#74)`), as `docs/releasing.md` requires.

## Global Constraints

- No token, URL, host or node name in any exception message, log line or notification (existing rule of `ota/proxmox.py`).
- Additive state keys only: an older integration ignores them, an older server publishes without them.
- Owner-facing notification text in pt-BR in the style of `ota/notify.py`; English in entity names, notes, code and commits. In English notes avoid "train" and "pitch", and "push" as a verb; say "notification".
- A sensor with no known value is `unavailable`, never `unknown` (same rule as `FridaySwitch.available`).
- Tests first. Run on the VM from the worktree: `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh <paths> -q` (expected last line `N passed`). Before the group-3 review: `FRIDAY_TEST_DIR=ha-friday-v049 scripts/test-all.sh` must print `ALL GREEN`.
- Commit messages in English, ending with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_011KLcqJCUVmznixqZ3YydGN`.

## Review Focus

1. Proxmox unreachable, 401, timeout or malformed JSON: readiness is `ok=None`, never raises, never blocks an install, never leaks the token (Task 1, 2).
2. `hasFeature` as `1`, `0`, `true`, `false`, `"1"`, `"0"` (Task 1).
3. Feature ok but the token lacks one privilege: `ok=False`, `missing_privileges`, names exactly the absent ones (Task 1, 2).
4. A manual **Install** press while blocked is consumed and counts nothing (Task 2).
5. Notification dedupe: blocked polled repeatedly = one; recovered then blocked again = two; same (tag, stage) failure repeated = one; the failure that exhausts the retries sends only the exhausted message (Tasks 2, 3).
6. No snapshot client (`snapshots is None`): sensor `unavailable`, gate does not block, the existing `no proxmox token` failure at the snapshot step is unchanged (Tasks 2, 4).
7. A stale lock from a dead container is recovered; a live gateway's or a missing lock is never touched (Task 0).
8. Integration older than, equal to and newer than the target; and a missing/garbage target (Task 5).

## File Structure

| File | Responsibility |
|---|---|
| `server/image/gateway_loop.sh` | `recuperar_trava`, called by `migrar_openclaw` before the doctor |
| `agents/server/friday_server_agent/ota/proxmox.py` | `Readiness`, `ProxmoxSnapshots.readiness()` |
| `agents/server/friday_server_agent/ota/server_install.py` | preflight gate and `heavy` flag in `_apply` |
| `agents/server/friday_server_agent/ota/orchestrator.py` | cached `snapshot_readiness()`, `blocked` result, first-failure notification |
| `agents/server/friday_server_agent/ota/notify.py` | `format_blocked`, `format_first_failure` |
| `agents/server/friday_server_agent/collectors.py`, `__main__.py` | **Snapshot available** descriptor and state keys |
| `custom_components/friday/binary_sensor.py` | a binary sensor with no value is `unavailable` |
| `custom_components/friday/self_update.py` | never install an older target, `ahead_of_server` |
| `docs/releasing.md`, `docs/claude/friday-producao.md`, `tests/test_versioning.py`, `.github/workflows/tests.yml` | process |

---

### Task 0: Recover a stale OpenClaw lock before the doctor (root cause of 02/12)

**Why (measured 02/12):** v0.4.8's container ran `openclaw doctor --fix`; it waited 95 s and failed with "holder 87 at unknown host, last renewed 4358693 s ago" (lock file `.openclaw/tmp/openclaw-0/gateway.f0c08177.lock`, written by the gateway of 13/10). Without the migration the 2026.11.6 gateway refuses the agent databases (schema 27) and never gets healthy, so the OTA rolled back after 600 s. Rehearsed on a copy of the state: `openclaw gateway recover-lock --json` returns `{present, holders, confirmation}`; `openclaw gateway recover-lock --confirm <confirmation>` then the doctor exits 0 and the databases go to schema 38.

**Files:** Modify `server/image/gateway_loop.sh`; Test `server/image/test_gateway_loop.sh`; release notes.

**Interfaces — produces:** shell function `recuperar_trava` (no arguments, always returns 0) called inside `migrar_openclaw` right before the `timeout ... openclaw doctor --fix` line (so only when the doctor is going to run); variable `GW_PROC="${GW_PROC:-/proc}"`; function `gateway_vivo` (true when some `$GW_PROC/<pid>/comm` equals `openclaw-gateway`).

Behaviour of `recuperar_trava`: if `gateway_vivo` → log `[doctor] gateway vivo neste container; não mexo na trava` and return. Else run `openclaw gateway recover-lock --json`; if `jq -r '.present // false'` is `true` and `.confirmation` is non-empty, log `[doctor] trava de gateway antigo; recuperando` and run `openclaw gateway recover-lock --confirm "<confirmation>"`; on non-zero exit log `[doctor] recuperação da trava falhou (código N); sigo para o doctor`. Any other case: do nothing, silently. Never prints the confirmation.

- [ ] **Step 1: Tests.** In `test_gateway_loop.sh` extend the fake `openclaw` (the `case "$1"` block) with a branch before `doctor)`:
```sh
  gateway) if [ "$2" = recover-lock ]; then
      echo "recover $*" >> "$ORDEM_LOG"; echo "$*" >> "$RECOVER_LOG"
      [ "$3" = --json ] && echo "${LOCK_JSON:-{\"present\": false}}"
      [ "$3" = --confirm ] && exit "${RECOVER_RC:-0}"; exit 0
    fi ;;
```
and make the existing `doctor)` branch also append `echo "doctor" >> "$ORDEM_LOG"`. Export `ORDEM_LOG="$TMP/ordem" RECOVER_LOG="$TMP/recover.log" GW_PROC="$TMP/proc"` next to the other exports and `mkdir -p "$TMP/proc"`. Append before the final `exit $falhou`:
```sh
# ---- Trava velha do gateway (02/12): recuperar antes do doctor, só sem gateway vivo neste container.
LOCK='{"present": true, "holders": ["x"], "confirmation": "abc123"}'
limpa() { rm -f "$DOCTOR_LOG" "$GW_DOCTOR_MARCA" "$ORDEM_LOG" "$RECOVER_LOG"; rm -rf "$TMP/proc"; mkdir -p "$TMP/proc"; : > "$TMP/log"; }
versao_oc 2026.11.6
limpa; ( export LOCK_JSON="$LOCK"; . "$DIR/gateway_loop.sh"; migrar_openclaw )
[ "$(tr '\n' ' ' < "$ORDEM_LOG")" = "recover gateway recover-lock --json recover gateway recover-lock --confirm abc123 doctor " ] \
  && ok "trava velha: recupera com a confirmação e só depois roda o doctor" || erro "ordem: $(cat "$ORDEM_LOG" 2>/dev/null)"
grep -q "abc123" "$TMP/log" && erro "a confirmação apareceu no log" || ok "confirmação não vai para o log"
limpa; ( export LOCK_JSON='{"present": false}'; . "$DIR/gateway_loop.sh"; migrar_openclaw )
[ ! -s "$RECOVER_LOG" ] || [ "$(wc -l < "$RECOVER_LOG")" = 1 ] && grep -qv -- "--confirm" "$RECOVER_LOG" && grep -q doctor "$DOCTOR_LOG" \
  && ok "sem trava: só inspeciona, não recupera, doctor roda" || erro "sem trava: $(cat "$RECOVER_LOG")"
limpa; mkdir -p "$TMP/proc/42"; echo openclaw-gateway > "$TMP/proc/42/comm"
( export LOCK_JSON="$LOCK"; . "$DIR/gateway_loop.sh"; migrar_openclaw )
[ ! -e "$RECOVER_LOG" ] && grep -q doctor "$DOCTOR_LOG" && grep -q "gateway vivo" "$TMP/log" \
  && ok "gateway vivo: não mexe na trava, doctor roda" || erro "gateway vivo: recuperou"
limpa; ( export LOCK_JSON="$LOCK" RECOVER_RC=1; . "$DIR/gateway_loop.sh"; migrar_openclaw )
grep -q "recuperação da trava falhou" "$TMP/log" && grep -q doctor "$DOCTOR_LOG" \
  && ok "recuperação falhou: registra e segue para o doctor" || erro "recuperação falhou: sem registro"
limpa; echo 2026.11.6 > "$GW_DOCTOR_MARCA"; ( export LOCK_JSON="$LOCK"; . "$DIR/gateway_loop.sh"; migrar_openclaw )
[ ! -e "$ORDEM_LOG" ] && ok "versão já migrada: nem inspeciona a trava" || erro "versão já migrada mexeu na trava"
```
- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh` does not run shell tests; run `bash server/image/test_gateway_loop.sh` on the VM from the worktree copy (the runner of `scripts/test-all.sh` already calls it) — expected FAIL on the new checks.
- [ ] **Step 3: Implement** `gateway_vivo` and `recuperar_trava` in `gateway_loop.sh` as specified, with the call placed immediately before the `timeout "$GW_DOCTOR_MAX" openclaw doctor` line (after the version/marca checks and the `[doctor] migrando` log). Do **not** change what happens when the doctor fails (the gateway still starts; the OTA health decides). Use `grep -qsx openclaw-gateway "$GW_PROC"/[0-9]*/comm` for `gateway_vivo`. `set -u` safety: the script is sourced, keep variables defaulted.
- [ ] **Step 4:** run `bash server/image/test_gateway_loop.sh` — all `ok`, exit 0; and `bash server/image/test_openclaw_pin.sh` unchanged.
- [ ] **Step 5:** Notes (Fixes line "The server update died on a stale lock", Image area line, gate item); commit `fix(image): recover a stale OpenClaw lock before the doctor`.

---

### Task 1: Readiness probe

**Files:** Modify `agents/server/friday_server_agent/ota/proxmox.py`; Test `tests/agents/test_ota_proxmox.py` (append).

**Interfaces — produces:**
```python
REQUIRED_PRIVILEGES = ("VM.Snapshot", "VM.Snapshot.Rollback", "VM.PowerMgmt", "VM.Audit")

@dataclass(frozen=True)
class Readiness:
    ok: bool | None          # True ready, False known broken, None cannot tell
    reason: str = ""         # "" | "snapshot_unsupported" | "missing_privileges" | "unreachable"
    missing: tuple[str, ...] = ()

class ProxmoxSnapshots:
    def readiness(self) -> Readiness
```

- [ ] **Step 1: Append these tests** (the file already defines `API`, `TOKEN`, `fake`, and imports `proxmox as p`):
```python
FEATURE = f"{API}/qemu/101/feature?feature=snapshot"
PERMS = "https://pve.example:8006/api2/json/access/permissions?path=/vms/101"
GRANTS = {"/vms/101": {priv: 1 for priv in p.REQUIRED_PRIVILEGES}}


def _ready(feature, perms):
    request, _ = fake({("GET", FEATURE): feature, ("GET", PERMS): perms})
    return p.ProxmoxSnapshots(API, "101", TOKEN, request=request).readiness()


def test_readiness_ok():
    assert _ready({"hasFeature": 1}, GRANTS) == p.Readiness(True)


def test_readiness_no_feature():
    assert _ready({"hasFeature": 0}, GRANTS) == p.Readiness(False, "snapshot_unsupported")


@pytest.mark.parametrize("value,expected", [(1, True), (True, True), ("1", True), (0, False), (False, False), ("0", False)])
def test_readiness_accepts_hasfeature_spellings(value, expected):
    assert _ready({"hasFeature": value}, GRANTS).ok is expected


def test_readiness_missing_privilege_names_the_absent_ones():
    grants = {"/vms/101": {k: 1 for k in p.REQUIRED_PRIVILEGES if k != "VM.PowerMgmt"}}
    assert _ready({"hasFeature": 1}, grants) == p.Readiness(False, "missing_privileges", ("VM.PowerMgmt",))


def test_readiness_unreachable_is_none():
    boom = RuntimeError("no route")
    assert _ready(boom, GRANTS) == p.Readiness(None, "unreachable")
    assert _ready({"hasFeature": 1}, boom) == p.Readiness(None, "unreachable")
    assert _ready("not a dict", GRANTS) == p.Readiness(None, "unreachable")
    assert _ready({"hasFeature": 1}, {"/vms/999": {}}) == p.Readiness(None, "unreachable")


def test_readiness_never_leaks_the_token(caplog):
    result = _ready(RuntimeError(f"401 {TOKEN}"), GRANTS)
    assert TOKEN not in repr(result) and TOKEN not in caplog.text
```
- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh tests/agents/test_ota_proxmox.py -q` — expected FAIL (`AttributeError: module ... has no attribute 'REQUIRED_PRIVILEGES'`).
- [ ] **Step 3: Implement** in `proxmox.py`. Add `from dataclasses import dataclass`. Give `_call` a `root: bool = False` parameter: when true the base is `self.api.split("/nodes/")[0]` instead of `self.api` (the permissions endpoint is not under `nodes`); keep its error handling unchanged. Then:
```python
def _has_feature(value) -> bool:
    return value in (1, True, "1", "true", "True")

    def readiness(self) -> Readiness:
        """Read-only: can this VM be snapshotted and rolled back by the token we hold? Never raises."""
        try:
            feature = self._call("GET", f"qemu/{self.vmid}/feature?feature=snapshot")
            if not isinstance(feature, dict):
                return Readiness(None, "unreachable")
            if not _has_feature(feature.get("hasFeature")):
                return Readiness(False, "snapshot_unsupported")
            perms = self._call("GET", f"access/permissions?path=/vms/{self.vmid}", root=True)
        except Exception:  # noqa: BLE001 - ProxmoxError or anything else: we cannot tell
            return Readiness(None, "unreachable")
        granted = perms.get(f"/vms/{self.vmid}") if isinstance(perms, dict) else None
        if not isinstance(granted, dict):
            return Readiness(None, "unreachable")
        missing = tuple(priv for priv in REQUIRED_PRIVILEGES if not granted.get(priv))
        return Readiness(False, "missing_privileges", missing) if missing else Readiness(True)
```
(`_has_feature` is module-level; `readiness` is a method of `ProxmoxSnapshots`.)
- [ ] **Step 4:** Same command — expected PASS (whole file).
- [ ] **Step 5:** Commit `feat(ota): read-only snapshot readiness probe`.

---

### Task 2: Preflight gate, `blocked` result and notification

**Files:** Modify `ota/server_install.py` (`_apply`), `ota/orchestrator.py` (`__init__`, `_server_result`, new `snapshot_readiness`), `ota/notify.py`; Test `tests/agents/test_ota_server_install.py`, `tests/agents/test_ota_notify.py` (both append); release notes.

**Interfaces — consumes:** `Readiness` (Task 1). **Produces:**
- `ServerInstaller._apply` returns `{"result": "blocked", "stage": "preflight", "error": <reason>, "missing": list[str], "tag": tag}` when `"container" in comps` and `self.snapshots is not None` and `self.snapshots.readiness().ok is False`. The check goes right after the heavy-idle `deferred` return and before `work = os.path.join(...)`.
- `Orchestrator.snapshot_readiness(self, max_age_s: float = 300) -> Readiness | None`.
- `notify.format_blocked(tag: str, reason: str, missing: list[str]) -> str`.

- [ ] **Step 1: Tests.** In `test_ota_server_install.py`: add `from friday_server_agent.ota import proxmox as prx  # noqa: E402` to the imports; add to class `Snaps` (in `__init__`: `self.readiness_value = prx.Readiness(True)`) and the method `def readiness(self): return self.readiness_value`; add to `FakeInstaller.__init__`: `self.snapshots = None`; then append:
```python
BLOCKED = {"result": "blocked", "stage": "preflight", "error": "snapshot_unsupported", "missing": [], "tag": "v0.3.0"}


class CountingSnaps:
    def __init__(self, value):
        self.value, self.n = value, 0

    def readiness(self):
        self.n += 1
        return self.value


def test_heavy_install_blocked_when_snapshot_impossible(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(False, "snapshot_unsupported")
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out == BLOCKED
    assert w.installs() == [] and w.snaps.calls == []


def test_blocked_names_the_missing_privileges(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(False, "missing_privileges", ("VM.PowerMgmt",))
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "blocked" and out["missing"] == ["VM.PowerMgmt"]


def test_light_install_ignores_readiness(tmp_path):
    w = World(tmp_path, changed=["voice_gateway/bot.py"])
    w.snaps.readiness_value = prx.Readiness(False, "snapshot_unsupported")
    assert w.inst.apply("v0.3.0", NEW, MANIFEST)["result"] == "installed"


def test_unknown_readiness_does_not_block(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"])
    w.snaps.readiness_value = prx.Readiness(None, "unreachable")
    assert w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)["result"] == "installed"


def test_blocked_counts_no_attempt_and_notifies_once(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED] * 3)
    for _ in range(3):
        w.orch.poll()
    assert not w.store.data["server_ota"].get("attempts")
    assert len(w.orch.installer.calls) == 3
    assert len(w.pushed) == 1 and "v0.3.0" in w.pushed[0] and "desfeita" in w.pushed[0]


def test_blocked_notifies_again_after_the_gate_was_passed(tmp_path):
    fail = {"result": "failed", "component": "container", "stage": "health", "error": "x"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED, fail, BLOCKED])
    for _ in range(3):
        w.orch.poll()
        w.now += 90000
    assert len([m for m in w.pushed if "desfeita" in m]) == 2


def test_recovery_seen_by_the_probe_rearms_the_notification(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED, BLOCKED])
    w.orch.poll()
    w.orch.installer.snapshots = CountingSnaps(prx.Readiness(True))
    w.orch.snapshot_readiness(max_age_s=0)
    w.orch.poll()
    assert len(w.pushed) == 2


def test_manual_press_while_blocked_is_consumed_and_counts_nothing(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[BLOCKED])
    w.orch.install_server()
    w.orch.poll()
    so = w.store.data["server_ota"]
    assert w.orch.installer.calls == [("v0.3.0", True)]
    assert so["install_requested"] is False and not so.get("attempts")


def test_snapshot_readiness_is_cached_and_none_without_a_client(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")])
    assert w.orch.snapshot_readiness() is None
    snaps = CountingSnaps(prx.Readiness(True))
    w.orch.installer.snapshots = snaps
    assert w.orch.snapshot_readiness().ok is True
    w.orch.snapshot_readiness()
    assert snaps.n == 1
    w.now += 301
    w.orch.snapshot_readiness()
    assert snaps.n == 2
    w.orch.snapshot_readiness(max_age_s=0)
    assert snaps.n == 3
```
In `test_ota_notify.py` (use the module alias that file already imports for `ota/notify.py`; below it is `nt`):
```python
def test_format_blocked_is_plain_and_names_the_cause():
    msg = nt.format_blocked("v0.4.9", "snapshot_unsupported", [])
    assert "v0.4.9" in msg and "não poderia ser desfeita" in msg
    msg = nt.format_blocked("v0.4.9", "missing_privileges", ["VM.PowerMgmt"])
    assert "VM.PowerMgmt" in msg
```
- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-v049 bash scripts/test.sh tests/agents/test_ota_server_install.py tests/agents/test_ota_notify.py -q` — expected FAIL.
- [ ] **Step 3: Implement.**
  - `notify.py`:
```python
def format_blocked(tag: str, reason: str, missing: list[str]) -> str:
    why = ("o acesso ao Proxmox perdeu permissões: " + ", ".join(missing)) if reason == "missing_privileges" \
        else "o Proxmox não consegue tirar snapshot da VM"
    return (f"F.R.I.D.A.Y.: a atualização {tag} do servidor não foi iniciada: {why}, e esta atualização não poderia "
            "ser desfeita se falhasse. Ela espera o problema ser corrigido e tenta de novo sozinha.")
```
  - `server_install.py`, in `_apply`, between the `heavy_idle` return and `work = ...`:
```python
        if "container" in comps and self.snapshots is not None:
            ready = self.snapshots.readiness()
            if ready.ok is False:  # known impossible: do not start what could not be undone (spec §3.2)
                return {"result": "blocked", "stage": "preflight", "error": ready.reason,
                        "missing": list(ready.missing), "tag": tag}
```
  - `orchestrator.py`: in `__init__` next to `self._build_failed`: `self._readiness: tuple[float, object] | None = None`. New method:
```python
    def snapshot_readiness(self, max_age_s: float = 300):
        """The installer's snapshot client's readiness, cached for `max_age_s` (0 = ask now); None without a client."""
        snaps = getattr(self.installer, "snapshots", None)
        if snaps is None:
            return None
        now = self._clock()
        if self._readiness is not None and now - self._readiness[0] < max_age_s:
            return self._readiness[1]
        value = snaps.readiness()
        self._readiness = (now, value)
        if value.ok is True:
            with self.store.lock:
                so = self.store.data["server_ota"]
                if so.pop("blocked_reason", None) is not None:
                    self.store.save()
        return value
```
    In `_server_result`, inside the second `with self.store.lock:` block, right after the `stage, error = ...` line, add `if result != "blocked": so.pop("blocked_reason", None)`, and change the following `if result == "installed":` into `elif`, preceded by:
```python
            if result == "blocked":  # not an attempt: nothing is counted, one notification per transition
                if so.get("blocked_reason") != error:
                    so["blocked_reason"] = error
                    self.notifier.queue(nt.format_blocked(tag, error, list(out.get("missing") or [])),
                                        self.store.data["pushes"])
```
- [ ] **Step 4:** Same command, then `bash scripts/test.sh tests/agents -q` — expected PASS.
- [ ] **Step 5:** Notes (Fixes line "A broken way back went unnoticed…" gets `(#74)`); commit `feat(ota): hold a heavy server install that could not be undone`.

---

### Task 3: First-failure notification for heavy server updates

**Files:** Modify `ota/server_install.py` (`_apply`), `ota/orchestrator.py` (`_server_result`), `ota/notify.py`; Test `tests/agents/test_ota_server_install.py`, `tests/agents/test_ota_notify.py` (append); release notes.

**Interfaces — produces:** every `failed`/`rolled_back` result of `_apply` after the plan is known carries `"heavy": bool(heavy)`; `notify.format_first_failure(tag: str, stage: str, error: str, retry_at: float | None, now: float, staying_on: str | None) -> str`; state `so["failure_notified"] = "<tag>:<stage>"`, popped on `installed`.

- [ ] **Step 1: Tests** (append to `test_ota_server_install.py`):
```python
HEAVY_FAIL = {"result": "failed", "component": "container", "stage": "snapshot", "error": "proxmox task failed",
              "heavy": True}


def test_failure_results_carry_the_heavy_flag(tmp_path):
    w = World(tmp_path, changed=["server/image/Dockerfile"], snapshots=False)
    out = w.inst.apply("v0.3.0", NEW, MANIFEST, manual=True)
    assert out["result"] == "failed" and out["heavy"] is True
    (tmp_path / "b").mkdir()
    w2 = World(tmp_path / "b", changed=["voice_gateway/bot.py"], fail_install=("voice-gateway",))
    out2 = w2.inst.apply("v0.3.0", NEW, MANIFEST)
    assert out2["result"] in ("failed", "rolled_back") and out2["heavy"] is False


def test_first_heavy_failure_notifies_once(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, HEAVY_FAIL])
    w.orch.poll()
    w.now += 90000
    w.orch.poll()
    assert len(w.pushed) == 1 and "v0.3.0" in w.pushed[0] and "snapshot" in w.pushed[0] and "de novo" in w.pushed[0]


def test_another_stage_notifies_again(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, {**HEAVY_FAIL, "stage": "health"}])
    w.orch.poll()
    w.now += 90000
    w.orch.poll()
    assert len(w.pushed) == 2


def test_light_failure_is_silent(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{**HEAVY_FAIL, "heavy": False}])
    w.orch.poll()
    assert w.pushed == []


def test_rolled_back_heavy_notifies(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[{**HEAVY_FAIL, "result": "rolled_back", "stage": "health"}])
    w.orch.poll()
    assert len(w.pushed) == 1


def test_the_exhausting_failure_sends_only_the_exhausted_message(tmp_path):
    b = {**HEAVY_FAIL, "stage": "health"}
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL] * 4 + [b])
    for _ in range(5):
        w.now += 90000
        w.orch.poll()
    assert len(w.pushed) == 2 and "5 tentativas" in w.pushed[1] and "5 tentativas" not in w.pushed[0]


def test_failure_with_auto_install_off_says_waiting_for_you(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL])
    w.orch.set_auto(False)
    w.orch.install_server()
    w.orch.poll()
    assert len(w.pushed) == 1 and "aguarda você" in w.pushed[0]


def test_install_clears_the_failure_marker(tmp_path):
    w = _orch(tmp_path, [rel("v0.3.0")], results=[HEAVY_FAIL, {"result": "installed", "installed": []}])
    w.orch.poll()
    assert w.store.data["server_ota"]["failure_notified"] == "v0.3.0:snapshot"
    w.now += 90000
    w.orch.poll()
    assert "failure_notified" not in w.store.data["server_ota"]
```
and to `test_ota_notify.py`:
```python
def test_format_first_failure():
    msg = nt.format_first_failure("v0.4.9", "snapshot", "boom", 1900.0, 1000.0, "v0.4.8")
    assert "v0.4.9" in msg and "snapshot" in msg and "~15 min" in msg and "v0.4.8" in msg
    msg = nt.format_first_failure("v0.4.9", "snapshot", "boom", None, 1000.0, None)
    assert "aguarda você" in msg and "versão anterior" in msg
```
- [ ] **Step 2:** run the two files — expected FAIL.
- [ ] **Step 3: Implement.**
  - `notify.py`:
```python
def format_first_failure(tag: str, stage: str, error: str, retry_at: float | None, now: float,
                         staying_on: str | None) -> str:
    stay = f"Segue na versão {staying_on}." if staying_on else "Segue na versão anterior."
    if retry_at is None:
        again = "Ela aguarda você para tentar de novo."
    else:
        minutes = max(1, round((retry_at - now) / 60))
        when = f"~{minutes} min" if minutes < 90 else f"~{round(minutes / 60)} h"
        again = f"Tenta de novo em {when}."
    return f"F.R.I.D.A.Y.: a atualização {tag} do servidor falhou em {stage} ({error}). {again} {stay}"
```
  - `server_install._apply`: right after `heavy = [...]`, define `def fin(out: dict) -> dict: return {**out, "tag": tag, "heavy": bool(heavy)}` and use it in the three failure returns that today build `{... "tag": tag}`: the `prepare` failure (`return {"result": "failed", "stage": e.stage, "error": e.error, "tag": tag}`), the `Busy` branch's `{**out, "tag": tag}` and the final `{**self._rollback(run, comp, e), "tag": tag}`.
  - `orchestrator._server_result`, in the `elif result in ("rolled_back", "failed"):` branch, replace the existing exhausted block by:
```python
                if a.exhausted and not was_exhausted:
                    self.notifier.queue(nt.format_exhausted("o servidor", tag, a.last_stage, error,
                                                            so.get("installed_tag")), self.store.data["pushes"])
                elif out.get("heavy") and so.get("failure_notified") != f"{tag}:{stage}":
                    retry_at = a.next_at if (self.store.auto_install and not a.exhausted) else None
                    self.notifier.queue(nt.format_first_failure(tag, stage, error, retry_at, now,
                                                                so.get("installed_tag")), self.store.data["pushes"])
                if out.get("heavy"):
                    so["failure_notified"] = f"{tag}:{stage}"
```
    and in the `installed` branch add `so.pop("failure_notified", None)`.
- [ ] **Step 4:** `bash scripts/test.sh tests/agents -q` — expected PASS.
- [ ] **Step 5:** Notes (New features: first-failure line, `(#74)`); commit `feat(ota): notify the first failure of a heavy server update`.

**G1 review (Sonnet) here.**

---

### Task 4: Snapshot available sensor

**Files:** Modify `agents/server/friday_server_agent/collectors.py`, `agents/server/friday_server_agent/__main__.py` (`ota_entities`), `custom_components/friday/binary_sensor.py`; Test `tests/agents/test_server_collectors.py`, create `tests/integration/test_snapshot_ready_sensor.py`; release notes.

**Interfaces — consumes:** `Orchestrator.snapshot_readiness()`. **Produces:** descriptor key `snapshot_ready`; state keys `snapshot_ready` (`True`/`False`/`None`) and `snapshot_ready_attributes` (`{"reason": str, "missing_privileges": list[str]}`); `FridayBinarySensor.available` is false when its value is `None`.

- [ ] **Step 1: Tests.** In `tests/agents/test_server_collectors.py`: add `ready` to the existing `FakeOrch` of `test_ota_state_carries_the_alpha_promotion` (a constructor-less class attribute is enough: `def snapshot_readiness(self): return None`), then append:
```python
def test_snapshot_available_descriptor():
    d = {x["key"]: x for x in c.capabilities(proxmox=True)}["snapshot_ready"]
    assert d["platform"] == "binary_sensor" and d["name"] == "Snapshot available"
    assert d["icon"] == "mdi:backup-restore" and d["category"] == "diagnostic"


def test_ota_state_carries_the_snapshot_readiness():
    from friday_server_agent import __main__ as m
    from friday_server_agent.ota import proxmox as prx

    class Orch:
        def __init__(self, ready):
            self.ready = ready

        def image_status(self):
            return {"tag": "v1.0.0"}

        def server_entity(self):
            return {"installed": "v1.0.0"}

        def status(self):
            return {"server": {"integration_target": "v1.0.0"}}

        def waiting_server(self):
            return {}

        def alpha_promotion(self):
            return None, {}

        def promotion_allowed(self):
            return True

        def snapshot_readiness(self):
            return self.ready

    out = m.ota_entities(Orch(prx.Readiness(False, "missing_privileges", ("VM.PowerMgmt",))))
    assert out["snapshot_ready"] is False
    assert out["snapshot_ready_attributes"] == {"reason": "missing_privileges", "missing_privileges": ["VM.PowerMgmt"]}
    assert m.ota_entities(Orch(prx.Readiness(True)))["snapshot_ready"] is True
    out = m.ota_entities(Orch(None))
    assert out["snapshot_ready"] is None and out["snapshot_ready_attributes"] == {"reason": "", "missing_privileges": []}
```
Create `tests/integration/test_snapshot_ready_sensor.py`:
```python
"""The Snapshot available binary sensor: on/off from the agent, `unavailable` without a value."""
from .test_connection import FakeAgent, fast_backoff, wait_for  # noqa: F401
from .test_switch_state import _hello, _push, _setup, _stop

SNAP = {"key": "snapshot_ready", "platform": "binary_sensor", "name": "Snapshot available",
        "category": "diagnostic", "icon": "mdi:backup-restore"}
ID = "binary_sensor.friday_srv1_snapshot_ready"
OK = {"snapshot_ready": True, "snapshot_ready_attributes": {"reason": "", "missing_privileges": []}}


async def test_snapshot_available_follows_the_agent(hass):
    agent = FakeAgent(_hello("server", "srv1", [SNAP], OK))
    entry = await _setup(hass, agent, "server")
    assert hass.states.get(ID).state == "on"
    await _push(hass, agent, {"snapshot_ready": False, "snapshot_ready_attributes":
                              {"reason": "snapshot_unsupported", "missing_privileges": []}})
    await wait_for(lambda: hass.states.get(ID).state == "off")
    assert hass.states.get(ID).attributes["reason"] == "snapshot_unsupported"
    await _push(hass, agent, {"snapshot_ready": None})
    await wait_for(lambda: hass.states.get(ID).state == "unavailable")
    await _stop(hass, entry, agent)


async def test_snapshot_available_without_a_value_is_unavailable(hass):
    agent = FakeAgent(_hello("server", "srv1", [SNAP]))
    entry = await _setup(hass, agent, "server")
    assert hass.states.get(ID).state == "unavailable"
    await _stop(hass, entry, agent)
```
- [ ] **Step 2:** `bash scripts/test.sh tests/agents/test_server_collectors.py tests/integration/test_snapshot_ready_sensor.py -q` — expected FAIL.
- [ ] **Step 3: Implement.** `collectors.py`, in the descriptor list after `ota_waiting_server`: `s("snapshot_ready", "Snapshot available", platform="binary_sensor", icon="mdi:backup-restore", **diag)`. `__main__.py`, in `ota_entities`, before the `return`: `ready = orch.snapshot_readiness()` and add to the returned dict `"snapshot_ready": None if ready is None else ready.ok, "snapshot_ready_attributes": {"reason": "" if ready is None else ready.reason, "missing_privileges": [] if ready is None else list(ready.missing)}`. `binary_sensor.py`, in `FridayBinarySensor`:
```python
    @property
    def available(self) -> bool:
        """No value = `unavailable`, never `unknown` (same rule as FridaySwitch)."""
        return super().available and self._value is not None
```
- [ ] **Step 4:** `bash scripts/test.sh tests/agents tests/integration -q` — expected PASS. If an existing test pinned `unknown` for a valueless binary sensor, or a test pins the server descriptor list/entity count, update only that expectation to include the new key and say so in the report; stop for anything else.
- [ ] **Step 5:** Notes (New features sensor line, Integration area line); commit `feat(ota): Snapshot available sensor`.

---

### Task 5: The integration never installs an older version

**Files:** Modify `custom_components/friday/self_update.py`; Test `tests/integration/test_self_update.py`; release notes.

**Interfaces — produces:** `maybe_self_update(...)` returns `"ahead"` when `version_key(target) < version_key(installed)` (nothing installed, `hass.data[DOMAIN]["ahead_of_server"] = target_tag`, logged at info only when that value changes); equal → `"already"` and `ahead_of_server` is `None`; `RestartPendingSensor.extra_state_attributes` returns `{"ahead_of_server": <tag or None>}`.

- [ ] **Step 1: Tests.** Replace `test_an_older_target_is_installed_rollback` in `tests/integration/test_self_update.py` by:
```python
async def test_an_older_target_is_never_installed(hass, installs):
    _hacs_entity(hass)
    assert await self_update.maybe_self_update(hass, "v0.2.0", "0.2.1") == "ahead"
    assert installs == []
    assert hass.data[DOMAIN]["ahead_of_server"] == "v0.2.0"


async def test_ahead_flag_clears_when_the_server_catches_up(hass, installs):
    _hacs_entity(hass)
    await self_update.maybe_self_update(hass, "v0.2.0", "0.2.1")
    assert await self_update.maybe_self_update(hass, "v0.2.1", "0.2.1") == "already"
    assert hass.data[DOMAIN]["ahead_of_server"] is None
    assert await self_update.maybe_self_update(hass, "v0.3.0", "0.2.1") == "installing"
    assert hass.data[DOMAIN]["ahead_of_server"] is None


async def test_restart_pending_sensor_shows_ahead_of_server(hass, installs):
    _hacs_entity(hass)
    agent = FakeAgent(hello([], {"ota_integration_target": "v0.0.1"}))
    entry = await setup(hass, agent)
    sid = "binary_sensor.friday_dev1_restart_pending"
    await wait_for(lambda: hass.states.get(sid) is not None)
    await wait_for(lambda: hass.states.get(sid).attributes.get("ahead_of_server") == "v0.0.1")
    assert installs == [] and hass.states.get(sid).state == "off"
    await hass.config_entries.async_unload(entry.entry_id)
    await agent.stop()
```
- [ ] **Step 2:** `bash scripts/test.sh tests/integration/test_self_update.py -q` — expected FAIL.
- [ ] **Step 3: Implement** in `self_update.py`. Replace the `try: if version_key(target_tag) == version_key(installed): return "already"` block of `maybe_self_update` with:
```python
    try:
        target_key, installed_key = version_key(target_tag), version_key(installed)
    except ValueError:
        return "none"
    store = hass.data.setdefault(DOMAIN, {})
    ahead = target_tag if target_key < installed_key else None
    if store.get("ahead_of_server") != ahead:
        store["ahead_of_server"] = ahead
        if ahead:
            _LOGGER.info("Integration %s is ahead of the server target %s; not replacing it", installed, ahead)
        async_dispatcher_send(hass, SIGNAL_RESTART_PENDING)  # the sensor's attribute changed
    if ahead:
        return "ahead"
    if target_key == installed_key:
        return "already"
```
(`tried` below it then reuses `store`.) Add `extra_state_attributes` to `RestartPendingSensor`: `return {"ahead_of_server": self.hass.data.get(DOMAIN, {}).get("ahead_of_server")}`. Update the module docstring and the `maybe_self_update` docstring: remove "older = the server rolled back" and say an older target is never installed. In the same function's docstring the result list gains `ahead`.
- [ ] **Step 4:** `bash scripts/test.sh tests/integration -q` — expected PASS.
- [ ] **Step 5:** Notes (Fixes line "The integration undid a manual update", Integration area line, gate item with `ahead_of_server`); commit `fix(integration): never replace a version with an older target`.

**G2 review (Sonnet) here.**

---

### Task 6: Process, docs and guards (implementer: sonnet)

**Files:** Modify `docs/releasing.md`, `docs/claude/friday-producao.md`, `tests/test_versioning.py`, `.github/workflows/tests.yml`; finalize `docs/release-notes/v0.4.9.md`.

- [ ] **Step 1:** Add to `tests/test_versioning.py`:
```python
def test_release_notes_exist_for_the_manifest_version():
    notes = MANIFEST.parents[2] / "docs" / "release-notes" / f"v{_version()}.md"
    assert notes.is_file(), f"every release needs its notes: {notes.name}"
    assert notes.read_text(encoding="utf-8").lstrip().splitlines()[0].startswith(("#", "<!--"))
```
Prove it can fail (temporarily set the manifest to a version without a notes file, see it fail, restore).
- [ ] **Step 2:** In `.github/workflows/tests.yml` add a job `release-notes` that runs only on `pull_request`, checks out with `fetch-depth: 0`, computes the changed paths with `git diff --name-only origin/${{ github.base_ref }}...HEAD`, and fails with the sentence "Every PR updates the next release's notes (docs/releasing.md)" when any changed path is outside `docs/`, `tests/` and `.github/` and `docs/release-notes/v<manifest version>.md` is not among them. Verify on a throwaway branch (never merged, deleted afterwards) that it fails without the notes and passes with them; report both CI runs.
- [ ] **Step 3:** `docs/releasing.md`: a "Heavy release" paragraph: before publishing a pre-release whose diff touches `server/image/` or the OpenClaw pin, `binary_sensor.friday_server_snapshot_ready` must be on and the last `vzdump` of the VM must be less than 26 h old; the release's Promotion gate lists both.
- [ ] **Step 4:** `docs/claude/friday-producao.md`: under the virtiofs section add what the sensor's states mean (on / off with `reason` and `missing_privileges` / unavailable) and what to do for each.
- [ ] **Step 5:** Notes: replace every `(#N)` by `(#74)`, remove the draft comment and the "(draft)" marks, rewrite the Promotion gate items as final, and make `All changes` list the commits' work as one line per area plus `(#74)`.
- [ ] **Step 6:** `FRIDAY_TEST_DIR=ha-friday-v049 scripts/test-all.sh` → `ALL GREEN`. Commit `docs(release): heavy-release check and notes guards`.

**G3 review (Sonnet), then the final Opus review of `git diff origin/master...HEAD`.**

---

### Task 7: House side (outside the repo; after the release is installed — done by the orchestrator session, not a subagent)

- [ ] **Step 1:** Back up `/config/packages/friday_producao.yaml` (`.bak.<date>`), add an automation that notifies the owner when `binary_sensor.friday_server_snapshot_ready` stays `off` for 10 minutes (not on `unavailable`), reading only the integration's entity; extend `test_producao` to pin it; run `cd /config/tools/friday_voz && python3 -m unittest -q test_producao`.
- [ ] **Step 2:** `automation.reload`; check the automation loads without error. Do not force the sensor off in production without the owner's word.
- [ ] **Step 3:** Note the change in `docs/claude/friday-producao.md`.

## Self-review

- Spec coverage: §3.6 Task 0; §3.1 Tasks 1+4; §3.2 Task 2; §3.3 Task 3; §3.4 Task 5; §3.5 Task 6; house alert Task 7; the owner's 02/12 rule (every PR updates the notes) in the execution process and Task 6.
- Calls beyond the spec: the CI notes guard and the notes-exist test (Task 6, implements the owner's rule); `blocked_reason` and `failure_notified` as dedupe state; `binary_sensor` unavailable-without-value (applies to all binary sensors; the owner's rule for switches, extended).
- Types: `Readiness`/`snapshot_readiness`/`format_blocked`/`format_first_failure` have one signature each, used identically in Tasks 1–4.
- Proportion: code blocks are tests, signatures and the few bodies the tests do not determine.
