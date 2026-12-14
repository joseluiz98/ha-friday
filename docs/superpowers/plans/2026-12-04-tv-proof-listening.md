# TV-proof listening (XVF3800) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **Models (owner rule):** implementers `model: haiku`, per-task reviewers `model: sonnet`, final whole-branch review `model: opus`. Always pass `model` explicitly.

**Goal:** On XVF satellites the wake word also listens on a learned fixed "listening" beam, and the voice gateway holds every Pi-driven turn until a CAM++ voice check accepts it, trims the TV tail, and drops TV-only follow-ups. Owner notices go out for every invisible state change.

**Architecture:**
- **Pi.**
  - A worker process runs the wake-word inference on channel 0, which holds a fixed beam at θL while idle. Its per-frame scores are fused (max per word) into the program's existing single wake decider, so every rule stays identical for every word.
  - θL is learned from `free_deg` at real wakes.
- **VM.**
  - A gate processor sits between `PiSpeechTurns` and the Gemini LLM. It withholds the activity start and the audio until a verdict from the server agent's CAM++ route.
- **Notices.**
  - Both agents keep a persisted outbox, replayed to Home Assistant on connect.
  - The integration fires a `friday_notice` bus event, and a house package sends the push.

**Tech Stack:**
- Python 3 (satellite program, stdlib + numpy + openwakeword).
- multiprocessing (spawn).
- aiohttp agents.
- Pipecat voice gateway.
- sherpa-onnx CAM++ on the VM.
- HA custom integration.

**Spec:** `docs/superpowers/specs/2026-12-04-tv-proof-listening-design.md` (approved 04/12). Evidence lives in `/config/docs/research/research_notes/2026-11-29-anchor-gate/RESULTS.md`.

## Spec corrections found while planning (recorded rulings)

| # | Spec said | Found | Ruling |
|---|---|---|---|
| R1 | Calibration reads the last 60 s of ambient audio already on the VM | Recordings sync once a day (`friday-sync-recordings.timer` `03:30`). Ambient audio is channel 1, but the gate scores channel 0. | The Pi records 60 s of **channel 0** on the button. The satellite agent uploads it to a server-agent route with the OTA bearer, as `/v1/training/negatives` does. Scoring stays on the VM. |
| R2 | "When the beams are released (`soltar`) the idle routing is restored" | `soltar` also runs at `resposta_acabou`, mid-conversation | Mid-conversation release keeps today's routing (`8 0`, fixed beams off). Idle routing is applied only at `parada`, at `apply_startup`, and at the end of `aprender_tv`. The second detector resumes only at `parada`. |
| R3 | `fetch_model.sh` "checks that md5" | The script verifies sha256 | Pin sha256 `53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b`, 28 281 165 bytes, URL `https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` (only asset of that size). Threshold 0.47 confirmed (`MK2\|L3.0\|auto_batch\|tvoff` thr_dev). |
| R4 | Enrollment "already reads" the voice-learning recordings | The MK2 had only copies adopted from the Jabra (`vozes/<person>/jabra-speak-410/`, gathered per microphone by `voices.py`); the satellite's own approved session lives at `vozes/<person>/atual/`. The enroll walked everything (`reprovado`, `historico`, adopted copies). | Enroll only `<person>/atual/*.wav` (the satellite's own session, so its own microphone); never `<mic>/` subfolders (copies from other satellites), `reprovado`, `novo_*`, `_*`. The owner redid voice learning on the MK2 on 04/12 at 16:36 (Task 0). |
| R5 | "Separate worker runs the full wake-word stack … two detections within 1.5 s are one event" | The wake decision is ~250 inline lines in `captura()` | One decider fed by both beams: per frame, `score[w] = max(auto[w], listen[w])` and `voz = max(vad_auto, vad_listen)`. The worker does only inference (same `palavra_modelo.criar` stack, verifiers included). Same thresholds, patience, voice gate, shadow, near-wake and music rules for every word by construction; one episode = one event. |
| R6 | Second-beam clip "next to the existing one" | Harvest and recordings routes glob the top folder `ativacoes/` by name pattern | The other beam's clip goes to `ativacoes/outro_feixe/<same name>.wav`. |
| R7 | Trim: "drops audio until the next `speech_started`" | The Live preroll is fed by the audio between turns | After a trim or a drop, audio is swallowed until the Pi's `speech_stopped` for that turn. From then on it passes through as today (keeps the preroll fresh). |
| R8 | Fail-open notice "since when" | When the server agent itself is down it cannot send the notice | The gateway reports fail-open start/end to the server agent's loopback route `/v1/speaker_gate/fail_open`. If the agent is unreachable, the report is kept and sent on the next contact; HA already shows the server agent offline. |

**Owner decision (04/12):**
- The satellite drives the turns in every wake conversation on the XVF, also when the beam lock fails. Since 28/11, 26 of 190 MK2 wake conversations fell to `v046 lock_failed` and so had no gate.
- Condition: it must not make the validation harder. Every conversation and turn record carries the mode it ran in (`pi` locked vs `pi_unlocked`), and a hidden setting turns it back off without a release (Task 13b).

## Global Constraints

- Never merge, tag or publish without the owner's OK. Git, PRs and release notes in English; PR opened **ready** (`feedback_pr_draft_ou_ready`); branch `feat/tv-proof-listening` rebased on fresh `origin/master` before the PR.
- Every wake-word rule applies identically to every wake word (Friday, Sexta-feira, extras). No word-specific branch anywhere.
- No new work on the capture/reader thread (`leitor_fila` `ler`/`ao_ler`): the consumer loop only enqueues channel 0 frames.
- MK1 (Jabra) behaviour must not change. Everything in Part 1 runs only when `self.placa == "xvf3800"`.
- No HA dependency: nothing on the Pi, the gateway or the server agent reads HA state. HA only receives notices.
- Fail open: any gate failure (agent unreachable, no model, no profile, score later than 1.0 s) forwards the turn as today.
- Pi jobs never run in parallel with heavy jobs. No paid-model trials.
- Fixed values:
  - window 3.0 s, hop 1.5 s;
  - initial threshold 0.47 (per satellite);
  - online refinement only for windows ≥ threshold + 0.05;
  - short follow-up < 1.5 s → forwarded;
  - trim after 3.0 s with no accepted window;
  - overload guard: `captura_taxa` < 0.98 or worker backlog > 1.0 s, retry after 600 s;
  - θL needs ≥ 10 samples in 7 days, 10° bins;
  - θL "moved" notice above 20°;
  - notices at most 1 per type per hour, outbox kept 7 days;
  - calibration: 60 s, ≥ 20 speech windows, 5% of TV windows pass.
