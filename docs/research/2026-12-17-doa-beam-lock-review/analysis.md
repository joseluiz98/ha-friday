# MK2 beam lock (DoA): literature comparison and real-use numbers

Date: 17/12/2026. Read-only analysis. No product code, config or production state changed.
Code read: worktree `/homeassistant/dev/ha-friday-wt-turnarb`, branch `feat/turn-arbiter-identity` (HEAD 29d2b16,
includes ee5dd90 and 2b23615). Data: MK2 Pi journal 18/11 13:37 -> 17/12 15:58 (copied to the VM, parsed there),
`eventos_palavra.ndjson` on the VM, conversation log `/share/claude-voice/conversations`, HA history of
`media_player.living_room_samsung_un58au7700_2021_crystal_uhd` (TV on/off).
Derived numbers (no audio, no transcripts) cached in `/srv/nobackup/tmp-cache/doa/` on the VM:
`mk2_wake_lock_records_20261118-20261217.ndjson.gz`, `mk2_wakes_joined_20261118-20261217.json.gz`, plus the two scripts.

---

## 0. What the code really does on the MK2 (read this first)

The brief describes the v0 rule ("lock for the first exchange, release after"). That is not what runs on the MK2
since 28/11. Facts from the code and the logs:

1. **Two-beam mode is on and permitted on the MK2** (`two_beam_config`: enabled, permitted, every start since 28/11).
   In this mode `Regra._palavra_dois_feixes` locks, `resposta_acabou()` returns early (`dois_feixes_ativo`), and the
   lock lasts **the whole conversation**. `renovar()` re-arms the 90 s ceiling on every caller turn, so a lock can
   exceed 90 s (measured max 100 s and 136 s). The "beam_lock" switch is ignored in this mode.
   The first-exchange-then-release rule applies only to `v046` conversations (whisper, not permitted, no wake word).
   **Consequence: a wrong lock on the MK2 costs the whole conversation, not one exchange.**
2. **`tv_azimuth_deg` is null for the whole period** (every `two_beam_config` line). The one "Learn TV direction" run
   (29/11 13:46) was refused: `too_few_frames` (16 frames of 40 needed). So on the MK2:
   - both fixed beams point at the caller (no TV beam);
   - the TV-excluded retry in `_palavra_dois_feixes` never runs;
   - `Reaponta`'s `theta_t` guard never runs (re-aims toward the TV are not blocked);
   - **2b23615 (no fallback toward the TV) cannot fire.**
3. **The decision source changed on 01-04/12** (0407332): the word is decided from the free-running beam
   (`AEC_AZIMUTH_VALUES[2]`, a reading counts only when `AEC_SPENERGY_VALUES[2] > 0`), not from
   `AUDIO_MGR_SELECTED_AZIMUTHS[0]`. The `doa.py` module docstring still describes the old source and its NaN rule;
   it is stale.
4. **At idle, the fixed beams are ON at [θL, θL]** (listen beam, 4897fb5, θL learned from 07/12). So the processed
   DoA (`processed_deg`, from the focused beams) reports θL by construction at wake time. Measured: free vs processed
   median difference 8° before 07/12 (n=27), 41° from 07/12 (n=89, 51 over 30°). `processed_deg` is not evidence of the
   caller's direction after 07/12.
5. House geometry (house notes, `reference_xvf_mk2_geometria`): board at the left end of the TV rack, TV about 1 m
   away; sofa left side about 178°, front door about 120°, TV about 90-120°, an unidentified fixed spot about 230°.
   **Door and TV share one sector.** Where this report says "near the TV" it uses a proxy of 105° (not a stored value),
   so those counts are an upper bound on TV capture, not a measure of it.

---

## 1. Measured numbers (MK2, 18/11 -> 17/12)

Wake words that opened a conversation (state `parada`): **915** (plus 34 during an alarm, 2 word tests, 21 words said
inside a conversation). Three periods, because the code changed:

