# Satellite capture fix — design (2026-12-01)

Cause (py-spy, MK2): the capture thread runs below real time (`captura_taxa` 0.926, `overrun!!!`), losing audio on both MKs.
88% of it is openWakeWord `AudioFeatures._streaming_features`; 39% is `list(self.raw_data_buffer)[-n-480:]` (utils.py:397),
which copies the 160 000-sample deque to use ~3 000. Upstream 0.6.0 and master have the same line; no fix coming.

Goals: zero overruns; `captura_taxa` >= 1.0 with margin; 300 s ambient files; identical wake-word scores.
Anti-goal: any change in what the detector decides (word-agnostic: friday and sexta_feira share the path).

## Step 1 — tail-slice patch (own code, library untouched)
New `satellite/program/oww_patch.py`: replaces `AudioFeatures._streaming_melspectrogram` with the same body but takes the
tail via `itertools.islice(reversed(deque), k)` reversed (O(k), no 160k copy). Applied once before the first `Model(...)`,
guarded by a library-version check (only `openwakeword==0.6.0`, the pinned one; any other version: skip + log, never crash).
Proof: VM, same ONNX, old vs patched on the guided ambient files: scores bit-identical; Pi: py-spy share of line 397 ~0,
core use ~100% -> ~60%.

## Step 2 — reader / inference split
- Reader thread (new): `cap.ler()` -> `taxa_captura.alimentar` -> `ambiente.alimentar` -> bounded `queue` (5 s = 62 frames of 80 ms, 1280 samples each).
  It never waits on inference, so arecord never overruns and the ambient file is complete.
- Inference thread (today's loop body): consumes the queue; keeps `recentes`, `contexto`, `gravando`, VAD, detectors as
  now (frame offsets in recordings stay exact because only this thread owns them).
- Queue full (inference > 5 s behind): drop the OLDEST queued frame for inference only, count it, expose
  `captura_descartes` in /status and the journal; ambient/audio stays whole. `palavra.reset()` after a drop, like the
  existing pulou path.
- CapturaDupla: `cap.conversa` (ch0) is set by `ler()`; keep a per-frame copy in the queue item so conversation audio
  matches its frame.
- EOFError in the reader: propagate to the process exit as today (systemd restarts); the first-read fallback to
  single-channel stays in the reader.
Multicore: ONNX `run()` and numpy release the GIL, so the two threads use two cores on the Pi 3 (4 cores). No ncpu change,
no processes, no free-threaded Python.

## Not doing
microWakeWord (retrain both words); ncpu>1 in openWakeWord (pool overhead on 80 ms chunks); upstream PR (optional, later).

## Proof (before alpha)
1. Unit tests: patched == original tail on random buffers; queue drop/count; ordering; EOF; ambient gets every frame.
2. VM: bit-identical scores old vs patched on guided_BCD windows.
3. MK2 live (alpha): 2 h with TV: zero `overrun`, `captura_taxa` >= 1.0, ambient files 9 600 044 bytes.
4. Then re-record guided B-E (Friday to shadow via Pi local port, restore after).

## Release
Satellite program change -> PR to master, alpha tag, notes via writing-friday-release-notes (patch bump, no breaking).
