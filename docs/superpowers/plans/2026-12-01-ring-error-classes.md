# Ring Error Classes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The two satellites show errors on the same triggers and for the same time; only the drawing differs per board.

**Architecture:** Timing and state live in `RingState`/`_Composto` (`satellite/program/ring.py`): a transient error with
one shared timer, and persistent faults with no timer. Drivers only render. The agent's `ServerWatch` re-sends a named
`server_down` condition. The Jabra's "no writes while button-muted" constraint moves from the maestro into the ring.

**Tech Stack:** Python 3; `unittest` (satellite program), `pytest` (agents, on the VM).

**Spec:** `docs/superpowers/specs/2026-12-01-ring-error-classes-design.md`

## Global Constraints
- Work only in the worktree `/config/dev/ha-friday-wt-ringerr`, branch `fix/ring-error-parity`. Never touch other checkouts.
- Never edit or deploy anything on a satellite or the VM by hand; code reaches devices only through an OTA release.
- Do not edit `tests/contract/**` or `satellite/program/vendor/**`.
- Exact values: `ERROR_TRANSIENT_S = 5.0`, `ERROR_LOW = 0.20`, `PULSE_PEAK = 0.8` (shared by do-not-disturb and errors), `ERROR_PULSE_S = 2.0`,
  `ERROR_PULSE_EVERY_S = 30.0`, `COR_ERRO = 0xFF0000`; Jabra pattern `alarme` (HID `0x10`).
- `PRIORIDADE` does not change.
- New names are in English; keep existing Portuguese names. Code comments follow the file's language.
- Satellite tests: `cd satellite/program && python3 -m unittest -q <module>`.
- Agent tests: `FRIDAY_TEST_DIR=ha-friday-ringerr bash scripts/test.sh tests/agents/<file> -v` (runs on the VM). Never
  run agent tests or parallel heavy jobs on HAOS.
- Tests must leave nothing in `/tmp`.
- Commit messages in English, ending with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Models: implementers Haiku, except Tasks 1 and 3 on Sonnet (owner, 01/12); task reviewers Sonnet, final whole-branch review Opus; pass `model` explicitly.
- No paid-model trials. No merge, tag or release without the owner's OK.

## Review Focus
- Jabra muted by the button: no HID write from any source (agent command, server fault, transient); on unmute the
  current composed light appears.
- Server fault active while an OTA runs: `ring: off` from OTA keeps the fault; clearing the fault keeps `updating`.
- Stale timers: a cancelled transient or pulse callback that still fires draws nothing.
- Program restart during an outage, agent restart after recovery: the next `ServerWatch` check converges the light.
- Older agent on the new program (`ring: error`) and new agent on an older program (`server_down` refused): neither
  leaves a stuck light nor stops the watch loop.

---

### Task 1: Error classes and shared timing in `ring.py`

**Files:** Modify `satellite/program/ring.py`; Test `satellite/program/test_ring.py`.

**Interfaces — Produces** (on `Xvf3800Ring`, `JabraRing`, `NullRing`):
- `flash_error(hold_s: float = ERROR_TRANSIENT_S) -> None` — transient; same on every driver.
- `set_server_down(on: bool) -> None` — persistent fault.
- `show("error")` — same as `flash_error()` (older agents).
- `RingState.set_transient(on: bool)`, `RingState.set_server_down(on: bool)`.
- `JabraRing(anel, posicao_fn=None, timer_factory=None)`, `NullRing(timer_factory=None)`; `timer_factory(delay, fn)`
  returns an object with `start()`/`cancel()` (default: daemon `threading.Timer`).

**Rules:**
- `resolve()` adds candidate `"error"` while the transient is on and `"net_error"` while the server is down; the
  maestro's `net_error` layer stays as is. `"error"` is never stored in a layer. `ESTADOS_DE_FORA = ("off", "setup", "updating")`.
- Only the transient's own timer (or `close()`, or `preview()`) ends it. `show()`/`show_maestro()` do not.
  A second `flash_error` cancels the old timer, starts a new one and redraws from the pulse.
- A timer callback acts only if its timer is still the current one (existing `_agendar_proprio` pattern, moved with
  `_agendar`/`_timer_padrao` to `_Composto`).
