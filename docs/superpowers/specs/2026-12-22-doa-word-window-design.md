# Direction of the wake word: read it where the word is, and keep the beam there

Date: 22/12/2026. Status: **approved by the owner (22/12)**, with the release of part 4 in place of a beam that stays until the next "Friday".
Replaces the open proposal of `docs/evolution/doa-beam-lock-rebuild.md` when it ships.
Measurements: MK2 (XVF3800, firmware 2.1.1, 48 kHz, 2 channels). Numbers only, no audio and no transcripts in this repository.

## Intent

Use the direction and the beams of the XVF3800 for what the house data shows that they do well: keep the TV out of the
conversation. The satellite must point the beam at the caller in most conversations. Today it does this in 28–36 %.

Goals:

1. Lock the beam in 75 % or more of the wake words (today 28 % of 99, 18/12–22/12; 36 % of 343, 04/12–17/12).
2. Less TV in the follow-up turns when the TV is on.
3. A learned listen direction that uses most wake words, not one third of them.

Non-goals: a TV direction, a TV reference in the echo canceller, a direction gate that drops speech, new settings, the
6-channel firmware.

Anti-goals: a conversation that loses a real request because of the beam; a silent trial mode (owner, 14/12).

## What the data says

| # | Finding | Evidence |
|---|---|---|
| F1 | The word is 2 polls wide. Speech energy is present in 57 % of the polls from 900 to 600 ms before the decision, and in 10–29 % outside. | 99 wakes with `poll_log` |
| F2 | So "3 readings or more in 1.5 s" fails by design. 60 % of wakes have fewer than 3. The other readings are room sound. | Same |
| F3 | An energy-weighted mean of the word window decides in 90 % of wakes. | Replay of the same 99 |
| F4 | Those directions are real. In the 51 wakes where the rule of today gives no direction, the gain of the listen beam falls when the calculated angle error grows (rank correlation −0.30; −0.39 on 518 older pairs). | Clips of both channels |
| F5 | The beam is wide. Gain of the fixed beam over auto-select: 12 dB at 0–15°, 10 dB at 30–45°, 6 dB at 45–60°, 5 dB at 60–90°, 2 dB above 90°. | 518 pairs. Part of it is the noise suppression of channel 0. The fall with the angle is the beam. |
| F6 | With the TV on, TV speech entered follow-up turns in 4 of 25 locked conversations (16 %) and 19 of 47 with too few readings (40 %), p = 0.04. With the TV off: no difference. | VoiceAnchor actions, 06/12–22/12 |
| F7 | On channel 1 the lock lowers voice and room together by 10 dB. Net gain: about 3 dB with the TV on, zero with the TV off. | 318 conversations, locked against unlocked, before and after |
| F8 | The 10 dB do not make the speech detector deaf: speech starts in 5 s in 96 % of locked and 95 % of unlocked conversations. The detector hears less TV when locked (34 % of frames against 45 %). | Replay of Silero 6.2 on the same audio |
| F9 | The re-aim after her answer works against us: 9 of 19 re-aims with the TV on went to the TV sector, and 8 of 31 had a caller turn after them. | Review of 17/12 |
| F10 | The new rule does not favour the TV: 22 % of the directions are in the TV sector with the TV on, 21 % with the TV off. | 99 wakes |
| F11 | The board accepts 12.5 polls/s with the satellite running: 0 failures, no overrun, a new azimuth in each poll, 33 ms for the two reads. | 30 s, read only, 22/12 |

Limits of the evidence:

- F6 is not a controlled test. A wake locks only with clear readings, so locked conversations can be easier.
- Direction with a loud TV is weak. On known positions (01/12, 2 polls/s) the energy rule gave 14 right, 8 wrong, 10 with no decision.
- Nobody has published a lock-on against lock-off measurement on this chip. The maker of the most complete community
  project saw no difference with the sound of the device itself.

## Approaches

| | Approach | For | Against |
|---|---|---|---|
| **A (recommended)** | Read the direction in the word window, lock more often, keep the lock, stop the blind re-aim | Every part has house evidence. One PR, no new setting, less USB traffic than it looks (2 reads, not 3) | Does not improve the wake word itself |
| B | Two fixed beams at idle, on the two places where people call | Coverage within 45° goes from 54 % to 93 % of the wakes (in-sample) | The board selects between the beams, and no one has measured how it selects with a TV. Needs a bench with the owner in the room |
| C | Direction as a TV filter (sector, energy margin, gate) | Strong idea on paper | The TV and the door share a sector; the calibration failed 2 of 2; no published result with a near TV; the owner closed it (11/12) |

A comes first because B needs the directions that A collects. C stays out.

## Design

### 1. Polling