| Period | Code | Opening wakes | Locked | Not locked |
|---|---|---|---|---|
| P0 18/11-28/11 | v0 single lock, source `SELECTED_AZIMUTHS[0]` | 400 | 349 (87%) | 51 (cause not logged) |
| P1 28/11-04/12 | two-beam, whole conversation, processed source until ~01/12 | 172 | 152 (88%) | 20 (`lock_failed`, cause not logged) |
| P2 04/12-17/12 | two-beam, free-beam source, `wake_direction` logged | 343 | **125 (36%)** | **218 (64%)** |

Daily lock rate fell from 84-94% (29/11-03/12) to 25-50% (04/12-17/12). The earlier high rate is not a good sign by
itself: the house notes recorded 6 wrong locks in 8 calls on 01/12 with the processed source (it stayed on the
previous lock).

### 1.1 Why P2 does not lock (from `wake_direction`)

| Cause | Count (of 343) | TV on / off |
|---|---|---|
| Too few readings (`n_free` < 3) | **159 (46%)** | 89 / 70 |
| Scattered (>= 3 readings, < 70% within 30°) | 59 (17%) | **50 / 9** |
| Switch off, board busy, USB write failed | 0 | - |

- `n_free` histogram: 0:22, 1:69, 2:68, 3:82, 4:50, 5:31, 6+:21.
- `n_polls` in the 1.5 s window: 9 in 288 wakes, 10 in 44, 8 in 11. The real poll rate is about 6 Hz, not the
  documented 8 Hz (each poll now does three USB reads).
- `read_failures` = 0 in all 343 wakes. The low reading count is acoustic (free-beam speech energy = 0 in most polls
  around the word), not USB.
- A 2.0 s window would have given >= 3 readings in only 25 of the 159.
- The scattered rule mostly fires with the TV on (50 vs 9): it does what it was designed for.

### 1.2 Lock directions

30° bins of the locked direction:

| Bin | P0 | P1 | P2 |
|---|---|---|---|
| 0-89 | 9 | 10 | 2 |
| 90-119 | 52 | 21 | 21 |
| 120-149 | 105 | 24 | 14 |
| 150-179 | 81 | 33 | 34 |
| 180-209 | 31 | 20 | 25 |
| 210-239 | 50 | 28 | 17 |
| 240+ | 21 | 16 | 12 |

Locks within 30° / 45° of the TV proxy (105°): P0 115 / 167 of 349; P1 38 / 47 of 152; P2 27 / 38 of 125.
By TV state, P2: TV on 19 of 64 locks within 30° (30%); TV off 8 of 61 (13%). P0: 76/219 (35%) vs 39/130 (30%).
The TV-on excess suggests that some locks follow the TV, but the door is in the same sector, so the logs cannot
say how many.

**Lock vs θL (per-wake θL from `eventos_palavra.theta_l_deg`, P2, n=80):** median difference **39°**; within 20°: 22
(28%); over 30°: **45 (56%)**; over 45°: 37 (46%); over 60°: 22 (28%).
θL itself moved 185° (07/12) -> 175° (11/12) -> 155° (13/12). Its 12-sector histogram (14/12, 61 samples) is
90-120:9, 120-150:6, 150-180:17, 180-210:14, 210-240:9, 240-270:5, 270-300:1: callers spread over about 180°, and
only about half the samples are within ±30° of θL.

### 1.3 Durations and releases (locked conversations, `two_beam_summary.lock_s`)

- P1: n=149, median 10.5 s, p90 31.5 s, max 100.3 s; releases: closed 148, ceiling90 1.
- P2: n=114, median 10.4 s, p90 25.4 s, max 136.0 s; releases: closed 114.
- P0: 3 releases by the 90 s ceiling.
- Channel 0 did not confirm `6 0` once (P1).

### 1.4 Re-aims (`two_beam_reaim`, all `follow_up`)

- 31 re-aims in 30 conversations (P1 16, P2 15). **29 of 31 fired on 3 polls (the minimum), 2 on 4**: about 0.5 s
  of evidence.