- Remove `ERROR_HOLD_S`, `FLASH_ERROR_S`, `ERRO_MOMENTANEO`, `_comecar_erro`/`_fim_do_erro` per-driver split and the
  `"error"`/`"net_error"` entries of `_XVF`. Update the module docstring.

- [ ] **Step 1: Replace the obsolete tests** in `test_ring.py`: delete `test_erro_dura_10s_e_volta_ao_estado_anterior`,
  `test_flash_error_lasts_flash_s_and_returns`, `test_flash_error_returns_to_maestro_light`,
  `test_new_external_state_during_flash_cancels_return`, `test_show_error_still_holds_10s`,
  `test_erro_sem_estado_anterior_volta_a_apagar`, `test_estado_novo_durante_o_erro_cancela_a_volta`,
  `test_erro_repetido_volta_ao_estado_de_antes_do_primeiro`, `test_net_error_is_persistent_on_xvf`,
  `test_flash_error_is_noop_on_jabra`, `test_error_returns_to_pending_background`,
  `test_error_expiry_returns_to_highest_remaining_layer`, `test_preview_during_error_does_not_leave_error_stuck`,
  `test_a_stale_error_timer_does_nothing`; drop the `"error"` row of `test_respirando`. In `test_priority_table`
  skip `b == "error"` and `a == "error"` and cover the transient with the test below.

- [ ] **Step 2: Add the failing tests** (reuse `Falso`, `Jabra`, `TimerFalso`, `W`):

```python
class TestErrorClasses(unittest.TestCase):
    """The same timing on both boards (spec 2026-12-01): only the writes differ."""
    def make(self):
        timers = []
        factory = lambda a, f: TimerFalso(a, f, timers)
        j = Jabra()
        return (ring.Xvf3800Ring(Falso(), timer_factory=factory), ring.JabraRing(j, timer_factory=factory),
                ring.NullRing(timer_factory=factory)), j, timers

    def transient_timers(self, timers):
        return [t for t in timers if t.atraso == ring.ERROR_TRANSIENT_S and not t.cancelado]

    def test_values(self):
        self.assertEqual((ring.ERROR_TRANSIENT_S, ring.ERROR_LOW, ring.PULSE_PEAK, ring.ERROR_PULSE_S,
                          ring.ERROR_PULSE_EVERY_S, ring.COR_ERRO), (5.0, 0.20, 0.8, 2.0, 30.0, 0xFF0000))
        self.assertEqual(ring.ESTADOS_DE_FORA, ("off", "setup", "updating"))

    def test_transient_lasts_5s_on_every_board(self):
        for i in range(3):
            drivers, _, timers = self.make()
            r = drivers[i]
            r.show_maestro("dnd")
            r.flash_error()
            self.assertEqual(r._estado.resolve()[0], "error")
            [t] = self.transient_timers(timers)
            t.fn()
            self.assertEqual(r._estado.resolve()[0], "dnd")

    def test_server_fault_has_no_timer_and_survives_external_off(self):
        for i in range(3):
            drivers, _, timers = self.make()
            r = drivers[i]
            r.show("updating")
            r.set_server_down(True)
            self.assertEqual(r._estado.resolve()[0], "updating")
            r.show("off")
            self.assertEqual(r._estado.resolve()[0], "net_error")
            self.assertEqual(self.transient_timers(timers), [])
            r.show("updating")
            r.set_server_down(False)
            self.assertEqual(r._estado.resolve()[0], "updating")

    def test_server_fault_sits_below_conversation_and_above_dnd(self):
        r = self.make()[0][2]
        r.set_server_down(True)
        r.show_maestro("listen")
        self.assertEqual(r._estado.resolve()[0], "listen")
        r.show_maestro("dnd")
        self.assertEqual(r._estado.resolve()[0], "net_error")

    def test_jabra_writes(self):
        (_, r, _), j, timers = self.make()
        r.show_maestro("off")
        r.flash_error()
        self.assertEqual(j.nomes[-1], "alarme")
        self.transient_timers(timers)[0].fn()
        self.assertEqual(j.nomes[-1], "parada")
        r.set_server_down(True)
        self.assertEqual(j.nomes[-1], "alarme")
        r.set_server_down(False)
        self.assertEqual(j.nomes[-1], "parada")

    def test_legacy_show_error_is_transient(self):
        (_, r, _), _, timers = self.make()
        r.show("error")
        self.assertEqual(len(self.transient_timers(timers)), 1)

    def test_second_beep_restarts_and_the_old_timer_is_ignored(self):
        (_, r, _), _, timers = self.make()
        r.flash_error()
        old = self.transient_timers(timers)[0]
        r.flash_error()
        self.assertTrue(old.cancelado)
        old.fn()
        self.assertEqual(r._estado.resolve()[0], "error")

    def test_new_lights_do_not_end_the_transient(self):
        (_, r, _), _, timers = self.make()
        r.flash_error()
        r.show("setup")
        r.show_maestro("listen")
        self.assertEqual(r._estado.resolve()[0], "error")
        self.transient_timers(timers)[0].fn()
        self.assertEqual(r._estado.resolve()[0], "setup")
```

