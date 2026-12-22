# Direction of the wake word and release on a confirmed voice: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The MK2 locks its beam on the caller in 75 % or more of the wake words, and lets the beam go when a known voice speaks from another place.

**Architecture:** `doa.py` holds pure rules (word window, turn direction) over one buffer of free-beam polls. `friday_satelite.py` gives them the times of the events.
The voice gateway sends one new message, `caller_voice`, when VoiceAnchor matched the turn. A desk bench drives the real program with a simulated board and clock.

**Tech Stack:** Python 3 standard library (`unittest`), Pipecat (voice gateway only).

**Spec:** `docs/superpowers/specs/2026-12-22-doa-word-window-design.md`

## Global Constraints

- Work only in `/config/dev/ha-friday-wt-doa`, branch `docs/doa-word-window`. Never edit production, never push to master, never merge or tag.
- Required reading for each implementer and each reviewer: `CLAUDE.md` and `docs/review-checklist.md` of the repo.
- No new setting, entity or voice tool. No shadow mode.
- One rule for all wake words. Never a branch on the name of the word.
- Never write `SAVE_CONFIGURATION` to the board. The only registers written are the ones `TravaFeixe` writes today.
- Public repo: no audio, no transcript, no name, address or IP of the house in code, tests or docs.
- Code comments: short, in the language of the file around them. Docs: Simplified Technical English.
- Commit messages in English, ending with these two lines:
  `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01Hp3zxWTm5uRXzVPNAvHWZ5`
- Values: word window −0.80 s to +0.10 s; 2 readings; resultant 0.8; poll period 0.08 s; buffer 6.0 s; journal window 1.5 s.
- Values of the release: last 3.0 s of the turn; 5 readings; span 1.0 s; resultant 0.8; more than 45°; 80 % of the readings.

**Tests run on the VM** (this machine is weak). From the worktree:

```bash
VM=$(cat /config/.friday/vm)
rsync -az --delete --exclude __pycache__ --exclude .git ./ $VM:ha-friday-doa/
ssh $VM 'cd ha-friday-doa/satellite/program && python3 -m unittest -q test_doa'
# wiring classes: one process each, at the same time (each takes about 50 s)
ssh $VM 'cd ha-friday-doa/satellite/program && for c in TestXvf3800Trava TestDoisFeixesLigacao; do (python3 -m unittest -q test_satelite_ligacao.$c >/tmp/doa-$c.log 2>&1; echo "$c exit $?"; grep -E "^(FAIL|ERROR|Ran|OK)" /tmp/doa-$c.log) & done; wait'
```

Voice gateway tests need the production image:

```bash
ssh $VM 'sudo docker run --rm --entrypoint /opt/pc/bin/python -e FRIDAY_LOCAL_CONFIG=/w/local.example.env -v $HOME/ha-friday-doa/voice_gateway:/w -w /w "$(sudo docker inspect --format {{.Config.Image}} friday)" -m unittest -q test_voice_gate test_satelite_modo'
```

## Review Focus

1. The connection opens late (arbitration, up to 0.3 s) while the TV speaks: the direction is the one of the word. Task 3.
2. The verdict arrives after the turn ended and another sound already runs: the satellite judges the turn of the verdict. Task 5.
3. The board returns NaN, infinite energy, a short list or nothing: silence, no crash, no lock. Tasks 1 and 2.
4. VoiceAnchor fails open: no `caller_voice`, so the beam stays. Task 4.
5. The lock ended (90 s or release) and a verdict arrives: nothing happens, no write to the board. Task 5.

---

### Task 1: Direction in the word window (`doa.py`)

**Files:** Modify `satellite/program/doa.py` (constants, `Direcao`, `Regra`); Test `satellite/program/test_doa.py`; Create `satellite/program/fixtures/wake_polls.json` (**the coordinator already put it there**: a list of 99 `{"word_ms": int, "polls": [[ms, deg|null, energy|null], …]}`).

**Interfaces (produces):**

