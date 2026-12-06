# TV-proof listening on the XVF3800 satellite (04/12/2026)

Owner decisions are marked **(owner)**; everything else is the builder's call and can be overturned. Evidence lives in
the research notes `/config/docs/research/research_notes/2026-11-29-anchor-gate/RESULTS.md` (sections dated 04/12).

## Why

With the living-room TV talking, the MK2 (XVF3800) fails in two places:

1. **The wake word does not fire.** Friday detected 8 of 43 calls in the 04/12 guided sessions with the TV on, and
   6 of 6 with the TV paused. A live test on 04/12 (15:01–15:05) showed the cause is mostly the audio, not the model:
   outside a conversation the wake word listens to channel 1 = the board's auto-select (`AUDIO_MGR_OP_R 7 3`), which
   follows the loudest talker, the TV. From the sofa, the caller arrived at ~0 dB over the TV and scored ≤ 0.06. A
   fixed beam aimed at the caller (178°) gave +4–5 dB, scores up to 0.60 and 2 of 5 live detections. From the door
   (same side as the TV) no beam helped.
2. **The TV leaks into the conversation.** It keeps a turn open after the caller stops and its speech becomes part
   of the request, or becomes a new "request" in a follow-up turn.

Today the household mutes the satellite to get through. The owner wants a request made with the TV on to be
accepted, and accepts ~3 s of extra latency on every turn for it **(owner)**.

## Goals

- G1. The wake word fires from the usual places in the room with the TV talking, at least as often as today
  everywhere else (no position gets worse).
- G2. The audio that reaches Gemini is the voice of a known household member: TV (or any other voice) after the
  caller stops is cut, and follow-up turns that are only TV are dropped.
- G3. Nothing changes on the Jabra satellites (MK1) or in shadow mode semantics.
- G5. **No dependency on Home Assistant (owner, 04/12).** The satellite's internal processes keep working with HA
  down; nothing in this design reads HA state.
- G4. Every decision is logged so the alpha can be judged from the logs, and every invisible state change is told
  to the owner (Part 4).

## Non-goals

- Retraining the wake-word models (later, only after G1 ships: training on a TV-dominated signal is wasted).
- Calling from the door with the TV on. Caller and TV share a direction there; no beam separates them and the voice
  check rejects 63–75% of the door windows. Known limit, not a target.
- The TV-direction learning of draft PR #66 (two-beam mode); this design does not use the TV direction.
- Visitors in follow-up turns (they have no voice profile; see D3).

## Anti-goals (failure even if it "works")

- **Different treatment between wake words.** Every rule here applies to every wake word (Friday, Sexta-feira, any
  future one) identically: same beams, same detector rules, same gate.
