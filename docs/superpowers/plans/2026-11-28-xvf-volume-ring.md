# XVF3800 Ring Volume Feedback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Model split (owner's standing rule, 28/11): implementers **Haiku**, task-group reviewers **Sonnet**, final whole-branch review **Opus**; always pass `model` explicitly. Tasks 1-3 are written for Haiku: the code below is exact. Copy it; do not redesign. If a step does not behave as written, report BLOCKED with the output instead of improvising.

**Goal:** The XVF3800 ring shows a temporary 10-level blue arc whenever the satellite volume changes.

**Architecture:** Pure helpers and a bar overlay in `ring.py` (`Xvf3800Ring` only); `ControleVolume` gets an optional `ao_mudar(pct)` callback fired from `definir`; the satellite wires it to `anel.mostrar_volume`.

**Tech Stack:** Python 3 stdlib, `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-28-xvf-volume-ring-design.md`

## Global Constraints

- Worktree `/config/dev/ha-friday-wt-finevol`, branch `feat/fine-volume` (PR #64). One commit per task, never push. Git in English; commit messages end with the two attribution lines given in the dispatch.
- Never read or print `satellites.json`, tokens, `local.env`, `secrets.yaml` or a Pi's `config.json`. Do not run `ssh`, `deploy.sh`, `ha`, or anything that touches the house or a satellite. Tasks only edit files and run tests.
- Program tests: `cd satellite/program && python3 -m unittest -q <modules>` (full program suite ~90 s). Repo tests: `FRIDAY_TEST_DIR=ha-friday-wt-finevol bash scripts/test.sh <paths>`.
- LED frames use raw indices 0-11 (no `LED_OFFSET`), like the mute frame. The bar is LEDs 1..n (n = 1-10).
- Jabra behavior must not change: no edit to `JabraRing`, `NullRing` or `hardware.py`.
- Code comments in the files are Portuguese like their neighbors; identifiers as written below.

## Review Focus

1. An alarm, update, error or setup light is never replaced by the bar (Task 2 `test_blocked_bases_draw_no_bar`).
2. Think spin and DND pulse resume after the bar (Task 2 `test_think_spin_resumes_after_the_bar`).
3. A ring failure never breaks a volume change (Task 3 `test_a_failing_callback_never_breaks_the_volume`).
4. The alarm ramp never fires the bar every step (Task 3 `test_alarm_ramp_and_alert_do_not_fire_the_callback`).
5. Mute and raw preview coexist with the bar (Task 2 `test_bar_over_mute_returns_to_mute`, `test_preview_wins_over_the_bar`).

---

### Task 1: Pure helpers in `ring.py`

**Files:**
- Modify: `satellite/program/ring.py` (insert after the `quadro_giro` function, before `class RingState`)
- Test: `satellite/program/test_ring.py` (append a class at the end of the file, before any `if __name__` block)

**Interfaces:**
- Produces: `ring.VOLUME_BAR_S = 1.5`, `ring.VOLUME_NIVEIS = 10`, `ring.COR_BARRA_VOLUME`, `ring.BARRA_BLOQUEADA`, `ring.niveis_de_pct(pct) -> int`, `ring.quadro_volume(n) -> list` (12 ints).

- [ ] **Step 1: Write the failing test.** Append to `test_ring.py`:

```python
class TestBarraVolumePura(unittest.TestCase):
    def test_levels_are_ceil_of_percent_over_ten_and_never_zero(self):
        casos = {0: 1, 1: 1, 9: 1, 10: 1, 11: 2, 18: 2, 20: 2, 21: 3, 27: 3, 36: 4, 45: 5, 55: 6, 64: 7, 73: 8, 82: 9,
                 91: 10, 100: 10}
        for pct, n in casos.items():
            self.assertEqual(ring.niveis_de_pct(pct), n, pct)

    def test_spoken_scale_equals_the_bar(self):  # the grid percents of the spoken scale 1-10
        grade = [9, 18, 27, 36, 45, 55, 64, 73, 82, 100]
        self.assertEqual([ring.niveis_de_pct(p) for p in grade], list(range(1, 11)))

    def test_frame_lights_leds_one_to_n_and_leaves_the_bottom_gap(self):
        b = ring.COR_BARRA_VOLUME
        self.assertEqual(ring.quadro_volume(3), [0, b, b, b] + [0] * 8)
        self.assertEqual(ring.quadro_volume(10), [0] + [b] * 10 + [0])
        self.assertEqual(len(ring.quadro_volume(1)), 12)

    def test_frame_clamps_out_of_range_levels(self):
        self.assertEqual(ring.quadro_volume(0), ring.quadro_volume(1))
        self.assertEqual(ring.quadro_volume(99), ring.quadro_volume(10))
```

- [ ] **Step 2: Run to verify it fails.** Run: `cd satellite/program && python3 -m unittest -q test_ring.TestBarraVolumePura`. Expected: FAIL/ERROR with `AttributeError: module 'ring' has no attribute 'niveis_de_pct'`.

- [ ] **Step 3: Implement.** Insert in `ring.py` after `quadro_giro` (before `class RingState`):

```python
# 28/11 (spec 2026-11-28-xvf-volume-ring): barra de volume do XVF3800, 10 níveis nos LEDs 1..10 (abertura embaixo: 11 e 0)
VOLUME_BAR_S = 1.5
VOLUME_NIVEIS = 10
COR_BARRA_VOLUME = COR_GIRO_BASE  # o azul da resposta
BARRA_BLOQUEADA = ("alarm", "updating", "error", "setup")  # luzes que a barra nunca cobre


def niveis_de_pct(pct) -> int:
    """LEDs da barra: ⌈pct/10⌉ de 1 a 10 (o volume nunca é mudo, então nunca zero)."""
    return max(1, min(VOLUME_NIVEIS, -(-int(pct) // 10)))


def quadro_volume(n: int) -> list:
    q = [0] * 12
    for i in range(1, max(1, min(VOLUME_NIVEIS, int(n))) + 1):
        q[i] = COR_BARRA_VOLUME
    return q
```

- [ ] **Step 4: Run to verify it passes.** Same command. Expected: 4 tests OK.

- [ ] **Step 5: Commit.**

```bash
git add satellite/program/ring.py satellite/program/test_ring.py
git commit -m "feat(satellite): ring volume bar helpers (10 levels)"
```

---

### Task 2: Bar overlay in `Xvf3800Ring`

**Files:**
- Modify: `satellite/program/ring.py` (`_Composto`, `Xvf3800Ring.__init__`, new methods, `_draw`, `close`)
- Test: `satellite/program/test_ring.py` (append)

**Interfaces:**
- Consumes: Task 1 names.
- Produces: `_Composto.mostrar_volume(pct) -> None` (no-op), `Xvf3800Ring.mostrar_volume(pct)`, `Xvf3800Ring._fim_barra(meu=None)`.

- [ ] **Step 1: Write the failing tests.** Append to `test_ring.py`:

```python
class TestBarraVolumeXvf(unittest.TestCase):
    def setUp(self):
        for nome, valor in (("LED_OFFSET", 0), ("MUTE_LEDS", (0,))):
            p = mock.patch.object(ring, nome, valor); p.start(); self.addCleanup(p.stop)
        self.t = Falso()
        self.timers = []
        self.r = ring.Xvf3800Ring(self.t, timer_factory=lambda a, f: TimerFalso(a, f, self.timers))

    def quadro(self, pct):
        return [W("LED_RING_COLOR", *ring.quadro_volume(ring.niveis_de_pct(pct))), W("LED_EFFECT", 5)]

    def test_bar_is_drawn_and_a_1_5_s_timer_is_armed(self):
        self.r.show("off")
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, self.quadro(45))
        self.assertEqual(self.timers[-1].atraso, ring.VOLUME_BAR_S)

    def test_bar_expiry_returns_to_the_base_light(self):
        self.r.show_maestro("listen")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.timers[-1].fn()
        self.assertEqual(self.t.chamadas, [W("LED_DOA_COLOR", 0x000010, 0x0000FF), W("LED_EFFECT", 4)])

    def test_a_new_change_renews_the_timer_and_redraws(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        primeiro = self.timers[-1]
        self.t.chamadas.clear()
        self.r.mostrar_volume(82)
        self.assertTrue(primeiro.cancelado)
        self.assertEqual(self.t.chamadas, self.quadro(82))
        self.t.chamadas.clear()
        primeiro.fn()  # a stale timer does nothing
        self.assertEqual(self.t.chamadas, [])

    def test_the_same_level_is_not_rewritten_but_the_timer_is_renewed(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.r.mostrar_volume(41)  # 41-50 -> 5 LEDs
        self.assertEqual(self.t.chamadas, [])
        self.assertTrue(self.timers[-2].cancelado)

    def test_blocked_bases_draw_no_bar(self):
        for estado in ("alarm", "updating", "error", "setup"):
            r = ring.Xvf3800Ring(Falso(), timer_factory=lambda a, f: TimerFalso(a, f, []))
            r.show(estado)
            r._t.chamadas.clear()
            r.mostrar_volume(45)
            self.assertEqual(r._t.chamadas, [], estado)

    def test_nothing_is_drawn_before_the_first_show(self):
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, [])
        self.assertEqual(self.timers, [])

    def test_think_spin_resumes_after_the_bar(self):
        self.r.show_maestro("think")
        giro = self.timers[-1]
        self.r.mostrar_volume(45)
        self.assertTrue(giro.cancelado)
        self.t.chamadas.clear()
        self.timers[-1].fn()  # the bar timer
        self.assertEqual(self.t.chamadas, [W("LED_RING_COLOR", *ring.quadro_giro(0)), W("LED_EFFECT", 5)])
        self.assertEqual(self.timers[-1].atraso, ring.GIRO_PASSO_S)

    def test_bar_over_mute_returns_to_mute(self):
        self.r.show("off")
        self.r.set_muted(True)
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, self.quadro(45))
        self.t.chamadas.clear()
        self.timers[-1].fn()
        self.assertEqual(self.t.chamadas[0], W("LED_RING_COLOR", 0xFF0000, *[0] * 11))

    def test_preview_wins_over_the_bar(self):
        self.r.show("off")
        self.r.preview("speak")
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, [])

    def test_a_base_change_during_the_bar_keeps_the_bar(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.r.show_maestro("listen")
        self.assertEqual(self.t.chamadas, [])  # same bar frame, not rewritten

    def test_close_cancels_the_bar_timer(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        barra = self.timers[-1]
        self.r.close()
        self.assertTrue(barra.cancelado)

    def test_jabra_and_null_ring_ignore_the_bar(self):
        j = Jabra()
        jr = ring.JabraRing(j)
        jr.show("off")
        antes = list(j.nomes)
        jr.mostrar_volume(45)
        self.assertEqual(j.nomes, antes)
        ring.NullRing().mostrar_volume(45)  # must not raise
```

- [ ] **Step 2: Run to verify it fails.** `cd satellite/program && python3 -m unittest -q test_ring.TestBarraVolumeXvf`. Expected: failures/errors with `AttributeError: ... 'mostrar_volume'`.

- [ ] **Step 3: Implement** in `ring.py`:

  a. In `_Composto`, after the `set_pending` method add:

```python
    def mostrar_volume(self, pct) -> None:
        """Barra de volume momentânea (28/11): só o XVF3800 desenha. O anel do Jabra é do firmware (um LED por posição)."""
        pass
```

  b. In `Xvf3800Ring.__init__`, after the line `self._giro_i = 0` add:

```python
        self._timer_vol = None   # fim da barra de volume
        self._vol_n = None       # LEDs da barra ativa (None = sem barra)
```

  c. In `Xvf3800Ring`, immediately before the comment line `# ---- desenho`, add:

```python
    # ---- barra de volume (28/11)
    def mostrar_volume(self, pct):
        with self._trava:
            if not self._iniciado:
                return  # nada desenha antes do primeiro show
            if self._timer_vol is not None:
                self._timer_vol.cancel()
            self._vol_n = niveis_de_pct(pct)
            self._timer_vol = self._agendar_proprio(VOLUME_BAR_S, self._fim_barra, "_timer_vol")
            self._redesenhar()

    def _fim_barra(self, meu=None):
        with self._trava:
            if meu is not None and meu is not self._timer_vol:
                return
            self._timer_vol = None
            self._vol_n = None
            self._redesenhar()

```

  d. At the very top of `Xvf3800Ring._draw(self, base, mudo, direction)` (before `if mudo:`) add:

```python
        if self._vol_n is not None and self._cru is None and base not in BARRA_BLOQUEADA:
            self._parar_animacoes()
            chave = ("volume", self._vol_n)
            if chave != self._ultimo:
                self._aplicar(chave, [("LED_RING_COLOR", quadro_volume(self._vol_n)), ("LED_EFFECT", [5])])
            return
```

  e. In `Xvf3800Ring.close`, right after `self._fim_do_erro()` inside the `with self._trava:` block add:

```python
            if self._timer_vol is not None:
                self._timer_vol.cancel()
                self._timer_vol = None
            self._vol_n = None
```

- [ ] **Step 4: Run to verify it passes.** `cd satellite/program && python3 -m unittest -q test_ring test_xvf_link`. Expected: all OK (new class passes; no existing ring test changes).

- [ ] **Step 5: Commit.**

```bash
git add satellite/program/ring.py satellite/program/test_ring.py
git commit -m "feat(satellite): XVF3800 ring shows a volume bar for 1.5 s"
```

---

### Task 3: Fire the bar from every volume change

**Files:**
- Modify: `satellite/program/volume.py` (`ControleVolume.__init__`, `definir`), `satellite/program/friday_satelite.py` (line ~160 constructor call; new method after `_gravar_volume`)
- Test: `satellite/program/test_volume.py`, `satellite/program/test_satelite_ligacao.py` (append)

**Interfaces:**
- Consumes: `Anel.mostrar_volume(pct)` from Task 2 (every ring driver has it).
- Produces: `ControleVolume(mixer, gravar, pct_inicial, alertas_numero=6, ao_mudar=None)`; `Satelite._barra_volume(pct)`.

- [ ] **Step 1: Write the failing tests.**

Append to `test_volume.py` (before any `if __name__` block):

```python
class TestAvisoDeMudanca(unittest.TestCase):
    def novo(self, **kw):
        self.avisos = []
        f = Falso()
        c = v.ControleVolume(mixer_falso(f.escritas), f.gravados.append, e.grade(4), 6,
                             ao_mudar=self.avisos.append, **kw)
        return c

    def test_definir_and_passo_fire_the_callback_with_the_new_percent(self):
        c = self.novo()
        c.definir(55)
        self.assertEqual(self.avisos, [55])
        novo = c.passo(+1)
        self.assertEqual(self.avisos, [55, novo])

    def test_alarm_ramp_and_alert_do_not_fire_the_callback(self):
        c = self.novo()
        c.entrar_alerta(rampa_s=10, agora=0.0)
        c.tique(5.0)
        c.tique(10.0)
        c.sair_alerta()
        self.assertEqual(self.avisos, [])

    def test_a_failing_callback_never_breaks_the_volume(self):
        f = Falso()

        def quebra(pct):
            raise RuntimeError("anel")
        c = v.ControleVolume(mixer_falso(f.escritas), f.gravados.append, e.grade(4), 6, ao_mudar=quebra)
        self.assertEqual(c.definir(55), 55)
        self.assertEqual(c.normal, 55)

    def test_no_callback_is_the_old_behavior(self):
        f = Falso()
        c = v.ControleVolume(mixer_falso(f.escritas), f.gravados.append, e.grade(4), 6)
        self.assertEqual(c.definir(55), 55)
```

Append to `test_satelite_ligacao.py` inside `class TestComandos(Base):` (after the existing test `test_mudanca_de_volume_pela_voz_emite_config_com_origem_voz`):

```python
    async def test_volume_change_shows_the_ring_bar(self):  # spec 2026-11-28
        vistos = []
        self.s.anel = types.SimpleNamespace(mostrar_volume=vistos.append, show_maestro=lambda *a, **k: None)
        self.s.emissor = EmissorFalso()
        self.s._de_fora("comando", {"evento": "comando", "id": "c9", "acao": "volume", "numero": 7})
        self.assertEqual(vistos, [64])
```

- [ ] **Step 2: Run to verify they fail.** `cd satellite/program && python3 -m unittest -q test_volume.TestAvisoDeMudanca test_satelite_ligacao.TestComandos.test_volume_change_shows_the_ring_bar`. Expected: `TypeError: ... unexpected keyword argument 'ao_mudar'` and a failing wiring test.

- [ ] **Step 3: Implement.**

  a. `volume.py`: change the signature to `def __init__(self, mixer, gravar, pct_inicial, alertas_numero=6, ao_mudar=None):` and add after the `self._rampa = None ...` line in `__init__`:

```python
        self._ao_mudar = ao_mudar  # fn(pct): aviso visual de uma mudança pedida (voz, HA, MA); nunca na rampa nem no alerta
```

  b. `volume.py`, `definir`: replace the last two lines
```python
        self._mudou_normal(pct, agora)
        return pct
```
  with
```python
        self._mudou_normal(pct, agora)
        if self._ao_mudar is not None:
            try:
                self._ao_mudar(pct)
            except Exception:  # noqa: BLE001 - a luz nunca atrapalha o volume
                pass
        return pct
```

  c. `friday_satelite.py`: change the constructor call to `self.volume = vol.ControleVolume(self.mixer_fino, self._gravar_volume, inicial, self.cfg["volume_alertas"], ao_mudar=self._barra_volume)`, and add this method directly before `def _gravar_volume(self, pct):`:

```python
    def _barra_volume(self, pct):
        """28/11: a barra do anel (só o XVF3800 desenha) a cada mudança de volume pedida."""
        self.anel.mostrar_volume(pct)

```

- [ ] **Step 4: Run to verify they pass.** `cd satellite/program && python3 -m unittest -q test_volume test_comandos test_satelite_ligacao test_ring`. Expected: all OK. Then the full program suite: `cd satellite/program && python3 -m unittest -q 2>&1 | tail -4`. Expected: OK, with 10 skipped (baseline 1211 + new tests).

- [ ] **Step 5: Commit.**

```bash
git add satellite/program/volume.py satellite/program/friday_satelite.py satellite/program/test_volume.py satellite/program/test_satelite_ligacao.py
git commit -m "feat(satellite): every volume change shows the ring bar"
```

---

### Task 4: Release notes and PR text

**Files:**
- Modify: `docs/release-notes/v0.4.8.md`

- [ ] **Step 1: Edit the notes.** Make exactly these edits:
  1. Intro bullet list: after the line `- The XVF3800 satellite uses its own 1 dB steps.` add `- The XVF3800 ring shows the volume for a moment whenever it changes.`
  2. Under "Fine volume.", replace the sub-bullet `  - Voice ("volume 7", "louder") and the Jabra buttons work as before. The Jabra ring still shows steps.` with these two lines:
     - `  - Voice ("volume 7", "louder") and the Jabra buttons work as before. The Jabra ring still shows steps.`
     - `  - **XVF3800 ring feedback.** Every volume change (voice, Home Assistant, Music Assistant) shows a blue arc of 1 to 10 LEDs for 1.5 s: the percent divided by 10, rounded up, so "volume 7" lights 7. It never covers an alarm, an update, an error or the setup light. (#64)`
  3. Under "Satellite program:" add the sub-bullet `  - The XVF3800 ring volume arc, fired from the same percent that sets the sound. (#64)`
  4. Under "Known limits" add `- The ring arc was checked in tests only; the XVF3800 satellite shows it for the first time on promotion.`
  5. In the Promotion gate, after the item `- [ ] "Volume 7", "mais baixo" and (office) the Jabra buttons move the slider; ...` add `- [ ] On the Jabra satellite the ring behaves exactly as before: no blue arc, the same step LEDs on the buttons and on voice.`
  6. At the end of the gate list (after the `music_relaxed` item) add:
```
- After promotion (stable satellites only):
  - [ ] On the XVF3800 satellite, "volume 3", "volume 7" and a slider drag each show a blue arc of that many LEDs for 1.5 s, then the previous light returns; during a timer alarm no arc appears.
```
- [ ] **Step 2: Verify.** Run `git diff --stat` (only `docs/release-notes/v0.4.8.md`) and `grep -c "XVF3800 ring" docs/release-notes/v0.4.8.md` (expect 2 or more).
- [ ] **Step 3: Commit.**

```bash
git add docs/release-notes/v0.4.8.md
git commit -m "docs(release): XVF3800 volume ring in v0.4.8 notes"
```