- Notices go to the owner only (`notify.mobile_app_iphone_de_<person>`), in plain Portuguese, with no quiet hours.
- Pi logging is per event and per hour only (Part 5). Never per 80 ms frame or per DoA poll.
- Satellite test suite: `cd satellite/program && python3 -m unittest -q`. Agents, integration and tools: `bash scripts/test.sh <pytest args>` (VM, python:3.14). Gateway: the "voice gateway" step of `scripts/test-all.sh`. Full: `bash scripts/test-all.sh` → `ALL GREEN`.
- Never print secrets (`sh /share/friday/sat_info.sh` for satellite info). MK2 = `<mk2-sat-id>` at `<mk2-ip>`.

## Review Focus

1. **Gemini session killed by a start with no audio (1007).** An accepted turn must send start → held audio → live audio. A dropped turn sends neither start nor stop. Pinned in Task 7 (`test_dropped_turn_emits_no_activity_frames`, `test_accept_orders_start_then_held_audio`).
2. **A follow-up that starts with TV and then the caller speaks.** It must be forwarded from the first accepted window (minus 0.5 s), not dropped. Pinned in Task 6 (`test_followup_late_accept_forwards_from_window`).
3. **Worker lag or death.** The main loop must never block on the worker. A dead or lagging worker means channel 1 alone, exactly today's behaviour. Pinned in Task 12 (`test_fusion_without_listen_result_is_auto_only`, `test_dead_worker_trips_guard`).
4. **Notices while HA is down or flapping.** They are kept, merged per type and hour, sent on reconnect, and dropped after 7 days. Pinned in Task 4 (`test_replay_after_reconnect`, `test_older_than_7_days_dropped`).
5. **Conversation release mid-dialogue.** It must not move channel 0 to θL or resume the worker (R2). Pinned in Task 10 (`test_mid_conversation_release_keeps_conference_routing`).

---

## Phase A: blocking checks

### Task 0 (owner, no code): voice learning on the MK2

- [x] **Step 1:** the owner ran voice learning on the MK2 on 04/12 at 16:36 (`<person>`, Friday + Sexta-feira, 23 files in `novo_20261204_163607`); the verifier training was still running at 16:45. a second resident does hers when she can; until then her follow-ups are dropped (D3, builder-check 8).
- [ ] **Step 2:** When the training has ended (`pgrep -af treino_verificador` empty), confirm the approval on the Pi: `ls ~/vozes/<person>/atual/` lists the new session's wavs, and `journalctl -u friday-satelite --since 16:30 -o cat | grep -i aprendizagem` shows the result. A refusal goes back to the owner. Then copy to the VM without waiting for 03:30: `ssh jose@<mk2-ip> 'sudo systemctl start friday-sync-recordings.service'`, and `ssh friday@<vm-ip> 'sudo ls /srv/wakeword-data/incoming/<mk2-sat-id>/vozes/<person>/atual'`.
- [ ] **Step 3:** Ledger line: who enrolled. The old `jose/` folder holds only adopted Jabra copies and a `reprovado/`, with no `atual/`, so R4 enrolls nobody from it.

### Task 1: bench check: does turning the fixed beams on change channel 1?

The 04/12 test (15:01–15:05) already measured what the fixed beam gains: about +5 dB voice over background, and the level drops about 11 dB. In that test, though, the fixed beam *replaced* the auto-select on channel 1 (`OP_R 7 0`).

The routing here keeps channel 1 on auto-select (`7 3`) **while** the fixed beams are on and feed channel 0. That combination was never recorded. If the board's auto-select output is the same with the fixed beams on, the wake scores on channel 1 are the same by construction. So the check needs only the TV talking, with no calls from the owner.

**Default gain:** `listen_gain_db = 11.0`, from the 04/12 levels. It is refined from the alpha's per-beam peaks (Part 5), never per word.

**Files:**
- Create: `tools/satellite_measurements/listen_beam_bench.py` (runs on the Pi with the program stopped)
- Create: `tools/satellite_measurements/LISTEN_BEAM_BENCH.md` (short protocol)
- Test: `tests/tools/test_listen_beam_bench.py`

**Interfaces:**
- Produces:
  - `estados(theta_deg) -> (dict, dict)`: A = `AEC_FIXEDBEAMSONOFF 0`, `OP_R 7 3`, `OP_L 8 0`; B = azimuth `[θ, θ]`, fixed beams on, `OP_R 7 3`, `OP_L 6 0`. Each has `{"nome", "escritas": [(registrador, valores)]}`.
  - `comparar(a: dict, b: dict) -> {"canal1_igual": bool, "motivo": str}`. Each input is the per-state summary: `{"rms_db_p20", "rms_db_p50", "rms_db_p80", "az_selecionado_hist": [12 ints]}`.
  - Pass when every channel-1 RMS percentile differs by ≤ 1.0 dB and the selected-azimuth sector histograms overlap ≥ 80% (sum of the minimums over the sum of A).

- [ ] **Step 1: Write the failing tests**

```python
def test_states_cover_both_routings():
    a, b = estados(178.0)
    assert ("AEC_FIXEDBEAMSONOFF", [0]) in a["escritas"] and ("AUDIO_MGR_OP_R", [7, 3]) in a["escritas"]
    assert ("AEC_FIXEDBEAMSONOFF", [1]) in b["escritas"] and ("AUDIO_MGR_OP_L", [6, 0]) in b["escritas"]
    assert ("AUDIO_MGR_OP_R", [7, 3]) in b["escritas"]          # channel 1 stays auto-select

def test_same_channel1_passes():
    a = {"rms_db_p20": -40, "rms_db_p50": -33, "rms_db_p80": -28, "az_selecionado_hist": [0]*3 + [50] + [0]*8}
    assert comparar(a, dict(a, rms_db_p50=-33.6))["canal1_igual"] is True

def test_level_drop_fails():
    a = {"rms_db_p20": -40, "rms_db_p50": -33, "rms_db_p80": -28, "az_selecionado_hist": [0]*3 + [50] + [0]*8}
    assert comparar(a, dict(a, rms_db_p50=-36.0))["canal1_igual"] is False

def test_selection_moved_fails():
    a = {"rms_db_p20": -40, "rms_db_p50": -33, "rms_db_p80": -28, "az_selecionado_hist": [0]*3 + [50] + [0]*8}
    assert comparar(a, dict(a, az_selecionado_hist=[0]*6 + [50] + [0]*5))["canal1_igual"] is False
```