```python
JANELA_BUFFER_S = 6.0; JANELA_DIARIO_S = 1.5
PALAVRA_ANTES_S = 0.80; PALAVRA_DEPOIS_S = 0.10; MIN_LEITURAS = 2; RESULTANTE_MIN = 0.8

class Medida(typing.NamedTuple):
    theta: float | None      # energy-weighted circular mean, radians in (-pi, pi]; None with no reading
    resultante: float        # 0..1; 0.0 with no reading
    n: int                   # readings (speech) in the window
    n_polls: int             # all polls in the window

class Direcao:
    def alimentar(self, t, az_rad, bruto=None) -> None        # as today; bruto = (raw azimuth, energy)
    def leituras(self, ini: float, fim: float) -> list        # [(t, az_rad, weight)] speech only, ini <= t <= fim
    def medir(self, ini: float, fim: float, excluir=None) -> Medida
    def decidir(self, em: float, excluir=None) -> float | None  # the word window around `em`
    def polls(self, agora: float, janela_s: float = JANELA_DIARIO_S) -> list   # as today
class Regra:
    def palavra(self, agora: float, em: float | None = None)  # em = capture time of the word; None = agora
```

Rules:
- The weight of a reading is `bruto[1]`. Without `bruto` the weight is 1.0. If `bruto` has an energy that is not finite, or is 0 or less, the poll is silence.
- `decidir(em)` reads the module constants at call time. It returns `None` when `n < MIN_LEITURAS` or `resultante < RESULTANTE_MIN`.
- `excluir` keeps its meaning: `(theta_rad, half_width_deg)`; those readings do not count.
- Remove `media`, `contar`, `contar_leituras`, `MIN_AMOSTRAS`, `FRACAO_MIN`, `TOLERANCIA_GRAUS`, `JANELA_DECISAO_S`. `direcao_da_palavra(direcao, em, tv, theta_a)` uses `decidir(em, …)`.
- `Regra.ultima_direcao` becomes: `free_deg`, `free_mean_deg`, `resultant` (2 decimals), `n_free`, `n_polls` (these from the word window), `word_ms` (`round((em - agora) * 1000)`), `poll_log` (last 1.5 s before `agora`), `processed_deg` (unchanged here; Task 2 removes it).
- `Regra` keeps the TV retry (`excluir`) as it is.
- Rewrite the module docstring for the new rule.

- [ ] **Step 1: Write the failing tests** (replace the tests of the old rule: `test_needs_three_speech_samples`, `test_needs_70_percent_within_30_degrees`, `test_only_the_last_window_counts`, and adapt the ones that used 3 samples or removed methods)

