# Better Use of the Pi 3 Hardware: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The satellite listens with the same results and uses about one third less CPU and about half of the memory for it.

**Architecture:** The feature models of the wake word run in LiteRT (XNNPACK) instead of onnxruntime, with the `.tflite` files that openWakeWord already ships. The per-sample Python loops go to numpy. The listening processes stop importing scikit-learn. The voice gets priority over the rest of the Pi, and the periodic work stops starting heavy processes.

**Tech Stack:** Python 3.13, openWakeWord 0.6.0, onnxruntime 1.30.0, ai-edge-litert 2.5.0, numpy 2.5.3, systemd, `unittest` (program), pytest (agent).

**Spec:** the section "Findings" of this file. There is no separate spec.

## Findings (scan of 26/12/2026, v0.5.1 on both satellites)

Measured with no conversation open. "Core" = one of the 4 cores. MK1 = Jabra, one microphone channel. MK2 = XVF3800, two channels, so two listening processes.

| Where the hardware goes | MK1 | MK2 | Source |
|---|---|---|---|
| Listening (main process, inference thread) | 60% of a core | 71% | `top -H`, 10 s |
| Listening beam (second process) | none | 72% (85 to 88% by its own hourly line) | `top`, journal |
| Capture resampling (`arecord`, speex) | 0% | 10% | `top` |
| Private memory of the voice program | 202 MB | 202 MB + 159 MB (second process), 278 MB of it in zram | `smaps_rollup` |
| Network check every minute | not measured | 1.8% (1.0 to 1.15 s of CPU per check) | systemd "Consumed" |
| NetworkManager + dbus, mostly our `nmcli` polls | 0.9% | 1.0% | CPU time since boot |
| Writes to the SD card | 3.0 GB/day | 3.2 GB/day | `/proc/diskstats` |
| `overrun` in the last 24 h | 0 | 0 | journal |

One 80 ms frame on the MK1, isolated (`tools/satellite_measurements/pi_inference_bench.py`):

| Part | Today | Alternative measured |
|---|---|---|
| Embedding model | 34.4 ms | 18.6 ms in LiteRT |
| Mel spectrogram | 3.5 ms | 2.7 ms in LiteRT |
| Head of one word | 1.2 ms | not changed |
| Complete `predict`, two words | 42.5 ms | **25.6 ms** in LiteRT (-40%) |
| Speech detector of the wake word | 8.6 ms | not changed |
| Speech detector of the end of speech (conversation only) | 10.1 ms | not changed |
| Gain of the listening beam (MK2) | 2.8 ms | 0.12 ms in numpy, same bytes |
| Noise floor of the room | 0.92 ms | 0.05 ms in numpy |

Equal results: 32 real clips from the MK1 (1408 frames, 11 clips with an activation) gave a largest score difference of 0.000006 between the engines. No frame changed side at 0.2 or 0.5.

Private memory of one listening process, by step: 20 MB numpy and onnxruntime; **+66 MB `import openwakeword`** (scikit-learn and scipy, for a verifier that is one logistic regression); **+34 MB the models**, 26 MB of it because the start computes 41 embeddings in one batch and onnxruntime keeps that arena.

Other defects found:

- The kernel starts with `cgroup_disable=memory`. `MemoryMax` in a unit has no effect. The voice program is the largest process with `OOMScoreAdjust=0`, so it is the first one that the kernel kills when memory ends.
- A factory reset deletes `friday_verificador.pkl` only (`provision.py`, `_wipe_paths`). The verifier of an extra word, which also comes from the voice of a person, stays on the card.
- The clock is at 1200 MHz 99% of the time or more. The governor gives no gain.

**Expected after all tasks (estimate, not measured):** MK1 listening 60% → about 38% of a core. MK2 both processes 143% → about 95%. Private memory of each listening process: about 90 MB less.

**Not measured:** CPU per thread in a conversation; memory bandwidth, which an older measurement with a game on the MK2 points to as the limit there.