`doa.ler_continuo` reads two registers in each cycle: `AEC_AZIMUTH_VALUES` and `AEC_SPENERGY_VALUES`.
The cycle has a fixed period of 80 ms. The time of the reads is part of the period.
`AUDIO_MGR_SELECTED_AZIMUTHS` goes out of the loop. It feeds only the log field `processed_deg`, which shows the listen
direction and not the caller since 07/12. The field goes out of the log.

### 2. Direction of the word

One pure function in `doa.py`, for all wake words (owner, 29/11).

- Reference time: the capture time of the frame that fired, not the time of the connection. Arbitration and the
  connection add a delay that changes.
- Window: from 0.70 s before the reference time to the reference time. On the 99 logged wakes these limits decide the same 90 as −0.80 to +0.10 s, and the sound after the word (0 s and later) is at room level.
- Readings: free beam with speech energy above 0.
- Direction: circular mean with the energy as the weight.
- Decision: 2 readings or more, and a mean resultant length of 0.8 or more. If not, no lock, as today.

Expected rate: 80–90 % (estimate from 57 % of positive polls and 4–5 polls in the word). The alpha measures it.

### 3. The lock

No change in the registers, in the 90 s ceiling, in the release or in the fallback to factory routing.

### 4. A caller who moves: release on a confirmed voice

- The re-aim after her answer goes out (`Reaponta`, cause `follow_up`). It listens when the caller is quiet, so it follows the TV (F9).
- In its place, the satellite releases the lock when the person who opened the conversation speaks from another place. The board then follows the speech, as with no lock.
- Release and not re-aim (owner, 22/12): a wrong release gives the state of most conversations today. A wrong re-aim locks on the TV.
- The server tells who speaks. A new message `caller_voice` goes out only for a follow-up turn when all are true (owner, 22/12): the first turn identified an
  enrolled person; a window of this turn is the same person; its score is 0.05 or more over the gate threshold.
- Two enrolments of one satellite with cosine 0.70 or more are one person for this rule. The living room has two of the owner (0.84), kept on purpose for a
  second chance to match. Different people reached 0.57 at most (58 people of a corpus). The scores and what VoiceAnchor accepts do not change.
- On the records of the current model this rule releases for 13 of 16 turns of the caller and for 1 of 9 turns of the TV (small, in sample).
- No release for another known voice, for a match with the conversation anchor only, for a learned voice, or when the first turn identified nobody.
- The message has the turn id. The satellite judges that turn and no other.
- The satellite looks at the readings of that turn: its last 3 s, without the pause that ended it. It releases only if all are true:
  5 readings or more; 1.0 s or more between the first and the last; resultant length 0.8 or more; the mean is more than 45° from the beam;
  80 % or more of the readings are more than 45° from the beam.
- If the turn is still open and has too few readings, the satellite looks one more time when the turn ends.
- "Friday" said over her answer moves the beam, as today. If the beam was released in this conversation, "Friday" locks it again on the new place.
- A new lock after a release starts the lock data of the summary again. The line `turn_direction` keeps the release.
- This part protects the beam, not the conversation. The words of a second known voice still reach the assistant as a turn, as today. In December almost half of
  the follow-up turns changed the person name. The cause was the two enrolments of the same person, not a second person.
- Limits: the turn said during the move still uses the old beam. Turns under 1.5 s have no identity, so they never release.
  With a loud TV the direction can be the TV while the caller speaks from the beam. Then the lock is lost without need.
- An old server sends no `caller_voice`: the lock stays. An old satellite ignores the message.

### 5. Listen direction (θL)

`_direcao_livre_graus` uses the function of part 2. The learning rule does not change (7 days, `escuta.aprender`).
It gets about three times more samples, so the first days can move θL and send the notice "listen direction moved".

### 6. Log

- `wake_direction` keeps `poll_log`. It adds the resultant length and the window limits.
- `processed_deg` and `n_free_2s` go out.
- `turn_direction`: one line for each confirmed turn of a locked conversation, with the result (`moved`, `near`, `mixed`, `scattered`, `few_readings`),
  the turn id, the numbers of the rule and the polls. Numbers only.

## Why each part works in production

| Part | Reason | What can fail | What happens then |
|---|---|---|---|
| Polling | Measured on the MK2 with the program running (F11) | USB contention | The reads are bounded (300 ms). A failed read is silence. The capture-rate watch already exists |
| Word window | The energy is there (F1), and the direction is real where today gives nothing (F4) | A loud TV during the word | Readings that disagree give no lock. If they agree on the TV, the beam still covers 45° to each side (F5) |
| More locks | Less TV in follow-ups (F6), no loss of speech start (F8) | F6 is selection and not cause. Locked conversations also had fewer real requests (81 % against 91 %, 04/12 to 17/12, not controlled: the review of 17/12 calls it confounded) | The alpha shows no gain, or fewer requests. The code stays or goes by the stop rule |
| No blind re-aim | It pointed at the TV about half of the time (F9) | - | - |
| Release on a confirmed voice | It looks at the direction only while a known voice speaks. A move is rare: 1 of 10 measurable conversations of 15 s or more moved more than 45° (26/11–01/12) | A loud TV gives the direction during the speech of the caller | The lock ends. The conversation goes on with no lock, as most do today |
| θL with more samples | One rule for the lock and for the learning | The fixed sound at 225–245° enters the samples | The learning counts only wakes that a caller turn follows, as today |