```python
class TestJanelaDaPalavra(unittest.TestCase):
    def _d(self, leituras):  # [(t, deg or None, energy)]
        d = doa.Direcao()
        for t, g, e in leituras:
            d.alimentar(t, None if g is None or not e else rad(g), bruto=(None if g is None else rad(g), e))
        return d

    def _graus(self, theta):
        return None if theta is None else math.degrees(theta) % 360

    def test_two_readings_decide_and_one_does_not(self):
        self.assertIsNone(self._d([(9.6, 90, 1.0)]).decidir(10.0))
        self.assertAlmostEqual(self._graus(self._d([(9.6, 90, 1.0), (9.7, 94, 1.0)]).decidir(10.0)), 92, delta=0.5)

    def test_only_the_word_window_counts(self):
        antes, depois = [(9.0, 200, 9.0), (9.15, 200, 9.0)], [(10.15, 200, 9.0), (10.3, 200, 9.0)]
        palavra = [(9.5, 90, 1.0), (9.6, 90, 1.0)]
        self.assertAlmostEqual(self._graus(self._d(antes + palavra + depois).decidir(10.0)), 90, delta=0.5)
        self.assertIsNone(self._d(antes + depois).decidir(10.0))

    def test_the_energy_is_the_weight(self):
        d = self._d([(9.5, 90, 10.0), (9.6, 130, 1.0)])
        self.assertAlmostEqual(self._graus(d.decidir(10.0)), 93, delta=2)

    def test_opposite_readings_of_the_same_energy_give_nothing(self):
        self.assertIsNone(self._d([(9.5, 90, 1.0), (9.6, 270, 1.0)]).decidir(10.0))

    def test_the_mean_crosses_zero(self):
        g = self._graus(self._d([(9.5, 350, 1.0), (9.6, 10, 1.0)]).decidir(10.0))
        self.assertLess(min(g, 360 - g), 0.5)

    def test_bad_values_are_silence(self):
        d = doa.Direcao()
        for az, e in ((float("nan"), 1.0), (rad(90), float("inf")), (rad(90), float("nan")), (None, 1.0), (rad(90), -1.0)):
            d.alimentar(9.6, az, bruto=(az, e))
        self.assertEqual(d.medir(9.0, 10.0), doa.Medida(None, 0.0, 0, 5))
        self.assertIsNone(d.decidir(10.0))

    def test_a_late_connection_gives_the_same_direction(self):
        d = self._d([(9.5, 90, 1.0), (9.6, 90, 1.0), (10.2, 200, 9.0), (10.3, 200, 9.0)])
        link, linhas = Link(), []
        regra = doa.Regra(d, doa.TravaFeixe(link, log=linhas.append, relogio=lambda: 10.35), ligada=lambda: True)
        self.assertAlmostEqual(regra.palavra(10.35, em=10.0), 90, delta=0.5)
        self.assertEqual(regra.ultima_direcao["word_ms"], -350)
        self.assertEqual((regra.ultima_direcao["n_free"], regra.ultima_direcao["n_polls"]), (2, 2))
        self.assertEqual(len(regra.ultima_direcao["poll_log"]), 4)

    def test_replay_of_the_logged_wakes(self):
        # 99 wakes of 18/12 to 22/12 at 6 polls/s, so one reading is what two are at 12.5 polls/s
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "wake_polls.json")) as f:
            casos = json.load(f)
        decide = 0
        with mock.patch.object(doa, "MIN_LEITURAS", 1):
            for c in casos:
                d = self._d([(100 + ms / 1000, g, e) for ms, g, e in c["polls"]])
                decide += d.decidir(100 + c["word_ms"] / 1000) is not None
        self.assertEqual(len(casos), 99)
        self.assertGreaterEqual(decide, 85)
```

- [ ] **Step 2: Run them.** Expected: FAIL (`Medida` missing).
- [ ] **Step 3: Implement** the interface above.
- [ ] **Step 4: Run `test_doa` and the two wiring classes.** In `test_satelite_ligacao.py` change only the assertions on the log fields (`free_deg` now exists with 2 readings; `n_free_2s` is gone) and the sample times that fall outside −0.80…+0.10 s. Expected: OK.
- [ ] **Step 5: Commit** `feat(satellite): read the wake direction in the window of the word`

### Task 2: Two reads for each poll, and no blind re-aim

**Files:** Modify `satellite/program/doa.py` (`ler_continuo`, `Reaponta`, `Regra`), `satellite/program/friday_satelite.py`; Test `test_doa.py`, `test_satelite_ligacao.py`.

**Interfaces (produces):**

```python
PERIODO_LEITURA_S = 0.08   # a fixed period: the time of the reads is part of it
PAUSA_MINIMA_S = 0.02
def ler_continuo(link, livre: Direcao, parar, relogio=time.monotonic, periodo_s=PERIODO_LEITURA_S, energia=None, ativo=None) -> None
```

- Each cycle: `e = link.read_bounded("AEC_SPENERGY_VALUES")`, `t = relogio()`, `az = link.read_bounded("AEC_AZIMUTH_VALUES")`, then `livre.alimentar(...)` as today, then `energia.atualizar(t, e)` only if `ativo()`.
- The wait before the next cycle is `max(PAUSA_MINIMA_S, periodo_s - time spent in the cycle)`. The first wait is `periodo_s`.
- `AUDIO_MGR_SELECTED_AZIMUTHS` is not read any more. Remove `processada` from `Regra`, `processed_deg` from the log and `self.doa_dir` from the program (the thread starts if `s.doa_livre is not None`).
- Remove `Reaponta`, `JANELA_REAPONTA_S`, `REAPONTA_ESTAVEL_GRAUS`, `_ciclo_doa`, `_reaim_ativo`, `self.reaponta` and the cause `follow_up`. `REAPONTA_DISTANCIA_GRAUS`, `TravaFeixe.reapontar` (default `causa="wake_word"`) and `direcao_da_palavra` stay: "Friday" over her answer still moves the beam.
- `aprender_tv` keeps its own pace: give it a constant `CALIB_PERIODO_S = 0.125`, so its 40-frame rule does not change.
- `_reapontar(self, theta, poll_log=None)` calls `self.doa_trava.reapontar(theta, "wake_word", 0, poll_log)`.

