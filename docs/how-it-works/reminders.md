# Reminders

This page tells how a reminder is made, listed, changed and cancelled, and where it rings.
It also tells what happens at its time, and what Home Assistant shows.

Status: v0.6.1 (branch `feat/openclaw-2026.11.35`). Last change: 30/12/2026.
Code: `voice_gateway/reminders.py`, `voice_gateway/reminders_client.py`, `voice_gateway/bot.py`,
`voice_gateway/canal_casa.py`, `voice_gateway/reminder_outbox.py`, `brain/skills/criar-lembrete/criar.py`,
`brain/skills/criar-lembrete/business_day.py`, `server/reminders/detach_reminders.py`, `agents/server/friday_server_agent/reminders.py`,
`custom_components/friday/reminders.py`.
Specs: `docs/superpowers/specs/2026-12-22-voice-reminders-design.md`,
`docs/superpowers/specs/2026-12-03-reminder-delivery-hotfix-design.md`.

## Names

| Name | Meaning |
|---|---|
| Reminder | A text that F.R.I.D.A.Y. sends at a time of day, one time or on a schedule. A countdown is a timer, not a reminder. |
| Job | The entry of a reminder in the scheduler. |
| Scheduler | The part of OpenClaw, the program of the brain, that keeps each job and starts it at its time. |
| Fixed text | A job of the kind `command`. It sends the text that the person asked for, and no model runs at its time. |
| Work job | A job that the brain runs at its time, to search or to compute something. The brain writes the text. |
| Business day | A day that is not a Saturday, a Sunday or a Brazilian national holiday. Carnival and Corpus Christi are not business days. |
| Origin | The place where a person asked for the reminder: one satellite, or `telegram` for all other places. |
| Room | The room of a satellite in the registry. [room-commands.md](room-commands.md) tells how a room is found. |
| Linked reminder | A job that keeps a link to the conversation where a person asked for it (`sourceConversation`). It can stop: see §6. |
| Registry | The list of the satellites that the voice gateway knows. |

## 1. How a reminder is made

**Done.** There are two ways. Both put the job in the same scheduler.

| Request | Who makes the job |
|---|---|
| A reminder with a fixed text, by voice | The voice (`create_reminder`), with no turn of the brain |
| A reminder that needs work at its time, such as a price search | The brain. It costs one brain turn to make it |
| A request on Telegram | The brain |

By voice:

- The voice gateway computes the date, and calls the scheduler in its own container.
- She says the day and the time that the scheduler accepted.
- With no time in the request, she asks for it (owner, 22/12).
- If the scheduler does not answer, the result is "not known". She does not say that the job exists or that it does not.
- The voice tools exist on a satellite and on the web page. Without `FRIDAY_TELEGRAM_JOSE`, the voice has none of them.

By the brain:

1. The voice gateway puts the satellite id before each voice request that it sends to the brain.
2. The brain runs `criar.sh create` with the text, the time and `--from <origin>`.

| Request | Option | Job |
|---|---|---|
| A text at a time | None | Fixed text |
| A day of the month, moved when it is not a business day | `--business-day` | Fixed text, with a program that looks at the day |
| A text that needs a search at its time | `--work` | Work job |

- A fixed text is the default (owner, 30/12). Reason: OpenClaw does not run a failed job again. A yearly reminder waits a year.
- A business day reminder moves to the business day before, or to the one after (`--move next`).
- Its program runs on some days around that day, and it is silent on the wrong ones. If those days go into another month, it runs each day.
- If the server was off on the right day, the program rings on its next run.

- `--from` is mandatory. Without a valid value the script makes no job, and the error tells what the value is.
  Reason: a job with no origin can ring in the wrong room, and nobody sees an error.

Each job has two deliveries: Telegram, and the webhook `/reminder` of the voice gateway.

- For a satellite, the webhook is `/reminder?satellite=<id>`. Without a satellite, it is `/reminder`.
- The origin is in the query, not in the path. A voice gateway from before this change ignores the query and still rings.
  With a new path it answers 404, and the reminder does not ring.

## 2. What each voice tool does

