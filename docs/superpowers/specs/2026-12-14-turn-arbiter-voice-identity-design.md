# Turn arbiter and voice identity (v0.4.16, 14/12/2026)

Owner decisions are marked **(owner)**; everything else is the builder's call and can be overturned. Evidence lives in
the research report `/config/docs/research/2026-12-11-voz-relatorio-investigacao-e-arquitetura.md` (cited as "report
§x") and its notes in `/config/docs/research/research_notes/2026-12-11-voice-lock/` (scripts) — outside the repo,
because they hold household audio references.

## Why

The voice loses or mangles requests in four places, all measured between 26/11 and 13/12:

1. **The turn closes too early.** Since v0.4.15, "Friday" + a breath becomes a turn of its own in 18% of the
   living-room conversations (10 of 56); she greets back and in 3 of the 10 the request had to be repeated (report
   §3.1). Mid-request pauses also split requests: 6 of 40 real dialogues with today's 0.8 s pause (report §3.2).
2. **Three places decide pieces of the same turn and none sees the others** (report §7 C1, map of 12/12): the Pi
   closes the living-room turn by silence, the VM voice gate cuts or drops it, and on the office satellite Gemini's own
   server VAD closes it. Every new rule has to be written twice.
3. **The voice gate bars the right voice too often.** CAM++ with the enrolled profile bars 13% (same position) / 15%
   (other position) of the owner's follow-up windows with the TV on; visitors have no profile and are always barred in
   follow-ups (report §4.4, §5f).
4. **The MK1 green button closes the conversation** after her answer, and leaves the mic deaf for 20 s when nobody is
   talking (investigation of 13/12, task #8).

Measured fixes exist for most of it: Silero 6.2 + the LiveKit turn detector v1-mini consulted at 0.5 s of silence
split **2 of 40** dialogues instead of 6, with median/p90 delay 0.84/0.93 s against 0.80/0.97 s today (report §5e).
SpeechBrain ECAPA with the enrolled profile bars 7%/7% instead of 13%/15% (report §5b, §5f).

## Goals

- G1. A request is closed when the caller finished, not at the first pause: no more requests split than today on the
  40-dialogue replay and in daily use, and "Friday" + pause never becomes a turn of its own.
- G2. One place decides when a turn ends: the **turn arbiter** on the VM. The Pi keeps proposing and keeps its safety
  limits.
- G3. Fewer of the owner's turns barred by the voice gate, and people without voice learning (visitors, the second
  resident before she does hers) stop being barred in follow-ups.
- G4. The MK1 buttons do what the owner expects: green = "I finished" (or "open"), red = hang up.
- G5. Gemini 4 Live for the voice.
- G6. A page to listen to and label the satellites' audio, so the next decisions are measured on labelled data.
- G7. No dependency on Home Assistant for any decision in the turn (as in the TV-proof design).

## Non-goals

- "Was it for her?" (C2): no method has been measured; switched on without proof it would drop real requests. Waits for
  the labels of Part 8.
- The pyannote "two voices at once" signal: no use defined yet.
- The 6-channel XVF firmware (B3): it reprograms the chip; separate decision.
- Target speaker extraction (B5): failed on cost and quality (report §5h).
- Smart Turn, diarization, single-channel neural filters: closed (report §7 A).
- The voice gate on the MK1 (Jabra): enrollment uses XVF recordings only; unchanged.

## Anti-goals (failure even if it "works")

- **A shadow phase.** Nothing ships in "shadow mode" or as a hidden A/B **(owner, 14/12)**: each piece ships on, or
  stays out of the release.
- **New settings in Home Assistant.** No new switches, selects or numbers on the F.R.I.D.A.Y. integration **(owner,
  13/12)**; behaviour is fixed in code, changing it is a deploy. A read-only page (Part 8) is not a setting.
- **Moving the Pi's end-of-turn controls blindly to the VM** **(owner, 14/12)**: the Pi keeps its detector, its limits
  and a fallback that behaves like today if the VM does not answer.
- **Losing the caller's first request.** The first turn after the wake word is never discarded (TV-proof D2 stands).
- **Learning the TV as a person.** No learned voice may come from audio where the TV could be the speaker.
- **Starving the Pi** (worker of the listening beam already uses ~88% of one core, report §7 C5).

## Owner decisions

- D1 **(owner, 13/12)** Abort criteria for the LiveKit detector: give up if it splits more requests than today
  (6 of 40 on replay, then daily use) or delays the answer too much: median ≤ ~0.9 s and p90 ≤ ~1.2 s from the end of
  speech to the end of turn.
- D2 **(owner, 12/12)** The LiveKit v1-mini model is used inside Pipecat with LiveKit's written permission (kept in
  the owner's personal mail). The model license's clause against training other models on its outputs still applies.
- D3 **(owner, 14/12)** Division of work: **the Pi proposes, the VM decides, the Pi keeps the limits.** Pi: XVF/Jabra,
  wake word, pre-roll, speech detector; on a pause it sends a proposal instead of closing; audio keeps flowing until
  the VM decides. The Pi alone still owns: the 15 s cap, mute, buttons, the wake-word barge-in while she speaks, the
  "silent conversation" close. VM: grace after the wake word, voice gate, v1-mini. No VM answer in time → the Pi closes
  as today. Same shape as Amazon's two-pass endpointing (`/config/docs/research/sources/fim-de-turno-alexa/amazon-two-pass-endpoint-detection.pdf`):
  safety guardrails stay outside the arbiter.
- D4 **(owner, 11/12)** From the wake word on (with pre-roll) audio flows continuously to the VM until the arbiter
  closes the turn; no continuous audio while the house is quiet.
- D5 **(owner, 13/12)** Buttons: green while she speaks interrupts her like the wake word and opens the caller's turn;
  green in an open, quiet conversation reopens the mic without closing anything; a button pressed while muted plays a
  short error sound; red under the Jabra error light stays as today (known limit, the error light is not changed).
- D6 **(owner, 13/12)** Learned voices: unknown voices become generic profiles automatically; **the first turn
  ("Friday" + request) counts** — most smart-speaker conversations have one turn only. Cautions accepted: no TV, no
  audio kept beyond the voice vector, expiry, no privileges beyond passing the gate. When the person later does voice
  learning and the profile already exists, it is merged and renamed.
- D7 **(owner, 11/12)** The labelling page uses the Home Assistant login.
- D8 **(owner, 13/12)** Everything ships in v0.4.16, already open (#87).

## Approaches considered

| Area | Options | Chosen |
|---|---|---|
| Who ends the turn | A. Pi proposes, VM confirms, Pi falls back; B. VM decides with its own VAD, Pi only keeps limits; C. Gemini's server VAD decides | **A (owner, D3)**. B moves the pause decision blindly and has no fallback; C has no gate nor grace and is what the TV keeps open on the MK2 |
| End-of-turn judge | LiveKit v1-mini (audio, local); Smart Turn v3.2; fixed silence | **v1-mini**: the only one off the silence curve (2/40 vs 6/40); Smart Turn re-discarded on the VAD replay (report §3.2) |
| Race between the proposal and the audio | stamp audio frames with sample counters on both ends; VM checks the audio it holds with its own VAD | **VM checks its own audio**: audio rides WebRTC and the proposal the data channel; sample counters drift with loss and concealment. The proposal is a trigger, never the evidence |
| Speaker model | CAM++ (today); SpeechBrain ECAPA; pyannote ResNet34 | **ECAPA**: 7%/7% barred vs 13%/15% (CAM++) and 7%/6% (pyannote, 158 ms); ECAPA costs 271 ms per vector, inside the gate's 1 s budget |
| Unknown voices | conversation reference only (C4); persistent learned profiles (D6) | **both**: C4 serves the conversation at hand, learned profiles serve the next ones |

## Design

### Part 1: turn protocol between the Pi and the VM

Today the Pi sends `speech_started` / `speech_stopped` and the bot turns them into Gemini activity start/end
(`PiSpeechTurns`, `whisper_mode.py`); on the MK1 the Pi does not drive turns and Gemini's server VAD closes them.

New, on both satellites:

- **Turn id.** The Pi numbers turns per conversation (`turn_id`, starting at 1). A new id starts at every
  `speech_started` after a closed turn, and at every autonomous cut of the Pi (wake word or green button while she
  speaks, mute, red button). Every turn message carries it. The VM ignores messages with an old id and, on a new id,
  drops the old turn's held audio, pending gate scores and pending model calls (specialist risk 5, report §7 C1).
- **`end_candidate`** (Pi → VM) when the Pi's detector sees `proposal_pause_s` of silence (0.5 s, the measured
  consult point). Payload: `turn_id`, `silence_s` (how long the Pi has seen silence), `forced` (true for the green
  button). It does **not** close anything on the Pi: the mic stays open, the light stays "listening", audio flows.
- **`speech_resumed`**: today's `speech_started` inside the same turn after a candidate (same id).
- **`turn_decision`** (VM → Pi): `{turn_id, decision: "end" | "wait", source}`. On `end` the Pi does what it does
  today at end of speech (end sound if enabled, light, state). `wait` only refreshes the Pi's fallback deadline.
- **Pi fallback.** If no `end` arrives within `fallback_s` after the Pi's own silence started (2.0 s: the arbiter's
  guardrail of 1.5 s + 0.5 s of margin), the Pi closes the turn as today and sends `speech_stopped` with
  `fallback: true`; the VM honours it. With the VM down nothing gets worse than today.