- [ ] **Step 1: Write the failing tests** (delete the tests of `Reaponta` and of the follow-up re-aim)

```python
class TestLeitor(unittest.TestCase):
    class Link:
        def __init__(self, relogio, custo=0.016, az=(0, 0, 1.0, 0), e=(0, 0, 2.0, 0)):
            self.relogio, self.custo, self.az, self.e, self.lidos = relogio, custo, az, e, []
        def read_bounded(self, nome):
            self.lidos.append(nome); self.relogio[0] += self.custo
            v = self.e if nome == "AEC_SPENERGY_VALUES" else self.az
            return None if v is None else list(v)

    class Parar:
        def __init__(self, relogio, voltas): self.relogio, self.voltas, self.esperas = relogio, voltas, []
        def wait(self, s):
            self.esperas.append(s); self.relogio[0] += s; self.voltas -= 1
            return self.voltas < 0

    def _rodar(self, voltas=10, **kw):
        relogio = [0.0]; link = self.Link(relogio, **kw); parar = self.Parar(relogio, voltas); d = doa.Direcao()
        doa.ler_continuo(link, d, parar, relogio=lambda: relogio[0])
        return link, parar, d, relogio[0]

    def test_two_registers_and_a_fixed_period(self):
        link, parar, d, fim = self._rodar()
        self.assertEqual(set(link.lidos), {"AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"})
        self.assertEqual(len(link.lidos), 20)
        self.assertAlmostEqual(parar.esperas[1], 0.048, places=3)
        self.assertEqual(d.medir(0, fim).n, 10)

    def test_a_slow_board_never_makes_a_busy_loop(self):
        _, parar, _, _ = self._rodar(custo=0.3)
        self.assertTrue(all(abs(s - doa.PAUSA_MINIMA_S) < 1e-9 for s in parar.esperas[1:]))

    def test_no_answer_or_a_short_list_is_silence(self):
        for kw in ({"az": None}, {"e": None}, {"az": (1.0,)}, {"e": (1.0,)}):
            _, _, d, fim = self._rodar(**kw)
            m = d.medir(0, fim)
            self.assertEqual((m.n, m.n_polls), (0, 10))
```

  In `TestDoisFeixesLigacao`: after her answer ends (`ela_comecou`, `resposta_completa`, `ela_parou`), five polls at 120° change nothing (`theta_a` stays 45°, no `two_beam_reaim` line). Name: `test_the_beam_stays_after_her_answer`.
- [ ] **Step 2: Run them.** Expected: FAIL (signature, wait of 0.08).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `test_doa` and the two wiring classes, then** `grep -rn "Reaponta\b\|reaim_ativo\|doa_dir\b\|processed_deg\|SELECTED_AZIMUTHS" satellite/program`. Expected: OK, and no hit in the program files.
- [ ] **Step 5: Commit** `feat(satellite): poll the free beam at 12.5 Hz and stop the blind re-aim`

### Task 3: The time of the word, for the lock and for the listen direction

**Files:** Modify `satellite/program/friday_satelite.py`; Test `test_satelite_ligacao.py`.

**Interfaces (produces):** `self._palavra_em: float | None`; `_instante_da_palavra(self, agora: float) -> float`.

- `_valor_palavra` sets `self._palavra_em = self._captured_at`, or `time.monotonic()` when `_captured_at` is `None`.
- `_instante_da_palavra(agora)` returns `self._palavra_em` if it is set and `0 <= agora - self._palavra_em <= 3.0`; if not, `agora`.
- `_travar_na_palavra` calls `self.doa_regra.palavra(agora, em=self._instante_da_palavra(agora))`.
- The word inside a conversation (`palavra_corta` in `_despachar`) calls `doa.direcao_da_palavra(self.doa_livre, self._instante_da_palavra(agora), …)`.
- `_campos_feixe` runs in the capture thread, before `_valor_palavra`. It gives `_direcao_livre_graus` the time `self._captured_at` (or `time.monotonic()` when `None`).

