# Voice turns and voice identity

Status: v0.5.0 (branch `feat/turn-arbiter-identity`). Last change: 15/12/2026.
Spec: `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md`.
Plan and all measurements: `docs/superpowers/plans/2026-12-14-turn-arbiter-voice-identity.md` (Progress log).

## Names

| Name | Meaning |
|---|---|
| Wake word | "Friday" or "Sexta-feira". It opens a conversation. |
| Wake word threshold | The score that the wake word model must reach on the Pi. One value for each word on each satellite. |
| Verifier (WakeSense) | The second check of the wake word on the Pi. The voice learning program trains it. |
| Turn | One request of a person, from its start to its end. |
| Grace | The time after the wake word when the system waits for the request to start. |
| Turn arbiter | The VM part that decides the end of a turn. |
| Speaker gate | The VM part that compares speech with the voice profiles. It removes TV speech. |
| Profile | The voice vector of one person or of one learned voice. |
| Gate threshold | The score that speech must reach against a profile. One value for each satellite. |
| Guided enrolment | The voice learning program. The person speaks when the satellite tells them to. |
| AutoVoice Learning | All automatic learning of voices: profile growth and learned voices (owner name, 15/12). |
| Learned voice | A profile that the system makes from an unknown voice, with no guided enrolment. |
| Quiet room | The room report shows floor ≤ −50 dBFS, no music, off-beam energy below the TV level. |

## 1. End of turn

**Done.** The Pi proposes an end. The turn arbiter on the VM decides.

1. The Pi detects speech with Silero VAD 6.2.
2. After a pause of 0.5 s, the Pi sends `end_candidate` to the VM.
3. The arbiter sends the turn audio to the end-of-turn model (LiveKit v1-mini) one time for each pause.
4. If the probability is 0.3074 or more, the turn ends.
5. If not, the turn ends when the pause is 1.2 s (guardrail).

Other rules:

- **Grace: 3.0 s** (owner, 15/12). After the wake word, the system waits 3.0 s for the request to start.
  - Speech counts only from the wake word end + 0.3 s. Two speech frames (160 ms) start the request.
  - If no request starts in 3.0 s, the turn ends as an empty wake.
  - During the grace, the Pi silence limit is 3.0 s. After the request starts, it is 2.0 s again.
  - Reason: a person can pause 2.4 s after "Friday" (dialogue 104). 5 s was rejected as premature (owner, 15/12).
- **Green button (MK1):** the turn ends at once. The conversation stays open.
- **Fallback:** if the VM does not answer in 1.0 s after the connection, the Pi uses the old 0.8 s pause.
- **Switch:** write `off` in `/srv/friday/state/turn-model-mode` to stop the model. The turn then ends after 0.8 s of pause.

Results (replay): "Friday" + pause in one turn 31/36 (before: 1/36). Dialogues split 5/40, p90 end delay 1.41 s.

## 2. Wake word threshold (Pi)

**Done** (Task 11b, v0.5.0; owner decisions of 14/12 and 15/12). The system selects the threshold. A person can lock it.

1. **Done.** The verifier entry is fixed at 0.2. The voice learning does not write it.
2. **Done.** After a voice learning, the Pi sends the new verifier to the VM. The Pi does not wait.
3. **Done.** At night (01:00–05:59), the VM scores the ambient audio of that satellite with this verifier.
   The nightly feature cache (`friday-wwt-featcache`, 30 days) gives the audio features.
4. **Done.** The VM transcribes ±7 s around each fire with the local Whisper **medium**. It gives no prompt and no
   hotwords (owner, 15/12). With the wake words given in advance, Whisper wrote "Sexta-feira" over TV and silence.
5. **Done.** A fire with a wake word in the transcript is a real call. The VM removes it from the count.
   The word list is the list of the 14/12 analysis. Nobody adds sound-alike forms by hand.
6. **Done.** The VM counts the other fires per hour, for each threshold. It keeps the result.
7. **Done.** At the next voice learning, the Pi selects the lowest threshold with **0.03 fires per hour or less**
   (owner, 15/12). It does not select a value above the value in use, unless that value is above the limit too.
   No threshold under the limit: 0.7. There is no other limit on the result (owner, 15/12).

Conditions:

- The VM needs **34 h of ambient or more**. With less, the threshold does not change.
- Transcripts stay in a cache on the VM. The first run on a satellite is long (MK2: 83 min). The next runs transcribe
  only new fires. A run continues on the next night if the night ends first.