- [ ] **Step 3:** Run `python3 -m unittest -q test_ring`. Expected: the new tests FAIL (missing names).
- [ ] **Step 4:** Implement the rules. XVF rendering of the two error bases stays minimal here: write
  `LED_COLOR [escalar(COR_ERRO, ERROR_LOW)]`, `LED_EFFECT [3]` (the cycle is Task 2); `_cor_da_base` returns the same
  color for both.
- [ ] **Step 5:** Run `python3 -m unittest -q test_ring`. Expected: OK.
- [ ] **Step 6:** Commit `fix(satellite): same error timing on both ring drivers`.

### Task 2: XVF3800 error rendering (20% red, pulse)

**Files:** Modify `satellite/program/ring.py` (`Xvf3800Ring`); Test `satellite/program/test_ring.py`.

**Interfaces — Consumes:** Task 1. **Produces:** the drawing below, used both by the composed state and by `preview`.

**Rules:** pulse writes `LED_COLOR [escalar(COR_ERRO, PULSE_PEAK)]`, `LED_SPEED [SPEED_SLOW]`,
`LED_BRIGHTNESS [BRIGHTNESS]`, `LED_EFFECT [1]`; low writes `LED_COLOR [escalar(COR_ERRO, ERROR_LOW)]`,
`LED_EFFECT [3]`. Whenever either error base takes the ring: pulse, then after `ERROR_PULSE_S` low. `net_error` then
schedules the next pulse after `ERROR_PULSE_EVERY_S`; `error` schedules nothing more. Redrawing the same base while
its cycle runs writes nothing and keeps the timers; a new `flash_error` restarts the pulse. `_parar_animacoes` cancels
the cycle. Muted: the existing static mute frame at the low color, no timers. Follow the do-not-disturb code
(`_pulso`/`_baixo`) as the pattern. Do-not-disturb changes in one thing only: its pulse color, and the color of its
preview (`_sequencia("dnd", ...)`), become `escalar(0x8000FF, PULSE_PEAK)` = `0x6600CC`. `_XVF["dnd"][1]` stays
`0x8000FF`, the base the 25% low level is scaled from. In `test_xvf_dnd_low_then_pulse` the pulse expects
`W("LED_COLOR", 0x6600CC)`; add `self.assertEqual(ring.PULSE_PEAK, 0.8)` to `test_dnd_values` and a test that
`preview("dnd")` writes `W("LED_COLOR", 0x6600CC)` first.

- [ ] **Step 1: Failing tests**, added to `TestXvf`:

