# Turn arbiter and voice identity (v0.5.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The VM decides when a caller's turn ends (LiveKit v1-mini, grace after the wake word, gate ends) while the Pi
proposes and keeps its limits; the voice gate moves to ECAPA, accepts the conversation's caller and learns new voices;
the MK1 green button stops closing conversations; the voice moves to Gemini 4 Live; a labelling page ships.

**Architecture:** A pure decision core (`voice_gateway/turn_arbiter.py`) fed by new Pi messages over the existing RTVI
data channel and by the voice gate's verdicts; it calls a LiveKit adapter (`voice_gateway/turn_model.py`) once per
pause and drives the existing `PiSpeechTurns` stop path. The Pi gets a proposal mode in `DetectorFala` and a per-turn
room report. Voice identity stays in the server agent (`speaker_gate.py`), with a new learned-voices module beside it.
A capability handshake keeps a mixed fleet on today's path.

**Tech Stack:** Python 3 (Pipecat in the `friday` image, aiohttp server agent, Pi program on Debian 13), SpeechBrain
ECAPA (ONNX), `livekit-agents` + `livekit-local-inference`, Silero VAD 6.2, Home Assistant custom integration (panel).

**Spec:** `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md` (read it whole before any task).

## Global Constraints

- Repo `/config/dev/ha-friday`; work in the worktree `/homeassistant/dev/ha-friday-wt-turnarb`, branch
  `feat/turn-arbiter-identity` created from `docs/turn-arbiter-design` after `git fetch` and a rebase on `origin/master`.
- Release number **0.5.0** (breaking: stored values dropped). Notes file `docs/release-notes/v0.5.0.md` (renamed from
  `v0.4.16.md`); manifest `0.5.0`. One PR, **ready** (not draft), merged and tagged only after the owner's OK.
- **No new Home Assistant settings** (switch/select/number). The voice model select already exists and only gains an
  option. **No shadow mode**: every piece ships on.
- Nothing edited in production; tests: `bash scripts/test-all.sh` must print `ALL GREEN` before each task's commit
  that touches more than one component (unit suites per task otherwise). Temp files only under `$TMPDIR`.
- Values pinned by the spec: `proposal_pause_s` 0.5; candidates every 0.25 s (3 frames of 80 ms); arbiter guardrail
  1.2 s (owner, 14/12; was 1.5); Pi fallback absolute at `silence_s` 2.0, **3.0 while the turn is in the grace** (owner, 15/12); `grace_s` **3.0** (owner, 15/12; was 2.0; 5 s considered and rejected as premature); wake-word end = Pi detection time + 0.1 s, speech counts for the grace from that end **+ 0.3 s** (owner, 15/12); model
  threshold = package value for `pt` (0.3074 in 0.3.2); fail_open / model_off end at `silence_s` ≥ 0.8; model calls
  ≤ 2 at once, the library's own two threads each (owner, 14/12); quiet room = turn `floor_dbfs` ≤ −50 dBFS, off-beam energy below the TV level, no music.
- State file for the model: `/srv/friday/state/turn-model-mode`, content `on` | `off`, missing = `on`, read at the
  start of every conversation.
- Learned voices: cluster cut at the gate threshold; profile at ≥ 6 windows, ≥ 3 conversations, ≥ 2 days; merge at
  cosine ≥ threshold + 0.1; expiry 30 days; no audio stored.
- New routes, folders, variables and notice kinds in English; owner-facing texts in Portuguese, plain, first person,
  no mechanism words ("satélite", "modelo", "servidor") in anything a model reads (skill designing-for-friday §14).
- Never print secrets (tokens under `/srv/friday/state/`, `local.env`, `satellites.json`); satellite data only via
  `/share/friday/sat_info.sh`.
- Never two heavy jobs on a Pi; heavy measurement on the VM at `nice 15` unless the owner allows the whole machine.
- Paid Gemini runs only with the owner's OK (size + estimate in R$).
- Keep `/srv/nobackup/stdemo` (40 dialogues) and `/srv/nobackup/voicelock2` (04/12 guided set, `gui2.pkl` ECAPA
  reference vectors) until merge.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; PR body ends with
  `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.

## Review Focus

1. **A short command right after the wake word** ("Friday, luz", ~0.3 s, sometimes in the same Pi segment as the wake
   word) must end at the normal delay, never `grace_empty` — Task 4 test `test_short_command_in_wake_segment_leaves_grace`.
2. **A stale proposal after speech resumed** (data channel late against audio) must not end the turn — Task 4 test
   `test_candidate_from_older_pause_is_ignored`.
3. **A conversation where only one side speaks the protocol** (old MK1 on stable, new gateway; or the reverse) keeps
   today's behaviour, turns end — Task 6 test `test_no_handshake_keeps_server_vad` and Task 7 test
   `test_without_turn_protocol_pi_closes_at_pause`.
4. **The TV or a phone video starting after "Friday"** must keep the turn out of learned voices and out of the
   conversation reference — Task 7 test `test_room_report_flags_tv_started_mid_turn`, Task 13 test
   `test_turn_with_loud_room_report_is_not_collected`.
5. **Two satellites closing turns at once** must not wait on each other's model call — Task 5 test
   `test_two_predictions_run_concurrently`.

---

## Phase 0: release frame

### Task 1: Move the open release to 0.5.0 (model: sonnet) — DONE 8e9412c

**Files:**
- Rename: `docs/release-notes/v0.4.16.md` → `docs/release-notes/v0.5.0.md` (title `# F.R.I.D.A.Y. 0.5.0: …`)
- Modify: `custom_components/friday/manifest.json` (`"version": "0.5.0"`), any other place
  `tests/test_versioning.py` checks.
- Test: `tests/test_versioning.py`, `scripts/test_check_release_notes.sh`, `python3 scripts/public_surface.py`

- [x] **Step 1:** `git mv` the notes file; keep its #87 content; add the empty sections the skill
  writing-friday-release-notes requires (`## Breaking changes` with a placeholder line "Filled by Task 16",
  `## Behaviour changes`, `## House side`).
- [x] **Step 2:** Bump the manifest; run `python3 -m pytest tests/test_versioning.py -q` (or the repo's unittest
  equivalent) and `bash scripts/test_check_release_notes.sh`. Expected: pass.
- [x] **Step 3:** Commit `chore: open v0.5.0 (carries #87)`.

## Phase A: Pipecat and Gemini 4

### Task 2: Pipecat audit and Gemini 4 path (model: opus) — DONE b770090: stays on 1.12.0, subclass in gemini_compat.py

**Files:**
- Create: `docs/notes/pipecat-gemini-version-branches.md` (the audit: every branch on model name/version in Pipecat's
  Gemini Live service, file:line in the new version, what it does for 3.8 and for 4)
- Modify: `server/image/Dockerfile:23` (`pipecat-ai[...]==<new>`), `voice_gateway/requirements.lock`
- Modify as needed: `voice_gateway/whisper_mode.py` (`PiSpeechTurns`), `voice_gateway/bot.py` (uses of
  `_ready_for_realtime_input`, `_user_audio_preroll_secs`, `GeminiVADParams`, `_QUADROS_FIM_DE_FERRAMENTA`)
- Test: `voice_gateway/test_gemini_version_paths.py` (new)

**Interfaces:**
- Produces: `voice_gateway/gemini_compat.py` with `def is_gemini_3_or_later(model: str) -> bool` and, only if the
  chosen Pipecat release still compares `== 3`, a subclass hook that our `GeminiLiveLLMService` construction uses.

- [x] **Step 1:** Read Pipecat's Gemini Live service on PyPI for 1.12.0 and every later release; write the audit doc.
  Pick the first release where `gemini-4-live` takes the same path as 3.x; if none, keep the newest compatible release
  and plan the override.
- [x] **Step 2: Write failing tests** in `test_gemini_version_paths.py`, one per audited branch, with a fake websocket
  that records the setup message: for `gemini-3.8-*` and `gemini-4-live` the setup carries the 3.x-path fields
  (activity handling with VAD disabled, audio formats, context compression, session resumption) and not the 2.5 ones.
- [x] (replaced: no release takes the 3.x path for 4, so the pin stays on 1.12.0 and `gemini_compat.py` subclasses it) **Step 3:** Upgrade the pin and the lock; port private attributes our code uses (list each in the audit doc,
  with the new name or the replacement). Add `gemini_compat.py` only if needed.
- [x] **Step 4:** Run the voice gateway suite in the friday image (the `voice gateway` step of `scripts/test-all.sh`).
  Expected: all pass, new tests included.
- [x] **Step 5:** Commit (b770090, `build(voice): route Gemini 4 Live through Pipecat's 3.x path`).

### Task 2b: Image installs the voice gateway lock (model: sonnet) — DONE 1c13709

Owner OK 14/12. Pipecat stays at 1.12.0 (audit: `docs/notes/pipecat-gemini-version-branches.md`; upgrade deferred to
the next release, see `friday-evolucoes.md`). Today `server/image/Dockerfile` installs `pipecat-ai[...]==1.12.0`
without the lock, so every rebuild can float google-genai, aiortc, websockets, protobuf.

**Files:** `server/image/Dockerfile`, `server/image/install.sh` and the OTA image packaging
(`agents/server/friday_server_agent/ota/packages.py` if it builds the image context), `voice_gateway/requirements.lock`,
new `server/image/test_lock_used.sh`.

- [x] **Step 1 (VM, read only):** `docker exec friday /opt/pc/bin/pip freeze` vs `voice_gateway/requirements.lock`.
  If they differ, regenerate the lock from the running image (production is the reference: nothing changes on
  rebuild) and list the differences in the commit message.
- [x] **Step 2: Failing test** `server/image/test_lock_used.sh`: the build context contains the lock and the Dockerfile
  installs with `-c <lock>`; the pipecat pin equals the lock's.
- [x] **Step 3:** copy the lock into the image context (install.sh and the OTA package), install with
  `pip install -c requirements.lock "pipecat-ai[...]==1.12.0"`. Run the image tests and a throwaway build on the VM
  (nice 15, `docker build` to a scratch tag, removed after); `pip freeze` in it equals the lock.
- [x] **Step 4:** Commit `build(image): install the voice gateway lock`.

### Task 3: Gemini 4 Live as the voice model (model: sonnet) — DONE (b356e35). Step 3 (paid check) dropped by the owner on 14/12: he runs those checks himself, listed in the v0.5.0 promotion gate.

**Files:**
- Modify: `voice_gateway/models.py` (option + default), `voice_gateway/voice_settings.py` (one-time migration),
  `custom_components/friday/select.py` / `strings.json` / `translations/*` only if the option list lives there.
- Test: `voice_gateway/test_voice_settings.py`

**Interfaces:**
- Consumes: Task 2 (`gemini-4-live` takes the 3.x path).
- Produces: `migrate_voice_model(settings: dict) -> tuple[dict, bool]` in `voice_settings.py` (returns the new dict
  and whether it changed); the migration marker key `"migrated_to_gemini4": true` and `"model_before_gemini4": "<old>"`
  in `voice-settings.json` (the previous choice is kept in the same file, so going back is choosing it in the select).

- [x] **Step 1: Failing tests** `test_saved_38_migrates_once` (a saved 3.8 becomes `gemini-4-live` and the marker is
  set), `test_choosing_38_after_migration_is_kept` (with the marker set, 3.8 stays), `test_default_is_gemini4`.
- [x] **Step 2:** Implement; run `test_voice_settings.py`; commit `feat(voice): Gemini 4 Live by default, saved 3.8
  migrated once`.
- [x] (dropped by the owner on 14/12: listed in the v0.5.0 promotion gate) **Step 3 (owner gate, controller):** ask the owner for the paid check (4–6 sessions: opening message, a delivery,
  a tool call, a wake-word barge-in) with an estimate in R$; run it only after the OK; record the result in the PR.

## Phase B: the turn protocol

### Task 4: Pure turn arbiter core (model: opus) — DONE 9ee3095

**Files:**
- Create: `voice_gateway/turn_arbiter.py`
- Test: `voice_gateway/test_turn_arbiter.py`

**Interfaces:**
- Produces (no asyncio, no I/O):
  - `@dataclass(frozen=True) class Action: kind: str  # "ask_model" | "end"`; `turn_id: int`; `source: str = ""`;
    `pause_seq: int = 0`
  - `class TurnArbiter:`
    - `__init__(self, *, model_on: bool, threshold: float, grace_s: float = 3.0, guardrail_s: float = 1.2,
      fallback_pause_s: float = 0.8)`
    - `open_turn(self, turn_id: int, opened_by: str) -> None` — `opened_by` ∈ `"wake" | "green" | "follow"`
    - `on_candidate(self, turn_id: int, pause_seq: int, silence_s: float, since_open_s: float,
      spoke_after_wake: bool, forced: bool) -> list[Action]`
    - `on_speech_resumed(self, turn_id: int) -> None` (increments the expected pause sequence)
    - `on_model_result(self, turn_id: int, pause_seq: int, prob: float | None) -> list[Action]` (`None` = model error)
    - `on_gate(self, turn_id: int, verdict: str, turn_ended: bool) -> list[Action]`
    - `on_hard_end(self, turn_id: int, source: str) -> list[Action]`
    - `ended(self, turn_id: int) -> bool`
  - Sources: `model`, `guardrail`, `grace_empty`, `gate_trim`, `gate_drop`, `gate_short`, `green`, `pi_fallback`,
    `hard`, `fail_open`, `model_off`. One `end` per turn at most.

- [x] **Step 1: Write the failing tests** (each asserts the exact returned actions):
  - `test_first_candidate_asks_model_once` — candidate pause_seq 1, silence 0.5 → `[Action("ask_model", 1, pause_seq=1)]`;
    a second candidate of the same pause (silence 0.75) → `[]`.
  - `test_model_above_threshold_ends` — `on_model_result(1, 1, 0.31)` with threshold 0.3074 → `end/model`.
  - `test_model_below_threshold_waits_until_guardrail` — prob 0.2 → `[]`; candidate silence 1.0 → `[]`;
    silence 1.2 → `end/guardrail` (owner, 14/12; was 1.25 / 1.5).
  - `test_candidate_from_older_pause_is_ignored` — after `on_speech_resumed`, a candidate or model result with the old
    pause_seq returns `[]`.
  - `test_old_turn_id_is_ignored` — messages for turn 1 after `open_turn(2, ...)` return `[]`.
  - `test_grace_holds_until_speech_after_wake` — opened_by "wake", spoke_after_wake False, silence 0.5,
    since_open 0.9 → `[]` (no model call).
  - `test_grace_expires_empty` — spoke_after_wake False, since_open 2.9 → `[]`; since_open 3.0 → `end/grace_empty`
    (owner, 15/12; was 2.0).
  - `test_short_command_in_wake_segment_leaves_grace` — spoke_after_wake True with since_open 0.6 and silence 0.5 →
    `ask_model`.
  - `test_follow_turn_has_no_grace` — opened_by "follow", spoke_after_wake False → `ask_model`.
  - `test_green_forced_ends_now` — forced True → `end/green`, no model call.
  - `test_model_off_ends_at_point_eight` — `model_on=False`: silence 0.5 → `[]`; 0.75 → `[]`; 1.0 → `end/model_off`
    (first candidate with silence ≥ 0.8).
  - `test_model_error_fails_open_at_point_eight` — `on_model_result(..., None)` then candidate silence 1.0 →
    `end/fail_open`.
  - `test_gate_ended_turn_ends` — `on_gate(1, "dropped", True)` → `end/gate_drop`; `"trimmed"` → `gate_trim`;
    `"forwarded_short"` → `gate_short` (verdict names: read `voice_gate.py` and use the real ones).
  - `test_hard_end_wins_and_only_once` — `on_hard_end(1, "pi_fallback")` → `end/pi_fallback`; any later call → `[]`.