**Done.** The tools also act on the reminders that the brain made.

| Tool | What it does |
|---|---|
| `create_reminder` | Makes one job. The text has 1 to 300 characters, in one line. |
| `list_reminders` | Lists the active reminders, nearest first, 5 at a time, with the total and the number that remain. |
| `change_reminder` | Changes the text, the day, the time, the repetition or the room. |
| `cancel_reminder` | Removes one job. |

- A change keeps what the person did not say.
- A reminder is found by its id, or by words of its text. A reminder whose words are equal wins.
- If more than one reminder matches, nothing changes. The result gives up to 5 candidates and the total.
- A new text on a work job keeps its kind and its tools.
- For a business day reminder, a new time keeps the rule. A new day replaces the rule with that day.
- "Not known" applies when the scheduler does not answer a write: a new job, a change or a cancel.
- If the list cannot be read, nothing changed. The result says that the reminders could not be read.
- If the scheduler refuses a write, the result says that nothing changed.
- One call to the scheduler has a limit of 10 s. A whole list has a limit of 15 s.
- Measured on the real scheduler (22/12): make, change and delete took about 1.7 s each. A list took about 2 s.

## 3. How a spoken time becomes a schedule

**Done.** All times are Brasília time.

| What the person says | What the scheduler gets |
|---|---|
| "In 20 minutes" | One time, 20 minutes from now. The limit is 366 days. |
| A day and a time | One time, at that moment. A moment in the past makes nothing. |
| Only a time, such as "at 9" | One time: today if 9:00 did not pass, else tomorrow |
| "Every Monday and Wednesday at 10" | Each of those days at 10:00 |
| All seven days and a time | Each day |
| "Every day 5 of the month at 8" | Each month on day 5 |
| A day and no time | Nothing. The result says that the time is missing. |
| Two ways to say the day | Nothing |

- A monthly reminder on day 29, 30 or 31 rings only in the months that have that day.
- A change of only the time keeps the day or the days. A change of only the day keeps the time.
- For a one-time reminder, a new time that already passed on its day is refused. It does not move to the next day.
- Some repeating jobs have their own pattern, such as "each 5 minutes", or a different time zone.
  For such a job, a new time needs the days too, and a new day needs the time too.

## 4. Which satellite rings

**Done** (owner, 22/12). A reminder rings on the satellite where the person asked for it, or in another room that the person names.

| Case | What rings |
|---|---|
| The request names a room | The satellite of that room |
| No room is named, and the request came from a satellite | That satellite |
| The request came from Telegram or the web page | The first satellite of the registry, in id order |
| The satellite of the job is no longer in the registry | The first satellite of the registry, in id order |

