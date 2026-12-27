# Direction of arrival (DoA)

This page tells every part of the satellite that uses the direction of sound (owner, 17/12). The parts are wake
direction, beam lock, release, room floor during a lock, listen direction, two-beam listening, TV direction and re-aim.
The room report also has direction data.

Status: after v0.5.3 (branches `docs/doa-word-window`, `fix/desk-check-findings`, `fix/morning-voice-failures` and
`fix/request-after-the-word`).
"Beam lock" with no entity is in branch `feat/english-names`. It is not in a release. Last change: 27/12/2026.
Only the MK2 (XMOS XVF3800) has DoA. The MK1 (Jabra) has no direction data.
Code: `satellite/program/doa.py`, `satellite/program/friday_satelite.py`, `satellite/program/xvf_link.py`,
`satellite/program/feixe_escuta.py`, `satellite/program/room_floor.py`, `satellite/program/conversation_channel.py`.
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
| Resultant length | A number from 0 to 1. It tells how much the readings agree. 1 = all readings have the same direction. |
| Wake direction | The energy-weighted circular mean of the readings of the word window. §1. |
| Beam lock | The board keeps a fixed beam on one direction. The conversation audio comes from that beam. |
| Channel 0 | The conference output of the board: echo suppression and automatic gain. |
| Channel 1 | The ASR output of the board: no suppression and no automatic gain. The wake word and the speech detector use it. |
| Bridge | The first 1.3 s after the satellite moves the beams in a conversation. §2.2. |
| Release | The end of a beam lock. The board goes back to its factory auto-select. §2 and §5. |
| Caller | The enrolled person that the first turn of the conversation identified. See [voice document §3.2](voice-turns-and-identity.md#32-identity-of-the-caller). |
| Confirmed turn | A turn of the caller that the server confirms with `caller_voice`. The satellite releases the beam only for a confirmed turn. §5. |
| Two-beam mode | Beam A on the caller and beam B on the TV direction. On the MK2 since 28/11. |
| Listen direction (θL) | The direction that the satellite learns from the wake directions of the last 7 days. At idle the fixed beams point there (the listen beam). |
| TV direction | `tv_azimuth_deg`. The direction of the TV. The owner types it, or the satellite learns it ("Learn TV direction"). |
| TV sector | ±30° around the TV direction. |
| Re-aim | The satellite moves beam A to the direction of a wake word that cuts her answer. §5. |
| Room floor | The noise level of the room (dBFS). The satellite measures it on channel 1. §2.1. |
| `turn_direction` | The journal line of one confirmed turn: its result and numbers. §8. |

## 1. Wake direction

**Done in the code.** The satellite measures the direction of the person who said the wake word.

1. The reader polls the free beam every 80 ms. Each poll makes two USB reads. The satellite keeps the last 8.0 s of polls.
2. A poll is a reading only if the free beam has speech energy above 0.
3. When the wake word decision comes, the word window is the readings from 0.70 s before the decision to the decision.
   The decision time is the capture time of the frame that fired, not the connection time.
4. The wake direction is the circular mean of the readings in the word window. Each reading counts with its energy.
5. It locks only if there are 2 readings or more, and the resultant length is 0.8 or more.
6. If not, it does not lock. Reason: "Better no lock than a lock on the TV" (owner, 17/11).

Why the word window is 0.70 s: in logs with about 6 polls a second, the word was about two polls wide. Speech energy is
in 57% of the polls from 0.6 s to 0.9 s before the decision. It is in 10–29% of the polls outside that time.
(Logs of 99 wake words, MK2, 18/12 to 22/12.)

Measured on the MK2, 22/12, read only, 30 s, with the program running: 12.4 polls a second, 0 failures, longest gap 0.10 s.

Limits:

- A loud TV during the word can give readings that agree on the TV. Then the lock goes to the TV.
- The free beam is sensitive by design. It also catches noise.
- Two readings are enough for a lock, also when one of them is very weak.
- The share of wake words that lock at 12.5 polls a second is not measured. Two numbers exist:
  - replay of the same 99 wake words, at about 6 polls a second: 48 of 99 lock;
  - a model with a uniform burst at 12.5 polls a second: about 79%.
- The alpha test of §9, item 2 measures it.

## 2. Beam lock and release

**Done.** The rule depends on the mode.
"Beam lock" is a setting with no entity ([settings](../satellite-settings.md#xvf3800-values-beam_lock-and-xvf_sys_delay)).

| Mode | Lock starts | Release |
|---|---|---|
| One beam (v0) | At the wake word, if §1 passes. | When her first answer ends, at conversation close, on error, or at 90 s. |
| Two-beam (MK2 since 28/11) | At the wake word, if §1 passes. | At conversation close, on error, or 90 s after the last caller turn started. A caller who moves releases it earlier (§5, in the code). |

- In two-beam mode a lock lasts the whole conversation, unless the caller moves. MK2 measured: median 10.4 s, 90th percentile 25.4 s, maximum 136 s.
- In two-beam mode the "Beam lock" setting has no effect ([settings](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys)).
- A wrong lock in two-beam mode stays until a confirmed turn from another place releases it (§5).
  It also ends at the 90 s ceiling, or when the conversation ends.
- If a write of the release fails, the satellite remembers it and writes the board again. A new lock clears this memory.
  - With the listen beam on, the satellite writes the board when it goes back to idle.
  - With the listen beam off, it writes the board at the next close. Channel 1 can stay on the fixed beam until then.

Measured on the MK2. These are not controlled tests, so they do not show the cause:

- TV speech in follow-up turns, with the TV on: 16% of locked conversations (4 of 25), 40% of unlocked ones (19 of 47).
  Source: VoiceAnchor actions, 06/12 to 22/12, p = 0.04.
- Conversations with a real request (04/12 to 17/12): 81% of locked ones (94 of 116), 91% of unlocked ones (182 of 200).
  With the TV on: 80% of locked ones (48 of 60), 92% of unlocked ones (119 of 130).
  The lock can have a cost. The alpha test of §9, item 2 looks at it.

### 2.1 Room floor during a lock

**Done in the code.** During a lock, the satellite does not take a room with the TV on for a quiet room.

- A lock puts channel 1 on the fixed beam. That beam is about 10 dB lower, so the measured floor falls.
- The rule applies during a lock and for 30 s after it. The room floor is then the higher of two values:
  the floor before the lock and the floor now.
  The floor before the lock comes only from the last 30 s of sound with no lock.
  A release that failed counts as a lock until the satellite writes the board again.
- A mute takes its time in the 30 s window. After a mute of 30 s there is no floor for 8 s, and the room is not quiet.
- If one of the two values is missing, there is no floor in that time. The room is then not quiet.
- The room floor controls the quiet-room gain and the whisper rule on the satellite.
  The VM uses it for the "quiet room" of the turn ([voice document, Names](voice-turns-and-identity.md#names)).

Reason: the floor changed from one wake word to the next (MK2, 19/12 to 22/12).
The next wake word came 25 s or less after the close.

| Conversations | Number | Median change of the floor |
|---|---|---|
| Locked for 8 s or more | 9 | −7.6 dB. In 5 of them the room changed to quiet. |
| No lock, or a shorter one | 23 | −0.3 dB |

Limits:

- The satellite reads a TV that starts during a lock about 10 dB too low. The room can look quiet until about 24 s after the release.
- When the TV goes off during a lock, the room counts as not quiet until 30 s after the release.

### 2.2 Channel of the conversation audio

**Done in the code.** The satellite selects the channel that goes to the voice model for each frame of 80 ms.

| Situation | Channel |
|---|---|
| During the bridge | 1 |
| Music plays on this satellite when the conversation opens, or when she starts an answer | 1, for the rest of the conversation or until a later check finds no music |
| Her voice plays, and 0.5 s after it | 0 |
| All other times | 0 |

- The bridge starts when a conversation opens and when "Friday" moves beam A.
  It also starts when the lock ends in a conversation (§5, the first answer, or the limit of 90 s).
- The bridge lasts 1.3 s. It lasted 1.0 s in the first version, and channel 0 was sometimes still weak at its end.
- Reason for the bridge: channel 0 is silent while the board moves its beams. A request said right after "Friday" lost its start.
- Reason for the music rule: the echo suppression of channel 0 removes the voice of the person together with the music.
- Reason for channel 0 while she speaks: it is the only channel without the rest of her own voice.
- The sounds of the satellite (for example the start sound) are not her voice. They do not change the channel.
- The satellite asks Sendspin about the music when a conversation opens, and when her voice starts and stops.
  Until the first answer, the last regular check counts (every 3 s).
- The MK1 has one channel. Nothing changes there.

Measured on the MK2, 07/12 to 26/12, 433 wake words with both channels recorded, 0.3 s to 1.5 s after the word:

| Wake words | Speech frames with a silent channel 0 | Speech frames with a silent channel 1 |
|---|---|---|
| All (433) | 9.8% | 0.1% |
| With a beam lock (155) | 21% | 0% |
| With music on the satellite (23) | 32% | 0% |

A weak channel also makes the voice model miss words. MK2, 07/12 to 26/12, 419 wake words, speech frames with channel 0
more than 10 dB below channel 1:

| Time after the word | All | With a beam lock |
|---|---|---|
| 0.5 s to 0.95 s | 36% | 53% |
| 1.36 s | 6% | 14% |

With channel 1 until 1.2 s after the word, the loss without music is 0.3%. Before, it was 7.5%. This is a replay of the same clips.

Limits:

- The level changes when the bridge ends: channel 0 is about 20 dB louder. This is not new: the first 0.7 s always came from channel 1.
- Not measured: how the voice model hears a complete conversation on channel 1.
- VoiceAnchor now gets channel 1 in these situations. It accepts as many wake word clips on each channel: 84%.
  With music it accepts 100% on channel 1 and 85% on channel 0 (13 clips). MK2, 07/12 to 26/12, 362 clips.
  The score of a TV voice on channel 1 is not measured.
- Music that starts from another satellite or a TV does not count.

## 3. Listen direction (θL)

**Done.** At idle the two fixed beams point at θL.

- θL comes from the wake directions of the last 7 days. It uses the wake direction of §1.
- At idle the focused beams show θL, not the caller. Only the free beam is evidence of the caller at the wake word.
- The satellite compares θL with the direction last told to the owner. A difference of more than 20° sends the event
  `listen_beam_moved`. This is the notice "listen direction moved". Slow changes count too.
- The third pause of the second beam in one hour gives a notice. The notice says why: the satellite could not keep up
  with the sound, it took too long to process the sound, or the process stopped.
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

**Done in the code.** The satellite releases the beam when the caller speaks from another place.

It releases the beam and does not re-aim it (owner, 22/12). Reason: a wrong release gives a conversation with no lock. A wrong re-aim locks on the TV.

It works only in two-beam mode, with a locked beam (`friday_satelite.py`, `_conferir_fala`). Nothing happens without a lock.

How a release happens:

1. The server sends `caller_voice` when the caller speaks again in a follow-up turn
   ([conditions](voice-turns-and-identity.md#32-identity-of-the-caller); [format](../protocol.md#turn-protocol-satellite-and-voice-gateway-rtvi-messages)).
2. The satellite judges only the turn that has the id in the message. It judges a turn one time, except in step 5.
   If the caller moves after this judgment, only a later turn can release the beam.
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

- Release only with the confirmed voice of the caller (owner, 22/12). Another known voice does not release it.
  A learned voice, or a match with the conversation anchor only, does not release it.
  If the first turn identified nobody, no turn releases it.
- Time to release: the voice check needs about 3 s of speech, or the end of a shorter turn. A turn under 1.5 s never releases.
- "Friday" said over her answer moves beam A only if its direction is 30° or more from beam A. The TV sector never counts for it.
  If a release ended the lock of this conversation, "Friday" locks again on the new place. That lock writes no `two_beam_reaim` line.
- A new lock after a release starts the lock data of the summary again. The `turn_direction` line keeps the record of the release.
- An old server sends no `caller_voice`. The lock stays. An old satellite ignores the message.

Limits:

- The turn said during the move still uses the old beam.
- A TV that is louder than the caller during all the turn can release the beam without need. The conversation then goes on with no lock.
- If a window already let the turn through, the server does not use a score that comes after the satellite stops the turn. It does not score the part after the last full window.
  If no window has let the turn through yet, the server waits for the score. After 1 s, a window fails open ([voice turns §3](voice-turns-and-identity.md#3-voiceanchor-vm)).
- An open turn with a pause in progress also counts the sound of the pause.
- The summary keeps the data of the last lock only.
- A move is rare: 1 of 10 measurable conversations of 15 s or more moved more than 45° (MK2, 26/11 to 01/12).
- The voice replay of the release is in [voice turns §3.2](voice-turns-and-identity.md#32-identity-of-the-caller).
  The direction rule of this section is a separate step. A release needs both.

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
- The VM does not use the off-beam energy yet: its TV level is not set ([voice document, Open items](voice-turns-and-identity.md#8-open-items)).

## 8. Logs

| Journal line | What it holds |
|---|---|
| `wake_direction` | One line for each wake word. Word window: `n_polls`, `n_free` (readings), `window_ms` (its limits), `word_ms` (time of the word). Direction: `free_mean_deg`, `resultant`, `free_deg` (the decision; `null` = no lock), `locked_deg`. Also `read_failures` and `poll_log`. |
| `two_beam_config` | Mode on or off, TV direction, `why_not`. Each start. |
| `two_beam_reaim` | Old and new direction of beam A, number of polls, the list of polls (`poll_log`) and `cause`. |
| `turn_direction` | One line each time the satellite judges a confirmed turn with a locked beam. A turn can have two lines (§5, step 5). `result` is one of the results of §5, step 6. Numbers: `turn_id`, `to_deg`, `off_deg`, `resultant`, `n`, `span_ms`, `beam_a_deg`. `far` is the share of readings more than 45° from the beam. `poll_log` holds the last 40 polls. |
| `conversation_channel` | One line at the end of a conversation: seconds sent from channel 1 (`asr_s`) and from channel 0 (`conference_s`), and `music` (true if music played at any time in it). |
| `two_beam_summary` | Lock time (`lock_s`) and release reason at the end of a conversation. |

Poll list (`poll_log`):

- `poll_log` of `wake_direction` holds the polls of the last 1.5 s before the lock attempt. This is about 18 polls.
  The word window (§1) is between the two values of `window_ms`. It is about 9 of these polls.
- `poll_log` of a `two_beam_reaim` holds the polls of the last 1.5 s before the word that cut her answer.
  The list ends when the program handles the word.
- Each poll is `[ms, deg, energy]`. `deg` is the free-beam direction. `energy` is the free-beam speech energy.
- `ms` is 0 or negative. It counts from the lock attempt (`wake_direction`), from the word (`two_beam_reaim`) or from the judgment (`turn_direction`).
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
   It measures the share of locks, the TV in follow-ups, the real requests, false releases and learned voices from the TV.
   The spec has the criteria and what happens when one fails: `docs/superpowers/specs/2026-12-22-doa-word-window-design.md`, "Promotion gate" and "Stop rule".
   They are a proposal until the owner accepts them.
3. **Ideas kept out of this work.** Two fixed beams at idle, and the re-aim on a confirmed voice, are not built.
   See [evolution/doa-beam-lock-rebuild.md](../evolution/doa-beam-lock-rebuild.md).