- [x] **Step 2:** Run `cd voice_gateway && python3 -m unittest -q test_turn_arbiter`. Expected: fails (module missing).
- [x] **Step 3:** Implement `turn_arbiter.py` with the signatures above (state per turn: pause_seq expected, model
  asked for this pause, last prob, ended).
- [x] **Step 4:** Run the test again. Expected: OK.
- [x] **Step 5:** Commit `feat(voice): turn arbiter core`.

### Task 5: LiveKit v1-mini adapter and hot switch (model: sonnet) — DONE 00f0df8, e745550

**Files:**
- Create: `voice_gateway/turn_model.py`, `voice_gateway/test_turn_model.py`,
  `voice_gateway/fixtures/turn_model_golden.wav` (a synthetic or licence-free clip, no household audio) and
  `voice_gateway/fixtures/turn_model_golden.json` (`{"prob": <recorded>, "package": "0.3.2"}`)
- Modify: `server/image/Dockerfile` (install pinned `livekit-agents` and `livekit-local-inference` into `/opt/pc`,
  download the model at build time into the image, never into the repo), `voice_gateway/requirements.lock`,
  `THIRD_PARTY_NOTICES.md` (or the repo's third-party notes file): LiveKit Model License + "used inside Pipecat under a
  written permission from LiveKit"; "no training on outputs".

**Interfaces:**
- Produces:
  - `MODE_FILE = "/srv/friday/state/turn-model-mode"`; `def model_mode(path: str = MODE_FILE) -> bool` (True unless the
    file's stripped content is `off`).
  - `class TurnModel:` `def __init__(self, max_concurrent: int = 2)`; `def load(self) -> None` (loads once, sets one
    intra-op thread per call, warms with one dummy call); `async def predict(self, pcm16: bytes, rate: int = 16000) ->
    tuple[float, float]` (probability, call ms; raises on failure); `threshold: float` (package `EOT_THRESHOLDS["pt"]`).
  - All LiveKit imports (including the private `_LocalTransport`) live only in this module.

- [x] **Step 1: Failing tests:** `test_mode_file_missing_is_on`, `test_mode_file_off_is_off` (content `"off\n"`),
  `test_golden_probability` (skipped outside the friday image; inside it, `predict(golden)` within 1e-3 of the JSON),
  `test_two_predictions_run_concurrently` (with a fake backend sleeping 0.2 s, two concurrent `predict` calls finish
  in < 0.35 s), `test_third_prediction_waits` (three calls with `max_concurrent=2` take ≥ 0.4 s).
- [x] **Step 2:** Implement; record the golden probability by running once in the image; run the tests in the image.
- [x] **Step 3:** Measure the call time (default two threads) on the VM (10 calls on a 6 s clip); write the median in the PR
  notes section of the plan's progress log. If it exceeds 300 ms, stop and tell the controller.
- [x] **Step 4:** Commit `feat(voice): LiveKit v1-mini adapter with a hot switch`.

### Task 6: Wire the arbiter into the gateway (model: opus) — DONE 92043af

**Files:**
- Modify: `voice_gateway/bot.py` (connection setup ~1298–1385, pipeline ~1837–1885, `ao_msg_da_pi` ~1918–1945,
  gate callback `avisar=`), `voice_gateway/satelite_modo.py` (message helpers), `voice_gateway/voice_gate.py` only if a
  hook is needed to observe verdicts.
- Create: `voice_gateway/turn_audio.py` (ring buffer of the current turn's PCM: `class TurnAudio: add(pcm: bytes);
  start_turn(); snapshot() -> bytes` keeping 0.5 s before the turn start).
- Test: `voice_gateway/test_turn_wiring.py`, `voice_gateway/test_satelite_modo.py`

**Interfaces:**
- Consumes: Task 4 `TurnArbiter`, `Action`; Task 5 `TurnModel`, `model_mode()`.
- Produces (messages, documented in `docs/protocol.md` under a new "Turn protocol" section):
  - Pi → VM client-messages: `speech_started {turn_id}`; `end_candidate {turn_id, pause_seq, silence_s, since_open_s,
    spoke_after_wake, forced, room}`; `speech_resumed {turn_id}`; `speech_stopped {turn_id, fallback: true, room}`.
    `room = {floor_dbfs: float|null, offbeam_db: float|null, music: bool}`.
  - VM → Pi: `sm.MSG_TURN_PROTOCOL = {"evento": "turn_protocol", "version": 1}` sent on client connect when the
    connection body has `turn_proposals: 1` and the conversation is in scope; `sm.msg_turn_decision(turn_id: int,
    source: str) -> dict` = `{"evento": "turn_decision", "turn_id": .., "decision": "end", "source": ..}`.
  - `sm.turn_proposals(corpo) -> bool`.
- In scope = `turn_proposals(corpo)` and not whisper and not (`entrega` or `timer` or `apresentacao`). In scope:
  `GeminiVADParams(disabled=True)` (MK1 included), `PiSpeechTurns` active, arbiter active. Out of scope: today's code
  path untouched.
- On `Action("end")`: `await turnos_pi.stopped()` then `avisar_pi(msg_turn_decision(...))`; on `ask_model`:
  `TurnModel.predict(turn_audio.snapshot())` in a task, result into `on_model_result`. The model is read through
  `model_mode()` once per conversation. Gate verdicts reach `arbiter.on_gate` through the existing `avisar` callback.
- Log line per end: `turn [<sessao>] id=<n> source=<s> prob=<p|-> call_ms=<ms|-> silence_s=<x> delay_ms=<ms>`.

- [x] **Step 1: Failing tests** (fakes for the RTVI messages, the Live service and the model):
  `test_no_handshake_keeps_server_vad` (body without `turn_proposals`: VAD params not disabled for MK1, no
  `turn_protocol` sent), `test_handshake_sent_and_vad_disabled_in_scope`, `test_whisper_and_delivery_out_of_scope`,
  `test_end_calls_stopped_then_tells_pi` (order: `stopped()` before the `turn_decision` message),
  `test_gate_drop_ends_turn_on_pi_side`, `test_pi_fallback_stopped_is_honoured`, `test_model_off_file_skips_model`.
- [x] **Step 2:** Implement; run the voice gateway suite in the image. Expected: all pass.
- [x] **Step 3:** Commit `feat(voice): the server ends caller turns (turn arbiter wired)`.

### Task 7: Pi proposals, turn ids and room report (model: opus) — DONE 70a1ddf

**Files:**
- Modify: `satellite/program/detectores.py` (`DetectorFala`), `satellite/program/friday_satelite.py` (reader loop
  ~2178–2215, `_agir("avisar_bot", ...)`, event dispatch ~620–760, connection body ~700–725),
  `satellite/program/maestro.py` (events `fala_pausa`, `fim_decidido`), `satellite/program/conexao.py` (nothing beyond
  `enviar_mensagem` if it suffices).
- Test: `satellite/program/test_detectores.py`, `satellite/program/test_maestro.py`,
  `satellite/program/test_turn_protocol.py` (new)

**Interfaces:**
- Consumes: Task 6 messages.
- Produces:
  - `DetectorFala(..., proposta_apos=None, proposta_cada=3)`: with `proposta_apos` set (frames; 0.5 s → 6) `alimentar`
    returns `"fala_pausa"` at `proposta_apos` silent frames and every `proposta_cada` after, until `para_apos` (set to
    25 = 2.0 s in protocol mode) returns `"fala_parou"`; `pausa_seq: int` increments per pause; `def encerrar(self) ->
    None` ends the current speech (next `alimentar` starts clean).
  - `class RelatorioSala` in `detectores.py`: `iniciar(); alimentar(floor_dbfs, offbeam_db, music); resumo() -> dict`
    (max floor, max off-beam, any music during the turn).
  - Maestro: `"fala_pausa"` changes nothing; `"fim_decidido"` behaves as `"fala_parou"` does today (sound, light,
    state, reply deadline).
  - Pi sends `turn_proposals: 1` in the connection body when the conversation is opened by the wake word or the green
    button, is not whispered, and `only_wake_word_interrupts` is on; uses proposals only after receiving
    `turn_protocol`. Applies `turn_decision end` through a thread-safe flag read by the reader loop before
    `DetectorFala.alimentar` (calls `encerrar()`).
  - `spoke_after_wake`: true once ≥ 2 speech frames are seen after the wake-word detection time + 0.1 s + 0.3 s (owner,
    15/12: the word's tail is not the request; `ANCORA_FALA_S`) in the first
    turn (always true in follow-up turns).

- [x] **Step 1: Failing tests:**
  - `test_detector_proposes_at_half_second_and_every_three_frames` (6 silent frames → `fala_pausa`, frames 9 and 12 →
    `fala_pausa`, frame 25 → `fala_parou`).
  - `test_speech_inside_pause_resets_sequence` (speech after a proposal → `pausa_seq` + 1 on the next pause, and the
    loop emits `speech_resumed`).
  - `test_without_turn_protocol_pi_closes_at_pause` (no handshake: `fala_parou` at `end_of_speech_pause_s`, no
    proposals sent).
  - `test_turn_decision_end_closes_like_today` (maestro gets `fim_decidido`; same actions as `fala_parou` today).
  - `test_fallback_is_absolute` (no `turn_decision`: `fala_parou` at frame 25 even if proposals were sent;
    `speech_stopped` carries `fallback: true`).
  - `test_turn_id_increments_on_barge_in_and_new_turn`.
  - `test_spoke_after_wake_counts_speech_in_wake_segment` (one Pi segment covering wake word + command: frames after
    wake end + 0.1 s count).
  - `test_room_report_flags_tv_started_mid_turn` (floor −60 at the wake, −40 two seconds later → `resumo()["floor_dbfs"]
    == -40`).
- [x] **Step 2:** Implement; run `cd satellite/program && python3 -m unittest -q`. Expected: `OK`.
- [x] **Step 3:** Commit `feat(satellite): propose the end of turn and report the room`.

### Task 8: MK1 buttons (model: sonnet) — DONE 42e84b7

**Files:**
- Modify: `satellite/program/maestro.py` (~434–453 `_cortar`/`_apos_resposta_cortada`, ~670–682 button handling),
  `satellite/program/friday_satelite.py` (~735–760: `enviar_silencio` only off the green path of protocol
  conversations; error sound when muted).
- Test: `satellite/program/test_maestro.py` (replace `test_botao_ouvindo_corta_e_fecha_depois_da_resposta`,
  `test_corte_sem_continuacao_mesmo_com_tempo`, `test_verde_ouvindo_mantem_o_corte_de_hoje`).

**Interfaces:**
- Consumes: Task 7 (`end_candidate forced`, turn ids, `fim_decidido`).
- Produces: maestro action `("avisar_bot", ("end_candidate_forced", None))` translated by `friday_satelite.py` into the
  `end_candidate` message with `forced: true`.

- [x] **Step 1: Failing tests** (one per row of the spec's Part 4 table):
  `test_green_while_caller_talks_ends_turn_keeps_conversation` (no `desconectar`, state stays a conversation state,
  follow-up window armed after her answer), `test_green_in_quiet_window_reopens_mic_and_restarts_window`,
  `test_green_while_she_speaks_interrupts_like_wake_word` (`parar_fala` + `cortar_fala`, new turn id),
  `test_button_while_muted_plays_error_sound` (green and red), `test_green_without_protocol_keeps_old_cut` (legacy
  path unchanged when the handshake did not happen), `test_red_unchanged_in_every_state`.
- [x] **Step 2:** Implement; run the satellite suite; commit `fix(satellite): green button ends the turn and keeps the
  conversation`.

### Task 9: Silero 6.2 on the Pi, if it fits (model: sonnet; measurement by the controller) — DONE b46e504 (Step 2a)

**Files:**
- Modify (only if it fits): `satellite/program/friday_satelite.py` (VAD source used by `_end_speech_prob`), the
  satellite vault manifest and assets for `silero_v6.2.onnx`, `satellite/program/test_*` touching the VAD.
- Create: `tools/satellite_measurements/vad_cpu_bench.py` (runs the current VAD and Silero 6.2 on 60 s of recorded
  audio at 32 ms frames, prints CPU % of one core for each).

- [x] **Step 1 (controller, MK2, light job, nothing else running on that Pi):** run the bench on the MK2 with the
  listening-beam worker up. Pass = Silero 6.2 costs ≤ 5% of one core more than today.
- [x] **Step 2a (pass):** swap the VAD for Silero 6.2 behind the same `prob` interface (keep the quiet-room gain and the
  caller/TV classification in front); test `test_vad_frame_interface_unchanged`; ship the asset through the vault
  manifest (satellite image propagation rule: master image next generation).
- [x] (not needed: Step 2a passed) **Step 2b (fail):** keep today's VAD; write "Pi keeps the current VAD" in the progress log; Task 10 then replays
  with it.
- [x] **Step 3:** Commit `feat(satellite): Silero 6.2 for end-of-speech` (2a) or the bench only (2b).

### Task 10: Turn replay and acceptance 1 (model: opus) — DONE 09990b7 (stopped on p90; owner chose 1.2 s, Progress log 14/12)

**Files:**
- Create: `tools/turn_replay/replay.py`, `tools/turn_replay/README.md`, `tests/tools/test_turn_replay.py`
  (synthetic audio only).

**Interfaces:**
- Consumes: Task 4 `TurnArbiter`, Task 5 `TurnModel`, Task 7 `DetectorFala` (imported from `satellite/program`), the
  Pi's VAD as shipped by Task 9.
- Produces: `python3 tools/turn_replay/replay.py --set {dialogues,friday_pause,guided_tv,short_commands}
  --data <dir> --out <json>` printing split count, median and p90 delay, sources; runs inside the friday image on the
  VM.

- [x] **Step 1: Failing test** `test_replay_counts_a_split` (synthetic: tone–gap 0.9 s–tone with the model faked to
  0.1 → 1 split; faked to 0.9 → 0 splits).
- [x] **Step 2:** Implement; the Pi candidates come from feeding `DetectorFala` (protocol mode) with the shipped VAD's
  per-frame probabilities; the model is the real `TurnModel` with the library's two threads per call.
- [x] **Step 3 (controller, VM, data never copied into the repo):**
  - `dialogues` on `/srv/nobackup/stdemo` → pass: ≤ 6/40 split (target 2), median ≤ 0.9 s, p90 ≤ 1.45 s (owner, 14/12; was 1.2 s).
  - `friday_pause`: cut the 08–11/12 cases from the living-room ambient recordings
    (`/srv/wakeword-data/incoming/<MK2 id>/gravacoes/ambiente`, 08:00–22:00 only) → pass: 0 `grace_empty`, each one
    turn.
  - `guided_tv`: 04/12 guided requests (`/srv/nobackup/voicelock2/gui`) → no request split more than today; p90 ≤ 1.2 s
    plus the gate hold.
  - `short_commands`: one-word commands after the wake word (cut from ambient or recorded by the owner on request) →
    never `grace_empty`, delay like any request.
  - Lower `grace_s` only if every `friday_pause` case stays one turn at the lower value. (Superseded 15/12: the owner set
    `grace_s` 3.0 and the Pi's limit 3.0 s while in the grace, `PARA_APOS_CARENCIA`; after the request starts every
    pause rule is unchanged.)
- [x] (numbers in the Progress log; a criterion failed, the owner decided: guardrail 1.2 s, 14/12) **Step 4:** Write the numbers into the PR description draft; if any pass criterion fails, stop and report to the
  controller (D1: the owner decides).
- [x] **Step 5:** Commit `test(tools): turn replay`.

## Phase C: voice identity

### Task 11: ECAPA in the speaker gate (model: opus) — DONE ad658b5

**Files:**
- Create: `tools/speaker_gate/export_ecapa.py` (exports SpeechBrain `spkrec-ecapa-voxceleb` to ONNX with its Fbank
  done outside the graph in numpy, and checks equality), update `tools/speaker_gate/fetch_model.sh`.
- Modify: `agents/server/friday_server_agent/speaker_gate.py` (`MODEL`, `_default_factory`, `DEFAULT_THRESHOLD`,
  `THRESHOLD_LO/HI`, `CAL_LOW/HIGH`, migration), `voice_gateway/voice_gate.py:35` (`LIMIAR_INICIAL`),
  `agents/server/requirements.lock` (onnxruntime if needed), third-party notes (SpeechBrain licence).
- Modify also: `server/essentials/essentials_backup.sh`.
- Test: `tests/agents/test_speaker_gate.py`, essentials backup test

**Interfaces:**
- Produces: `_default_factory(model: str) -> Extractor` returning 192-d ECAPA vectors; `migrate_from_campp(sat_ids:
  list[str]) -> None` (runs at agent start when the marker is missing): **first** copies the whole `BASE` folder (CAM++
  model, `enroll/` with the online means, `thresholds/`, `enroll_state.json`, `notices.json`) to
  `/srv/friday/state/speaker-gate-backup-campp-YYYYMMDD/` and verifies the copy file by file (size + SHA-256); aborts the
  migration, keeping CAM++, if the copy fails; never deletes the backup. Then moves `thresholds/<sat>.json` to `.campp`,
  removes CAM++ profiles, re-enrols, writes the marker `BASE/model.json = {"model": "ecapa"}`.
- Rollback note for `docs/release-notes/v0.5.0.md` and `friday-producao.md`: stop the server agent, move `BASE` aside,
  copy the backup folder back to `BASE`, roll the release back, start the agent.

- [x] **Step 1 (controller + implementer, VM):** export; for every vector in `/srv/nobackup/voicelock2/gui2.pkl`
  (ECAPA from SpeechBrain), the ONNX path gives cosine ≥ 0.999 on the same audio. Fail → use PyTorch CPU in the server
  agent environment instead and note the size.
- [x] **Step 2 (VM):** fit the threshold: 95th percentile of the best score over the TV-only windows of 04/12 with the
  ECAPA profiles; at that threshold report the owner's barred % (same/other position) for ECAPA and CAM++ (CAM++ at its
  own 95th percentile). Pass = ECAPA bars fewer. Fail → stop and report.
- **Self-calibration and profile growth stay (owner, 14/12):** `refine` (online mean, ONLINE_CAP 200) and
  `calibrate` (95th percentile of TV-only windows) keep working unchanged on ECAPA vectors; the online mean restarts
  from zero after migration and grows with use. If ECAPA makes either impossible or worse (e.g. online refinement
  drifts the profile toward TV in Step 2b), stop and report to the controller: the owner wants to know before any
  workaround.
- **Essentials backup:** `server/essentials/essentials_backup.sh` also copies `state/speaker-gate/enroll/`,
  `thresholds/`, `model.json` and every `state/speaker-gate-backup-campp-*/` except the `.onnx` models (owner OK,
  14/12; voice vectors are biometric data, the Drive copy is private).
- [x] **Step 2b (VM):** replay refine over the owner's accepted windows of 04/12 in time order with ECAPA: the profile's
  score on held-out owner windows must not drop and TV acceptance must not rise. Fail → stop and report.
- [x] **Step 3: Failing tests:** `test_refine_updates_online_mean_with_ecapa_vectors`,
  `test_calibrate_writes_threshold_from_ecapa_scores`, `test_essentials_backup_includes_speaker_gate_state`,
  `test_migration_backs_up_and_verifies_before_changing`,
  `test_migration_aborts_and_keeps_campp_if_backup_fails`, `test_migration_moves_campp_thresholds_aside`,
  `test_migration_runs_once`,
  `test_threshold_defaults_to_fitted_ecapa_value`, `test_clamps_follow_ecapa_range`.
- [x] **Step 4:** Implement; run `bash scripts/test.sh` (agents suite on the VM). Commit `feat(voice): ECAPA speaker
  check`.

### Task 11b: Wake word thresholds chosen for real rooms (model: opus) — DONE 0cd8193, a269952, a21e6fb

Owner 14/12, after the MK2 got hard to wake: the voice learning of 08/12 wrote word 0.6 / verifier 0.5 (before ~0.42).
Cause: `verificador.escolher()` chose between word thresholds 0.5–0.7 and the highest verifier entry, judged only on
quiet-room enrolment recordings. Data (MK2, 13/12, 54 labelled clips, ledger
`docs/superpowers/sdd/2026-10-24-wakeword-retrain/progress.md` 14/12): 0.55 → 17/25 owner calls, 0.2 → 23/25.

**Owner decisions (15/12, final):**
- Verifier entry fixed at 0.2 and used live (`palavra_modelo.entrada_do_verificador` ignores the stored
  `limiar_verificador`); the voice learning never writes it.
- Word threshold (owner rule, 15/12, final): start from the lowest of `(0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.7)`;
  rise only while the fires per hour WITHOUT the wake word on the satellite's own ambient (≥ **34 h**) are above
  **0.03/h**, and only as far as needed; **never above the brake**, the highest threshold that still wakes **≥ 95%**
  (owner 16/12; 90% on 15/12) of
  the calls the judge found that night (replay at entry 0.2). Target above the brake: stop at the brake and notify once
  (`wake_threshold_braked`). Under 34 h, no call found, no result or manual: the value in use stays. The rule runs on
  the VM (`wake_rates.choose`); the Pi applies the proposal at the next learning.
- **Measured by the VM every night**, asynchronously, ACTIVE in v0.5.0 (owner, 15/12): the learning uploads the
  approved verifier (replacing the slot and dropping the old result); each night (01:00–05:59) the VM scores the
  cached ambient (`featcache_nightly.sh` features) and **judges** each fire with the local Whisper **medium**: sum of
  the forced log-probabilities of the word's spoken forms over −1.5 s/+0.5 s, no prompt (`server/asr/judge_fires.py`).
  Cut for "Friday" −8.41 (owner's 14/12 labels: leave-one-out 72/75 calls kept, 30/31 TV rejected). "Sexta-feira" has
  no labels: no cut, the rule does not run for it, one notice (`wake_threshold_not_judged`), value kept. Scores are
  cached per satellite; no text is kept. Each night writes a `wake_threshold` line to the decision log (watched, 3 days).
- Owner 16/12: the VM's notices name the satellite (the room the Pi sends with the upload; the id when missing). The
  process writes the threshold with 2 decimals (the field's step). In Advanced, a number within 0.005 of the current
  value is unchanged and not sent: only a different value typed in HA, or `friday.set_setting`/an automation, sets the
  manual mark. "No call found → value kept" and "Sexta-feira out with one notice" approved.
- A threshold set by hand is the owner's (`limiar_palavra_manual` / `limiar_manual`); setting the same field to 0
  gives it back ("automatic"; help text under the field). Existing values migrate as automatic.
- Notices (push; Telegram when Task 14 lands): the automatic process changed a word's threshold (old → new, measured
  rate); once when there is less than 34 h of room audio, re-armed after an upload finds enough; the brake and "not
  judged" notices once per episode. Nothing when the value does not change. No "automatic/manual" attribute in this
  version.

**Files:** `satellite/program/{verificador,treino_verificador,palavras,palavra_modelo,configuracao,friday_satelite}.py`,
`agents/satellite/friday_satellite_agent/{wake_rates,local,__main__,capabilities}.py`,
`agents/server/friday_server_agent/{wake_rates,voice_decisions,__main__}.py`, `agents/common/friday_agent_core/notices.py`,
`tools/wakeword/training/wake_rates_score.py`, `server/asr/judge_fires.py`, integration strings, their tests.

- [x] **Step 1 (VM):** replays (Progress log). Judge on the owner's 14/12 set: calls 72/75 kept, TV 30/31 rejected
  (leave-one-out). MK2 rule, 323 h: target needs 0.5, brake (95%) 0.2; the rule gives **0.2** (0.108/h, brake notice).
- [x] **Step 2: Failing tests:** rule, manual mark and release, fixed entry, routes, night queue, notices.
- [x] **Step 3:** Implement; test-all ALL GREEN. Built on `feat/t11b-fixed-entry`, now on this branch (70eb356, 648b697, 0cd8193, a269952, a21e6fb).
- Gate item for the notes: after one voice learning on the MK2, the lowest activation score per day goes back to
  0.35–0.48 and near-activations to ≤ 10/day.

### Task 12: Conversation reference (model: sonnet) — DONE 7cc3acc (measured 0.42 on 16/12; set to the gate threshold 0.25 in d33bff8)

**Files:**
- Modify: `voice_gateway/voice_gate.py` (`PortaoDeVoz`: keep the first turn's scored-window vectors' mean when the room
  report of that turn is quiet; send it with follow-up scores), `agents/server/friday_server_agent/speaker_gate.py`
  (`score` accepts an optional `reference` vector and a `reference_threshold`; returns `person: "conversation"` when it
  wins), `voice_gateway/bot.py` (pass the room report of turn 1 to the gate).
- Test: `voice_gateway/test_voice_gate.py`, `tests/agents/test_speaker_gate.py`

**Interfaces:**
- Consumes: Task 7 `room` payload, Task 11 vectors. Score response gains `vector: list[float]` for each scored window
  (needed to build the reference).
- Produces: `REFERENCE_THRESHOLD` constant in `voice_gate.py`, chosen in Step 1.

- [x] **Step 1 (VM):** on the TV-only windows of 04/12, pick the reference threshold so its TV acceptance is ≤ the
  profile's at the Task 11 threshold (references built from the owner's quiet requests in the guided set's quiet
  block); record both numbers.
- [x] **Step 2: Failing tests:** `test_reference_built_only_from_quiet_first_turn`, `test_no_reference_from_short_first_turn`
  (< 1.5 s), `test_follow_up_accepted_by_reference`, `test_reference_dropped_with_conversation`.
- [x] **Step 3:** Implement; run both suites; commit `feat(voice): accept the caller of the conversation in follow-ups`.

### Task 13: Learned voices (model: opus) — DONE 17/12 (owner decisions: Progress log 17/12)

Part of **AutoVoice Learning** (owner's name, 15/12: all automatic voice learning, profile growth and learned voices).
Owner rules of 15/12 (source of truth: `docs/how-it-works/voice-turns-and-identity.md` 4.2–4.3):
- A learned voice is **rebuilt each night from all its quiet-room windows of the last 30 days**; it never grows from
  everyday turns (no `refine`: its anchor is only ~6 windows).
- **A TV guard is required before this task ships.** In the 15/12 test the TV made clusters of 11–69 windows that only
  the "2 days" rule stopped; the room report does not see the TV. The guard is designed and tested in this task.
- New notice kind `voice_pending`: a cluster with ≥ 4 of 6 windows or ≥ 2 of 3 conversations that has not grown for
  7 days. One notice; armed again only after the cluster grows. Text: "Estou quase aprendendo uma voz nova {onde}:
  {janelas} trechos em {conversas} conversas, parada desde {data}."
- When the set of profiles changes (a voice learned or merged), call the gate's threshold recompute hook (Task 11
  follow-up "automatic gate threshold", not built yet: see Progress log 15/12).

**Files:**
- Create: `agents/server/friday_server_agent/learned_voices.py`, `tests/agents/test_learned_voices.py`
- Modify: `agents/server/friday_server_agent/speaker_gate.py` (profiles = enrolled + learned; `enroll()` must not
  touch the learned folder; merge hook after enrolment), `agents/server/friday_server_agent/__main__.py` (routes,
  nightly loop, CLI `learned-voices list|forget <sat> <name>`), `agents/common/friday_agent_core/notices.py` (kinds
  `voice_learned`, `voice_merged` and their Portuguese texts), `voice_gateway/bot.py` (post eligible turns after the
  conversation).

**Interfaces:**
- Storage: `BASE/learned/<sat>/collected.ndjson` (one line per window: `{conv, day, vector}`), `BASE/learned/<sat>/
  voz_<n>.json` (same shape as an enrolled profile plus `last_match`, `created`).
- Route: `POST /v1/speaker_gate/collect {sat_id, conversation, day, turns: [{pcm16_b64}]}` — the gateway posts only
  turns that pass conditions 1, 3 and 4 of the spec (opened by wake/green, not cancelled and answer not cut within 2 s,
  quiet room report); the server checks condition 2 (every pair of the turn's window vectors ≥ threshold), stores
  vectors, discards audio.
- `def group(sat_id: str, now: float) -> list[dict]` (clusters: average linkage, cosine cut at the threshold; creates
  `voz_N` at ≥ 6 windows, ≥ 3 conversations, ≥ 2 days; expires vectors and profiles older/unused 30 days; returns the
  notices to add).
- `def merge_on_enrolment(sat_id: str, person: str, vector: list[float], threshold: float) -> list[str]` (merged names).
- Notice texts: `voice_learned` → "Aprendi uma voz nova {onde} ({nome}): {janelas} trechos em {conversas} conversas,
  de {de} a {ate}."; `voice_merged` → "A voz que eu chamava de {nome} é de {pessoa}; juntei as duas."

- [x] **Step 1: Failing tests:** `test_learned_voice_rebuilt_nightly_from_quiet_windows_only`,
  `test_learned_voice_is_not_refined`, `test_tv_cluster_never_becomes_a_voice` (guard),
  `test_voice_pending_once_and_rearmed_on_growth`, `test_turn_with_loud_room_report_is_not_collected` (gateway side),
  `test_two_voices_in_a_turn_are_not_collected`, `test_profile_needs_six_windows_three_conversations_two_days`,
  `test_learned_profile_survives_enroll_pass`, `test_merge_on_enrolment_renames_and_notifies`,
  `test_expiry_after_30_days`, `test_no_audio_written` (no file under BASE contains PCM after `collect`),
  `test_notice_texts_portuguese`.
- [x] **Step 2:** Implement; run agents and gateway suites. Commit `feat(voice): learn new voices`.
- [x] **Step 3 (VM, acceptance 3):** replaced by the 16–17/12 measurements and a promotion-gate check after one alpha week (owner). dry run over the last two weeks of MK2 conversations (gate audio + room data
  where available): list clusters; the controller asks the owner to listen to one window per cluster. Pass = no cluster
  from the TV or an unknown source.

### Task 14: Telegram for voice notices (model: sonnet) — DONE f6b236c

**Files:**
- Kinds sent to Telegram: `voice_learned`, `voice_merged`, `voice_pending` (Task 13), `profiles_changed` and
  `voice_process_stale`.
- **Traceability (owner, 15/12; built early on this branch):** `agents/server/friday_server_agent/voice_decisions.py`
  keeps an append-only decision log `/srv/friday/state/voice-decisions/decisions.ndjson` (time, process, satellite,
  old → new, scalar measures, applied or notified only, reason; lists/dicts refused, so no vectors; no audio or
  transcripts), in the essentials backup. Writers today: `enrolment`, `profile_growth` (daily per satellite),
  `gate_threshold` (calibration). Every later automatic process writes its decisions here too: the gate threshold
  recompute (applied or notified), learned voices (Task 13: created, merged, expired, pending), the wake threshold
  job (Task 11b). A watchdog (once a day in the enrollment loop) sends one `voice_process_stale` notice when a process
  in `NIGHTLY` has written nothing for **3 days** (`STALE_DAYS`), armed again by its next line; each nightly process
  joins `NIGHTLY` when it ships.
- Modify: `voice_gateway/canal_casa.py` and `voice_gateway/bot.py` (new route `POST /owner_alert {text}` with the same
  token check as `/satellite_alert`, sending to Telegram through the same function), `agents/server/
  friday_server_agent/speaker_gate.py` or `learned_voices.py` (post `voice_learned`, `voice_merged`, `voice_pending`, `profiles_changed`
  to `http://127.0.0.1:7860/owner_alert`, like `announce.py` does with `/announce`).
- Test: `voice_gateway/test_canal_casa.py`, `tests/agents/test_learned_voices.py`

- [x] **Step 1: Failing tests:** `test_owner_alert_requires_token`, `test_owner_alert_sends_telegram_text`,
  `test_voice_notices_also_go_to_telegram`.
- [x] **Step 2:** Implement (read `/satellite_alert` first and reuse its sender; never log the token); run suites;
  commit `feat(voice): new voices reach the owner on Telegram too`.
- [x] **Step 3:** House side: confirm `friday_notices.yaml` already pushes every `friday_notice` (it does today); no
  change.

### Task 15: Beam lock fallback (model: sonnet) — TAKEN OUT of v0.5.0 (owner, 17/12; kept on branch `feat/doa-lock-fallback`)

**Files:**
- Modify: `satellite/program/friday_satelite.py` (`_travar_na_palavra` ~530–560), `satellite/program/doa.py` if the
  decision lives there.
- Test: `satellite/program/test_doa.py` (or the test covering the lock)

- [x] **Step 1: Failing test** `test_lock_falls_back_to_learned_direction_with_few_readings` (2 readings, θL known →
  locks at θL, logs `lock_fallback`), `test_no_fallback_without_learned_direction`.
- [x] **Step 2:** Implement; run the satellite suite; commit `fix(satellite): lock on the learned direction when the
  wake word gives too few readings`.

## Phase D: labelling page

### Task 16a: Clips and labels in the server agent (model: sonnet) — DONE cbbecbc

**Files:**
- Create: `agents/server/friday_server_agent/labels.py`, `tests/agents/test_labels.py`
- Modify: `agents/server/friday_server_agent/__main__.py` (routes)

**Interfaces:**
- `GET /v1/labels/clips?kind=<kind>&since=<iso>` → `[{id, kind, sat, at, seconds}]` from: activations, near-misses and
  barred wake words (nightly uploads under `/srv/wakeword-data/incoming/<sat>/gravacoes/ativacoes`), gate audio
  (`/srv/friday/state/voice-gate/audio`, 7 days), guided sessions and Echo comparison sessions (folder
  `/srv/wakeword-data/labels/sessions/` created empty).
- `GET /v1/labels/clips/<id>/audio` → WAV (16 kHz mono); `POST /v1/labels {clip, who, for_her, wake_said, whole,
  by}`; answers: `who ∈ {owner, resident2, visitor, tv, nobody, unknown}`, `for_her ∈ {yes, no, unknown}`,
  `wake_said ∈ {yes, no, unknown}`, `whole ∈ {whole, cut_start, cut_end, tv_attached, unknown}`.
- Storage `/srv/friday/state/labels/labels.ndjson` (append-only: `{clip, answers..., by, at}`).
- Routes accept only the integration's existing token (same check as the other integration-facing routes).

- [x] **Step 1: Failing tests:** `test_lists_activation_clips`, `test_audio_route_refuses_path_escape`,
  `test_label_appends_one_line`, `test_label_rejects_unknown_answer`.
- [x] **Step 2:** Implement; run agents suite; commit `feat(server): clips and labels for the labelling page`.

### Task 16b: Labelling panel in the integration (model: sonnet) — DONE 29d2b16, 42a7d59, dba622e

**Files:**
- Create: `custom_components/friday/frontend/friday-labels.js`, `custom_components/friday/labels_panel.py`
- Modify: `custom_components/friday/__init__.py` (register an admin-only panel, `require_admin=True`, sidebar title
  "Rótulos de voz"), websocket commands proxying Task 16a with `@websocket_api.require_admin`.
- Test: `tests/integration/test_labels_panel.py` (or the integration's test layout)

- [x] **Step 1: Failing tests:** `test_panel_registered_admin_only`, `test_ws_list_requires_admin`,
  `test_ws_label_forwards_answers`.
- [x] **Step 2:** Implement the panel: list with filter by kind, player, four questions each with "Não sei", save.
  Same pattern as the Jarvis Logbook panel (`/config/dev/ha-claude-voice/custom_components/claude_voice/`).
- [x] **Step 3:** Run the integration suite; commit `feat(integration): voice labelling page`.

## Phase E: acceptance, notes, PR

### Task 17: CPU acceptance and release notes (model: sonnet; runs by the controller) — Steps 1–3 DONE 17/12 (Step 1 failed on the first run, fixed and passed on the rerun of 17/12; Step 4 waits for the whole-branch review)

- [x] **Step 1 (VM):** two concurrent replays (Task 10 `dialogues` and `guided_tv`) with ECAPA scoring live through the
  server agent and the VM's usual load. Pass = gate verdict latency p99 < 1.0 s, zero CPU fail-opens. Fail → report.
- [x] **Step 2:** Fill `docs/release-notes/v0.5.0.md` with the skill writing-friday-release-notes: Breaking changes
  (stored values dropped: CAM++ calibration thresholds, online voice means, saved 3.8 voice model migrated; step: none
  required, voice calibration may be run again), Behaviour changes (spec list), New features, Changes by area, House
  side (none to change; `friday_notices.yaml` already pushes), Promotion gate (3–8 items: turn split rate and delay from
  the turn log, "Friday" + pause, short command, MK1 buttons rows, a learned-voice notice on push and Telegram,
  labelling page opens admin-only, Gemini 4 opening message), All changes.
- [x] **Step 3:** `python3 scripts/public_surface.py` → OK; `bash scripts/test-all.sh` → `ALL GREEN`.
- [ ] **Step 4:** Rebase on `origin/master`, push, open the PR **ready**; check every CI job by name (not only the
  summary); commit message and PR body endings per Global Constraints.

## Execution notes for the controller

- Model per task: opus for 2, 4, 6, 7, 10, 11, 13; sonnet for the rest. Every task gets a fresh reviewer (sonnet) and
  the branch gets a final whole-branch review (opus) before the PR.
- Order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 → 11 → 12 → 13 → 14 → 15 → 16a → 16b → 17. Tasks 11–16b do not depend
  on 4–10 and may run in parallel worktrees if the controller wants, rebasing before 17.
- Owner gates: Task 3 Step 3 (paid check), Task 10 Step 4 if a D1 criterion fails, Task 13 Step 3 (listen to clusters),
  merge and tag.

## Progress log

- **Task 5 (14/12), call time of v1-mini: median 247 ms** with the library's default two threads (10 calls through
  `TurnModel.predict` on a 6 s clip, which the adapter trims to the model's 2 s window; VM, `nice 15`, idle host; range
  244–264 ms). First measurement with one thread (`EOT_PARALLELISM=none`) gave 358 ms, above the 300 ms line; the owner
  chose the default threading. Two calls at once take a median 337 ms each (max 386 ms; ~1.9 cores per call on a
  4-core host: they do not serialise but share the cores). The native library ignores numbers such as
  `EOT_PARALLELISM=1`; only `none` gives one thread. Golden probability (2.6 s synthetic clip): 0.178981, the same
  with one or two threads. `livekit-agents` is not installed: the adapter uses only the public
  `livekit-local-inference` API, whose one dependency (numpy) the lock already had.
- **Task 9 Step 1 (14/12), VAD CPU bench on the MK2** (commit 2aeb66f, `tools/satellite_measurements/vad_cpu_bench.py`,
  60 s ambient clip, listening-beam worker up): today's openWakeWord VAD 13.41% of one core, Silero 6.2 16.54%, **delta
  +3.12 points** (limit 5), 0 late frames: **PASS**. The bench measured one instance of each.
- **Task 9 Step 2a (14/12), Silero 6.2 on the Pi.** `satellite/program/end_vad.py` (framing in plain Python, numpy and
  onnxruntime only when the model loads; 512-sample frames with a carried remainder, 64-sample context, state (2,1,128),
  1 intra + 1 inter op thread) replaces `vad_end` behind the same `reset_states()` / `predict(x, frame_size=640)`.
  `_end_speech_prob` keeps the quiet-room gain in front and the caller/TV classification after it (unchanged). The wake
  word keeps openWakeWord's VAD. The model ships as `satellite/program/vendor/silero_vad_v6.2.onnx` through the vault
  manifest, so the image (`vault_payload`) and the OTA satellite package (`VAULT_FOR_BUNDLE`) both carry it with no
  packaging change; a missing, wrong-hash or unloadable file falls back to today's VAD with one `end_vad` log line.
  Judging the cost: the +3.12 holds for the quiet-room case (Silero replaces the second openWakeWord VAD). In a driven
  conversation with no gain Silero runs next to the wake VAD, which today gives the end of speech for free, so there
  the cost is the full ~16.5 points, only while that conversation lasts. Task 10 replays with this detector.


- 14/12, Task 8 (owner): green press with nobody speaking keeps today's 8 s follow-up wait; no synthetic turn for the 2 s grace.
- **Task 10 (14/12), turn replay, acceptance 1: STOPPED on a D1 criterion (owner decides).** `tools/turn_replay/replay.py`
  in a throwaway image of this branch on the VM (`nice 15`, `--cpu-shares 128`), Silero 6.2 (hash-checked, no fallback),
  `DetectorFala` + `ProtocoloTurnos` on a virtual clock, real `TurnArbiter` and `TurnModel` (two threads, call median
  245 ms, the answer delivered `call_ms` after the candidate). `dialogues` (40):
  - today's detector (calibration, openWakeWord VAD + 0.8 s): 7/40 split, median 0.80 s, p90 1.18 s (the 11/12
    measurement said 6/40, 0.80/0.97: close, not identical; this harness counts the real end through the detector);
  - arbiter: **4/40 split (pass, ≤ 6), median 0.86 s (pass, ≤ 0.9), p90 1.78 s (FAIL, ≤ 1.2)**. Ends: model 42,
    guardrail 6, pi_fallback 2. The p90 is the real ends the model calls unfinished (prob 0.16–0.31 < 0.3074): they wait
    for the guardrail, which on the Pi's candidate grid (0.48 + k·0.24 s) is reached at 1.68 s, not 1.5 s.
  - Not run after the stop: `friday_pause`, `guided_tv`, `short_commands` (245 activation clips 04–13/12 were cut and
    deleted unlabelled). `grace_s` not swept.
- Plan text of Task 10 Step 1 is inverted against the arbiter: a faked 0.9 ("finished") splits the tone–gap–tone, 0.1
  does not; the test follows the arbiter.
- **Task 10 follow-up (14/12), guardrail variants on `dialogues` (owner's request; replay options only, Pi unchanged).**
  Baseline (1.5 s on the grid = 1.68 s): 4/40, median 0.86, p90 1.78. A (extra Pi candidate at exactly 1.5 s): 4/40,
  0.86, **1.63**. B (1.2 s; on the grid 1.2 is a proposal, so exact = grid): **5/40, 0.86, 1.41** (new split: case 199).
  Ends: model 42 and pi_fallback 2 in all; guardrail 6 (base, A) / 8 (B). None reaches p90 ≤ 1.2.
- **Owner decision (14/12): guardrail 1.2 s** (`TurnArbiter` default; on the Pi's grid 1.2 s is a proposal point) and
  the `dialogues` p90 limit becomes **1.45 s**. Measured: 5/40 split, median 0.86 s, p90 1.41 s: **pass**.
- **Task 10, other three sets with the 1.2 s guardrail (14/12): STOPPED on `friday_pause` (owner decides).** Cases cut
  from the living-room ambient recordings (08:00–22:00), labelled from local Whisper word times (wake end = end of the
  wake word, so the Pi detection time is approximated by it − 0.1 s).
  - `friday_pause` (08–11/12, wake + pause 0.8–2.5 s + speech back): 36 cases. Arbiter: `grace_empty` 0 (pass),
    **one turn 23/36 (FAIL: each one turn)**, 5 split. Today's detector: one turn 1/36. In 12 of the 13 failures the
    model ends the pause right after the wake word (prob 0.39–0.66): the grace was already left, because ≥ 2 speech
    frames counted after the wake-word end + 0.1 s (the tail of the wake word). Detection 0.2 / 0.3 s later than the
    word end: 29/36 and 30/36. `grace_s` not lowered (the rule needs every case in one turn).
  - `short_commands` (wake + one word, 04–13/12): **only 6 cases found** in the ambient recordings. `grace_empty` 0;
    5/6 one turn (6/6 with detection +0.2 s); median end delay 0.85 s.
  - `guided_tv` (43 requests, TV talking): split 1 vs today 3 (pass); the Pi/model ended only 5 requests within 8 s
    after their end (today 10); the rest stay open while the TV talks, so the turn end there comes from the voice gate
    (not simulated): p90 not measurable by this replay.
  - The delay p90 of the ambient sets (~4.3 s) reflects speech after the request (other people, TV) in the word-based
    request end; not used as a criterion.
- **Task 10, grace-exit variants (owner, 14/12; replay options `--anchor-offset`, `--grace-frames`; guardrail 1.2 s).**
  Anchor = seconds after the wake-word end from which speech counts; frames = speech frames to leave the grace.

  | anchor / frames | friday_pause one turn (grace_empty) | short_commands one turn (grace_empty) | dialogues split, median, p90 (grace_empty) |
  |---|---|---|---|
  | +0 / 2 (today) | 23/36 (0) | 5/6 (0) | 5/40, 0.86, 1.41 (0) |
  | +0.2 / 2 | 29/36 (0) | 6/6 (0) | 5/40, 0.86, 1.41 (1) |
  | +0.3 / 2 | 30/36 (0) | 6/6 (0) | 5/40, 0.86, 1.41 (1) |
  | +0.4 / 2 | 30/36 (0) | 6/6 (0) | 5/40, 0.86, 1.41 (1) |
  | +0.5 / 2 | 30/36 (1) | 6/6 (0) | 5/40, 0.87, 1.41 (1) |
  | +0 / 4 | 28/36 (1) | 6/6 (0) | 5/40, 0.87, 1.41 (1) |
  | +0 / 6 | 29/36 (2) | 6/6 (0) | 5/40, 0.86, 1.41 (1) |
  | +0.3 / 4 | 29/36 (2) | 6/6 (0) | 5/40, 0.86, 1.41 (1) |
  | +0.3 / 6 | 30/36 (2) | 6/6 (0) | 5/40, 0.87, 1.41 (1) |
  | +0.4 / 4 | 29/36 (2) | 6/6 (0) | 5/40, 0.87, 1.41 (1) |
  | +0.4 / 6 | 30/36 (2) | 6/6 (0) | 5/40, 0.86, 1.41 (2) |

  None reaches 36/36. The 6 left at +0.3 / 2: 3 are splits later in a long request (model, 3.5–7.4 s after the wake
  word, not the grace), 1 is a breath of 2.1 s that the Pi's absolute 2.0 s limit closes, and 3 still leave the grace
  0.6–0.9 s after the wake word. Every variant makes one dialogue (turn 1) end as `grace_empty` (0 today); its pause is
  glued to the wake word, so it is outside the split count.
- **Owner decision (15/12): wait up to 3 s for the request after the wake word.** `grace_s` 3.0 (`TurnArbiter`
  default), the Pi's absolute silence limit 3.0 s (`PARA_APOS_CARENCIA` = 38 frames) only while the turn is in the grace
  (opened by the word or the green button, nothing said yet; once the request starts every pause rule is today's; the
  path without the gateway's answer is unchanged), and speech counts for the grace from the wake-word end + 0.3 s
  (`ANCORA_FALA_S`). 5 s was considered and rejected as premature. Replay with the final code (guardrail 1.2 s):
  `friday_pause` one turn **31/36**, `grace_empty` 0 (was 30/36 at +0.3 s / grace 2.0); `dialogues` 5/40 split, median
  0.865 s, p90 1.41 s, `grace_empty` 0. Case 104 no longer ends after the wake word (its only end before the request's
  end is the mid-request split it had from the first run). The 5 `friday_pause` cases left are mid-request splits
  and/or the remaining grace exits seen before; no further sweep (owner).
- **Task 11 (15/12), ECAPA: Steps 1 and 2 pass, STOPPED on Step 2b (owner decides).** Throwaway environment on the VM
  (`nice 15`, `--cpu-shares 128`), the 04/12 guided set; scratch deleted afterwards.
  - Step 1: `tools/speaker_gate/export_ecapa.py` exports only the ECAPA-TDNN network (checkpoint
    `ecapa_embedding_model.ckpt` of `spkrec-ecapa-voxceleb`, sha256 `0575cb64…26a2`; ONNX 83,404,704 bytes, opset 17,
    dynamic frames); the filterbanks are numpy (`friday_server_agent/ecapa.py`). All **806** ECAPA vectors of
    `gui2.pkl` recomputed on the same windows: **min cosine 1.000000** (onnxruntime 1.32, Python 3.11; not yet re-run
    under the pin the agent would ship).
  - Step 2: the harness reproduces the report at the 10% TV point (CAM++ 13%/15%, ECAPA 7%/7%). At the production point
    (nearest-rank 95th percentile of the best score over the 123 unique TV-only windows, profiles from
    `sessao`/`fala_livre` as `enroll()` does): **ECAPA threshold 0.2465** (per session 0.270 / 0.231, bootstrap 95%
    0.208–0.268), owner barred **14.5%** of 200 windows, same/other position **11.1% / 13.1%**; **CAM++ 0.4127**, owner
    barred **19.5%**, same/other **14.6% / 17.2%**. ECAPA bars fewer: pass.
  - Step 2b: exact `refine` rule (threshold + 0.05, online mean, cap 200), time order, owner and TV windows mixed, one
    session refines and the other is held out. Owner score on held-out windows rises (A3→BCD: 0.411→0.466; BCD→A3:
    0.378→0.451) but **TV acceptance rises on held-out A3: 7.0% → 14.0%** (refine absorbed 5 TV windows of 80; with
    the TV windows left out of the stream it still rises, 7.0% → 11.6%, so most of it is the profile adapting to the
    room, not TV absorbed); held-out BCD stays 3.8%. Same session: TV accepted 7.0% → 25.6% (A3) and 3.8% → 11.2%.
    Fail by the plan's rule. **CAM++ in production does the same** under the same replay: held-out A3 2.3% → 4.7%, same
    session 2.3% → 25.6% / 7.5% → 11.2%. Nothing implemented beyond the export tool; no threshold constants changed.
- **Task 11 resumed (15/12), owner decision:** ship ECAPA with threshold **0.25** despite Step 2b (CAM++ drifts the same
  way under the same replay; a separate analysis of the online-learning drift lands its fix after this task, refine and
  calibrate untouched here, refine margin stays 0.05). Clamps `THRESHOLD_LO/HI` and `CAL_LOW/HIGH` **0.15–0.60 are the
  implementer's estimate** around the fitted value (per session 0.23–0.27, bootstrap 0.21–0.27), not fixed by data.
  Step 1 re-checked under the shipped pin (Python 3.13, onnxruntime 1.24.4, the agent lock): 806/806 vectors, min
  cosine 1.000000, 254 ms per 3 s window at one thread. The ONNX (sha256 `941dfb10…7664208`, 83,404,704 bytes; the
  export is byte-identical on re-run) is in the vault as `server/models/ecapa_voxceleb.onnx`; `agents/server/install.sh`
  (manual deploy and OTA) and `tools/speaker_gate/fetch_model.sh` copy it to `BASE`. Until `model.json` says `ecapa`
  the gate keeps CAM++ (model and its 0.47 / 0.30–0.80 values); profiles of another dimension are never compared; the
  enrollment loop pauses during the migration and enrols every satellite again after it. Rollback in the v0.5.0 notes
  and `friday-producao.md`.
- **Task 11b Step 1 (15/12), STOPPED on a TV fire (owner decides).** VM, `nice 15`, `--cpu-shares 128`, MK2 base model
  of the cycle 2026-10-26b and the MK2 WakeSense of 13/12, verifier entry fixed at 0.2, detector as the earlier replays
  (voice 0.6, patience 1). Scratch deleted afterwards; nothing implemented.
  - The rule's own negatives: `negativos.escolher` on the MK2 ambient (cut at 08/12 and at 13/12) picks **3 clips,
    ~15 min**; **0 fires at every word threshold 0.2–0.7**, so the rule chooses **0.2** (below the ~0.42 in use before
    the voice learning).
  - Labelled 13/12 event clips at entry 0.2: owner calls 23/25 (0.2), 22 (0.25, 0.3), 20 (0.35, 0.4), 18 (0.5),
    15 (0.6), 10 (0.7); second resident 3/3 at 0.2; no-word clips 0/26 at every value.
  - 64.5 h replay (04–07/12 + 13/12), 50 extra fires at 0.2 against 0.55/0.5, by Whisper large-v3 and the owner's
    votes of 14/12: ~44 word (calls; 4 of them transcribed without the word), 1 quote ("o friday" talked about),
    **2 TV fires labelled by the owner** (05/12 15:33 and 16:32, band 0.3–0.2) and 2 unlabelled without the word
    (06/12 12:11, a video voice; 06/12 17:13 "Play on TV"). The 134 h replay of 14/12 had 4 TV fires in the 0.3–0.2
    band (~0.03/h).
  - Why it stops: 15 min of ambient cannot see a TV fire rate of ~0.03/h, so "zero false accepts on the satellite's
    negatives" picks 0.2 and lets those TV fires through. The same thin sample also counts any real call inside it as
    a false accept (none in these 15 min). Open for the owner: accept 0.2 with those TV fires (the value he set by
    hand on 14/12), or make the negatives larger/labelled before the rule ships. Also open: the verifier entry live is
    `min(limiar_verificador, word thresholds)` (`palavra_modelo.py`, outside this task's files), so a constant 0.2
    the learning does not write only holds at runtime if the word threshold is ≤ the stored 0.5.
- **Task 11b (15/12), owner option (b): STOPPED before code, a transcription path does not exist in production.**
  Rule asked: many hours of the satellite's ambient, real calls removed by transcripts, ceiling 0.03 no-word fires/h,
  lowest word threshold at or under it, never above the previous value. Findings: the free local Whisper
  (`server/asr`, image `friday-asr`) is only run by hand tools (`tools/wakeword/training/harvest.sh`, `analysis/`); no
  service or timer runs it, and the Pi 3 cannot score hours of ambient nor transcribe. The rate also has to be measured
  with the verifier the learning just trained, so it needs a Pi → VM round trip that does not exist. Proposed for the
  owner (not built): a VM job (server agent, `nice 15`) that, when a learning finishes, scores the satellite's synced
  ambient (`/srv/wakeword-data/incoming/<sat>/gravacoes/ambiente`) with the new verifier at entry 0.2 for each word
  threshold, transcribes ±7 s around each fire with `friday-asr` small, drops fires whose words contain the wake word,
  and returns the rate per threshold to the Pi. Closest signal without transcription: a fire followed within ~15 s by
  a live activation that opened a conversation counts as a call (misses calls never repeated). Minimum hours: 34 h
  (one fire = 0.03/h at 33.3 h); below that the current threshold stays. Estimate from the owner's labels of 14/12
  (134.4 h, verifier entry = word threshold, so approximate): no-word fires at 0.2 = 5 → 0.037/h (over the ceiling);
  at 0.3 = 1 → 0.007/h; 0.25 not separable in those bands.
- **Task 11b option 1 (15/12): built on side branch `wip/t11b-room-rates` (c88285b, not merged), STOPPED on the
  replay.** Pi rule, fixed verifier entry, manual mark, satellite/VM routes, scorer on the nightly feature cache and the
  `friday-asr` transcription, with tests (agents suite: 1625 passed, 1 timing failure in
  `test_connection.py::test_returns_only_after_60s_stable` while the VM was busy). Replay on the MK2 (13/12 verifier,
  entry 0.2, voice 0.6, patience 1): **309.2 h** of ambient (21/11–14/12) scored in 112 s; 539 fire moments,
  transcribed by Whisper small in ~32 min (~3.5 s each). No-word fires per hour: 0.2 → 0.388, 0.25 → 0.323,
  0.3 → 0.291, 0.35 → 0.243, 0.4 → 0.210, 0.5 → 0.165, 0.6 → 0.113, 0.7 → 0.068: **no threshold reaches 0.03/h**, the
  rule would pick 0.7. Cause: small writes the spoken "Friday" as "Fred", "Freddie", "Frandy", "Fryden", "Frague",
  "Prade", "Franny", "Pragui"…; most "no-word" fires are owner calls (several labelled as calls in the 14/12 votes).
  The word list was not widened to land on a value (needs the owner). Scratch deleted.
- **AutoVoice Learning, owner decisions and simulation (15/12).** Replay on the 04/12 guided set (ECAPA, threshold
  0.25; one session refines, the other is held out; pairs are A3 · BCD):

  | Rule | TV accepted, other session | Owner barred | TV accepted, same session |
  |---|---|---|---|
  | No learning | 3/43 · 3/80 | 15/71 · 15/129 | 3/80 · 3/43 |
  | Old rule (running mean, cap 200) | 6/43 · 3/80 | 10/71 · 14/129 | 9/80 · 11/43 |
  | Anchor 200 | 3/43 · 3/80 | 12/71 · 14/129 | 4/80 · 4/43 |

  Rejected out of sample: TV direction removal, noise augmentation, AS-norm with TV windows only. Learned voices: a
  profile from 6 clean windows does not fail with the TV on (bars ~4 points more owner speech than a full enrolment);
  TV clusters of 11–69 windows, stopped only by the "2 days" rule. Margin is zero TV windows; one room, one day.
  Implemented on this branch: **profile growth** (anchor N0 200 on the unit enrolment mean, update at ≥ threshold
  + 0.05, weight clip((s − thr − 0.05)/0.10, 0.1, 1), an update that would take the profile under cosine 0.95 to the
  anchor is skipped, not shrunk; old online state read as empty); **enrolment speech rule** coded behind an injected
  VAD, off until a server VAD is approved (none on the server; cheapest: Silero 6.2 ONNX already in the vault, run with
  the locked onnxruntime/numpy, one vault mapping to the server). **Automatic gate threshold not built:** the VM keeps no
  TV windows of the calibration (the wav is scored and dropped) and has no owner speech outside the enrolment; owner
  to decide the reference and the ceiling.
- **Owner follow-up (15/12): speech-only enrolment, TV vectors, ceiling data.** VM, `nice 15`, `--cpu-shares 128`;
  enrolment files of both satellites copied to scratch, the 04/12 guided set (`gui2.pkl`) for TV and owner windows;
  scratch deleted afterwards.
  - Enrolment methods (ECAPA, the two owner profiles of the guided room's satellite, windows kept; P95 threshold; owner barred on the
    guided set at P95; held-out TV A3→BCD / BCD→A3; leave-one-file-out (LOFO) over the natural files at 0.25):

    | Method | Windows | P95 | Owner barred | Held-out TV | LOFO barred |
    |---|---|---|---|---|---|
    | 1 RMS −45 dBFS (today) | 120 / 93 | 0.246 | 14.5% | 0/80 · 3/43 | 35.3% |
    | 2 Window ≥ 50% Silero | 39 / 38 | 0.248 | 15.5% | 0/80 · 9/43 | 40.4% |
    | 3 Silero speech joined | 43 / 42 | 0.257 | 15.0% | 0/80 · 9/43 | 42.1% |
    | 4 Energy frames joined | 59 / 52 | 0.266 | 14.0% | 0/80 · 8/43 | 43.2% |
    | 4b Silero + energy joined | 41 / 41 | 0.258 | 16.0% | 0/80 · 9/43 | 43.8% |

    No person fell to the fallback with any method (the natural files always give windows; with joining, every
    `tentativa` gives none: < 3 s of speech). **None wins: the rule stays off.** Silero levels: `fala_livre` 89–90%
    speech on the guided room's satellite (−33/−32 dBFS) but 47% on the other satellite (−30 dBFS); `sessao` 18–19% on both (guided session,
    mostly waiting); `tentativa` 8–17%.
  - **Calibration keeps the TV vectors** (`calibration/<sat>/<YYYYMMDD-HHMMSS>.json`, unit vectors, threshold,
    result; last 10; also on refusal `out_of_range`; essentials backup includes them). Recompute and ceiling not built.
  - Ceiling data (today's enrolment; TV accepted over 123 TV windows; owner barred: guided set / LOFO natural / attempt
    files scored against the natural-file profile):
    - ECAPA: 0.20 → 11.4% TV, 8.5 / 30.1 / 1.1%; 0.22 → 8.1%, 9.5 / 32.2 / 2.2%; **0.25 → 4.9%, 15.0 / 35.3 / 4.5%**;
      0.28 → 1.6%, 17.0 / 38.7 / 5.6%; 0.30 → 0.8%, 19.0 / 41.4 / 7.9%; 0.35 → 0.8%, 25.5 / 47.6 / 9.0%; 0.40 → 0%,
      38.0 / 53.4 / 19.1%.
    - CAM++: 0.35 → 10.6%, 12.5 / 20.9 / 0.0%; **0.41 → 5.7%, 19.5 / 29.8 / 0.0%**; 0.44 → 2.4%, 24.5 / 33.6 / 1.1%;
      0.47 → 0%, 31.0 / 36.6 / 2.2%; 0.50 → 0%, 37.0 / 38.7 / 4.5%.
    - LOFO sits on another scale (≈ 35% at the shipped point; its test windows include the session's pauses), so a
      relative rule "+5 points" must use a baseline of the same measure. +5 on either measure lands near 0.30 for
      ECAPA (guided 19.0%, LOFO 40.3% at ≈ 0.295).
- **Owner decisions (15/12): gate threshold ceiling, decision log, quality gate.**
  - Ceiling: the recompute notifies instead of applying when the owner barred rate, measured by leave-one-file-out
    over the enrolment files, rises more than **5 points** above the value stored at the ECAPA migration (≈ 35% today,
    so ≈ 40%, ECAPA ≈ 0.30). The migration must store that value when the recompute is built.
  - Decision log + watchdog: built (see Task 14, Traceability).
  - Quality gate for enrolment (VM, `nice 15`; local pyannote segmentation-3.0 copy from the 04/12 scratch, offline,
    no token): per 3 s window (a) RMS −45 dBFS, (b) Silero speech fraction {0, .3, .5, .7}, (c) SNR (speech-frame
    power over the median non-speech power of the window, else of the file) {none, 3, 6, 10, 15 dB}, (d) overlapped
    speech fraction {none, 0, .1, .3}; 80 combinations. Two folds: cuts chosen on one session (TV, owner, and the
    leave-one-file-out file of that fold) and tested on the other.
    - Chosen on A3, tested on BCD: pick SNR ≥ 3 dB: TV 0.0% (base 0.0%), owner barred 13.2% (base 12.4%), windows
      234 (base 292).
    - Chosen on BCD, tested on A3: pick = base (a): TV 7.0%, owner barred 18.3%.
    - Descriptive: speech ≥ 0.5 alone takes TV on A3 to 20.9%; SNR ≥ 6 takes it to 11.6%. Overlap finds 4 windows of
      ~400 in the enrolment files: no effect there; its value for automatic learning (TV + owner) is not measurable
      with this data. No fallback in any combination.
    - **No combination wins: nothing switched on**; the VAD hook stays, off.
- **Task 11b judge and brake (15–16/12), on `feat/t11b-fixed-entry`.** VM, `nice 15`, no network, scratch deleted.
  - Owner's 14/12 set (75 calls, 31 TV/no-word), short crop −1.5/+0.5 s with Whisper medium: transcription found
    54/75 calls (crop −2/+1: 50; both: 60), TV kept 31/31 (both: 30/31); 4845 s with the scores below.
  - Keyword score (sum of forced log-probabilities, no prompt), leave-one-out: sum 72/75 calls kept and 30/31 TV
    rejected; mean per token 53–55/75; first token 59–67/75. With `judge_fires.py` (Friday forms only): leave-one-out
    72/75 and 30/31; at −8.41 on the whole set 70/75 and 31/31; highest TV −8.89. Sexta-feira forms: no usable cut.
  - Live conversation log: 43/75 calls opened a conversation with a real request; 0/31 TV (none of them opened one).
  - Calls still woken, labelled calls at entry 0.2: 0.2 → 69/75, 0.3 → 50, 0.4 → 29, 0.5 → 20, 0.6 → 14; second
    resident 7 → 4 → 2 → 1 → 0.
  - **MK2 with the shipped code** (13/12 verifier, voice 0.6): 323.2 h, 563 fires judged in 5058 s, 528 calls. No-word
    fires per hour 0.2 → 0.108, 0.25 → 0.080, 0.3 → 0.077, 0.35 → 0.059, 0.4 → 0.050, 0.5 → 0.025, 0.6 → 0.016,
    0.7 → 0.009; calls woken 527, 497, 469, 436, 403, 345, 276, 186. Target 0.5, brake 0.25 (94%; 0.3 = 89%): the
    rule gives **0.25** with the brake notice. Not applied.
- **Task 11b owner decisions (16/12).** Brake 95% (was 90%). The rule on the cached MK2 result (no new judging):
  0.2 wakes 527/528 (99.8%), 0.25 wakes 497/528 (94.1%): brake 0.2, target 0.5, **0.2** at 0.108 no-word fires per
  hour, brake notice. VM notices name the satellite; thresholds written with 2 decimals; the Advanced form sends no
  number within 0.005 of the current value (tests: another field changed sends no wake threshold; retyping sends
  nothing).
- **Task 12 (16/12), conversation reference: threshold 0.42.** VM, `nice 15`, `--cpu-shares 128`, no network, the 04/12
  guided set (`gui2.pkl`, ECAPA vectors); scratch deleted afterwards. Profiles as `enroll()` builds them (natural files,
  two owner profiles), gate threshold 0.25 (Task 11). Reference of a request = unit mean of its 3 s windows at a 1.5 s hop
  (40 of the 43 requests have one; three are shorter than 3 s). Each reference is tested against the TV-only windows of
  its own session (40 refs × 123 windows split by session = 2830 pairs).
  - **Both numbers.** Profile at 0.25: TV accepted **6/123 = 4.9%** pooled (A3 3/43 = 7.0%, BC 3/80 = 3.8%). Reference at
    **0.42**: **2.33%** pooled (66/2830; A3 6.98%, BC 1.50%; bootstrap 95% upper bound over references 4.8%).
  - 0.42 is the smallest 0.01 step that holds in the pooled data **and** in each session. The pooled number alone is met
    from 0.36 (4.56%), but there A3 is 12.1% against 7.0% and the bootstrap upper bound is 9.0%; the A3 tie at 0.42 is
    exact (6.98% against 3/43). Rows: 0.40 → 2.86% (A3 8.4%, BC 1.9%); 0.43 → 1.94% (A3 5.4%, BC 1.3%); 0.45 → 1.48%.
  - **Deviation: the guided set has no quiet request.** Every request was made with the TV on; the room floor at the
    requests is −36 to −48 dBFS (the 20th percentile of the last 30 s, as the Pi computes it), none ≤ −50, so the plan's
    "quiet requests in the guided set's quiet block" does not exist. Proxy 1 (used for the threshold, pessimistic): the
    TV-on requests as they are. Proxy 2: references from the quiet enrolment recordings (runs of 1, 2 or 3 consecutive
    windows): TV accepted 0.01–0.21% at 0.36 and 0.00–0.02% at 0.42. The rule is met under both.
  - Cost and limits: at 0.42 the reference accepts about 40% of the owner's windows of other requests of the same
    session (the profiles at 0.25: 85%); the worst single reference took 37% of the TV windows of its session at 0.425
    (49% at 0.40; a one-window, short request): the quiet-room check is what protects, not the threshold. No visitor data exists, so how well
    the reference keeps a stranger out is not measured. The quiet enrolment windows of the second recording set are the
    owner too (cosine to the first profile 93.5% accepted), not an impostor set.
  - Implemented: the server `score(reference, reference_threshold)` returns `person: "conversation"` when the reference
    takes a window no profile took, judged at `max(reference_threshold, gate threshold)`; it returns the window `vector`;
    a reference of another dimension or without profiles is ignored; malformed → 400. The gateway keeps the vectors of
    gate turn 1 in memory (never in the turn record), builds the reference from them at each follow-up window when the
    Pi's turn 1 is over, was not reset, and its final room report is quiet (`TurnSession.final_room(1)`;
    floor ≤ −50, `music` is `False`; a missing report, floor or music flag is not quiet); the decisor accepts the
    window by `person == "conversation"`, so a satellite threshold above 0.42 does not undo it; refine skips it; dropped on
    EndFrame/CancelFrame.
  - **Open:** `OFFBEAM_TV_DB` (the off-beam level of the TV, spec Part 6 condition 4) is not set: `offbeam_db` exists
    only since Task 7, so no log has it. Task 13 must set it. Until then the reference uses the floor and the music flag.
    The floor is a 30 s 20th percentile and lags a TV that starts a second after the word; the off-beam value is the fast
    signal for that case.
  - The decision log (`voice_decisions`) does not fit: it records changes of stored values by processes that run on a
    schedule, and a reference is made and lost inside one conversation (its window verdicts are already in the turn
    record as `person: "conversation"`).
- **Task 13 (16/12), learned voices: STOPPED before code on the TV guard (owner decides).** VM, `nice 15`,
  `--cpu-shares 128`, no network, the 04/12 guided set (`gui2.pkl`, ECAPA); scratch deleted afterwards.
  - `OFFBEAM_TV_DB` stays None. `offbeam_db` occurrences: **0** (container logs of the last 720 h, the NDJSON files under
    `/srv/friday/state`, the satellites' synced files). Production runs v0.4.15 (the image tag `friday:v0.4.9` is stale: OTA updates the code without a new tag); the field is sent only by the
    Task 7 code of this branch, so no log can have it until v0.5.0 runs on a Pi.
  - Guard tested: the TV vectors of a calibration (`calibration/<sat>/`), simulated by the TV-only windows of one
    session, tested on the other session (same-session rows are leakage and are not used). Gate threshold 0.25.
    - Window guard (drop a collected window whose best cosine to a calibration TV vector is at or above g):
      calibration A3 → test BC: g 0.25 catches 18/80 TV and 76/129 owner windows, TV clusters 68 and 11 → 50 and 11;
      g 0.20: 44/80 TV, 106/129 owner, clusters → 25 and 10. Calibration BC → test A3: g 0.25: 8/43 TV, 13/71 owner,
      clusters 32 and 11 → 28 and 7; g 0.20: 29/43, 35/71, → 13 and 1. **Fail** (clusters of 6 or more stay).
    - Cluster guard (pass rule written first: a cluster of 6 or more is flagged when its centroid has cosine ≥ 0.25 to
      a calibration TV vector; every TV cluster flagged and no owner cluster flagged): calibration A3: TV clusters
      68 (0.246) and 11 (0.158) not flagged; owner clusters 109 (0.373) and 14 (0.360) flagged. Calibration BC: TV 32
      (0.247) not flagged, 11 (0.291) flagged; owner 65 (0.288) flagged. **Fail.** No other cut searched.
  - Limits: the guided set is TV-on (floor −36 to −48 dBFS), so the production quiet-room rule refuses all of it; it is
    a hard proxy, not the real case (a TV that starts after the word and the 30 s floor misses).
  - Open for the owner: (a) a direction guard: collect only turns whose locked beam is away from `tv_azimuth_deg` (only the MK2 has the XVF3800 with direction and beam; the MK1 has the Jabra)
    (needs the angle in the turn's room report: Pi and gateway change); (b) a stricter spread (for example ≥ 5 days, or
    a minimum of conversations per day); (c) collect only the wake-word turn (turn 1, its windows agree with the wake
    word's own window), so the TV enters only through a false wake; (d) defer Task 13 until quiet-room data with
    `offbeam_db` exists after the v0.5.0 alpha. Also open: a satellite with no ECAPA calibration file (all of them at
    the first start of v0.5.0) — learn no voices there (fail closed) or learn without the calibration part of a guard.
- **Task 13 follow-up (16/12), TV guard candidates measured (owner's request; no product code). All FAIL.** VM, `nice 15`,
  `--cpu-shares 128`, no network, ECAPA (SpeechBrain checkpoint) + Silero 6.2; scratch deleted. Data: 04/12 guided set
  as turns (owner requests from the wake word, A3 10 / BC 33; TV-only cut into 7.5 s pseudo-turns, A3 18 / BC 32),
  owner quiet enrolment (28 turns of 7.5 s), MK2 labelled wake clips of 13–14/12 (owner 68, second resident 7, TV 23).
  Windows 3 s / 1.5 s, RMS ≥ −45 dBFS. All audio 16 kHz, so the 6–8 kHz band is the top edge (up to Nyquist).
  Pass rule (fixed first, per test session, clusters of all kept windows, average linkage at 0.25): no TV cluster ≥ 6
  survives and no owner cluster ≥ 6 is lost. Without a guard: A3 TV cluster 54, owner 48; BC TV 115 and 18, owner 57.
  The second resident has no enrolment on the VM (empty folder); her 7 wake clips (34 windows) are the only data.
  - **A, wake-word turn only (all windows ≥ 0.25 to the wake window):** guided TV removed by construction (no wake word);
    owner cluster A3 48 → 25 (lost: fail). Real MK2 turns kept: owner 8/68, second resident 0/7, TV wake turns 10/23.
  - **B, coherence (min cosine of consecutive windows):** TV is more coherent than people (median TV 0.72, owner
    TV-on 0.70, owner quiet 0.75, MK2 owner wake 0.29, second resident 0.27, MK2 TV 0.35). 0.78: TV clusters gone, owner
    clusters A3 48 → none, BC 57 → 13; all MK2 owner and second-resident turns lost. Cut chosen on A3: none passes;
    chosen on BC (0.78) fails on A3.
  - **C, mean Silero probability in the turn's non-speech frames:** medians TV 0.168, owner TV-on 0.165, quiet owner
    0.021, MK2 owner 0.072, second resident 0.073. 0.05: TV A3 gone, BC 115 → 6; owner clusters lost in both; MK2 owner
    42/68 and second resident 6/7 turns lost. No cut passes on either session.
  - **D, wake score minimum:** from the 14/12 labelled set (no new data): owner calls kept 69/75 at 0.2, 50 at 0.3, 29 at
    0.4; second resident 7 → 4 → 2; the two labelled TV fires sit in 0.2–0.3. A minimum of 0.3 loses 3 of 7 second-resident
    calls and 19 owner calls to remove two TV fires; it does not act on TV that talks after a real call.
  - **E, spectral on Silero speech frames (window AUC TV vs owner, same session; matched level ±2 dB in brackets):**
    rolloff 85 % A3 0.27 (0.24) / BC 0.72 (0.46); rolloff 95 % 0.18 (0.17) / 0.65 (0.33); crest 0.34 (0.44) / 0.35 (0.40);
    E(30–100)/E(300–3000) 0.49 (0.44) / 0.71 (0.84); E(6–8k)/E(300–3000) 0.06 (0.02) / 0.64 (0.45); flatness 0.19 (0.17) /
    0.78 (0.52). The direction flips between sessions for most features. Cut chosen on one session, turn filter on the
    other: every feature fails both ways (for example crest, A3 → BC: TV 115/18 → 12/12, owner 57 → 39).
  - **Combinations** A+B 0.78, A+C 0.05, B 0.78+C 0.05, A+B+C: TV removed, owner clusters lost; fail on both sessions.
  - Limits: the guided owner speech is TV-on; MK2 clips mix the wake word and the request; TV in MK2 clips may count a
    clip twice when two voters labelled it. Consistent with Amazon's media detector (spectral alone ~62–68 %).
- **Task 13 follow-up 2 (16/12), word and session rules from the conversation log (owner's request; measure only, no
  paid calls).** Labelled clips of 13–14/12 (owner 68, second resident 7, TV 23) joined to the living-room satellite's
  conversation log (`/share/claude-voice/conversations`, first turn starting −5 s to +60 s after the fire). Scratch
  deleted; no text copied.
  - **Coverage.** A conversation exists for owner 29/68, second resident 3/7, **TV 0/23**: the labelled set is mostly
    replay fires at entry 0.2 that never opened a live conversation, and no TV fire did. Turn-1 fields: transcript owner
    27/29, second resident 1/3; tool call 21/29 and 0/3; clarifying reply 0 and 0; `<no speech>`/dropped 0 and 1; turn
    index 29 and 3. TV: no field for any turn, so "TV kept ≤ 1 of 23" cannot be measured. The guided set has no
    transcripts of the TV-only stretches (they were never conversation turns): its TV clusters cannot be tested either.
  - **Kept (turn 1 with transcript; owner of 29, second resident of 3):** rule 1 (vocative or command/question word)
    15 and 1; rule 2 (no mid-discourse opener) 27 and 1; rule 3 (length) 24 and 0; rule 4 (no media marks) 27 and 1;
    rule 5 (session signals) 27 and 1; 1+2+3+4 14 and 0; 1+2+3+4+5 14 and 0; 3+4+5 24 and 0; 1+5 15 and 1. Rule 6: the
    4 follow-ups of conversations whose turn 1 passed 1–4 are all kept. **Fail**: no rule keeps the second resident
    (her turns have 0–1 words or no transcript), and only rules 2, 4 and 5 keep ≥ 90 % of the owner (27/29 = 93 %).
  - Failure patterns: the transcript of turn 1 usually does not hold the wake word (the word is before the turn), so
    rule 1 depends on a command word; owner requests are short (median 3 words, 6 of 29 with 0–1 words: "luz", "ok"
    type), which rule 3 rejects; the second resident's turns are 0–1 words or `<no speech>`.
- **Task 13 follow-up 3 (16/12), audit and the real criterion (owner's request; measure only).** VM, `nice 15`,
  `--cpu-shares 128`, no network, ECAPA + Silero 6.2; scratch deleted.
  - **Audit (data and pass rule against the real input at that point of the pipeline):**
    - Task 11 threshold (95th percentile of TV-only windows; owner barred on TV-on speech), Step 2b (refine replay), the
      enrolment quality gate (enrolment files; TV and owner-barred on the guided set) and Task 11b (real ambient,
      labelled calls): **match** (the gate scores every turn, TV on or off; refine sees accepted windows of any room).
    - Task 12 reference threshold: **does not match** (production builds a reference only from a quiet first turn; the
      0.42 was fitted on TV-on requests). Re-run with 175 quiet references (2–3 consecutive enrolment windows): the
      rule (pooled ≤ 4.9 %, each session ≤ the profiles' 7.0 % / 3.8 %) already holds at **0.20** (pooled 3.3 %, A3 5.3 %,
      BC 2.2 %); 0.25: 1.0 % / 2.2 % / 0.4 %; 0.42: 0.00 % / 0.01 % / 0.00 %. The server judges at max(reference, gate
      threshold), so the quiet-reference rule allows the gate threshold itself (0.25). Not changed: owner decides.
    - Task 13 guards of follow-ups 1–2: **do not match** (they required owner TV-on clusters to pass; production
      collects only quiet turns). Re-run below.
  - **Guard with the real criterion.** Turns: TV-only 7.5 s pseudo-turns (A 18, B 32), owner TV-on requests (A 10,
    B 33), owner quiet enrolment 7.5 s pieces (A: one recording set 31, B: the other 28). Pass rule: 0 TV, ≤ 5 % owner
    TV-on, ≥ 80 % quiet eligible, cut chosen on one split and tested on the other.
    - Medians: Silero in non-speech gaps TV 0.162/0.178, owner TV-on 0.167/0.165, quiet 0.041/0.021; consecutive-window
      coherence TV 0.72, owner TV-on 0.69–0.70, quiet 0.58–0.75; short floor (20th percentile of 100 ms frames of the turn)
      TV −43.8/−41.3 dBFS (lowest −54.7), owner TV-on −36.5/−33.8, quiet −53.3/−52.6.
    - Short floor ≤ −50 alone: A TV 0/18, TV-on 0/10, quiet 24/31 (77 %); B TV 5/32, TV-on 0/33, quiet 22/28 (79 %): fail.
    - Gap alone: no cut meets the TV limit on A; chosen on B (0.04) → A TV 1/18, quiet 15/31: fail.
    - Coherence alone: TV is as coherent as people (0.8 removes TV but keeps 5/31 and 11/28 quiet): fail.
    - Gap + short floor: chosen on A (0.10, −50) → B TV 2/32, TV-on 0/33, quiet 21/28 (75 %); chosen on B (0.06, −50)
      → A TV 0/18, TV-on 0/10, quiet 16/31 (52 %): fail. Adding coherence picks no coherence cut (same result).
    - Limits: the quiet pieces are enrolment recordings cut into 7.5 s, not real turns (`sessao` is ~18 % speech, so
      many pieces are mostly waiting); the 30 s floor of production would refuse every guided TV turn in steady state,
      so the real threat (TV that starts after the word) is only modelled by the short floor.
  - **Whole-pipeline simulation: not run.** No public speaker corpus with speaker ids and enough audio is on the VM:
    Common Voice 27.0 pt was used on Kaggle only; the VM holds 10 reference voices of 7 s each
    (`tts_samples_20261027/refs`) and XTTS-v2 synthetic clips (300 voices, two clips of ≤ 2.3 s each), too short for
    ≥ 6 windows in ≥ 3 conversations. Needs a corpus download (owner decides).
- **Task 13 follow-up 4 (16/12), whole AutoVoice Learning pipeline simulated: FAIL (TV profiles).** VM, `nice 15`,
  `--cpu-shares 128`, no network; corpus MLS Portuguese (OpenSLR 94, read only at
  `/srv/nobackup/corpora/mls_portuguese_opus/`), background = the 382 s of TV-only audio of the 04/12 guided set;
  ECAPA, gate threshold 0.25; scratch deleted.
  - Set-up: 6 MLS speakers to learn (speaker 6 stops after day 5), 19 others as impostors and babble; 36 days. Each
    day and speaker: 3 quiet turns (4–7 s speech at −30 dBFS, room noise −62 dBFS, 0.5 s before and 1 s after),
    2 turns with TV at SNR 0/5/10/20 dB and 1 with three-talker babble at 5/10 dB (the background goes on in the pauses);
    each day also 1 turn of two speakers and 4 TV-only turns (−32 dBFS). Collection rule: short floor ≤ −50 dBFS (the
    30 s floor is not modelled separately: it is slower and never stricter here) + one voice (every window pair ≥ 0.25).
    Leakage: a TV-only turn passes the floor with probability 5/32 (the Part 2 rate). Nightly grouping: average linkage,
    cut 0.25; profile at ≥ 6 windows, ≥ 3 conversations, ≥ 2 days; windows kept 30 days. Held-out files for the tests.
  - Collection: quiet 548/555 turns; TV mixed 58/370 (the floor refuses most); babble 0/185; TV-only 28/144 (the forced
    leak, 2 more refused as two voices); two speakers 3/36 (33 refused as two voices).
  - Learning: **all 6 speakers learned on night 2** (3 quiet turns per day). **Zero merges** of two speakers. Split
    of one speaker into two profiles: 20 profile-nights over 36 nights (late nights, after expiry trimmed clusters).
  - **TV: fails.** The leaked TV-only windows build their own profiles from night ~20 (night 30: three TV profiles of
    40, 16 and 12 windows, one with 4 windows of a learned speaker) and attach to a learned profile (speaker 6, after it
    stopped speaking: 28 TV windows of 84 on night 30). Profile-nights holding any TV window: 72.
  - Accept at 0.25 with the night-30 profiles (windows), speaker profiles only / all profiles: same speaker clean
    80/80 / 80/80; TV 20 dB 80/80 / 76/78; TV 10 dB 77/80 / 76/80; TV 5 dB 69/80 / 58/80; other speakers clean 52/76 /
    59/76; other speakers with TV 10 dB 34/76 / 47/76; TV-only 44/60 / 59/60. So a learned profile lets most
    strangers and TV windows through at the gate threshold: MLS read speech of many speakers at one level sits closer
    than the household voices, and 0.25 was fitted to the household TV, not to unknown speakers.
  - Conclusion: the collection rule + nightly grouping learn clean speakers fast and never merge them, but any TV leak
    at the Part 2 rate becomes a profile within weeks. A further guard on the profile (for example a minimum number of
    days with 3 or more turns, or a refusal of clusters whose windows come only from turns without a request) is
    needed before Task 13 can ship; also the accept rates for strangers need the owner's view of what a learned voice
    may let through.
- **Task 13 follow-up 5 (16–17/12), pipeline re-run with real-use inputs: FAIL (TV profiles from night 4).** VM,
  `nice 15`, `--cpu-shares 128`, no network; household audio read only; scratch deleted.
  - **Real TV false activations (MK2).** 642 "friday" activations of 21/11–15/12 with ambient audio (25 days), each
    judged by the local Whisper medium keyword score of Task 11b (cut −8.41; on the 14/12 labels 72/75 calls kept,
    30/31 TV rejected). **228/642 had no spoken word: 9.1 per day** (some may be calls the judge missed, about 4 % of
    calls). "Sexta-feira" activations (71) are out: that word has no validated cut. Cross-check from the conversation
    log (05–15/12, 311 activations with an id): 212 led to a tool call; at most ~8 per day led to no real request.
  - **Real TV clips through the collection rule** (the 10 s after each no-word activation, from the ambient audio):
    short floor ≤ −50 dBFS 140/228, one voice 98/228, 30 s floor at the wake ≤ −50 (or unknown) 226/228; **all three:
    68/228 (30 %)**, on 20 of 25 days. The no-word activations are mostly in quiet rooms, so the floor does not stop them.
  - Speakers: `mls_pt_farfield_v1` (98 speakers; 8 learners with ≥ 15 enrolment files, one stops after day 5; held-out
    test split). 40 days; per day and learner 3 quiet turns, 2 with real TV at 0/5/10/20 dB, 1 with babble at 5/10 dB;
    1 two-speaker turn; TV-only turns = the real clips of one real day per simulated day, in calendar order.
    Collected: quiet 845/855, TV mixed 146/570, babble 1/285, two speakers 3/40, TV-only 136/456.
  - Result: all 8 learners learned on night 2; **0 merges**; 20 speaker-split profile-nights. **A TV-majority profile
    exists from night 4** (night 30: five TV profiles of 63, 33, 22, 35 and more windows); 223 profile-nights hold TV
    windows. Recurring TV alone: first TV profile on night 4 with the real rule, night 3 with the floors ignored.
  - Accept on held-out windows, learned speaker profiles only (TV profiles left out):

    | Threshold | Same clean | Same TV 20 dB | Same TV 10 dB | Same TV 5 dB | Others clean | Others TV 10 dB | TV-only |
    |---|---|---|---|---|---|---|---|
    | 0.25 | 112/112 | 111/112 | 110/110 | 107/112 | 100/120 | 81/120 | 183/698 |
    | 0.30 | 112/112 | 112/112 | 111/112 | 102/112 | 67/117 | 48/120 | 101/698 |
    | 0.35 | 112/112 | 109/112 | 112/112 | 100/112 | 36/119 | 18/120 | 34/698 |
    | 0.40 | 111/112 | 111/112 | 102/109 | 100/112 | 13/117 | 10/120 | 11/698 |
    | 0.45 | 111/112 | 111/112 | 105/112 | 84/112 | 7/118 | 1/114 | 3/698 |

  - Reading: the profiles of learned voices stay good to 0.40 (same speaker ≥ 89 % even at TV 5 dB) and there let
    11 % of other speakers and 1.6 % of TV windows through; at 0.25 they let most strangers through. A stricter
    threshold fixes what a learned voice admits, not the TV profiles: those are built from the TV's own recurring voices
    in quiet rooms, which the floor, one-voice and spread rules all pass.
- **Task 13 (17/12), owner decisions and implementation.** The owner listened to the "TV profile" sample: the voices
  were the owner. Measured (MK2, 21/11–15/12, ECAPA, house profiles rebuilt from the enrolment files): 225/643
  activations without the spoken word; 68 pass the collection rule; 44/68 match an owner profile at ≥ 0.25 (27 at
  ≥ 0.40); 35/68 had a logged answer within 10 s; none matches F.R.I.D.A.Y.'s voice at ≥ 0.40 (2 at ≥ 0.25); about a
  quarter match nobody. Decisions: learned voices judged at **0.40** (`LEARNED_THRESHOLD`; enrolled 0.25 and reference
  0.25 unchanged); a window or group at ≥ **0.35** to an enrolled profile never becomes `voz_N`; no TV guard beyond the
  collection rule (no request/tool-call guard, no wake judge); no growth of learned voices (deferred:
  `docs/evolution/learned-voice-growth.md`); recheck after one quiet-room alpha week (promotion gate).
  - Implemented: `learned_voices.py` (collection, nightly grouping 01:00–05:59, expiry, merge at enrolment,
    `voice_pending`, decision log `learned_voice`, now in `NIGHTLY`), route `POST /v1/speaker_gate/collect`
    (localhost, 1–6 turns of 0.5–15 s; audio never written), learned profiles in `score` only at ≥ 0.40, notices
    `voice_learned`/`voice_merged`/`voice_pending` (push and Telegram), CLI `speaker_gate learned-voices list|forget`
    (in the speaker gate command, not in `__main__`, which has no command line). Gateway: the gate keeps each turn of
    nobody enrolled with its Pi turn id; after the conversation (opened by the word or the green button, not cancelled,
    answer not cut within 2 s) the turns with a quiet final room report go to the server.
  - Not done: the gate threshold recompute hook (the recompute is not built).
  - Essentials backup: also copies `state/speaker-gate/learned/` (owner, 17/12). Notices use the HA area name as
    written (owner, 17/12).
  - Measurement data kept on the VM (no audio): `/srv/nobackup/tmp-cache/wake-judge/`, `/srv/nobackup/tmp-cache/voice-check/`.
- **Task 15 taken out of v0.5.0 (owner, 17/12).** The MK2 logs (18/11–17/12) show the fallback would act on about 46% of
  wake words with a target (θL) a median of 39° from the caller, and in two-beam mode a lock lasts the whole
  conversation. Commits ee5dd90 and 2b23615 are undone on this branch and kept on `feat/doa-lock-fallback`. Analysis:
  `docs/research/2026-12-17-doa-beam-lock-review/`; current behaviour: `docs/how-it-works/direction-of-arrival.md`.
- **Task 15 (17/12), beam lock fallback.** "Too few readings" is the existing `doa.MIN_AMOSTRAS = 3` speech readings in
  `JANELA_DECISAO_S` (1.5 s) of the free beam, counted with `Direcao.contar` (no new constant). In `doa.Regra.palavra`
  (one-beam path and the two-beam path, after the TV-sector retry) a word with fewer than 3 readings and a known θL
  (`FeixeEscuta.theta_deg`, through `_direcao_aprendida`: None when the listening beam is off or nothing is learned)
  locks the beam at θL, `ultima_decisao` = `locked_learned`, and a `{"lock_fallback": {learned_deg, n_free,
  locked_deg}}` line is logged. Three or more readings that disagree keep today's result (no lock); the Beam lock switch
  still wins (off = no lock); the fallback does not run when the listening beam is off. Owner decision (17/12): no
  fallback toward the TV. If `tv()` is known (both the one-beam and the two-beam path; the one-beam path has no TV
  sector of its own, so the guard uses the same `TV_SETOR_GRAUS` = 30° test wherever a TV direction is configured) and
  θL is within that sector, there is no lock and `{"lock_fallback_skipped": {reason: "tv_sector", learned_deg,
  n_free}}` is logged.
- **Task 16a (17/12), clips and labels in the server agent.** `labels.py` (routes added in `__main__.py` with the agent
  token, the same one the integration uses on the websocket). Clip id = `sha256(source, path under the source)[:24]`
  in hex: opaque, stable, and never turned into a path (the routes list the sources again and serve the file the listing
  found; links are not followed). Kinds: `activation`, `near_miss`, `barred` (barrada_, sem_voz_, _paciencia_, sombra_),
  `gate`, `session`. Choices the plan left open, for the owner: (1) `contexto_*` (30 s) files are not listed;
  (2) shadow clips (`sombra_`) count as `barred`; (3) the audio is served as it is on disk (no conversion): a file that is
  not 16 kHz mono is served in its own format; (4) a label for a clip the server no longer holds is refused (404), all
  four answers and `by` are required, and a second label for the same clip is a new line (the last one counts);
  (5) gate clips have `sat: null` (the file name has no satellite) and `at` = file time; (6) sessions folder:
  `<sessions>/*.wav` and `<sessions>/<folder>/*.wav`; (7) the list has no `labelled` flag (the page may need it).
- **Task 16b (17/12), labelling panel in the integration.** `labels_panel.py` registers the panel (`friday-labels`,
  sidebar "Rótulos de voz", `require_admin=True`, served from `/friday_frontend/friday-labels.js?v=<version>`, same
  static folder as the cards) and three websocket commands, each `@websocket_api.require_admin`: `friday/labels/list`
  (`kind`, `limit` 1–1000), `friday/labels/audio` (`clip`, 24 hex digits only) and `friday/labels/label` (`clip` + the
  four answers, checked against the server's lists). They use the server agent's own connection (`agent_get`, new
  `agent_post_json`), so the token stays in HA. Server side, two small additions: each clip carries `labelled` (a line in
  labels.ndjson), and the list takes `limit` (default 200, capped at 1000, newest kept; 400 for a value below 1 or not a
  number). Choices the plan left open, for the owner: (1) the audio goes to the page as base64 inside the websocket
  result and the page plays it from a blob (no URL at all); a clip over 12 MB is refused (`too_large`); (2) `by` is the
  signed-in administrator's name, taken in HA and never sent by the page; (3) the page shows 200 clips, newest first, with
  a "só sem rótulo" switch on by default, and after "Salvar" opens the next clip without a label; (4) saving needs all
  four questions answered ("Não sei" counts), and a labelled clip can be labelled again (the last line counts);
  (5) a `limit` above 1000 on the server is capped, not refused; (6) the answers' words in the page: who = Dono da casa /
  Outro morador / Visita / TV ou outro aparelho / Ninguém (só ruído) / Não sei; no household names in the repo.
  Tests: `tests/integration/test_labels_panel.py`, `tests/frontend/labels-format.test.mjs`, three more in
  `tests/agents/test_labels.py`.
- **Task 16b addition (17/12), "Escute e pontue" mode.** Owner request: a round of 10 random clips without a label.
  Server: `GET /v1/labels/clips?sample=N` (1-50, 400 otherwise) returns N clips drawn with `random.sample` among the
  ones without a label, after the `kind`/`since` filters, no repeats, fewer when fewer exist, `limit` ignored; the
  websocket command `friday/labels/list` takes `sample` (1-50) and forwards it. Page: `ListenBatch` in
  `labels-format.js` (tested) holds the round (index, answers, saved, skipped); one clip at a time with the player, the
  same four questions, "Salvar e próxima" (off until all four are answered, saves only on the click, locks the buttons
  without redrawing so the audio is not restarted), "Pular" (saves nothing), progress `3/10`, kind and date/time (no
  file path, no satellite id), a summary after the last ("N de 10 trechos rotulados."), "Mais 10" and "Voltar", and an
  empty message when nothing is left. Choices the plan left open: (1) the draw is uniform over the clips, so a kind
  with more clips shows up more when the filter is "all" (no balancing by kind); (2) a clip skipped in a round can come
  back in the next draw (it still has no label); (3) the round uses the page's kind filter, not the "só sem rótulo"
  switch; (4) a failed save keeps the clip and its answers on screen with the error.
- **Task 16b addition 2 (17/12), responsive page, context listens, design.** (a) Server: `GET /v1/labels/clips/<id>/context
  [?seconds=N]` (1-30) serves the satellite's `contexto_<clip>.wav` found next to the clip by the listing itself (never a
  path from the client, links refused, only satellite uploads), whole as it is on disk, or its last N seconds cut with the
  `wave` module in the file's own format (a file shorter than N, or one `wave` cannot read, is served as it is); 404 when
  there is none. Each clip carries `has_context`. The `contexto_*` files stay out of the list. Websocket: `friday/labels/context`
  (`clip`, optional `seconds`), admin only. (b) Where the word sits in the 30 s context (satellite/program): the context is
  the last 375 x 80 ms chunks of the audio buffer. For an activation it is written at detection, so it ENDS at detection
  and the word, which the program hears about 0.3 s late, ends about 0.3 s before the end (starts roughly 1 s earlier);
  the request that follows is not in it (only in the 3.5 s clip: 2.0 s before detection plus 1.52 s after). For refused
  and shadow clips it is written when the clip is saved, 1.52 s after detection, so the word ends about 1.8 s before the
  end. Either way the word is in the last seconds, and the clip's 3.5 s are the tail of its context. So "Ouvir mais
  (15 s)" is the last 15 s (no window with audio after the word exists), "Contexto" is all 30 s; near misses never get a
  context. (c) Sampling stays uniform over the unlabelled (a test draws 40 times from 20 short and 20 long clips and
  expects about half of each); no clip is stretched, padded or trimmed. (d) The page: waveform drawn from the decoded audio
  (flat bars if the browser cannot decode), click or arrow keys to seek, one column up to 720 px or when HA says
  `narrow` (list first, then the clip with a back button, a menu button for the sidebar), 44 px or taller targets, the
  action bar sticks to the bottom of the card. Choices left open: a "Trecho" button returns from a context to the clip;
  the draw may bring back a clip that was skipped; the page cannot be seen here (no browser): the layout is checked by
  tests of the pure helpers and a render smoke test, not by eye.

- **DoA log fixes (17/12, owner-approved):** (1) `TravaFeixe.nova_conversa()` (called at each wake word by
  `Regra.palavra`) clears `travada_desde`, `motivo_soltura` and `soltada_em`, and `two_beam_summary` reports
  `release: null` with `lock_s: 0` when the conversation never locked (no more stale values from the previous lock);
  (2) `doa.py` module docstring rewritten to the free-beam source, about 6 Hz, one-beam release after her first answer and
  two-beam lock for the whole conversation; (3) `poll_log` (`[ms, deg, energy]` per poll of the decision window) in
  `wake_direction` and `two_beam_reaim`, and `free_mean_deg` in `wake_direction`. Page `direction-of-arrival.md` §8 and
  §9 (item 5 done) updated. No change to the beam lock behaviour.

- **Task 17 Step 1 (17/12), CPU acceptance: FAIL (gate verdict p99 1.21 s, 8 deadline expiries; owner decides).** VM
  (4 cores), 934 s, nothing under `/srv/friday/state` touched, production `friday` container untouched (same start
  time, 0 restarts, idle). How the branch ran: (a) the branch's server agent `speaker_gate` routes (`add_routes`, not the
  whole `__main__`) as a host process in a scratch venv from `agents/server/requirements.lock` (Python 3.13), ECAPA from
  the vault (hash checked), scratch state, profiles enrolled from the 04/12 `voicelock2/vozes`; (b) per set, one throwaway
  container (`python:3.11-slim` + `voice_gateway/requirements.lock`, `--network host`, default CPU shares) with the branch's
  real `PortaoDeVoz` fed in REAL TIME, one conversation after another (`dialogues` 40 cases/500 s of audio, `guided_tv`
  43/679 s; each pass complete at least once), scoring live over HTTP against (a) with `PRAZO_S` 1.0 and the real
  refine calls; beside it `tools/turn_replay/replay.py` looping the same set on a virtual clock (real Silero 6.2, real
  `TurnModel`, two threads), heavier than real use. Not exercised: learned-voice collect and the conversation reference.
  Household audio read only; scratch, image and containers deleted; latencies and CPU cached gzipped in
  `/srv/nobackup/tmp-cache/task17/` (no audio, no vectors).
  - CPU of the host: mean 83.6% busy, p95 95.3%, max 98.9%; load1 mean 4.27, max 5.41 on 4 cores.
  - Gate score call (client round trip, every window), ms: `dialogues` n 421, p50 411, p95 520, **p99 582**, max 1501
    (1 call over 1 s); `guided_tv` n 293, p50 419, p95 543, **p99 1502**, max 1506 (7 over 1 s); both together n 714,
    p50 415, p95 532, **p99 1212** (8 over 1 s). The deadline-hook view (`nota`, answers that arrived in time): p50 410,
    p95 519, p99 579 (n 411) and p50 419, p95 515, p99 596 (n 282).
  - Fail opens: **8 deadline expiries** (1 + 7: the CPU fail open) and 5 + 24 turns of 69 + 55 that ended `fail_open`
    (the other turns are the 60 s "unavailable" cascade after a late answer). Each deadline expiry cost one client
    timeout (1 + 5).
  - Cause (reconstructed from the timestamps, not a new run): the gateway sends one `refine` per accepted window when a
    turn ends (about 3.6 per turn: 452 refines, 230 timed out at the client's 1.5 s). `SpeakerGate.refine` holds one
    lock for a 270–290 ms ECAPA embedding, and every request waits on that lock inside a thread of the agent's default
    pool (8 threads on this host), so a burst of 8 or more fills the pool and the `score` calls (also `to_thread`)
    queue behind it. With the pool occupancy simulated at 0 to 7 pending refines the 700 score calls have p99 about
    570 ms and one call over 1 s; with 8 or more, 7 of 8 calls are over 1 s. Back-to-back conversations with no gap are
    harsher than the house, but one long accepted turn alone gives 7 refines at once.
  - The two replays under the same load (31 and 84 passes): `dialogues` split 3–5 of 40 (limit 6), median delay 0.92–1.05 s
    (limit 0.9 at idle: 0.86 s), p90 1.41–1.69 s (limit 1.45), call median 323–405 ms (245 idle); `guided_tv` split 0–1,
    `grace_empty` 0. So a full CPU also slows the turn model call by about 1.5x and the dialogue delays.
  - Not changed: no code touched. Options for the owner: give `refine` (and `collect`) their own small executor or a
    non-blocking try-lock so they never occupy the score pool; send fewer refines per turn; or accept the fail open (the
    turn goes through unfiltered). Decision needed before the release.
- **Task 17 Steps 2–3 (17/12).** `docs/release-notes/v0.5.0.md` rewritten (Task 15 not mentioned; DoA journal fix under
  Fixes; `direction-of-arrival.md` and `docs/evolution/` under Repository tooling; learned voices at 0.40; "Rótulos de
  voz" with "Escute e pontue"; 8 promotion gate items; `(#N)` placeholders until the PR exists; the CPU Known limit line was
  removed after the fix below). `scripts/public_surface.py` OK; `test-all.sh` (`FRIDAY_TEST_DIR=ha-friday-wt-turnarb-t17`) ALL GREEN: integration, agents and tools 1773 passed, 29 skipped; voice gateway 899 tests OK (6 skipped); server tools 34, 82, 31 and 16 OK; satellite image 20 OK.
- **Task 17 refine fix and Step 1 rerun (17/12, owner approved option 1): PASS.** `speaker_gate.add_routes` gives `refine` and
  `collect` each its own single-thread executor (closed on app cleanup), so neither takes threads of the default pool that
  `score` needs; both stay best effort and behave as before. Tests first (`tests/agents/test_speaker_gate.py`): with the
  loop's default pool pinned to 8 threads like the VM (the runner's own pool is larger and hid the problem), 20 refines
  of 0.15 s, and 16 collects of 6 windows each, are in flight while one `score` must answer in under 0.5 s and 0.25 s: they
  failed before the change (1.81 s and 0.49 s) and pass after; speaker-gate and learned-voices suites 114 passed.
  Rerun exactly as the first run (same harness, sets, real-time gate feeders, looping replays, `PRAZO_S` 1.0, branch code with
  the fix synced to the VM, 923 s, production `friday` untouched: same start time, 0 restarts, idle; scratch, image and
  containers deleted; numbers cached as `*_fix_rerun` in `/srv/nobackup/tmp-cache/task17/`):

  | | first run | rerun with the fix |
  |---|---|---|
  | score calls, both sets (n) | 714 | 925 |
  | p50 / p95 / **p99** / max (ms) | 415 / 532 / **1212** / 1506 | 418 / 540 / **622** / 684 |
  | `dialogues` p99, `guided_tv` p99 (ms) | 582, 1502 | 642, 620 |
  | calls over 1 s | 8 | **0** |
  | deadline expiries (CPU fail opens) | 8 | **0** |
  | turns ended `fail_open` | 5 + 24 | **0 of 69 + 55** |
  | client timeouts of `score` | 6 | 0 |
  | host CPU busy mean / p95 / max | 83.6 / 95.3 / 98.9 % | 87.8 / 97.4 / 100 % |
  | host load1 mean / max (4 cores) | 4.27 / 5.41 | 4.64 / 5.94 |

  Gate verdict latency (`nota`, answers in time) p99: 643 and 594 ms (n 441, 464). The refines still run and still time
  out at the client's 1.5 s cap (282 of 588 in the rerun): that is the same best-effort behaviour, now harmless to `score`.
  The replays under the same full CPU: `dialogues` (28 passes) split 1–4 of 40, median delay 0.97–1.08 s, p90 1.42–1.85 s,
  model call median 369–483 ms; `guided_tv` (79 passes) split 0–1, `grace_empty` 0 in both. A full CPU makes the turn
  model call and the end delays slower than at idle (the Task 10 limits were measured on an idle host): that is the
  Task 10 limits' idle assumption, not a gate problem.
- **Whole-branch review (18/12).** Fixed: a `score` no longer waits for the learned-voices night pass (`touch` is best
  effort, skipped while the grouping holds the lock; the grouping costs about n³: 13 s at 300 windows, 95 s at 600 on
  the HAOS box; production has no collected windows yet). The gateway loop test keeps every state file in its temp
  dir (the `Permission denied` lines on the VM). A guard test keeps the satellite's delivery types equal to the
  gateway's. Notes: brain skills come with the OTA update; gate at 8 items; `All changes` has #88–#90. Checks:
  `public_surface.py` OK; `test-all.sh` (`FRIDAY_TEST_DIR=ha-friday-wt-turnarb-final`) ALL GREEN (agents/integration/tools
  1780 passed, 29 skipped; voice gateway 905 OK, 6 skipped; server tools 34/82/31/16 OK); satellite program suite in a
  `--rm` python:3.13 container on the VM with its lock: 1846 tests OK, 7 skipped. Scratch deleted.
