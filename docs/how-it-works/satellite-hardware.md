# Satellite hardware (Raspberry Pi 3)

This page tells how the satellite program uses the processor of the Raspberry Pi 3, and what each change does.

Status: code on branches `perf/satellite-light-verifier` and `fix/satellite-memory-priority`, not released. Last change: 26/12/2026.
Hardware scope: the MK1 (Jabra) was measured. The MK2 (XMOS XVF3800) was not measured with this change.
Code: `satellite/program/feature_engine.py`, `satellite/program/palavra_modelo.py` (`criar`), `satellite/program/treino_verificador.py` (`Extrator`), `satellite/program/pcm_math.py`, `satellite/program/verifier_math.py`, `satellite/program/oww_light.py`.
Spec: none. The plan below holds the design.
Plan and all measurements: `docs/superpowers/plans/2026-12-26-pi3-hardware-use.md` (Findings section).

## Names

| Name | Meaning |
|---|---|
| Feature models | The two models of openWakeWord that turn each 80 ms of audio into features: `melspectrogram.tflite` and `embedding_model.tflite`. |
| LiteRT | The runtime of Google for `.tflite` models. The satellite uses the Python package `ai-edge-litert`. |
| onnx path | The first way: onnxruntime runs the same two models as `.onnx` files. It is the fallback. |
| Wake engine | The engine that runs the feature models: `litert` or `onnx`. |
| Verifier copy | The `.npz` file next to a verifier `.pkl`, with its four weight arrays. Named `.verifier-<hash>.npz`. The listening process reads it instead of the `.pkl`. |
| Stub module | An empty replacement of `openwakeword.custom_verifier_model`, so the listening process does not import scikit-learn (`oww_light.py`). |

## 1. Feature models in LiteRT

**Done.** The satellite runs the two feature models in LiteRT when a check passes. Otherwise it keeps the onnx path.

1. When the wake word is built, the program runs one fixed input through both engines. It compares the numbers that openWakeWord reads.
2. If the largest difference is 0.001 or less, both models run in LiteRT for the streaming shapes. Other shapes keep onnx.
3. If the check fails, or a LiteRT call fails later, the program keeps onnx for this model. It prints one line. The next build of the wake word runs the check again, so LiteRT can come back.

- The wake decision does not change. The check compares the numbers of the two feature models on one fixed input, and they must differ by 0.001 at most. The thresholds stay the same. On real clips from the MK1, the largest score difference was 0.000009.
- The program starts without `ai-edge-litert`. A missing library keeps the onnx path, with one line.

Measured on the MK1, 26/12/2026, one satellite, with no conversation open. One 80 ms frame, measured alone:

| Part | onnx | LiteRT |
|---|---|---|
| Embedding model | 34.4 ms | 18.6 ms |
| Mel spectrogram | 3.5 ms | 2.7 ms |
| Complete `predict`, two words | 42.5 ms | 25.6 ms (about 40% less) |

A second run on the MK1, with the program's own check, gave 42.2 ms against 25.3 ms for one frame. It used 17 clips (748 frames, 12 with an activation): largest difference 0.000009, no frame on another side.

Results were the same. 32 real clips from the MK1 (1408 frames, 11 clips with an activation): the largest score
difference was 0.000006. No frame changed side at 0.2 or 0.5.

These are bench measurements on one satellite. They are not from real use.

Limits:

- LiteRT adds 13 MB of private memory to each listening process (MK1: 122 MB before, 135 MB after). The onnx models stay loaded as the fallback.
- Not measured on the MK2, which runs two listening processes.
- Not measured during a conversation. The CPU use per thread in a conversation is not known.
- The image has the library only after it is built with this change.

Logs:

| Line | What it holds |
|---|---|
| `{"wake_engine": "litert"}` | Both feature models run in LiteRT. Printed each time the wake word is built. |
| `{"wake_engine": "onnx"}` | The onnx path runs. Printed each time the wake word is built. |
| `{"wake_engine": "onnx", "motivo": "..."}` | Why the LiteRT path stayed off, or went back to onnx. |

The voice learning writes its failure line to stderr, which the satellite program shows only when the learning fails. It does not write the `wake_engine` line on stdout.

