# OTA reliability: see a broken rollback path the day it breaks (v0.4.9)

Status: approved 2026-12-02. Opens v0.4.9, the release after v0.4.8. v0.4.8 is withdrawn: its first real server install (02/12) was rolled back (F4) and the OTA marks such a pre-release as failed; v0.4.9 carries its content.

## 1. Why

v0.4.8 never installed on the server. It is the first release with a heavy server update after the recordings disk was
attached to the VM (30/11) as a raw block device, which Proxmox cannot snapshot (`feature=snapshot` → `hasFeature: 0`).
The OTA needs that snapshot: the OpenClaw 2026.11.6 migration cannot be undone, so the snapshot is the only way back.

Fixed on 02/12 without code: `recordings` is a virtiofs share, the VM has only snapshot-capable disks
(`docs/claude/friday-producao.md`, "Gravações em virtiofs"). What the code must still fix is **how long it took to
find out** (30 h, found by the owner trying by hand) and one bug that hid the real state:

| # | Finding (measured 02/12) | Where |
|---|---|---|
| F1 | The failure was silent. A failed install is retried after 15 min, 1 h, 6 h, 24 h and only the 5th failure pushes (~31 h), only inside 07:30–22:00. The owner's manual presses zero the counter (`install_requested` → `attempts=None`), so the 5th failure never came: state showed `failures: 2`. | `ota/orchestrator.py` `_server_result`, `ota/retry.py`, `ota/notify.py` |
| F2 | Nothing watches the rollback path itself. A change to the VM hardware, a token privilege or a Proxmox upgrade can break it days before the update that needs it. | `ota/proxmox.py`, `__main__.py` |
| F4 | **Root cause of the v0.4.8 rollback (found 02/12 after the first real attempt).** With the snapshot fixed, the container's `openclaw doctor --fix` failed: a lock file of 13/10 (`gateway.f0c08177.lock`, holder pid 87) cannot be proven dead from the new container. No migration, the 2026.11.6 gateway refuses the agent databases, health fails after 600 s, rollback. The rehearsal of 28/11 did not have that file. | `server/image/gateway_loop.sh` |
| F3 | The integration undid the owner's manual install. `ota_integration_target` is the installed server tag; the integration reads any target different from its own version as "the server rolled back" and reinstalls it. With the server stuck on v0.4.7 it installed v0.4.7 over a manual v0.4.8 (log 09:15:57 "installed through HACS (was 0.4.8)"). | `custom_components/friday/self_update.py` |

## 2. Goals / non-goals

Goals
1. A broken rollback path is visible within minutes, before any update needs it.
2. The first failure of a heavy server update reaches the owner the same day.
3. The integration never replaces a version by itself unless the server says it deliberately went back.
4. A heavy release is not published without proof that snapshot and rollback work on the real VM.

Non-goals (my calls)
- Changing the retry schedule, the 48 h soak or the promotion rules.
- A second, file-level copy of the brain state before heavy updates. The target is the same confidence as the design
  of 10/11, not more; revisit if the snapshot ever proves insufficient.
- Making manual presses keep the failure counter. The push on the first failure makes the counter irrelevant to
  visibility; the reset stays as documented behaviour.
- Anything about satellites: their updates are light or already visible in `update.*` entities.

Anti-goal: an alarm that cries wolf. A probe that cannot reach Proxmox says "unknown", never "broken".

## 3. Design

### 3.1 Snapshot readiness (F2)
`ProxmoxSnapshots.readiness()` (`ota/proxmox.py`) asks Proxmox two read-only questions with the snapshot token the
agent already holds:
- `GET qemu/<vmid>/feature?feature=snapshot` → `hasFeature`.
- `GET access/permissions?path=/vms/<vmid>` (the token's own rights) → must hold `VM.Snapshot`,
  `VM.Snapshot.Rollback`, `VM.PowerMgmt`, `VM.Audit`.

Returns `ok` (`True`/`False`/`None` when Proxmox is unreachable or the answer is malformed), plus `reason`
(`snapshot_unsupported` | `missing_privileges`) and the list of missing privileges. No token, URL or host in any
message or log (the existing rule of `proxmox.py`).

The server agent samples it with its other Proxmox metrics and publishes two state keys. The integration shows a
binary sensor **Snapshot available** (device Server, diagnostic): on = ready, off = not, `unavailable` while unknown
(never `unknown`: a switch shows the real state, never the intention); attributes `reason`, `missing_privileges`.

House side (outside the repo, same rollout): an alert in `packages/friday_producao.yaml` pushes to the owner when the
sensor stays off for 10 min, read from the integration's entity only (that package's rule since 06/11).

### 3.2 Preflight gate before a heavy install
The orchestrator calls `readiness()` right before a heavy server install, after the idle wait, instead of
discovering the problem at the snapshot step:
- `ok is False` → the install is **not attempted**, no attempt is counted, the server stays as it is. One event
  `blocked`/`preflight` and one push per transition into the blocked state (re-armed when it recovers).