- A room can be named only in a voice request. The voice can also move an existing reminder to another room.
- [room-commands.md](room-commands.md#1-how-a-room-is-found) tells how a room is found. If it finds none, no job is made or changed.
- If the satellite does not answer, or if its do-not-disturb is on, no other satellite rings.

Limits:

- The skill of the brain has no parameter for another room.
- A job made with the cron tool, without the skill, has an origin only if its webhook names the satellite.

## 5. At the time of the reminder

**Done.** The scheduler runs the job.

| Job | Where the text comes from |
|---|---|
| Fixed text | The text that the person asked for, as it is (owner, 22/12). The brain does not run. |
| Work job | The last reply of the brain |

1. OpenClaw sends the text to Telegram. This does not depend on the satellite.
2. OpenClaw calls the webhook. The voice gateway answers 202 at once and rings in the background.
3. The voice gateway asks Home Assistant if the owner is home. If the owner is away, no satellite rings.
4. The satellite plays the reminder sound, F.R.I.D.A.Y. says the text two times, and the conversation closes (owner, 18/12).

- She says each reminder two times (owner, 22/12). Telegram shows the text one time.
- The voice gateway gives her this rule in each conversation that delivers a reminder.
  Reason: the nightly list of taught rules kept it on some nights only.
- One satellite, 20/12 to 21/12: with the rule, 7 of 7 reminders were said two times.

- If Home Assistant does not answer, or if the presence is unknown, the satellite rings.

What happens when something fails (owner, 30/12):

| Failure | What the person gets |
|---|---|
| A work job fails, or ends without a text | The text of the request, at home and on Telegram, with a line that tells what was not done |
| The program of a business day reminder fails | The text of the request, with a line that tells that the day was not checked |
| OpenClaw pauses a reminder | The text of the request, at home and on Telegram |
| Telegram does not take the text | The voice gateway keeps it in a file, and tries again each 2 minutes for 7 days |
| The server is off at the time | The reminder rings when the server starts |

- A one-time job that fails can run again in the next hour. The voice gateway tells about it one time only.

Tested on a copy of the brain (30/12), with false models and a false Telegram:

- With the two models down, all the reminders gave their text.
- With Telegram down, OpenClaw did not send the text again. The file of the voice gateway is for this case.

Limits:

- With the internet of the house down, F.R.I.D.A.Y. cannot speak. The text goes to Telegram when the internet is back.
- If the first model fails in a work job, OpenClaw does not use the second model. The text of the request goes out.

## 6. What Home Assistant shows

**Done.** The server agent reads the jobs. A job is a reminder when its webhook goes to `/reminder`, with or without a satellite.

- Each satellite has the sensor `Next reminder` and the event `Reminder`. They show the reminders of the whole house.
- The server has the binary sensor `Reminder not delivered`. Its attribute `items` gives each reminder and the `reason`:

| `reason` | When | How long |
|---|---|---|
| `no_text` | A run ended without a text | 24 h after the run |
| `failed` | A run ended with an error, or the scheduler paused the reminder, and no retry comes in the next hour | 24 h after the run |
| `will_stop` | The nightly repair did not remove the link of a reminder in 26 h | Until the reminder has no link, or until OpenClaw pauses it. Then it is `failed`. |

Why a linked reminder stops:

1. OpenClaw archives a conversation after 30 days with no use. A run of the reminder does not count as a use.
2. At the next time of the reminder, OpenClaw pauses it. The reminder does not ring.
3. If a person starts it again, OpenClaw pauses it again. The link cannot be removed.

- Only the scheduler tool of the brain makes a link. The voice and the skill `criar-lembrete` make reminders with no link.
- Each night at 03:20, `friday-reminder-links.timer` repairs the linked reminders. It makes an equal reminder with no link.
  It removes the old one only after the new one has the same next time.
- The repair includes a job that goes only to Telegram. It does not include a one-time job that rings in less than 30 days.
- Tested on a copy of the brain (30/12): with all voice conversations archived, all the reminders rang after the repair.

- The agent keeps the text of each job, for that alert.
- `Next reminder` shows the right day of a business day reminder, not the first day of its window.

## 7. Logs

| Log line of the voice gateway | What it holds |
|---|---|
| `[<session>] <tool> ok=<value> id=<id>` | One call of a voice tool. It never holds the text. |
| `reminders: <tool> failed (<type>)` or `reminders: list failed (<type>)` | An error that is not an answer of the scheduler |
| `lembrete do agendador (job <id>)` | The result at the time, and the satellite that rang (`satelite`) |
| `lembrete do agendador ignorado` | A silent run, or a new try of a failure that was told |
| `scheduled reminder failed` | A run that failed. The text of the request goes out. |
| `reminder outbox` | A text that waits for Telegram, or that went out late |

The delivery record also holds the satellite of the request in `pedido_no`. If it is not equal to `satelite`, the first satellite rang.

## 8. Open items

1. **Not tested in the house.** No voice job has rung. No person has used the voice tools on a satellite.
   The origin rule of §4 has no real reminder either.
2. **The alert `Reminder not delivered` for a voice job.** Only unit tests cover it, not a real run.
3. **Jobs from before the origin rule.** They have no origin, so they ring on the first satellite.
   To move one, ask the voice to change its room.
4. **The brain can still make a linked reminder** if it uses its scheduler tool and not the skill. The last one is of 03/12.
   The nightly repair removes the link.
5. **The event `Reminder` fires on every satellite.** It does not tell which satellite rang.