- [ ] **Step 1: Write the failing tests** in `TestXvf3800Trava` (helper: feed `s.doa_livre.alimentar(t, rad, bruto=(rad, energy))`)
  - `test_the_lock_uses_the_time_of_the_word_not_of_the_connection`: with `agora = fs.time.monotonic()`, feed 178° (energy 1.0) at `agora-0.65` and `agora-0.55`, and 100° (energy 9.0) at `agora-0.15` and `agora-0.05`; set `s._palavra_em = agora - 0.35`; `s._travar_na_palavra()`; ring at 178 ± 1.
  - `test_an_old_word_time_is_not_used`: `s._palavra_em = agora - 5`; 178° at `agora-0.3` and `agora-0.2`; locks at 178 ± 1 and `word_ms` is 0 (delta 20).
  - `test_the_word_value_keeps_the_capture_time`: `s._captured_at = 123.0`; `s._valor_palavra(False, "friday", 0.9)`; `s._palavra_em == 123.0`. Repeat in a `subTest` with `"sexta_feira"`.
  - `test_the_listen_direction_uses_the_same_window`: two readings of 178° in the window of `s._captured_at = agora - 0.1`: `s._direcao_livre_graus(s._captured_at)` is 178 ± 1; with one reading it is `None`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the two wiring classes and** `python3 -m unittest -q test_escuta test_feixe_escuta test_fusao` (the ones that exist). Expected: OK.
- [ ] **Step 5: Commit** `feat(satellite): take the wake direction at the time of the word`

### Task 4: `caller_voice`, the confirmed voice (voice gateway and message)

**Files:** Modify `voice_gateway/voice_gate.py`, `voice_gateway/satelite_modo.py`, `voice_gateway/bot.py`, `satellite/program/conexao.py`, `docs/protocol.md`; Test `voice_gateway/test_voice_gate.py`, `voice_gateway/test_satelite_modo.py`, `satellite/program/test_conexao.py`.

**Interfaces (produces):**
- `sm.msg_caller_voice(turn_ended: bool) -> dict` returns `{"evento": "caller_voice", "turn_ended": bool}`.
- `PortaoDeVoz(..., voz_conhecida=None)`: `async voz_conhecida(turn_ended: bool)`.
- Satellite: `traduzir_rtvi` returns `("caller_voice", bool)`; `turn_ended` is `True` only for the JSON value `true`.

Rules:
- `PortaoDeVoz` calls `voz_conhecida(t.pi_parou)` once for a turn, at the `iniciar` action, only when `t.d.registro()["action"] == "forwarded"` (a window was accepted), `sem_audio` is false and `t.sem_aviso` is false.
- It goes out after the verdict message and in the background, like the verdict. An exception is logged and never breaks the turn.
- `bot.py` sends it with `avisar_pi(sm.msg_caller_voice(fim))`. The messages `voice_gate` and the call to `sessao_turnos.on_gate` do not change.
- `docs/protocol.md`: one entry beside `voice_gate`: who sends it, when, the field, and that an old satellite ignores it.

- [ ] **Step 1: Write the failing tests**
  - `test_voice_gate.py`: `montar` gets `voz_conhecida` (default: appends to `self.conhecidas`). Cases: accepted in a follow-up → `[False]`; accepted after the Stop of the Pi → `[True]`; fail open → `[]`; first turn that matched nobody → `[]`; short follow-up → `[]`; dropped → `[]`; `reset_turn` before the verdict → `[]`; a callback that raises does not stop the audio.
  - `test_satelite_modo.py`: `self.assertEqual(sm.msg_caller_voice(True), {"evento": "caller_voice", "turn_ended": True})`.
  - `test_conexao.py`: the translation with `true`, with `false`, with the field absent and with `"yes"` → `True, False, False, False`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the voice gateway command above and `test_conexao`. Expected: OK.