## Global Constraints

- Work in `/homeassistant/dev/ha-friday-wt-pi3`. One branch and one PR per task, from a freshly fetched `origin/master`. Nothing is edited in production. Merge and tag only after the owner's OK.
- The wake decision does not change: same scores (difference up to 0.001), same thresholds, same rule for every word and every satellite. No satellite id, room or word name in the code.
- No new setting in Home Assistant and no shadow mode. Each part ships on. If a part cannot load, the program uses today's path and prints one line.
- The program starts without `ai-edge-litert`, and the tests run without numpy.
- Code, comments, commits and docs in English. Commits end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- Read `docs/review-checklist.md` first. Each PR writes its notes in `docs/release-notes/next.md` and updates its page in `docs/how-it-works/` (skill `writing-friday-how-it-works`).
- On a Pi: one heavy job at a time, with the wrapper written in the header of `pi_inference_bench.py`, never with a conversation open. No load test on the MK2 without the owner's OK.
- Every model stays at one thread (`num_threads=1`). No test on a Pi keeps more than one core busy besides the voice program: a test with up to 4 threads reset the MK1 on 26/12.
- The HAOS host has no numpy. Tests marked "numpy" are skipped there. Run them on the MK1 from a copy in `/tmp` with `/opt/friday/current/venv/bin/python -m unittest -q <module>` in the same wrapper, and remove the copy.
- `gpu_mem`, HDMI, `config.txt`, `usb_watch.py`, `ota.py` and `_escuta_tique` belong to the plan `2026-12-26-moonlight-with-voice.md`. Do not touch them here.
- Stage 2 of the System OTA also edits `requirements.lock` and `third_party.json`. Rebase on it if it merges first.

## Review Focus

1. A later LiteRT version, installed by the System OTA, gives other numbers: the program must notice at the start and stay on onnxruntime (Task 1).
2. LiteRT fails in the middle of the day: the program must continue to listen, with no restart loop (Task 1).
3. A person teaches the voice again: the new verifier must be in use at the next frame, never the old converted copy (Task 3).
4. A factory reset must also delete the converted verifier, which comes from the voice of a person (Task 3).
5. The Wi-Fi changes network: Home Assistant must show the new address at the next sample, not 5 minutes later (Task 5).

## File Structure

| File | Responsibility |
|---|---|
| `satellite/program/feature_engine.py` (new) | puts LiteRT in an openWakeWord model, with check and fallback |
| `satellite/program/pcm_math.py` (new) | gain and level of a PCM chunk, numpy or plain Python |
| `satellite/program/verifier_math.py` (new) | the verifier as plain numbers, conversion from the `.pkl` |
| `satellite/program/oww_light.py` (new) | imports openWakeWord without scikit-learn |
| `satellite/program/netwatch_quick.py` (new) | the cheap network check; calls `netwatch.py` when something is wrong |
| `satellite/program/palavra_modelo.py`, `ouvinte.py`, `oww_patch.py`, `room_floor.py`, `detectores.py` | use the new modules |
| `agents/satellite/friday_satellite_agent/hardware.py` | caches the network facts |
| `docs/how-it-works/satellite-hardware.md` (new) | the page of this subject, grows with each task |

---

### Task 1: The feature models run in LiteRT

The largest gain: about 17 ms of each 80 ms frame, in each listening process.

**Files:**
- Create: `satellite/program/feature_engine.py`, `satellite/program/test_feature_engine.py`, `docs/how-it-works/satellite-hardware.md`
- Modify: `satellite/program/palavra_modelo.py` (`criar`), `satellite/program/treino_verificador.py` (`Extrator.__init__`)
- Modify: `satellite/program/requirements.lock` and `satellite/image/requirements.lock` (identical files), `agents/common/friday_agent_core/third_party.json`, `THIRD_PARTY_NOTICES.md`, `satellite/image/verify_image.sh:94`

