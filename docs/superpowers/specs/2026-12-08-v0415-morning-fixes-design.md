# v0.4.15: the fixes from the 08/12 morning that do not wait for the replay

Date: 2026-12-08. Size: project (voice gateway, satellite program, one house package). Status: draft, awaiting the owner.

## Intent

On 08/12, with the TV off, a plain "bom dia" on the living-room satellite failed again and again: words lost before the
voice service was ready, the other satellite taking the conversation, the routine not running by its phrase, the agenda
cut short and read with the wrong tense. The owner wants all mapped problems fixed in the next release.
Incident report: `/share/friday/analises/2026-12-08-mk2-bom-dia.md` (outside the repo).

## Goals

1. Everything said from the wake word on is heard, including what is said while the voice service is still connecting.
2. The satellite that heard the person much better answers, even if its notice arrives late.
3. "Bom dia" runs the routine the person taught, with its curiosity, the whole agenda and the volumes at the right moments.
4. She knows the date and time, and speaks of events as finished, ongoing or upcoming.

## Non-goals

- No change to the wake word models, the voice gate threshold, or what the gate accepts.
- No server-side check of the end of speech in this release.

## Waits for the replay (not dropped)

| Item | What is already decided |
|---|---|
| Silence-conditioned gain on the satellite's speech detector | Approved; ships with logging of floor, gain and turn length |
| Whisper mode opens only in silence | Approved. Held because no "silence" number has been measured: the candidate (30 s floor below -55 dBFS) held in only 29% of TV-off windows and could refuse most real whispers. The satellite already measures a floor over about 2 s at each wake; the replay says which measure and number to use |
| The voice gate accepting the TV (08:51 and 08:55 scored 0.42-0.45, threshold about 0.404) | Mapped, no fix chosen; whisper conversations do not go through the gate at all. The replay measures gate acceptance |
| Server-side check of the satellite's "you stopped talking" (log only) | Considering; the bar for letting it act is decided after the replay |
| Recording the conversation channel | Decided after the replay |

## Design

### 1. Audio said before the voice service is ready (gateway)

**Cause.** `SeguraAudioAteGemini` holds audio until ready, but in Pi-driven turns (since v0.4.7) the released audio
reaches Pipecat outside a turn, where only a rolling pre-roll survives: 1.5 s, or 0.5 s if the satellite's end of
speech arrived before ready. Reproduced: 2 s held became 1.5 s.

**Approaches**

| Way | Trade-off |
|---|---|
| A. Widen the pre-roll to the held duration | Smallest change; the held audio bypasses the voice gate and a pending stop still has to be ordered by hand |
| **B. At ready: open the turn, release the held audio inside it, then apply the pending stop** (pick) | Same order as spoken; the gate judges it like any turn |
| C. Server-side speech detection until the first answer | Undoes the Pi-driven turns that protect against the TV |

**Rules**

- Pipeline order stays `SeguraAudioAteGemini -> PiSpeechTurns -> PortaoDeVoz -> llm`. With no turn open the gate passes
  audio straight through, so the start frame must reach the gate before the first held frame.
- If the satellite has reported speech by the time the service is ready: start, then held audio in order, then the stop
  if one is pending.
- If it has not: the held audio stays recoverable. The pre-roll is as long as what was held until the first turn opens.
- The pre-roll drops to 0.5 s only after the first turn has actually been flushed, never on receipt of the first stop.
- Conversations with the server's detection (no Pi turns) behave as today.

**Test.** The real processors in the real order with a fake model service that reproduces Pipecat's pre-roll: 2 s held,
(a) start before ready, (b) start and stop before ready, (c) start after ready. All bytes arrive, in order, in one window.

### 2. A late but much louder notice takes over (gateway and satellite)

Today a notice after the round closed always loses. On 08/12 the living-room one arrived 590 ms late, 6.9 dB louder.

- A late notice (still within the existing 1.5 s) wins if its level is **at least 6 dB** above the winner's
  (builder constant next to `TIE_DB`; offsets applied). It works in both directions.
- History in the arbitration log: in 8 rounds the rule would have changed the winner (5 to the living room, 3 to the
  office), including the 08/12 one. Whether the new choice was the right one in each is **not verified**.
  Typical gap between the two satellites: 8.9 dB (median of 78 rounds).
- Limit: the offsets file is empty, so levels of two devices are compared raw.
- The new winner gets `go`, plus how late it was; its pre-recording grows by that much (it holds about 2.8 s).
- One takeover per round: the new winner joins the round's candidates, so its second notice (08/12 sent two, at 590 and
  773 ms) changes nothing.
