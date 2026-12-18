# Turn arbiter and voice identity (v0.4.16, 14/12/2026)

Owner decisions are marked **(owner)**; everything else is the builder's call and can be overturned. Evidence lives in
the research report `/config/docs/research/2026-12-11-voz-relatorio-investigacao-e-arquitetura.md` (cited as "report
§x") and its scripts in `/config/docs/research/research_notes/2026-12-11-voice-lock/scripts/` — outside the repo,
because they point at household audio.

## Why

The voice loses or mangles requests in four places, all measured between 26/11 and 13/12:

1. **The turn closes too early.** Since v0.4.15, "Friday" + a breath becomes a turn of its own in 18% of the
   living-room conversations (10 of 56); she greets back and in 3 of the 10 the request had to be repeated (report
   §3.1). Mid-request pauses also split requests: 6 of 40 real dialogues with today's 0.8 s pause (report §3.2).
2. **Several places decide pieces of the same turn and none sees the others** (report §7 C1, map of 12/12): the Pi
   closes the living-room turn by silence, the VM voice gate trims or drops it, and on the office satellite Gemini's own
   server VAD closes it. Every new rule has to be written twice.
3. **The voice gate bars the right voice too often.** CAM++ with the enrolled profile bars 13% (same position) / 15%
   (other position) of the owner's follow-up windows with the TV on; people without voice learning are always barred
   in follow-ups (report §4.4, §5f).
4. **The MK1 green button closes the conversation** after her answer, and leaves the mic deaf for 20 s when nobody is
   talking (investigation of 13/12, task #8).

Measured fixes exist for most of it: the LiveKit turn detector v1-mini consulted at 0.5 s of silence (Silero 6.2 as
the speech detector) split **2 of 40** dialogues instead of 6, with median/p90 delay 0.84/0.93 s against 0.80/0.97 s
today (report §5e). SpeechBrain ECAPA with the enrolled profile bars 7%/7% instead of 13%/15% at the same operating
point (report §5b, §5f).

## Goals

- G1. A request is closed when the caller finished, not at the first pause: no more requests split than today on the
  replay and in daily use, and "Friday" + pause never becomes a turn of its own.
- G2. One place decides when a caller's turn ends: the **turn arbiter** on the VM. The Pi proposes and keeps its
  safety limits.
- G3. Fewer of the owner's turns barred by the voice gate; people without voice learning stop being barred in
  follow-ups of a quiet room, and become known after a few conversations.
- G4. The MK1 buttons do what the owner expects: green = "I finished" (or "open"), red = hang up.
- G5. Gemini 4 Live for the voice.
- G6. A page to listen to and label the satellites' audio, so the next decisions are measured on labelled data.
- G7. No dependency on Home Assistant state for any decision in the turn.

## Non-goals

- "Was it for her?" (C2): no method measured; on without proof it would drop real requests. Waits for Part 8's labels.
- The pyannote "two voices at once" signal: no use defined yet.
- The 6-channel XVF firmware (B3): it reprograms the chip; separate decision.
- Target speaker extraction (B5): failed on cost and quality (report §5h).
- **Second opinion on the wake word on the VM (C6): out of this release** (builder's call, 14/12). It needs ~2 s of
  audio before the wake word and today's pre-roll is 0.4 s (`configuracao.py:23`), no confirming model is chosen, and
  the Pi's behaviour while it waits is undefined. It goes back to research with the labels of Part 8.
- Smart Turn, diarization, single-channel neural filters: closed (report §7 A).
- The voice gate on the MK1 (Jabra): enrollment uses XVF recordings only; unchanged.
- Conversations she opens (timer, delivery, presentation) and whisper conversations keep today's end-of-turn path in
  this release (Part 1, scope).

## Anti-goals (failure even if it "works")

- **A shadow phase.** Nothing ships in "shadow mode" or as a hidden A/B **(owner, 14/12)**: each piece ships on, or
  stays out of the release. Risk is handled by offline acceptance before merge (see Acceptance) and by the alpha.
- **New settings in Home Assistant.** No new switches, selects or numbers on the F.R.I.D.A.Y. integration **(owner,
  13/12)**; behaviour is fixed in code, changing it is a deploy.
- **Moving the Pi's end-of-turn controls blindly to the VM** **(owner, 14/12)**: the Pi keeps its detector, its limits
  and a fallback, and it stays the authority on whether the caller is silent.
- **Losing the caller's first request.** The first turn after the wake word is never discarded (TV-proof D2 stands).
- **Learning the TV as a person.** No learned voice and no conversation reference may come from audio where the TV
  could be the speaker.
- **A gate that fails open silently because the CPU is busy** (it would undo the TV-proof work).
- **Starving the Pi** (the listening-beam worker already uses ~88% of one core, report §7 C5).
- **A mixed fleet that breaks:** a satellite or gateway on the previous release must keep today's behaviour.

## Owner decisions

- D1 **(owner, 13/12)** Abort criteria for the LiveKit detector: give up if it splits more requests than today
  (6 of 40 on replay, then daily use) or delays the answer too much: median ≤ ~0.9 s and p90 ≤ ~1.2 s from the end of
  the caller's speech to the end of turn.
- D2 **(owner, 12/12)** The LiveKit v1-mini model is used inside Pipecat with LiveKit's written permission (kept in
  the owner's personal mail). The model license's clause against training other models on its outputs still applies.
- D3 **(owner, 14/12)** Division of work: **the Pi proposes, the VM decides, the Pi keeps the limits.** Pi:
  XVF/Jabra, wake word, pre-roll, speech detector; on a pause it sends a proposal instead of closing; audio keeps
  flowing until the VM decides. The Pi alone still owns: the conversation-length cap, mute, buttons, the wake-word
  barge-in while she speaks, the "silent conversation" close. VM: grace after the wake word, voice gate, v1-mini. No
  VM answer in time → the Pi closes. Same shape as Amazon's two-pass endpointing
  (`/config/docs/research/sources/fim-de-turno-alexa/amazon-two-pass-endpoint-detection.pdf`): guardrails stay
  outside the arbiter.
- D4 **(owner, 11/12)** From the wake word on (with pre-roll) audio flows continuously to the VM until the turn
  closes; no continuous audio while the house is quiet.
- D5 **(owner, 13/12)** Buttons: green while she speaks interrupts her like the wake word and opens the caller's turn;
  green in an open, quiet conversation reopens the mic without closing anything; a button pressed while muted plays a
  short error sound; red under the Jabra error light stays as today (known limit, the error light is not changed).
- D6 **(owner, 13/12)** Learned voices: unknown voices become generic profiles automatically; **the first turn
  ("Friday" + request) counts** — most smart-speaker conversations have one turn only. Cautions accepted: no TV, no
  audio kept beyond the voice vector, expiry, no privileges beyond passing the gate. When the person later does voice
  learning and the profile already exists, it is merged and renamed.
- D7 **(owner, 11/12)** The labelling page uses the Home Assistant login.
- D8 **(owner, 13/12)** Everything in scope ships in the release already open (#87); its number follows
  `docs/releasing.md` (see Release notes impact: 0.5.0).
- D9 **(owner, 14/12)** Learned voices are not shown nor deletable in Home Assistant. Every new voice, learned
  automatically or by voice learning, is notified to the owner by push **and** Telegram; the owner decides on the spot
  what to do (the maintainer acts on request).
- D10 **(owner, 14/12)** The LiveKit model can be switched off **hot**, without a release and without a Home Assistant
  setting.

## Approaches considered

| Area | Options | Chosen |
|---|---|---|
| Who ends the turn | A. Pi proposes, VM confirms, Pi falls back; B. VM decides with its own VAD, Pi only keeps limits; C. Gemini's server VAD decides | **A (owner, D3)**. B moves the pause decision blindly and has no fallback; C has no gate nor grace and is what the TV keeps open on the MK2 |
| Who says "the caller is silent" | the Pi's detector; a VM-side Silero on the forwarded audio | **the Pi** (builder): it hears with the quiet-room gain (`friday_satelite.py:476–496`) and, with the TV direction configured, counts TV frames as silence (`detectores.py:240–253`). A VM-side VAD hears the TV and the un-amplified audio and would hold turns open with the TV on |
| End-of-turn judge | LiveKit v1-mini (audio, local); Smart Turn v3.2; fixed silence | **v1-mini**: the only one off the silence curve (2/40 vs 6/40); Smart Turn re-discarded on the VAD replay (report §3.2) |
| Speaker model | CAM++ (today); SpeechBrain ECAPA; pyannote ResNet34 | **ECAPA**: 7%/7% barred vs 13%/15% (CAM++) and 7%/6% (pyannote, 158 ms); 271 ms per vector |
| Unknown voices | conversation reference only (C4); persistent learned profiles (D6) | **both**, both limited to quiet-room audio |

## Design

### Part 1: turn protocol between the Pi and the VM

Today (`6d2c160`): in wake-word conversations on the XVF and in whisper conversations the Pi drives the turns
(`speech_started` / `speech_stopped`, `friday_satelite.py:703–713`, `bot.py:1299–1301`); every other conversation,
and every MK1 conversation that is not whispered, is closed by Gemini's server VAD with the pause from the
`end_of_speech_pause_s` setting (`bot.py:1375–1378`). The gateway order is `PiSpeechTurns` → voice gate → Gemini
(`bot.py:1880–1881`); with the gate on, the gate emits Gemini's start/stop.

**Capability handshake (mixed fleet).** The Pi adds `turn_proposals: 1` to the connection body; the gateway answers
in the connection response that it accepts proposals. Only when both sides agree does a conversation use the new
protocol. Otherwise each side does exactly what it does today (an old MK1 keeps Gemini's server VAD; an old gateway
gets `speech_stopped` at today's pause). This makes OTA order irrelevant.

**Scope.** The new protocol covers conversations a person opens (wake word or green button) on both satellites, when
the `only_wake_word_interrupts` setting is on (today's value on both). Out of scope, unchanged: conversations she opens
(timer, delivery, presentation), whisper conversations (the arbiter's guardrail would cut whispered speech the
detector barely sees), and `only_wake_word_interrupts` off (voice barge-in needs Gemini's server VAD).

Messages (all carry `turn_id`):

- **Turn id.** The Pi numbers turns per conversation from 1. A new id starts at the first speech after a closed turn
  and at every autonomous cut by the Pi (wake word or green button while she speaks, mute, red button). The VM ignores
  messages with an old id and, on a new id, drops the old turn's held audio, pending gate scores and pending model calls
  (specialist risk 5).
- **`speech_started`** as today, plus `turn_id`.
- **`end_candidate`** (Pi → VM) when the Pi's detector has seen `proposal_pause_s` = 0.5 s of silence, and again every
  0.25 s while the silence lasts. Payload: `turn_id`, `silence_s` (silence seen by the Pi), `forced` (true for the green
  button). Nothing closes on the Pi: mic open, light "listening", audio flowing.
- **`speech_resumed`** (Pi → VM): speech again inside the same turn after a candidate.
- **`turn_decision`** (VM → Pi): `{turn_id, decision: "end", source}`. On `end` the Pi does what it does today at end of
  speech (end sound if enabled, light, state), even if its detector heard speech again in the meantime: Gemini already
  got the end, and the new speech opens the next turn, as with today's 0.8 s.
- **Pi fallback, absolute:** if no `end` arrives by `silence_s` = 2.0 s, the Pi closes the turn as today and sends
  `speech_stopped` with `fallback: true`; the VM honours it. Nothing extends this deadline. The arbiter's guardrail
  (1.5 s) always comes first when the arbiter is alive.
- **Unchanged Pi limits** (D3): the conversation cap `speech_max_s` (closes the whole conversation, `maestro.py:513–516`),
  the turn cap `turn_max_s` = 60 s, mute, buttons, silent conversation, wake-word barge-in. They act on the Pi and
  inform the VM with the new turn id, as today.
- Gemini's server VAD is off (`GeminiVADParams(disabled=True)`) in every conversation that uses the protocol, the MK1
  included; the activity end comes from the arbiter.
- **Room report per turn.** With every `end_candidate` and at turn end the Pi sends the room floor measured during the
  turn (`floor_dbfs`, today only printed at the wake word, `friday_satelite.py:485`), on the XVF the peak energy of the
  beams outside the locked one during the turn (already read, `EnergiaFeixes`), and whether its music played. A TV or a
  phone video started after the wake word shows up here (used by Parts 5 and 6).

### Part 2: the turn arbiter (VM, voice gateway)

One instance per conversation that uses the protocol. It sits **upstream** of today's chain and decides *when*
`PiSpeechTurns` gets its stop: on `end` it calls the same path today's `speech_stopped` takes
(`turnos_pi.stopped()` → gate → Gemini). The gate keeps its holding, trimming and dropping unchanged, and keeps
emitting Gemini's start/stop.

Rules, in order of precedence:

1. **Hard ends**, at once, no model: red button / cancel (session ends as today), the Pi's fallback `speech_stopped`,
   the Pi's caps, takeover.
2. **Green button** (`forced: true`): end at once, no model; the conversation stays open (Part 4).
3. **Grace.** In a turn opened by the wake word or the green button, until the Pi reports **any** speech segment that
   starts after the wake word ended (the Pi's own speech-start rule, 2 frames = 160 ms; the wake-word end is the Pi's
   detection time plus 0.1 s), candidates get no decision. A short command ("Friday, luz", "Friday, horas", ~0.3–0.4 s)
   therefore leaves the grace at once and goes to rules 5–6 like any request; there is no minimum duration. Only if
   the Pi sees no speech at all within `grace_s` does the turn end as an empty wake (today's v0.4.15 behaviour for
   "Friday" alone, only later). `grace_s` starts at 2.0 s (in 21 of 24 cases of 08–11/12 the speech came back within
   1.6 s, report §3.1); the builder may lower it on the replay to the smallest value that keeps all those cases in one
   turn. If the Pi's detector slices the wake word and the command into one segment, that segment started before the
   wake-word end; the rule then looks at speech still present after the wake-word end, so the command still counts.
4. **Gate verdicts.** When the gate trims the turn (3 s after the last accepted window), drops it, or forwards it as
   short, the arbiter ends the turn on the Pi side with `source: "gate_*"`, so the Pi does not wait for its fallback.
   This is what closes a turn the TV keeps "talking" while the Pi's caller/TV classification is not configured
   (specialist risk 3).
5. **Model, once per pause.** On the first candidate of a pause (0.5 s) the arbiter calls v1-mini once on the turn
   audio so far (from 0.5 s before the turn start up to the candidate). Probability ≥ the Portuguese threshold shipped
   with the model package (0.3074 in 0.3.2) → `end`; below → no decision, and the pause runs to the guardrail. A new
   pause after `speech_resumed` gets one new call. This is exactly the measured policy (one consult at 0.5 s, then the
   1.5 s fallback): no back-to-back calls during a hesitation or with the TV talking, so the model never runs at ~100%
   duty cycle (one call is 239 ms, close to the 0.25 s between candidates).
6. **Guardrail.** A candidate with `silence_s` ≥ 1.5 s → `end`, whatever the model says (the measured fallback).

There is no end without a Pi proposal except rules 1 and 4: the Pi stays the authority on silence (specialist risk 1
is solved by `speech_resumed` + turn ids; a proposal that arrives after speech resumed is stale by its `silence_s`
sequence and ignored).

Execution: one model instance, up to two calls at once (one per satellite), each limited to one CPU thread, so a long
hesitation in the living room never delays the office's end of turn. Loaded at gateway start and warmed with one dummy
call; ~450 MB. The 239 ms was measured without a thread limit: the builder measures the call time with one thread on
the VM, and the replay (Acceptance 1) runs with that limit. Model failure → the arbiter answers `end` at the first
candidate with `silence_s` ≥ 0.8 s (today's pause), `source: "fail_open"`.

**Switchable hot (owner, D10).** A one-word state file on the VM, `/srv/friday/state/turn-model-mode` (`on` | `off`,
missing = `on`), same pattern as `memory-views-mode`, is read at the start of every conversation. `off` keeps
everything else of the arbiter (grace, gate ends, buttons, guardrail) and ends at the first candidate with `silence_s`
≥ 0.8 s, `source: "model_off"`. No release, no restart, no Home Assistant setting.

Code isolation: the LiveKit pieces (`livekit-agents`, `livekit-local-inference`, private `_LocalTransport`) sit behind
one small adapter module with pinned versions and a golden test (a fixed WAV must give the recorded probability within
1e-3), so an upgrade that changes the private API fails in CI.

### Part 3: the Pi's speech detector

- It moves to **Silero 6.2** if its CPU cost on the Pi 3 fits: ≤ 5% of one core extra over today with the
  listening-beam worker running, measured on MK2 hardware before the satellite tasks start (never two heavy jobs on the
  Pi at once). The quiet-room gain and the caller/TV classification stay in front of it. If it does not fit, the Pi
  keeps today's detector; the replay then runs with that detector, and D1 is judged on it.
- `end_of_speech_pause_s` (an existing general setting, default 0.8 s) keeps its meaning wherever the old path runs
  (out-of-scope conversations, mixed fleet, model off). In protocol conversations the end is the arbiter's; this goes
  in the release notes as a behaviour change of that setting.

### Part 4: MK1 buttons

Findings of 13/12 (task #8; `maestro.py` at `6d2c160`): the red button already does what the owner wants; the green one
does not.

| State | Green today | Green after | Red |
|---|---|---|---|
| Idle | opens | opens (unchanged) | nothing (unchanged) |
| Listening, caller talking | cuts the mic, she answers, **conversation closes** | `end_candidate forced` → the turn ends now, the conversation stays open with the usual follow-up window | hangs up (unchanged) |
| Listening, quiet follow-up window | mic deaf 20 s, then closes | reopens the mic (start sound) and restarts the follow-up window, nothing closes **(owner, D5)** | hangs up |
| She is speaking | mic closes, she finishes, conversation closes | interrupts her like the wake word (`parar_fala` + `cortar_fala`), opens the caller's turn with a new turn id; if nobody speaks, the grace (Part 2 rule 3) ends it **(owner, D5)** | hangs up (unchanged) |
| Waiting for the brain | reopens the mic | reopens the mic (unchanged) | cancels (unchanged) |
| Muted | ignored, no feedback | short error sound **(owner, D5)** | short error sound |
| Error light (Jabra) | red reads as green | unchanged, known limit **(owner, D5)** | — |

The three tests that lock today's cut (`test_botao_ouvindo_corta_e_fecha_depois_da_resposta`,
`test_corte_sem_continuacao_mesmo_com_tempo`, `test_verde_ouvindo_mantem_o_corte_de_hoje`) are replaced by tests of the
new rows. The 1.5 s of silence (`enviar_silencio`) hangs off the generic `cortar` action (mute, delivery and alarm
buttons, `close_mic_awaiting_reply`): it goes away only on the green-button path of protocol conversations; the other
paths keep it. The 1.2 s blind window after each light write is only measured, not changed.

### Part 5: voice identity

- **ECAPA replaces CAM++** in the server agent's speaker gate (`speaker_gate.py`). Same windows (3 s every 1.5 s), same
  profile shape (enrolment mean + online mean via `refine`). The builder may use an ONNX export instead of PyTorch if
  every vector of the 04/12 guided sessions matches the SpeechBrain checkpoint of the measurement with cosine ≥ 0.999.
- **Migration, on the first start with ECAPA:** every profile is re-enrolled from the same `vozes/<person>/atual`
  recordings (vectors of the two models do not mix); online means restart empty; the CAM++ files under
  `thresholds/<sat>.json` are moved aside (`.campp`), never read again. The CAM++-tuned constants move with the model:
  `LIMIAR_INICIAL` (`voice_gate.py:35`), `DEFAULT_THRESHOLD` and the clamps (`speaker_gate.py:41–48`).
- **Threshold.** A fixed ECAPA value fitted on the 04/12 data at the production operating point (the 95th percentile of
  TV-only windows, as `calibrate()` computes it), used until someone runs the existing voice calibration command. The
  7%/7% vs 13%/15% comparison was measured at a 10% TV operating point; the builder re-measures both models at the 95th
  percentile on the same data and records the numbers in the PR; ECAPA ships only if it is better there too.
- **Conversation reference (C4).** In a follow-up turn a window is also accepted if it matches the conversation's
  caller reference: the mean vector of the first turn's scored windows. Built only when the first turn was scored (≥ 1.5
  s) **and** the first turn's room report was quiet (the same condition 4 as learned voices, during the turn), so a
  TV-on first turn never becomes a reference. Its own threshold is chosen so that, on the TV-only windows
  of 04/12, it accepts no more TV than the profile does at its operating point. Dropped with the conversation.
- **Beam lock fallback.** When the free beam does not give the 3 readings needed in the ~0.5 s of the wake word (32% of
  414 conversations without a lock, report §5c), lock on the learned listening direction θL instead of not locking
  (option (a) of 09/12).

### Part 6: learned voices (D6)

Lives in the server agent, next to the speaker gate, in its own folder (`enroll()` deletes every profile in
`enroll/<sat>/` without a matching `vozes/` folder, `speaker_gate.py:226–231`).

- **Collected, per conversation the protocol covers (MK2):** the vectors of the windows of every turn (the first one
  included) whose best score did not reach any profile, when:
  1. the conversation was opened by the wake word or the green button (any activation; the wake-word verifier is not
     required, since it may favour enrolled voices);
  2. the turn holds one voice: its windows agree with each other (every pair above the gate threshold);
  3. the conversation was not cancelled (red button) and her answer was not cut by a new wake word within 2 s;
  4. the room stayed quiet **during the turn**, not only at the wake word: the turn's room report has `floor_dbfs` ≤ −50,
     off-beam energy below the TV level (threshold set by the builder from the 13/12 TV-loud logs) and no music. A TV
     or video started a second after "Friday" makes the turn ineligible, even if it is one consistent speaker.
     Starting value, checked by the builder on the logs: on 13/12 with the TV loud the living room sat at −38 to −42
     dBFS, on quiet evenings of 12/12 at −53 to −63 dBFS.
- **Nightly grouping** (with the other night jobs): cluster per satellite (cosine, average linkage, cut at the gate
  threshold). A cluster with ≥ 6 windows from ≥ 3 conversations on ≥ 2 days becomes a profile `voz_N`, used by the gate
  like an enrolled profile.
- **Reinforcement:** the existing `refine` path (margin `MARGEM_REFINO`) and the existing `drift()` check.
- **Merge on voice learning:** every learned profile matching the new enrolment with cosine ≥ gate threshold + 0.1 is
  merged into the person (online mean kept) and deleted.
- **Expiry and privacy:** a learned profile not matched for 30 days is deleted; collected vectors older than 30 days
  are deleted; no audio is kept for this feature; learned profiles grant nothing but passing the gate.
- **Notified, not shown (owner, D9):** every new voice — a learned `voz_N` created, a learned profile merged into a
  person by voice learning, and a person whose voice learning added them to the gate — goes to the owner by push and
  Telegram, in plain Portuguese ("Aprendi uma voz nova na sala (voz 2): 6 trechos em 3 conversas, de 12/12 a 14/12.").
  Today only `profiles_changed` exists (`notices.py:89`), push only, sent when the set of enrolled people changes. New
  notice kinds `voice_learned` and `voice_merged` go through the same notice path; the Telegram leg uses the VM's
  existing Telegram alert route (builder confirms which); the push stays in `friday_notices.yaml` (house side, it
  already pushes every notice). No entity, no list in Home Assistant. Deleting a voice: the owner asks, the maintainer
  runs the server agent command.

### Part 7: Gemini 4 Live

- Model `gemini-4-live` (same price; time to first audio > 3× shorter than 3.8, report §3.5).
- Pipecat 1.12 and 1.18.0 check the model version with `== 3`, so Gemini 4 falls into the 2.5 path; `main` uses `>= 3`.
  That check is one symptom, not the whole dependency. Before switching the model, the builder (own task, first):
  1. lists every branch in Pipecat's Gemini Live service that depends on the model name or version (activity
     start/end, audio formats, thinking and affective settings, session resumption, context compression, VAD
     parameters) and what each does for Gemini 4;
  2. upgrades Pipecat to the first release that treats 4 as ≥ 3, or vendors a minimal override in our subclass if none
     is released, porting what we touch privately (`_ready_for_realtime_input`, the pre-roll widening in
     `PiSpeechTurns`, the frames listed in `_QUADROS_FIM_DE_FERRAMENTA`);
  3. runs the full suite plus fake-socket tests of each listed branch on 3.8 and on 4.
  The model switch is a separate, later task.
- The voice model is an existing select (`voice-settings.json`, `voice_settings.py:65–68`): the release adds Gemini 4
  to its options, makes it the default, and migrates a saved 3.8 to Gemini 4 once (the owner asked for the migration);
  choosing 3.8 again afterwards is respected. Said in the release notes.
- Risk read from the code: deliveries and reminders that open with her speaking may stay mute. A paid check (a handful
  of sessions: opening message, delivery, tool call, barge-in) needs the owner's OK with size and an estimate in R$.

### Part 8: labelling page (C3)

- An admin-only panel of the F.R.I.D.A.Y. integration (same pattern as the Jarvis Logbook panel), behind the Home
  Assistant login **(owner, D7)**.
- Lists short clips around events, never the continuous recordings: activations, near-misses and barred wake words,
  windows dropped or trimmed by the gate, guided sessions, Echo comparison sessions. Sources: the satellites' nightly
  uploads and the gate's audio on the VM (7 days).
- Each clip: play, and four questions, all with "don't know": who spoke (owner / second resident / visitor / TV /
  nobody); was it for her (yes / no / can't tell); was the wake word really said (yes / no); did the request arrive whole
  (whole / cut at start / cut at end / TV attached).
- Labels are stored on the server (append-only NDJSON: clip id, answers, who labelled, when) and feed the measurement
  scripts. Clip audio is served by the server agent to the panel only; nothing leaves the house.

## Acceptance before merge (no shadow phase, so this is the gate)

1. **Turn replay.** A replay tool feeds recorded audio through the real arbiter code with the shipped re-ask policy and
   the Pi's detector as shipped (Silero 6.2 or today's), Pi candidates simulated from that detector:
   - the 40 dialogues of report §3.2 (kept in `/srv/nobackup/stdemo` until merge; task #10 must not delete them):
     ≤ 6 of 40 split (target 2), median ≤ 0.9 s, p90 ≤ 1.2 s (D1);
   - the "Friday" + pause cases of 08–11/12, cut from the living-room ambient recordings (08:00–22:00 only; cases
     outside that window are dropped): 0 end as an empty wake;
   - **living room with the TV on:** the 04/12 guided requests (TV talking) through the same replay, with the Pi's
     detector fed as in production: no request split more than today, turn end p90 ≤ 1.2 s plus the gate's hold.
2. **Speaker gate.** On the 04/12 guided set at the production operating point: ECAPA bars fewer of the owner's
   windows than CAM++ (both numbers in the PR). Conversation reference: TV acceptance no higher than the profile's.
3. **Learned voices dry run.** Parts 6's criteria and clustering over the last two weeks of real MK2 conversations:
   no cluster forms from TV or from a source nobody can name (the owner listens to one window per cluster).
4. **Short commands and late TV.** Replay cases "Friday" + a one-word command (cut from the ambient recordings or recorded
   for the test) end at the normal delay, never as `grace_empty`; a turn where the TV starts after the wake word is
   marked not quiet by the room report.
5. **CPU at turn end.** Two concurrent replays with both models loaded (v1-mini in the gateway, ECAPA in the server
   agent) and the VM's usual load: gate verdict latency p99 < 1.0 s (`PRAZO_S`), so it never fails open for CPU.
6. **Golden test** of the LiveKit adapter, and unit tests for every rule of Part 2 and every row of Part 4.

Live, on the alpha, the turn log (below) gives per day: turns, split turns (an end followed within 2 s by speech that
opens a new turn), delay percentiles, source of each end, fallbacks, gate fail-opens.

## Logging

One line per turn decision in the gateway log: `turn_id`, `source` (`model` / `guardrail` / `grace_empty` /
`gate_trim` / `gate_drop` / `gate_short` / `green` / `pi_fallback` / `hard` / `fail_open`), model probability and call
time, `silence_s` at decision, delay from the Pi's silence start to Gemini's activity end. The Pi logs `end_candidate`
and `turn_decision` with its own clock. Learned voices log creation/merge/expiry. No transcripts in these lines.

## Failure modes

| Failure | Behaviour |
|---|---|
| Satellite or gateway on the previous release | handshake fails → today's path on both sides |
| Gateway alive, arbiter not answering | Pi fallback at 2.0 s of silence (slower than today's 0.8 s; logged as `pi_fallback`) |
| VM down | no conversation, as today |
| Model fails to load or errors | `fail_open`: end at 0.8 s of silence |
| Model switched off (state file) | `model_off`: end at 0.8 s of silence, everything else unchanged |
| Model slow (two satellites) | waits on the lock; the guardrail and the Pi fallback bound the delay |
| Proposal stale (speech resumed) | ignored by `silence_s` sequence and turn id |
| Speaker gate agent down | today's fail open (forward everything) |
| ECAPA re-enrolment fails | profiles missing = gate fail open, as today with a missing model |

## Licensing

- `livekit-local-inference` ships under the LiveKit Model License (framework-only use, no training other models on its
  outputs). Use inside Pipecat is covered by the owner's written permission (D2), kept outside the repo. The repo's
  third-party notes say the model is used under a permission from LiveKit and is downloaded at image build time;
  weights are never committed. Nothing here trains on the model's outputs.
- SpeechBrain ECAPA (`spkrec-ecapa-voxceleb`): the builder records its license in the third-party notes.

## Left to the builder

Module and class names; the replay tool's shape; the clustering library; ONNX vs PyTorch for ECAPA (within the
equality rule); how the handshake rides the connection body and response; the release notes text (in the open v0.4.16
file).

## Release notes impact (v0.4.16)

- Behaviour changes: requests are no longer cut at the first pause; "Friday" + pause no longer gets a greeting; the
  office satellite's turns are ended by the server; `end_of_speech_pause_s` now applies only where the server cannot
  judge; the green button keeps the conversation open and interrupts her; a button pressed while muted sounds an error;
  quiet-room visitors pass in follow-ups and voices are learned; the voice model moves to Gemini 4 (a saved 3.8 is
  migrated once).
- **Breaking → the release is 0.5.0, not 0.4.16** (`docs/releasing.md`: losing a stored value is breaking, and before
  1.0 a break bumps `0.MINOR`). Stored values this release drops: the CAM++ voice-calibration thresholds and the online
  voice means (re-learned from use), and a saved voice model of 3.8 (migrated to Gemini 4 once). Step for the owner:
  none required; the voice calibration command can be run again for a threshold fitted to the room. The open
  `v0.4.16.md` notes (#87) become `v0.5.0.md` and the manifest goes to 0.5.0.
- House side: `friday_notices.yaml` already pushes every notice (nothing to change); the Telegram leg of D9 if the route
  chosen needs a house step.