- **Unchanged Pi limits** (D3): 15 s cap, mute, buttons, silent conversation, wake-word barge-in. They close on the
  Pi and inform the VM with the new turn id, as today.
- The MK1 moves to this protocol: Gemini's server VAD is switched off for both satellites (`GeminiVADParams(disabled=True)`
  as the MK2 already does), and the activity end always comes from the arbiter.

### Part 2: the turn arbiter (VM, voice gateway)

A new frame processor in the gateway pipeline, between the voice gate and `PiSpeechTurns`, one instance per
conversation. It owns the "activity end" that `PiSpeechTurns` sends to Gemini today.

Inputs: the audio frames it forwards, the Pi's turn messages, the gate's verdicts, the wake-word end time.

Rules, in order of precedence:

1. **Hard ends** close at once, no model: red button / cancel (the session ends as today), the Pi's fallback
   `speech_stopped`, the Pi's 15 s cap, takeover.
2. **Green button** (`forced: true`): close at once, no model; the conversation stays open (Part 4).
3. **Grace after the wake word.** In the first turn, until the caller has spoken ≥ 0.3 s after the wake word ended,
   candidates are answered `wait`; if nothing is said within `grace_s` after the wake word, the turn ends as an empty
   wake (today's behaviour of v0.4.15 for "Friday" alone, but only after the grace). `grace_s` starts at 2.0 s: in 21
   of 24 cases of 08–11/12 the speech came back within 1.6 s (report §3.1). The builder confirms it on the replay
   (Measurement) and may lower it to the smallest value that keeps all of those cases in one turn.
4. **Gate end.** When the voice gate cuts the turn (today: 3 s after the last accepted window), the arbiter ends it.
   This is the path that closes a turn the TV keeps "talking" (specialist risk 3).
5. **Model.** On a candidate (or when the arbiter's own VAD reaches 0.5 s of silence, whichever comes first), the
   arbiter checks **its own audio** with Silero 6.2: if there is speech after the silence start, answer `wait` and do
   nothing else (specialist risk 1). Otherwise it calls v1-mini on the turn audio so far (from 0.5 s before the turn
   start up to now, as measured). Probability ≥ the Portuguese threshold of the model package (0.3074 in 0.3.2) →
   `end`; below → `wait`, and the model is asked again at the next candidate or every 0.25 s of continued silence.
6. **Guardrail.** 1.5 s of silence in the arbiter's own VAD → `end`, whatever the model says (the measured fallback;
   Amazon keeps guardrails outside the arbiter for the same reason).

Execution: the model runs in a worker thread with one lock per process (two satellites at once wait ≤ ~0.25 s for
each other); load once at gateway start, warm with one dummy call. Measured on the VM: 239 ms per call, ~450 MB.
Model or VAD failure → the arbiter answers `end` at the Pi's candidate once 0.8 s of silence has passed (today's
pause), and logs `source: "fail_open"`.

