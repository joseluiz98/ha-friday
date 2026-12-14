# Wake Score Plain Numbers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** A wake word opens a conversation again on a satellite with the listening beam on.

**Architecture:** Convert the model scores to `float` where they leave the model; the event record writer also accepts a non-plain number.

**Tech Stack:** Python, `unittest`, no numpy in tests.

**Spec:** `docs/superpowers/specs/2026-12-07-wake-score-plain-numbers-design.md`

## Global Constraints
- Same rule for every wake word. No change to thresholds, decisions, record format or listening beam.
- `default=float` only in `registro_palavra.linha`.
- Version 0.4.14.

## Review Focus
- The model returns no score for a word (empty dict): stays empty, no error.
- A record value that is not a number at all still raises (the net must not swallow it).

### Task 1: plain scores and tolerant event line
**Files:** Modify `satellite/program/{detectores,registro_palavra,friday_satelite}.py`; Test `satellite/program/{test_detectores,test_registro_palavra,test_satelite_ligacao}.py`
**Interfaces:** Produces `detectores.notas_simples(pred) -> dict[str, float]`.

- [ ] Failing tests: `notas_simples` yields `type(v) is float`, `{}` for `{}`; `linha(extra={"peak_auto": fake})` writes the number and `extra={"x": object()}` raises `TypeError`; `captura` contains `pred = notas_simples(palavra.predict(x))`; fused fake scores through `_campos_feixe` and `linha` give a readable line.
- [ ] Run `python3 -m unittest -q test_detectores test_registro_palavra test_satelite_ligacao`: FAIL
- [ ] Implement the function, the one-line wrap in `captura`, `default=float` in `linha`
- [ ] Run the satellite suite: OK. Commit.

### Task 2: release 0.4.14
**Files:** `custom_components/friday/manifest.json`, `docs/release-notes/v0.4.14.md`, `docs/release-notes/v0.4.11.md` (warning already written)
- [ ] Manifest 0.4.14, notes per the release-notes skill, `scripts/test-all.sh` ALL GREEN, Opus review, push, PR ready.
