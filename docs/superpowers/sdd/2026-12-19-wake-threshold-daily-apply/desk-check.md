# Desk check: one voice learning, from the samples to the next morning's threshold

Date: 19/12/2026. Spec: `docs/superpowers/specs/2026-12-19-wake-threshold-daily-apply-design.md` (End-to-end desk test).
Automated part: `tests/agents/test_wake_threshold_daily_e2e.py` (7 tests, run by `scripts/test.sh` on the VM).

## Where the test lives and why

`tests/agents/`, which `scripts/test-all.sh` runs on the VM under pytest (python:3.14-slim, aiohttp, sockets enabled by
`tests/agents/conftest.py`). It is the only suite where the three code bases meet in one process: the Pi program
(`satellite/program`), the satellite agent and the server agent. The satellite-program suite runs on HAOS, which has no
aiohttp, and has no agents on its path. The test imports the program and its hardware fakes the way
`test_satelite_ligacao.py` does (the fakes module is imported after aiohttp so the real aiohttp stays).

What runs for real: the satellite agent's `upload`/`result`, the server agent's HTTP routes and `queue_job`,
`run_queued`, `rates`, `choose`, the satellite agent's loopback app (`local.make_app`), the program's own `_agente`
(urllib over the loopback app), `_limiar_diario_passo` on a worker thread with `_no_loop`, `ld.decidir`,
`verificador.escolher_limiar`, `cfgmod.validar_mudancas`/`gravar`, `ao_mudar_config`, and the real sha256 of a real file.
What is replaced: the two containers of `run_job` (a canned scoring that honours `run_job`'s contract: `rates(...)`
plus `ok`, `judged`, `seconds`), the TLS pinning (`updater.http._ssl` returns `False`, plain http), and the
household paths (models folder, state file and decision log are temp folders).

## Hop 1 is not the real learning in the automated test (said out loud)

The real learning (`treino_verificador`) needs numpy, scipy, scikit-learn, openWakeWord and threadpoolctl. The test
container has none of them (`test_hop1_is_a_synthetic_verifier_and_says_so` fails if it ever gains them all, so the
day it can, hop 1 gets made real). So the automated test writes a small synthetic pickle.

For this desk check the real learning was run once by hand on the VM, in `wakeword-trainer:1` (it has all five
libraries), `--network none`, `nice -n 15`, the program folder mounted read-only, the base model from the trainer image.
Samples were SYNTHETIC only (no household audio anywhere): 8 min of generated noise plus a 120 Hz hum as the ambient
negatives (80 clips of 6 s), and one generated "person" with 12 chirp bursts as the attempts plus 12 s of noise as the
free speech.

| Attempt | What `treino_verificador.executar` did |
|---|---|
| 1. no negatives at all | Early exit: "faltam negativos para provar o verificador: há 0.0 min de som sem a palavra e preciso de pelo menos 5" (my script patched `negativos.RAIZ` but `escolher` binds its defaults at def time; the patch was wrong, the code is right). |
| 2. the synthetic ambient | Early exit: "o modelo base mal ouviu o Friday de ana (nota abaixo de 0,3 em 12 de 12)". Correct: a chirp is not the word. |
| 3. same code, `verificador.quadros_positivos` replaced to take every frame of the labelled windows | Ran to the end: real `Extrator` (openWakeWord features), real `avaliar` (16 table rows), real `treinar`, real `pickle.dump`. `modelo_tmp` = 50550 bytes, sha256 `e41b5949eb5c...`. |

Attempt 3 is the verifier used for the values below (`FRIDAY_E2E_VERIFIER=<that file>`, not committed). It is a
verifier of synthetic data: its numbers say nothing about wake quality, only that the file made by the real code travels
the pipeline and keeps its hash.

## The trace, hop by hop

Canned night (40 h of room ambient): 3 TV events that fire up to 0.22, 0.26 and 0.28 (judge score -20, under the cut
-8.41, so no-word) and 4 calls that fire up to 0.4 (judge score -5, above the cut). By hand: no-word per hour is 3/40
= 0.075 at 0.2, 2/40 = 0.05 at 0.25, 0 from 0.3; calls woken 4/4 up to 0.4 so the brake is 0.4; `choose` rises from the
lowest threshold to the first at or under 0.03/h, 0.3, below the brake. The run printed exactly that.