- [ ] **Step 5: Commit** `feat(voice): tell the satellite when the voice of a turn is known`

### Task 5: Release when the known voice comes from another place

**Files:** Modify `satellite/program/doa.py`, `satellite/program/friday_satelite.py`; Test `test_doa.py`, `test_satelite_ligacao.py`.

**Interfaces:**
- Consumes: `Direcao.leituras`, `Direcao.medir`, `registro_polls`, event `("caller_voice", bool)`, `_instante_da_palavra`.
- Produces, in `doa.py`:

```python
TURNO_JANELA_S = 3.0; SOLTA_MIN_LEITURAS = 5; SOLTA_SPAN_S = 1.0; SOLTA_GRAUS = 45.0; SOLTA_FRACAO = 0.8

class DirecaoDoTurno:
    def comecou(self, t: float) -> None             # opens a turn; a second call while one is open does nothing
    def parou(self, t: float, pausa_s: float) -> None  # closes the open turn at t - pausa_s (never before its start)
    def zerar(self) -> None
    @property
    def aberto(self) -> bool
    def conferir(self, direcao: Direcao, agora: float, theta_a: float, turno_acabou: bool) -> dict | None
```

- `conferir` picks the turn: the open one if there is one and `turno_acabou` is false; if not, the last closed one; `None` if there is none.
- Window: `[max(start, end - 3.0), end]`, where `end` is `agora` for an open turn.
- Result, first match: `few_readings` (n < 5, or less than 1.0 s between the first and the last reading); `scattered` (resultant < 0.8); `near` (mean at 45° or less from `theta_a`); `mixed` (less than 80 % of the readings at more than 45°); `moved`.
- Dict: `{"result", "to_deg", "off_deg", "resultant", "n", "span_ms", "far", "poll_log"}`. Degrees with 1 decimal in 0–360, `far` = share with 2 decimals, `None` where there is no reading, `poll_log` = the polls of the window relative to `agora` (at most the last 40).

Wiring in `friday_satelite.py`:
- `self.fala_dir = doa.DirecaoDoTurno()`, `self._voz_pendente = False`; both reset in `_comecar_dois_feixes` and at `parada`.
- In `_despachar`, only with `dois_feixes`: `fala_comecou` → `comecou(now)`, pending off. `fala_parou` and `fim_decidido` → `parou(now, self.cfg["end_of_speech_pause_s"])`, then, if a check is pending, `_conferir_fala(True)`.
- `caller_voice` is handled at the top of `_despachar`, with `return`: it never reaches the maestro. It calls `_conferir_fala(valor)`.
- `_conferir_fala(turno_acabou)`: returns if there is no board, no `dois_feixes`, no lock or no `theta_a`. It prints `{"turn_direction": {**r, "beam_a_deg": …}}`. With `moved`: `self.doa_trava.soltar("caller_moved")` and `self.anel.fixar_direcao(None)`. With `few_readings` on an open turn: pending on.
- `_reapontar`: if the lock is off and `self.doa_regra.dois_feixes_ativo` is true (this conversation had a lock), it locks again with `self.doa_trava.travar(theta, …)` (TV pair as in `Regra._palavra_dois_feixes`) and sets the ring. A conversation that never locked stays as today.

- [ ] **Step 1: Write the failing tests**
  - `TestDirecaoDoTurno` in `test_doa.py`, with polls each 0.1 s: 2 s at 270° with the beam at 178° → `moved`, `off_deg` 92; at 210° → `near`; 4 readings → `few_readings`; 6 readings in 0.5 s → `few_readings`; half at 270° and half at 178°, same energy → `scattered`; 70 % at 270° with energy 1 and 30 % at 178° with energy 0.1 → `mixed`; a turn of 6 s, first 3 s at 178° and last 3 s at 270° → `moved`; across 0° (beam 350°, voice 20°) → `near`; `turno_acabou=True` with a new open turn at 100° → judges the closed one; the pause of 0.8 s with TV at 100° at the end does not count; no turn → `None`; after `zerar()` → `None`.
  - `TestDoisFeixesLigacao` (beam at 45°, `cfg["tv_azimuth_deg"]` as in the class): known voice at 150° → lock off, `motivo_soltura == "caller_moved"`, ring without direction, `AEC_FIXEDBEAMSONOFF [0]` written, conversation still open; near → no write; `caller_voice` with the lock off → no write and no line; few readings on an open turn → checked again at `fala_parou`; after a release, "Friday" over her answer locks on the new place; a `pi_unlocked` conversation does nothing; the summary says `release == "caller_moved"`; the maestro never gets `caller_voice` (`mock` on `maestro.evento`).
  - `TestXvf3800Trava`: on the Jabra, `self.s.evento("caller_voice", False)` does nothing.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `test_doa`, `test_conexao`, `test_maestro` and the two wiring classes.** Expected: OK.
