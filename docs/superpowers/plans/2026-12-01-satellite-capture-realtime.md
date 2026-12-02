# Satellite capture real-time fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Steps use checkbox syntax.

**Goal:** the satellite capture thread never falls below real time (no arecord overruns), with identical wake-word scores.
**Architecture:** (1) monkeypatch one openWakeWord method to slice only the buffer tail; (2) a reader thread feeds a bounded queue consumed by the existing inference loop.
**Tech Stack:** Python 3 stdlib (threading, collections, itertools, importlib.metadata), numpy, unittest. Satellite program dir: `satellite/program/`.
**Spec:** `docs/superpowers/specs/2026-12-01-satellite-capture-realtime-design.md`

## Global Constraints
- Tests are `unittest`, run from `satellite/program`: `python3 -m unittest -q` (openwakeword is NOT installed on HAOS: inject fakes).
- openWakeWord stays pinned `0.6.0`; the patch applies only to that exact version, otherwise logs and skips, never raises.
- No behavior change to what the detector decides; comments in the file's existing style (Portuguese, dated 01/12).
- Nothing word-specific (friday and sexta_feira share this path).
- Do not touch `recentes`, `contexto`, `gravando` ownership: they stay in the inference loop.
- Commit per task on branch `fix/satellite-capture-realtime`; git messages in English.

## Review Focus
- Tail slice equals `list(buf)[-k:]` when `len(buf) < k`, `== k`, `> k`, and for an empty buffer.
- Reader EOF/exception reaches the inference side only after queued frames are drained, then re-raised once.
- Queue overflow drops the OLDEST frame, counts it, and flags the next `get()` so the model is reset.
- First-read fallback (xvf_dois fails -> single channel) still works, now inside the reader's `ler` closure.
- Ambient `OSError` handling (disable recording in memory only) still runs and never kills the reader.

### Task 1: oww_patch
**Files:** Create `satellite/program/oww_patch.py`, `satellite/program/test_oww_patch.py`; Modify `satellite/program/friday_satelite.py` (import + one call).
**Interfaces:** Produces `tail(buf, k) -> list` and `aplicar(classe=None, versao=None, avisar=print) -> bool`.
- [ ] Step 1: tests in `test_oww_patch.py`: `test_tail_igual_ao_corte_da_lista` (random deques of len 0, 5, k, k+1, 160000 vs `list(d)[-k:]` for k in 1, 480, 1280+480); `test_aplicar_troca_o_metodo_na_versao_certa` (fake class with `raw_data_buffer`, `melspectrogram_buffer` np.ones((76,32)), `_get_melspectrogram(self, x)` recording its arg, `melspectrogram_max_len`; after `aplicar(Fake, "0.6.0")` the method returns the same melspectrogram_buffer as the original body would, and the arg passed equals `list(buf)[-n-480:]`; also raises ValueError under 400 samples like the original); `test_aplicar_ignora_outra_versao` (returns False, method unchanged, `avisar` called once); `test_aplicar_nao_levanta_sem_a_biblioteca` (classe None and import fails -> False).
- [ ] Step 2: run, see fail.
- [ ] Step 3: implement `tail` with `itertools.islice(reversed(buf), k)` reversed back to a list; `aplicar` replaces `classe._streaming_melspectrogram` by a function with the SAME body as upstream 0.6.0 (`ValueError` under 400 samples, `np.vstack` of the tail's melspectrogram, trim to `melspectrogram_max_len`) but using `tail(self.raw_data_buffer, n_samples + 480)`. Default `classe` = `openwakeword.utils.AudioFeatures`, default `versao` = `importlib.metadata.version("openwakeword")`; wrap everything in try/except returning False + `avisar`.
- [ ] Step 4: in `friday_satelite.py` add `import oww_patch` and call `oww_patch.aplicar(avisar=aviso)` at the top of `captura()` after `aviso` is defined and before the first `palavra_modelo.criar`; print `{"oww_patch": true|false}` as JSON like neighbors.
- [ ] Step 5: full `python3 -m unittest -q` in `satellite/program` passes; commit `fix(satellite): slice only the audio tail in openWakeWord streaming melspectrogram`.

### Task 2: reader/inference split
**Files:** Create `satellite/program/leitor_fila.py`, `satellite/program/test_leitor_fila.py`; Modify `satellite/program/friday_satelite.py` (`captura()` and the `/status` fields near `captura_taxa`).
**Interfaces:** Produces `class LeitorFila(ler, ao_ler, maxlen=62)  # 62 frames of 80 ms = 5 s` with `iniciar()`, `get(timeout=None) -> (pcm: bytes, descartou: bool)` and `.descartes: int`. `ler()` returns bytes (may raise); `ao_ler(pcm)` runs in the reader thread for every frame (taxa + ambient).
- [ ] Step 1: tests (fake `ler` fed from a list): order preserved; `ao_ler` sees every frame even when the consumer is slow; overflow past `maxlen` drops oldest, `descartes` counts, next `get` returns `descartou=True` once then False; exception from `ler` is re-raised by `get` only after queued frames are drained, and again on later calls; `get(timeout)` raises `queue.Empty`-like `TimeoutError` when nothing arrives; an exception inside `ao_ler` does not kill the reader (frame still queued).
- [ ] Step 2: run, see fail.
- [ ] Step 3: implement `LeitorFila` with `threading.Condition` and a `collections.deque`; daemon reader thread.
- [ ] Step 4: in `captura()` build the `ler` closure (today's `cap.ler()` with the first-read `xvf_dois` fallback, using `nonlocal cap`) and `ao_ler` (today's `taxa_captura.alimentar(len(pcm)//2, time.monotonic())` and the `self.ambiente.alimentar(...)` try/except OSError block, verbatim); replace the loop's read block and those two pieces with `pcm, descartou = leitor.get()`; when `descartou`, call `palavra.reset()`; keep `recentes`/`contexto` appends, everything after unchanged. Add `self.descartes_captura = 0` in `__init__`, update it from `leitor.descartes` each frame, and add `captura_descartes=self.descartes_captura` next to `captura_taxa` in the `/status` payload. Adjust existing source-inspection tests only if they break for a reason that is this change.
- [ ] Step 5: full `python3 -m unittest -q` passes; commit `fix(satellite): read the microphone in its own thread so capture never falls behind real time`.
