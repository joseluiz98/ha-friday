# Direction of arrival (DoA)

This page tells every part of the satellite that uses the direction of sound (owner, 17/12). The parts are wake
direction, beam lock, release, listen direction, two-beam listening, TV direction and re-aim. The room report also has direction data.

Status: after v0.5.1. The new code of §1, §2, §3, §5 and §8 is in branch `docs/doa-word-window`. It is not in a release.
Last change: 22/12/2026.
Only the MK2 (XMOS XVF3800) has DoA. The MK1 (Jabra) has no direction data.
Code: `satellite/program/doa.py`, `satellite/program/friday_satelite.py`, `satellite/program/xvf_link.py`,
`satellite/program/feixe_escuta.py`.
Specs: `docs/superpowers/specs/2026-11-17-xvf3800-support-design.md`, `2026-11-26-two-beam-listening-design.md`,
`2026-12-04-tv-proof-listening-design.md`, `2026-12-22-doa-word-window-design.md`.
Research and measurements: [docs/research/2026-12-17-doa-beam-lock-review/](../research/2026-12-17-doa-beam-lock-review/README.md)
and [docs/research/2026-12-22-doa-word-window/](../research/2026-12-22-doa-word-window/README.md).

## Names

| Name | Meaning |
|---|---|
| DoA | Direction of arrival. The direction (0–360°) from which the board hears speech. |
| Free beam | The beam of the board that follows the loudest speech. Its direction is `AEC_AZIMUTH_VALUES[2]`. |
| Reading | One poll of the free beam that has speech energy (`AEC_SPENERGY_VALUES[2] > 0`). |
| Word window | The readings from 0.70 s before the wake word decision to the decision. §1. |
| Wake direction | The energy-weighted circular mean of the readings of the word window. §1. |
| Beam lock | The board keeps a fixed beam on one direction. The conversation audio comes from that beam. |
| Release | The end of a beam lock. The board goes back to its factory auto-select. §2 and §5. |
| Caller | The enrolled person that the first turn of the conversation identified. See [voice document §3.2](voice-turns-and-identity.md#32-identity-of-the-caller). |
| Confirmed turn | A turn of the caller that the server confirms with `caller_voice`. The satellite releases the beam only for a confirmed turn. §5. |
| Two-beam mode | Beam A on the caller and beam B on the TV direction. On the MK2 since 28/11. |
| Listen direction (θL) | The direction that the satellite learns from the wake directions of the last 7 days. At idle the fixed beams point there. |
| TV direction | `tv_azimuth_deg`. The direction of the TV. The owner types it, or the satellite learns it ("Learn TV direction"). |
| TV sector | ±30° around the TV direction. |
| Re-aim | Beam A moves to the direction of a wake word that cuts her answer. She does not re-aim after her answer now (§5). |
| `turn_direction` | The journal line of one confirmed turn: its result and numbers. §8. |

## 1. Wake direction

**Done in the code.** The satellite measures the direction of the person who said the wake word.

1. The reader polls the free beam every 80 ms. Each poll makes two USB reads. The satellite keeps the last 8.0 s of polls.
2. A poll is a reading only if the free beam has speech energy above 0.
3. When the wake word decision comes, the word window is the readings from 0.70 s before the decision to the decision.
   The decision time is the capture time of the frame that fired, not the connection time.
4. The wake direction is the circular mean of the readings in the word window. Each reading counts with its energy.
5. It locks only if there are 2 readings or more, and the mean resultant length is 0.8 or more.
6. If not, it does not lock. Reason: "Better no lock than a lock on the TV" (owner, 17/11).

Why the word window is 0.70 s: in logs with about 6 polls a second, the word was about two polls wide. Speech energy is
in 57% of the polls from 0.6 s to 0.9 s before the decision. It is in 10–29% of the polls outside that time.
(Logs of 99 wake words, MK2, 18/12 to 22/12.)
The old rule took the readings of the last 1.5 s. It locked only with 3 readings or more, and 70% of them within 30° of
their mean. That rule locked 28% of 99 wake words (MK2, 18/12 to 22/12). Before that, it locked 36% of 343 (MK2, 04/12 to 17/12).

Measured on the MK2, 22/12, read only, 30 s, with the program running: 12.4 polls a second, 0 failures, longest gap 0.10 s.

Limits:

- A loud TV during the word can give readings that agree on the TV. Then the lock goes to the TV.
- The free beam is sensitive by design. It also catches noise.
- Two readings are enough for a lock, also when one of them is very weak.
- Replay of the same 99 wake words, with the logs at about 6 polls a second. With a minimum of 1 reading, the new rule decides 90 of them.
  The code needs a minimum of 2. With the minimum of 2, the same logs give 48 of 99.
- The rate at 12.5 polls a second is not measured. A model with a uniform burst estimates about 79%. The spec's estimate was 80–90%.
  The alpha test in §9 item 2 measures it.

## 2. Beam lock and release

**Done.** The rule depends on the mode.

| Mode | Lock starts | Release |
|---|---|---|
| One beam (v0) | At the wake word, if §1 passes. | When her first answer ends, at conversation close, on error, or at 90 s. |
| Two-beam (MK2 since 28/11) | At the wake word, if §1 passes. | At conversation close, on error, or 90 s after the last caller turn started. A caller who moves releases it earlier (§5, in the code). |

- In two-beam mode a lock lasts the whole conversation, unless the caller moves. MK2 measured: median 10.4 s, 90th percentile 25.4 s, maximum 136 s.
- In two-beam mode the "Beam lock" switch has no effect ([settings](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys)).
- A wrong lock in two-beam mode stays until a confirmed turn from another place releases it (§5).
  It also ends at the 90 s ceiling, or when the conversation ends.
- If a write of the release fails, the satellite remembers it and writes the board again. A new lock clears this memory.
  With the listen beam on, the idle routing writes it. If not, the satellite writes it at the next close.
  With the listen beam off, channel 1 can stay on the fixed beam until then.
- With the TV on, TV speech entered follow-up turns in 40% of unlocked conversations with too few readings (19 of 47). It entered in 16% of locked conversations (4 of 25).
- Source: VoiceAnchor actions, MK2, 06/12 to 22/12, p = 0.04. This is not a controlled test: locked conversations can be easier.

## 3. Listen direction (θL)

**Done.** At idle the two fixed beams point at θL.

- θL comes from the wake directions of the last 7 days. The learning rule does not change. In the branch, it uses the wake direction of §1. More samples are expected, not measured.
- At idle the focused beams show θL, not the caller. Only the free beam is evidence of the caller at the wake word.
- When θL moves, the satellite sends the event `listen_beam_moved`. This is the notice "listen direction moved".
- MK2 measured (07/12 to 17/12): locked callers were a median of 39° from θL. 56% were more than 30° from θL. θL moved from 185° to 155° in one week.
- θL is not a lock target. A lock on θL when there are too few readings was tested and taken out of v0.5.0 (owner, 17/12). See §9, item 1.

## 4. TV direction and TV sector

**Done in the code. Not active on the MK2.**

- With a TV direction, beam B points at the TV. If the readings give no wake direction, the satellite tries one more time without the readings in the TV sector.
- A wake direction inside the TV sector still locks there. There is no retry for it.
- A re-aim into the TV sector is refused.
- On the MK2, `tv_azimuth_deg` was empty from 18/11 to 17/12. "Learn TV direction" ran one time (29/11) and stopped: it needs 40 frames and it got 16.
- Then no part of the TV protection works on the MK2.
- A TV sector can also cover a place where callers stand. Then the sector excludes those callers too.
- PR #66 (`feat/tv-learn-traceability`, draft) changes how the satellite learns the TV direction. It is not merged.

## 5. Release when the caller moves

**Done in the code.** The satellite releases the beam when the caller speaks from another place. This is in branch
`docs/doa-word-window` and not in a release. She does not re-aim after her answer now.

The satellite releases. It does not re-aim. Reason: a wrong release gives the state of most conversations today. A
wrong re-aim locks on the TV.

It works only in two-beam mode, with a locked beam (`friday_satelite.py`, `_conferir_fala`). Nothing happens without a lock.

How a release happens:

1. The server sends `caller_voice` when the caller speaks again in a follow-up turn
   ([conditions](voice-turns-and-identity.md#32-identity-of-the-caller); [format](../protocol.md#turn-protocol-satellite-and-voice-gateway-rtvi-messages)).
2. The satellite judges the turn that has the id in the message. No other turn. It judges a turn once. The one exception is step 5. A caller who moves after this judgment is released only at a later turn.
3. The satellite reads the free-beam readings of that turn. If the turn is open, it takes the last 3.0 s before now.
   If the turn ended, it takes the last 3.0 s of speech, without the pause.
4. It releases only if all are true:
   - 5 readings or more;
   - 1.0 s or more between the first and the last reading;
   - resultant length 0.8 or more;
   - the mean is more than 45° from the beam;
   - 80% or more of the readings are more than 45° from the beam.
5. If the turn is still open and has too few readings, the satellite judges it again when the turn ends.
6. Only the result `moved` releases. The other results (`near`, `mixed`, `scattered`, `few_readings`) keep the lock.

Rules:

- Release only with the confirmed voice of the caller (owner, 22/12). No release for another known voice, for a match with the conversation anchor only, for a learned voice, or when the first turn identified nobody.
- Time to release: the voice check needs about 3 s of speech, or the end of a shorter turn. A turn under 1.5 s never releases.
- "Friday" said over her answer moves beam A only if its direction is 30° or more from beam A. The TV sector never counts for it.
  If this conversation had a lock, and a release took it, "Friday" locks again on the new place. That lock writes no `two_beam_reaim` line.
- A new lock after a release starts the lock data of the summary again. The `turn_direction` line keeps the record of the release.
- An old server sends no `caller_voice`. The lock stays. An old satellite ignores the message.

Limits:

- The turn said during the move still uses the old beam.
- A TV that is louder than the caller during all the turn can release the beam without need. The conversation goes on with no lock, as most do today.
- If a window already let the turn through, the server does not use a score that comes after the satellite stops the turn. It does not score the part after the last full window.
  If no window has let the turn through yet, the server waits for the score. After 1 s, a window fails open ([voice turns §3](voice-turns-and-identity.md#3-voiceanchor-vm)).
- An open turn with a pause in progress also counts the sound of the pause.
- The summary keeps the data of the last lock only.
- A move is rare: 1 of 10 measurable conversations of 15 s or more moved more than 45° (MK2, 26/11 to 01/12).
- The voice replay of the release is in [voice turns §3.2](voice-turns-and-identity.md#32-identity-of-the-caller).
  The direction rule of this section is a separate step; a release needs both.

Tests (simulated): `satellite/program/test_doa_bench.py` runs the real program against a simulated board and room. It has 32 scenarios:
quiet room, TV, move, late verdict, USB failure and each wake word. All 32 pass. The bench does not measure the MK2.

## 6. Two-beam listening (MK2)

**Done.** Setting `two_beam_listening`. Detail of each key: [docs/satellite-settings.md](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys).

- During a conversation, beam A points at the caller and beam B at the TV direction.
- Speech from the TV beam does not go to the model. It does not keep the conversation open.
- The satellite compares the speech energy of beam A and beam B. Two margins (dB) decide if the sound is the caller, the TV or "undecided".
- The margins, the "undecided" rule, the keys and the cases where the mode falls back to v0.4.6 are in [docs/satellite-settings.md](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys). That page is the only place for them.
- The journal gives the reason for a fallback (`why_not` in `two_beam_config`, §8).
- With no TV direction (the MK2 from 18/11 to 17/12), both beams point at the caller. Then nothing is removed by direction.

## 7. Direction data in the room report

**Done.** The Pi sends a room report with each turn ([voice document §3.1](voice-turns-and-identity.md#31-conversation-anchor)). It holds the off-beam energy: the speech energy that does not come from the locked beam.

- The VM uses the room report for "quiet room" ([voice document, Names](voice-turns-and-identity.md#names)).
- The VM does not use the off-beam energy yet: its TV level is not set ([voice document, Open items](voice-turns-and-identity.md#7-open-items)).

## 8. Logs

| Journal line | What it holds |
|---|---|
| `wake_direction` | Polls of the word window (`n_polls`), readings (`n_free`), mean of the readings (`free_mean_deg`), resultant length (`resultant`), direction of the decision (`free_deg`, `null` with fewer than 2 readings or a resultant below 0.8), locked direction (`locked_deg`), time of the word (`word_ms`), window limits (`window_ms`), read failures and `poll_log`. |
| `two_beam_config` | Mode on or off, TV direction, `why_not`. Each start. |
| `two_beam_reaim` | Old and new direction of beam A, number of polls, the list of polls (`poll_log`) and `cause`. |
| `turn_direction` | One line each time the satellite judges a confirmed turn while the beam is locked. A turn can have two lines (step 5 of §5). It has `result` (`moved`, `near`, `mixed`, `scattered` or `few_readings`), `turn_id`, `to_deg`, `off_deg`, `resultant`, `n`, `span_ms`, `far` (share of readings more than 45° from the beam), `beam_a_deg` and `poll_log` (the last 40 polls of the turn). Numbers only. |
| `two_beam_summary` | Lock time (`lock_s`) and release reason at the end of a conversation. |

Poll list (`poll_log`):

- `poll_log` of `wake_direction` holds the polls of the last 1.5 s before the lock attempt. This is about 18 polls.
  The word window (§1) is between the two values of `window_ms`. It is about 9 of these polls.
- `poll_log` of a `two_beam_reaim` holds the polls of the last 1.5 s before the word that cut her answer.
  The list ends when the program handles the word.
- Each poll is `[ms, deg, energy]`. `ms` is the time from the end of the list (0 or negative). For `wake_direction`, that is the lock attempt. For `two_beam_reaim`, it is when the program handles the word. For `turn_direction`, it is the judgment. `deg` is the free-beam direction. `energy` is the free-beam speech energy.
- A poll with energy 0 is listed. It is not a reading.
- `deg` is `null` if the board gave no direction. `energy` has 3 significant digits.
- The list holds numbers only, no audio.
- `free_mean_deg` is the energy-weighted circular mean of all readings of the window. It is `null` with no reading.
- In `two_beam_reaim`, `polls` is 0 for a wake word.

Summary of a conversation with no lock (`pi_unlocked`, 17/12):

- `lock_s` is 0 and `release` is `null`.
- Before this, the summary repeated the lock time and release reason of the previous lock.

## 9. Open items

1. **Beam lock, re-aim and TV sector built again from the literature.** Deferred (owner, 17/12).
   The proposal, the lock on θL (branch `feat/doa-lock-fallback`) and the open points are in
   [evolution/doa-beam-lock-rebuild.md](../evolution/doa-beam-lock-rebuild.md).
2. **Alpha test of the word window and the release on the MK2, 10 days.** Not run.
   Revised on 22/12 after the final review. The owner confirms it with the pull request. Criteria:
   1. Lock in 75% or more of the wake words (`wake_direction.locked_deg`).
   2. TV speech in follow-up turns of TV-on conversations: 25% or less (before: 40% unlocked, 16% locked).
      This needs 40 or more TV-on conversations.
   3. 88% or more of the conversations of a wake word have a real request.
      A real request is a turn with a prompt of 8 or more characters that VoiceAnchor did not drop.
      Before: 91% unlocked, 81% locked (04/12 to 17/12).
   4. `captura_taxa` 0.98 or more, and no new USB error.
   5. Live test, owner in the room, TV on: 15 calls from three places. It has no limit. Report right, wrong and no decision for the ring.
      The only known result on known positions: 14 right, 8 wrong, 10 with no decision, at 2 polls a second.
   6. Movement, TV off and TV on. The owner starts in one place and goes on from two other places.
      With the TV off, `turn_direction` gives `moved` after a turn of 3 s or more in 4 of 6 moves or more. She answers each turn.
   7. False releases (`moved` on a caller who did not move): 10% or less. This needs 30 or more confirmed turns.
      They come from item 5 (two or more follow-ups in each call) and from daily use with the caller on the sofa.
   8. No new learned voice (`voz_N`) comes from the TV in the 10 days.
      The owner listens to the clips of a new voice and says if it is the TV.

   Stop rule:

   - Item 1 fails → accept one reading in the word window (§1 asks for 2 or more), and measure again.
   - Item 2 has fewer than 40 conversations → the alpha continues.
     Item 2 fails alone → the lock did not help. Keep the direction for θL and tell the owner.
   - Item 3 is under 88% → label the conversations with no request and compare locked with unlocked. The owner decides.
     It is not an automatic rollback, because the old difference was not controlled.
   - Item 4 fails → roll back.
   - Item 6 or item 7 fails → take the release out and keep the rest.
   - Item 7 has fewer than 30 confirmed turns → the alpha continues.
   - Item 8 fails → delete that learned voice. Find why its turns passed as a quiet room. Do not promote before the fix.
3. **Ideas kept out of this work.** Two fixed beams at idle, and the re-aim on a confirmed voice, are not built.
   See [evolution/doa-beam-lock-rebuild.md](../evolution/doa-beam-lock-rebuild.md).