- [ ] **Step 5: Commit** `feat(satellite): release the beam when the known voice comes from another place`

### Task 6: Desk bench on the finished program

**Files:** Create `satellite/program/test_doa_bench.py`. No change in product code. If a scenario fails because of the product, stop and report it: do not change the expected result.

**Interfaces:** Consumes everything above. `python3 -m unittest -q test_doa_bench` runs it. `python3 test_doa_bench.py` prints the table `scenario | expected | got | ok`.

The bench never calls a rule directly. It drives `Satelite` with events and lets the real `doa.ler_continuo` read a simulated board:

```python
class Relogio:
    """Stands for the `time` module in friday_satelite only; the rest of the process keeps the real clock."""
    def __init__(self): self.t = 1000.0
    def monotonic(self): return self.t
    def __getattr__(self, nome): return getattr(time, nome)

class PlacaSimulada(LinkFalso):          # LinkFalso from test_satelite_ligacao
    falhas_leitura = 0
    def __init__(self, relogio): super().__init__(); self.relogio, self.sons, self.falha = relogio, [], None
    # sons: [(start, end, degrees or f(t), energy)] in clock time; the loudest one that is active gives the reading
    def read_bounded(self, nome):
        self.relogio.t += 0.016
        if self.falha and self.falha[0] <= self.relogio.t <= self.falha[1]:
            self.falhas_leitura += 1; return None
        ativos = [s for s in self.sons if s[0] <= self.relogio.t <= s[1]]
        _, _, g, e = max(ativos, key=lambda x: x[3]) if ativos else (0, 0, 0.0, 0.0)
        g = g(self.relogio.t) if callable(g) else g
        return [0, 0, e, 0] if nome == "AEC_SPENERGY_VALUES" else [0, 0, math.radians(g), 0]

class Roteiro:                           # the `parar` of ler_continuo: moves the clock and fires the events of the scenario
    def __init__(self, relogio, eventos, fim): self.relogio, self.eventos, self.fim = relogio, sorted(eventos, key=lambda x: x[0]), fim
    def wait(self, s):
        alvo = self.relogio.t + s
        while self.eventos and self.eventos[0][0] <= alvo:
            t, fn = self.eventos.pop(0); self.relogio.t = max(self.relogio.t, t); fn()
        self.relogio.t = max(self.relogio.t, alvo)
        return self.relogio.t >= self.fim
```

Patch `fs.time` with `Relogio`, set `s.doa_trava._relogio = relogio.monotonic`, and start the word with
`s._captured_at = t_word; s.evento("palavra", {**s._valor_palavra(False, name, 0.9), "whisper": False})`, then `s.evento("conectou")`. Two sounds at once: to alternate a TV and a voice, give the TV pieces of 80 ms.

- [ ] **Step 1: Write the bench with these scenarios** (beam tolerance ±10°; sofa 178°, door 120°, corridor 270°, TV 100°)