```python
    PULSE = [W("LED_COLOR", 0xCC0000), W("LED_SPEED", ring.SPEED_SLOW), W("LED_BRIGHTNESS", ring.BRIGHTNESS),
             W("LED_EFFECT", 1)]
    LOW = [W("LED_COLOR", 0x330000), W("LED_EFFECT", 3)]

    def fire(self, timer):
        self.t.chamadas.clear()
        timer.fn()
        return self.t.chamadas

    def test_persistent_error_pulses_every_30s_at_20_percent(self):
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.set_server_down(True)
        self.assertEqual(self.t.chamadas, self.PULSE)
        self.assertEqual(self.timers[-1].atraso, 2.0)
        self.assertEqual(self.fire(self.timers[-1]), self.LOW)
        self.assertEqual(self.timers[-1].atraso, 30.0)
        self.assertEqual(self.fire(self.timers[-1]), self.PULSE)

    def test_network_error_draws_like_the_server_fault(self):
        self.r.show_maestro("net_error")
        self.assertEqual(self.t.chamadas, self.PULSE)

    def test_transient_pulses_once_then_stays_low(self):
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.flash_error()
        self.assertEqual(self.t.chamadas, self.PULSE)
        [pulse_end] = [t for t in self.timers if t.atraso == 2.0 and not t.cancelado]
        before = len(self.timers)
        self.assertEqual(self.fire(pulse_end), self.LOW)
        self.assertEqual(len(self.timers), before)

    def test_leaving_the_error_cancels_the_cycle(self):
        self.r.set_server_down(True)
        self.r.show_maestro("off")
        pulse_end = self.timers[-1]
        self.r.show_maestro("listen")
        self.assertTrue(pulse_end.cancelado)
        self.assertEqual(self.fire(pulse_end), [])

    def test_muted_error_is_static(self):
        self.r.set_muted(True)
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.set_server_down(True)
        self.assertEqual(set(self.t.chamadas[0][1][1:]), {0x330000})
        self.assertEqual(self.timers, [])

    def test_preview_shows_the_full_cycle(self):
        for state in ("error", "net_error"):
            with self.subTest(state):
                self.t.chamadas.clear()
                self.r.preview(state)
                self.assertEqual(self.t.chamadas, self.PULSE)
                self.assertEqual(self.fire(self.timers[-1]), self.LOW)
                self.r.preview(None)
```

- [ ] **Step 2:** Run `python3 -m unittest -q test_ring`. Expected: these FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again. Expected: OK.
- [ ] **Step 5:** Commit `feat(satellite): 20% red error light with a do-not-disturb style pulse on the XVF3800`.

### Task 3: Jabra button-mute hold moves into the ring

**Files:** Modify `satellite/program/ring.py`, `maestro.py` (`_filtrar`, ~line 146), `friday_satelite.py`
(`_despachar`, `_aplicar_mudo`, the `desfazer_mudo` branch of `_agir`); Tests `test_ring.py`, `test_maestro.py`
(`TestLuzComMudoPorSoftware`), `test_satelite_ligacao.py`.

**Interfaces — Produces:** `set_held(on: bool) -> None` on every driver: while held, state keeps updating and timers
keep running but `_draw` is not called (preview included); releasing redraws the current state if anything was ever
drawn. `Satelite._atualizar_retencao()` calls
`self.anel.set_held(self.placa != "xvf3800" and self.maestro.mudo is not False and not self.maestro.mudo_software)`.

**Rules:** call it in `_despachar` after `maestro.evento(...)` returns and **before** the `_agir` loop (turn that loop
header into `acoes = ...` first), and at the end of the mute assignment in `_aplicar_mudo` (before the early return).
`desfazer_mudo` on the Jabra calls `self.anel.set_held(False)` before its two existing writes (that write is what
unmutes the mic). `_filtrar` stops removing `luz` actions; the whisper filter stays.

- [ ] **Step 1: Failing tests.** In `test_ring.py`:

```python
class TestHeld(unittest.TestCase):
    def test_held_jabra_writes_nothing_and_redraws_on_release(self):
        timers, j = [], Jabra()
        r = ring.JabraRing(j, timer_factory=lambda a, f: TimerFalso(a, f, timers))
        r.show_maestro("off")
        r.set_held(True)
        n = len(j.nomes)
        r.set_server_down(True); r.flash_error(); r.show("setup"); r.set_pending(True); r.preview("think")
        r.preview(None)
        [t for t in timers if t.atraso == ring.ERROR_TRANSIENT_S and not t.cancelado] and timers[-1].fn()
        self.assertEqual(len(j.nomes), n)
        r.show("off")
        r.set_held(False)
        self.assertEqual(j.nomes[n:], ["alarme"])
```

  In `test_maestro.py` replace `test_button_mute_still_drops_lights` with `test_button_mute_keeps_light_actions`
  (same setup, `assertIn("luz", ...)`). In `test_satelite_ligacao.py`: rewrite
  `test_timers_parar_under_the_button_mute_leaves_the_ring_alone` to put the mute through the real path
  (`self.s.evento("mudo", True)`), record `len(F.luzes)` and assert it does not grow, without replacing `_agir`; add,
  next to `test_button_mute_leaves_the_jabra_alone`, `test_agent_commands_do_not_write_while_button_muted` (after
  `evento("mudo", True)`: `comando_porta({"acao": "ring", "state": "setup"})` and
  `comando_porta({"acao": "update_pending", "ligado": True})` leave `F.luzes` unchanged; `evento("mudo", False)` then
  appends at least one write with the mute flag False).