- **Manual threshold:** a value set by hand in Home Assistant gets a mark. The process does not change it.
  To release it, set the same field to 0 ("automatic"). The help text under the field tells this (owner, 15/12).
- At the v0.5.0 migration, existing thresholds count as automatic. The MK2 0.2 is not locked.
- **Notices** (push; Telegram with Task 14): the process changed a threshold (old, new, measured rate); once when
  there is less than 34 h of ambient. No notice when the value does not change (owner, 15/12).

Measured on 15/12:

- Owner's labelled clips of 14/12: Whisper medium found the wake word in 58 of 75 calls.
  It kept all 31 TV and no-word clips as no-word.
- MK2, 323 h: no threshold is at 0.03 per hour or less. The rule gives **0.7** (0.071 per hour).
  Most counted fires are calls that Whisper did not write as the wake word. **Open for the owner** before release.

Known limit: the rule sees false fires. It does not see missed calls of people with no enrolment.
The approval criteria of the voice learning program cover that part.

## 3. Speaker gate (VM)

**Done.** ECAPA-TDNN (SpeechBrain `spkrec-ecapa-voxceleb`, ONNX) replaces CAM++.

- Windows of 3 s every 1.5 s. Score = cosine against the best profile.
- **Gate threshold 0.25.** Fitted at the 95th percentile of TV-only windows of 04/12. Limits 0.15–0.60.
- Owner speech barred: ECAPA 14.5 %, CAM++ 19.5 %.
- First start of v0.5.0:
  1. The agent copies the speaker gate folder to `speaker-gate-backup-campp-YYYYMMDD` and checks each file (size + SHA-256).
  2. If the copy fails, the gate stays on CAM++.
  3. The agent enrols all profiles again with ECAPA. Profile growth starts at zero.
- The model comes from the vault (`server/models/ecapa_voxceleb.onnx`).
- Rollback: see `docs/release-notes/v0.5.0.md` (House side).

**Planned:**

- **Enrolment uses speech only.** A window enters the profile only if 50 % or more of it is speech (VAD).
  Reason: 136 of 213 enrolment windows had less than 50 % speech.
  - The rule is in the code, but it is off. The RMS rule (−45 dBFS) stays.
  - Reason (test, 15/12): Silero VAD did not do better. Whole-window reject and speech-only joining let more TV through (9/43 against 3/43, other session). Owner speech barred did not go down.
  - The fallback to the attempt files (no usable natural file) uses the same rule. In the test, no person went to the fallback.
  - A quality gate was also tested (15/12): Silero speech fraction, signal-to-noise ratio, overlapped speech (pyannote).
    The cuts were selected on one session and tested on the other. No cut did better than the RMS rule. The RMS rule stays.
  - The enrolment files have almost no overlapped speech (4 of about 400 windows). They cannot show the value of the overlap check.
- **Automatic gate threshold.** When the set of profiles changes, the VM calculates the threshold again that night.
  - It uses the TV windows of the room calibration against all current profiles.
  - Reason: each new profile gives the TV one more chance to match.
  - If the new threshold bars the owner's speech above a limit, the VM sends a notice. It does not apply the threshold.
  - **Limit** (owner, 15/12): the owner barred rate may rise by 5 points or less.
    The VM measures it with leave-one-file-out over the enrolment files.
    The reference is the value that the VM stores at the ECAPA migration. Reason: the guided test set is not in production.
    At the migration point this value is about 35 %, so the limit is about 40 % (ECAPA threshold about 0.30).
  - **Done (15/12):** each calibration keeps the ECAPA vectors of its TV windows in `calibration/<satellite>/<date>.json`. It keeps no audio. The VM keeps the last 10.
  - Planned: the recompute. The limit is decided (above).
- One threshold for each satellite, not one for each person. Reason: with little data, one shared value is more stable.

## 4. AutoVoice Learning

### 4.1 Profile growth (people with guided enrolment)

**Done** (owner, 15/12). The enrolment is a strong anchor.

- Profile = normalise(200 × enrolment + Σ wᵢ × windowᵢ).
- A window teaches the profile only if its score ≥ gate threshold + 0.05.
- Weight wᵢ = clip((score − threshold − 0.05) / 0.10, 0.1, 1). A window with a larger margin teaches more.
- Safety: the profile stays at cosine ≥ 0.95 from the enrolment. The VM skips a window that breaks this limit.
  It does not make the window smaller. A window nearer to the enrolment can still teach the profile.
