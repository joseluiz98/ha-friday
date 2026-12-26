# Satellite hardware (Raspberry Pi 3)

This page tells how the satellite program uses the processor of the Raspberry Pi 3, and what each change does.

Status: code on branches `perf/satellite-pcm-numpy` (on top of `feat/litert-feature-models`) and `perf/satellite-cheap-checks`, not released. Last change: 26/12/2026.
Hardware scope: the MK1 (Jabra) was measured. The MK2 (XMOS XVF3800) was not measured with this change.
Code: `satellite/program/feature_engine.py`, `satellite/program/palavra_modelo.py` (`criar`), `satellite/program/treino_verificador.py` (`Extrator`), `satellite/program/pcm_math.py`, `satellite/program/netwatch_quick.py`, `satellite/program/netwatch.py`, `satellite/program/friday-netwatch.service`, `agents/satellite/friday_satellite_agent/hardware.py` (`NetworkFacts`).
Spec: none. The plan below holds the design.
Plan and all measurements: `docs/superpowers/plans/2026-12-26-pi3-hardware-use.md` (Findings section).

## Names

| Name | Meaning |
|---|---|
| Feature models | The two models of openWakeWord that turn each 80 ms of audio into features: `melspectrogram.tflite` and `embedding_model.tflite`. |
| LiteRT | The runtime of Google for `.tflite` models. The satellite uses the Python package `ai-edge-litert`. |
| onnx path | The first way: onnxruntime runs the same two models as `.onnx` files. It is the fallback. |
| Wake engine | The engine that runs the feature models: `litert` or `onnx`. |
| Quick check | `netwatch_quick.py`, started by the timer each minute. With all well, it runs one `nmcli`, one route read and one ping. |
| Full check | `netwatch.py`: three pings and the recovery ladder. The quick check starts it when something is not at rest. |
| Network facts | The network sensors of the satellite in Home Assistant: IP address, MAC address, Wi-Fi network and Wi-Fi signal. |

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

## 3. Network check every minute

**Done.** The timer starts the quick check each minute. The quick check starts the full check only when something is not at rest.

1. The quick check reads the state file of the network recovery. A state that is not at rest starts the full check at once.
2. The quick check runs three tests, the cheapest first: NetworkManager says `connected`; the default route has a gateway; one ping to the gateway answers.
3. If all three pass, the quick check prints nothing and stops. It does not write the state file.
4. Any doubt starts the full check: a missing or unreadable state file, a failing command, a timeout, or an unreadable boot id.

- Why nothing is written: a healthy full check writes only `last_check`. Nothing reads it while `failing_since` is null.
- The full check is unchanged: three pings, the recovery ladder and its JSON result line.

Measured on the MK1, 4 runs each, 26/12/2026: the full check used 0.76 s of processor time per check and 2.8 s in total. The quick check used 0.32 s and 0.3 s.

Before this change, the full check ran every minute on the MK2. It used 1.0 to 1.15 s of CPU per check (1.8% of the CPU, scan of 26/12/2026).

Logs, measured on the Pi: a quiet run leaves no line in the journal. A full check keeps its JSON line.

Limits:

- The MK2 was not measured with the quick check.

## 4. Network sensors read again only on change

**Done.** The agent reads the network sensors again only when they can have changed, and at least every 5 minutes.

1. The agent reads the route table and the local addresses of the Pi. It reads them each time it samples, every 30 s.
2. If both match the last reading and it is under 5 minutes old, the agent keeps the IP address, MAC address and Wi-Fi network.
3. The Wi-Fi signal is read each time. If the signal file has no usable level, the last `nmcli` level stands in.
4. If the route table or the addresses changed, or the cache is old, or no connection was found, the agent runs the `nmcli` calls again.

- A new DHCP address in the same subnet shows at the next sample. Only the local addresses change in that case.
- A reading with a missing key, or with a second device still connecting, is returned but not kept. The next sample reads again, so a missing value never keeps an old one.
- A Wi-Fi change ends with a reset of the cache. The next sample reads again, even when the address and the route are the same.

Limits:

- A change that shows neither in the route table nor in the local addresses reaches Home Assistant within 5 minutes.
- The `nmcli` saving of this cache is not measured.

## 5. Open items

1. **MK2 not measured.** The MK2 has two listening processes, so its gain is not known. A load test on the MK2 needs the owner's OK.
2. **`nmcli` saving of the network sensors: not measured.** The quick check CPU is measured (section 3). Branch `perf/satellite-cheap-checks`.