**Interfaces:**
- Produces: `feature_engine.attach(model, warn, load=None) -> str`, returns `"litert"` or `"onnx"`. `load(file_name: str, shape: list) -> Callable[[array], array]` builds one runner; tests give a fake one.
- Produces: constants `MEL_SHAPE = (1, 1760)`, `EMBEDDING_SHAPE = (1, 76, 32, 1)`, `MAX_DIFFERENCE = 1e-3`.

- [x] **Step 1: Write the failing tests** (fake model with `preprocessor.melspec_model_predict` and `embedding_model_predict`; the arrays are a small class with `shape`, so the control flow is tested without numpy; the numeric one is marked numpy)
  - `test_a_model_without_preprocessor_stays_onnx`: returns `"onnx"`, `warn` not called (the fakes of `test_palavra_modelo.py` stay green).
  - `test_missing_library_stays_onnx`: `load` raises `ImportError`; returns `"onnx"`, both functions of the model are the original ones, one warning.
  - `test_different_numbers_stay_onnx`: the fake runner returns the original output + 0.01; returns `"onnx"`, one warning that contains `difference`.
  - `test_equal_numbers_use_litert`: returns `"litert"`; the runner gets the calls with `MEL_SHAPE` and `EMBEDDING_SHAPE`.
  - `test_other_shapes_use_onnx`: a mel call with shape `(1, 64000)` and an embedding batch of 41 go to the original functions.
  - `test_failure_in_use_goes_back_for_good`: the runner raises at the 3rd call; that call returns the original result, the runner is not called again, one warning.
- [x] **Step 2: Run them.** `cd satellite/program && python3 -m unittest -q test_feature_engine`. Expected: `ModuleNotFoundError: feature_engine`.
- [x] **Step 3: Implement `attach`.** The default `load` is the `litert()` function of `pi_inference_bench.py` (`num_threads=1`, fixed shape, `get_tensor`, which copies). Before the switch, run one fixed input in both engines: mel `np.arange(1760) % 2000 - 1000` as float32; embedding `np.linspace(0, 4, 2432)` as float32, reshaped to `EMBEDDING_SHAPE`. Above `MAX_DIFFERENCE` in either one, change nothing. The embedding runner returns `.squeeze()`, as openWakeWord does. Never raises.
- [x] **Step 4: Call it** at the end of `palavra_modelo.criar`, which builds the model of both listening processes and each new build, and print `{"wake_engine": "<result>"}` through `avisar` only when the model has a `preprocessor`. Also call it in `Extrator.__init__`: the voice learning gets the same scores in less time.
- [x] **Step 5: Declare the dependency.** In both locks: `ai-edge-litert==2.5.0  # runs without ml_dtypes and backports.strenum (proved on the Pi, 26/12); installed with --no-deps`. In `third_party.json`, copy the `onnxruntime` / `satellite` item with name `ai-edge-litert` and source `https://pypi.org/project/ai-edge-litert/`. In the notices: Apache-2.0. In `verify_image.sh`, add `ai_edge_litert.interpreter` to the import line.
- [x] **Step 6: Run the tests.** `python3 -m unittest -q` in `satellite/program` ends in `OK`; `python3 scripts/check_third_party.py` prints `every third-party item is declared`.
- [x] **Step 7: Prove on the MK1** with the wheel unpacked in a folder of `/tmp`: `pi_inference_bench.py scores --site DIR`. Expected: at least 10 clips with a peak ≥ 0.5, largest difference ≤ 0.001, `0` frames on another side, LiteRT ≤ 30 ms. If the difference is larger, stop and tell the owner.
- [x] **Step 8: Page, notes and commit.** `feat(satellite): the feature models of the wake word run in LiteRT`

---

### Task 2: Gain and level of the audio in numpy

About 3.6 ms of each frame in the MK2 and 0.9 ms in the MK1.

