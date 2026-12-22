# Reminders by voice, without the brain: design

Status: approved by the owner on 22/12/2026. Not built.
Plan: `docs/superpowers/plans/2026-12-22-voice-reminders.md`.
Needs: PR #103 (a reminder rings where it was asked) and the room names of `2026-12-22-room-commands-design.md`.

## What the owner wants

The voice makes the reminder at once. Today each request goes through the brain: 32 requests in December, with a median of
22 s. To change only the title of one reminder on 08/12 took several tries.

- Make, list, change and cancel by voice. Repeat: each day, days of the week, day of the month.
- It rings on Telegram and in the room of the request, or in another room that the person names.
- No time in the request: she asks for it.
- At its time, she says the text that the person asked for. The brain does not run.
- A reminder that needs work at its time ("me lembre e pesquise o preço") still goes to the brain.

## What was tested (22/12, on the real scheduler, with silent jobs dated 2027, deleted after)

- OpenClaw has a job kind `command`. It runs with no model, and its output is the text of the delivery.
- Make, change and delete take about 1.7 s each, a list about 2 s, through `openclaw gateway call`.
- A partial change of the delivery keeps the Telegram destination. A one-time job can become a repeating one, and back.
- Not tested: a `command` job that rings in the house.

## Approaches

1. **The same scheduler, with a `command` job (chosen).** One place for all reminders. The brain lists and cancels the ones
   that the voice made, and the reverse. The delivery, the lost-reminder alert and the Home Assistant sensor stay.
2. An own scheduler in the voice gateway. Faster by about 1.5 s, but a second store, a second backup and a second alert.
3. Home Assistant calendar or automations. No Telegram delivery of its own, and the brain does not see them.

## Rules

- The gateway computes the date. The result tells the day and the time that the scheduler accepted, in words.
- A time with no date is the next time the clock shows it. A time in the past makes nothing.
- One reminder is found by its id or by a part of its text. More than one changes nothing and returns up to 5 candidates.
- A list gives 5 at a time, the nearest first, with the total.
- A new text on a reminder that the brain made keeps its kind and its tools.
- The result always comes from the answer of the scheduler. No answer means "not known", and she says so.
- The instruction that sends "lembrar de algo" to the brain now speaks only of information to keep, not of reminders.

## Parts

- New `voice_gateway/reminders.py` (times, jobs, search, texts) and `voice_gateway/reminders_client.py` (the scheduler).
- `voice_gateway/bot.py`, `voice_gateway/satelite_modo.py`: four tools, two texts that sent reminders to the brain.
- `agents/server/friday_server_agent/reminders.py`: reads the text of a `command` job, for the lost-reminder alert.
- `docs/how-it-works/reminders.md`.

## Live test with the owner

One-time, in some minutes, repeating, in another room, with no time, list, change the text, change the time, cancel, two
similar texts, a reminder that needs research, and one with the owner away (Telegram only).