- Jump size: 32° to 179°, median about 65°.
- 19 re-aims happened with the TV on. **9 of these 19 went to 88-124°** (the TV/door sector). With the TV off: 4 of 12
  went to 114-136°.
- Only **8 of 31** re-aims were followed by a caller turn on the new beam. The others were followed by no turn (the
  conversation closed). The window is after her answer, when the caller is often silent and the TV is the loudest
  source.
- Example (15/12 12:06, TV on): turn 2 `dropped` by VoiceAnchor, then re-aim 166° -> 88.8° (TV sector), then turn 3
  `forwarded_short`. Example (14/12 13:30, TV on): re-aim 198° -> 107°, no later turn.

### 1.5 Outcome (join with the conversation log, by start time; 465 of 515 joined, median offset 1 s)

"Real request" = a turn with a prompt of 8+ characters that VoiceAnchor did not drop.

| Group | Joined | Real request | Any turn dropped by VoiceAnchor |
|---|---|---|---|
| P1 locked | 131 | 97 (74%) | 0 (gate not live) |
| P1 not locked | 18 | 16 (89%) | 0 |
| P2 locked | 116 | 94 (81%) | 4 |
| P2 not locked | 200 | 182 (91%) | 21 |
| P2 not locked, too few readings | 145 | 135 (93%) | 11 |
| P2 not locked, scattered | 55 | 47 (85%) | 10 |
| P2 locked near TV proxy (<= 30°) | 25 | 22 (88%) | 0 |
| P2 locked, sofa 150-210° | 55 | 46 (84%) | 2 |
| P2 locked elsewhere | 36 | 26 (72%) | 2 |
| P2 multi-turn, locked | 34 | 33 (97%) | 4 |

TV on, P2: locked 48/60 real, 2 with a dropped turn; not locked 119/130 real, **17 with a dropped turn**.
This is confounded: a wake locks only when the free beam gives clean, consistent readings, which is itself a sign of
a clear caller. So these numbers do **not** show that the lock hurts or helps. They do show that the "too few
readings" conversations (no lock, factory auto-select) already end in a real request 93% of the time.

### 1.6 Questions the logs cannot answer, and the missing field

- Was the lock on the person or on the TV? Missing: ground truth caller position, and a stored TV direction.
- Which polls in the 1.5 s window were the word: missing per-poll timestamps, azimuths and free-beam energies for each
  wake (only the count and the circular mean are logged).
- Where the 1-2 readings of a "too few" wake pointed: missing the raw azimuths (or their mean) when `n_free` < 3.
- No-lock cause before 04/12: `wake_direction` did not exist.
- Did the TV speak right before or over the word: missing a per-wake TV-audio flag (only the TV on/off state).
- Lock directions in v046 conversations are not distinguished from two-beam ones before 28/11.

### 1.7 Logging defect

