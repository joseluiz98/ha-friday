# Hotfix design: reminders that always reach the satellite (v0.4.10)

Date: 2026-12-03. Status: awaiting the owner's approval. Scope: hotfix release `v0.4.10`, this fix only.

## Intent and why

A brain reminder (an OpenClaw cron job) must reach the owner on Telegram **and** ring the satellite at home. Since
at least 27/11 the satellite never rings. Evidence (03/12, jobs "Lembrete Mamão" 09:15 and another at 09:10): the run
finished `ok` and Telegram received the text, but `POST /reminder` never reached the bot.

Root cause, read in OpenClaw 2026.11.6 (`server-cron`, `service` timer runner): the completion webhook is only sent
when the run ends with a non-empty final reply (`summary`). The agent sent the text itself with the `message` tool and
ended the run with no final reply, so no webhook, so no ring. The contrast run (weather forecast, 09:15 the same day)
ended with a final reply, hit `/reminder` and rang. Every run since 27/11 that used `message` has no `summary`.
The `message` tool is allowed because OpenClaw stamps each new job with the full tool list (or `['*']`); the brain
never chooses it, and the `delivery` JSON in `AGENTS.md` does not mention tools. No OpenClaw setting limits tools for
cron jobs globally; the only lever is `toolsAllow` per job, set at creation.

## Goals

1. Every reminder job is created with a fixed shape: Telegram `announce` + `/reminder` webhook + a `toolsAllow`
   without `message`. The model still writes the text and does everything that leads to it; we own the delivery.
2. The existing jobs are fixed once, not by a permanent background fixer.
3. An empty run (finished `ok`, reminder job, no final reply, not an intentional silence) is detected within minutes
   and the owner is told on his phone **with the reminder's name and message**, so nothing is ever silently lost.
4. **Non-regression:** after this release the owner must never receive fewer reminders than today. Today Telegram
   always arrives. Telegram stays on OpenClaw's own `announce` (unchanged), and the new alert covers the one new way
   to lose a Telegram text (a run with no `message` tool that also ends with an empty reply).

## Non-goals and anti-goals

- No move of Telegram delivery to the bot, no change to `/reminder`, `canal_casa`, timers or the satellite.
- No periodic normalizer that rewrites jobs (rejected: patch on a bad shape).
- No global denial of `message` (the brain needs it to talk on Telegram) and no change to other tools
  (`exec` can still run `entregar.sh`; that double-ring risk is documented in `AGENTS.md` and out of scope).
- Anti-goal: a design where a reminder can reach neither Telegram nor the phone. That is worse than production today.

## Approaches considered

1. **A reminder-creator skill we own (chosen).** The brain calls it with data (name, when, text or instruction,
   recurrence); the skill builds the job. Fixes the shape, keeps the model as author of the text. Needs `AGENTS.md`
   to point at it (that file is not in the repo: it lives in the VM workspace and is edited in place at deploy).
2. Periodic normalizer. Rejected by the owner (patch).
3. Only an alert for empty runs. Detects, does not prevent. Kept as part of this design, not alone.

Telegram-by-bot (owner-delivery rewrite) was also considered and dropped: no OpenClaw path carries the text to the bot
without the final reply, so it would not remove the dependency and would add a failure point.

## Design

### 1. Skill `brain/skills/criar-lembrete/` (installed by `brain/skills/install.sh`, rendered like `falar-em-casa`)

