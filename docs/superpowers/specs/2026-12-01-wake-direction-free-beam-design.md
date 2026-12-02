# Wake-word direction from the free-running beam (01/12/2026)

Short design. Owner decisions are marked **(owner)**; the rest is the builder's call and can be overturned.

## Why

On the wake word the satellite picks a direction, locks the fixed beam on it (channel 1: recordings and the request)
and points the ring LED there. Today that direction comes from `AUDIO_MGR_SELECTED_AZIMUTHS[0]`
(`satellite/program/doa.py:3`, `:287`), which reports the azimuth of the *focused* beams. After a lock is released the
focused beams stay parked at the old angle until enough speech pulls them away, for minutes.

Evidence (MK2, research notes `2026-11-29-anchor-gate/beam-investigation.md`):
- live test 01/12, owner on the sofa (≈178°) and at the door (≈120°), 8 calls: the lock was wrong in 6 (it repeated
  the previous position, up to 12 min later); the free-running beam (`AEC_AZIMUTH_VALUES[2]` with
  `AEC_SPENERGY_VALUES[2] > 0`) was right in 8;
- replay of 107 historical locks (2 Hz telemetry): 61 locked on a beam already parked there; where both are readable,
  30–40% disagree with the free beam.

Effect: the request and the recording are taken from a beam pointed at where the previous caller was.

## Approaches

| | How | Trade-off |
|---|---|---|
| **A (owner, 01/12)** | Decide the wake direction from the free-running beam with speech energy, read on every poll | Right in 8/8 live; reuses the reads and buffer the two-beam re-aim already has. Risk: with the TV on, the free beam can point at the TV |
| B | Keep the processed DoA, drop samples equal to the last lock for a while | Patches the symptom; drops correct samples when the caller did not move |
| C | Free beam first, processed DoA as fallback | The fallback is the source that stays parked |

## Design

- **Read the free beam on every poll.** `ler_continuo` reads `AEC_AZIMUTH_VALUES` and `AEC_SPENERGY_VALUES`
  (`read_bounded`) on every cycle, not only while two-beam listening is active, and feeds `doa_livre` with
  `az[2]` when `e[2] > 0`, else "no speech". The reaim, energy and `ao_ciclo` hooks keep running only when two-beam is
  active, as today.
- **The word uses `doa_livre`.** `Regra` is built with `doa_livre` instead of `doa_dir`
  (`friday_satelite.py:106`). The decision rule is unchanged: last 1.5 s, at least 3 samples, 70% within 30°, and the
  TV-sector retry when a TV direction is stored. When the rule fails there is no lock (today's "lock_failed" path:
  channel 1 stays on auto-select), because a wrong lock is worse than none.
- **The processed DoA stays read**, for one purpose: the log. Each wake writes one line with both decisions
  (`{"wake_direction": {"free_deg", "n_free", "n_free_2s", "n_polls", "processed_deg", "locked_deg", "read_failures"}}`),
  so the alpha shows how often the free beam has too few samples and how often the two disagree. `n_polls` counts every
  poll in the 1.5 s window (speech or silence) and `read_failures` counts the failed bounded USB reads since the last
  word; n_polls well under ~12 per 1.5 s (polls run every 125 ms) or read_failures > 0 point to USB contention (lever 2),
  and n_polls normal with n_free < 3 points to thresholds (lever 1; `n_free_2s` shows the 2.0 s window).
- **Unchanged:** two-beam rules, re-aim, TV calibration, ring code (it receives the locked angle as today),
  `direcoes.ndjson` (it now records free-beam directions, which is what its consumers assume).
- **Both XVF satellites** (MK1 and MK2) get it; the Jabra path has no DoA and is untouched.

## Builder's calls

- Same thresholds as today. If the alpha log shows many "too few samples" at the word (2 Hz telemetry suggests the free
  beam has speech energy in few polls), the first lever is 2 samples or a 2.0 s window, one at a time, with the log as
  evidence.
- Poll cost: two bounded reads more per 125 ms cycle. If the USB link reports busy reads in the alpha, the free-beam
  reads move to every other cycle.

## Tests

- `test_doa.py`: `ler_continuo` feeds `livre` with energy-gated free azimuths even when `ativo()` is false; a stale
  processed azimuth with a fresh free azimuth locks on the free one; free beam with < 3 samples → no lock.
- `test_satelite_ligacao.py`: the wake word locks on the free-beam direction when `doa_dir` holds a parked angle
  (the 01/12 case: processed 360°, free 178° → lock 178°); the `wake_direction` log line carries both values.

## Live check (alpha, promotion gate)

On the MK2, TV off: sofa → door → sofa → door, ~1 min apart. Pass: the ring LED and the `locked_deg` follow the
caller each time (sofa ≈ 180°, door ≈ 120°), and no call locks on the previous position. Then 3 calls from the sofa
with the TV on: none locks in 90–120° while the caller is on the sofa. Then 3 whispered calls from the sofa with the TV on: report
where each one locked (the single-beam path has no TV exclusion; how it should behave is the owner's decision).

## Out of scope

Speaker identity (CAM++ profile), the TV direction setting, the two-beam frame classifier.