**Files:**
- Create: `satellite/program/pcm_math.py`, `satellite/program/test_pcm_math.py`
- Modify: `satellite/program/ouvinte.py` (`aplicar_ganho`), `satellite/program/room_floor.py` (`RoomFloor.feed`, `amplify`), `satellite/program/detectores.py` (`rms_dbfs`)

**Interfaces:**
- Produces: `pcm_math.gain(pcm: bytes, db: float) -> bytes`; `pcm_math.mean_square(pcm: bytes) -> float` (0.0 for empty input). Both have the private versions `_gain_python`, `_gain_numpy`, `_mean_square_python`, `_mean_square_numpy`.

- [x] **Step 1: Write the failing tests**
  - `test_gain_limits`: samples `[-32768, -20000, -1, 0, 1, 20000, 32767]` at +11 dB give `[-32768, -32768, -3, 0, 3, 32767, 32767]`.
  - `test_gain_of_zero_db_is_the_same_audio`.
  - `test_mean_square`: samples `[3, 4]` give `12.5`; `b""` gives `0.0`.
  - `test_both_versions_are_equal` (numpy): 200 random chunks of 1280 samples at -6, 3.5 and 11 dB: `_gain_numpy == _gain_python` byte by byte, `_mean_square_numpy == _mean_square_python` exactly.
- [x] **Step 2: Run them.** Expected: `ModuleNotFoundError: pcm_math`.
- [x] **Step 3: Implement.** The numpy gain works in float64 and cuts toward zero (`np.trunc`) before `np.clip`, because the Python version uses `int()`. The numpy mean square is `np.dot(x, x) / x.size` in float64. The module tries `import numpy` once, at import.
- [x] **Step 4: Use it.** `aplicar_ganho` and `amplify` keep their names and call `gain`. `feed` and `rms_dbfs` keep their rules for digital silence (`None` and `-120.0`) and use `mean_square`.
- [x] **Step 5: Run** `python3 -m unittest -q test_pcm_math test_ouvinte test_room_floor test_detectores`. Expected: `OK`. Then the numpy tests on the MK1. Expected: `OK`, none skipped.
- [x] **Step 6: Commit.** `perf(satellite): gain and level of the audio in numpy`

---

### Task 3: The listening processes without scikit-learn

About 90 MB of private memory in each listening process, and several seconds less CPU at each start of one.

**Files:**
- Create: `satellite/program/verifier_math.py`, `satellite/program/oww_light.py`, `satellite/program/test_verifier_math.py`, `satellite/program/test_oww_light.py`
- Modify: `satellite/program/palavra_modelo.py` (`criar`, `_carregar_pkl`), `satellite/program/friday_satelite.py:5` (imports), `satellite/program/ouvinte.py` (`correr`), `satellite/program/oww_patch.py` (`PATCHES`), `satellite/program/treino_verificador.py` (`executar`), `agents/satellite/friday_satellite_agent/provision.py` (`_wipe_paths`, line 217)
- Test: `satellite/program/test_palavra_modelo.py`, `satellite/program/test_oww_patch.py`, `tests/agents/test_satellite_provision.py`

**Interfaces:**
- Consumes: `palavra_modelo.criar` as Task 1 leaves it.
- Produces: `verifier_math.LinearVerifier(mean, scale, coef, intercept)` with `predict_proba(x) -> [[1 - p, p]]` and `classes_ = [0, 1]`.
- Produces: `verifier_math.load(pkl_path: str, convert=None) -> LinearVerifier` and `verifier_math.converted_path(pkl_path: str) -> str`, which is `<folder>/.verifier-<first 16 hex digits of the sha256 of the .pkl>.npz`. A new `.pkl` always has another path, so an old copy is never in use. Command line: `python verifier_math.py convert IN.pkl OUT.npz`.
- Produces: `verifier_math.save(pipeline, npz_path: str) -> None`, used by `convert` and by `treino_verificador.executar`.
- Produces: `oww_light.install() -> None` and `oww_light.restore() -> None`, both safe to call twice.

