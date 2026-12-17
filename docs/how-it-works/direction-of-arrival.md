# Direction of arrival (DoA)

This page tells every part of the satellite that uses the direction of sound: wake direction, beam lock, listen
direction, two-beam listening, TV direction, re-aim and the direction data in the room report (owner, 17/12).

Status: v0.5.0 (branch `feat/turn-arbiter-identity`). Last change: 17/12/2026.
Only the MK2 (XMOS XVF3800) has DoA. The MK1 (Jabra) has no direction data.
Code: `satellite/program/doa.py`, `satellite/program/friday_satelite.py`, `satellite/program/xvf_link.py`.
Specs: `docs/superpowers/specs/2026-11-17-xvf3800-support-design.md`, `2026-11-26-two-beam-listening-design.md`,
`2026-12-04-tv-proof-listening-design.md`.
Research and measurements: [docs/research/2026-12-17-doa-beam-lock-review/](../research/2026-12-17-doa-beam-lock-review/README.md).

## Names

| Name | Meaning |
|---|---|
| DoA | Direction of arrival. The direction (0–360°) from which the board hears speech. |
| Free beam | The beam of the board that follows the loudest speech. Its direction is `AEC_AZIMUTH_VALUES[2]`. |
| Reading | One poll of the free beam that has speech energy (`AEC_SPENERGY_VALUES[2] > 0`). |
| Wake direction | The circular mean of the readings in the last 1.5 s before the wake word decision. |
| Beam lock | The board keeps a fixed beam on one direction. The conversation audio comes from that beam. |
| Release | The end of a beam lock. The board goes back to its factory auto-select. |
| Two-beam mode | Beam A on the caller and beam B on the TV direction. On the MK2 since 28/11. |
| Listen direction (θL) | The direction that the satellite learns from the wake directions of the last 7 days. At idle the fixed beams point there. |
| TV direction | `tv_azimuth_deg`. The direction of the TV. The owner types it, or the satellite learns it ("Learn TV direction"). |
| TV sector | ±30° around the TV direction. |
| Re-aim | Beam A moves to a new direction during a conversation. |

## 1. Wake direction

**Done.** The satellite measures the direction of the person who said the wake word.

1. The satellite polls the free beam at about 6 Hz. (The code says 8 Hz. Each poll does three USB reads, so the real rate is lower.)
2. A poll is a reading only if the free beam has speech energy.
3. The satellite keeps the readings of the last 1.5 s before the wake word decision.
4. It locks only if there are 3 readings or more, and 70% of them are within 30° of their mean.
5. If not, it does not lock. Reason: "Better no lock than a lock on the TV" (owner, 17/11).

Since 04/12 the source is the free beam (commit 0407332). Before, the source was `AUDIO_MGR_SELECTED_AZIMUTHS[0]`.

Limits:

- The 1.5 s window is not only the wake word. About 0.5 s is before the word and about 0.35 s is after it. TV speech in that time counts as a reading.
- The free beam is sensitive by design. It also catches noise.
- MK2, 04/12 to 17/12: 64% of wake words did not lock. 46% had fewer than 3 readings. 17% had scattered readings (50 of 59 with the TV on).

## 2. Beam lock and release

**Done.** The rule depends on the mode.

| Mode | Lock starts | Release |
|---|---|---|
| One beam (v0) | At the wake word, if §1 passes. | When her first answer ends, at conversation close, on error, or at 90 s. |
| Two-beam (MK2 since 28/11) | At the wake word, if §1 passes. | At conversation close, or on error. Each caller turn restarts the 90 s limit. |

- In two-beam mode a lock lasts the whole conversation. MK2 measured: median 10.4 s, 90th percentile 25.4 s, maximum 136 s.
- In two-beam mode the "Beam lock" switch has no effect.
- A wrong lock in two-beam mode costs the whole conversation.

## 3. Listen direction (θL)

**Done.** At idle the two fixed beams point at θL.

- θL comes from the wake directions of the last 7 days.
- At idle the focused beams show θL, not the caller. Only the free beam is evidence of the caller at the wake word.
- MK2 measured (07/12 to 17/12): locked callers were a median of 39° from θL. 56% were more than 30° from θL. θL moved from 185° to 155° in one week.
- θL is not a lock target. A lock on θL when there are too few readings was tested and taken out of v0.5.0 (owner, 17/12). See §9.

## 4. TV direction and TV sector

**Done in the code. Not active on the MK2.**

- With a TV direction, beam B points at the TV. A wake direction in the TV sector causes one more try with the TV excluded.
- A re-aim into the TV sector is refused.
- On the MK2, `tv_azimuth_deg` was empty from 18/11 to 17/12. "Learn TV direction" ran one time (29/11) and stopped: it needs 40 frames and it got 16.
- Then no part of the TV protection works on the MK2.
- The front door (about 120°) is in the same sector as the TV (about 90–120°). A TV sector also excludes a person at the door.
- PR #66 (`feat/tv-learn-traceability`, draft) changes how the satellite learns the TV direction. It is not merged.