## 2. Gain and level in numpy

**Done.** The satellite does four audio sums with numpy, not sample by sample. They are the gain of the listening beam, the gain of the end-of-speech detector and the noise floor of the room. The fourth is the level for the echo gate and the echo meter. The results are the same bytes. Without numpy, the test hosts run the same arithmetic in Python.

Measured on one satellite, one 80 ms frame, alone: the gain of the listening beam went from 2.8 ms to 0.12 ms. The noise floor went from 0.92 ms to 0.05 ms.

Limits:

- Proved on the MK1: 1147 chunks at 5 gains gave 0 different results in gain, level and noise floor, against the previous branch. The 139 tests of the four files pass there with numpy, none skipped.

## 3. The verifier without scikit-learn

**Done in the code.** The listening processes do not import scikit-learn. The verifier of each word is one logistic regression. The satellite reads its weights from a copy and computes the score with numpy.

1. The voice learning saves a copy of the final model in the models folder, next to its `.pkl`. The copy has the first 16 hex digits of the SHA-256 of the `.pkl` in its name.
2. When the server sends a verifier, the agent makes the copy before the `.pkl` is in place. A failure is one warning. The copy is then made later, as in step 3.
3. At start, the satellite reads the copy of each verifier. If there is no copy, or it does not read, the satellite converts the `.pkl` once. The conversion runs in its own process with `nice`, with a limit of 120 s.
4. If the conversion or the read fails, the satellite uses the `.pkl` with scikit-learn, as before. It prints `{"verificador_sem_copia": ...}`.
5. After each read, the satellite deletes the copies that have no `.pkl` in their folder. A hidden `.verificador-*.pkl` (a learning in progress) keeps its copy. It also deletes temporary copies older than one hour.

- The copy is made only from a pipeline of the voice learning: flatten, scaler, logistic regression, classes 0 and 1. Another pipeline is refused.
- The stub module replaces the openwakeword module before openwakeword loads. The listening processes never call the functions of the voice learning.
- A factory reset (level 2) deletes the verifier of every word. It also deletes their backup copies and temporary copies, and the copies that load them.
- The feature embeddings run one window at a time. The results are the same. The batch of 41 windows of 4 s kept about 26 MB in the onnx arena.

Measured on one MK1 satellite, 26/12/2026, with copies of both installed verifiers. Bench, not real use:

- Private memory of one listening process, LiteRT included: 124 MB before, 54 MB after. That is 70 MB less.
- Processor time of one start: 10.7 s before, 3.9 s after.
- The first start converts both verifiers. It takes about 20 s more. Later starts build in 1.8 s.
- Score difference between the pipeline and the copy: 0.0. Checked on 360 real frames of each verifier and on 4000 random inputs.

Limits:

- A verifier with no copy (after a failed conversion) is converted when the wake word is built. Without listening, that takes about 10 s.
- The first start after the update takes about 10 s more for each verifier.
- The stub covers only the listening processes. The voice learning still imports scikit-learn.
- Measured on the MK1 only. The MK2 has two listening processes and was not measured.

## 4. Memory priority

**Done in the code.** When memory runs out, the kernel stops the upload or the listening beam first. It stops the voice last.

1. The voice program starts with `OOMScoreAdjust=-500`. The kernel stops it last.
2. The satellite agent starts with 200. The upload of the recordings starts with 800, so the kernel stops it first.
3. The listening worker sets its own value to 300 and its nice value to +5.
4. The voice learning and the verifier `convert` command set 300 too. They start from the voice, which would give them -500.

- Child processes of the voice keep -500: `arecord`, `aplay`, the mixer and the status checks. The voice needs them.
- The music player (Sendspin), which the announcements start, also keeps -500. It was not changed.

Limits:

- No real lack of memory was provoked on a satellite. The order comes from the units and the code. The kernel's choice was not tested on a Pi.
- The upload unit no longer has `MemoryMax=150M`. That limit had no effect with this kernel.
- If the kernel stops a conversion for lack of memory, the voice process loads scikit-learn itself until it starts again.

## 5. Open items

1. **MK2 not measured.** The MK2 has two listening processes, so its gain is not known. A load test on the MK2 needs the owner's OK.