- `criar.sh` takes `--name`, `--at <ISO>` or `--cron <expr>`, `--message`, optional `--thinking`/`--tools-extra`,
  and runs `openclaw cron add` inside the container with: `--tz America/Sao_Paulo`, `--announce --channel telegram
  --to <owner chat>` (from `local.env`, `{OWNER_NOTIFY}`), `--webhook`-style completion to
  `http://127.0.0.1:7860/reminder` (same JSON as today's `AGENTS.md`), and a `--tools` list = the default list minus
  `message`. For one-shots it keeps today's behavior (`--delete-after-run` unchanged).
- The job's message gets a fixed prefix stating the fact: the final reply is the reminder text, sent to the owner
  by the scheduler; the run has no send tool. (Fact, not an order, per `designing-for-friday`.) A reminder with a
  static text is therefore answered with that text.
- The script prints the job id and the shape it created; tests assert the produced command (no network).
- `{DONO}`/`{OWNER_NOTIFY}` come from `local.env`; nothing about the owner is hard-coded in the repo.

### 2. `AGENTS.md` fact (VM workspace, edited at deploy, covered by a coherence test)

The reminder paragraph (lines about `delivery`) now says: create reminders with the `criar-lembrete` skill; it fixes the
delivery and tools. The raw `delivery` JSON stays as reference for jobs created by hand. `test_lembrete_destino.py`
gains a check that the paragraph names the skill and that the skill's webhook equals the one in `AGENTS.md`.

### 3. One-time migration of existing jobs

`scripts/migrate_reminder_tools.py` (run once from the VM at deploy, dry-run by default): for every job whose
`delivery.completionDestination.to` ends with `/reminder`, remove `message` from `payload.toolsAllow` using
`openclaw cron edit`; jobs with `['*']` get the explicit default list minus `message`. Prints before/after; idempotent.
Covers the 11 jobs today (weekday/weekend forecast, INMET, reminders, semester and monthly ones). No other tool changes.

### 4. Empty-run alert

- `agents/server/friday_server_agent/reminders.py` gains a second sample (same read-only sqlite, same 60 s loop):
  `reminders_lost` = reminder jobs (same `/reminder` filter as `pending`) whose last finished run is `ok` and has no
  final reply, excluding intentional silence (`NO_REPLY` replies have a `summary`; a holiday-skipped forecast is
  a non-empty `NO_REPLY`, not an empty run). Each item: job id, name, run time, the job's message text.
  Items expire after 24 h or when a later run of that job has a final reply.
- Source of "no final reply": the run receipts/state in `openclaw.sqlite` (`cron_run_receipts`, `cron_jobs.state_json`).
  The builder must confirm which column carries the summary before coding; if none does, fall back to
  `openclaw cron runs <id> --json` (`summary` absent), run read-only from the container.
- Integration: a hidden-state descriptor + a `binary_sensor` "Reminder not delivered" with the items as attributes.
- House side: one automation in `/config/packages/friday_producao.yaml` (not in this repo) pushes to the owner's phone
  with the reminder's name and text; deduplicated per job + run time. This is the "owner is told with the content" net.

### 5. Tests, proof and rollout

- Unit: skill command builder (shape, no `message`, tz, webhook), migration (idempotent, `['*']` expansion, only
  `/reminder` jobs), `pending`/`lost` selection (silence vs empty, expiry), `AGENTS.md` coherence.
- Live proof before the migration of the 11 jobs (needs the owner's OK, see below): create one test job through the
  skill for ~2 minutes ahead; confirm in order: run has `summary`, Telegram received it, `/reminder` was hit, the
  satellite rang (or `calado`/`fora_de_casa` as the bot reports). Then force an empty run (job created with no final
  reply) and confirm the alert reaches the phone. Remove the test jobs.
- Release: branch `fix/reminder-delivery` from `origin/master`, tests first (`scripts/test-all.sh`), PR to master with
  a "Merge gate" (promotion proof: one real reminder rings on the next day's schedule), release `v0.4.10`
  pre-release (alpha), notes in `docs/release-notes/v0.4.10.md` with only this fix. Stable promotion after the soak
  and the owner's OK. OTA no longer stalls on a release that leaves the server agent unchanged (PR #61, v0.4.7); this
  release changes the server agent anyway.

## Constraints

- Telegram delivery path unchanged. No new secret in the repo. Models are not measured except the one live proof.
- The release carries nothing else: the unmerged OpenClaw 2026.11.6 branch is not part of it.

## Left to the builder (my calls, mark in the plan)

- Exact CLI flags for the webhook and the tool list in `openclaw cron add/edit` (read `--help`; the CLI is the
  contract, not the JSON shape).
- Where the summary lives for the alert (see 4).
- Names of the entity and of the skill's arguments (English identifiers, per the owner's convention).

## Cost note (paid model)

The live proof runs ~2 test jobs (a create turn is done by us through the CLI, not by the brain, so only the job runs
themselves count): about 22k input tokens per run (measured on 03/12), 2 to 3 runs plus no brain cleanup turn,
because the CLI removes the jobs. Estimate: well under R$ 1. Needs the owner's OK before it runs.