- [x] **Step 1: Write the failing tests**
  - `test_probability` (numpy): `mean=[1, 2]`, `scale=[2, 4]`, `coef=[0.5, -1]`, `intercept=0.25`, input `[[[3, 10]]]` gives `p = 1 / (1 + exp(1.25))` within 1e-9.
  - `test_converts_once`: two calls of `load` with a fake `convert` call it one time.
  - `test_a_new_pkl_converts_again`: the content of the `.pkl` changes with the same modification time; `convert` runs again.
  - `test_load_removes_copies_with_no_pkl`: a `.verifier-*.npz` that matches no `.pkl` of the folder is deleted (a voice learning that was not approved leaves one).
  - `test_a_damaged_npz_converts_again`.
  - `test_install_hides_the_module` / `test_restore_removes_it`: `sys.modules["openwakeword.custom_verifier_model"]` is the substitute after `install()` and is absent after `restore()`. An already loaded real module is never replaced.
  - In `test_palavra_modelo.py`: the constructor no longer gets `custom_verifier_models`; the model gets a **new** dict `{"friday": <object>}` after it is built. Openwakeword uses one shared dict as default value, so a change in place would reach other models. A verifier that does not load gives today's detector and one warning, as before.
  - In `test_oww_patch.py`: `test_embeddings_one_window_at_a_time`: 4 s of audio call `embedding_model_predict` 41 times with one window each, and the result is a `(41, 96)` array.
  - In `test_satellite_provision.py`: the reset deletes `*_verificador.pkl` (every word, not only the main one) and `.verifier-*.npz`.
- [x] **Step 2: Run them.** Expected: they fail for the missing modules and behaviour.
- [x] **Step 3: Implement `verifier_math`.** The `.pkl` is a scikit-learn pipeline: flatten, `StandardScaler`, `LogisticRegression`. `p = sigmoid(((x.reshape(len(x), -1) - mean) / scale) @ coef + intercept)`. `convert` runs in its own process (`sys.executable`, `nice -n 10`, 120 s limit), because it imports scikit-learn. It refuses a pipeline with other steps. The `.npz` is written in a temporary file with mode 0600 and moved. `treino_verificador.executar` also calls `save` for its final model: after a voice learning the listening thread finds the copy ready and does not stop for a conversion. Only the first start after the update converts (about 10 s per verifier, once).
- [x] **Step 4: Implement `oww_light`.** The substitute module has only `train_custom_verifier`, which raises `RuntimeError`. `openwakeword/__init__.py` imports that name and nothing else from it. Call `install()` before the first openwakeword import in `friday_satelite.py` and in `ouvinte.correr`. `treino_verificador.py` never calls it.
- [x] **Step 5: Fall back.** In `_carregar_pkl`: `verifier_math.load`; on any error, `oww_light.restore()` and today's `pickle.load`, with one warning. The verifier never disappears because of the conversion.
- [x] **Step 6: Implement the `oww_patch` part**: `_get_embeddings` runs its windows one at a time and joins them.
- [x] **Step 7: Run** `python3 -m unittest -q` in `satellite/program` and `bash scripts/test.sh tests/agents/test_satellite_provision.py`. Expected: `OK` and all passed.
- [x] **Step 8: Prove on the MK1.** For each installed verifier, 200 frames of features from real clips: the largest difference between the pipeline and `LinearVerifier` is ≤ 1e-6. Then `pi_inference_bench.py memory --program DIR`, with the new program in DIR: `model ready` ≤ 60 MB (today 122).
- [x] **Step 9: Page, notes and commit.** `perf(satellite): the wake word verifier runs without scikit-learn`

---

### Task 4: The voice is the last one to suffer