- Only people with guided enrolment grow. A learned voice does not grow (4.2).
- After the ECAPA migration, growth starts at zero. Growth of the old rule is not used.

Why: the old rule (running mean) moved the profile to the room sound. Then the TV matched more.

| Rule | TV accepted, other session | Owner barred | TV accepted, same session |
|---|---|---|---|
| No learning | 3/43 · 3/80 | 15/71 · 15/129 | 3/80 · 3/43 |
| Old rule | 6/43 · 3/80 | 10/71 · 14/129 | 9/80 · 11/43 |
| Anchor 200 | 3/43 · 3/80 | 12/71 · 14/129 | 4/80 · 4/43 |

Rejected, because they failed out of sample (15/12): TV direction removal, noise augmentation, AS-norm with TV windows only.

Limit: the margin is zero TV windows. All data is from one room on one day, with the TV on.

### 4.2 Learned voices

**Planned** (Task 13).

1. The VM collects windows of turns that match no profile. Conditions:
   - wake word or green button opened the conversation;
   - one voice in the turn;
   - not cancelled;
   - quiet room during all of the turn.
2. Each night, the VM groups the windows (cosine, average linkage, cut at the gate threshold).
3. A group with 6 windows or more, from 3 conversations or more, on 2 days or more, becomes a profile `voz_N`.
4. Each night, the VM makes the profile again from all its quiet-room windows of the last 30 days.
   A learned voice does not learn from everyday turns. Reason: it has a weak anchor (about 6 windows).
5. When a person does the guided enrolment, a matching learned voice (cosine ≥ threshold + 0.1) joins that person.
6. A learned voice with no match for 30 days is deleted. Windows older than 30 days are deleted. The system keeps no audio.

**TV protection (required before Task 13 ships).** In a test, the TV made groups of 11 to 69 windows.
Only the "2 days" rule stopped them. The room level does not detect the TV. Task 13 must add a TV guard.

Evidence: a profile from 6 clean windows does not fail with the TV on. It bars about 4 points more owner speech than a full enrolment.

### 4.3 Notices (push and Telegram)

| Kind | When | Status |
|---|---|---|
| `voice_learned` | A new learned voice | Planned (Tasks 13–14) |
| `voice_merged` | A learned voice joins a person | Planned (Tasks 13–14) |
| `voice_pending` | A group has ≥ 4 of 6 windows or ≥ 2 of 3 conversations and does not grow for 7 days. One notice. It sends again only after the group grows. | Planned (owner, 15/12) |
| `profiles_changed` | The set of enrolled people changes | Done (push). Telegram planned. |
| `voice_process_stale` | A nightly voice process wrote no decision for 3 days (4.4) | Done (push). Telegram planned. |
| Profile changed much | — | Not planned now (owner, 15/12) |

### 4.4 Decision log

**Done** (owner, 15/12). No automatic voice process can stop with nobody seeing it.

- The VM writes each automatic voice decision as one line in `/srv/friday/state/voice-decisions/decisions.ndjson`.
- Each line has the time, the process, the satellite, the old and the new value, the measures, "applied" and the reason.
- The line has numbers and short texts only. It has no audio, no transcripts and no voice vectors. The code refuses them.
- Processes now in the log:
  - `enrolment`: each time the voices of a satellite change.
  - `profile_growth`: one line each day for each satellite (number of windows learned, lowest cosine to the enrolment).
  - `gate_threshold`: each calibration, applied or refused.
- Planned: `gate_threshold` for the nightly recompute, `learned_voice` (Task 13), `wake_threshold` (Task 11b).
- **Watchdog.** If a nightly process writes no line for **3 days**, the VM sends one notice `voice_process_stale`.
  It sends again only after the process writes a new line. Reason: one missed night is normal (restart, update). Three are a stopped process.
  Today only `profile_growth` is nightly. The other processes join when they run each night.
- The daily essentials copy includes the log.

## 5. How the two thresholds interact

- The wake word threshold (Pi) and the gate threshold (VM) are independent. One does not change the other.
- AutoVoice Learning changes profiles. It does not change the wake word threshold.
- A lower wake word threshold opens more conversations with the TV. The TV guard of 4.2 stops these from becoming learned voices.

## 6. Open items

- Test of AutoVoice Learning with the owner's voice over all MK2 history (5 runs). After v0.5.0.
- Reverberation (C50) is not measured. The Brouhaha model needs an access token from the owner.
- AS-norm with a real external cohort (VoxCeleb) is not tested.