Output: `end` = the activity end to Gemini (after the audio, as `PiSpeechTurns` already orders it) plus
`turn_decision` to the Pi. The arbiter replaces `PiSpeechTurns`' reaction to `speech_stopped`; the holding/release
logic of `PiSpeechTurns` (late start, pre-roll widening) stays.

Code isolation: the LiveKit pieces (`livekit-agents`, `livekit-local-inference`, private `_LocalTransport`) sit
behind one small adapter module with a pinned version and a golden test (a fixed WAV must give the recorded
probability within 1e-3), so an upgrade that changes the private API fails in CI, not in the house.

### Part 3: the Pi's speech detector

- The Pi's detector moves to **Silero 6.2** if its CPU cost on the Pi 3 fits: ≤ 5% of one core extra over today, with
  the listening-beam worker running, measured on MK2 hardware before the plan's satellite task starts (never two heavy
  jobs on the Pi at once). If it does not fit, the Pi keeps today's detector for proposals: the arbiter verifies every
  pause with its own Silero 6.2 anyway, so the measured configuration holds on the VM side.
- `end_of_speech_pause_s` (the Pi config, today 0.8 s on the MK2 and 1.2 s on the MK1) keeps existing only as the
  pause the Pi uses when it closes by fallback.

### Part 4: MK1 buttons

