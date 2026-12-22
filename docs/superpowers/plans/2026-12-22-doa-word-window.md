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
- Commit messages in English, ending with the attribution lines of the session
- Values: word window −0.70 s to 0.0 s; 2 readings; resultant 0.8; poll period 0.08 s; buffer 8.0 s; journal window 1.5 s.
- Values of the release: last 3.0 s of the turn; 5 readings; span 1.0 s; resultant 0.8; more than 45°; 80 % of the readings.

**Satellite tests run on this machine, as `scripts/test-all.sh` does**, with `nice` and 2 processes at most. (On the VM a subprocess of `test_satelite_ligacao` does not end and the class hangs.)

```bash
cd /config/dev/ha-friday-wt-doa/satellite/program
nice -n 19 python3 -m unittest -q test_doa
nice -n 19 python3 -m unittest -q test_satelite_ligacao.TestXvf3800Trava test_satelite_ligacao.TestDoisFeixesLigacao 2>&1 | grep -E '^(FAIL|ERROR|Ran|OK)'   # about 20 s
```

**"The full satellite set"** (Tasks 2, 3, 5, 6): about 3 minutes, so run it in the background and read the log at the end:

```bash
cd /config/dev/ha-friday-wt-doa/satellite/program && ls test_*.py | sed "s/.py$//" | nice -n 19 xargs -P 2 -I{} sh -c 'timeout 400 python3 -m unittest -q {} >"$TMPDIR/doa-{}.log" 2>&1 || echo "FAILED {}"'; echo end
```

Set `TMPDIR` to a new folder first (`export TMPDIR=$(mktemp -d /root/.claude/jobs/61bbeef6/tmp/t.XXXX)`) and remove it at the end.

Copy to the VM (voice gateway tests only):

```bash
VM=$(cat /config/.friday/vm)
rsync -az --delete --exclude __pycache__ --exclude .git ./ ${VM}:ha-friday-doa/
```

Voice gateway tests need the production image:

```bash
ssh "$VM" 'sudo docker run --rm --entrypoint /opt/pc/bin/python -e FRIDAY_LOCAL_CONFIG=/w/local.example.env -v $HOME/ha-friday-doa/voice_gateway:/w -w /w "$(sudo docker inspect --format {{.Config.Image}} friday)" -m unittest -q test_voice_gate test_satelite_modo'
```

## Review Focus

1. A second known voice speaks in the background: the beam stays with the person who opened the conversation. Tasks 4 and 5.
2. The connection opens late (arbitration, up to 0.3 s) while the TV speaks: the direction is the one of the word. Task 3.
3. The verdict arrives before the satellite closed the turn, or after another sound started: the turn with that id is judged, no other. Task 5.
4. The board returns NaN, infinity, a short list or nothing: silence, no crash, no lock. Tasks 1 and 2.
5. VoiceAnchor fails open, or the lock already ended: nothing happens, no write to the board. Tasks 4 and 5.

---

### Task 1: Direction in the word window (`doa.py`)

**Files:** Modify `satellite/program/doa.py` (constants, `Direcao`, `Regra`); Test `satellite/program/test_doa.py`; Create `satellite/program/fixtures/wake_polls.json` (**the coordinator already put it there**: a list of 99 `{"word_ms": int, "polls": [[ms, deg|null, energy|null], …]}`).

**Interfaces (produces):**