| # | Hop | File:function (line) | Input | Output | Verdict |
|---|---|---|---|---|---|
| 1 | Learning makes the verifier | `treino_verificador.py:executar` (153), `treinar` (135); `verificador.py:finalizar` (184) | synthetic samples | `.verificador-friday-XXXX.pkl`, 50550 bytes, sha `e41b5949eb5c` | OK (by hand, see above) |
| 2 | Learning uploads the temp file | `friday_satelite.py:_treinar` (1249) -> `_agente` (1295) -> agent loopback `local.py:_json_route` (54) -> `wake_rates.py:upload` (35, satellite agent) | body `{word: friday, verifier: <tmp path>, model, voice_threshold: 0.6, previous: 0.5, words: [friday], device}`; the path must be directly inside the models folder (`_read`, 23) | VM answer `{"ok": true, "queued": true, "hours": 40.0, "min_hours": 34}` | OK |
| 3 | VM stores the slot | `wake_rates.py:add_routes.upload` (427), `queue_job` (294, server) | multipart `meta`, `model`, `verifier` | folder `<sat>__friday/` with `meta.json`, `model.onnx`, `verifier.pkl`; any old result deleted | OK |
| 4 | Learning installs the same bytes | `friday_satelite.py:_fim_do_treino` (1511), line 1516 `os.replace(modelo_tmp, verificador_de(palavra))`, then `mudancas_de_config` (palavras.py:58) | temp file | `friday_verificador.pkl`, same sha (`os.replace` renames, never copies or re-pickles); config `verificador` set | OK. Checked on purpose: a copy or re-pickle would change the bytes and the Pi would re-upload every morning forever |
| 5 | Night pass | `wake_rates.py:run_queued` (368), `rates` (107), `choose` (139), `_save` (198) | meta `{word: friday, words: [friday], previous: 0.5, voice_threshold: 0.6, device}`, model and verifier bytes equal to the upload; fires and judge scores | result file: hours 40.0; rates `0.2: 0.075, 0.25: 0.05, 0.3..0.7: 0.0`; woken `4,4,4,4,4,0,0,0` of 4 calls; proposal `{threshold: 0.3, rate: 0.0, reason: ceiling, braked: false, woken: 4, calls: 4}`; `verifier_sha256` `e41b5949eb5c`, equal to hop 1 | OK. Note: `rates` returns no `ok`; `run_job` adds `ok`, `judged`, `seconds`. The canned runner does the same, else the Pi would read "vm fora" |
| 6 | Morning gate | `friday_satelite.py:_limiar_diario_tique` (1440) -> `_limiar_diario_passo` (1372); `limiar_diario.py:na_janela` | 06:15 (first minute of the window, inclusive), maestro `parada`, no connection, no learning | step runs on a worker thread | OK |
| 7 | Morning asks the VM | `_agente` (1295) `/v1/local/wake_rates/result` -> `wake_rates.py:result` (69, satellite) -> VM `add_routes.result` (456), `result_of` (318) | `{word: friday}` | the stored result (200) | OK. VM saw exactly `POST /v1/training/wake_rates` then `GET /v1/training/wake_rates?word=friday` |
| 8 | Decision | `limiar_diario.py:decidir` (32), `palavras.verificador_em_uso`, `sha256_de` (15), `verificador.py:escolher_limiar` (132) | cfg `limiar_palavra 0.5`, automatic, verifier on; installed sha = result sha; proposal 0.3 | `{acao: aplicar, anterior: 0.5, novo: 0.3, taxa: 0.0}` | OK (after bug 1) |
| 9 | Apply on the loop | `_no_loop` (1355) -> `_aplicar_limiar_diario` (1423); `palavras.mudanca_de_limiar`, `cfgmod.validar_mudancas`, `cfgmod.gravar` (215), `ao_mudar_config` (2060) | `{limiar_palavra: 0.3}` | config file `limiar_palavra`: 0.5 -> 0.3; `self.cfg` replaced; the capture loop reads `cfg["limiar_palavra"]` on each pass (friday_satelite.py:2269), so the value is live | OK |
| 10 | Notice | `emissor.emitir("aviso", ...)` (1436) -> `capabilities.py:499` -> `notices.py:140` | | exactly one `{aviso: wake_threshold_changed, word: Friday, old: 0.5, new: 0.3, rate: 0.0}` | OK. Same fields and the same spoken word as the learning's own notice |
| 11 | Journal and day mark | `_limiar_diario_passo` registro, `_marcar_limiar_diario` (1337) | | line `{"limiar_diario": "friday", "acao": "aplicar", "novo": 0.3}`; state file `{friday: 2026-12-20}`; a second pass 30 min later does nothing and calls nothing | OK |