Findings of 13/12 (task #8; `maestro.py` at `6d2c160`): the red button already does what the owner wants. The green
one does not.

| State | Green today | Green after | Red |
|---|---|---|---|
| Idle | opens | opens (unchanged) | nothing (unchanged) |
| Listening, caller talking | cuts the mic, she answers, **conversation closes** | `end_candidate forced` → the turn ends now, the conversation stays open with the usual follow-up window | hangs up (unchanged) |
| Listening, quiet follow-up window | mic deaf 20 s, then closes | reopens the mic (start sound), nothing closes **(owner, D5)** | hangs up |
| She is speaking | mic closes, she finishes, conversation closes | interrupts her like the wake word (`parar_fala` + `cortar_fala`), opens the caller's turn with a new turn id **(owner, D5)** | hangs up (unchanged) |
| Waiting for the brain | reopens the mic | reopens the mic (unchanged) | cancels (unchanged) |
| Muted | ignored, no feedback | short error sound **(owner, D5)** | short error sound |
| Error light (Jabra) | red reads as green | unchanged, known limit **(owner, D5)** | — |

The three tests that lock today's cut (`test_botao_ouvindo_corta_e_fecha_depois_da_resposta`,
`test_corte_sem_continuacao_mesmo_com_tempo`, `test_verde_ouvindo_mantem_o_corte_de_hoje`) are replaced by tests of
the new rows. The 1.5 s of silence the green button sends today (`enviar_silencio`) goes away: the end is explicit.
The 1.2 s blind window after each light write (P7 of the investigation) is only measured, not changed.

### Part 5: voice identity

- **ECAPA replaces CAM++** in the server agent's speaker gate (`agents/server/friday_server_agent/speaker_gate.py`).
  Same windows (3 s every 1.5 s), same profile shape (enrolment mean + online mean via `refine`). The builder may run
  it through an ONNX export instead of PyTorch, provided every vector of the 04/12 guided sessions matches the
  SpeechBrain checkpoint used in the measurement with cosine ≥ 0.999. Migration: on the first start with ECAPA, every
  profile is re-enrolled from the same `vozes/<person>/atual` recordings (vectors of the two models do not mix); online
  means restart empty; the per-satellite threshold is recalibrated by the existing `calibrate()` (95th percentile of
  TV-only windows) and, until it runs, starts at the value fitted on the 04/12 data (the threshold that lets 10% of
  TV windows through).