- `ok is True` or `None` → go on; the existing snapshot step remains the real gate (`None` must not block a good
  install because a probe timed out).

### 3.3 First failure pushes (F1)
- A **failed or rolled-back heavy server install** queues a push on the first occurrence, once per (tag, stage), with
  the stage, the error, when it will be tried again (or "waiting for you" after a manual press) and the version the
  server stays on. Existing rules still apply: pushes go out only in the 07:30–22:00 window, queued otherwise.
- The existing "exhausted after 5 attempts" push stays.
- Light installs (satellite, light server components) keep today's behaviour: they heal on retry and a push per
  failure would be noise.

### 3.4 Integration self-update (F3)
Decision of the owner (02/12): the simplest rule. The integration **never installs a version older than the one it
runs**. It installs a target newer than itself, as today; an older target is ignored, logged once at info, and exposed
as the attribute `ahead_of_server` of the restart-pending sensor, so a manual install ahead of the server is visible,
not silent. No new state key and no change on the server side.

Why not an explicit `rollback` marker (the first draft): no path of the orchestrator publishes an older
`integration_target` today (the server never goes back by itself and a snapshot rollback happens before the target is
published), so the marker would be dead code. If a deliberate server rollback is ever added, it brings its own marker.

### 3.6 Stale lock before the doctor (F4)
Before `openclaw doctor --fix`, and only when no gateway runs in this container, the loop inspects the lock with
`openclaw gateway recover-lock --json` and, if one is present, confirms its recovery with the fingerprint it returned.
Rehearsed on a copy of the real state (02/12): without it the doctor fails exactly as in production; with it the doctor
exits 0 and the agent databases migrate (schema 27 → 38). A failed recovery is logged and the doctor still runs; what
happens after a failed doctor is unchanged (the gateway starts, the OTA health decides), because a gateway that does
not start would end in the same rollback.

v0.4.8 stays withdrawn: its rollback marked its soak as failed, which is how the OTA withdraws a pre-release (nothing
clears it, and the image of v0.4.8 carries the same loop). v0.4.9 carries everything v0.4.8 had.

### 3.5 Release gate for heavy releases (goal 4)
`docs/releasing.md` gets a "Heavy release" step: before publishing a pre-release whose diff touches `server/image/`
or the OpenClaw pin, the sensor of 3.1 must be on and the last `vzdump` of the VM must be less than 26 h old; the
release note's Promotion gate lists both. No CI job: CI cannot reach the Proxmox host.

## 4. Approaches considered

Readiness probe
- **A. Server agent, read-only Proxmox token (chosen).** Same token and code path the OTA uses, so it measures the
  real thing; the integration only shows an entity.
- B. A REST sensor in Home Assistant against Proxmox. Needs a Proxmox secret in HA and breaks the rule that the
  FRIDAY package reads only integration entities.
- C. Check only at update time. That is what failed.

Integration downgrade rule
- **A. Never downgrade (chosen by the owner, 02/12).** Kills the false positive with no new state; nothing produces a
  deliberate rollback today.
- B. Explicit `kind` marker from the server. Keeps a rollback nobody can trigger; dead code until one exists.
- C. Compare channels instead of versions. Larger change, same outcome.

First-failure push
- **A. Heavy server installs only (chosen).** Where failure is costly and retries are slow.
- B. Every failed install. Noise for self-healing light installs.
- C. Shorten the retry ladder. Changes timing that has soaked since 14/11 and still stays silent.

## 5. Constraints
- Version: PATCH bump (additive entity, behaviour fix, no public API removed) → `0.4.9`, manifest and tag together.
- State keys are additive (`snapshot_ready`, `snapshot_ready_attributes`); an older integration ignores them and an
  older server publishes without them.
- Text the owner reads (push, entity names) in plain terms: "the update can't be undone if it fails", not mechanism
  names. Push text in pt-BR like the existing ones in `ota/notify.py`.
- Tests first, `scripts/test-all.sh` ALL GREEN before the PR. Never print or log the token.

## 6. Left to the builder
The message wording and the sampling interval (the orchestrator's cache, 300 s). Tests: `tests/agents/test_ota_proxmox.py` (readiness: ok, no feature, missing
privilege, unreachable → `None`), `test_ota_orchestrator.py` (blocked without counting, push once per transition,
first-failure push, light failure silent), `tests/integration/test_self_update.py` (the existing "an older target is
installed (rollback)" test becomes "an older target is never installed" and the target is flagged), `tests/integration` for the sensor.

## 7. Rollout and proof
Alpha on master like any server change. Promotion gate for the owner: break the path on purpose is **not** asked
(it would block updates); instead (1) the sensor is on after the release is installed, (2) a deliberate read of the
logbook shows no `blocked` events, (3) the next heavy release is the real exercise. v0.4.8 keeps its own promotion gate; v0.4.9's notes carry only what v0.4.9 changes.