Other paths (all in the automated test):

| Path | Result |
|---|---|
| (a) empty results folder (a new VM, or a learning that ran before the upload existed) | Morning: VM answer 404 -> `{"ok": false, "error": "none"}` through the agent (HTTP 200, so urllib does not raise) -> `enviar`; slot queued with the installed bytes and `previous 0.5`; config untouched, no notice; next night measures, next morning applies 0.3. |
| (b) verifier replaced after the night | Result sha differs -> `enviar "outro verificador"`; the upload drops the old result and queues the new bytes; config untouched. |
| (c) `limiar_palavra_manual` | `nada: manual`, and the VM is not even asked (zero requests). |
| (d) two words in one morning | Main word applies; the extra word (no judge cut on the VM, `CUTS`) is uploaded, then measured as `not_judged` and never moves. They are decided apart. |
| (e) verifier switched off in the config | `nada: verificador desligado`, VM not asked (bug 1). |

## Bugs found

1. **A word whose verifier is switched off in the config still followed the night.** `limiar_diario.decidir` and the pass
   looked only at the file `verificador_de(word)`. With `verificador: null` (the documented way to switch the verifier
   off) the file stays on disk, the detector runs without it (`palavra_modelo.entrada_do_verificador` only counts words
   with a verifier in the config), but the night counts fires at the verifier entry 0.2 as if it filtered. Following
   that proposal would raise the false wakes of a detector that has no filter. Fix: `palavras.verificador_em_uso` and a
   `nada: verificador desligado` before the sha check; the pass does not ask the VM for such a word. Commit `b9337a2`.
   Tests: `test_limiar_diario.py::test_verificador_desligado_na_configuracao_nao_muda_nada`,
   `::test_verificador_da_extra_e_o_da_extra`, `test_palavras.py::test_verifier_switched_on_in_the_config`,
   `test_satelite_ligacao.py::TestLimiarDiario::test_verificador_desligado_nao_chama_a_vm_e_nao_muda`, and the e2e
   `test_a_disabled_verifier_is_neither_measured_nor_applied`. (Task 3's unit tests built configs without
   `verificador`; they now carry one, as a real config has after any learning.)
2. **An unreadable verifier file stopped the pass for the other words.** `sha256_de` caught only `FileNotFoundError`; a
   permission error (or a folder in its place) raised out of the whole pass, repeated every 30 min until 09:30, and
   words after it were never decided. Fix: any `OSError` counts as "no verifier" (nothing changes). Commit `338277d`.
   Test: `test_limiar_diario.py::TestJanelaESha::test_sha256_de_arquivo_ilegivel_conta_como_sem_verificador`.

The e2e itself found no bug on the wiring: the first full run passed before any fix, so the two bugs above came from
reading each function in full while tracing, not from a failing hop.

## Looked at and left alone

- The loopback route answers HTTP 200 with `{"ok": false, "error": "none"}` (does not raise), so path (a) really sends.
- `ao_mudar_config(novo, origem="config")` also emits a `config` event with the changed `limiar_palavra`. It does not
  set the manual mark (only the settings path in `capabilities.py:366` does), and the learning path does the same.
- `run_queued` and the Pi's marking of the day treat "same value" as resolved. If the night finishes after 06:15 (the
  judge can take hours; the night loop only starts at 01:00-05:59), the Pi reads the previous night's result for the
  same verifier, sees the same value and marks the day, so the late result waits one more day. Rare (usually minutes)
  and harmless (one day late), so not changed; `computed_at` is in the result if the owner wants a freshness rule.
- A satellite with no verifier file, or an extra word with no judge cut, never changes: by design.

## Not covered

- Real Docker containers (`wakeword-trainer:1` scoring and `friday-asr:1` judging): replaced by the canned scoring.
  The container-side files (`wake_rates_score.py`, `judge_fires.py`) are not exercised here.
- The Pi 3 timing: the sha256 of a 50 KB file, the worker thread and the 06:15 timer on the real board; the real
  `Extrator` run on the Pi.
- TLS pinning (`updater.http._ssl`), the OTA bearer check against the real `satellites.json`, the real systemd units.
- A real phone notice: the program's emit is captured; `capabilities.py` -> outbox -> Home Assistant push was read, not run.
- Real speech: hop 1 used synthetic chirps with the positives forced, so nothing here says how well a real verifier
  chooses a threshold.