- [ ] **Step 2:** Run `bash scripts/test.sh tests/tools/test_listen_beam_bench.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `listen_beam_bench.py --theta 178 --ciclos 6 --segundos 30 --saida DIR`.
  - It alternates A and B (6 × 30 s each, so the TV's content averages out) through `xvf_link.XvfLink`.
  - For each block it records `arecord -D xvf_dois -f S16_LE -r 16000 -c 2` and polls `AUDIO_MGR_SELECTED_AZIMUTHS` at 4 Hz.
  - It writes the summaries and `comparar()` to `DIR/resultado.json`.
  - It **always** ends on today's routing (in a `finally`).
- [ ] **Step 4:** Run the tests again. Expected: PASS.
- [ ] **Step 5: Write the protocol in `LISTEN_BEAM_BENCH.md`.**
  - TV talking at volume 25–30, nobody speaking, about 6 minutes.
  - `sudo systemctl stop friday-satelite` before and `start` after.
  - Never while another job runs on the Pi (the verifier training included).
- [ ] **Step 6: Commit.** `git add tools/satellite_measurements/listen_beam_bench.py tools/satellite_measurements/LISTEN_BEAM_BENCH.md tests/tools/test_listen_beam_bench.py && git commit -m "tools: listen-beam bench check of channel 1"`
- [ ] **Step 7: Run it.** Claude runs it while the TV is on; the owner only confirms the TV is on and nobody needs the satellite for 6 min.
  - If `canal1_igual`: ledger ruling, and Part 1 goes on.
  - If not: **stop Part 1** and report to the owner (builder-check 3). Tasks 2–9 and 13–16 still proceed. A fallback source and the `routing_fallback` notice are built only if he picks one.

### Task 2: CAM++ model and the server agent's gate backend

**Files:**
- Modify: `tools/speaker_gate/fetch_model.sh`
- Modify: `agents/server/friday_server_agent/speaker_gate.py`
- Test: `tests/agents/test_speaker_gate.py`

**Interfaces:**
- Produces:
  - `MODEL` = `<BASE>/campplus_16k.onnx`; `WIN_S = 3.0`; `HOP_S = 1.5`; `MAX_S = 3.0`; `DEFAULT_THRESHOLD = 0.47`.
  - `SpeakerGate.enroll(sat_id, voices_root) -> dict[str, int]`: windows per person. It reads only `<root>/<sat>/vozes/<person>/atual/*.wav` (never `<mic>/`, `reprovado`, `novo_*`), skips folders starting with `_`, deletes profiles of people no longer present, and writes `<ENROLL_DIR>/<sat>/<person>.json` = `{"dim", "vector", "online": {"mean": null, "n": 0}, "source_mtime"}`.
  - `SpeakerGate.score(sat_id, pcm16) -> {"available", "scores", "best", "score", "threshold"}`. The profile vector = `norm(enroll + online_mean)` when `online.n ≥ 1`, else enroll.
  - `SpeakerGate.refine(sat_id, person, pcm16) -> bool`. It updates the running mean (n capped at 200, then exponential with α = 1/200) only when the window scores ≥ threshold + 0.05 against that person.
  - `SpeakerGate.threshold(sat_id) -> float`, from `<BASE>/thresholds/<sat>.json` `{"threshold", "calibrated_at", "windows"}`, else 0.47.
  - Routes (loopback only): `POST /v1/speaker_gate/score` (unchanged body, adds `threshold`) and `POST /v1/speaker_gate/refine` `{sat_id, person, pcm16_b64}`.

- [ ] **Step 1: Write the failing tests** (use the existing fake-extractor pattern in `test_speaker_gate.py`; update the tests that assumed 1.5 s windows or the Jabra skip)

```python
def test_enroll_reads_only_own_atual(tmp_path, gate):
    # vozes/jose/atual/a.wav, vozes/jose/jabra-speak-410/atual/b.wav, vozes/jose/reprovado/c.wav, vozes/jose/novo_x/d.wav
    res = gate.enroll("sat-aaaaaa", str(tmp_path))
    assert res == {"jose": EXPECTED_WINDOWS_A}

def test_enroll_removes_departed_person(tmp_path, gate): ...  # resident2.json existed, folder gone → file deleted

def test_score_returns_threshold_default_047(gate): assert gate.score(SAT, PCM_3S)["threshold"] == 0.47

def test_refine_ignores_window_below_threshold_plus_005(gate): ...  # online.n stays 0
def test_refine_moves_profile_but_keeps_enroll_anchor(gate): ...    # vector unchanged, online.n == 1, score uses norm(enroll+online)
def test_score_route_rejects_more_than_3s(client): ...              # 400 "length"
```

- [ ] **Step 2:** Run `bash scripts/test.sh tests/agents/test_speaker_gate.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `fetch_model.sh`, replace the ERes2Net model with the CAM++ values from ruling R3. Keep the idempotent sha256 flow.
- [ ] **Step 4:** Run the tests again. Expected: PASS.
- [ ] **Step 5: Commit** `feat(server-agent): CAM++ speaker gate with per-person profiles, per-satellite threshold and online refinement`.

### Task 3 (blocking measurement): replay the 04/12 guided sessions with the enrolled profile

**Files** (research, outside the repo):
- Create: `/config/docs/research/research_notes/2026-11-29-anchor-gate/scripts/replay_enrolled.py`
- Run on the VM in `<vm-home>/anchor-study-20261129/`

- [ ] **Step 1: Write `replay_enrolled.py <model> <segments.json>`.**
  - It is a copy of `scripts/guided_eval_blocks2.py` with one more profile, `enrolled`: the mean of the normalised CAM++ embeddings of 3 s windows, hop 1.5 s, over `/srv/wakeword-data/incoming/<mk2-sat-id>/vozes/<person>/atual/*.wav` (Task 0).
  - It uses the same window rules, the threshold 0.47, and `GDIR` set as in the study.
  - It outputs `res_<GDIR>_enrolled_campplus.json` with `caller_rej` per block, `req_any_accepted`, and the TV acceptance.
- [ ] **Step 2:** Run it for `GDIR=guided_A3` (position E) and `GDIR=guided_BCD3m` (B–D), with `nice -n 10`.
- [ ] **Step 3: Pass rule, at 3 s, outside the door.**
  - Caller window rejection ≤ the automatic profile's: E 48%, B 0%, C 25%.
  - Requests with ≥ 1 accepted window ≥ 8 of 9 (E) and ≥ 26 of 30 (B–D).
  - Append the table to `RESULTS.md` ("Replay com o perfil da aprendizagem de voz").
- [ ] **Step 4:** **If it fails: stop and report to the owner before Task 7 ships.** Tasks 4–6 can continue. Ledger ruling with the numbers.

---

## Phase B: notices backbone and the VM gate

### Task 4: persisted notice outbox (shared agent core)

**Files:**
- Create: `agents/common/friday_agent_core/notices.py`
- Test: `tests/agents/test_notices.py`

**Interfaces:**
- Produces:
  - `KINDS`, a tuple of: `"listen_beam_learned"`, `"listen_beam_moved"`, `"listen_beam_guard"`, `"routing_fallback"`, `"profiles_changed"`, `"threshold_calibrated"`, `"calibration_refused"`, `"voice_gate_fail_open"`, `"voice_gate_switched"`.
  - `texto(kind: str, data: dict) -> str`: plain Portuguese, one sentence, no internals named (`designing-for-friday` 14: say "o satélite da sala", not "XVF"/"agente"). It uses `data["device"]` for the satellite name when present.
  - `class Outbox(path, clock=time.time, max_age_s=7*86400, min_gap_s=3600)`:
    - `add(kind, data) -> None` persists at once (atomic `os.replace`).
    - `due(now) -> list[dict]`: notices ready to send; each is `{"kind", "data", "count", "first_at", "message"}`.
    - `sent(ids) -> None` marks them sent.
  - Merge rule: within `min_gap_s` of the last sent notice of the same kind, new ones merge. `count` adds up, `data` = the latest, and `first_at` is kept.

- [ ] **Step 1: Write the failing tests**

```python
def test_first_notice_due_immediately(tmp_path): ...
def test_second_same_kind_within_hour_is_merged_and_waits(tmp_path):
    o = Outbox(p, clock=lambda: t[0]); o.add("listen_beam_guard", {"state": "off"}); o.sent([n["id"] for n in o.due(t[0])])
    t[0] += 600; o.add("listen_beam_guard", {"state": "on"}); o.add("listen_beam_guard", {"state": "off"})
    assert o.due(t[0]) == []
    t[0] += 3001; [n] = o.due(t[0]); assert n["count"] == 2 and n["data"] == {"state": "off"}
def test_survives_restart(tmp_path): ...            # new Outbox on the same path sees the pending notice
def test_replay_after_reconnect(tmp_path): ...      # nothing marked sent while disconnected → all due later
def test_older_than_7_days_dropped(tmp_path): ...
def test_texto_never_names_internals():
    for k in KINDS: assert not re.search(r"XVF|agente|servidor|modelo|feixe|θ", texto(k, SAMPLE[k]), re.I)
```

- [ ] **Step 2:** `bash scripts/test.sh tests/agents/test_notices.py -q` → FAIL.
- [ ] **Step 3:** Implement. A corrupt file is renamed `.bad` and logged once; it never raises.
- [ ] **Step 4:** Run the tests again → PASS.
- [ ] **Step 5: Commit** `feat(agent-core): persisted owner-notice outbox with hourly merge`.

### Task 5: server agent: enrollment loop, calibration, fail-open report, drift, notices

**Files:**
- Modify: `agents/server/friday_server_agent/speaker_gate.py`
- Modify: `agents/server/friday_server_agent/__main__.py` (route registration, background loop, `notice` event descriptor, outbox drain on connect)
- Modify: `agents/server/friday_server_agent/capabilities.py` (descriptor)
- Test: `tests/agents/test_speaker_gate.py`, `tests/agents/test_server_notices.py`

**Interfaces:**
- Consumes: Task 2 `SpeakerGate`; Task 4 `Outbox`, `texto`.
- Produces:
  - `POST /v1/speaker_gate/calibrate?sat_id=` with the OTA bearer (same check as `/v1/training/negatives`); body = 16 kHz mono 16-bit wav of about 60 s. It returns `{"result": "stored"|"refused", "reason", "old", "new", "windows"}`.
  - `POST /v1/speaker_gate/fail_open` (loopback) `{sat_id, state: "start"|"end", since, reason}` → a `voice_gate_fail_open` notice.
  - `async enroll_loop(gate, outbox, sats_fn, every_s=3600)`: re-enrolls a satellite whose `atual` folders changed (max mtime); a changed set of people → `profiles_changed {"device", "people": [...]}`.
  - A daily drift log line `{"speaker_gate_drift": {"sat", "person", "cos", "online_n", "threshold"}}`.
  - Event descriptor `notice` (`event_types = list(KINDS)`) on the server device. The outbox is drained with `push_event("notice", kind, {..., "message", "count"})` only while `server.connected()`, and marked sent after the push returns.

- [ ] **Step 1: Write the failing tests**

```python
def test_calibrate_sets_95th_percentile(gate):   # 39 speech windows with known best scores → new == nearest-rank p95
def test_calibrate_refuses_under_20_speech_windows(gate): ...      # reason "too_few_speech_windows", threshold unchanged
def test_calibrate_refuses_out_of_range(gate): ...                 # p95 > 0.80 or < 0.30 → reason "out_of_range"
def test_speech_window_is_rms_at_least_minus_50_dbfs(): ...
def test_enroll_loop_notices_only_on_people_change(tmp_path): ...
def test_fail_open_route_adds_notice_and_is_loopback_only(client): ...
def test_notice_not_marked_sent_without_client(): ...
```

- [ ] **Step 2:** `bash scripts/test.sh tests/agents/test_speaker_gate.py tests/agents/test_server_notices.py -q` → FAIL.
- [ ] **Step 3:** Implement. Calibration notices: `threshold_calibrated {old, new, windows}` or `calibration_refused {reason, windows}`. The outbox file is `<BASE>/notices.json`.
- [ ] **Step 4:** Run the tests again → PASS.
- [ ] **Step 5: Commit** `feat(server-agent): voice-check calibration, profile watch, fail-open report and owner notices`.

### Task 6: gateway: turn decision core (pure)

**Files:**
- Create: `voice_gateway/voice_gate.py` (class `DecisorTurno`)
- Test: `voice_gateway/test_voice_gate.py`

**Interfaces:**
- Produces: `DecisorTurno(primeiro: bool, limiar: float, rate=16000)`.
  - `audio(pcm: bytes) -> list[tuple]`
  - `nota(indice: int, score: float | None, pessoa: str | None) -> list[tuple]` (`None` = failure)
  - `fim_da_fala() -> list[tuple]`
  - `prazo(indice) -> list[tuple]` (score later than 1.0 s)
  - `registro() -> dict`
- Actions:
  - `("pontuar", i, janela_bytes)`
  - `("iniciar",)`
  - `("enviar", pcm)`
  - `("parar",)`
  - `("descartado", pcm)`: audio Gemini will not hear, kept for retention.
- `registro()` keys: `heldMs`, `windows` (`[{"i", "t0", "score", "person"}]`), `threshold`, `action` ∈ {`forwarded`, `forwarded_first_no_match`, `forwarded_short`, `trimmed`, `dropped`, `fail_open`}, `trimmedAtS`, `extraLatencyMs`.

- [ ] **Step 1: Write the failing tests** (pcm of N seconds = `b"\0\0" * 16000 * N`)

```python
def test_holds_until_3s_then_asks_one_window(): d = DecisorTurno(True, .47); assert d.audio(s(2.9)) == []; assert d.audio(s(0.2))[0][0] == "pontuar"
def test_accept_forwards_held_then_streams():
    acts = d.nota(0, .60, "jose"); assert [a[0] for a in acts] == ["iniciar", "enviar"]; assert d.audio(s(.08))[-1][0] == "enviar"
def test_first_turn_no_match_forwards_whole_and_never_trims(): ...  # action forwarded_first_no_match
def test_followup_no_match_until_end_is_dropped(): ...              # fim_da_fala → [("descartado", ...)], no iniciar/parar
def test_followup_late_accept_forwards_from_window(): ...           # window 2 (t0 = 3.0 s) accepted → enviar starts at 2.5 s
def test_trim_after_3s_without_accepted_window(): ...               # iniciar … then ("parar",) and later audio → descartado
def test_followup_shorter_than_1_5s_forwarded(): ...                # action forwarded_short
def test_turn_ends_between_1_5_and_3s_scores_what_exists(): ...
def test_failure_or_late_score_is_fail_open(): ...                  # action fail_open, behaves like today: iniciar + enviar all, no trim
def test_windows_hop_1_5s(): ...                                    # pontuar indices 0,1,2 at 3.0, 4.5, 6.0 s
```

- [ ] **Step 2:** Run the voice-gateway step (the `docker run … -m unittest -q test_voice_gate` command from `scripts/test-all.sh`) → FAIL.
- [ ] **Step 3:** Implement. It must stay pure: no asyncio and no I/O.
- [ ] **Step 4:** Run again → PASS.
- [ ] **Step 5: Commit** `feat(voice-gateway): voice-gate turn decision core`.

### Task 7: gateway: gate processor wired into the Pi-driven pipeline

**Files:**
- Modify: `voice_gateway/voice_gate.py`: add `PortaoDeVoz(FrameProcessor)`, `cliente_pontuar`, `cliente_refinar`, `reportar_fail_open`, and `GuardaAudio` (retention).
- Modify: `voice_gateway/bot.py` (pipeline around line 1756 and the `speech_started`/`speech_stopped` handler around line 1827)
- Modify: `voice_gateway/satelite_modo.py`: `voice_gate(body) -> bool` (default True; False only when `body["voice_gate"] is False`) and `activation_id(body) -> str | None` (`^[0-9a-f]{12}$`).
- Modify: `voice_gateway/whisper_mode.py`: remove the `sink` parameter. Add `SemResposta.verificar(agora, ignorar=lambda: False)`.
- Modify: `voice_gateway/registro_conversas.py`: `speakerGate` = the acted record + `activationId`.
- Delete: `voice_gateway/speaker_gate_client.py` and `test_speaker_gate_client.py` (the shadow gate).
- Test: `voice_gateway/test_voice_gate.py`, `test_satelite_modo.py`, `test_registro_conversas.py`, `test_whisper_mode.py`

**Interfaces:**
- Consumes: Task 6 `DecisorTurno`; the server routes from Tasks 2 and 5.
- Produces:
  - `PortaoDeVoz(sat_id, pontuar, refinar, ao_registrar, guarda, reportar)` sits **between `turnos_pi` and `llm`**.
  - It intercepts downstream `UserStartedSpeakingFrame`, `UserStoppedSpeakingFrame` and `InputAudioRawFrame`.
  - Outside a turn, audio passes through, which feeds the Live preroll as today.
  - A start frame opens a turn: no frame goes on until the verdict. The first start of the session is `primeiro=True`.
  - The decider's actions map to `push_frame`: `iniciar` → the held start frame, `enviar` → audio frames, `parar` → a `UserStoppedSpeakingFrame`.
  - After `parar` or a drop, audio is swallowed until that turn's stop frame (R7).
  - It refines with windows ≥ threshold + 0.05 of accepted turns (fire and forget).
  - It warns once per conversation on fail-open.
  - `GuardaAudio(raiz="/srv/friday/state/voice-gate/audio")`:
    - writes `YYYY-MM-DD/<sessao>_t<n>_<action>.wav` for dropped and trimmed audio;
    - `podar(agora)` removes day folders older than 7 days, once per session start.

- [ ] **Step 1: Write the failing tests** (drive `PortaoDeVoz` with a fake downstream collector and fake async `pontuar`)

```python
async def test_no_start_before_verdict(): ...                     # start + 2 s audio → collector saw nothing after the start
async def test_accept_orders_start_then_held_audio(): ...         # [Start, Audio(held...)…, Audio(live)]
async def test_dropped_turn_emits_no_activity_frames(): ...       # follow-up never accepted: no Start, no Stop reach llm
async def test_trim_sends_stop_and_swallows_until_pi_stop(): ...
async def test_audio_between_turns_passes_through(): ...
async def test_fail_open_matches_today(): ...                     # pontuar raises → Start, all audio, Pi Stop; record fail_open
async def test_late_score_over_1s_is_fail_open(): ...
def test_voice_gate_flag_default_true_false_only_when_false(): ...
def test_sem_resposta_ignores_dropped_turn(): ...
def test_guarda_prunes_older_than_7_days(tmp_path): ...
```

- [ ] **Step 2:** Run the voice-gateway suite → FAIL.
- [ ] **Step 3: Wire it in `bot.py`.**
  - `portao = PortaoDeVoz(...) if pi_turns and sm.voice_gate(corpo) else None`.
  - Pipeline: `*([turnos_pi] if turnos_pi else []), *([portao] if portao else []), llm`.
  - Remove the `SombraPortao` lines.
  - `ao_registrar` → `turnos.portao_voz(rec | {"activationId": sm.activation_id(corpo)})` (first turn only for the id).
  - Log one line per turn: `voice-gate [sessao] action=… heldMs=… best=…`.
- [ ] **Step 4:** Run the voice-gateway suite → PASS (all tests, including the old pipeline tests).
- [ ] **Step 5: Commit** `feat(voice-gateway): hold every Pi-driven turn until the voice check (forward, trim, drop, fail open)`.

---

## Phase C: satellite program

### Task 8: learned listening direction

**Files:**
- Create: `satellite/program/escuta.py`
- Test: `satellite/program/test_escuta.py`

**Interfaces:**
- Produces:
  - `ARQUIVO = "~/satelite/estado/escuta_direcoes.ndjson"`
  - `registrar(caminho, graus: float, feixe: str, agora: float) -> None`: appends `{"t", "deg", "beam"}` and prunes beyond 7 days (atomic, as `doa.registrar_direcao`).
  - `aprender(caminho, agora) -> dict`: `{"theta_deg": float|None, "samples": int, "by_beam": {"auto": n, "listen": n}, "sectors": [12 ints], "second_cluster_deg": float|None}`.
  - Rule: 36 bins of 10°, circular 3-bin moving sum, argmax bin centre; `None` with fewer than 10 samples.
  - Second cluster: the best bin ≥ 60° away holding ≥ 25% of the samples, or None.
  - `moveu(antes_deg, depois_deg) -> bool`: circular distance > 20°.

- [ ] **Step 1: Write the failing tests**

```python
def test_needs_10_samples(tmp_path): assert aprender(p, now)["theta_deg"] is None   # 9 samples
def test_mode_handles_wraparound(tmp_path): ...    # samples at 355°, 358°, 2°, 5° … → theta within 10° of 0
def test_second_cluster_reported(tmp_path): ...    # 12 at 178°, 5 at 250° → second_cluster_deg ≈ 250
def test_prunes_after_7_days(tmp_path): ...
def test_moved_over_20_degrees(): assert moveu(178, 200) and not moveu(178, 195)
```

- [ ] **Step 2:** `cd satellite/program && python3 -m unittest -q test_escuta` → FAIL.
- [ ] **Step 3:** Implement (stdlib only).
- [ ] **Step 4:** Run again → PASS.
- [ ] **Step 5: Commit** `feat(satellite): learn the listening direction from real wakes`.

### Task 9: listen-beam lifecycle state (pure)

**Files:**
- Create: `satellite/program/feixe_escuta.py`
- Test: `satellite/program/test_feixe_escuta.py`

**Interfaces:**
- Produces: `class FeixeEscuta(relogio=time.monotonic)`, the single owner of "is the listen beam on".
  - Fields: `theta_deg`, `ligado: bool`, `motivo_desligado: str|None` (`no_direction`, `conversation`, `overload_rate`, `overload_queue`, `worker_dead`, `routing_failed`, `config_off`), `retentar_em`.
  - `aprendeu(resultado: dict, agora) -> list[dict]` (notice events)
  - `conversa(aberta: bool) -> None`
  - `saude(taxa: float|None, atraso_s: float, vivo: bool, agora) -> list[dict]`
  - `quer_ligado(agora) -> bool`
  - Events: `{"aviso": kind, ...}` for `listen_beam_learned` (first θ), `listen_beam_moved` (> 20°), and `listen_beam_guard` (`state` off/on, `reason`, `retry_at`).
  - The guard trips on `taxa < 0.98`, `atraso_s > 1.0` or not `vivo`, and retries after 600 s.

- [ ] **Step 1: Write the failing tests**

```python
def test_off_until_direction_learned(): ...
def test_first_learn_emits_learned_once(): ...
def test_move_over_20_emits_moved(): ...
def test_guard_trips_on_rate_and_retries_after_600s(): ...
def test_dead_worker_trips_guard(): ...
def test_conversation_turns_it_off_without_notice(): ...
def test_config_off_wins(): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5: Commit** `feat(satellite): listen-beam state, overload guard and notice events`.

### Task 10: idle routing on the XVF (needs the Task 1 ruling)

**Files:**
- Modify: `satellite/program/xvf_link.py` (`apply_startup`, new `rotear_ocioso`)
- Modify: `satellite/program/doa.py` (`aprender_tv` cleanup)
- Test: `satellite/program/test_xvf_link.py`, `test_doa.py`

**Interfaces:**
- Produces: `rotear_ocioso(link, theta_deg: float | None) -> bool`.
  - `None`: today's writes (`AEC_FIXEDBEAMSONOFF 0`, elevation `[0, 0]`, `AUDIO_MGR_OP_R 7 3`, `AUDIO_MGR_OP_L 8 0`) → True.
  - Otherwise: azimuth `[θ, θ]` in radians in [0, 2π), elevation `[0, 0]`, fixed beams on, `OP_R 7 3`, `OP_L 6 0`, then a read of `AUDIO_MGR_OP_L` must give `[6, 0]`. If not, it restores today's writes and returns False.
  - `apply_startup(link, cfg, mudo, theta_deg=None)` uses it.
  - `TravaFeixe.soltar` is **unchanged** (R2): mid-conversation release still writes `8 0` / fixed off.

- [ ] **Step 1: Write the failing tests**

```python
def test_rotear_ocioso_none_is_todays_routing(): ...
def test_rotear_ocioso_aims_channel0_keeps_channel1_auto(): ...
def test_rotear_ocioso_unconfirmed_falls_back(): ...                       # read gives [8,0] → False + todays writes
def test_mid_conversation_release_keeps_conference_routing(): ...         # TravaFeixe.soltar writes OP_L 8 0, fixed off
def test_aprender_tv_cleanup_uses_idle_routing_when_given(): ...          # aprender_tv(..., ocioso=lambda: rotear_ocioso(link, 178))
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. `aprender_tv` gains a keyword `ocioso=None`; when given, it is called in its `finally` instead of the fixed writes. **Step 4:** Run the whole satellite suite → PASS.
- [ ] **Step 5: Commit** `feat(satellite): idle routing with a fixed listening beam on channel 0`.

### Task 11: second detector worker process

**Files:**
- Create: `satellite/program/ouvinte.py`
- Test: `satellite/program/test_ouvinte.py`

**Interfaces:**
- Produces:
  - `aplicar_ganho(pcm: bytes, ganho_db: float) -> bytes`: int16, clipped.
  - `correr(entrada, saida, cfg: dict, ganho_db: float, fabrica=None, vad=None)` is the process body.
    - Messages in: `("quadro", seq: int, pcm: bytes)`, `("cfg", cfg: dict)` (rebuilds the model through `palavra_modelo.criar` when `palavra_modelo.chave` changes), `("reiniciar",)` (`model.reset()`, drops queued frames), `("fim",)`.
    - Out: `(seq, {word: score}, voz: float)`, using the same `oww_patch.aplicar`, `palavra_modelo.criar(Model, cfg, avisar)` and `VAD().predict(x, frame_size=640)` as `captura()`.
  - `class Ouvinte(cfg, ganho_db, ctx=multiprocessing.get_context("spawn"))`:
    - `enviar(seq, pcm) -> bool` (non-blocking `put_nowait`, `False` on Full; queue maxsize 25 = 2 s)
    - `resultados() -> list[tuple]` (non-blocking drain)
    - `atraso_s() -> float` (qsize × 0.08)
    - `vivo() -> bool`, `cpu_pct() -> float` and `rss_mb() -> float` (from `/proc/<pid>/stat` and `status`; delta since the last call)
    - `reiniciar()`, `atualizar_cfg(cfg)`, `parar()`

- [ ] **Step 1: Write the failing tests** (`correr` runs in a thread with fake model/VAD factories; the real process is exercised once with a fake factory importable by spawn)

```python
def test_gain_clips(): assert max(np.frombuffer(aplicar_ganho(full_scale, 12.0), np.int16)) == 32767
def test_worker_returns_scores_per_seq(): ...
def test_cfg_change_rebuilds_model(): ...
def test_reiniciar_resets_and_drops_queue(): ...
def test_enviar_never_blocks_when_full(): ...
def test_process_spawn_round_trip(): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5: Commit** `feat(satellite): wake-word inference worker for the listening beam`.

### Task 12: fuse the two beams into the existing wake decider

**Files:**
- Create: `satellite/program/fusao.py`
- Modify: `satellite/program/friday_satelite.py`
  - `captura()`: enqueue, fuse, clips, wake-line fields
  - `_agir` `conectar` / `avisar_bot`: pause and history commit
  - `_doa_evento("parada")`: resume and idle routing
  - `tique`: health and daily relearn
  - `__init__`: startup routing
- Modify: `satellite/program/registro_palavra.py`: `linha(..., extra: dict | None = None)` merges keys.
- Modify: `satellite/program/configuracao.py`: defaults `listen_beam: True`, `listen_gain_db: 11.0`, `voice_gate: True`; `dados_conexao` sends `voice_gate: False` only when false and passes `activation_id`.
- Test: `test_fusao.py`, `test_configuracao.py`, `test_registro_palavra.py`, and a new `test_satelite_feixe_escuta.py` for the wiring with fakes (same style as `test_maestro_wake_word.py`).

**Interfaces:**
- Consumes:
  - Task 8 `escuta.registrar` / `escuta.aprender`;
  - Task 9 `FeixeEscuta`;
  - Task 10 `rotear_ocioso`;
  - Task 11 `Ouvinte`.
- Produces:
  - `class Fusao(janela_pico_s=1.0)`:
    - `ouvir(resultados)` stores the listen results by seq.
    - `fundir(seq, pred_auto: dict, voz_auto: float) -> (pred, voz, lider: dict[str, str])`. It uses the newest listen result with seq in [seq−2, seq]; with none it returns auto unchanged and `lider[w] = "auto"`. `lider[w]` ∈ {`auto`, `listen`}.
    - `picos(agora) -> {"auto": {w: max}, "listen": {w: max}}` over the last ±1 s.
    - `feixe_do_disparo(w, limiar) -> "auto"|"listen"|"both"` ("both" when each beam alone was ≥ the threshold in the episode's last frame).
  - Wake-line extra fields (every `ativou`/`sombra`/`sem_voz`/`quase`/`paciencia`/`barrada_verificador` line, every word):
    - `beam`, `peak_auto`, `peak_listen`
    - `free_deg`: `doa_livre.decidir(now)` in degrees or null
    - `theta_l_deg`, `gain_db`
    - `activation_id`: `secrets.token_hex(6)` for `ativou`/`sombra`, else absent
  - The offer carries `activation_id`. History commit: the pending `(free_deg, beam)` of the conversation's wake is written with `escuta.registrar` at its first `avisar_bot speech_started`; a shadow wake commits at once. Only when `free_deg` is not null.
  - Clips:
    - When `beam == "listen"`, the clip and the 30 s context come from the channel-0 deques (`recentes0`, `contexto0`, same maxlens).
    - With the listen beam on, the other beam's clip is written to `ativacoes/outro_feixe/<basename>` by the same writer thread.
  - Lifecycle:
    - `conectar` → `FeixeEscuta.conversa(True)`, stop enqueueing.
    - `parada` → `conversa(False)`, `rotear_ocioso(theta)`, `Ouvinte.reiniciar()`.
    - Each `tique` (1 s) → `saude(taxa_captura.atual(), ouvinte.atraso_s(), ouvinte.vivo(), now)`.
    - Off → `rotear_ocioso(None)` and stop enqueueing.
    - Notices → `emissor.emitir("aviso", ev)`.
  - Relearn at start and every 24 h; θ change → routing applied at the next idle moment.
  - `estado_publico()` gains `listen_direction = {"deg", "samples", "by_beam", "second_cluster_deg", "on", "off_reason"}`. The agent's `listening_direction` sensor (Task 14) reads it from `/status`.
  - Only when `placa == "xvf3800"` and `cfg["listen_beam"]`; MK1 is untouched.

- [ ] **Step 1: Write the failing tests**

```python
def test_fusion_takes_max_per_word_and_marks_leader(): ...
def test_fusion_without_listen_result_is_auto_only(): ...
def test_fusion_ignores_stale_seq(): ...
def test_same_rules_for_every_word(): ...        # friday and sexta_feira fused by the same call, no word-specific branch
def test_wake_line_carries_beam_fields(): ...
def test_dados_conexao_voice_gate_false_and_activation_id(): ...
def test_jabra_never_starts_worker(): ...         # placa "jabra" → no Ouvinte, captura path identical
def test_history_commit_on_first_speech_started_only(): ...
def test_parada_resumes_and_routes_idle(): ...
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement.** The consumer loop only calls `ouvinte.enviar(seq, conversa)` (no wait), `fusao.ouvir(ouvinte.resultados())`, and `fusao.fundir(...)` right after `pred = palavra.predict(x)`.
  - The fused `pred` and the fused voice replace `pred` and the value appended to `vozes`.
  - Whisper ratio: the window comes from the leading beam's deque.
  - Nothing is added to `leitor_fila`'s `ler`/`ao_ler`.
- [ ] **Step 4:** Run the whole satellite suite → PASS (`OK`).
- [ ] **Step 5: Commit** `feat(satellite): wake word on two beams, fused into one decider`.

### Task 13: Part 5 traceability, calibration capture, gate switch

**Files:**
- Create: `satellite/program/resumo_hora.py`
- Modify: `satellite/program/friday_satelite.py` (hourly line, daily θL line, `calibrate_voice_check` command, state-change journal lines)
- Modify: `satellite/program/comandos.py` (new `acao` `calibrate_voice_check`)
- Test: `test_resumo_hora.py`, `test_comandos.py`

**Interfaces:**
- Produces:
  - `class ResumoHora`:
    - `disparo(beam, w)`, `quase(beam, w)`, `nota(beam, w, s)`, `amostra(taxa, atraso_s, cpu_pct, rss_mb)`, `ligado(seg)`
    - `fechar(throttled: str|None) -> dict`, which gives `{"listen_hour": {"wakes": {...}, "near": {...}, "max_score": {...}, "min_rate", "max_queue_s", "worker_cpu_pct", "worker_rss_mb", "throttled", "listen_on_min"}}`.
    - The hourly summary reads `vcgencmd get_throttled` once per hour in an executor. The daily θL line is `{"listen_direction": aprender(...)}`.
  - The `calibrate_voice_check` command:
    - It is accepted only with the program in `parada`; otherwise it returns `{"ok": false, "erro": "busy"}`.
    - The consumer loop appends 750 channel-0 frames (60 s) to a buffer, then a thread writes `~/satelite/estado/calibracao.wav`.
    - When done, `emissor.emitir("calibracao", {"arquivo": ..., "segundos": 60})`.
  - Gate switch: `cfg["voice_gate"]` changes (any origin) → `emissor.emitir("aviso", {"aviso": "voice_gate_switched", "on": bool, "origin": ...})`.

- [ ] **Step 1: Write the failing tests** (`ResumoHora` closing values; command refused when busy; switch event emitted on change only).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run the whole satellite suite → PASS.
- [ ] **Step 5: Commit** `feat(satellite): hourly listen summary, voice-check calibration capture, gate switch notice`.

---

### Task 13b: Pi-driven turns also when the beam lock fails (owner, 04/12)

**Files:**
- Modify: `satellite/program/friday_satelite.py` (`_agir` `conectar`, `_linha_modo`)
- Modify: `satellite/program/configuracao.py` (default `pi_turns_without_lock: True`)
- Modify: `agents/satellite/friday_satellite_agent/capabilities.py` (hidden switch `pi_turns_without_lock` "Satellite turns without beam lock", Advanced step, ↔ cfg)
- Modify: `voice_gateway/satelite_modo.py` (`turn_mode(body) -> "pi" | "pi_unlocked" | None`) and `voice_gateway/registro_conversas.py` (`turnMode` on every turn record)
- Test: the satellite test that covers `conectar` (`test_satelite_ligacao.py`), `test_configuracao.py`, `tests/agents/test_satellite_capabilities.py`, `voice_gateway/test_registro_conversas.py`

**Interfaces:**
- Produces: an XVF wake conversation with `motivo_v046(...) is None`, where `_travar_na_palavra` returns False, and `cfg["pi_turns_without_lock"]` is not False, does all of these:
  - `arg = dict(arg, pi_turns=True, turn_mode="pi_unlocked")`;
  - `maestro.turnos_pi(True)`;
  - `_comecar_dois_feixes()`, whose listener already passes through while unlocked (`_escuta_dois_feixes()` is False);
  - a `two_beam_mode` line `{"mode": "pi_unlocked", "reason": "lock_failed", ...}`.
- A locked conversation sends `turn_mode="pi"`. Whisper, no-wake-word conversations and the Jabra are unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_lock_failed_still_drives_turns_unlocked(): ...   # offer: pi_turns True, turn_mode "pi_unlocked"; maestro.pi_turns True
def test_lock_failed_with_setting_off_is_v046(): ...      # as today
def test_whisper_and_jabra_unchanged(): ...
def test_turn_record_carries_turn_mode(): ...             # "turnMode": "pi_unlocked"
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run the satellite suite, `bash scripts/test.sh tests/agents/test_satellite_capabilities.py -q` and the voice-gateway suite → PASS.
- [ ] **Step 5: Commit** `feat(satellite): Pi-driven turns also when the beam lock fails, with the mode recorded`.

---

## Phase D: agents, integration, house

### Task 14: satellite agent: entities, notices, calibration upload

**Files:**
- Modify: `agents/satellite/friday_satellite_agent/capabilities.py`
- Modify: `agents/satellite/friday_satellite_agent/__main__.py`
- Test: `tests/agents/test_satellite_capabilities.py`, `tests/agents/test_satellite_main.py`

**Interfaces:**
- Consumes: Task 4 `Outbox`; program events `aviso` and `calibracao`; Task 5 route `/v1/speaker_gate/calibrate`.
- Produces (XVF only):
  - Descriptors:
    - `voice_gate` switch "Voice check", visible, `mdi:account-check`, ↔ cfg `voice_gate`;
    - `listen_beam` switch "Listening beam", hidden, ↔ cfg `listen_beam`;
    - `listening_direction` sensor, read-only, unit `°`, diagnostic, attributes `samples`, `by_beam`, `second_cluster_deg`;
    - `calibrate_voice_check` button "Calibrate voice check" → program command;
    - `notice` event, diagnostic, `event_types = list(KINDS)`.
  - `Tracker.on_event("aviso")` → outbox add. `on_event("calibracao")` → the upload task (OTA bearer, TLS fingerprint, like `negatives.fetch`), then deletes the wav.
  - The outbox is drained on connect and every 60 s, only while `server.connected()`.

- [ ] **Step 1: Write the failing tests** (descriptors present only for `xvf3800`; `to_program("voice_gate", False)` → `{"config": {"voice_gate": False}}`; an aviso is persisted while disconnected and pushed after connect; the calibration upload posts to the right URL with the bearer and deletes the file; an upload failure is logged once and never raises).
- [ ] **Step 2:** `bash scripts/test.sh tests/agents/test_satellite_capabilities.py tests/agents/test_satellite_main.py -q` → FAIL.
- [ ] **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5: Commit** `feat(satellite-agent): voice check switch and calibration, listening direction, owner notices`.

### Task 15: integration: `friday_notice` bus event

**Files:**
- Modify: `custom_components/friday/__init__.py` (event listener next to `_change_listener`)
- Modify: `custom_components/friday/const.py` (`EVENT_NOTICE = "friday_notice"`)
- Modify: `custom_components/friday/strings.json` and `translations/*.json` (new entity names)
- Test: `tests/integration/test_notices.py`

**Interfaces:**
- Produces: on a device event with `key == "notice"`, `hass.bus.async_fire("friday_notice", {"device_id", "device_name", "kind": event_type, "message", "count", "data"})`. The event entity is still triggered as for any descriptor.

- [ ] **Step 1: Write the failing test** (a fake connection emits `("notice", "listen_beam_learned", {...})` → one `friday_notice` with the message; other keys fire nothing).
- [ ] **Step 2:** `bash scripts/test.sh tests/integration/test_notices.py -q` → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5: Commit** `feat(integration): fire friday_notice for owner notices`.

### Task 16 (house side, outside the repo): push automation

**Files:**
- Create: `/config/packages/friday_notices.yaml`

- [ ] **Step 1: Write the package.** One automation, "F.R.I.D.A.Y. – avisos ao dono": trigger `platform: event`, `event_type: friday_notice`; action `notify.mobile_app_iphone_de_<person>` with title `"{{ trigger.event.data.device_name }}"` and message `"{{ trigger.event.data.message }}{% if trigger.event.data.count > 1 %} ({{ trigger.event.data.count }} vezes na última hora){% endif %}"`. No conditions, no quiet hours.
- [ ] **Step 2:** `automation.reload`. Check it with Developer Tools → Events: fire `friday_notice` with a sample payload; the push arrives on the owner's phone only.

---

## Phase E: ship

### Task 17: full suite, PR, release notes, alpha rollout

- [ ] **Step 1: Run the full suite.** `bash scripts/test-all.sh` → `ALL GREEN`. Check every CI job afterwards (`pitfall_ci_verde_falso`).
- [ ] **Step 2: Release notes.** Use the `writing-friday-release-notes` skill to write `docs/release-notes/vX.Y.Z.md`.
  - The number is confirmed with the owner. Proposal: PATCH. No public API is removed; the shadow gate was internal.
  - Bump `custom_components/friday/manifest.json` to match.
  - The Promotion gate is the spec's draft. It adds that the MK2 must have done voice learning (XVF) and the replay result.
- [ ] **Step 3: Open the PR.** `git fetch origin && git rebase origin/master`, push, `gh pr create` **ready**. The body includes rulings R1–R8, the bench and replay results, the open owner question, and the rollout steps below. No merge or tag without the owner.
- [ ] **Step 4: Alpha rollout steps, for the PR body. Do them only after the owner's OK.**
  - On the VM: `tools/speaker_gate/fetch_model.sh`.
  - Enroll the MK2: `python3 -m friday_server_agent.speaker_gate enroll --sat <mk2-sat-id>`. Expect one person with > 0 windows.
  - Move the MK2 to the alpha channel.
  - Confirm in the journal:
    - `listen_direction` at start;
    - `voice-gate … action=` lines on the first conversations;
    - an hourly `listen_hour` with `min_rate ≥ 0.98`, `throttled` 0x0, and `worker_rss_mb` noted.