`two_beam_summary` of `pi_unlocked` conversations reports a stale `lock_s` and `release`: `TravaFeixe.soltar()` does
not clear `travada_desde`, `soltada_em` or `motivo_soltura`, and `_doa_evento("parada")` reads them. 171 unlocked
P2 conversations show `lock_s` > 0 (the previous lock's duration). The duration numbers above use locked
conversations only.

---

## 2. Point-by-point comparison with the literature

### 2.1 Amazon SIR beam selector (Zhang, Kristjansson, Hilmes, 2019)

Full text read (cdn.amazon.science PDF).
- **Source:** per frame, compute subband SIR of each fixed beam (before the noise canceller), keep the top beams.
  A "simple learning algorithm keeps tracking the beams with strong SIRs" and counts "how often each beam index was
  selected"; beams selected "frequently and constantly" are learned as source locations. The learned set includes
  **all** sources (speech and interference). It is used only as a constraint: the classic SNR selector then picks the
  final beam **among the learned beams**, continuously, for wake word and ASR. Nothing is locked. Per-utterance
  selection is not stated; the selection runs per frame and keeps tracking.
- **Ours:** one circular mean of free-beam azimuths at the wake (>= 3 readings, >= 70% within 30°), then a lock for the
  whole conversation. θL is a target prior built from wake events only, and ee5dd90 uses it as a lock target.
- **Exact difference:** they learn where all sources are and keep choosing per frame among them; we learn where
  callers were and stop choosing. Their counts would also learn the TV (as one more candidate); our θL never learns
  the TV, and no code learns the TV automatically (the one attempt failed).
- **Failure it can cause here:** a lock taken on a short, wrong sample is not corrected until a follow-up window;
  θL used as a lock target (ee5dd90) fixes the beam 39° (median) from where real callers actually were.
- **Covered?** Partly: the 70% rule refuses scattered samples; re-aim exists but fires on 3 polls (see 2.5).
- **Risk: medium-high** (the lock lasts the whole conversation on the MK2).

### 2.2 Echo Show 10 (amazon.science blog)

- **Source:** says noise, multiple talkers and wall reflections can keep beam selection from finding the talker,
  including reflections "from behind the device". Fixes: fuse SSL with computer vision; a customer-set range of
  motion so sounds from outside it are ignored; do not move if SSL sees two very different directions. Parameters
  tuned on thousands of hours.
- **Ours:** a TV sector of ±30° around a configured or learned `tv_azimuth_deg`. On the MK2 it is **null**, so there is
  no exclusion at all. No vision. No "two very different directions -> do nothing" rule except the 70% consistency
  test at the wake (and none in `Reaponta`).
- **Exact difference:** Amazon's exclusion zone is always set (part of setup) and acts on everything; ours is optional,
  unset on the MK2, and (when set) only acts on the wake fallback/retry and the re-aim. Our board sits on the TV rack,
  about 1 m from the TV, next to the soundbar, with the door in the same sector: an exclusion zone would also exclude
  door callers. Reflections: the board is against the rack/wall; the logs cannot show reflections, but the
  unidentified fixed spot at about 230° could be one.
- **Risk: high** while `tv_azimuth_deg` is null (no protection at all); medium after it is set (door collateral).

### 2.3 Amazon media detection (blog)

- **Source:** a network on log filter-bank energies plus inter-mic arrival times; location lets it separate moving
  sources (people) from stationary ones (media). Location adds 8-37% to media recognition (the blog does not say if
  relative). Time window and whether it runs at the wake are not stated.
- **Ours:** a fixed TV direction (unset on the MK2); nothing uses stationarity over time. The listen-beam histogram and
  the near-wake records hold the data to learn a stationary source, but no code does it.
- **Exact difference:** they detect media by behaviour (does not move, has media spectra); we would need the owner to
  run "Learn TV direction" with enough TV audio (failed once with 16 frames).
- **Failure:** TV dialogue at the wake or in a follow-up window looks like a caller in another direction; re-aims
  follow it (9 of 19 TV-on re-aims went to the TV/door sector).
- **Risk: medium-high.**

### 2.4 Sivasankaran, Vincent, Fohr, Interspeech 2018 (keyword-based speaker localization)

Full text read (HAL). Correction to the brief's numbers:
- **Source:** simulated rooms, one microphone pair, one interfering talker at SIR 0 to +10 dB, real ambient noise,
  15 frames of 100 ms (1.5 s, "a typical duration for a wake-up word"). Gross error = estimate more than 5° off.
  GCC-PHAT: **50.6%** gross error (mean 27.8°); CNN without a target identifier: 58.6%. With **oracle** identifiers
  (clean/early/reverberated target spectrum): 14.9-17.9%; oracle masks: 5.6-12%. With identifiers **estimated** from
  the keyword (the realistic case): phoneme spectrum 29.4%, best estimated mask **26.5%**. Final DOA = argmax over
  frames of the per-frame posterior (max pooling beat averaging).
- **Ours:** the 1.5 s window is not restricted to the word. `palavra()` runs at `conectar`, after arbitration (p50
  260 ms, p90 275 ms) plus wake lag (p50 84 ms). So about 0.35 s (about 2 of 9 polls) of the window is after the word:
  the start of the request, or the TV. About 0.5 s is before the word: TV speech right before the word counts. A reading
  counts when the free beam's speech energy is > 0, which XMOS describes as deliberately sensitive (it also catches
  noise). Then a circular mean, not a max.