**Files:**
- Modify: `satellite/program/friday-satelite.service`, `satellite/sync/friday-sync-recordings.service`, `agents/satellite/friday-satellite-agent.service`, `satellite/program/ouvinte.py` (`Ouvinte.__init__`)
- Test: `satellite/program/test_ouvinte.py`, `tests/agents/test_unit_priorities.py` (new)

**Interfaces:**
- Produces: `ouvinte._processo(*args) -> None`, the new target of the process: lowers the priority, then calls `correr(*args)`. `correr` does not change its own priority, because the tests call it in their process.

- [x] **Step 1: Write the failing tests**
  - `test_unit_priorities.py`: `OOMScoreAdjust` is `-500` in the voice program, `200` in the agent and `800` in the upload of recordings.
  - `test_the_worker_has_lower_priority`: with a fake factory, `/proc/<pid>/oom_score_adj` of the worker is `300` and its nice value is 5 more than the parent's.
- [x] **Step 2: Run them.** Expected: FAIL.
- [x] **Step 3: Implement.** `os.nice(5)` and a write of `300` in `/proc/self/oom_score_adj`; an `OSError` changes nothing. When memory ends, the kernel stops the upload or the listening beam first. The program already lives without the beam: it pauses it for 10 minutes and starts it again.
- [x] **Step 4: Remove `MemoryMax=150M`** from the upload unit. It has no effect with this kernel and says something false.
- [x] **Step 5: Run the two test files.** Expected: all passed.
- [x] **Step 6: Page, notes and commit.** `fix(satellite): out of memory stops the upload or the beam, not the voice`

---

### Task 5: Cheap periodic checks

Removes most of about 1.1 s of CPU each minute, about 14 000 `nmcli` calls a day and about half of the journal lines.

**Files:**
- Create: `satellite/program/netwatch_quick.py`, `satellite/program/test_netwatch_quick.py`
- Modify: `satellite/program/friday-netwatch.service`, `agents/satellite/friday_satellite_agent/hardware.py` (`sample`), `agents/satellite/friday_satellite_agent/__main__.py` (`hardware_loop`)
- Test: `tests/agents/test_satellite_hardware.py`

**Interfaces:**
- Produces: `netwatch_quick.quiet(run, state_path: str, boot_path: str) -> bool`: true when nothing has to be recorded or done.
- Produces: `hardware.NetworkFacts(ttl_s: float = 300, clock=time.monotonic)` with `get(run, read) -> dict`; `sample(..., network: NetworkFacts | None = None)`. Without it, `sample` works as today.

- [x] **Step 1: Write the failing tests for `quiet`.** True only when all are true: the state file has `failed_rounds` 0, `step` 0, `failing_since` null, `exhausted` and `announced` false, `chain_reboots` empty and the `boot_id` of this boot; `nmcli -t -f STATE general` says `connected`; there is a default gateway; one ping (`-c 1 -W 2`) answers. One test for each condition that fails, and one for a missing state file: all give false.
- [x] **Step 2: Implement.** The module imports only `json`, `os`, `subprocess` and `sys`. Not quiet: `os.execv` of the same Python with `netwatch.py`, which does its complete check with 3 pings and decides as today. The quick check never writes the state: `read_net_down` already gives false when `failing_since` is null.
- [x] **Step 3: Change the unit.** `ExecStart=/opt/friday/current/venv/bin/python -S -E -u /opt/friday/current/program/netwatch_quick.py`, `SyslogLevel=notice`, `LogLevelMax=notice`. The start and stop lines of systemd leave the journal; the line of a real check stays.
- [x] **Step 4: Write the failing tests for `NetworkFacts`.** `test_second_sample_runs_no_nmcli`; `test_a_new_route_reads_again` (the text of `/proc/net/route` changed: read at once); `test_after_ttl_reads_again`; `test_no_connection_is_not_kept` (no main interface: read again at the next sample); `test_signal_is_read_each_time` (from `/proc/net/wireless`; the `nmcli` fallback stays in the cached part).
- [x] **Step 5: Implement** and create one `NetworkFacts` in `hardware_loop`.
- [x] **Step 6: Run** `python3 -m unittest -q test_netwatch_quick test_netwatch test_net_recovery` and `bash scripts/test.sh tests/agents/test_satellite_hardware.py`. Expected: `OK` and all passed.
- [x] **Step 7: Prove on the MK1.** `systemd-run --wait -p CPUAccounting=yes` of the new command: ≤ 0.5 s of CPU (the current unit uses 1.0 to 1.15 s on the MK2).
- [x] **Step 8: Page, notes and commit.** `perf(satellite): cheap network checks`

