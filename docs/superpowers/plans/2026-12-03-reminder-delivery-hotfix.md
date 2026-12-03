# Reminder delivery hotfix (v0.4.10) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every brain reminder rings the satellite again (the run must end with a final reply), existing jobs are fixed once, and a reminder that still ends empty alerts the owner's phone with its name and text.

**Architecture:** A new brain skill `criar-lembrete` creates/lists/cancels reminder jobs through the OpenClaw gateway RPC with a fixed shape (Telegram `announce` + `/reminder` completion webhook + a tool allow-list without send tools). A one-shot script strips `message` from the existing jobs. The server agent reads `task_runs` (read-only sqlite) and publishes a binary sensor with the empty runs; a house automation (outside the repo) pushes them.

**Tech Stack:** Python 3 stdlib (skill, migration), pytest (`tests/`), the OpenClaw 2026.11.6 CLI `openclaw gateway call cron.*` and `openclaw cron edit`, sqlite3 (read-only), Home Assistant YAML.

**Spec:** `docs/superpowers/specs/2026-12-03-reminder-delivery-hotfix-design.md`. Read it first. Where this plan differs from the spec (facts found while planning), the plan wins and says so in "Facts fixed while planning".

## Facts fixed while planning (verified 03/12 on the VM)

- `openclaw cron add --webhook` is the **primary** webhook mode and is exclusive with `--announce`: the CLI cannot create `completionDestination`. The working path is `openclaw gateway call cron.add --params '<json>' --json` (accepts `delivery.completionDestination` and an explicit `payload.toolsAllow`).
- `cron.add` without `toolsAllow` stores `['*']`, not a default list: the spec's "default list minus `message`" is not possible for new jobs. **New jobs get a curated allow-list** `REMINDER_TOOLS` (read, web_search, web_fetch, memory_search, memory_get). **Existing jobs** keep their list minus `message` (a `['*']` job gets `REMINDER_TOOLS`).
- The run summary is **not** in a `cron_run_receipts` column. It is in `task_runs` (`runtime='cron'`, `source_id`=job id, `ended_at` ms) inside `detail_json`: keys `summary`, `delivered`, `deliveryStatus`, `deliverySuppressionReason` (`"silent"` for an intentional `NO_REPLY`). Empty run = `status='succeeded'` and empty `detail.summary` and `deliverySuppressionReason != 'silent'`. Verified: the 09:15 job "Lembrete Mamão" has `summary` None, no suppression reason, `delivered` true (lost for the satellite); the holiday forecast has `deliverySuppressionReason: 'silent'` (not lost).
- **One-shot jobs are deleted after they run** (`deleteAfterRun`), and the `task_runs` record keeps neither name nor message: only `detail_json.delivery.intended` (`channel: telegram` = an `announce` job) and `summary`. So the alert cannot join the run to `cron_jobs`. It classifies a run by its record, and gets name and text from a **cache of reminder jobs** that the 60 s sample keeps while the job still exists (persisted in a small JSON file so a restart does not lose it). A run whose job was never cached is still reported, with `name` and `message` `None`.
- A job created through the CLI/RPC is not owned by the brain's session, and the brain can delete only its own session's jobs. So the skill also offers `list` and `cancel` (the brain must be able to cancel what it created).
- New reminders use `sessionTarget: "isolated"` (like the forecast jobs), not `"current"`.
- The server device gets its entities from descriptors in `collectors.py`; a state key `<key>_attributes` (dict) becomes the entity attributes (no integration code change).
- Version: master is `0.4.9` (alpha, tag exists). This release is `0.4.10`: bump `custom_components/friday/manifest.json` and add `docs/release-notes/v0.4.10.md`.

## Global Constraints