```python
JANELA_BUFFER_S = 8.0; JANELA_DIARIO_S = 1.5
PALAVRA_ANTES_S = 0.70; PALAVRA_DEPOIS_S = 0.0; MIN_LEITURAS = 2; RESULTANTE_MIN = 0.8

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
- The weight of a reading is `bruto[1]`. Without `bruto` the weight is 1.0. If `bruto` has an energy that is not finite, or is 0 or less, the poll is silence. An azimuth that is not finite (`math.isfinite`) is silence too, also in `registro_polls`.
- Keep the attribute names `_amostras` and `_polls`: tests clear them.
- `decidir(em)` reads the module constants at call time. It returns `None` when `n < MIN_LEITURAS` or `resultante < RESULTANTE_MIN`.
- `excluir` keeps its meaning: `(theta_rad, half_width_deg)`; those readings do not count.
- Remove `media`, `contar`, `contar_leituras`, `MIN_AMOSTRAS`, `FRACAO_MIN`, `TOLERANCIA_GRAUS`, `JANELA_DECISAO_S`. `direcao_da_palavra(direcao, em, tv, theta_a)` uses `decidir(em, …)`.
- `Regra.ultima_direcao` becomes: `free_deg`, `free_mean_deg`, `resultant` (2 decimals), `n_free`, `n_polls` (these from the word window), `word_ms` (`round((em - agora) * 1000)`), `window_ms` (`[start, end]` of the word window relative to `agora`), `poll_log` (last 1.5 s before `agora`), `processed_deg` (unchanged here; Task 2 removes it).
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
        for az, e in ((float("nan"), 1.0), (rad(90), float("inf")), (rad(90), float("nan")), (None, 1.0), (rad(90), -1.0), (float("inf"), 1.0)):
            d.alimentar(9.6, az, bruto=(az, e))
        self.assertEqual(d.medir(9.0, 10.0), doa.Medida(None, 0.0, 0, 6))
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
- [ ] **Step 4: Run `test_doa` and the two wiring classes.** In `test_satelite_ligacao.py` change only the assertions on the log fields (`free_deg` now exists with 2 readings; `n_free_2s` is gone) and the sample times that fall outside −0.70…0.0 s. In `test_wake_direction_lists_the_polls_of_the_window_and_the_mean_of_few_readings` the two readings now decide: `free_deg` and `free_mean_deg` are 109.8 (energies 0.04321 and 2.0). Expected: OK.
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
- `_satelite` in the tests feeds `s.doa_dir`: remove that line there and in each test that uses it.

- [ ] **Step 4: Run the full satellite set, then** `grep -rn "Reaponta\b\|reaim_ativo\|doa_dir\b\|processed_deg\|SELECTED_AZIMUTHS" satellite/program`. Expected: OK, and no hit in the program files.
- [ ] **Step 5: Commit** `feat(satellite): poll the free beam at 12.5 Hz and stop the blind re-aim`

### Task 3: The time of the word, for the lock and for the listen direction

**Files:** Modify `satellite/program/friday_satelite.py`; Test `test_satelite_ligacao.py`.

**Interfaces (produces):** the event value of a word has `valor["captured_at"]: float` (monotonic); `_instante_da_palavra(valor, agora: float) -> float` (static).

- `_valor_palavra` adds `captured_at = self._captured_at`, only when `_captured_at` is not `None`. The value travels with its own word: a second word that the arbitration drops cannot change the time of the first.
- `_instante_da_palavra(valor, agora)` returns `valor["captured_at"]` if `valor` is a dict, the value is a finite number and `0 <= agora - it <= 3.0`; if not, `agora`.
- `_travar_na_palavra(self, dois_feixes=False, valor=None)` calls `self.doa_regra.palavra(agora, em=self._instante_da_palavra(valor, agora))`. The `conectar` action gives it `arg`. Check that `captured_at` reaches `arg`; if the maestro copies named fields only, add this one.
- `captured_at` must not go out of the satellite: remove it from what `cfgmod.dados_conexao` sends and from the `evento` journal line. Add a test for both.
- The word inside a conversation (`palavra_corta` in `_despachar`) uses `self._instante_da_palavra(valor, agora)`.
- `_campos_feixe` runs in the capture thread, before `_valor_palavra`. It gives `_direcao_livre_graus` the time `self._captured_at` (or `time.monotonic()` when `None`).

- [ ] **Step 1: Write the failing tests** in `TestXvf3800Trava` (helper: feed `s.doa_livre.alimentar(t, rad, bruto=(rad, energy))`)
  - `test_the_lock_uses_the_time_of_the_word_not_of_the_connection`: with `agora = fs.time.monotonic()`, feed 178° (energy 1.0) at `agora-0.65` and `agora-0.55`, and 100° (energy 9.0) at `agora-0.15` and `agora-0.05`; `s._travar_na_palavra(valor={"captured_at": agora - 0.35})`; ring at 178 ± 1.
  - `test_an_old_word_time_is_not_used`: `captured_at` = `agora - 5`; 178° at `agora-0.3` and `agora-0.2`; locks at 178 ± 1 and `word_ms` is 0 (delta 20).
  - `test_the_word_value_keeps_the_capture_time`: `s._captured_at = 123.0`; `s._valor_palavra(False, "friday", 0.9)["captured_at"] == 123.0`. Repeat in a `subTest` with `"sexta_feira"`.
  - `test_the_listen_direction_uses_the_same_window`: two readings of 178° in the window of `s._captured_at = agora - 0.1`: `s._direcao_livre_graus(s._captured_at)` is 178 ± 1; with one reading it is `None`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full satellite set.** `test_satelite_feixe_escuta.py` has its own fake `DoaLivre`: adapt it to `decidir(em)`. Expected: OK.
- [ ] **Step 5: Commit** `feat(satellite): take the wake direction at the time of the word`

### Task 4: `caller_voice`, the voice of who opened the conversation (voice gateway and message)

Runs after Task 10 (identity).

**Files:** Modify `voice_gateway/voice_gate.py`, `voice_gateway/satelite_modo.py`, `voice_gateway/bot.py`, `satellite/program/conexao.py`, `docs/protocol.md`; Test `voice_gateway/test_voice_gate.py`, `voice_gateway/test_satelite_modo.py`, `satellite/program/test_conexao.py`.

**Interfaces:**
- Consumes: the answer of `score` has `identity: str | None` (Task 10). An old agent does not send it: `None`.
- Produces: `sm.msg_caller_voice(turn_id: int, turn_ended: bool) -> dict` returns `{"evento": "caller_voice", "turn_id": int, "turn_ended": bool}`.
- `PortaoDeVoz(..., voz_de_quem_chamou=None)`: `async voz_de_quem_chamou(turn_id: int, turn_ended: bool)`.
- `_Turno.identidades: dict[int, str]` (window index → identity, only when it is a non-empty str) and `_Turno.avisou_quem_chamou: bool`.
- `PortaoDeVoz._quem_abriu(self) -> str | None` and `PortaoDeVoz._e_quem_abriu(self, t, i: int) -> bool`.
- Satellite: `traduzir_rtvi` returns `("caller_voice", {"turn_id": int, "turn_ended": bool})`, or `None` when `turn_id` is not an int of 1 or more (a bool is not an int here). `turn_ended` is `True` only for the JSON value `true`.

Rules (owner, 22/12):
- `_quem_abriu()`: the identity of the best window of the first turn (`self._turno1`): the highest score among its windows with `score >= threshold` and an identity. `None` if there is none.
- `_e_quem_abriu(t, i)`: true only if `t` is not the first turn, `_quem_abriu()` is not `None`, window `i` is in the record of the turn, its identity is the same, and its score is `>= t.limiar + MARGEM_REFINO` (0.05).
- A match with the conversation anchor (`REFERENCIA`) or with a learned voice has no identity: it never sends the message. The turn itself goes on as today.
- The check runs in `_pontuar_depois`, after `_executar` of the verdict, under the same lock. The message goes out one time for a turn, for the first window that passes, only when `t.sem_aviso` is false and `t.pi_turno` is an int of 1 or more. `turn_ended` is `t.pi_parou`.
- It goes out in the background, like the verdict. An exception is logged and never breaks the turn.
- `bot.py` sends it with `avisar_pi`. The message `voice_gate`, the call to `sessao_turnos.on_gate`, the turn record, the profile growth and what reaches Gemini do not change.
- `docs/protocol.md`, section "Turn protocol", list "Gateway to satellite": the message, its fields, when it goes out, and that an old satellite ignores it. This file is the only place for the format.

- [ ] **Step 1: Write the failing tests**
  - `test_voice_gate.py`: `montar` gets `voz_de_quem_chamou` (default: appends `(turn_id, turn_ended)` to `self.de_quem_abriu`) and a `turno_da_pi` that gives ids. The fake score answer can carry `identity`. Threshold 0.25; the first turn is `ana` (identity `ana`, 0.60) unless the case says so. Cases for the follow-up: `ana` 0.40 → one message with `False`; the verdict after the Stop of the Pi → `True`; person `ana_2` with identity `ana` → one message; `ana` 0.29 → none, and the turn is still accepted; `ana` 0.30 → one message; window 0 at 0.27 and window 1 at 0.40 → one message; two windows at 0.40 → one message; `bruno` 0.60 → none; the conversation anchor → none, and the turn is still accepted; first turn with nobody → none; first turn with windows `ana` 0.40 and `bruno` 0.60 → the caller is `bruno`; the first turn itself → none; no `identity` in the answer → none; fail open → none; short → none; dropped → none; `reset_turn` before the verdict → none; no turn id → none; a callback that raises does not stop the audio.
  - The records of the turns (`self.registros`) are equal with and without `identity` in the answer.
  - `test_satelite_modo.py`: `self.assertEqual(sm.msg_caller_voice(3, True), {"evento": "caller_voice", "turn_id": 3, "turn_ended": True})`.
  - `test_conexao.py`: `turn_ended` `true`, `false`, absent and `"yes"` → `True, False, False, False`; `turn_id` absent, `0`, `"3"` and `true` → `None`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the voice gateway command above. `test_conexao` needs `aiohttp` and `av`: run it in the same container, with `-v $HOME/ha-friday-doa/satellite/program:/p -w /p`. Expected: OK, and not skipped.
- [ ] **Step 5: Commit** `feat(voice): tell the satellite when the caller of the conversation speaks again`

### Task 5: Release when the caller speaks from another place

**Files:** Modify `satellite/program/doa.py`, `satellite/program/friday_satelite.py`; Test `test_doa.py`, `test_satelite_ligacao.py`.

**Interfaces:**
- Consumes: `Direcao.medir`, `Direcao.leituras`, `registro_polls`, event `("caller_voice", {"turn_id", "turn_ended"})`, `_instante_da_palavra`.
- Produces, in `doa.py`:

```python
TURNO_JANELA_S = 3.0; SOLTA_MIN_LEITURAS = 5; SOLTA_SPAN_S = 1.0; SOLTA_GRAUS = 45.0; SOLTA_FRACAO = 0.8