---

### Task 6: Release and proof in use (controller only, not a subagent)

- [ ] **Step 1: Desk check.** The agent `executor-teste-de-mesa` on the code of each task, with this plan, before its final review.
- [ ] **Step 2: Before the update**, save on both satellites: 24 h of `listen_hour` lines, `overrun` count, activations per day by kind, `smaps_rollup`, `/proc/diskstats`, temperature. The file goes to the house ledger, not to this repository.
- [ ] **Step 3: Alpha on one satellite for 48 h.** Pass: `{"wake_engine": "litert"}` in the journal; 0 `overrun`; no `erro_fatal`; the inference thread uses at least 30% less CPU than before; the owner says the wake word 10 times from the usual places and the result is not worse than before.
- [ ] **Step 4: Measure what this scan did not:** CPU per thread in a conversation (`top -H` for 10 s while she talks), and the round with a game of the Moonlight plan again, with the listening beam on.
- [ ] **Step 5: Way back:** the previous release (OTA rollback). No migration and no data format changes; the `.npz` files are ignored by the old program.
- [ ] **Step 6: Promote** after the owner's OK, and write the measured numbers in `satellite-hardware.md` in place of the estimates.

## Order

Task 1 → 2 → 3 → 4 → 5. Task 1 alone gives most of the CPU and can ship alone. Tasks 1 and 3 change `palavra_modelo.criar`, so they do not run at the same time. Tasks 2, 4 and 5 are independent of the others, except that 2, 3 and 4 touch `ouvinte.py`.

## Looked at and left out

| Idea | Why not |
|---|---|
| Models in int8 | The Cortex-A53 has no dot product instruction, and the scores change: it needs a complete wake word proof. |
| No inference while the room is silent | Saves only when the Pi is idle, not in the worst case, and can lose the start of a word. |
| Both channels in one process | The audio of each channel is different, so the models run twice anyway. After Task 3 the memory gain is small, and today a failure of the beam does not reach the voice. |
| Streaming version of the embedding model (90% of its input repeats) | The largest gain that remains, but it is a new model graph. Look again only if Task 1 is not sufficient. |
| Cheaper resampling on the XVF3800 (10% of a core) | It changes the audio that the wake word hears. |
| Models with 2 to 4 threads | More threads make one frame faster, not cheaper, and one frame already uses about 50 of its 80 ms (about 35 after Task 1). On 26/12 a test that went from 1 to 4 threads reset the MK1 about 37 s after its start, before it gave a number: no log of a shutdown, of undervoltage or of a lack of memory. The probable cause is the power supply under a load peak (not proved). |
| Speech detector in parallel with the word model | At most 8 ms less per frame, for one more busy core at the same instant. Same risk as above, and nothing waits for those 8 ms. |
| CPU affinity, `performance` governor, real-time priority | No `overrun` and the clock is already at the maximum. |
| Less memory for the GPU on a satellite without a screen (60 MB) | After Task 3 there is no lack of memory, and it needs a change of the boot settings. |
| Memory cgroup on | Needs a change of the kernel command line and uses memory. Task 4 gives the protection. |
| Ambient recordings in FLAC (about half of the 1.6 GB/day) | It changes the format that the VM reads. Worth it only if the SD card or the night upload becomes a problem. |