- **Losing the caller's first request.** The wake word proves someone called; the first turn is never discarded.
- **Starving the capture thread again** (the #73 bug): no new work on the capture/reader thread.
- **A dead gate muting the house:** any gate failure forwards the audio as today.

## Owner decisions

- D1 **(owner, revised 04/12)** Gate approach 3: hold **every** turn, the first one after the wake word included,
  until a voice verdict (~3 s extra), **always**, with or without the TV. Holding the first turn is what keeps the TV
  out of the request: a live stream would already have sent the TV tail before the gate could cut it.
- D2 **(owner)** First turn after the wake word with no matching window: forward it anyway (option 1).
- D3 **(owner)** Who is accepted: anyone who did voice learning ("aprendizagem de voz") on that satellite (option a).
  a second resident does hers; visitors are not accepted in follow-up turns.
- D4 **(owner)** Wake word on two beams: today's auto-select plus a fixed "listening" beam aimed away from the TV;
  either one can wake (option 1).
- D5 **(owner)** The listening direction is learned by the satellite, not configured.
- D6 **(owner)** Shipped straight to alpha (no shadow phase). The MK2 moves to the alpha channel and takes the risk.

## Approaches considered

| Area | Options | Chosen |
|---|---|---|
| Gate | 1. close the turn by voice and filter follow-ups, hold only follow-ups; 2. forward everything and undo the reply; 3. hold every turn until a verdict | **3 (owner)**: simplest and safest against the TV; 2 lets the TV trigger actions before the undo |
| Who passes | a. anyone with voice learning; b. only the owner; c. anyone, turn closed early | **a (owner)** |
| Wake beam | 1. detector on two beams (auto + fixed listening beam); 2. single fixed beam on the sofa | **1 (owner)**: never worse than today; 2 hurts other positions |
| Listening direction | setting on the device page; learned from wake directions | **learned (owner)** |
| Voice model | CAM++ profile; ERes2Net; trained pVAD | **CAM++** (builder): best or tied in every 04/12 measurement, 28 ms per 3 s window on the VM; pVAD fails on day-to-day audio |

## Design

### Part 1: wake word on two beams (satellite program, XVF only)

- **Idle routing.** Outside a conversation, channel 0 (today the conference output `AUDIO_MGR_OP_L 8 0`, used only
  inside conversations) carries a fixed beam aimed at the listening direction θL:
  `AEC_FIXEDBEAMSAZIMUTH_VALUES [θL, θL]`, `AEC_FIXEDBEAMSONOFF 1`, `AUDIO_MGR_OP_L 6 0`. Channel 1 stays
  `AUDIO_MGR_OP_R 7 3` (auto-select), exactly as today.
- **Conversation routing is unchanged.** When a conversation opens, the existing lock logic (`doa.TravaFeixe`) takes
  over both channels as today. When the beams are released (`soltar`) the idle routing above is restored instead of
  `8 0` + fixed beams off. `xvf_link.apply_startup` applies the idle routing at program start.
- **Bench check before code (builder, blocking):** with `AEC_FIXEDBEAMSONOFF 1` the board's auto-select may choose
  among the fixed beams instead of the focused ones. Measure on the MK2 (TV on, 2 min each) that channel 1 with fixed
  beams on is not worse than with them off (wake scores of the same calls, noise floor). If it is worse, choose
  another source for the second beam and record the ruling in the plan; do not silently change channel 1.
- **Second detector.** A separate worker (process preferred; a thread is acceptable only if it is measured not to
  slow the capture) runs the full wake-word stack on channel 0: the same models, thresholds, voice check
  ("sem_voz"), patience, music tolerance and shadow rules as channel 1. The capture/reader thread only enqueues
  channel-0 chunks. A wake on either beam is one wake; two detections within 1.5 s are one event. The event (and the
  `eventos_palavra.ndjson` line) records `beam: "auto" | "listen"` and both beams' peak scores.
- **Level.** The fixed beam came out ~11 dB lower than auto-select on 04/12. The worker applies a fixed digital gain
  before the detector, clip-safe, with the value measured on the bench (same calls, both beams) and stored in the
  satellite config; it is never adjusted per wake word.
- **Overload guard.** If the capture rate (`captura_taxa`) falls below 0.98 or the worker queue backs up beyond 1 s of
  audio, the second detector is switched off, the routing returns to today's, and one log line says why. It retries
  after 10 min. Measured on 04/12: the detector takes ~60% of one core; the Pi 3 has 4 cores, 73% idle. The MK2 has
  a history of under-voltage (`pitfall_mk2_subtensao`): watch `get_throttled` during the alpha.
- **Shadow and recordings.** Activation and context clips are written from the beam that woke. The ambient recording
  stays on channel 1.

06/12 fix: a conversation without Pi-driven turns (for example with **Only the wake word interrupts** off) also records
the caller's direction, at its first speech start. Her own voice does not count.

### Part 2: learned listening direction

- **Source:** the free-beam direction already logged at every wake (`wake_direction.free_deg`, #71), from wakes that
  became a real request (a user turn reached the gateway, or a shadow wake that passed the voice check).
- **Rule:** circular mode of the last 7 days (bins of 10°, smoothed), with at least 10 samples. Re-learned once a day
  and at program start. Until there are 10 samples, the second beam stays off (today's behaviour).
- **One beam, one direction.** If the household calls from two clusters (left and right side of the sofa), the beam
  aims at the biggest; the second cluster is logged so a later iteration can use the second fixed beam slot.
- **Visible, not editable:** the satellite reports θL and the sample count to the integration, shown read-only on the
  device page. The owner does not have to set anything.

### Part 3: voice gate on the VM (voice gateway + server agent)

- **When it acts (owner, 04/12):** always, on XVF satellites with Pi-driven turns. No TV signal is used and nothing
  is read from Home Assistant. With the TV off the voice still passes, after the hold.
- **Hold and verdict (D1).** At `speech_started` of every turn, the first one included, the gateway holds the turn's audio instead of forwarding it. When
  3.0 s of audio exist (or the turn ends first, with ≥ 1.5 s), it scores the window(s) against the household profiles:
  - **Accepted** (best score ≥ threshold): the held audio is forwarded and the rest streams live; 3 s windows with a
    1.5 s hop keep being scored. When the windows after the last accepted one stay below the threshold for 3 s, the
    gateway ends the turn (activity end) and drops audio until the Pi's stop (superseded in part by the 05/12 decision below). The tail of TV after the
    caller stops never reaches Gemini.
  - **First turn after the wake word, nothing accepted (D2):** the whole held turn is forwarded, as today (late by
    the hold).
  - **Follow-up turn, nothing accepted:** dropped. Gemini never hears it; no sound plays; the conversation's idle
    timer runs as today.
  - **Follow-up turn shorter than 1.5 s** (too short to judge: "sim", "obrigado"): forwarded (builder call).
- **Profiles (D3).** One CAM++ profile per person from the voice-learning recordings of that satellite (the server
  agent's enrollment already reads them; its model changes from ERes2Net to CAM++). The score is the best over all
  profiles. Each profile is refined online with the windows of its own accepted turns (the "perfil online" that
  measured best), with a cap on drift (only windows ≥ threshold + 0.05, running mean, enrollment kept as the anchor).
- **Pre-merge measurement (builder, blocking):** replay the 04/12 guided sessions (posição E, B–D) with the enrolled
  profiles instead of the automatic profile used in the study. Pass if, at 3 s, the caller's window rejection outside
  the door is ≤ the automatic profile's (E 48%, B 0%, C 25%) and requests with ≥ 1 accepted window ≥ 8 of 9 (E) and
  26 of 30 (B–D). Otherwise stop and report before shipping.
- **Threshold.** Per satellite. The initial value is the study's DEV threshold for CAM++ at 3 s (0.47 for B–D's
  scoring rule; the builder confirms the exact value in `res_ambVer3_campplus.json`). A device-page button
  "Calibrate voice check" (60 s with the TV talking and nobody speaking) sets it so 5% of the TV windows pass; the
  result and its window count are logged. Builder call: automatic calibration from ambient audio was rejected because
  household talk in the room (04/12, 300–400 s) would pass as "TV".
- **Failure:** server agent unreachable, no model, no profile, or a score later than 1 s → forward as today
  (fail open), one warning per conversation.
- **Logging:** the conversation record's `speakerGate` becomes the acted verdict per turn: held ms, windows and
  scores, best profile name, action (`forwarded`, `trimmed_at_s`, `dropped`, `fail_open`).
- **05/12 owner decision: audio with no recognised voice is noise.** It must not mix into the request and must not
  hold the turn. The timing rules above stay (the Pi's 1.5 s caller silence, the 60 s turn cap, the 3 s close after
  the last accepted window: a closer one would split sentences, since the owner's own voice is rejected 20–35% of
  the time). On top of them: (A) a first turn with no accepted window after 6.0 s of audio is sent whole, starts,
  and streams live, unfiltered, until the Pi's stop (action `forwarded_first_no_match`); a first turn shorter than
  6 s keeps the rules above. (B) A follow-up with no accepted window after 6.0 s of audio is dropped as one record,
  and the next audio starts a new follow-up. (C) A close (`trimmed` or B) while the Pi's turn is still open does not
  swallow the rest: the next audio opens a new follow-up segment, starting 0.5 s before its first accepted window,
  with its own record; the wake word stays on the first turn, and the Pi's stop only ends the active segment.

### Part 4: owner notices for invisible state changes (owner, 04/12)

The owner wants to know when a part of this design that he cannot see changes state, without digging into logs. One
push notification **to the owner only** (`notify.mobile_app_iphone_de_<person>`), in plain Portuguese, per change:

| Change | Text carries |
|---|---|
| Listening beam turned on for the first time (θL learned) | direction, number of calls it came from |
| Listening direction moved by more than 20° | from → to, samples |
| Listening beam switched off by the overload guard, and back on | the reason (capture rate or queue), when it retries |
| Bench routing fallback used (if the bench chose another source) | which source |
| Household voice profiles changed (someone enrolled or removed) | who is recognized now |
| Voice-check threshold calibrated, or calibration refused | old → new value, windows used, or the reason |
| Voice gate failing open (VM service unavailable) | since when; one notice when it starts and one when it recovers |
| Voice gate switched off or on from the device page | who/when (a confirmation) |

- **Rate:** at most one notice per type per hour; changes in between are summed in the next one.
- **No quiet hours (owner, 04/12):** push only, sent when it happens, day or night.
- **Path:** the satellite and the server agent record each change as an event in their own state (it survives a
  restart). The integration turns new events into a `friday` event in HA, and a package automation sends the push.
  HA only *reads* these events: with HA down nothing in the satellite changes, and the notices pending are sent when
  it comes back (builder call: queued events are kept for 7 days).
- Each notice is also a line in the satellite/agent log, so the alpha can be audited from the logs.

### Part 5: traceability, with the Pi's budget in mind (owner, 04/12)

The owner wants events that help later (e.g. which of the two beams fired each activation). The Pi 3 is the
constraint: CPU (the capture lesson of #73), the SD card (writes and wear) and journald. Rule: **the Pi logs per event
and per hour, never per audio chunk or per DoA poll**; anything per window or per turn is computed and stored on the
VM, which has room.

**Kept on the Pi** (all appended to files that already exist, or to the journal, as one JSON line):

| Event | Fields | Volume | Why it is worth it |
|---|---|---|---|
| Every wake and near-wake (`eventos_palavra.ndjson`, existing line) | + `beam` (`auto`/`listen`/`both`), peak score on **each** beam in ±1 s, `free_deg`, θL in use, gain applied, `activation_id` | tens per day | answers "which beam woke", and shows the beam that missed by how much: the data for retraining and for tuning the gain |
| Activation clip from **both** beams (3.5 s each) | the second beam's clip next to the existing one; the 30 s context stays from the beam that fired only | ~110 KB more per wake | the same call heard by both beams: the cheapest dataset there is for the retraining |
| Hourly summary (journal) | per beam: wakes, near-wakes, max score; min capture rate; max worker queue (s); worker CPU %; `get_throttled`; listen beam on/off minutes | 24 lines a day | shows overload and under-voltage trends before they hurt, and compares beams over days |
| State changes (journal + Part 4 notice) | θL learned/moved, guard off/on, routing applied/failed, calibration | rare | the audit trail behind each notice |
| Daily θL relearn (journal) | 12-sector histogram of `free_deg`, samples per beam | 1 a day | lets us see the right side of the sofa appear as a second cluster |

**Kept on the VM** (voice gateway and server agent, in the existing conversation records):
- Per turn: `activation_id` (joins the Pi's wake line to the conversation), held ms, every window's best score and
  profile, threshold in use, action (`forwarded`, `trimmed_at_s`, `dropped`, `fail_open`), and the extra latency
  until the first audio reached Gemini.
- Dropped and trimmed audio (the parts Gemini did not hear), kept 7 days under the existing retention rules (builder
  call): it is what answers "why was I ignored?".
- Daily: profile drift per person (cosine of today's profile vs the enrollment), threshold.

**Rejected, too costly for the Pi or redundant:**
- Per-chunk (80 ms) or per-window scores of both beams on the Pi: 25 lines/s into journald, CPU and SD wear for data
  the hourly summary and the per-event peaks already carry.
- Per-poll DoA azimuths (8 Hz): already read for the lock, but logging them is constant SD writes; the wake line
  carries the direction that matters.
- A second continuous ambient recording (channel 0): it would double ~1.9 MB/min of SD writes from 08:00 to 22:00 for
  little gain over the two activation clips.
- Voice-gate scoring on the Pi: it runs on the VM by design.

## Answers to the builder check (04/12)

Builder calls unless marked; the owner can overturn any of them.

1. **CAM++ model.** The study used `campplus.onnx` from sherpa-onnx (VM `<vm-home>/anchor-study-20261129/models/`,
   md5 `002859eb1eeff2931e639223f27ce5d1`, sherpa-onnx 2.0.3, 1 thread). The plan adds it to
   `tools/speaker_gate/fetch_model.sh` next to ERes2Net and checks that md5. The study thresholds are per window length; the
   gate uses 3 s windows, so its threshold is the 3 s one (`thr_dev` of `MK2|L3.0|auto_batch|tvoff` = 0.47 in
   `res_ambVer3_campplus.json`), not the shadow gate's 0.44 (ERes2Net, 1.5 s). Today the VM has no
   `/srv/friday/state/speaker-gate/` at all: the shadow gate never had a model or an enrollment. Fetching the model
   and enrolling the MK2 are part of the rollout, and the enrollment embeddings are computed with CAM++.
2. **TV signal: none** (owner, 04/12). The gate acts on every turn and reads nothing from HA, so HA being down
   changes nothing. The gate needs only the VM's server agent; if that is unreachable the audio is forwarded (fail
   open). The voice gateway on the same VM is needed for any conversation anyway.
3. **Bench check fails** (fixed beams on make channel 1 worse and no other source works): stop and report to the owner
   before writing Part 1. The owner said the beam is solved together with the gate, so shipping only the gate is the
   owner's decision, not the builder's. The bench needs the owner for live calls (as the 04/12 test did). The plan
   ships a script and a short protocol, and the work waits for his run.
4. **Gain.** One value per satellite, applied only to the second detector's input. The clips written from the
   "listen" beam carry the raw audio plus the gain value in the event line.
5. **During a conversation** the second detector is paused, because channel 0 is the conversation audio then. It is
   paused on the lock/conversation start and resumed when the idle routing is restored, and its queue is dropped on
   pause. A wake during a conversation (barge-in) uses channel 1 as today. Tests asserting the old release values are
   updated to the new idle routing.
6. **θL samples** use the free-beam direction at wake time (`free_deg`), whichever beam fired, from wakes with ≥ 3
   free samples. The free beam is independent of the listen beam, so the loop does not feed itself directly. Positions
   away from θL may still wake less, so the daily log line reports how many samples come from each beam.
7. **First turn: held (owner, 04/12).** Every turn is held, the first included; see D1.
8. **Only one profile** (before a second resident does her voice learning) is fine. Her follow-ups are dropped
   until she does it. This is the consequence of D3, and the release notes say so.
9. **Calibration button:** an integration button entity → server agent route. The agent reads the last 60 s of that
   satellite's ambient recording (already on the VM) after the button's 60 s. With fewer than 20 speech windows (TV
   quiet), it refuses, keeps the old threshold and logs the reason.
10. **Scope:** by hardware: every XVF satellite with Pi-driven turns. A per-satellite switch on the device page
    turns the gate off (fail-safe for the alpha); its value lives in the satellite's own config, so it also holds with
    HA down.

## Constraints

- Satellite code goes through the repo, CI and an alpha release (OTA). MK1 (Jabra) must not change.
- No new work on the capture thread; jobs on the Pi never in parallel with heavy jobs.
- No paid-model trials are needed; all checks are offline replays or live tests by the owner.
- Release notes in English, owner-facing, written for translation (see `writing-friday-release-notes`).

## Left to the builder

File layout, worker IPC, the exact smoothing of the direction histogram, the gateway buffering mechanics with the
existing preroll, and the order of tasks, as long as the two blocking checks (bench routing, profile replay) come
before the code that depends on them.

## Promotion gate (draft for the release notes)

- MK2 on alpha, TV on Globo at volume 25–30: 10 calls from the left side of the sofa, 10 from the right side, 5 from
  the corridor. Wakes per position vs the 04/12 baseline; no position worse.
- Same calls with the TV off: wakes not worse than today; every reply arrives at most ~3 s later than today.
- 5 requests with follow-ups from the sofa with the TV talking: the logged turns show the TV tail trimmed and TV-only
  follow-ups dropped; the replies match what was asked.
- 3 requests by a person without voice learning: the first turn always reaches Gemini.
- 24 h of logs: overload guard never tripped, no capture overrun, no throttling.