- **Exact difference:** they use what the keyword sounds like to pick the target's frames; we use every frame with free
  beam energy. With TV speech overlapping or adjacent to the word, the mean mixes both; the 70% rule then refuses
  (scattered: 50 with TV on vs 9 off), or, if the TV dominates the window, locks on the TV consistently.
- **Covered?** Only by the 70% rule. The logs cannot separate word frames from other frames (see 1.6).
- **Risk: medium** (the paper's own realistic case still errs 26-29% at 5°; our 30° tolerance is much looser, so the
  absolute error rate is not comparable).

### 2.5 Locking for the request vs per-utterance selection

- **Sources:** none of them fixes a beam for a whole request. Amazon selects per frame/utterance (SIR paper, Show 10).
  The formatBCE ESPHome lock (our origin) holds one sample until the command capture ends.
- **Ours (MK2):** whole conversation in two-beam mode, ceiling 90 s re-armed per caller turn (max seen 136 s); re-aim
  only between her answer and the next caller speech, on 3 of 4 polls within ±20°, at least 30° from beam A.
- **Exact difference:** our lock persists through her reply and through follow-ups; correction relies on a 0.5 s rule
  in the window where the caller is usually silent.
- **Failure:** a person walking, a second person answering, or the TV in the follow-up window. Measured: 31 re-aims,
  only 8 followed by a turn on the new beam; 9 of 19 TV-on re-aims went to the TV/door sector.
- **Risk: high** for the re-aim as it is; medium for the lock duration itself (median 10 s, so most locks are short).

### 2.6 Other differences found in the code

| Topic | What happens | Risk |
|---|---|---|
| Elevation | Beam A elevation always 0; caller on the sofa vs board height not used. TV elevation only with a stored TV (none). | low |
| XVF auto-select on the other channel | While locked, channel 1 = `7 0` and channel 0 = `6 0` (both on beam A; confirmed by read-back, failed once). Not locked: factory auto-select on both, which still switches source about every 3 s of speech (house notes). | low |
| Idle fixed beams | At idle both fixed beams are ON at θL. So at the wake the focused beams and `processed_deg` show θL, not the caller; only the free beam is independent. Any rule that reads the focused beams at the wake reads θL. | medium |
| AEC | The lock changes beamformer output, not the AEC reference; channel switching (`6 0`/`8 0`, `7 0`/`7 3`) during her reply could cause a step in the AEC output. Logs (`eco_rms_db`) were not split by lock in this work. | unknown |
| Person walks | Lock stays until a follow-up window shows 3 consistent polls elsewhere; within a turn there is no correction. | medium |
| Two people | Second person answering in a follow-up: re-aim covers it only if they start talking in the window with 3 clean polls before `fala_comecou` closes the window. | medium |
| Music playing | Free beam energy > 0 from the speakers too; with `no_follow_up_while_music` follow-ups stop; the wake rule has no music exclusion. Not measured. | medium |
| No `tv_azimuth_deg` | MK2 today: no TV beam, no TV exclusion anywhere, 2b23615 inert. | high |
| Rule docstring | `doa.py` docstring describes the old source and NaN rule. | low (docs) |
| `lock_s` in unlocked conversations | Stale values (section 1.7). | low (metrics) |

---

## 3. Recommendations

### (a) Proposed re-aim/release when >= 3 consistent readings during the request point elsewhere, outside the TV sector