- [ ] **Step 2:** Run `python3 -m unittest -q test_ring test_maestro test_satelite_ligacao`. Expected: new tests FAIL.
- [ ] **Step 3:** Implement. Where a `SimpleNamespace` fake ring in `test_satelite_ligacao.py` now lacks `set_held`,
  add the no-op to that fake.
- [ ] **Step 4:** Run `python3 -m unittest -q`. Expected: OK.
- [ ] **Step 5:** Commit `fix(satellite): the Jabra ring itself holds writes while button-muted`.

### Task 4: `server_down` from `ServerWatch` to the ring

**Files:** Modify `satellite/program/comandos.py`, `friday_satelite.py` (`_efeitos_provisionamento`,
`comando_porta` log), `agents/satellite/friday_satellite_agent/server_watch.py`; Tests `test_comandos.py`,
`test_satelite_ligacao.py`, `tests/agents/test_satellite_server_watch.py`.

**Interfaces — Consumes:** `set_server_down`, `flash_error`. **Produces:** local command
`{"acao": "server_down", "on": bool}` -> effect `("server_down", on)`; `{"acao": "ring", "state": "error"}` without
`preview` -> effect `("anel_flash", None)`.

**Rules:**
- A non-bool `on` fails like `update_pending` does (`parametro_invalido`).
- The program prints `{"server_down": on}` only when the value changes, and does not print the per-command
  `comando_porta` line for a successful `server_down` (it arrives every 60 s).
- `ServerWatch.step()`: reachable -> reset `fails`/`told`, send `on: False`; unreachable -> count; from
  `FAILS_NEEDED` on, speak once (`play_phrases`, own `try`) and send `on: True` on **every** step; with 1-2 failures
  send nothing. A refused command is logged and never raised. No `ring` command remains. Update the module docstring.

- [ ] **Step 1: Failing tests.** `test_comandos.py` (next to `test_update_pending_command_toggles_ring`):
  `test_server_down` (`on=True` -> `ok`, `[("server_down", True)]`; `on="yes"` -> not ok, no effects) and
  `test_legacy_ring_error_is_a_flash` (`state="error"` -> `[("anel_flash", None)]`; with `preview=True` ->
  `[("anel_previa", "error")]`). Fix the loop in `test_ring` there if it lists `"error"` as external.
  `test_satelite_ligacao.py`: `test_server_down_reaches_the_ring` (fake ring records `set_server_down`; call
  `comando_porta` with True, True, False; assert calls `[True, True, False]` and exactly two printed lines
  containing `"server_down"`).
  Server watch: replace the call-list assertions of `test_three_failures_speak_once_then_rearm_after_a_success` with:

```python
def down(on):
    return {"acao": "server_down", "on": on}
SPEAK = {"acao": "play_phrases", "keys": ["no_server"]}
# 2 failures: program.calls == []
# 4 more:      program.calls == [SPEAK, down(True), down(True), down(True), down(True)]
# 1 success:   program.calls[-1] == down(False) and w.fails == 0 and not w.told
# 3 failures:  program.calls[-2:] == [SPEAK, down(True)]
```

  and add:

```python
async def test_a_fresh_agent_clears_a_stale_light_on_its_first_good_check(tmp_path):
    async def probe(host, port):
        return True
    program = Program()
    await sw.ServerWatch(cfg(tmp_path), program, probe=probe).step()
    assert program.calls == [{"acao": "server_down", "on": False}]


async def test_a_refused_phrase_still_lights_the_ring(tmp_path):
    class Mute(Program):
        async def command(self, body):
            if body["acao"] == "play_phrases":
                raise OSError("busy")
            return await super().command(body)

    async def probe(host, port):
        return False
    program = Mute()
    w = sw.ServerWatch(cfg(tmp_path), program, probe=probe)
    for _ in range(3):
        await w.step()
    assert program.calls == [{"acao": "server_down", "on": True}]
```