| # | Scenario | Expected |
|---|---|---|
| 1 | Quiet room, word from the sofa | locked 178 |
| 2 | TV on and weaker than the voice | locked 178 |
| 3 | TV as loud as the voice, alternating | no lock |
| 4 | TV speaks until the word starts, and is silent during it | locked 178 |
| 5 | Connection 0.3 s late, TV loud after the word | locked 178 |
| 6 | Word from 355°/5° | locked 0 |
| 7 | One reading only | no lock |
| 8 | Sound with no speech energy | no lock |
| 9 | USB fails during the word | no lock, conversation opens |
| 10 | Each wake word (`friday`, `sexta_feira`) from the door | locked 120, same log fields |
| 11 | Known voice, same place, two follow-ups | locked, no release |
| 12 | Known voice 30° away | locked |
| 13 | Sofa → corridor, follow-up of 3.5 s | released `caller_moved` |
| 14 | Sofa → door, follow-up of 3.5 s | released `caller_moved` |
| 15 | Moves while speaking (178° → 270° in 3 s), then speaks from there | first turn stays locked, second releases |
| 16 | TV speaks in the follow-up; verdict `dropped` and no `caller_voice` | locked |
| 17 | Known voice on the sofa, TV as loud, alternating | locked |
| 18 | Known voice on the sofa, TV louder in all the turn | released (known limit), the conversation stays open and the next turn goes to the server |
| 19 | Move with a follow-up under 1.5 s (`short`, no `caller_voice`) | locked |
| 20 | Move; the verdict comes 0.8 s after the turn, with the TV already speaking | released, judged on the closed turn |
| 21 | Verdict early, with few readings; the rest of the turn shows the move | released at the end of the turn |
| 22 | After 13, "Friday" from the corridor over her answer | locked 270 |
| 23 | No turn for more than 90 s | released `ceiling90`; a later `caller_voice` writes nothing |
| 24 | Conversation with no lock, known voice anywhere | no lock, no write |
| 25 | After a release, the conversation closes and a new word comes from the sofa | locked 178, clean summary |

- [ ] **Step 2: Run it.** Expected: 25 scenarios OK in less than 60 s. Each scenario also checks that the last board state is coherent: locked = `ONOFF 1`, `OP_R 7 0`, `OP_L 6 0` (when read back); released = `ONOFF 0`, `OP_R 7 3`, `OP_L 8 0`.
- [ ] **Step 3: Prove that the bench can fail.** Set `doa.SOLTA_GRAUS = 200` by hand: scenarios 13, 14, 15, 20, 21 fail. Set `PALAVRA_ANTES_S = 3.0`: scenario 4 fails. Put the values back. Report both results.
- [ ] **Step 4: Commit** `test(satellite): desk bench of the beam lock on the real program`

**Coordinator, after the review of Task 6:** copy only `doa.py` and `xvf_link.py` of the branch to a temporary folder on the MK2 and run the real `ler_continuo` for 30 s, read only, beside the running program. Pass: 11 polls/s or more, 0 failures, no overrun in the journal. Remove the folder.

### Task 7: Documentation

**Files:** Modify `docs/how-it-works/direction-of-arrival.md`, `docs/how-it-works/voice-turns-and-identity.md` (VoiceAnchor also sends `caller_voice`), `docs/evolution/doa-beam-lock-rebuild.md`, `docs/evolution/README.md`.

- [ ] **Step 1: Invoke the skill `writing-friday-how-it-works` with the Skill tool** and follow it.
- [ ] **Step 2: Update the page.** Names (reading, wake direction, release, re-aim), §1, §2 (release `caller_moved`), §3 (samples from the word window), §5 (from re-aim to release on a confirmed voice), §8 (log fields, `turn_direction`), §9 (item 2 is answered: the word is 2 polls wide at 6 Hz). Give the numbers of the spec with their limits. In evolution: what shipped, what stays open (two fixed beams at idle; re-aim on a confirmed voice).
- [ ] **Step 3: Run** `python3 -I scripts/check_how_it_works.py`. Expected: OK for all pages.
- [ ] **Step 4: Commit** `docs: wake direction window and release on a confirmed voice`

### Task 8: Final review and PR (coordinator)

- [ ] Whole-branch review (Opus) with `docs/review-checklist.md`; fix; `bash scripts/test-all.sh` green.
- [ ] `git fetch`, rebase on `origin/master`, run the tests again, push the branch, `python3 scripts/pr_check.py --body FILE`, open the PR as ready. The promotion gate is the one of the spec. No merge and no tag: they wait for the owner.