- **Conversation reference (C4).** In follow-up turns a window is accepted if it matches an enrolled or learned
  profile **or** the conversation's caller reference: the mean vector of the first turn's windows that were forwarded
  (accepted, or forwarded with no match). The reference is not built from a first turn under 1.5 s (never scored) and
  is dropped with the conversation. Measured with the full request as reference: 14% (same position) / 29% (other
  position) of the owner's windows barred, against 7%/7% with the profile; that is why it is an *or*, not a
  replacement.
- **Beam lock fallback.** When the free beam does not give the 3 readings needed in the ~0.5 s of the wake word (32% of
  414 conversations without a lock, report §5c), lock on the learned listening direction θL instead of not locking
  (option (a) of 09/12).

### Part 6: learned voices (D6)

Lives in the server agent, next to the speaker gate.

- **What is collected, per conversation that opened with the wake word:** the vectors of the first turn's windows
  (and follow-ups) whose best score did not reach any profile, when all of these hold:
  1. the wake word was accepted by the satellite's verifier;
  2. the turn holds one voice: its windows agree with each other (every pair above the gate threshold). The wake word
     alone is too short to compare with (wake word + 1 s barred up to 78% of the owner's windows at the door, report
     §5f), so consistency inside the turn is the check;
  3. the conversation was not cancelled (red button) and her answer was not cut by a new wake word within 2 s;
  4. the room was quiet: the satellite's `quiet_room` floor at the wake word ≤ −50 dBFS **and** the satellite was not
     playing music. Starting value, checked by the builder on the logs: on 13/12 with the TV loud the living room sat
     at −38 to −42 dBFS, on quiet evenings of 12/12 at −53 to −63 dBFS.
  Turns that fail 4 never create a profile; they still benefit from existing ones.
- **Nightly grouping** (with the other night jobs): cluster the collected vectors per satellite (cosine, average
  linkage, cut at the gate threshold). A cluster with ≥ 6 windows from ≥ 3 conversations on ≥ 2 different days becomes
  a profile `voz_N` (generic name). Its vector is the cluster mean; it is used by the gate like an enrolled profile.
- **Reinforcement:** the existing `refine` path, only from windows accepted with the existing margin
  (`MARGEM_REFINO`), and the existing `drift()` check.
- **Merge on voice learning:** when a person finishes voice learning, every learned profile whose vector matches the
  new enrolment with cosine ≥ gate threshold + 0.1 is merged into the person (its online mean is kept) and deleted.
- **Expiry and privacy:** a learned profile not matched for 30 days is deleted; collected vectors older than 30 days
  are deleted; no audio is kept for this feature. Learned profiles grant nothing but passing the gate.
- **Visibility without a setting:** the server agent logs every creation, merge and expiry, and the number of learned
  profiles per satellite goes into an attribute of an existing diagnostic entity (builder picks which). Deleting one is
  done by the maintainer (a server agent command), not from Home Assistant.

### Part 7: Gemini 4 Live

- Model `gemini-4-live` (same price; time to first audio > 3× shorter than 3.8, report §3.5).
- Pipecat 1.12 and 1.18.0 check the model version with `== 3`, so Gemini 4 falls into the 2.5 path; `main` uses
  `>= 3`. The builder upgrades to the first Pipecat release with the fix, or overrides the check in our Gemini Live
  service subclass if none is released.
- Risk read from the code, to be tested: deliveries and reminders that open with her speaking may stay mute. A paid
  check (a handful of sessions: opening message, delivery, tool call, barge-in) needs the owner's OK with size and an
  estimate in R$ before it runs.

### Part 8: labelling page (C3)

- An admin-only panel of the F.R.I.D.A.Y. integration (same pattern as the Jarvis Logbook panel), behind the Home
  Assistant login **(owner, D7)**.
- Lists short clips around events, never the continuous recordings: activations, near-misses and barred wake words,
  windows dropped or cut by the gate, guided sessions, Echo comparison sessions. Sources: the satellites' nightly
  uploads and the gate's audio on the VM (7 days).