- [ ] **Step 2:** Run both suites (commands in Global Constraints). Expected: new tests FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python3 -m unittest -q` and `scripts/test.sh tests/agents tests/contract -q`. Expected: PASS.
- [ ] **Step 5:** Commit `fix(satellite): server-down is a condition with entry and exit`.

### Task 5: Ring preview shows both error behaviors in full

**Files:** Modify `agents/satellite/friday_satellite_agent/ring_preview.py`; Test `tests/agents/test_satellite_ring_preview.py`.

**Interfaces — Produces:** `HOLD_S = {"error": 5, "net_error": 36}`; every other state keeps `STEP_S = 10`.
(36 s shows the first pulse, the 30 s fixed stretch and the second pulse.)

- [ ] **Step 1: Failing test:**

```python
def test_error_states_are_held_long_enough_to_show_their_cycle():
    f, slept = Fake(), []

    async def sleep(s):
        slept.append((f.sent[-1].get("state"), s))

    asyncio.run(rp.RingPreview(f.command, f.state, sleep).run())
    held = dict(slept[:len(rp.SEQUENCE)])
    assert (held["error"], held["net_error"], held["dnd"]) == (5, 36, 10)
```

- [ ] **Step 2:** Run it. Expected: FAIL. - [ ] **Step 3:** Implement. - [ ] **Step 4:** Run it. Expected: PASS.
- [ ] **Step 5:** Commit `fix(satellite-agent): preview holds each error light long enough`.

### Task 6: Release notes of 0.4.8

**Files:** Modify `docs/release-notes/v0.4.8.md` (do not create 0.4.9, do not touch the manifest, already 0.4.8).

**Required:** load the skill `writing-friday-release-notes`. First `git fetch && git merge origin/master` (merge
commit, never force-push); if PR #71 merged, keep all its text. Edit, do not rewrite other PRs' entries:
- Title and intro mention the consistent error light; add the fifth summary bullet: "Both satellites now show errors on
  the same triggers: a 5-second light for one failed request, a light that stays while the network or the server is out."
- **Fixes:** (a) the server-unreachable light never went out on the Jabra and vanished after 10 s on the XVF3800,
  evidence: 30/11 outage 19:55-23:33, both warned at ~19:58, the office one still lit on 01/12; (b) the Jabra ignored
  the error flash; (c) a light command from the agent could be written to a button-muted Jabra (found in the code, not
  reproduced).
- **New features:** XVF3800 20% red with the pulse; the do-not-disturb pulse now peaks at 80% instead of 100%; preview holds.
- **Changes by area:** add sub-bullets to the existing "Satellite program" and "Satellite agent" lines.
- **Known limits:** the red brightness levels were not judged by eye before the release; the XVF3800 shows this only on promotion.
- **Promotion gate:** "- [ ] Office satellite: with the brain server unreachable for more than 3 min the light stays
  on; it goes out within about 1 min after the server returns; a request made with it unreachable shows the light for
  about 5 s; muted by its button during the outage, the microphone stays muted and the light appears on unmute."
  Under "After promotion": "- [ ] XVF3800: do-not-disturb pulses dimmer than before and still stands out from its fixed level.
  - [ ] XVF3800: the same triggers and times; red is dim with a brighter pulse (once for a
  failed request, every 30 s while the fault lasts); the ring preview shows both; the owner accepts the contrast."
- **All changes:** `- Same error lights on both satellites: transient and persistent (#N)`; replace N after `gh pr create`.

- [ ] **Step 1:** Edit. - [ ] **Step 2:** `python3 scripts/sweep.py` -> clean. - [ ] **Step 3:** Commit `docs(release): 0.4.8 covers the satellite error lights`.

### Task 7: Verification and PR (controller, not a subagent)

- [ ] `FRIDAY_TEST_DIR=ha-friday-ringerr bash scripts/test-all.sh` -> `ALL GREEN`.
- [ ] Final whole-branch review (Opus) against spec and Review Focus; fix findings. The Task 1/3 reviews must also check
  that `Anel.mostrar` -> `detector.comandou`, now reachable from a timer thread while the button thread runs
  `relatorio`, is safe (the 06/10 phantom presses lived there); if not, run the ring timers on the asyncio loop.
- [ ] `git push`; `gh pr create` as **ready** (delivery is by release), body with the "Merge gate" written as the
  stable promotion gate, ending with the Claude Code attribution; fill `(#N)` in the notes and push.
- [ ] Check every CI job (not only the tail). Stop: merge, tag and alpha release need the owner's OK.
