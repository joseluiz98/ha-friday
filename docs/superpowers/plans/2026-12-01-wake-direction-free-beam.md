# Wake-word direction from the free-running beam — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the wake word, lock the XVF beam on the direction of the free-running beam (speech-energy gated) instead of the processed DoA, which stays parked on the previous lock.

**Architecture:** `doa.ler_continuo` reads the free beam on every poll and feeds the existing `doa_livre` buffer; `doa.Regra` decides from that buffer and remembers both decisions; the satellite logs one `wake_direction` line per word.

**Tech Stack:** Python 3.13, `unittest` (satellite program, `satellite/program/`).

**Spec:** `docs/superpowers/specs/2026-12-01-wake-direction-free-beam-design.md`

## Global Constraints

- Decision rule unchanged: `JANELA_DECISAO_S = 1.5`, `MIN_AMOSTRAS = 3`, `FRACAO_MIN = 0.7`, `TOLERANCIA_GRAUS = 30.0`, TV-sector retry unchanged.
- Free-beam sample = `AEC_AZIMUTH_VALUES[2]` when `AEC_SPENERGY_VALUES[2] > 0`, else `None` (no speech). Both read with `link.read_bounded`.
- `energia.atualizar`, `reaponta.alimentar` and `ao_ciclo` run only when `ativo()` is true, as today. `AUDIO_MGR_SELECTED_AZIMUTHS` keeps feeding `direcao` (the processed buffer) every poll.
- When the free beam has no decision: no lock, ring untouched (today's `lock_failed` path).
- Log line, one per word on XVF: `{"wake_direction": {"free_deg": <float|None>, "n_free": <int>, "n_free_2s": <int>, "n_polls": <int>, "processed_deg": <float|None>, "locked_deg": <float|None>, "read_failures": <int>}}`, degrees rounded to 1 decimal, `% 360`. `n_polls` = every poll in the 1.5 s window (speech or silence); `read_failures` = failed bounded USB reads since the previous logged word.
- Jabra path (no XVF, `doa_regra is None`) untouched.
- Code comments, test names and log keys in English; git messages in English. Run the whole satellite suite before each commit: `cd satellite/program && python3 -m unittest -q` → `OK`.
- Never write test temp files to `/tmp` outside `tempfile` cleanup (disk pitfall); this plan needs none.

## Review Focus

1. `read_bounded` returns `None` (USB busy) on a poll → the free buffer gets a `None` sample, the thread keeps running (Task 1 test).
2. `AEC_AZIMUTH_VALUES` shorter than 3 values → `None` sample, no `IndexError` (Task 1 test).
3. Processed buffer full and agreeing, free buffer with < 3 speech samples → no lock and no ring direction (Task 2 test).
4. Two-beam active → the bounded reads still happen once per poll, in the order `AEC_SPENERGY_VALUES`, `AEC_AZIMUTH_VALUES` (existing test keeps passing unchanged).
5. The 01/12 field case: processed parked at 359.7°, free at 178° → lock 178°, log carries both (Task 2 test).

---

### Task 1: Free beam read on every poll; `Regra` decides from it and remembers both

**Files:**
- Modify: `satellite/program/doa.py` (`Direcao`, `Regra.__init__`/`palavra`/`_palavra_dois_feixes`, `ler_continuo`)
- Test: `satellite/program/test_doa.py` (class `TestLerContinuoDoisFeixes`, new class `TestRegraFeixeLivre`)

**Interfaces:**
- Produces:
  - `Direcao.contar(agora: float, janela_s: float = JANELA_DECISAO_S) -> int` — speech samples (not `None`) in `[agora - janela_s, agora]`.
  - `Regra(direcao, trava, ligada, dois_feixes=..., tv=..., processada: Direcao | None = None)` — `direcao` is the buffer the word decides from (the free beam in production); `processada` is only read for the log.
  - `Regra.ultima_direcao: dict` — set on every `palavra()` call that reaches a decision attempt (not on `board_busy`, nor when the switch is off in single-beam mode): `{"free_deg": float|None, "n_free": int, "processed_deg": float|None}` (degrees `% 360`, rounded to 1 decimal; `processed_deg` is `None` when `processada` is `None` or undecided). Before the first call it is `{}`.
  - `ler_continuo(...)` signature unchanged.

- [ ] **Step 1: Write the failing tests** in `test_doa.py`

In `TestLerContinuoDoisFeixes`, replace `test_inactive_does_not_touch_the_bounded_reads` with:

```python
    def test_inactive_still_feeds_the_free_beam_but_not_the_two_beam_hooks(self):
        from detectores import EnergiaFeixes
        link, livre, en, re, ciclos = self.LinkLeitura(), doa.Direcao(), EnergiaFeixes(), doa.Reaponta(), []
        doa.ler_continuo(link, doa.Direcao(), self.Parar(2), relogio=lambda: 5.0, energia=en, reaponta=re,
                         ativo=lambda: False, ao_ciclo=ciclos.append, livre=livre)
        self.assertEqual(link.limitadas, ["AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"] * 2)
        self.assertEqual([a for _, a in livre._amostras], [0.3, 0.3])
        self.assertEqual(en.ultimas(), (None, None))  # a fresh EnergiaFeixes: never fed
        self.assertEqual(ciclos, [])
        self.assertEqual(len(re._polls), 0)

    def test_busy_or_short_free_beam_reads_become_silence(self):
        link, livre = self.LinkLeitura(), doa.Direcao()
        link.read_bounded = lambda nome: None
        doa.ler_continuo(link, doa.Direcao(), self.Parar(1), relogio=lambda: 5.0, ativo=lambda: False, livre=livre)
        link.read_bounded = lambda nome: [1.0, 1.0]  # fewer than 3 beams
        doa.ler_continuo(link, doa.Direcao(), self.Parar(1), relogio=lambda: 5.1, ativo=lambda: False, livre=livre)
        self.assertEqual([a for _, a in livre._amostras], [None, None])
```

New class:

```python
class TestRegraFeixeLivre(unittest.TestCase):
    class Trava:
        def __init__(self): self.travas = []
        def travar(self, theta, *a): self.travas.append(math.degrees(theta) % 360); return True

    def _buffers(self, livre_graus, proc_graus, n_livre=4):
        livre, proc = doa.Direcao(), doa.Direcao()
        for i in range(n_livre):
            livre.alimentar(10.0 - 0.2 * i, None if livre_graus is None else math.radians(livre_graus))
        for i in range(6):
            proc.alimentar(10.0 - 0.2 * i, math.radians(proc_graus))
        return livre, proc

    def test_word_locks_on_the_free_beam_not_the_parked_processed_one(self):
        livre, proc = self._buffers(178, 359.7)
        tr = self.Trava()
        r = doa.Regra(livre, tr, ligada=lambda: True, processada=proc)
        self.assertAlmostEqual(r.palavra(10.0), 178, delta=0.5)
        self.assertAlmostEqual(tr.travas[0], 178, delta=0.5)
        self.assertEqual(r.ultima_direcao["n_free"], 4)
        self.assertAlmostEqual(r.ultima_direcao["free_deg"], 178, delta=0.5)
        self.assertAlmostEqual(r.ultima_direcao["processed_deg"], 359.7, delta=0.5)

    def test_too_few_free_samples_means_no_lock_even_if_processed_agrees(self):
        livre, proc = self._buffers(178, 178, n_livre=2)
        tr = self.Trava()
        r = doa.Regra(livre, tr, ligada=lambda: True, processada=proc)
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(tr.travas, [])
        self.assertEqual(r.ultima_decisao, "lock_failed")
        self.assertEqual(r.ultima_direcao["n_free"], 2)
        self.assertIsNone(r.ultima_direcao["free_deg"])
        self.assertAlmostEqual(r.ultima_direcao["processed_deg"], 178, delta=0.5)

    def test_two_beam_word_also_records_both(self):
        livre, proc = self._buffers(120, 179.4)
        r = doa.Regra(livre, self.Trava(), ligada=lambda: True, dois_feixes=lambda: True, processada=proc)
        self.assertAlmostEqual(r.palavra(10.0), 120, delta=0.5)
        self.assertAlmostEqual(r.ultima_direcao["processed_deg"], 179.4, delta=0.5)

    def test_without_processed_buffer_the_log_has_none(self):
        livre, _ = self._buffers(178, 0)
        r = doa.Regra(livre, self.Trava(), ligada=lambda: True)
        r.palavra(10.0)
        self.assertIsNone(r.ultima_direcao["processed_deg"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd satellite/program && python3 -m unittest -q test_doa`
Expected: FAIL/ERROR (`processada` unexpected keyword; bounded reads not made while inactive).

- [ ] **Step 3: Implement in `doa.py`**

- `Direcao.contar(agora, janela_s=JANELA_DECISAO_S) -> int` as specified.
- `ler_continuo`: after feeding `direcao`, always do the two bounded reads (energy first, then azimuth), derive `az_livre`/`e_livre` as today, and feed `livre` (energy-gated) when `livre is not None`; then `if ativo is None or not ativo(): continue`; then `energia.atualizar`, `reaponta.alimentar`, `ao_ciclo` exactly as today. Update the docstring: the free beam is read on every poll (spec 2026-12-01).
- `Regra.__init__`: new keyword `processada=None`, stored; `self.ultima_direcao = {}`.
- A private helper that fills `ultima_direcao` from `self.direcao.decidir(agora)`, `self.direcao.contar(agora)` and `self.processada.decidir(agora)`; call it in `palavra()` right after the `board_busy` check — in the single-beam branch only after the `ligada()` check passes — and at the start of `_palavra_dois_feixes`. The lock decision itself keeps using `self.direcao` exactly as today (including the TV-sector retry).

- [ ] **Step 4: Run the whole suite**

Run: `cd satellite/program && python3 -m unittest -q`
Expected: `OK` (existing two-beam tests unchanged and passing).

- [ ] **Step 5: Commit**

```bash
git add satellite/program/doa.py satellite/program/test_doa.py
git commit -m "fix(satellite): read the free-running beam on every poll and decide the word from it"
```

---

### Task 2: The satellite wires the free beam into the word and logs both decisions

**Files:**
- Modify: `satellite/program/friday_satelite.py:106` (`Regra` construction), `_travar_na_palavra` (~line 425)
- Test: `satellite/program/test_satelite_ligacao.py` (helpers at ~1580 and ~1630, class `TestXvf3800Trava`)

**Interfaces:**
- Consumes: `doa.Regra(..., processada=...)`, `Regra.ultima_direcao` (Task 1).
- Produces: log line `{"wake_direction": {"free_deg", "n_free", "processed_deg", "locked_deg"}}` printed by `_travar_na_palavra` on every call where `doa_regra` exists and `ultima_direcao` is non-empty after `palavra()`; `locked_deg` = the returned degrees rounded to 1 decimal, or `None`.

- [ ] **Step 1: Update the test helpers and write the failing tests**

- In both helpers that pre-load a direction before the word (`_xvf_com_direcao` at ~1580 and the one at ~1630), feed `s.doa_livre` with the same samples (keep feeding `s.doa_dir` too).
- In `TestXvf3800Trava` add:

```python
    async def test_wake_word_locks_on_the_free_beam_when_the_processed_doa_is_parked(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (0.8, 0.6, 0.4, 0.2):
            s.doa_dir.alimentar(agora - dt, fs.math.radians(359.7))   # parked on the previous lock (01/12)
            s.doa_livre.alimentar(agora - dt, fs.math.radians(178))   # where the caller is
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        self.assertAlmostEqual(s.anel._dir_fixa, 178, delta=1)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertAlmostEqual(log["free_deg"], 178, delta=1)
        self.assertAlmostEqual(log["processed_deg"], 359.7, delta=1)
        self.assertAlmostEqual(log["locked_deg"], 178, delta=1)
        self.assertEqual(log["n_free"], 4)

    async def test_no_free_beam_speech_means_no_lock_and_no_ring_direction(self):
        s = self._novo_satelite_xvf()
        agora = fs.time.monotonic()
        for dt in (0.6, 0.4, 0.2):
            s.doa_dir.alimentar(agora - dt, fs.math.radians(45))
        self.link.escritas.clear()
        linhas = self._imprimindo(lambda: s._travar_na_palavra())
        self.assertNotIn(("AEC_FIXEDBEAMSONOFF", [1]), self.link.escritas)
        self.assertIsNone(s.anel._dir_fixa)
        log = next(l["wake_direction"] for l in linhas if "wake_direction" in l)
        self.assertEqual((log["n_free"], log["free_deg"], log["locked_deg"]), (0, None, None))
```

`_imprimindo` lives today in `TestDoisFeixesLigacao` (~line 1655). Move it unchanged to the base class `TestXvf3800` (~line 1529) so `TestXvf3800Trava` and `TestDoisFeixesLigacao` both inherit it.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd satellite/program && python3 -m unittest -q test_satelite_ligacao`
Expected: FAIL (ring follows the processed 359.7°; no `wake_direction` line).

- [ ] **Step 3: Implement in `friday_satelite.py`**

- Build `doa.Regra(self.doa_livre, self.doa_trava, ..., processada=self.doa_dir)` (rest unchanged).
- In `_travar_na_palavra`, after `palavra()`, print the `wake_direction` line (format in Global Constraints) with `flush=True` when `self.doa_regra.ultima_direcao` is non-empty.
- Update the comment on `self.doa_livre` (line ~98): it is now the wake-word source and the two-beam re-aim source.

- [ ] **Step 4: Run the whole suite**

Run: `cd satellite/program && python3 -m unittest -q`
Expected: `OK`.

- [ ] **Step 5: Commit**

```bash
git add satellite/program/friday_satelite.py satellite/program/test_satelite_ligacao.py
git commit -m "fix(satellite): lock the wake word on the free-running beam and log both directions"
```
