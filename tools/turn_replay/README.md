# Turn replay

Recorded audio through the real turn code: the Pi's end-of-speech VAD as shipped (Silero 6.2, `end_vad.py`), its
`DetectorFala` in protocol mode and `ProtocoloTurnos`, and the VM's `TurnArbiter` with the real `TurnModel` (LiveKit
v1-mini). Acceptance 1 of the spec `docs/superpowers/specs/2026-12-14-turn-arbiter-voice-identity-design.md`; the
module docstring of `replay.py` says exactly what is and is not simulated.

Household audio never enters the repo. Run on the VM inside a throwaway image built from this branch, with the data
mounted read-only and the outputs in a scratch folder deleted afterwards:

```sh
IMG=friday-turnreplay:tmp          # built from server/image (+ voice_gateway/requirements.lock), never the production tag
docker run --rm --entrypoint /opt/pc/bin/python -v $HOME/<checkout>:/w:ro -v <data>:/d:ro -v <scratch>:/o \
  -v <silero_vad_v6.2.onnx>:/m/silero.onnx:ro $IMG /w/tools/turn_replay/replay.py \
  --set dialogues --data /d --silero /m/silero.onnx --out /o/dialogues.json
```

Sets: `dialogues` (the 40 dialogues of 11/12), `friday_pause` and `short_commands` (clips cut from the living-room
ambient recordings with `--set cut`, labelled from word times with `--set label`), `guided_tv` (the 04/12 guided
sessions). `--mode today` replays the previous release's detector (openWakeWord's VAD, 0.8 s pause) for comparisons;
`--grace` sweeps `grace_s`.

Output: one JSON with a summary (cases, split cases, cuts, `grace_empty`, median and p90 end delay, end sources) and
one row per case (its ends with source, model probability and call time). A split is an end whose pause began inside
the request; the delay is from the request's last word to the end that closed it.

Tests (synthetic audio only): `tests/tools/test_turn_replay.py`.