`Reaponta` is already this rule, applied in the follow-up window. Its real record on the MK2: 31 firings, 29 on the
minimum 3 polls, 9 of 19 TV-on firings toward the TV/door sector, 8 of 31 followed by a turn on the new beam.
Extending the same rule into the request would add more firings of the same quality. Recommendation:

1. **Do not add it while `tv_azimuth_deg` is null on the MK2.** "Outside the TV sector" does nothing without a stored
   direction. First make "Learn TV direction" succeed (it needs 40 frames; it got 16), or type the value.
2. When added, prefer **release** (back to factory auto-select) over **re-aim** to a new 0.5 s direction: release
   falls back to the behaviour that already gives 91-93% real requests; a re-aim can move the lock onto the TV.
3. Require more evidence than 3 polls: for example 5+ polls over >= 1 s within ±20°, and only while the Pi's speech
   detector says the caller is speaking.
4. Accept that a stored TV sector of ±30° around about 105° also covers the door (about 120°): callers at the door
   will never re-aim there. That is the house's geometry; state it to the owner.
5. Before shipping, log per-poll azimuth and free-beam energy for the wake window and any re-aim window
   (numbers only), so the next review can separate word frames from TV frames.

### (b) Already on this branch

- **ee5dd90 (fallback to θL when < 3 readings): do not ship as is.** The data says θL is a poor proxy for the caller:
  locked callers were a median 39° from the logged θL, 56% over 30°, 28% over 60°. The fallback would fire on about
  46% of wakes (159 of 343 in P2; 87 with θL known at the time), and on the MK2 a lock lasts the whole conversation.
  The conversations it would change already end in a real request 93% of the time without a lock. Its benefit is
  unproven and its error rate is measurable. If the owner wants it, gate it on θL quality (for example: the share of
  the 7-day samples within ±30° of θL >= 70%; today it is about 50%) and make it a release-early lock, not a
  whole-conversation one. Alternative worth measuring instead: why the free beam gives < 3 energy-positive polls on
  46% of words (a 2.0 s window only rescues 25 of 159; the poll rate is about 6 Hz, not 8 Hz).
- **2b23615 (no fallback toward the TV): correct but inert on the MK2** (`tv_azimuth_deg` null). It needs no change;
  it starts to matter only once a TV direction is stored. Note that θL (155-185°) is far from the TV proxy (105°), so
  even with a stored TV direction it would not have fired in this period.
- **Fix the stale `lock_s`/`release` in `pi_unlocked` summaries** (clear `travada_desde`, `soltada_em`,
  `motivo_soltura` when a new conversation starts without a lock) so that lock-duration metrics are trustworthy.
- **Update the `doa.py` docstring** (source is the free beam with `SPENERGY[2] > 0`; two-beam mode locks for the whole
  conversation).

---

## Sources

- Zhang, Kristjansson, Hilmes, "SIR Beam Selector for Amazon Echo Devices Audio Front-End", 2019:
  https://www.amazon.science/publications/sir-beam-selector-for-amazon-echo-devices-audio-front-end
  (PDF: https://cdn.amazon.science/da/c2/71f5f9fa49f585a4616e49d52749/sir-beam-selector-for-amazon-echo-devices-audio-front-end.pdf)
- "The science behind Echo Show 10": https://www.amazon.science/blog/the-science-behind-echo-show-10
- "How Alexa is learning to ignore TV, radio, and other media players":
  https://www.amazon.science/blog/how-alexa-is-learning-to-ignore-tv-radio-and-other-media-players
- Sivasankaran, Vincent, Fohr, "Keyword based speaker localization: localizing a target speaker in a multi-speaker
  environment", Interspeech 2018, pp. 2703-2707, DOI 10.21437/Interspeech.2018-1526: https://hal.science/hal-01817519
- House: `docs/research/2026-11-17-xvf3800-beam-lock.md`, the three specs named in the brief,
  `/config/docs/research/research_notes/2026-11-29-anchor-gate/beam-investigation.md`, memory
  `reference_xvf_mk2_geometria`.