## Proof

Before the merge (free, on the desk):

1. The 99 logged wakes become a test fixture with invented times and only angles and energies. The function decides in 85 of 99 or more with a minimum of 1 reading, and never uses a poll outside the window.
2. Unit tests: one reading gives no lock; opposite readings give no lock; the window crosses 0°; NaN; a late connection gives the same direction.
3. Desk bench: `satellite/program/test_doa_bench.py` runs the real program, the real reader loop and the real rules against a simulated board and room.
   It covers a quiet room, a TV, a move, a late verdict, a USB failure and each wake word. It prints one table.
4. The new reader loop runs for 30 s on the MK2, read only: 11 polls/s or more, 0 failures, no capture overrun.
5. `scripts/test-all.sh` is green.

Promotion gate (alpha on the MK2, 10 days):

Revised on 22/12 after the final review. The owner confirms it with the pull request.

1. Lock in 75 % or more of the wakes. Look at `wake_direction.locked_deg`.
2. TV speech in the follow-ups of TV-on conversations: 25 % or less (before: 40 % unlocked, 16 % locked). This item needs 40 or more TV-on conversations.
3. Real requests: 88 % or more of the conversations of a wake word have a turn with a prompt of 8 or more characters that VoiceAnchor did not drop (before: 91 % unlocked, 81 % locked, 04/12–17/12).
4. `captura_taxa` 0.98 or more and no new USB error.
5. Live, TV on: the owner calls 5 times from the left side of the sofa, 5 from the right side and 5 from the door. This is a measurement with no limit:
   report right, wrong and no decision for the ring. The only known result on known positions is 14 right, 8 wrong and 10 with no decision, at 2 polls a second.
6. Movement, TV off and TV on: the owner starts on the sofa and goes on from the door and from the corridor. `turn_direction` gives `moved` after a turn of
   3 s or more in 4 of 6 moves or more with the TV off. The assistant answers each turn.
7. False releases: `moved` in 10 % or less of the confirmed turns of callers who did not move (sofa, TV on). This item needs 30 or more confirmed turns: the turns of item 5
   (two or more follow-ups in each call) and the turns of daily use with the caller on the sofa.
8. No new learned voice (`voz_N`) comes from the TV in the 10 days. The owner listens to the clips of a new voice and says if it is the TV.

Stop rule:

- Item 1 fails → accept one reading in the word window (part 2 of the design asks for 2 or more), and measure again.
- Item 2 has fewer than 40 TV-on conversations → the alpha goes on. Item 2 fails alone → the lock did not help. Keep the direction for θL and tell the owner.
- Item 3 is under 88 % → label the conversations with no request, compare locked with unlocked, and the owner decides. It is not an automatic rollback, because the old difference was not controlled.
- Item 4 fails → roll back.
- Item 6 fails → take the release out and keep the rest.
- Item 7 fails → take the release out and keep the rest. Fewer than 30 confirmed turns → the alpha goes on.
- Item 8 fails → delete that learned voice, find why its turns passed as a quiet room, and do not promote before the fix.

## Out of this work, with the reason

| Idea | Reason |
|---|---|
| Second fixed beam on the second place (B) | Next step, after 7 days of directions from part 2, with a 10 min bench. The second cluster of today (237°) is on a fixed sound that the board hears by day with the TV off (225–245°). |
| Subtract the sound that was there before the word | Tested on known positions: 12 right against 14. No gain. |
| Raise channel 1 by 10 dB in the lock | The detector hears more TV (30 % → 42 % of frames) and speech starts only 2 points more often. |
| `AEC_FIXEDBEAMSGATING` | Acts only with two different beams. The community reports that it cuts speech. |
| `PP_ATTNS_*` | The XMOS pages disagree on the range, and no one has measured the effect. |
| Re-aim (and not release) on a confirmed voice | The line `turn_direction` gives the data to decide later. |
| 6-channel firmware | Two beams already fit in the two channels. The 48 kHz 6-channel image is a beta. |

## House side

None. No setting, entity or voice tool appears or disappears.

## Files

`satellite/program/doa.py`, `friday_satelite.py`, `conexao.py` and their tests; `satellite/program/test_doa_bench.py`;
`voice_gateway/voice_gate.py`, `satelite_modo.py`, `bot.py` and their tests; `docs/protocol.md`;
`docs/how-it-works/direction-of-arrival.md`; `docs/evolution/doa-beam-lock-rebuild.md` and its row in the README.