- Git: branch `fix/reminder-delivery` (already created from `origin/master`, one spec commit on it). Commit messages and branch in English. End every commit with the two attribution lines already used by the spec commit (`Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` and the `Claude-Session:` line). Never `--no-verify`; never force-push. The pre-commit/pre-push sweep must print "Sweep clean".
- No secret, chat id, IP or owner name in the repo: the Telegram chat id comes from `FRIDAY_TELEGRAM_CHAT`, the owner name from `FRIDAY_OWNER_NAME` (placeholders rendered by `brain/skills/install.sh`).
- Model-facing texts (the skill's SKILL.md and the job preamble) state facts, never orders, never name internal mechanisms to be read aloud (`designing-for-friday` rules 4, 14).
- Telegram delivery path stays OpenClaw's `announce`. Do not touch `voice_gateway/canal_casa.py`, `/reminder`, timers or the satellite.
- Tests run on the VM: `bash scripts/test.sh <pytest args>` (rsync + python:3.14 container). Full gate before the PR: `bash scripts/test-all.sh` must end ALL GREEN.
- Identifiers are English; user-facing strings of the entities are English (integration convention).
- Stop and ask the controller (do not guess) if a step's expected output does not match.

## Review Focus

1. A reminder whose job instruction is empty or only whitespace: `criar.py` must refuse (exit 2), never create a job that can only end empty.
2. `--at` with no timezone offset and a time already in the past: refuse (exit 2) instead of creating a job that never fires or fires at once.
3. `--tools-extra` naming a send tool (`message`, `conversations_send`, `conversations_turn`, `sessions_send`, `sessions_spawn`, `tts`): refuse (exit 2).
4. A forecast-style job that is legitimately silent (`NO_REPLY`, `deliverySuppressionReason: "silent"`) must never raise the alert.
5. A job whose later run has a final reply must clear its own earlier lost entry; entries older than 24 h expire.
6. A one-shot reminder is deleted after it runs: its lost run must still be reported, with the name and text taken from the cache, and with `None` for both when the job was never cached.

---

### Task 1: Skill `criar-lembrete` (create, list, cancel)

**Files:**
- Create: `brain/skills/criar-lembrete/criar.py`
- Create: `brain/skills/criar-lembrete/criar.sh`
- Create: `brain/skills/criar-lembrete/SKILL.md`
- Modify: `brain/skills/install.sh` (add the `{TELEGRAM_CHAT}` placeholder → `FRIDAY_TELEGRAM_CHAT`, in the `keys` dict and in the `missing` check)
- Test: `tests/tools/test_criar_lembrete.py`

**Interfaces:**
- Produces (used by Task 2 via `importlib` from the file path):
  - `WEBHOOK_URL = "http://127.0.0.1:7860/reminder"`
  - `TIMEZONE = "America/Sao_Paulo"`
  - `REMINDER_TOOLS: list[str] = ["read", "web_search", "web_fetch", "memory_search", "memory_get"]`
  - `FORBIDDEN_TOOLS: frozenset[str] = frozenset({"message", "conversations_send", "conversations_turn", "sessions_send", "sessions_spawn", "tts"})`
  - `PREAMBLE: str` (contains the literal placeholders `{DONO}`; the install step renders them)
  - `build_job(name: str, message: str, *, at: str | None, cron: str | None, telegram_chat: str, tools_extra: list[str] | None = None, thinking: str | None = None, now: datetime | None = None) -> dict` returning the `cron.add` params.
  - `main(argv: list[str], call=run_gateway, telegram_chat: str | None = None) -> int`
  - `run_gateway(method: str, params: dict) -> dict` runs `openclaw gateway call <method> --params <json> --json` and returns the parsed JSON.
- Consumes: nothing from other tasks.

The job shape `build_job` returns (this is the contract; tests pin it):

```python
{"name": name, "enabled": True, "agentId": "friday", "sessionTarget": "isolated", "wakeMode": "now",
 "schedule": {"kind": "at", "at": "<ISO UTC, Z>"} | {"kind": "cron", "expr": cron, "tz": "America/Sao_Paulo"},
 "deleteAfterRun": True,            # only for kind "at"
 "payload": {"kind": "agentTurn", "message": PREAMBLE + "\n\n" + message.strip(),
             "toolsAllow": REMINDER_TOOLS + extras, "thinking": thinking},   # "thinking" only when given
 "delivery": {"mode": "announce", "channel": "telegram", "to": telegram_chat,
              "completionDestination": {"mode": "webhook", "to": WEBHOOK_URL}}}
```

- [ ] **Step 1: Write the failing tests** in `tests/tools/test_criar_lembrete.py`. Load the module with `importlib.util.spec_from_file_location("criar", ROOT/"brain/skills/criar-lembrete/criar.py")`. Tests (names and assertions exactly):
  - `test_one_shot_shape`: `build_job("Mamão", "comprar mamão", at="2026-12-10T09:00:00", cron=None, telegram_chat="123", now=datetime(2026,12,3,tzinfo=timezone.utc))` → `schedule == {"kind":"at","at":"2026-12-10T12:00:00Z"}` (offset-less means America/Sao_Paulo, UTC-3), `deleteAfterRun is True`, `sessionTarget == "isolated"`, `delivery == {"mode":"announce","channel":"telegram","to":"123","completionDestination":{"mode":"webhook","to":"http://127.0.0.1:7860/reminder"}}`, `payload["toolsAllow"] == REMINDER_TOOLS`, `payload["message"].endswith("comprar mamão")` and `payload["message"].startswith(PREAMBLE)`.
  - `test_cron_shape`: `cron="0 9 14-20 * *"` → `schedule == {"kind":"cron","expr":"0 9 14-20 * *","tz":"America/Sao_Paulo"}` and `"deleteAfterRun" not in job`.
  - `test_at_with_offset_is_converted_to_utc`: `at="2026-12-10T09:00:00-03:00"` → `"2026-12-10T12:00:00Z"`.
  - `test_empty_message_refused`: `message="   "` raises `ValueError`.
  - `test_past_time_refused`: `at` earlier than `now` raises `ValueError`.
  - `test_exactly_one_of_at_or_cron`: both or neither raises `ValueError`.
  - `test_forbidden_extra_tools_refused`: parametrize over `FORBIDDEN_TOOLS`; `tools_extra=[t]` raises `ValueError`. And `tools_extra=["exec"]` is accepted and appended.
  - `test_no_forbidden_tool_in_default_list`: `set(REMINDER_TOOLS).isdisjoint(FORBIDDEN_TOOLS)`.
  - `test_thinking_only_when_given`.
  - `test_main_create_calls_cron_add_once`: `main(["create","--name","x","--at","2031-01-01T10:00:00","--message","m"], call=fake, telegram_chat="123")` → fake called once with `("cron.add", params)`; returns 0; prints the job id from the fake's return (`{"id":"abc"}`) as `created abc`.
  - `test_main_list_filters_reminder_jobs`: fake returns `{"jobs":[job_with_webhook, job_without]}` for `("cron.list", {})`; output lists only the one whose `delivery.completionDestination.to` ends with `/reminder`, one line each: `<id>\t<next ISO or "-">\t<name>`.
  - `test_main_cancel_calls_cron_remove`: `main(["cancel","abc"], call=fake)` → fake called with `("cron.remove", {"id":"abc"})`; returns 0.
  - `test_main_returns_2_on_refusal`: empty message → return code 2, message on stderr.
  - `test_install_renders_telegram_chat`: run `brain/skills/install.sh` against a temp workspace and a temp `local.env` with `FRIDAY_TELEGRAM_CHAT=999` (follow the pattern of `tests/tools/test_install_scripts.py`: `FRIDAY_WORKSPACE`, `FRIDAY_LOCAL_CONFIG`, `FRIDAY_VERSION_LINE` env) and assert `criar.sh` in the temp workspace contains `999` and no `{TELEGRAM_CHAT}`.
- [ ] **Step 2: Run to verify they fail**: `bash scripts/test.sh tests/tools/test_criar_lembrete.py -q` → FAIL (module file missing).
- [ ] **Step 3: Implement `criar.py`** with the signatures above. Approach: `argparse` with subcommands `create|list|cancel`; `build_job` validates in this order (empty message, exactly one of at/cron, forbidden extras, past time) and raises `ValueError`; `main` catches `ValueError`, prints `error: <msg>` to stderr and returns 2. `at` parsing: `datetime.fromisoformat`; if naive, attach `zoneinfo.ZoneInfo("America/Sao_Paulo")`; output `.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")`. `PREAMBLE` text (English, facts):
  `This is a scheduled reminder for {DONO}. Your final reply is the reminder: the scheduler sends it to {DONO} on Telegram and rings it at home. This run has no send tool, so answer with the text itself, in the language of the reminder.`
  `run_gateway` uses `subprocess.run(["openclaw","gateway","call",method,"--params",json.dumps(params),"--json"], capture_output=True, text=True, timeout=60, check=True)` and `json.loads(stdout)`; for `cron.list` the result shape is the one `openclaw gateway call cron.list` prints (`{"jobs":[...]}`; if it prints a bare list, accept both).
- [ ] **Step 4: Implement `criar.sh`** (`#!/bin/sh`, executable): `exec python3 "$(dirname "$0")/criar.py" "$@"`, with `FRIDAY_TELEGRAM_CHAT={TELEGRAM_CHAT}` exported on the line before (the placeholder is replaced at install). `criar.py` reads `os.environ["FRIDAY_TELEGRAM_CHAT"]` when `telegram_chat` is not passed.
- [ ] **Step 5: Write `SKILL.md`** (frontmatter `name: criar-lembrete`, `description: Use ao criar, listar ou cancelar um lembrete agendado do {DONO} ...` in pt-BR like `falar-em-casa`). Body: the three commands with an example each; the facts: a reminder job is created with Telegram delivery and the house ring already set; its final reply is the text delivered; the job can read and search but has no send tool; extras via `--tools-extra`; `--at` without offset is Brasília time; recurring uses `--cron` (5 fields); cancel by id from `list`. Facts only, no orders in caps.
- [ ] **Step 6: Update `brain/skills/install.sh`**: add `"{TELEGRAM_CHAT}": "FRIDAY_TELEGRAM_CHAT"` to the `keys` dict (the existing `missing` check then covers it). Update the header comment to list the new placeholder.
- [ ] **Step 7: Run the tests** → all pass: `bash scripts/test.sh tests/tools/test_criar_lembrete.py tests/tools/test_install_scripts.py -q` → PASS.
- [ ] **Step 8: Commit** `feat(brain): criar-lembrete skill creates reminders with a fixed delivery shape`.

---

### Task 2: One-time migration of the existing jobs

**Files:**
- Create: `scripts/migrate_reminder_tools.py`
- Test: `tests/tools/test_migrate_reminder_tools.py`

**Interfaces:**
- Consumes (Task 1): `REMINDER_TOOLS` from `brain/skills/criar-lembrete/criar.py`, loaded by file path with `importlib`.
- Produces:
  - `plan(jobs: list[dict]) -> list[dict]` returning `[{"id","name","before": list[str], "after": list[str]}]` only for jobs that change. Rules: job selected iff `delivery.completionDestination.to` ends with `/reminder`; `toolsAllow == ["*"]` → `after = REMINDER_TOOLS`; explicit list containing `"message"` → same list without it (order kept); anything else → not listed (already fixed or no list).
  - `main(argv, list_jobs=..., edit=...) -> int`: dry-run by default (prints the plan, changes nothing); `--apply` calls `edit(id, after)` per change = `openclaw cron edit <id> --tools a,b,c` run in the container; prints `ok <id>` / `FAIL <id>`; returns 1 if any edit failed.

- [ ] **Step 1: Write the failing tests** (`tests/tools/test_migrate_reminder_tools.py`):
  - `test_wildcard_job_gets_curated_list`, `test_explicit_list_loses_only_message_and_keeps_order`, `test_job_without_reminder_webhook_is_untouched` (e.g. the Memory Dreaming job, `delivery: {"mode":"none"}`), `test_already_fixed_job_is_not_listed`, `test_idempotent` (`plan` over the result of applying `plan` returns `[]`), `test_dry_run_calls_no_edit` (fake `edit` raises if called), `test_apply_calls_edit_with_comma_joined_tools`, `test_apply_failure_returns_1`.
- [ ] **Step 2: Run** `bash scripts/test.sh tests/tools/test_migrate_reminder_tools.py -q` → FAIL.
- [ ] **Step 3: Implement** the script per the interface. `list_jobs` default runs `openclaw cron list --json` and returns the `jobs` list; `edit` default runs `openclaw cron edit <id> --tools <csv> --json`. Both default runners call `subprocess.run(["openclaw", ...])` and are only used in production (the VM container); unit tests inject fakes. Header docstring says it runs inside the friday container: `sudo docker exec -e HOME=/share/openclaw-poc/home friday python3 /path/migrate_reminder_tools.py` is the controller's job at deploy, not this task's.
- [ ] **Step 4: Run** the new tests → PASS.
- [ ] **Step 5: Commit** `feat(brain): one-time migration removing the message tool from reminder jobs`.

---

### Task 3: Empty-run detection in the server agent

**Files:**
- Modify: `agents/server/friday_server_agent/reminders.py`
- Modify: `agents/server/friday_server_agent/collectors.py` (add one descriptor next to `reminders.DESCRIPTOR`)
- Modify: `agents/server/friday_server_agent/__main__.py:357` (the `Source` keys)
- Test: `tests/agents/test_server_reminders_lost.py`

**Interfaces:**
- Produces in `reminders.py`:
  - `LOST_WINDOW_MS = 24 * 3600 * 1000`
  - `CACHE_PATH = os.environ.get("FRIDAY_REMINDER_CACHE", "/srv/friday/state/reminder-jobs.json")`
  - `remember(job_rows, cache: dict) -> dict` where `job_rows` = `(job_id, job_json)` for ALL jobs: for each job whose `delivery.completionDestination.to` ends with `/reminder`, sets `cache[job_id] = {"name": job name, "message": payload message without the paragraph before the first blank line}` (a message with no blank line is kept whole); returns the same dict. Drops cache entries older than 30 days (`cache[id]["seen"]` = epoch seconds set on every remember).
  - `load_cache(path) -> dict` / `save_cache(path, cache) -> None` (JSON; `load_cache` returns `{}` on any OSError/ValueError; `save_cache` ignores OSError).
  - `lost(run_rows, cache: dict, now_ms: int) -> list[dict]` where `run_rows` = `(source_id, ended_at_ms, detail_json)` from `task_runs` (`runtime='cron'`, `status='succeeded'`), any order. Returns `[{"job_id","name","at": ISO UTC of ended_at,"message","delivered": bool}]` (`name`/`message` from `cache`, else `None`), newest first, max 10.
  - `sample(db: str = DB, cache_path: str = CACHE_PATH) -> dict` now returns `{"reminders": [...], "reminder_delivery_problem": bool, "reminder_delivery_problem_attributes": {"items": [...]} | None}` (attributes `None` when the list is empty).
- Consumes: the existing `pending`, `DB`, `MAX_ITEMS`, `DESCRIPTOR`.

Selection rule (pin it in tests): a run is **lost** iff `detail.delivery.intended` exists (the job used `announce`), `ended_at_ms >= now_ms - LOST_WINDOW_MS`, `detail.summary` is empty/None, and `detail.deliverySuppressionReason != "silent"`. A lost run is **cleared** when the same job has a later run (`ended_at` greater) that is not lost (it has a summary or is silent).

- [ ] **Step 1: Write the failing tests** (`tests/agents/test_server_reminders_lost.py`, same `sys.path` insert as `tests/agents/test_server_collectors.py`). Helper `job(id, name, to="http://127.0.0.1:7860/reminder", message="PREAMBLE...\n\ntext")`, `run(id, ended, summary=None, suppress=None, delivered=True)`. Tests:
  - `test_empty_run_is_lost` (summary None, no suppression → one item with `name`, `message == "text"`, `delivered is True`).
  - `test_silent_no_reply_is_not_lost` (`deliverySuppressionReason: "silent"`).
  - `test_run_with_summary_is_not_lost`.
  - `test_run_without_announce_delivery_is_ignored` (`detail.delivery` absent or without `intended`, e.g. Memory Dreaming).
  - `test_one_shot_deleted_job_uses_the_cache` (run row only, cache has the job → name and message come from the cache) and `test_unknown_job_is_reported_without_name` (cache empty → `name is None and message is None`).
  - `test_remember_caches_only_reminder_jobs_and_strips_the_preamble` (a job with `/reminder` is cached with the message text after the first blank line; a job without the webhook is not; a message without a blank line is kept whole; entries older than 30 days dropped).
  - `test_cache_roundtrip_and_bad_file` (`save_cache` then `load_cache` equal; a corrupt file gives `{}`).
  - `test_old_run_expires` (`ended_at = now - LOST_WINDOW_MS - 1`).
  - `test_later_good_run_clears_earlier_lost`; and the reverse (later empty run after a good one → lost).
  - `test_not_delivered_flag_is_carried` (`delivered=False` → `"delivered": False`).
  - `test_sample_publishes_flag_and_attributes` using a sqlite file built in `tmp_path` with the needed columns only (`cron_jobs(job_id TEXT, job_json TEXT, state_json TEXT)` and `task_runs(runtime TEXT, source_id TEXT, status TEXT, ended_at INTEGER, detail_json TEXT)`) and `sample(db, cache_path=tmp_path/"c.json")`: the flag is `True`, attributes `{"items": [...]}`, and the cache file now exists.
  - `test_descriptor_for_the_binary_sensor`: `collectors` descriptors list contains `key == "reminder_delivery_problem"` with `platform == "binary_sensor"` and `device_class == "problem"`.
- [ ] **Step 2: Run** `bash scripts/test.sh tests/agents/test_server_reminders_lost.py -q` → FAIL.
- [ ] **Step 3: Implement** `remember`, `load_cache`, `save_cache`, `lost` as pure functions and extend `sample`: it loads the cache, runs `remember` over `select job_id, job_json from cron_jobs`, saves the cache, then calls `lost` over `select source_id, ended_at, detail_json from task_runs where runtime='cron' and status='succeeded' and ended_at >= ?` (parameter `now_ms - LOST_WINDOW_MS`). `reminder_delivery_problem` is `True` when the list is non-empty. Keep `pending` unchanged and the read-only `mode=ro` connection.
- [ ] **Step 4: Add the descriptor** in `collectors.py` right after `reminders.DESCRIPTOR`: `s("reminder_delivery_problem", "Reminder not delivered", platform="binary_sensor", device_class="problem", icon="mdi:bell-alert-outline", **diag)`. Make it read `diag` like its neighbours.
- [ ] **Step 5: Wire the keys** at `__main__.py:357`: `c.Source(["reminders", "reminder_delivery_problem", "reminder_delivery_problem_attributes"])`.
- [ ] **Step 6: Run** `bash scripts/test.sh tests/agents -q` → PASS (the whole agents suite, to catch descriptor-count tests).
- [ ] **Step 7: Commit** `feat(server-agent): publish a binary sensor for reminders that ended without a final reply`.

---

### Task 4: `AGENTS.md` coherence test and the reminder paragraph text

**Files:**
- Modify: `voice_gateway/test_lembrete_destino.py`
- (The `AGENTS.md` paragraph itself lives on the VM, outside the repo: step 3 gives its text and the controller applies it.)

**Interfaces:**
- Consumes (Task 1): the skill file `brain/skills/criar-lembrete/criar.py` (for `WEBHOOK_URL`), read as text with a regex, no import (the test file has no pytest and runs on the VM inside the bot image).

- [ ] **Step 1: Write the failing test** `test_agents_aponta_para_a_skill_de_lembretes` in `test_lembrete_destino.py`: reads `AGENTS`, asserts it contains `criar-lembrete` and the same webhook URL as `WEBHOOK_URL = "..."` parsed with `re.search(r'WEBHOOK_URL = "([^"]+)"', open(os.path.join(AQUI, "..", "brain", "skills", "criar-lembrete", "criar.py")).read())`. Skip the test (like its neighbours) when the workspace does not exist.
- [ ] **Step 2: Run** `scripts/test-all.sh` voice-gateway step is slow; run only this file on the VM as the existing header says. Expected before the AGENTS.md edit: FAIL on the new test only.
- [ ] **Step 3 (controller only, production edit on the VM):** replace the paragraph that starts `- Reminders and where their result goes:` in `/srv/friday/home/.openclaw/workspace/friday/AGENTS.md` (keep the `delivery` JSON line as reference for jobs made by hand) with this text, made of facts:
  `- Reminders and where their result goes: a satellite request reaches you through the gateway HTTP endpoint, in a conversation with no outbound channel, so anything a scheduled job writes after the voice hangs up is read by nobody unless the job has a delivery. The skill criar-lembrete creates, lists and cancels reminders with the delivery already set: the final reply of the job is the text that reaches the owner on Telegram and rings the voice satellite at home, and the job has no send tool (it can read and search). A reminder created by hand with the cron tool reaches the owner only if its run ends with a final reply and carries this delivery: ` + the existing JSON line.` Keep the rest of the paragraph (date rules, do-not-disturb note, timers) unchanged. Back up the file first (`cp AGENTS.md AGENTS.md.bak.20261203_reminders`).
- [ ] **Step 4: Run** the test again after the controller's edit → PASS.
- [ ] **Step 5: Commit** the test only: `test(voice-gateway): AGENTS.md must point reminders to the criar-lembrete skill`.

---

### Task 5: Release notes and version

**Files:**
- Modify: `custom_components/friday/manifest.json` (`"version": "0.4.10"`)
- Create: `docs/release-notes/v0.4.10.md`
- Test: `tests/test_versioning.py` (existing, must stay green); `bash scripts/test_check_release_notes.sh`

- [ ] **Step 1:** Set the manifest version to `0.4.10`.
- [ ] **Step 2:** Create `docs/release-notes/v0.4.10.md` following `v0.4.9.md`'s section order (title line, one summary paragraph, `## Fixes`, `## Promotion gate (stable)`; no breaking changes, no new-feature section). Content: title `F.R.I.D.A.Y. 0.4.10: scheduled reminders ring the satellite again`; fix entry "Scheduled reminders reached Telegram but never rang the satellite" (cause in one sentence: the brain sent them with its own message tool and the run ended without a final reply, so the scheduler never told the house; fix: new `criar-lembrete` skill with a fixed delivery and no send tool, existing jobs migrated once) and a second entry "A reminder that ends without a final reply now alerts the phone" with the new `Reminder not delivered` sensor. Promotion gate: (a) the next scheduled reminder at its time shows `lembrete do agendador (job ...)` in the bot log and rings (or `calado`/`fora_de_casa`), (b) the `Reminder not delivered` sensor stays off for 48 h, (c) one reminder created by voice goes through `criar-lembrete`. Mention that this release carries only this fix on top of 0.4.9.
- [ ] **Step 3: Run** `bash scripts/test_check_release_notes.sh` and `bash scripts/test.sh tests/test_versioning.py -q` → PASS.
- [ ] **Step 4: Commit** `docs(release): v0.4.10 notes and version`.

---

### Task 6: Deploy, live proof and migration (controller only, not a subagent)

Requires the owner's OK for the paid proof (already given on 03/12: 2–3 runs, estimate far below R$ 1). Nothing here is delegated.

- [ ] **Step 1:** `bash scripts/test-all.sh` → ALL GREEN. Review gates of the process passed (Sonnet per task, Opus whole-branch).
- [ ] **Step 2:** Deploy from the branch: `scripts/deploy.sh brain-skills <ref>` and `scripts/deploy.sh server-agent <ref>` (read `scripts/deploy.sh` usage first; satellite is not touched). Confirm `criar.sh` exists in the workspace skills and renders the real chat id (do not print it).
- [ ] **Step 3:** Apply the `AGENTS.md` edit from Task 4 step 3; run the coherence test → PASS.
- [ ] **Step 4 (live proof A):** create one test reminder 2 min ahead with `criar.sh create --name "zz-proof" --at <now+2min> --message "teste do lembrete: responda apenas 'prova ok'"`; at its time confirm in order: the run in `task_runs` has `summary`; Telegram received it; the bot log has `lembrete do agendador (job ...)`; the satellite rang or the bot reported `calado`/`fora_de_casa`. Record the evidence in the PR body.
- [ ] **Step 5 (live proof B, alert detection on real data):** a deliberately empty run cannot be forced reliably, so use the real ones: the 03/12 09:10 and 09:15 one-shot runs are in production `task_runs` with no summary, and their jobs are already deleted (so `name` and `message` are `None`: the cache did not exist yet). Run `reminders.sample()` against the production sqlite with a temporary `FRIDAY_REMINDER_CACHE` path (inside the container; read-only database) and confirm `reminder_delivery_problem` is `True` with those two items. They expire 24 h after their run (09:10 and 09:15 on 04/12): do this before then. Name and text from the cache are proved by Step 4's own test reminder: create it, wait one 60 s sample, check the cache file holds its name and text.
- [ ] **Step 6:** Create the house push automation (outside the repo) in `/config/packages/friday_producao.yaml`: trigger `state` of `binary_sensor.friday_server_reminder_not_delivered` to `on` (confirm the real entity id in the HA entity registry first); action the owner phone notify service (the one named by `FRIDAY_OWNER_NOTIFY`) with title `Lembrete não tocou em casa` and message built from the attribute `items` (name + message of each, one line each); `mode: queued`; no `critical`. Back up the file first (`.bak.20261203_reminders`), `check_config`, `automation.reload`. Verify by listing the sensor state (no fake alert). **Final-review ruling:** the trigger is NOT only `state to on`: the sensor can stay `on` for 24 h and a second empty reminder then adds an item with no state change. Trigger on the state AND on changes of the `items` attribute, dedupe per `job_id`+`at` (store the last notified keys in an `input_text`) and push only the new items. Create and verify it BEFORE Step 7's `--apply`.
- [ ] **Step 7:** Migration: dry-run (`python3 scripts/migrate_reminder_tools.py`) inside the container, read the plan with the owner-visible job names, then `--apply`; list the jobs again and confirm no `/reminder` job has `message` and that `cron list` still shows every job with the same schedule and `delivery`. Keep the pre-migration `cron list --json` saved at `/srv/friday/state/reminders-before-20261203.json` (mode 600) for rollback. After each `cron edit`, confirm `payload.toolsAllowIsDefault` is not true (a re-stamp would silently bring `message` back). Before `--apply`, confirm in the dry-run that no job's `after` is empty (`--tools ""` disables all tools). Before the deploy confirm the owner's Telegram key exists in the VM config without printing it (`install.sh` now requires it).
- [ ] **Step 8:** Next scheduled real reminder (the next run in `cron list`) is watched live as the non-regression proof; Telegram must arrive as before.

### Task 7: PR (ready) and release (controller; merge and tag need the owner's OK)

- [ ] **Step 1:** `git fetch origin`; if `origin/master` moved, merge it into the branch (no force-push). Push the branch.
- [ ] **Step 2:** Final whole-branch review with Opus (read-only); fix findings.
- [ ] **Step 3:** `gh pr create --base master` as a **ready** PR (not draft: in ha-friday the live proof happens in the alpha after the merge) with: the problem, the fix, tests, the live-proof evidence, and the **promotion gate** from the release notes (next reminder rings; sensor off for 48 h) written in the body. The PR body ends with the two attribution lines for PRs.
- [ ] **Step 4:** After the owner's OK: merge, push master, tag `v0.4.10` as a **pre-release** (alpha) with notes from `docs/release-notes/v0.4.10.md` (use the `writing-friday-release-notes` skill), then watch the OTA offer. Promotion to stable only after the soak and the owner's OK.

---

## Self-review

- **Spec coverage:** skill (T1) · AGENTS.md fact + coherence (T4) · migration (T2) · empty-run alert, server side (T3) and house push (T6) · tests/proof/rollout (T1–T3 tests, T6 proof, T7 PR/release) · release `v0.4.10` only this fix (T5). Spec §1's "default list minus message" is replaced by the curated list (facts section); spec §4 source "receipts/state" is replaced by `task_runs.detail_json`.
- **Types:** `build_job`, `REMINDER_TOOLS`, `FORBIDDEN_TOOLS`, `WEBHOOK_URL` defined in T1 and consumed in T2 and T4 with the same names; `lost`/`sample`/descriptor key `reminder_delivery_problem` consistent across T3 and T6.
- **Non-regression:** Telegram `announce` unchanged in every job shape; the skill refuses empty instructions; the migration only removes `message`; the alert carries name and text; T6 step 8 watches a real reminder.
