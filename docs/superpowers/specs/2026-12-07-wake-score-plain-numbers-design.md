# Wake word scores as plain numbers (v0.4.14)

## Intent
On an XVF3800 satellite with a learned listening direction, every wake-word event kills the voice program
(`TypeError: Object of type float32 is not JSON serializable`), so no conversation opens (living-room satellite, since
07/12 14:22). Make the wake word work again and stop this class of error from coming back.

## Cause
`palavra.predict(x)` returns `numpy.float32` scores. They reach `Fusao`, then `_campos_feixe` (`peak_auto`, through
`_arred`, which keeps the type), then `registro_palavra.linha`, where `json.dumps` refuses them. The listening-beam
worker (`ouvinte.py`) already converts; the main capture loop never did. Introduced in v0.4.11. PR #77 fixed the same
raw score only where it had broken (the hourly summary). Tests passed because their fakes use Python floats.

## Approaches
- A: convert at the source. Fixes every consumer; a conversion forgotten later crashes the satellite again.
- B: A, plus the event record writer tolerates a non-plain number. **Chosen by the owner (07/12).**
- C: convert at each place of use. Rejected: it is what PR #77 did.

## Design
1. **Source:** a pure function in `detectores.py`, `notas_simples(pred) -> dict[str, float]`, applied to the result of
   `palavra.predict(x)` in the capture loop before anything reads it. One rule for every wake word.
2. **Safety net:** `registro_palavra.linha` serializes with `default=float`. Only this writer.

## Tests (each seen failing first)
A fake that behaves like `numpy.float32` (not a `float` subclass, `round` keeps the type, has `__float__`), as `_F32`
in `test_resumo_hora.py`. No numpy needed.
- `notas_simples` returns exact `float` values for every word. Asserted on the type, so the net cannot hide it.
- The capture loop passes the model output through `notas_simples` (source check, as in `test_satelite_ligacao.py`).
- Fused fake scores, through the beam fields, produce a readable event line.
- `linha` given a raw fake in `extra` still writes the number (the net alone).

## Non-goals
No change to thresholds, decisions, record format or the listening beam. No `default=float` elsewhere. The hourly
summary keeps its own conversion.

## Release
v0.4.14 with only this fix: manifest bump, `docs/release-notes/v0.4.14.md` naming v0.4.11 as the release that
introduced the defect, plus the warning already added to the v0.4.11 notes. v0.4.13 is not blocked from promotion
(owner, 07/12).

## Promotion gate
On the living-room satellite with **Listening beam** on: "Friday" and "Sexta-feira" each open a conversation, and the
satellite log shows no `erro_fatal`.