- Each clip: play, and four questions, all with "don't know": who spoke (owner / second resident / visitor / TV /
  nobody); was it for her (yes / no / can't tell); was the wake word really said (yes / no); did the request arrive whole
  (whole / cut at start / cut at end / TV attached).
- Labels are stored on the server (append-only NDJSON, one line per label, with clip id and who labelled) and feed
  the measurement scripts. Clip audio is served by the server agent to the panel only; nothing leaves the house.

### Part 9: second opinion on the wake word (C6, conditional)

Ships only if an offline test passes during implementation; otherwise it is left out of the release and the notes say
so. Test: rescore the 04/12 guided sessions and 7 days of living-room ambient audio with the Pi's threshold lowered
and a larger window/model on the VM confirming. Pass = TV-on detections of the guided calls go from 8 of 43 to ≥ 12 of
43, with confirmed false activations per day on the ambient audio not above today's.

## Measurement and acceptance

- **Replay before merge.** A replay tool feeds the 40 dialogues (`/srv/nobackup/stdemo`) and the 10 "Friday" + pause
  cases of 08–11/12 through the real arbiter code (not the research simulation), with recorded Pi candidates
  simulated from the Pi's detector. Pass (D1): ≤ 6 of 40 split (target 2), median ≤ 0.9 s, p90 ≤ 1.2 s, and 0 of the
  "Friday" + pause cases end as an empty wake. The same tool reports the gate's barred rate with ECAPA on the 04/12
  guided set (target ≤ CAM++'s 13%/15%).
- **Live, on the alpha:** the turn log below gives per day: turns, split turns (a turn followed within 2 s by a
  `speech_resumed` that opens a new turn), end-to-end delay percentiles, source of each end, fallbacks.
- Rollback is a release rollback; there is no switch.

## Logging

One line per turn decision in the gateway log: `turn_id`, `source` (`model` / `guardrail` / `grace_empty` / `gate` /
`green` / `pi_fallback` / `hard` / `fail_open`), model probability and call time, silence at decision, delay from
speech end (arbiter VAD) to activity end. The Pi logs `end_candidate` and `turn_decision` with its own clock. Learned
voices log creation/merge/expiry. No transcripts in these lines.

## Failure modes

| Failure | Behaviour |
|---|---|
| VM or gateway down | Pi fallback closes as today; no conversation anyway without the VM |
| Model fails to load or errors | `fail_open`: end at 0.8 s of silence, logged |
| Model slow (two satellites) | waits on the lock; the guardrail and the Pi fallback bound the delay |
| Proposal arrives after speech resumed | the arbiter's own VAD sees the speech and answers `wait` |
| Speaker gate agent down | today's fail open (forward everything) |
| ECAPA re-enrolment fails | profiles missing = gate fail open, as today with a missing model |

## Licensing

- `livekit-local-inference` ships under the LiveKit Model License (framework-only use, no training other models on
  its outputs). Use inside Pipecat is covered by the owner's written permission (D2), kept outside the repo. The repo
  states in its third-party notes that the model is used under a permission from LiveKit and is downloaded at image
  build time; weights are never committed. Nothing in this design trains on the model's outputs.
- SpeechBrain ECAPA (`spkrec-ecapa-voxceleb`): the builder records its license in the third-party notes.

## Out of the release

C2 ("was it for her?"), the pyannote overlap signal, B3 firmware, B5 extraction, and C6 if its test fails.

## Left to the builder

Module and class names; where the arbiter sits relative to the gate in the pipeline as long as rule order holds; the
diagnostic entity for the learned-voice count; the clustering library; the ONNX vs PyTorch choice for ECAPA (within
the equality rule); the replay tool's shape; the exact text of release notes (they go in the open v0.4.16 file).

## Release notes impact (v0.4.16)

- Behaviour changes: requests are no longer cut at the first pause; "Friday" + pause no longer gets a greeting; the
  office satellite's turns are now ended by the server; green button keeps the conversation open and interrupts her;
  muted button press sounds an error; visitors' follow-ups are accepted within the conversation; voices are learned.
- Breaking: none expected (no entity or service removed). If the builder finds a public surface change, it goes
  there with the step to take.
- House side: none planned; the labelling page needs no package.
