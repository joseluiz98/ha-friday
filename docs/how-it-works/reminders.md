# Reminders

This page tells how a reminder is made, on which satellite it rings, what happens at its time, and what Home Assistant shows.

Status: v0.5.1 (branch `fix/reminder-rings-where-asked`). Last change: 22/12/2026.
Code: `brain/skills/criar-lembrete/criar.py`, `voice_gateway/canal_casa.py`, `voice_gateway/bot.py`,
`agents/server/friday_server_agent/reminders.py`, `custom_components/friday/reminders.py`.
Spec: `docs/superpowers/specs/2026-12-03-reminder-delivery-hotfix-design.md`.

## Names

| Name | Meaning |
|---|---|
| Reminder | A text that F.R.I.D.A.Y. sends at a time of day, one time or on a schedule. A countdown is a timer, not a reminder. |
| Job | The entry of a reminder in the scheduler of the brain (OpenClaw). |
| Origin | The place where a person asked for the reminder: one satellite, or `telegram` for all other places. |
| Registry | The list of the satellites that the voice gateway knows. |

## 1. How a reminder is made

**Done.** The brain makes the job with the skill `criar-lembrete`.

1. The voice gateway puts the satellite id before each voice request that it sends to the brain.
2. The brain runs `criar.sh create` with the text, the time and `--from <origin>`.
3. The script writes the job with two deliveries: Telegram, and the webhook `/reminder` of the voice gateway.
4. For a satellite, the webhook is `/reminder?satellite=<id>`. For `telegram`, it is `/reminder`.

- `--from` is mandatory. Without a valid value the script makes no job, and the error tells what the value is.
  Reason: a job with no origin can ring in the wrong room, and nobody sees an error.
- The origin is in the query, not in the path. A voice gateway from before this change ignores the query and still rings.
  With a new path it answers 404, and the reminder does not ring. An update installs the skill before the voice gateway.

## 2. Which satellite rings

**Done** (owner, 22/12). A reminder rings on the satellite where the person asked for it.

| Case | What rings |
|---|---|
| The origin is a satellite in the registry | That satellite |
| The origin is `telegram`, or the job is from before this change | The first satellite of the registry, in id order |
| The satellite of the origin is no longer in the registry | The first satellite of the registry, in id order |

- If the satellite does not answer, or if its do-not-disturb is on, no other satellite rings.

Limits:

- A person cannot ask for the reminder in another room.
- A job made with the cron tool, without the skill, has an origin only if its webhook names the satellite.

## 3. At the time of the reminder

**Done.** The job runs in the brain, and its last reply is the text of the reminder.

1. OpenClaw sends the text to Telegram. This does not depend on the satellite.
2. OpenClaw calls the webhook. The voice gateway answers 202 at once and rings in the background.
3. The voice gateway asks Home Assistant if the owner is home. If the owner is away, no satellite rings.
4. The satellite plays the reminder sound, F.R.I.D.A.Y. says the text, and the conversation closes (owner, 18/12).

- If Home Assistant does not answer, or if the presence is unknown, the satellite rings.
- A job that ends with an error or without a text does not ring.

## 4. What Home Assistant shows

**Done.** The server agent reads the jobs. A job is a reminder when its webhook goes to `/reminder`, with or without a satellite.

- Each satellite has the sensor `Next reminder` and the event `Reminder`. They show the reminders of the whole house.
- The server has the binary sensor `Reminder not delivered`. It is on when a run of the last 24 h ended without a text.

## 5. Logs

| Log line of the voice gateway | What it holds |
|---|---|
| `lembrete do agendador (job <id>)` | The result, and the satellite that rang (`satelite`) |
| `lembrete do agendador ignorado` | A run with an error or without a text |

The delivery record also holds the satellite of the request in `pedido_no`. If it is not equal to `satelite`, the first satellite rang.

## 6. Open items

1. **Jobs from before this change.** They have no origin, so they ring on the first satellite. To move one, cancel it.
   Then ask for it again on the correct satellite.
2. **The event `Reminder` fires on every satellite.** It does not tell which satellite rang.
3. **Not tested in the house.** The tests cover the script, the route and the delivery. No real reminder has used this change.