## 5. Re-aim (two-beam mode)

**Done.** Beam A can move after her answer, before the next caller turn.

- The satellite re-aims if 3 of 4 polls are within ±20° of each other and 30° or more from beam A.
- MK2 measured: 31 re-aims. 29 used the minimum of 3 polls (about 0.5 s). With the TV on, 9 of 19 went to the TV or door sector. Only 8 of 31 had a caller turn on the new beam after them.

## 6. Two-beam listening (MK2)

**Done.** Setting `two_beam_listening`. Detail of each key: [docs/satellite-settings.md](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys).

- During a conversation, beam A points at the caller and beam B at the TV direction.
- Speech from the TV beam does not go to the model. It does not keep the conversation open.
- `caller_margin` (dB): beam A must be this much louder than beam B. Then the sound is the caller.
- `tv_margin` (dB): beam B must be this much louder than beam A. Then the sound is the TV.
- Between the two margins, the sound is "undecided". It counts as speech until `speech_max` or `caller_silence` ends the turn.
- The mode needs "Only the wake word interrupts". It does not work with no beam lock on the caller, with no wake word, in whisper mode or on a Jabra. Then the satellite works as in v0.4.6. The journal gives the reason (`why_not` in `two_beam_config`).
- With no TV direction (the MK2 from 18/11 to 17/12), both beams point at the caller. Then nothing is removed by direction.

## 7. Direction data in the room report

**Done.** The Pi sends a room report with each turn ([voice document §3.1](voice-turns-and-identity.md#31-conversation-anchor)). It holds the off-beam energy: the speech energy that does not come from the locked beam.

- The VM uses it for "quiet room" ([voice document, Names](voice-turns-and-identity.md#names)).
- The TV level of the off-beam energy (`OFFBEAM_TV_DB` in `voice_gate.py`) is not set. The VM uses the floor and the music flag.

## 8. Logs

| Journal line | What it holds |
|---|---|
| `wake_direction` | Number of polls, number of readings (`n_free`), circular mean of the decision (`free_deg`), result (locked or the reason for no lock), and the poll list (`poll_log`). Since 04/12. |
| `two_beam_config` | Mode on or off, TV direction, `why_not`. Each start. |
| `two_beam_reaim` | Old and new direction of beam A, number of polls, and the poll list (`poll_log`). |
| `two_beam_summary` | Lock time (`lock_s`) and release reason at the end of a conversation. |

Poll list (`poll_log`, 17/12):

- `poll_log` holds each poll of the decision window. The window of `wake_direction` is the last 1.5 s. The window of a re-aim is the last 0.6 s.
- Each poll is `[ms, deg, energy]`. `ms` is the time from the decision (0 or negative). `deg` is the free-beam direction. `energy` is the free-beam speech energy.
- A poll with energy 0 is listed. It is not a reading.
- `deg` is `null` if the board gave no direction. `energy` has 3 significant digits.
- The list has about 10 polls for a wake word. It holds numbers only, no audio.
- `free_mean_deg` (in `wake_direction`) is the circular mean of all readings of the window. It is `null` with no reading.
- With 1 or 2 readings, `free_mean_deg` shows where they pointed. `free_deg` stays `null` below 3 readings.
- In a `two_beam_reaim` caused by the wake word (`cause`), the list is the free-beam window of that word.

Summary of a conversation with no lock (`pi_unlocked`, 17/12):

- `lock_s` is 0 and `release` is `null`.
- Before this, the summary repeated the lock time and release reason of the previous lock.

## 9. Open items

1. **Build the beam lock again from the literature** (owner, 17/12). The literature chooses the beam during each utterance and does not lock it for a full request. The analysis in the research folder compares each source with this code.
2. **Evaluate the TV sector again** (owner, 17/12). Compare our TV direction learning (and PR #66) with the literature: Amazon learns all sources from how often each beam wins, and tells media from people because media does not move.
3. **Lock on θL when there are too few readings.** Not in v0.5.0. The work is kept on branch `feat/doa-lock-fallback` (owner, 17/12). Measured risk: it would act on about 46% of wake words with a target that is a median of 39° from the caller.
4. **Re-aim or release during the request.** Not in the code. If it is added: release to factory auto-select (not re-aim), require 5 or more polls over 1 s or more while the Pi detects speech, and only with a TV direction.
5. **Why the free beam gives fewer than 3 readings on 46% of wake words.** A 2.0 s window gives 3 readings on only 25 of 159.
   The `poll_log` of §8 (since 17/12) shows where each poll fell.
