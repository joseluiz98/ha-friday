# Direction of arrival (DoA)

This page tells every part of the satellite that uses the direction of sound (owner, 17/12). The parts are wake
direction, beam lock, listen direction, two-beam listening, TV direction, re-aim and the direction data in the room report.

Status: v0.5.0 (branch `feat/turn-arbiter-identity`). Last change: 18/12/2026.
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
| Two-beam (MK2 since 28/11) | At the wake word, if §1 passes. | At conversation close, on error, or 90 s after the last caller turn started. |

- In two-beam mode a lock lasts the whole conversation. MK2 measured: median 10.4 s, 90th percentile 25.4 s, maximum 136 s.
- In two-beam mode the "Beam lock" switch has no effect ([settings](../satellite-settings.md#two-beam-listening-two_beam_listening-and-six-related-keys)).
- A wrong lock in two-beam mode costs the whole conversation.

## 3. Listen direction (θL)

**Done.** At idle the two fixed beams point at θL.

- θL comes from the wake directions of the last 7 days.
- At idle the focused beams show θL, not the caller. Only the free beam is evidence of the caller at the wake word.
- MK2 measured (07/12 to 17/12): locked callers were a median of 39° from θL. 56% were more than 30° from θL. θL moved from 185° to 155° in one week.
- θL is not a lock target. A lock on θL when there are too few readings was tested and taken out of v0.5.0 (owner, 17/12). See §9, item 1.

## 4. TV direction and TV sector

**Done in the code. Not active on the MK2.**

- With a TV direction, beam B points at the TV. If the readings give no wake direction, the satellite tries one more time without the readings in the TV sector.
- A wake direction inside the TV sector still locks there. There is no retry for it.
- A re-aim into the TV sector is refused.
- On the MK2, `tv_azimuth_deg` was empty from 18/11 to 17/12. "Learn TV direction" ran one time (29/11) and stopped: it needs 40 frames and it got 16.
- Then no part of the TV protection works on the MK2.
- The front door (about 120°) is in the same sector as the TV (about 90–120°). A TV sector also excludes a person at the door.
- PR #66 (`feat/tv-learn-traceability`, draft) changes how the satellite learns the TV direction. It is not merged.

## 5. Re-aim (two-beam mode)

**Done.** Beam A can move after her answer, before the next caller turn.

- The satellite takes the last 4 polls with speech energy in 0.6 s. It needs 3 or more.
- It re-aims if each poll is within 20° of their circular mean, and the mean is 30° or more from beam A.
- MK2 measured: 31 re-aims. 29 used the minimum of 3 polls (about 0.5 s). With the TV on, 9 of 19 went to the TV or door sector. Only 8 of 31 had a caller turn on the new beam after them.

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

1. **Beam lock, re-aim and TV sector built again from the literature.** Deferred (owner, 17/12).
   The proposal, the lock on θL (branch `feat/doa-lock-fallback`) and the open points are in
   [evolution/doa-beam-lock-rebuild.md](../evolution/doa-beam-lock-rebuild.md).
2. **Why the free beam gives fewer than 3 readings on 46% of wake words.** A 2.0 s window gives 3 readings on only 25 of 159.
   The `poll_log` of §8 (since 17/12) shows where each poll fell.
