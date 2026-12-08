# v0.4.15 morning fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the failures of 08/12: speech lost before the voice connects, the far satellite answering, the routine and agenda going wrong, and soft speech missed in a quiet room.

**Architecture:** Gateway changes in `voice_gateway/`, satellite changes in `satellite/program/`, one house package outside the repo. Each task is independent and ends with tests and a commit.

**Tech Stack:** Python, Pipecat 1.12 (only inside the `friday` image), unittest, openWakeWord VAD on the Pi, Home Assistant Jinja.

**Spec:** `docs/superpowers/specs/2026-12-08-v0415-morning-fixes-design.md`

## Global Constraints

- Work on branch `docs/v0415-morning-fixes`, renamed to `fix/v0415-morning` before Task 1 (`git branch -m fix/v0415-morning`); `git fetch` first and rebase on `origin/master`.
- Never edit anything in production. No deploy, merge, tag or push without the owner's OK. No paid model runs.
- Never open or print any file holding passwords, tokens or house values (the repo hook blocks them; do not work around it).
- Texts a model reads (tool descriptions, results, instructions) are facts in Portuguese: no orders, no ready phrases, never name the mechanism (satellite, brain, server) in anything she may say aloud.
- New identifiers, files and config keys in English; code comments follow the file's language. Commits in English.
- Test commands. Satellite (HAOS): `cd satellite/program && python3 -m unittest -q <module>`. Gateway modules without Pipecat: `cd voice_gateway && python3 -m unittest -q <module>`. Tests that need Pipecat are skipped locally and run by `bash scripts/test-all.sh` (copies the tree to the VM and uses the friday image): a skipped test is not a pass.
- Values from the spec: takeover margin **6 dB**; late window **1.5 s**; quiet floor **-50 dBFS** (20th percentile of 80 ms chunks over **30 s**, at least **8 s** of history); gain **+12 dB**; catalog ceiling **2500**; teaching request **300** chars; step detail **6000** chars.
- Stop and ask when the code does not match what a task describes.
- `docs/releasing.md` binds every task: do not remove or rename an entity, service, event, setting or voice tool (stop and ask); report any behaviour change or house-side step so it goes into `docs/release-notes/v0.4.15.md`. `python3 scripts/public_surface.py` must say OK.
- Models: implementers `haiku`, per-task reviewers `sonnet`, final branch review `opus` (owner's standing choice).

## Review Focus

- The voice service never becomes ready: held audio is released after 10 s and the session does not hang (Task 1).
- A late claim from a satellite that is already in a conversation must not cancel the other one (Task 2).
- A taken-over session that connects only afterwards must stay silent and close without the error sound (Task 2).
- The conversation ends before her reply does: a deferred volume is not applied twice and nothing raises (Task 4).
- The person changes the volume while she reads the routine: the routine's closing volume must not override it (Task 4).
- Right after a restart the room has no 8 s of history: it counts as not quiet, no gain, no whisper (Task 7).

---

### Task 1: Audio held before the voice is ready goes inside the first turn

**Files:**
- Modify: `voice_gateway/whisper_mode.py` (`PiSpeechTurns`)
- Modify: `voice_gateway/bot.py` (`SeguraAudioAteGemini` ~1005; `PiSpeechTurns(...)` ~1756; pipeline ~1793)
- Test: `voice_gateway/test_whisper_mode.py`

**Interfaces:**
- Produces: `SeguraAudioAteGemini(llm, ativo: bool = True)` (`ativo=False` passes audio through). `PiSpeechTurns(..., widen_preroll: Callable[[float], None] | None = None)`.
- In Pi-driven sessions (`turnos_pi_ativos`) only `PiSpeechTurns` holds audio; bot passes `ativo=not turnos_pi_ativos` and `widen_preroll=lambda s: setattr(llm, "_user_audio_preroll_secs", s)`.

**Behaviour:** while `ready()` has never been true, `PiSpeechTurns` keeps input audio (use `retencao.RetencaoDeAudio`) and only records the Pi's signals (a start after a pending stop cancels the stop). A watcher (50 ms steps, `ready_timeout_s`) then releases, under one lock, in this order: start frame (if a start was received), held frames (counted in `_bytes_na_janela`), stop (if pending, through `_emitir` so the 0.2 s rule holds). With no start received: first `widen_preroll(max(1.5, held_seconds))`, then push the held frames. The drop of the pre-roll to `after_s` happens when the first stop frame is actually emitted (move it from `stopped()` to `_trocar`). Without a `preroll` tuple (whisper-only) the first emitted stop restores 1.5 s if it had been widened.

- [ ] **Step 1: Write failing tests** (class `HeldAudioInTurnTest`, inside the `IN_CONTAINER` guard; reuse `ligar`). Add a `FakeLLM` with `ready`, `preroll_secs=1.5`, `window: bytearray`, rolling `preroll`, fed with the processor's output exactly as Pipecat does (`_send_user_audio`: dropped if not ready; appended to `window` while speaking, else to the pre-roll truncated to `preroll_secs`; start sets speaking and moves the pre-roll into `window`; stop clears speaking and the pre-roll). 100 frames of 20 ms (640 bytes each, 2 s), distinct byte value per frame.
  - `test_start_before_ready_sends_all_held_audio_inside_the_window`: started, 100 frames, ready → `window == b"".join(frames)`; the start frame comes out before any audio.
  - `test_start_and_stop_before_ready`: same plus `stopped()` before ready → `window` equals all 2 s; the last output frame is `UserStoppedSpeakingFrame`; `preroll_secs == 0.5` only afterwards.
  - `test_start_after_ready_recovers_held_audio`: ready with no start, then `started()` → `window` holds all 2 s.
  - `test_never_ready_releases_after_timeout` (`ready_timeout_s=0.1`): all 100 frames come out, no task left pending.
  - `test_second_turn_after_ready_behaves_as_today`: start/stop after release emit immediately.
  - `test_held_turn_goes_through_the_voice_gate`: chain `PiSpeechTurns -> vg.PortaoDeVoz -> FakeLLM` (the gate's push feeds the fake), with the accepting fake scorer already used in `test_voice_gate.py`; start and stop both before ready → all 2 s reach `window`, once, in order.
- [ ] **Step 2:** `bash scripts/test-all.sh` → the "voice gateway" step FAILS on the new tests.
- [ ] **Step 3:** Implement as above; update `bot.py` wiring.
- [ ] **Step 4:** `bash scripts/test-all.sh` → `ALL GREEN`; existing `test_whisper_mode` and `test_retencao` still pass.
- [ ] **Step 5:** Commit `fix(voice): keep audio said before the model is ready inside the first turn`.

---

### Task 2: A late, much louder claim takes over

**Files:**
- Modify: `voice_gateway/arbitration.py`, `voice_gateway/bot.py` (`ARBITRO` ~138; session setup; `on_client_connected` ~1873; pipeline), `voice_gateway/satelite_modo.py`
- Create: `voice_gateway/takeover.py`, `voice_gateway/test_takeover.py`
- Modify: `satellite/program/conexao.py` (`MOTIVOS_ENCERRAR`), `maestro.py` (`encerrar` ~793), `friday_satelite.py` (`_claim_de`, `_disputar_e_agir`, `ler`/loop, `_valor_palavra`)
- Test: `voice_gateway/test_arbitration.py`, `satellite/program/test_maestro.py`, `test_conexao.py`, `test_arbitragem.py`

**Interfaces:**
- `arbitration.TAKEOVER_DB = 6.0`; `Arbiter(..., on_takeover: Callable[[str, str | None], None] | None = None)` called as `(loser_sid, loser_claim_id)`.
- Late verdict on takeover: `{"verdict": "go", "reason": "takeover", "round_id": str, "late_ms": int}`.
- `takeover.Superseded(max_items=64)`: `mark(claim_id)`, `register(claim_id, callback)` (callback runs at once if already marked), `unregister(claim_id)`.
- `satelite_modo.MSG_ENCERRAR_TAKEOVER = {"evento": "encerrar", "motivo": "takeover"}`.
- Claim field `lag_ms: int` (optional, log only), copied into the candidate and `late_claim` records.

**Takeover rule:** only in the late branch, only if `claim` is not `busy`, the round was not already taken, and `_adjusted(new) - _adjusted(winner) >= TAKEOVER_DB`. Then the claimant joins `last.candidates`, becomes `last.winner`, the round is marked taken, and a record `{"event": "takeover", "round_id", "sid", "loser", "delay_ms", "gap_db"}` is emitted. Otherwise `lost` as today.

**Gateway session:** a session whose offer has `claim_id` registers it. When marked, the session is *superseded*:
- a processor placed **immediately before `llm`, after `PortaoDeVoz`**, drops all input audio and speech start/stop frames. Not at the transport: audio already held by `PiSpeechTurns` (Task 1) or `SeguraAudioAteGemini` must be stopped too;
- every voice tool handler and the MCP client return a not-run result;
- her audio and text are dropped before `transport.output()`; an `InterruptionWorkerFrame` is queued;
- `MSG_ENCERRAR_TAKEOVER` is sent (if the client is not connected yet, send it in `on_client_connected` and skip `LLMRunFrame` and the opening message). The gateway never refuses or drops the connection.

A tool that already ran is left alone; log `takeover [session]: tool already ran`. Unregister in the `finally`.

**Satellite:** `"takeover"` joins `MOTIVOS_ENCERRAR`; in `maestro` `encerrar`, right after the `PARADA` check: `if valor == "takeover": return self._fechar(agora, "takeover", som=None)`. In `_disputar_e_agir`, add `veredito.get("late_ms", 0) / 1000` to `_espera_disputa_s` (grows the pre-recording). `lag_ms`: `ler()` also returns `time.monotonic()` of the capture, carried with `conversa` through `LeitorFila` (check `leitor_fila.py` treats it as opaque), and `_valor_palavra` adds `lag_ms`; `_claim_de` copies it when it is an int.

- [ ] **Step 1: Failing tests, arbiter** (style of `test_late_claim_lost`; `A` wins at `-40`):
  - `test_late_claim_much_louder_takes_over`: B late at `-34` → `("go", "takeover")`, `late_ms >= 0`, `on_takeover` got `("A", "a1")`.
  - `test_late_claim_under_margin_still_loses`: B at `-34.5` → `("lost", "late")`, no callback.
  - `test_only_one_takeover_per_round`: B takes over, B sends again → callback count 1, and the second verdict is `go` in a **new** round (the existing same-sid rule), with a different `round_id`.
  - `test_busy_late_claim_never_takes_over`; `test_record_only_never_takes_over`.
  - `test_takeover_after_same_activation_window_is_a_new_round`.
- [ ] **Step 2: Failing tests, `takeover.py`:** mark-then-register runs the callback once; register-then-mark runs once; unregister stops it; the 65th mark evicts the oldest.
- [ ] **Step 3: Failing tests, satellite:** `traduzir_rtvi` gives `("encerrar", "takeover")`; maestro in an open conversation, with someone speaking, closes with no `("som", ...)` action and `como_fechou == "takeover"`; `_claim_de` keeps `lag_ms`.
- [ ] **Step 3b: Failing test, superseded session** (container, in `test_takeover.py` under the same `find_spec("pipecat")` guard as `test_whisper_mode.py`): chain `PiSpeechTurns -> the new processor -> FakeLLM`, hold 2 s with a start, mark superseded **before** ready, then make it ready → the fake model received 0 bytes and no start frame.
- [ ] **Step 4:** Run them, see them fail.
- [ ] **Step 5:** Implement.
- [ ] **Step 6:** Local tests pass; `bash scripts/test-all.sh` → `ALL GREEN`.
- [ ] **Step 7:** Commit `feat: a late, much louder satellite takes over the conversation`.

---

### Task 3: The voice knows when the conversation started

**Files:** Modify `voice_gateway/satelite_modo.py`, `voice_gateway/bot.py` (`_brain_function` ~180, `system_instruction` ~1333), `voice_gateway/test_lembrete_data.py`; test `voice_gateway/test_satelite_modo.py`.

**Interfaces:** `satelite_modo.fato_data_hora(agora: datetime) -> str` (aware datetime, converted to `America/Sao_Paulo`).

- [ ] **Step 1: Failing test:** `fato_data_hora(datetime(2026, 12, 8, 11, 19, tzinfo=timezone.utc)) == "Esta conversa começou em terça-feira, 8 de dezembro de 2026, às 08:19, no horário de Brasília."` and a case at `2026-12-09T01:00Z` that says `8 de dezembro` and `22:00`. Weekday and month names from a table in the module (the image has no pt_BR locale).
- [ ] **Step 2:** Update `test_lembrete_data.py`: the `pedido` description no longer contains `não sabe a data de hoje`, still contains `amanhã` and now `nas palavras`. Leave the AGENTS.md assertions untouched: the fact and its test change together in Task 8 Step 2.
- [ ] **Step 3:** Implement; the sentence is appended to `system_instruction` for every session. New `pedido` ending, with the file's owner-name variable: `O cérebro resolve as datas: datas e horas chegam a ele nas palavras do <DONO> ("amanhã", "sexta às 9").`
- [ ] **Step 4:** `grep -rn "não sabe a data\|sem data de hoje\|não sabe que dia" voice_gateway brain` → no model-facing text left.
- [ ] **Step 5:** Local tests pass.
- [ ] **Step 6:** Commit `feat(voice): tell the model when the conversation started`.

---

### Task 4: Taught routines

**Files:** Modify `voice_gateway/voice_skills.py`, `voice_gateway/bot.py` (`RUN_SKILL_FUNCTION` ~444, `run_skill` ~1575, `volume_do_satelite` ~1654, observers); test `voice_gateway/test_voice_skills.py`, `test_voice_skills_wiring.py`.

**Interfaces:**
- `CATALOG_MAX = 2500`, `ORIGINAL_MAX = 300`, `DETAIL_MAX = 6000`, `VOLUME_TOOL = "volume_do_satelite"`.
- `run_plan(skill, mcp_names, volume: dict | None = None, volume_already_set: bool = False, can_set_volume: bool = True) -> list[dict]`, each `{"tool", "args", "run": bool, "when": "now" | "after_reply" | "skip"}`; `volume` is `{"numero": n}` or `{"percentual": p}`.
- `run_results(planned, outcomes, name="", description="") -> {"skill", "description", "steps"}`; statuses `ok`, `failed`, `not_run`, `skipped`, `scheduled`.
- `class DeferredVolume` (pure): `add(args: dict)`, `voice_started()`, `voice_stopped() -> list[dict]`, `reply_complete() -> list[dict]`, `clear()`. A list of pending args is returned, once, only when after `add` she started speaking, the model marked the reply complete, and her voice is stopped (in either order of the last two).
- `run_skill` tool properties, same meaning as the volume tool's: `volume_numero` (integer, `"Volume pedido pela pessoa para esta execução, na escala de 1 a 10; ausente quando ela não pediu."`) and `volume_percentual` (integer, `"O mesmo, de 0 a 100."`). The two scales are not proportional (`posicao_de_percentual` in the satellite): never convert one into the other.

**Rules:** catalog line gains `; pedido de quem ensinou, ao ensinar: "<original_request, cut at 300>"` when non-empty. Volume steps with no later non-volume step are `after_reply`, unless the routine has only volume steps (`now`). With a `volume` argument: every routine volume step is `skip` and one `now` volume step with that dict is put first. With `volume_already_set` and no `volume`: every volume step `skip`. `volume_already_set` is set when the person's `volume_do_satelite` call **starts** (calls can run in parallel), and that call also `clear()`s the deferred volume. `can_set_volume=False` (not a satellite session): volume steps `run=False`. The gateway runs volume steps with `sm.args_volume` + `comandar_pi(... acao="volume")`; deferred ones go to `DeferredVolume`: an observer (pattern of `RegistroObserver`) calls `voice_started`/`voice_stopped` on the bot speaking frames, and `reply_complete` is called where `resposta_completa` is sent (`speech_cut.turn_complete`, ~`bot.py:1386`). A long reply with pauses must not fire it early. Detail for `skipped`: `o volume foi pedido nesta conversa; o da habilidade não se aplica desta vez`; for `scheduled`: `é aplicado quando a fala desta resposta terminar`. Details longer than 6000 end with ` [texto cortado]`. `DESC_RUN_SKILL` last sentence: `Passos de ferramentas da própria voz voltam como não executados, menos os de volume.`

- [ ] **Step 1: Failing tests:** catalog contains the quoted request and cuts at 300; three skills with 200-char requests do not trigger the cut flag; a routine `[volume 70, mcp, mcp, volume 60]` plans `now, now, now, after_reply`; only-volume routine → `now`; override `{"numero": 3}` → `[{"numero": 3} now, skip, now, now, skip]`; `volume_already_set` → both skip; `can_set_volume=False` → not run; `run_results` carries description, a 4000-char detail is whole, a 7000-char one ends with the cut note; `DeferredVolume`: nothing before `voice_started`; a stop without `reply_complete` returns `[]` (a pause); complete then stop returns the args once, as does stop then complete; `clear()` empties it; a session that ends before the reply raises nothing. Update the existing test that expects the 300 cut (~line 265).
- [ ] **Step 2:** Run, see fail. **Step 3:** Implement. **Step 4:** Local tests pass; `bash scripts/test-all.sh`.
- [ ] **Step 5:** Commit `fix(voice): taught routines show their phrase, run volume steps and keep the whole result`.

---

### Task 5: Turns without speech are logged

**Files:** Modify `voice_gateway/registro_conversas.py`, `voice_gateway/bot.py` (`speech_started` handler ~1848; session `finally`); test `voice_gateway/test_registro_conversas.py`.

**Root cause (08/12 08:49, `voz-20261208-084932`):** two tools ran, she said nothing, so no `BotStoppedSpeakingFrame` ever closed the turn; the next two segments were dropped by the voice gate (their own lines) and the session ended with the turn still pending.

**Interfaces:**
- `Turnos.fechar(agora: float) -> dict | None`: the pending line at session end (tools or user text or her text), else None.
- `Turnos.nova_fala(agora: float) -> dict | None`: called on each Pi `speech_started`; closes the pending turn only if it has tools and no text from her.
`ela_parou` is unchanged.

- [ ] **Step 1: Failing tests:** after only `ferramenta("x", "{}", "1")`: `nova_fala(10.0)` returns a line with that tool and empty `response`, and a second call returns None; `fechar` returns it when `nova_fala` never ran. With only user text, `nova_fala` returns None (same request continuing). With a tool and her text, `nova_fala` returns None. `fechar` after `ela_parou` returns None; a session with nothing returns None.
- [ ] **Step 2:** Run, see fail. **Step 3:** Implement; `bot.py` sends each returned line to `GRAVADOR`.
- [ ] **Step 4:** Tests pass. **Step 5:** Commit `fix(voice): log turns where she only acts`.

---

### Task 6: Agenda events carry their state (house package, outside the repo)

**Files:** Modify `/config/packages/friday_calendar.yaml`; test `/config/tools/friday_calendar/test_calendar_package.py`. Controller only (not a repo subagent). Back up first: `cp friday_calendar.yaml friday_calendar.yaml.bak.20261208`.

- [ ] **Step 1: Failing test** `test_result_marks_state`: timed events in 2020 and 2099 → `finished`, `upcoming`; one from 2020 to 2099 → `ongoing`; all-day `2020-01-01`/`2020-01-02` → `finished`; all-day today/tomorrow → `ongoing` (end date is exclusive).
- [ ] **Step 2:** `cd /config/tools/friday_calendar && python3 -m unittest -q` → FAIL.
- [ ] **Step 3:** Add `'state'` to each event in the `result` template; add to the script description: `state diz se o evento já terminou (finished), está acontecendo (ongoing) ou ainda vem (upcoming), no momento da leitura.`
- [ ] **Step 4:** Tests pass; `script.reload`; one real call, print only the count per state.

---

### Task 7: Quiet room — gain for the end-of-speech detector, whisper only in silence

**Files:** Create `satellite/program/room_floor.py`, `test_room_floor.py`. Modify `configuracao.py` (~line 32 and ~94), `friday_satelite.py` (capture loop ~1750–2110, `conectar` ~620). Wherever the program files are listed for install or OTA (`grep -rn "whisper\.py" satellite ota scripts`), add `room_floor.py` beside it. Test `test_room_floor.py`, `test_configuracao.py`.

**Interfaces:**
- `RoomFloor(window=375, minimum=100)`: `feed(pcm: bytes)` (80 ms S16LE chunk; all-zero chunks ignored), `floor_dbfs() -> float | None` (20th percentile; None under `minimum`).
- `is_quiet(floor: float | None, threshold: float | None) -> bool` (**True if threshold is None**, which turns the whisper rule off; otherwise False if floor is None).
- `amplify(pcm: bytes, gain_db: float) -> bytes` (int16, clipped).
- `room_floor.py` is **standard library only** (`array`, `math`): the satellite suite runs on HAOS without numpy, and a skipped test would pass silently.
- Config: `"quiet_floor_dbfs": -50.0` (`(int, float, None)`, -90..-20), `"quiet_gain_db": 12.0` (`(int, float)`, 0..24; 0 = no gain).

**Behaviour:** the capture thread feeds `RoomFloor` where it appends to `self.recentes`. Whisper: where `dp.limiar_sussurro` is reassigned every frame (~line 1834), it is the config's `whisper_min_ratio_db` if `is_quiet(...)`, else None. `razao_ep` is still computed and logged when whisper is off for noise (its condition must test the config value, not `dp.limiar_sussurro`). When a wake is emitted, the thread stores `self._floor_at_wake` (a plain float or None). In `conectar`, for a conversation opened by a wake word with Pi turns, gain applies when `_floor_at_wake` is not None, `quiet_floor_dbfs` is not None and the floor is below it; set `self._turn_gain_db` (else None) and print `{"quiet_room": {"floor_dbfs": .., "gain_db": ..}}`; clear it in `desconectar`/`cancelar_conversa`. The end-of-speech path uses a **second** `VAD()` instance, reset each time a gain starts: `prob_fala = voz if gain is None else float(vad_end.predict(np.frombuffer(amplify(pcm, gain), dtype=np.int16), frame_size=640))`. The wake word, its voice check, clips, ambient recording and sent audio are untouched. Log `{"turn_s": <seconds>}` at each `fala_parou` and `floor_dbfs` on the activation/whisper log line.

- [ ] **Step 1: Failing tests:** 99 chunks → None; 100 chunks of constant amplitude 100 → `-50.3` (±0.5); the window drops chunks older than 375; zero chunks ignored; `is_quiet(-55, -50)` True, `is_quiet(-48, -50)` False, `is_quiet(None, -50)` False, `is_quiet(-20, None)` True; `amplify(array("h", [1000, 30000]).tobytes(), 12)` → samples `[3981, 32767]`; config accepts `null` for `quiet_floor_dbfs` and rejects 0.
- [ ] **Step 2:** Run, see fail. **Step 3:** Implement.
- [ ] **Step 4:** `cd satellite/program && python3 -m unittest -q` → OK; `bash scripts/test-all.sh`.
- [ ] **Step 5:** Commit `feat(satellite): gain the end-of-speech detector in a quiet room and take whispers only there`.

---

### Task 9 (added during execution, before Task 8): A request that ends while the satellite is still connecting reaches the model, as on the MK1 (owner approved 08/12)

**Files:** Modify `satellite/program/maestro.py` (`conectou`, and `_abrir` if state is needed); Test `satellite/program/test_maestro.py`.

**Problem:** in Pi-driven (two-beam) conversations `conectou` sends `speech_started` only if someone is speaking right then. A short request said in one breath with the wake word ("Friday, que horas são?") that ends before the connection opens sends nothing: the gateway holds the audio and it reaches the model only if somebody speaks again. The satellite without Pi-driven turns sends all of that audio to the model, which decides; that is the reference behaviour (owner's choice).

**Rules:**
- At the connection of a conversation opened by the wake word, with `pi_turns`: someone still speaking -> `speech_started` (as today). Otherwise -> `speech_started` then `speech_stopped` (the order the whisper branch uses). The wake word itself is speech: a lone "Friday" goes to the model too. NO time threshold and no attempt to guess whether there was a request.
- `speech_stopped` only after the speech has actually ended (the speech detector's own end, 0.8 s of silence): do not mark an end while it is still speaking.
- Response/close deadlines stay what they are today; do not add or remove timeouts.
- Unchanged: whisper conversations, conversations without `pi_turns`, button openings, conversations she opens (delivery, timer, presentation). A later `conectou` of the same conversation (if the code can receive one) must not replay the signals. Nothing carries over from a previous conversation.
- A muted/closed mic or a spoken notice (`_recado`) must not produce the signals.
- If `speech_started` can already have been sent by another path before `conectou`, no duplicate.

**Failing tests first:** request ends before `conectou` -> [started, stopped]; lone wake word ended before `conectou` -> [started, stopped]; segment ended before the conversation was opened (claim delay) -> [started, stopped]; still speaking -> [started] only, and the later `fala_parou` sends the stop; no `pi_turns` -> unchanged; button opening -> unchanged; second conversation -> nothing carried over.

**Verify:** `cd satellite/program && python3 -m unittest -q test_maestro` and the whole satellite folder; `python3 scripts/public_surface.py` OK. Also add to design §1 (docs/superpowers/specs/2026-12-08-v0415-morning-fixes-design.md) a short rule describing this, with the MK1 as reference.
**Commit:** `fix(satellite): deliver a request that ended while the conversation was still connecting`

---

### Task 8: Release preparation (controller)

- [ ] **Step 1:** Finish the draft `docs/release-notes/v0.4.15.md` with the `writing-friday-release-notes` skill (the manifest is already at `0.4.15`), keeping `Behaviour changes` and `House side` true to what merged. Read the memory note `pitfall_ota_server_older.md` and make sure the release does not stall OTA. Commit.
- [ ] **Step 2 (ask the owner first):** in the brain workspace `AGENTS.md`, change only the clause of "Dates in reminder requests" that says the voice does not know today's date, to say it passes dates on in the owner's own words. Then `bash scripts/test-all.sh` → `ALL GREEN`.
- [ ] **Step 3:** Final review of the whole branch (`opus`), fix findings.
- [ ] **Step 4 (owner's OK):** push, PR ready for review, merge, tag, alpha. Live checks from the spec, plus on the Pi: no capture drops during a conversation with gain.
- [ ] **Step 5:** Delete `/srv/nobackup/replay-20261208` on the VM.