class DirecaoDoTurno:
    """The last 3 turns of the conversation, by turn id."""
    pendente: int | None                                   # id of a turn to judge when it closes
    def comecou(self, t: float, turn_id: int | None) -> None  # a new id opens a turn; the id that is open does nothing
    def parou(self, t: float, pausa_s: float) -> int | None   # closes the open turn at max(start, t - pausa_s); returns its id
    def zerar(self) -> None
    def conferir(self, direcao: Direcao, agora: float, theta_a: float, turn_id: int, turno_acabou: bool) -> dict | None
```

- `conferir` uses only the turn with `turn_id`. No such turn: `None`. The turn is open and `turno_acabou` is true (the server knows of the end first): `pendente = turn_id`, `None`.
- Window: `[max(start, end - 3.0), end]`; `end` is `agora` for an open turn.
- Result, first match: `few_readings` (n < 5, or less than 1.0 s between the first and the last reading); `scattered` (resultant < 0.8); `near` (mean at 45° or less from `theta_a`); `mixed` (less than 80 % of the readings at more than 45°); `moved`.
- `few_readings` on an open turn also sets `pendente = turn_id`. Each other call clears `pendente`.
- Dict: `{"turn_id", "result", "to_deg", "off_deg", "resultant", "n", "span_ms", "far", "poll_log"}`. Degrees with 1 decimal in 0–360, `far` = share with 2 decimals, `None` where there is no reading, `poll_log` = the polls of the window relative to `agora` (the last 40 at most).

Wiring in `friday_satelite.py`:
- `self.fala_dir = doa.DirecaoDoTurno()`; `zerar()` in `_comecar_dois_feixes` and at `parada`.
- **Open and close where the window of the bot opens and closes**, not at `fala_comecou`/`fala_parou`: the first turn has no `fala_comecou`, and room sound during her answer has one. In `_agir("avisar_bot", …)`, after the message goes out and only with `dois_feixes`: `speech_started` → `comecou(now, turn_id of the message)`; `speech_stopped` → `_fechar_fala()`.
- `fim_decidido` sends no message: call `_fechar_fala()` in `_despachar` for it.
- `_fechar_fala()`: `parou(now, self._pausa_fim)`, `self._pausa_fim = 0.0`, then, if `pendente` is the id that closed, `_conferir_fala(id, True)`.
- `self._pausa_fim` is the silence that ended the turn, in seconds. The capture thread stores it before it posts the event: a decision → `df.silencio_s` read before `df.encerrar()` in `_turnos_antes`; `fala_parou` → `0.0` if `df.parou_por_teto`, else `df.para_apos * 0.08`. A stop that the program sends by itself has 0.0. `speech_started` sets it to 0.0.
- `caller_voice` is handled at the top of `_despachar`, with `return`: it never reaches the maestro. It calls `_conferir_fala(valor["turn_id"], valor["turn_ended"])`.
- `_conferir_fala`: returns if there is no board, no `dois_feixes`, no lock or no `theta_a`. If `conferir` gives `None` it prints nothing and returns. If not, it prints `{"turn_direction": {**r, "beam_a_deg": …}}`. With `moved`: `self.doa_trava.soltar("caller_moved")` and `self.anel.fixar_direcao(None)`.
- `_reapontar`: if the lock is off and `self.doa_regra.dois_feixes_ativo` is true (this conversation had a lock), it locks again with `self.doa_trava.travar(theta, …)` (TV pair as in `Regra._palavra_dois_feixes`) and sets the ring. A conversation that never locked stays as today. The summary then shows the data of the last lock only (accepted in the spec).

- [ ] **Step 1: Write the failing tests**
  - `TestDirecaoDoTurno` in `test_doa.py`, with polls each 0.1 s: 2 s at 270° with the beam at 178° → `moved`, `off_deg` 92; at 210° → `near`; 4 readings → `few_readings`; 6 readings in 0.5 s → `few_readings`; half at 270° and half at 178°, same energy → `scattered`; 70 % at 270° with energy 1 and 30 % at 178° with energy 0.1 → `mixed`; a turn of 6 s, first 3 s at 178° and last 3 s at 270° → `moved`; across 0° (beam 350°, voice 20°) → `near`; turn 2 closed, turn 3 open at 100°, `conferir(turn_id=2)` → judges turn 2; turn 2 open and `turno_acabou=True` → `None` and `pendente == 2`; an unknown id → `None`; a pause of 2.0 s with the TV at 100° at the end does not count; `comecou` two times with the same id keeps the first start; after `zerar()` → `None`.
  - `TestDoisFeixesLigacao` (beam at 45°): caller at 150° → lock off, `motivo_soltura == "caller_moved"`, ring without direction, `AEC_FIXEDBEAMSONOFF [0]` written, conversation still open; near → no write; `caller_voice` with the lock off → no write and no line; an id of no turn → no write, no line, no error; few readings on an open turn → checked again when the turn closes; the answer closes the mic while the caller still speaks, then the verdict → judged at once; the verdict with `turn_ended` before `fim_decidido` → judged when `fim_decidido` comes; sound at 100° during her answer, then a turn from the beam → `near`; after a release, "Friday" over her answer locks on the new place; a `pi_unlocked` conversation does nothing; the summary says `release == "caller_moved"`; the maestro never gets `caller_voice` (`mock` on `maestro.evento`).
  - `TestXvf3800Trava`: on the Jabra, `self.s.evento("caller_voice", {"turn_id": 1, "turn_ended": False})` does nothing.
  - `test_turn_protocol.py` or the class that tests `_turnos_antes`: a decision after 0.6 s of silence stores `_pausa_fim` 0.6 (delta 0.08); the 2.0 s fallback stores 2.0; a ceiling cut stores 0.0.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full satellite set.** Expected: OK.
- [ ] **Step 5: Commit** `feat(satellite): release the beam when the caller speaks from another place`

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

class PlacaSimulada(lig.LinkFalso):      # import test_satelite_ligacao as lig (a `from` import runs its tests again)
    falhas_leitura = 0
    # read(): the last value written to that register, None if there is none (the lock reads OP_L back)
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

Setup of each scenario:
- Patch `fs.time` with `Relogio` and `fs.DIRECOES` with a temporary file. Set `s.doa_trava._relogio = relogio.monotonic`, `s.cfg["tv_azimuth_deg"] = None` and `s.maestro.mudo = False` (if not, "Friday" over her answer does nothing).
- The word: `s._captured_at = t_word; s.evento("palavra", s._valor_palavra(False, name, 0.9))`, then `s.evento("conectou")`. Unless the table says so, the voice of the word sounds from `t_word - 0.70` to `t_word - 0.10` with energy 1.0.
- Follow-up turn: her answer (`ela_comecou`, `resposta_completa`, `ela_parou`), then `fala_comecou`, `fala_parou` with the pause of the detector, and `caller_voice` with the `turn_id` that `speech_started` sent. `voice_gate` verdicts go in as the event of the maestro.
- "Alternating" sounds: pieces of 80 ms, TV first, in even number, over a word of 0.72 s.

- [ ] **Step 1: Write the bench with these scenarios** (beam tolerance ±10°; sofa 178°, door 120°, corridor 270°, TV 100°)

| # | Scenario | Expected |
|---|---|---|
| 1 | Quiet room, word from the sofa | locked 178 |
| 2 | TV on (energy 0.3) under a voice with energy 1.0, both all the time | locked 178 |
| 3 | TV as loud as the voice, alternating during the word | no lock |
| 4 | TV (energy 3) until `t_word - 0.72`, then only the word | locked 178 |
| 5 | TV (energy 3) from `t_word + 0.02`; the connection opens at `t_word + 0.35` | locked 178 |
| 6 | Word from 355°, then 5° | locked 0 |
| 7 | One reading only | no lock |
| 8 | Sound with energy 0 | no lock |
| 9 | USB fails during the word | no lock, the conversation opens |
| 10 | Each wake word (`friday`, `sexta_feira`) from the door | locked 120, same log fields |
| 11 | The caller stays, one follow-up of 3.5 s | locked, `near` |
| 12 | The caller is 30° away | locked, `near` |
| 13 | Sofa → corridor, follow-up of 3.5 s | released `caller_moved` |
| 14 | Sofa → door, follow-up of 3.5 s | released `caller_moved` |
| 15 | A turn of 3.0 s while the caller moves (178° → 270°), verdict after the stop; then a turn of 3.5 s from 270° | locked after the first, released after the second |
| 16 | TV turn of 2 s in the follow-up; `dropped_after_stop` less than 5 s after her answer ended; no `caller_voice` | locked |
| 17 | The caller on the sofa and the TV as loud, alternating | locked, `scattered` |
| 18 | The caller on the sofa, the TV louder in all the turn | released (known limit); the conversation stays open and the next turn goes to the server |
| 19 | Move with a follow-up under 1.5 s (`short`, no `caller_voice`) | locked |
| 20 | Move; the verdict comes 0.8 s after the turn, with the TV already in a new turn | released, by the id of the first turn |
| 21 | Verdict early with few readings; the rest of the turn shows the move | released at the end of the turn |
| 22 | After 13, "Friday" from the corridor over her answer | locked 270 |
| 23 | `cerebro_pendente` 1 keeps the conversation open, `s.tique()` each second for 95 s | released `ceiling90`; a later `caller_voice` writes nothing |
| 24 | Conversation with no lock, `caller_voice` from anywhere | no lock, no write |
| 25 | After a release, the conversation closes and a new word comes from the sofa | locked 178, clean summary |
| 26 | Another known voice speaks a full turn from the corridor (verdict `accepted`, no `caller_voice`) | locked 178 |
| 27 | The caller (energy 1.0) and another person in the corridor (energy 1.0) speak at once, alternating; `caller_voice` | locked, `scattered` or `mixed` |
| 28 | After 26, the caller speaks from the sofa | locked, `near`: the turn of the other voice does not count |
| 29 | Follow-up closed by the 2.0 s fallback with the TV in the pause; the caller moved | released |
| 30 | A caller with no enrolment, accepted by the conversation anchor, moves (no `caller_voice`) | locked |
| 31 | The caller says 1.2 s from the sofa, then the TV (energy 3) goes on with the turn still open; the verdict comes 3.3 s after the start | locked, `mixed` |
| 32 | The voice of the word sounds only from `t_word - 0.70` to `t_word - 0.40`, then silence | locked 178 |

- [ ] **Step 2: Run it.** Expected: 32 scenarios OK in less than 60 s. Each scenario also checks that the last board state is coherent: locked = `ONOFF 1`, `OP_R 7 0`, `OP_L 6 0`; released = `ONOFF 0`, `OP_R 7 3`, `OP_L 8 0`.
- [ ] **Step 3: Prove that the bench can fail.** Set `doa.SOLTA_GRAUS = 200` by hand: scenarios 13, 14, 15, 18, 20, 21, 29 and 31 fail, and 22 and 25 can fail. Set `PALAVRA_ANTES_S = 3.0`: scenario 4 fails, and 2 can fail. Set it to 0.3: scenario 32 fails. Put the values back. Report both results.
- [ ] **Step 4: Run the full satellite set.** Expected: OK.
- [ ] **Step 5: Commit** `test(satellite): desk bench of the beam lock on the real program`

**Coordinator, after the review of Task 6:** copy only `doa.py` and `xvf_link.py` of the branch to a temporary folder on the MK2 and run the real `ler_continuo` for 30 s, read only, beside the running program. Pass: 11 polls/s or more, 0 failures, no overrun in the journal. Remove the folder.

### Task 7: Documentation

**Files:** Modify `docs/how-it-works/direction-of-arrival.md`, `docs/how-it-works/voice-turns-and-identity.md`, `docs/how-it-works/README.md` (index row), `docs/evolution/doa-beam-lock-rebuild.md`, `docs/evolution/README.md`; Create `docs/research/2026-12-22-doa-word-window/` (the coordinator puts the raw files there).

- [ ] **Step 1: Invoke the skill `writing-friday-how-it-works` with the Skill tool** and follow it.
- [ ] **Step 2: Update the pages.** One fact in one place:
  - `direction-of-arrival.md` holds the mechanism. Keep the section numbers (`satellite-settings.md` links to §6). Names (reading, wake direction, release, re-aim), §1, §2 (release `caller_moved`), §3 (samples from the word window), §5 (title "Release when the caller moves"; the re-aim after her answer is out; "Friday" over her answer still moves the beam), §8 (log fields, `turn_direction`), §9 (remove item 2: the word is 2 polls wide at 6 Hz; check each "(§9, item N)"). Give the numbers of the spec with device, period and limits.
  - `voice-turns-and-identity.md` §3: the identity (two enrolments of one person stay on purpose; 0.70; what it does not change) and who counts as the caller for `caller_voice`, with links to `docs/protocol.md` (format) and to the direction page (what the satellite does). §3.1: the conversation anchor comes from the first turn, not from the wake word alone, and a caller with only the anchor goes on with the conversation but does not release the beam. Say that a second known voice still reaches the assistant as a turn, as before.
  - Evolution: what shipped; what stays deferred (lock on θL, TV sector); what is open (two fixed beams at idle, re-aim on a confirmed voice).
  - The feature has no owner-given name: do not invent one.
  - Research `README.md`: index of the files and a link to the page.
- [ ] **Step 3: Run** `python3 -I scripts/check_how_it_works.py`. Expected: OK for all pages. Run `python3 scripts/sweep.py docs/`. Expected: clean.
- [ ] **Step 4: Commit** `docs: wake direction window and release when the caller moves`

### Task 8: Final review and PR (coordinator)

- [ ] Whole-branch review (Opus) with `docs/review-checklist.md`; fix; `bash scripts/test-all.sh` green.
- [ ] Desk check pilot (Task 9). A defect that it finds in the product is fixed and reviewed before the PR.
- [ ] `git fetch`, rebase on `origin/master`, run the tests again, push the branch, `python3 scripts/pr_check.py --body FILE`, open the PR as ready. The promotion gate is the one of the spec. No merge and no tag: they wait for the owner.

### Task 9: Desk check pilot (coordinator; after the final review, before the PR)

Owner, 22/12: approved with these criteria. The rule goes in the documented process only after the result.
A desk check here is the classic one: a reader follows the real code by hand, with given inputs, and writes the value of each variable. It runs nothing. It is not the bench of Task 6.

- [ ] **Step 1: Fix the material before any run.** 3 or 4 pure functions of the final code (candidates: `Direcao.medir`/`decidir`, `DirecaoDoTurno.conferir`, `DirecaoDoTurno.parou`, `_instante_da_palavra`), and 8 inputs in total: normal, limit and error. The expected result of each input comes from the spec, not from the code. Write them in a file and commit it.
- [ ] **Step 2: Plant 6 defects**, one for each copy of a function, in a temporary folder outside the repo. Each defect changes the result of at least one of the 8 inputs (check by running it). Do not tell the reader that defects can be there.
- [ ] **Step 3: Readers (Haiku, clean context, not the implementer).** Each gets one function with the functions it calls, and the inputs. No expected result, no tool that runs code. It fills a table for each input: step, line, condition, variables, output. "I do not know" is a valid answer. No line is skipped.
- [ ] **Step 4: Compare by script.** Record the real values of each line with `sys.settrace`. Compare them with the table line by line, and the output with the expected result.
- [ ] **Step 5: Confirm each difference by running the code** before any change.
- [ ] **Step 6: Decide.** A defect counts as found if the output of the table differs from the expected result for the reason of the defect. A false alarm is a difference on correct code that the real run does not confirm.
  **Pass: 4 or more of the 6 defects, and 1 false alarm or less in the 8 inputs on the correct code.** If Haiku fails, do it one time with Sonnet. If Sonnet fails too, there is no rule: say so.
  These limits are our choice. No paper gives them.
- [ ] **Step 7: Report to the owner** with the count, the cost in tokens and what the check found that tests and reviews did not. Only after his decision, write the synthesis in the process of the repo.

### Task 10: One identity for the enrolments of the same person (server agent; runs before Task 4)

Owner, 22/12: two enrolments of the same person stay as they are, on purpose: each one gives its own score, and the best one wins. Only the answer to "who is it?" is joined.

**Files:** Modify `agents/server/friday_server_agent/speaker_gate.py`; Test the test file of this module in `tests/agents/`.

**Interfaces (produces):**

```python
SAME_PERSON_COS = 0.70   # two guided enrolments of one satellite at or over this are one person (owner, 22/12)
def identities(profiles: dict[str, dict]) -> dict[str, str]   # profile name -> identity
```

- `identities`: profiles whose `vector` has cosine `>= SAME_PERSON_COS` are in one group; groups join through a common member; the identity is the first name of the group in alphabetical order. A profile alone has its own name. Vectors of different length never join. It compares the enrolment (`vector`), not the growth (`online`).
- `score` adds `"identity"` to its answer: the identity of `best` when `best` is an enrolled profile and `person` is not `REFERENCE_PERSON`; if not, `None`. Without the model the answer stays `{"available": False}`.
- `scores`, `best`, `score`, `person`, `threshold`, `vector`, `refine`, the growth, the learned voices, the files and the notices do not change. Nothing is written to disk.

- [ ] **Step 1: Write the failing tests:** two profiles at cosine 0.84 → one identity, the first name in order; at 0.69 → two; exactly 0.70 → one; A–B 0.8 and B–C 0.8 with A–C 0.5 → one group; different lengths → two; one profile → its name; none → `{}`. `score`: `best` is the second enrolment → `person` is that name and `identity` is the group; a learned voice wins → `identity` is `None`; accepted by the reference → `None`; the other fields are equal to the answer before the change.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `FRIDAY_TEST_DIR=ha-friday-doa-agents bash scripts/test.sh tests/agents`. Expected: OK.
- [ ] **Step 5: Commit** `feat(agent): one identity for the enrolments of the same person`