- The gateway ends the first winner's session, by claim id, including one that connects later: nothing it heard reaches
  the model any more and no reply is spoken, whatever the satellite's version. A tool already run is not undone (log it).
- It accepts the connection and then sends `encerrar`; refusing or dropping it would play the error sound.
- A new satellite program takes a new reason in `encerrar` and closes at once and silently, even with speech going on.
  An older one treats it as a normal ending: end sound, and it may keep its window open while someone is speaking.
- Both outcomes are written to the arbitration log (`takeover`, `late_claim`).
- Each notice also carries the satellite's detection lag (capture of the triggering frame to detection), log only.
- Accepted risk: the first satellite may play its start sound before giving way.

**Open (owner): does the first winner close silently (proposed, needs the new satellite program) or with the end sound?**

### 3. Date and time in the voice (gateway; reverses the 23/10 choice)

- The system instruction states, as a fact, when this conversation started: weekday, date, time, Brasília.
- The `pedido` description of `perguntar_ao_cerebro` stops saying the voice does not know today's date. It keeps the
  fact that dates reach the brain in the owner's own words ("amanhã"), which is what fixed the 22/10 lost reminder.
- Update `test_lembrete_data.py`; check the AGENTS.md "Dates in reminder requests" fact for the same sentence.
- Search every model-facing text for other claims that the voice has no clock.

### 4. Taught routines (gateway)

**4.1 The phrase that triggers it is visible.** The phrase exists only in `original_request`, which the catalog does not
show ("bom dia" alone: 0 of 4). Each catalog line adds the teaching request, quoted and labelled as what the person
said when teaching, up to 300 characters; the catalog ceiling grows from 1000 to 2500. Alternative not taken: a new
trigger field written by the brain (cleaner, but needs a brain change and a backfill).
This is a hypothesis about the model. Paid check before the release, **only with the owner's OK**: 10 "bom dia"
openings with the candidate, stopping at the first failure, about R$ 3.

**4.2 The result carries the description**, so the curiosity it asks for is not lost.

**4.3 Volume steps run.** `run_skill` executes `volume_do_satelite` steps itself (today they return `not_run`).
It runs every step before she speaks, so a closing volume would land before the greeting. Rule: volume steps that come
after the last other step are applied when her reply ends (a routine with only volume steps applies them at once);
the result states that as a fact.
**Open (owner): is that the meaning of "starts at 70%, ends at 60%"?**

**4.4 A volume asked now wins.** `run_skill` takes an optional `volume_percentual`; when given, or when the person
already changed the volume in this conversation, the routine's own volume steps are skipped that time. The saved
routine does not change.

### 5. Agenda (gateway and house package)

- The 300-character cut on `run_skill` step details becomes 6000; if something is still cut, the text says so.
- Each event gets a state: finished, ongoing or upcoming (all-day events use their dates).

| Where the state is computed | Trade-off |
|---|---|
| **In `script.calendar_events`** (pick) | Voice, routine and brain get it alike; lives in `/config/packages`, outside the release |
| In the gateway | Ships with the release; the brain does not get it |

Tests: `/config/tools/friday_calendar`; apply with `script.reload`, with the owner's OK.

## Proposed, not yet approved

- **Log tool-only turns.** A successful turn with no speech is missing from the conversation log. Recommended: yes, small.
- **Friction detector** (same request repeated within a short time, log only). Recommended: leave for after the replay,
  which will show how often it happens.

## Constraints

- Repo, tests, then deploy; nothing edited in place. Release rules in `docs/releasing.md`; merge and tag only after the
  owner's OK; satellite changes are proven on alpha before promotion.
- The satellite half of item 2 reaches the Pis only through the release; the gateway must work with older satellites.
- Check the known OTA trap (`server_older`) when preparing the release.

## Left to the builder

Names of messages and log fields; the new `encerrar` reason; the cancel takes effect within 1 s of the verdict; how the gateway learns that her reply ended; test structure beyond what is listed.

## Live checks with the owner (alpha)

| Say | Expected |
|---|---|
| "Friday, bom dia" in one breath, living room | Nothing lost; routine runs; greeting at 70%, then 60% |
| Same, "no volume 3" | Whole routine at that volume |
| "O que tenho na agenda?" after a past event | That event is spoken of as finished |
| Wake word near one satellite, door open to the other | The near one answers, even if late |
