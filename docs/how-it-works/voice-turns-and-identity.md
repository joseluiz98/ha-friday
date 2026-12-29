# Voice turns and voice identity

Status: v0.6.0 (branches `fix/speech-detector-noise`, `fix/model-fault-and-player-link` and
`fix/xvf-usb-capture-diagnostics`). Last change: 29/12/2026.
Code: `voice_gateway/turn_session.py`, `voice_gateway/voice_gate.py`, `agents/server/friday_server_agent/speaker_gate.py`,
`agents/server/friday_server_agent/learned_voices.py`, `agents/server/friday_server_agent/wake_rates.py`,
`satellite/program/limiar_diario.py`, `satellite/program/friday_satelite.py` (`_limiar_diario_passo`),
`satellite/program/speech_front.py`, `voice_gateway/cut_request.py`, `voice_gateway/brain_wait.py`.
Spec: `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md`; the caller message is in `docs/superpowers/specs/2026-12-22-doa-word-window-design.md`.
Plan and all measurements: `docs/superpowers/plans/2026-12-14-turn-arbiter-voice-identity.md` (Progress log);
noise, cut requests and the wait: `docs/superpowers/plans/2026-12-28-speech-in-a-noisy-room.md`.

## Names

| Name | Meaning |
|---|---|
| Wake word | "Friday" or "Sexta-feira". It opens a conversation. |
| Wake word threshold | The score that the wake word model must reach on the Pi. One value for each word on each satellite and microphone ([voice sets](satellite-hardware.md#9-a-change-of-microphone-while-the-satellite-is-on)). |
| Verifier (WakeSense) | The second check of the wake word on the Pi. The voice learning program makes it. |
| Turn | One request of a person, from its start to its end. |
| Follow-up turn | A turn after the first one of the same conversation. |
| Grace | The time after the wake word when the system waits for the request to start. |
| Turn arbiter | The VM part that decides the end of a turn. |
| VoiceAnchor | The VM part that compares speech with the voice profiles and with the conversation anchor. It removes TV speech. Old names: speaker gate, VoiceGate (owner, 16/12). |
| Fail open | VoiceAnchor gets no score in time. It sends the audio of that turn to the assistant without a check. |
| Profile | The voice vector of one person or of one learned voice. |
| Gate threshold | The score that speech must reach against a profile. One value for each satellite. |
| Guided enrolment | The voice learning program. The person speaks when the satellite tells them to. |
| AutoVoice Learning | All automatic learning of voices: profile growth and learned voices (owner name, 15/12). |
| Learned voice | A profile that the system makes from an unknown voice, with no guided enrolment. |
| Noisy room | At the wake word, the noise floor of the satellite is −45 dBFS or higher, for example with a fan. |
| Cut request | A request that closed before its end (§1.2). |
| Quiet room | The room report of the turn shows a floor of −50 dBFS or lower, and no music. A turn with no report is not quiet. The off-beam energy is not used yet (§8, item 1). During a beam lock the floor has its own rule ([direction §2.1](direction-of-arrival.md#21-room-floor-during-a-lock)). |
| Conversation anchor | Old name: conversation reference (owner, 16/12). The code says `reference`. The mean voice vector of the first turn of a conversation. A follow-up window that matches it passes the gate. It does not make the caller (§3.2). |
| Caller | The enrolled person that the first turn of the conversation identified (§3.2). The satellite releases the beam for this person only. |
| Identity | The person behind one or more enrolments. Two enrolments of one person are one identity (§3.2). |

## 1. End of turn

**Done.** The Pi proposes an end. The turn arbiter on the VM decides.

1. The Pi detects speech with Silero VAD 6.2.
2. After a pause of 0.5 s, the Pi sends `end_candidate` to the VM.
3. The arbiter sends the turn audio to the end-of-turn model (LiveKit v1-mini) one time for each pause.
4. If the probability reaches the Portuguese threshold of the model library (`livekit-local-inference` 0.3.2), the turn ends.
   If the library gives no threshold, the code uses 0.3074.
5. If not, the turn ends when the pause is 1.2 s (guardrail).

Other rules:

- **Grace: 3.0 s** (owner, 15/12). After the wake word, the system waits 3.0 s for the request to start.
  - Speech counts only from the wake word end + 0.3 s. Two speech frames (160 ms) start the request.
  - If no request starts in 3.0 s, the turn ends as an empty wake. An empty wake does not count as the first request.
    This is also true when the Pi reaches its silence limit just before the 3.0 s.
  - During the grace, the Pi silence limit is 3.0 s. After the request starts, it is 2.0 s again.
  - The grace also applies when the Pi hears no speech at the moment of the connection. The Pi sends only the start of the turn.
    The speech detector does not always take the word alone as speech.
    Before 26/12, the Pi also sent the stop, and the turn ended with the word alone.
    MK2, 18/12 to 26/12: this occurred in 12 of 215 conversations. In 6 of them she gave no answer.
  - Reason: a person can pause 2.4 s after "Friday" (dialogue 104). 5 s was rejected as premature (owner, 15/12).
- **Green button (MK1 only; the MK2 has no buttons):** while the caller speaks, the VM ends the turn at once (`green`). The conversation stays open.
- **Fallback:** if the VM does not answer the turn protocol in 1.0 s after the connection, the Pi ends turns by itself.
  It then uses the end-of-speech pause ([setting](../satellite-settings.md#end-of-speech-pause-end_of_speech_pause-pi-key-end_of_speech_pause_s)) for the rest of the conversation.
  While it waits, it holds a pause up to 2.0 s, so a breath after "Friday" does not end the turn.
- **Switch:** write `off` in `/srv/friday/state/turn-model-mode` on the VM to stop the model. The VM reads it at the start of each conversation.
  With `off`, the turn ends after 0.8 s of pause. A missing file counts as `on`.
- **Cut answer:** the wake word or the green button cuts her answer and keeps the conversation open, also while music plays.
- **House command:** a turn with only house commands (light, TV, music, volume) closes the conversation when she stops.
  If a command failed, the conversation stays open, so the person can answer (owner, 29/12).
  This applies also while music plays on this satellite. Other answers with music still close the conversation.
- **Reminder:** the conversation of a reminder closes when she completes it. Without that mark, it closes after 8 s of silence.
- **Answer of the brain:** it waits while a person speaks. It waits 8 s at most, because TV talk can keep a turn open.
  The sentences during the work of the brain are in §1.3.
- The messages between the Pi and the VM are in [protocol.md, Turn protocol](../protocol.md#turn-protocol-satellite-and-voice-gateway-rtvi-messages).

Results (replay): "Friday" + pause in one turn 31/36 (before: 1/36). Dialogues split 5/40, p90 end delay 1.41 s.

### 1.1 What the speech detector hears

**Done.** The speech detector of the Pi keeps a memory of the sound before each moment. The satellite keeps that memory correct.

- **Start:** a conversation opens while the person speaks. The detector first hears the 1.28 s before that moment.
  Before 28/12, it started with no sound, and it could miss the complete request.
- **After each answer of hers,** the detector starts again with the last 0.64 s. Her voice and a long noise do not stay in the memory.
- **Noisy room:** the detector hears the sound after a noise filter (WebRTC noise suppressor, level 2).
  - Reason: the noise suppression of the XVF3800 does not reach the channel that the satellite uses to listen.
  - The filter applies to the detector only. The wake word, the recordings and the assistant hear the sound with no filter.
  - The satellite decides at the wake word, for the complete conversation. There is no setting.
- If the filter library does not load, the detector hears the sound with no filter. The log tells it (§6).

MK2, 18/12 to 27/12, replay of 120 conversations with a clear request. The table shows how many requests the detector missed.

| Sound | Before | Now |
|---|---|---|
| The recorded sound, quiet room | 0 | 0 |
| With added noise, the same level as two fans on 27/12 | 25 | 6 |
| With the added sound of one real fan | 16 | 3 |

Limits:

- The noise was added to the recordings. The result with people who speak near a real fan is not measured.
- The filter does not remove speech from a TV.
- The check of the voice at the wake word does not use the filter (§8, item 5).

### 1.2 Cut request

**Done** (owner, 28/12). A request that arrives cut in the middle runs nothing. She asks for the missing part.

A request is cut when the two signs are true:

1. The turn ended, and the satellite detected no speech after the wake word.
2. The text of the request is empty, or it ends with a word that needs another word (for example "do" or "na").

- The text alone is not enough. From 03/11 to 27/12, 28 requests with an action ended with such a word, and 27 actions were correct.
- A question to the brain and a tool that only reads still run.
- If the person says more before the call of the tool, that is a new turn. The rule then looks at the new turn only.
- The conversation stays open after her question, also with "no follow-up after home commands".

### 1.3 Sentences while the brain works

**Done** (owner, 28/12). On a satellite, she says a short sentence 5 s after a request to the brain, and another one after 30 s.

- Reason: a request to the brain has a median of 24 s (261 turns). The light tells it only to a person who looks at it.
- The sentences are fixed and have her voice. The gateway makes the audio one time for each voice and speed, then keeps it.
- She does not say the first sentence if she spoke less than 4 s before.
- She does not speak over a person. She waits, and she says nothing if the answer comes first.
- The sentence is not an answer. The satellite keeps the light of the wait, and it keeps the microphone closed until the answer.
  Thus music does not close the conversation, and the record of the conversation has one line for the request and its answer.
- **Music during the wait** (owner, 28/12): after the first sentence, the music on the satellite goes back to its level.
  - Reason: nobody speaks, and the microphone is closed. A low music for up to 90 s has no use.
  - It goes low again for the second sentence, and for the answer. It goes low about 1 s before the answer starts.
  - The wake word works as it does with music at any other time.
- To complete the request during the wait, the person says the wake word. This is the same as before, but it starts at 5 s, not at 8 s.
- Two requests at the same time have one sentence.
- A satellite of an older release gets no sentence, because it takes the sentence as the answer.
- She says no sentence in a conversation that she opened, for example a reminder.
- There is no sentence with do not disturb, in a whispered conversation, or when the answer goes to Telegram.

## 2. Wake word threshold (Pi)

**Done** (Task 11b, v0.5.0; owner decisions of 14/12 and 15/12; morning step 19/12). The system selects the threshold. A person can lock it.
The process is active in v0.5.0 (owner, 15/12).

1. **Done.** The verifier entry is fixed at 0.2. The voice learning does not write it.
2. **Done.** The Pi sends its verifier to the VM after a voice learning. It also sends it each morning
   when the VM has no verifier or has the result of another verifier (step 7). The Pi does not wait.
   The upload replaces the old verifier of that satellite and word, and removes the old result.
   The VM result carries the SHA-256 of the verifier that it measured. The Pi compares it with the installed file.
3. **Done.** Each night (01:00–05:59), the VM scores the ambient audio of that satellite with this verifier, once.
   The nightly feature cache (`friday-wwt-featcache`, 30 days) gives the audio features.
4. **Done. Judge** (owner, 15/12). For each fire, the local Whisper **medium** encodes −1.5 s to +0.5 s around the fire.
   The decoder gives the sum of the log-probabilities of the spoken forms of the word ("Friday", " Friday"), with no
   prompt. A fire at or above the cut of the word is a call. The VM writes no text.
   - Cut for "Friday": **−8.41**. Chosen on the owner's labelled clips of 14/12 (75 calls, 31 TV or no-word).
     Leave-one-out: 72/75 calls kept, 30/31 TV rejected. On the whole set: 70/75 and 31/31.
   - "Sexta-feira" has no labelled clips. Its score is kept, but it has no cut. The rule does not run for that word:
     the threshold stays, and the VM sends one notice (owner, 15/12).
5. **Done.** The VM counts, for each threshold, the fires per hour that are not calls, and the calls that still wake.
   The calls are the fires (any threshold) that the judge marks, replayed at entry 0.2.
6. **Done. Rule** (owner, 15/12), on the VM:
   - Start from the lowest threshold of `0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.7`.
   - Go up only while the fires per hour without the word are above **0.03**, and only as far as necessary.
   - **Brake:** do not go above the highest threshold that still wakes **95%** of the calls that the judge found.
     The brake is 95% since 16/12 (owner). It was 90% on 15/12.
   - If the target is above the brake, stop at the brake and send one notice.
     The notice says: the TV fires are above the target, and a higher threshold would lose calls.
   - **Support** (26/12). The VM also measures how firmly the data support the choice.
     It draws the days of audio again, with replacement, 1000 times, as many days as there are.
     It applies the same rule to each draw. The seed is fixed, so the same data give the same result.
     The proposal has `support`: the share of the draws that picks each threshold.
     A draw with no call, or with no threshold, does not count.
     Limit: if all the calls come from one or two days, the support is high with little evidence.
7. **Done.** The Pi applies the threshold of the last result each morning at 06:15, and at a voice learning.
   The Pi always writes the threshold with 2 decimals, the step of the field in Home Assistant (owner, 16/12).
   The new value works at once. At a voice learning, the approval criteria are checked at that threshold.
   - **Certainty of 90%** (26/12). To change the value in use, the data must point clearly to one side of it.
     The Pi adds the support of all thresholds on the side of the proposal (above, or below, the value in use).
     Below **0.90**, it keeps the value. The journal says that the difference is inside the noise of the measure.
     Then there is no "threshold changed" notice. This applies to the morning step and to a voice learning.
     Reason: the rule decides hard on a noisy estimate. One satellite, to 26/12: the brake passed or failed by one call
     (329 calls woken, 328 needed). The threshold went 0.42, 0.40, 0.50 on consecutive mornings.
     With the days drawn again, 0.40 won 42% of the draws and 0.50 won 58%.
     Not used: a wait of 3 nights. Consecutive nights share 29 of their 30 days of data, so the wait adds little evidence.
   - A move far from a bad value still passes. Example: from 0.7, a support split between 0.4 and 0.5 is all below 0.7.
   - With no `support` (an older VM or scoring script), or no value in use, the Pi applies the proposal.
   - The morning step runs from 06:15 to 09:30. It looks at each word that it has not settled today.
     If a conversation or a voice learning is open, it waits and tries again every 30 min until 09:30.
     It checks again just before it applies a value.
   - Manual word: nothing changes. Verifier switched off, or file not readable: nothing changes, and the Pi does not ask the VM.
   - The VM has no verifier for the word: the Pi sends the installed one. The day closes only if the upload works.
   - The result is of another verifier: the Pi sends the installed one again. The next night measures it.
   - The result is of the installed verifier: the Pi applies the value and sends the notice "threshold changed".
   - Three results change nothing: "same value", a move inside the noise, and a reason about the room
     (for example, too little ambient). Then the day closes only if the VM measured the result tonight.
     An older result is tried again in 30 min, so a night pass that ends after 06:15 still applies the same morning.
   - The morning step has no new voice. Its safety is the night brake (step 6).

Result of a voice learning:

- The test of a word uses the patience of that word, as the detector does.
- The spoken result gives a short reason. The journal of the satellite keeps the detail.
- If the Pi cannot save the result, all files go back: verifier, recordings, enrolment and settings.
- The result names each enrolled person who did not teach an approved word. F.R.I.D.A.Y. can stop hearing that person on that word.
- For the first verifier of a word, if there is no name to give, the result says that other users must teach their voice too.
- A restart during a voice learning deletes the recording. If the result was being saved, the previous files come back.
  After the start, the person receives the "not learned" result.

Conditions:

- The VM needs **34 h of ambient or more**. With less, the threshold does not change.
- No call found: the brake cannot be measured, and the threshold does not change.
- Judge scores stay in a cache on the VM, per satellite, with the 30-day audio. The first run on a satellite is long
  (MK2: 84 min for 563 fires). The next runs judge only new fires. A run continues on the next night if the night ends first.
- **Manual threshold:** a value set by hand stops the process for that word. Set it to 0 to release it.
  The rules (what sets the mark, 2 decimals) are in [satellite-settings.md](../satellite-settings.md#wake-word-threshold-wakeword_name_threshold-pi-keys-wake_threshold-and-wake_threshold_manual).
- The MK2 0.2 is not locked at the v0.5.0 migration.
- **Notices** (push and Telegram, §4.3). The brake and "not judged" notices come from the VM and go to both. The notice that a threshold changed, and the one for too little room audio, come from the satellite: push only.
  Notice list:
  - the process changed a threshold (old, new, measured rate). The Pi sends it when it applies a value,
    in the morning step or at a voice learning;
  - once when there is less than 34 h of ambient;
  - `wake_threshold_braked`: once each time the rule stops at the brake.
    It comes again only after a night without the brake.
    It names the satellite: the room the Pi sends with the upload, or the satellite id when the Pi has no room (owner, 16/12);
  - `wake_threshold_not_judged`: once for a word with no validated cut.
  - No notice when the value does not change (owner, 15/12).
- **Decision log:** each night, each satellite and word writes one line (process `wake_threshold`, 4.4).
  The line has the proposed value, the rate, the calls, the calls woken, the support of each threshold and the reason.
  "Applied" stays false on the VM:
  the VM does not apply the value. The Pi applies it in the morning, and its notice tells the owner.

Measured (VM, 15/12):

- Owner's labelled clips of 14/12 (75 calls, 31 TV or no-word). Transcription with Whisper medium found 58/75 calls.
  The judge keeps 72/75 (leave-one-out) and rejects 30/31 TV. The short crop alone found 54–60/75. The live
  conversation log confirms 43/75 calls, and it cannot label fires that did not open a conversation.
- Calls that still wake, labelled calls at entry 0.2: 0.2 → 69/75, 0.3 → 50, 0.4 → 29, 0.5 → 20, 0.6 → 14.
  Second resident (7 calls): 7, 4, 2, 1, 0.
- MK2, 323.2 h, with this judge and rule: the judge found 528 calls.
  - Fires per hour without the word: 0.2 → 0.108, 0.25 → 0.080, 0.3 → 0.077, 0.35 → 0.059, 0.4 → 0.050, 0.5 → 0.025,
    0.6 → 0.016, 0.7 → 0.009.
  - Calls that still wake: 0.2 → 527 (99.8%), 0.25 → 497 (94%), 0.3 → 469 (89%), 0.4 → 403, 0.5 → 345.
  - The target (0.03 per hour) needs 0.5. With the 95% brake (16/12) the brake is 0.2. The rule gives **0.2**
    (0.108 per hour), with the brake notice. With the 90% brake of 15/12 it gave 0.25. Not applied anywhere on 16/12.
  - The calls of the night are fires at 0.2 or more. So the brake measured here is less strict than the labelled clips show.
    0.3 wakes 89% of these calls but 67% of the labelled calls.

Known limit: the judge was chosen on 106 clips of one satellite. The margin between the highest TV clip (−8.89) and the
cut is small.

## 3. VoiceAnchor (VM)

**Done.** ECAPA-TDNN (SpeechBrain `spkrec-ecapa-voxceleb`, ONNX) replaces CAM++.

- Windows of 3 s every 1.5 s. Score = cosine against the best profile.
- **Gate threshold 0.25.** Fitted at the 95th percentile of TV-only windows of 04/12. Limits 0.15–0.60.
- Owner speech barred: ECAPA 14.5 %, CAM++ 19.5 %.
- First start of v0.5.0:
  1. The agent copies the VoiceAnchor folder (`speaker-gate`) to `speaker-gate-backup-campp-YYYYMMDD` and checks each file (size + SHA-256).
  2. If the copy fails, the gate stays on CAM++.
  3. The agent enrols all profiles again with ECAPA. Profile growth starts at zero.
- The model comes from the vault (`server/models/ecapa_voxceleb.onnx`).
- Rollback: see `docs/release-notes/v0.5.0.md` (House side).

How it treats the end of a turn:

1. VoiceAnchor holds the audio of a turn until it has a score.
2. Each window has a limit of 1 s for its score. After the limit, the turn fails open.
3. A new turn can start while the last window of the stopped turn waits for its score. This occurs when the room stays loud.
4. The new turn then waits for that score, for 1 s at most. The new audio stays in order and is not lost.
5. VoiceAnchor sends or drops the stopped turn by its score. Then it opens the new turn.

Which turns it does not drop:

- The first request of the conversation, with or without a known voice.
- The first part of a turn that the wake word or the green button opened. This includes a request that cuts her answer.

How it treats the audio of a follow-up:

- It drops the audio when 6 s have no accepted window.
- If the score of a later window arrives first, it removes nothing from the start.

Each failure of VoiceAnchor and each recovery makes a notice. The server agent sends one notice of each type per hour at most.

Reason: before this rule, a new turn made the stopped turn fail open at once. TV speech could go to the assistant.
MK2, 18/12 to 20/12: 6 turns failed open this way. In the 4 turns checked, the score came 25 to 87 ms later.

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
  - **Done (15/12):** each calibration keeps the ECAPA vectors of its TV windows in `calibration/<satellite>/<YYYYMMDD-HHMMSS>.json`. It keeps no audio. The VM keeps the last 10.
  - Planned: the recompute. The limit is decided (above).
- One threshold for each satellite, not one for each person. Reason: with little data, one shared value is more stable.

### 3.1 Conversation anchor

**Done** (Task 12, v0.5.0). The conversation anchor lets the caller of a conversation continue it. It is useful for a voice that has no profile, for example a visitor.

Without it, the gate drops a follow-up turn that matches no profile.

In this section and in §3.2, "first turn" is the first turn that is not an empty wake.

1. The gateway keeps the vector of each window that the gate scored in the first turn of the conversation.
2. At each follow-up window, the gateway makes the anchor. It is the mean of these vectors, with length 1.
3. The gateway makes the anchor only if all of these conditions are true:
   - the first turn has at least one scored window (this means at least 1.5 s of audio);
   - the Pi has stopped the first turn;
   - the first turn is in a quiet room (Names);
   - the first turn was not cut and restarted by a new turn id.
4. The gateway sends the anchor with each window of a follow-up turn. The server compares the window with the profiles first.
5. If no profile accepts the window, the server compares it with the anchor. The window passes if the score is **0.25** or more. The server uses 0.25 or the gate threshold of the satellite, the higher one.
6. A window that passes by the anchor has the person `conversation`. The turn record shows this name. The profiles do not learn from it.
7. The gateway holds the anchor in memory only. It does not write it. It deletes it when the conversation ends or is cancelled.

Rules for the first turn: a turn that is not in a quiet room never makes an anchor. A TV that starts after "Friday" shows in the report of that turn. The turn is then not a source.

The anchor comes from the first turn of the conversation. The wake word alone never makes one.

- A person with only the anchor (step 5) can continue the conversation. That person does not release the beam (§3.2).
- A second known voice in a follow-up turn reaches the assistant as a turn. Only the beam rule uses the caller.

**How the value 0.25 was chosen** (VM, 16/12, ECAPA, the 04/12 guided set).

- **Second test (16/12, used).** Production makes a anchor only from a quiet first turn. The test made 175 quiet anchors from the owner's enrolment windows (2–3 windows each). At 0.25 they accept 1.0 % of the TV windows (A3 2.2 %, BC 0.4 %). The profiles accept 4.9 % at 0.25. The rule is true at 0.20 also (3.3 %). The value is the gate threshold, 0.25, so the anchor is never looser than the profiles.
- **First test (16/12, replaced).** It used TV-on requests, which production never uses as a source. It gave 0.42. The table and notes below are from this first test. The rule is: on the 123 TV-only windows, the anchor must take no more TV than the profiles take at the gate threshold 0.25.

| | TV accepted, all 123 windows | Session A3 (43 windows) | Session BC (80 windows) |
|---|---|---|---|
| Profiles at 0.25 | 4.9 % (6) | 7.0 % (3) | 3.8 % (3) |
| Reference at 0.42 | 2.3 % | 7.0 % | 1.5 % |
| Reference at 0.36 (smallest value that passes the pooled number alone) | 4.6 % | 12.1 % | 3.2 % |

- 0.42 is the smallest step of 0.01 that passes in the pooled data and in each session.
- The test makes one anchor from each of 40 requests of the owner. It tests each anchor against the TV windows of its own session.
- **No request of the guided set was quiet.** The TV was on, and the floor was −36 to −48 dBFS, so the production rule of step 3 would refuse all of them. The test uses these TV-on requests as a hard case. A anchor that includes the TV sound is nearer to the TV than a quiet one. Quiet anchors (made from the quiet enrolment recordings) accept 0.0–0.2 % of the TV windows at 0.36 and 0.42.
- One anchor can still take much more TV than the average. At 0.425 the worst of the 40 anchors took 37 % of the TV windows of its session. At 0.40 it took 49 % (a short request of one window). The quiet-room rule of step 3 protects against this.
- Cost: at 0.42 the anchor accepts about 40 % of the owner's windows of other requests of the same TV-on session. The profiles accept 85 % at 0.25. The anchor is a support for a caller that has no profile. It does not replace the profiles.
- The test has no data of a visitor, so it does not measure how well the anchor keeps a visitor out.

### 3.2 Identity of the caller

**Done in the code.** The identity tells which enrolled person is the caller. The server uses it to send the `caller_voice`
message. The satellite uses that message to release the beam ([direction §5](direction-of-arrival.md#5-release-when-the-caller-moves)).
The wire format of the message is in [protocol.md, Turn protocol](../protocol.md#turn-protocol-satellite-and-voice-gateway-rtvi-messages).

- **Who is the caller.** The enrolled person of the best window of the first turn. The window must reach the gate threshold of the turn.
  There is no caller in these cases, and then no turn releases the beam:
  - the first turn has no scored window;
  - no enrolled person reaches the gate threshold in it;
  - a new turn id cut the first turn and started it again.
- **When the server sends `caller_voice`.** All of these must be true (owner, 22/12):
  - the turn is a follow-up turn;
  - a window of the turn has the identity of the caller;
  - the score of that window is the gate threshold plus 0.05, or more.
  A match with the conversation anchor or with a learned voice never sends it.
- **Two enrolments of one person** are one identity (owner, 22/12). The scores and what VoiceAnchor accepts do not change.
  - The rule: the two vectors have cosine **0.70** or more (spec 22/12, accepted by the owner). Groups join through a common member.
  - Reason for the value: different people reached 0.57 at most (58 people of a voice corpus).
  - The person keeps the two enrolments on purpose (owner, 22/12). They give a second chance to match.
- **No filter drops another known voice** (owner, 22/12). The identity changes only the beam rule.

Measured (replay of the MK2 records, read only, 22/12):

| Follow-up turns with an identified person | Turns | The name changed | The person changed |
|---|---|---|---|
| Since 08/12 | 141 | 65 | 0 |
| Current voice model only (19/12 to 22/12) | 36 | 19 | 0 |

- The conditions of `caller_voice` were true for 13 of 16 turns of the caller and for 1 of 9 turns of the TV.
  Without the rule for two enrolments, they were true for 8 of the 16.
  The sample is small, and it is the sample that set the rule.

Limit: a TV voice can pass as the caller. A release also needs the direction rule ([direction §5](direction-of-arrival.md#5-release-when-the-caller-moves)).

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
- A new voice learning starts the growth again only for the person who recorded again.

Why: the old rule (running mean) moved the profile to the room sound. Then the TV matched more.

| Rule | TV accepted, other session | Owner barred | TV accepted, same session |
|---|---|---|---|
| No learning | 3/43 · 3/80 | 15/71 · 15/129 | 3/80 · 3/43 |
| Old rule | 6/43 · 3/80 | 10/71 · 14/129 | 9/80 · 11/43 |
| Anchor 200 | 3/43 · 3/80 | 12/71 · 14/129 | 4/80 · 4/43 |

Rejected, because they failed out of sample (15/12): TV direction removal, noise augmentation, AS-norm with TV windows only.

Limit: the margin is zero TV windows. All data is from one room on one day, with the TV on.

### 4.2 Learned voices

**Done** (Task 13, owner 17/12). Code: `agents/server/friday_server_agent/learned_voices.py`.

1. After a conversation, the gateway sends the turns that can teach a new voice. Conditions:
   - the wake word or the green button opened the conversation;
   - the conversation was not cancelled, and her answer was not cut by a new wake word in 2 s;
   - the turn is in a quiet room (Names);
   - no window of the turn was accepted by an enrolled person.
   A turn is 15 s or shorter (the gateway cuts it). The gateway sends at most 6 turns of one conversation.
2. The VM makes the window vectors and deletes the audio. It keeps a turn only if:
   - the turn has one voice: each pair of its windows has cosine ≥ the gate threshold;
   - no window matches an enrolled profile at cosine **0.35** or more (owner, 17/12). That speech is a known person.
     It grows the profile of that person (4.1). It never makes a new voice.
3. Each night (01:00–05:59) the VM groups the windows of the last 30 days (cosine, average linkage, cut at the gate threshold).
4. A group with 6 windows or more, from 3 conversations or more, on 2 days or more, becomes a profile `voz_N`.
   A group whose centre matches an enrolled profile at 0.35 or more never becomes `voz_N`.
   The numbers of the names are not used again.
5. Each night the VM makes the profile again from its group. A learned voice does not learn from everyday turns.
   Growth of learned voices is deferred: see [learned-voice-growth.md](../evolution/learned-voice-growth.md).
6. **Learned-voice threshold 0.40** (owner, 17/12). The gate accepts a window as `voz_N` only at cosine 0.40 or more.
   The gate threshold of the enrolled profiles (0.25) and the conversation anchor (0.25) do not change.
   Reason (far-field test, 17/12): at 0.40 a learned voice accepts its own speaker 89–99 % (also with TV at 5 dB SNR).
   It accepts 11 % of other speakers and 1.6 % of TV windows. At 0.25: 83 % of other speakers and 26 % of TV windows.
7. When a person does the guided enrolment, a matching learned voice joins that person.
   The limit is the gate threshold + 0.1, and 0.35 at most.
   The VM deletes the learned profile and the windows that match the person at 0.35 or more.
8. A learned voice with no match for 30 days is deleted. Windows older than 30 days are deleted. The system keeps no audio.
9. Command to list or delete: `python -m friday_server_agent.speaker_gate learned-voices list <sat>` and
   `... learned-voices forget <sat> voz_N`.
   `forget` deletes the voice and its windows. New conversations can teach the voice again.

**TV.** There is no TV guard other than the rules of step 1 and step 2 (owner, 17/12). Evidence (MK2, 21/11–15/12):

- 225 of 643 wake word activations had no wake word (local Whisper judge). 68 of them passed the rules of step 1 and 2.
- The "TV profile" of the test was the owner. 44 of the 68 clips match his profile at cosine 0.25 or more (27 at 0.40 or more).
  35 of the 68 had a logged answer in the 10 s after the activation. No clip matches the voice of F.R.I.D.A.Y. at 0.40 or more.
- About a quarter of the clips match nobody. They can be TV, a person without enrolment or a visitor.
- Rule 2 (0.35) stops the owner's own speech from becoming `voz_N`.
- Recheck after one week of quiet-room turns on the alpha (real turn audio, not room recordings).

### 4.3 Notices (push and Telegram)

| Kind | When | Status |
|---|---|---|
| `voice_learned` | A new learned voice ("Aprendi uma voz nova em Living Room (voz 2): 6 trechos em 3 conversas, de 12/12 a 14/12.") | Done (push and Telegram) |
| `voice_merged` | A learned voice joins a person ("A voz que eu chamava de voz 2 é de Ana; juntei as duas.") | Done (push and Telegram) |
| `voice_pending` | A group has ≥ 4 of 6 windows or ≥ 2 of 3 conversations and does not grow for 7 days. A group that a learned voice already covers gives no notice. One notice. It sends again only after the group grows. | Done (push and Telegram) |
| `profiles_changed` | The set of enrolled people of a satellite changes. The notice names the room. | Done (push and Telegram) |
| `voice_process_stale` | A nightly voice process wrote no decision for 3 days (4.4) | Done (push and Telegram) |
| `threshold_calibrated` / `calibration_refused` | A voice calibration set a new gate threshold / was refused (the notice names the satellite by its room; with no room, by the name the owner gave the device in Home Assistant; with neither, by its id) | Done (push and Telegram) |
| `wake_threshold_changed` / `wake_threshold_no_room_audio` | Wake word threshold changed / less than 34 h of ambient (§2) | Done (push only: the satellite sends them to Home Assistant, not through the VM) |
| `wake_threshold_braked` / `wake_threshold_not_judged` | The rule stopped at the brake / a word has no validated cut (§2) | Done (push and Telegram, owner 15/12) |
| Profile changed much | — | Not planned now (owner, 15/12) |

**How a notice reaches Telegram.**

- The VM writes the notice to its outbox. Home Assistant gets it as `friday_notice` and sends the push.
- When the push has gone out, the server agent sends the same sentence to the bot (`POST /owner_alert`, with the same
  token as `/announce`). The bot sends it on Telegram with the sender of the satellite alerts. If that fails, a turn of
  the brain sends it.
- Telegram is extra. If it fails, the agent writes one log line (no text, no token) and the push stays as it went.
  The notice is not sent again.
- The same limits as the push apply: one notice of a kind per hour.
  The notice says one sentence for each subject: a satellite, a word, a voice or a process.
  The same subject again adds to the count. A notice expires 7 days after its last occurrence.
- Telegram goes out only while Home Assistant is connected, because it follows the push.
- Naming order for a notice from the VM about a satellite:
  1. the room the satellite sent;
  2. the name the owner gave the device in Home Assistant (`name_by_user`);
  3. the satellite id.

  The integration copies the name of item 2 into
  `satellites.json`, and the VM reads it from the bot's copy of the file. This applies to the calibration notices, the
  wake word brake notices, the learned-voice notices, `profiles_changed` and `voice_gate_fail_open`.
- Notices that the satellites send on their own do not pass through the VM. They have push only.
  One of them is `calibration_refused` when a conversation cancels the recording of 60 s. They name the room, or
  "o satélite" when the satellite has no room.
- `voice_learned`, `voice_merged` and `voice_pending` name the satellite with the same order (the room comes from the
  gateway with the turns).

### 4.4 Decision log

**Done** (owner, 15/12). No automatic voice process can stop with nobody seeing it.

- The VM writes each automatic voice decision as one line in `/srv/friday/state/voice-decisions/decisions.ndjson`.
- Each line has the time, the process, the satellite, the old and the new value, the measures, "applied" and the reason.
- The line has numbers and short texts only. It has no audio, no transcripts and no voice vectors. The code refuses them.
- Processes now in the log:
  - `enrolment`: each time the voices of a satellite change.
  - `profile_growth`: one line each day for each satellite (number of windows learned, lowest cosine to the enrolment).
  - `gate_threshold`: each calibration, applied or refused.
  - `wake_threshold`: one line each night for each satellite and word with an uploaded verifier (§2). Proposed value,
    "applied" false: the Pi applies it in the morning, and its notice tells the owner.
  - `learned_voice`: one line each night for each satellite with collected windows. The line has the windows, voices
    learned, voices removed, groups stopped because they are an enrolled person, and groups almost learned.
    One more line for each merge at enrolment.
- Planned: `gate_threshold` for the nightly recompute.
- **Watchdog.** If a nightly process writes no line for **3 days**, the VM sends one notice `voice_process_stale`.
  It sends again only after the process writes a new line. Reason: one missed night is normal (restart, update). Three are a stopped process.
  Nightly now: `profile_growth`, `wake_threshold` (owner, 15/12) and `learned_voice` (17/12).
- The daily essentials copy includes the log.

## 5. How the two thresholds interact

**Done.** The two thresholds do not depend on each other.

- The wake word threshold (Pi) and the gate threshold (VM) are independent. One does not change the other.
- AutoVoice Learning changes profiles. It does not change the wake word threshold.
- A lower wake word threshold opens more conversations with the TV. The rules of 4.2 (quiet room, one voice, nobody
  enrolled) keep these out of the learned voices. The check after one alpha week confirms it with real turns.

## 6. Logs

| Log | What it holds |
|---|---|
| Gateway line `turn [<session>] id=<n> source=<s> prob=<p\|-> call_ms=<ms\|-> silence_s=<x\|-> delay_ms=<ms\|->` | One line for each end of turn (§1). `source` is the reason. `delay_ms` = the silence that the Pi saw at the latest candidate, plus the time since it arrived. A value with no candidate is `-`. |
| `/srv/friday/state/voice-decisions/decisions.ndjson` | The decision log (§4.4). |
| Satellite line `noise_filter` | `webrtc` at the start of the program. `unavailable` or `failed` = no filter (§1.1). |
| Satellite line `quiet_room` | The noise floor at the wake word, the gain, and `noise_filter` true or false for this conversation. |
| Gateway line `cut request [<session>]: <tool> not run` | A cut request (§1.2). |
| Gateway line `cérebro [<session>] ainda trabalhando` | She said a sentence of §1.3. |

## 7. No new conversation during an update

**Done in the code.** While an update installs, a satellite opens no conversation. The update starts the program again.
This rule applies to each update that shows the update light: the program update and the System OTA.

- The rule applies to each wake word, and to the green button of the MK1.
- The Pi scores no wake word. It records no activation, no missed word and no refused word.
- The satellite sends no arbitration notice. Thus another satellite that hears the word can answer.
- Timers, alarms and reminders still ring. The wake word does not stop them during this time. The button of the MK1 does.
- The rule ends when the update light goes off, or when the program starts again.
- At the end of a program update, the agent turns the light off, also during a timer, an alarm or an announcement.
  A message that did not arrive is sent again.
- **Time limit: 45 min** after the first start of the update light. Reason: a lost "off" message must not leave her deaf.
  A repeated "on" message does not start the time again.
- The program writes one line when the rule starts: `{"wake_words_off": "updating"}`.

## 8. Open items

1. **The TV level of the off-beam energy is not set** (`OFFBEAM_TV_DB` in `voice_gate.py`). The quiet room uses only the floor and the music flag.
   The room report has the off-beam energy only since v0.5.0, so no log has it yet. Task 13 must set the level from the first logs.
2. **Test of AutoVoice Learning with the owner's voice over all MK2 history** (5 runs). After v0.5.0.
3. **Reverberation (C50) is not measured.** The Brouhaha model needs an access token from the owner.
4. **AS-norm with a real external cohort (VoxCeleb) is not tested.**
5. **The voice check of the wake word has the same weak point as §1.1.** On 27/12, in a noisy room, it refused the wake word many times.
   A new start after each silence accepts 3 of 5 refused moments. It is not tested with TV sound, so it stays as it is.
