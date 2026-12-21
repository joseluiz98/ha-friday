# Wake threshold: daily apply of the night result — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The wake word threshold of an automatic word follows the VM's night result within one day, with no voice learning; the VM always has the installed verifier.

**Architecture:** The VM stamps each night result with the sha256 of the verifier it measured. A new pure module on the Pi (`limiar_diario.py`) decides, per word, what the morning step does (upload / apply / nothing). The satellite program runs that step each day at 06:15 (retries every 30 min until 09:30 when busy), reusing the agent loopback routes that already exist. An end-to-end test runs the real code of every hop; a desk-check record traces one learning by hand.

**Tech Stack:** Python 3 (satellite program: stdlib + unittest; agents: aiohttp, pytest-style unittest), existing repo scripts.

**Spec:** `docs/superpowers/specs/2026-12-19-wake-threshold-daily-apply-design.md` (read it whole first). Background: `docs/how-it-works/voice-turns-and-identity.md` §2.

## Global Constraints

- Worktree: `/homeassistant/dev/ha-friday-wt-wtdaily`, branch `fix/wake-threshold-daily-apply` (from origin/master). Never edit `/config/dev/ha-friday` or production.
- Time: daily step at **06:15** local; if a conversation or a voice learning is open, retry every **30 min** until **09:30**; then wait for the next day. At most one apply per word per day.
- A manual threshold (`limiar_palavra_manual` for friday, `limiar_manual` for an extra word) never changes.
- The threshold is written with **2 decimals** (`round(x, 2)`), as `palavras.mudancas_de_config` does.
- Apply only when the result's `verifier_sha256` equals the sha256 of the installed verifier file (`palavras.verificador_de(word)`). No match or no sha: upload again, change nothing.
- No change to the night rule (`choose`, `rates`, 0.03 fires/h, 95% brake, 34 h). No new Home Assistant setting. Voice learning behaviour unchanged.
- Notice when the value changes: the existing `wake_threshold_changed` (`word`, `old`, `new`, `rate`), emitted by the program as today (`self.emissor.emitir("aviso", ...)`). No notice when nothing changes.
- Code comments in the style of the file (Portuguese in the satellite program, English in agents). Never log tokens.
- Tests: satellite program `cd satellite/program && python3 -m unittest -q`; agents per `tests/agents/`; full run only as `FRIDAY_TEST_DIR=ha-friday-wt-wtdaily scripts/test-all.sh` (must end ALL GREEN).
- Commits in English, last line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not bump the version, do not write release notes (owner decides the version).

## Review Focus

1. Program busy at 06:15 every 30 min until after 09:30 (long conversation) → no apply that day, one journal line "skipped: busy", tries again next day. (Task 3 test)
2. Word with no installed verifier file (never learned, e.g. "sexta_feira" before its first learning) → nothing uploaded, nothing applied, reason "no verifier". (Task 2 test)
3. Agent/VM unreachable (`_agente` returns `{"ok": False}` with another error) → nothing changes, no upload storm: at most one upload per word per day. (Task 2 + Task 3 tests)
4. Result for the old verifier after a new learning replaced the file (sha mismatch) → upload, no apply. (Task 2 test + Task 4 e2e)
5. Program restarts after applying at 06:15 → it does not apply or notify again the same day (state file survives restart). (Task 3 test)

---

### Task 1: VM result carries the verifier sha256

**Files:**
- Modify: `agents/server/friday_server_agent/wake_rates.py` (`run_queued`, around line 392–396)
- Test: `tests/agents/test_wake_rates.py`

**Interfaces:**
- Produces: every saved result dict (and so `GET /v1/training/wake_rates`) has `"verifier_sha256": <hex of sha256 of the queued verifier.pkl bytes>`.

- [ ] **Step 1: Write the failing test** `test_result_has_verifier_sha256`: queue a job with `queue_job(...)` (verifier bytes `b"v1"`), run `run_queued(runner=lambda *a: {"ok": True, "hours": 40, "rates": {}, "calls": 0}, queue=..., results=..., now=...)` (use the parameters the existing tests pass), then `assert result_of(sat, "friday", results)["verifier_sha256"] == hashlib.sha256(b"v1").hexdigest()`.
- [ ] **Step 2: Run it, expect FAIL (KeyError).**
- [ ] **Step 3: In `run_queued`, add `verifier_sha256=hashlib.sha256(verifier).hexdigest()` to the `out = dict(out, ...)` line.**
- [ ] **Step 4: Run the file's tests, expect PASS.**
- [ ] **Step 5: Commit** `feat(server): wake rates result names the verifier it measured`.

### Task 2: Pure decision of the morning step (`limiar_diario.py`)

**Files:**
- Create: `satellite/program/limiar_diario.py`
- Modify: `satellite/program/palavras.py` (add `mudanca_de_limiar`)
- Test: `satellite/program/test_limiar_diario.py`

**Interfaces:**
- Consumes: `verificador.escolher_limiar(sala, anterior, manual) -> (limiar, motivo)` (unchanged), `palavras.limiar_em_uso(cfg, palavra)`, `palavras.verificador_de(palavra)`.
- Produces:
  - `palavras.mudanca_de_limiar(cfg, palavra, valor) -> dict` — changes for `cfgmod.validar_mudancas`: friday → `{"limiar_palavra": round(valor, 2)}`; extra → `{"palavras_extras": [...]}` with only that word's `limiar` replaced (rounded). Never touches `verificador` or the manual marks.
  - `limiar_diario.sha256_de(caminho) -> str | None` (None when the file is missing).
  - `limiar_diario.decidir(cfg, palavra, sha_instalado, resposta) -> dict` where `resposta` is what `_agente("/v1/local/wake_rates/result", {"word": p})` returned. Returns one of:
    - `{"acao": "nada", "motivo": "manual"}` — manual threshold (checked first).
    - `{"acao": "nada", "motivo": "sem verificador"}` — `sha_instalado is None`.
    - `{"acao": "enviar", "motivo": "vm sem verificador"}` — `resposta == {"ok": False, "error": "none"}`.
    - `{"acao": "nada", "motivo": "vm fora: <error>"}` — any other `ok: False`.
    - `{"acao": "enviar", "motivo": "outro verificador"}` — `resposta.get("verifier_sha256") != sha_instalado` (missing counts as different).
    - `{"acao": "aplicar", "anterior": a, "novo": round(n, 2), "taxa": proposal.rate}` — `escolher_limiar(resposta, anterior, False)` gives `(n, None)` and `round(n,2) != anterior` (anterior None counts as different).
    - `{"acao": "nada", "motivo": <motivo of escolher_limiar, or "mesmo valor">}` — otherwise.
  - `limiar_diario.HORA_INICIO = (6, 15)`, `HORA_FIM = (9, 30)`, `REPETIR_S = 1800`.
  - `limiar_diario.na_janela(agora: datetime) -> bool` — True from 06:15 to 09:30 inclusive.

- [ ] **Step 1: Write failing tests** in `test_limiar_diario.py` (one test per `decidir` branch above, plus):
  - `test_manual_vence_tudo`: cfg with `limiar_palavra_manual: True` and a result with a new value → `acao == "nada"`, `motivo == "manual"`.
  - `test_aplica_com_duas_casas`: anterior 0.5, proposal threshold 0.30000000000000004, sha equal → `{"acao": "aplicar", "anterior": 0.5, "novo": 0.3, ...}`.
  - `test_mesmo_valor_nao_aplica`: proposal 0.5, anterior 0.5 → `acao == "nada"`.
  - `test_motivo_da_sala_passa`: proposal `{"threshold": None, "reason": "room_audio"}` → `motivo` equals `verificador.MOTIVOS_SALA["room_audio"]`.
  - `test_mudanca_de_limiar_extra_so_mexe_no_limiar`: cfg with extras `[{"nome": "sexta_feira", "limiar": 0.5, "verificador": "x", "limiar_manual": False}, {"nome": "outra", "limiar": 0.4}]` → only `sexta_feira.limiar` changes, `verificador` and the other entry stay.
  - `test_janela`: 06:14 False, 06:15 True, 09:30 True, 09:31 False.
  - `test_sha256_de_arquivo_ausente` → None.
- [ ] **Step 2: Run, expect FAIL (module missing).** `cd satellite/program && python3 -m unittest -q test_limiar_diario`
- [ ] **Step 3: Implement** the functions above. Keep the module pure (no network, no global config); import `verificador` lazily if it pulls heavy deps (check its imports; the test module must run without numpy).
- [ ] **Step 4: Run, expect PASS; run the whole satellite program suite, expect OK.**
- [ ] **Step 5: Commit** `feat(satellite): pure decision for the daily wake threshold step`.

### Task 3: Wire the daily step into the satellite program

**Files:**
- Modify: `satellite/program/friday_satelite.py` (a new method `_limiar_diario_passo` + its periodic call; constants near `LIMIAR_ESTADO`, line ~69)
- Test: `satellite/program/test_limiar_diario.py` (a second TestCase with a fake program object) or the existing test file of the program loop, whichever already fakes `Programa`/`_agente`.

**Interfaces:**
- Consumes: Task 2 functions; `self._agente(rota, corpo)`; `cfgmod.validar_mudancas`, `cfgmod.gravar(CFG, ...)`, `self.ao_mudar_config(novo, origem="config")`; `self.emissor.emitir("aviso", {...})`; busy = an open conversation (`self._conversa_escuta` or the attribute the program uses for "conversation open") or `self.vozes.ocupado`.
- Produces:
  - `LIMIAR_DIARIO_ESTADO = "/home/jose/satelite/estado/limiar_diario.json"` (same folder as `LIMIAR_ESTADO`): `{"<palavra>": "<YYYY-MM-DD of the last day handled>"}`.
  - `Programa._limiar_diario_passo(agora: datetime) -> list[dict]` — returns the decisions taken (for tests and the journal).

Behaviour:
- Runs from the program's existing periodic loop (find the loop that already samples every few seconds/minutes, e.g. the `resumo` sampling near line 1718, and call it at most every `REPETIR_S`), in a thread (`asyncio.to_thread` or the program's executor), never on the capture loop.
- Outside `na_janela(agora)`: do nothing. Busy: one journal line `{"limiar_diario": "ocupado"}` per attempt, nothing else.
- For each word of `palavras.todas(self.cfg)` not yet handled today (state file): `decidir(...)`;
  - `enviar`: `self._agente("/v1/local/wake_rates", {...})` with the same body the learning sends (`word`, `verifier` = `palavras.verificador_de(p)`, `model`, `voice_threshold`, `previous` = threshold in use, `words`, `device`); mark the day handled.
  - `aplicar`: `novo = cfgmod.validar_mudancas(self.cfg, palavras.mudanca_de_limiar(self.cfg, p, d["novo"]))`, `cfgmod.gravar(CFG, novo)`, `self.ao_mudar_config(novo, origem="config")`, emit `{"aviso": "wake_threshold_changed", "word": pw.nome_falado(p), "old": d["anterior"], "new": d["novo"], "rate": d["taxa"]}`; mark handled. If saving raises: no notice, do not mark (retry in 30 min).
  - `nada` with motivo starting `"vm fora"`: do not mark (retry); any other `nada`: mark handled.
  - Print one JSON journal line per word: `{"limiar_diario": p, "acao": ..., "motivo"/"novo": ...}`.
- Note: the upload body's `verifier`/`model` paths must be what `agents/satellite/friday_satellite_agent/wake_rates._read` accepts (files only from the models folder): use the same values the learning passes (`modelos.get(palavra)` and the verifier path), check `_read` before writing.

- [ ] **Step 1: Write failing tests** with a fake program (no audio): `test_ocupado_nao_faz_nada`, `test_aplica_grava_e_avisa_uma_vez` (two calls the same day → one `gravar`, one notice), `test_reinicio_no_mesmo_dia_nao_repete` (new fake program instance reading the same state file), `test_vm_fora_tenta_de_novo` (first call `{"ok": False, "error": "TimeoutError"}`, second call 30 min later applies), `test_falha_ao_gravar_sem_aviso`, `test_fora_da_janela`, `test_envia_quando_vm_sem_verificador` (asserts the upload body fields).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the method, the constant and the periodic call.
- [ ] **Step 4: Run the satellite program suite, expect OK.**
- [ ] **Step 5: Commit** `feat(satellite): apply the night wake threshold each morning`.

### Task 4: End-to-end test and desk-check record

**Files:**
- Create: `tests/e2e/test_wake_threshold_daily_e2e.py` (or under `tests/agents/` if `tests/e2e` is not collected by `scripts/test-all.sh`: check how test-all collects `tests/` and put it where it runs)
- Create: `docs/superpowers/sdd/2026-12-19-wake-threshold-daily-apply/desk-check.md`

**Interfaces:** consumes Tasks 1–3; produces no code API.

The test runs the real code of each hop, in one process, with temp folders:
1. **Samples → verifier.** Use the real learning code path that produces `modelo_tmp` (`treino_verificador`), fed with the smallest sample set the existing learning tests already use (see `satellite/program/test_treino_palavras.py` and `test_verificador.py`). If the real training needs models or libraries that the test environment lacks, record that in the desk-check, and use instead a verifier file produced once by the real training on the VM (store it as a small test fixture only if it holds no household audio; synthetic samples only). Assert the file exists and compute its sha256.
2. **Upload.** Call `friday_satellite_agent.wake_rates.upload(updater_fake, body)` where `updater_fake.settings()` points to an aiohttp test server running `friday_server_agent.wake_rates.add_routes(app, check=lambda sat, tok: True, queue=tmp, results=tmp, hours_of=lambda s: 40.0)`. Assert `{"ok": True, "queued": True, "hours": 40.0}`. (Use the test server's plain http URL; if `_ssl(fingerprint)` blocks plain http, fake `updater.http._ssl` to return `False`.)
3. **Night pass.** `run_queued(runner=fake_runner, queue=tmp, results=tmp, ...)` where `fake_runner` returns the output of the **real** `rates(fires, scores, ["friday"], hours=40.0, ths)` for a canned fires/judge set built so that `choose` gives threshold 0.3 (e.g. TV fires at scores 0.22–0.28 above 0.03/h, calls at ≥0.35). Assert the saved result has `proposal.threshold == 0.3` and `verifier_sha256` equal to step 1.
4. **Morning.** A fake program (as in Task 3) whose `_agente` forwards to the real satellite agent functions (`wake_rates.result` / `upload`) against the same test server; `cfg["limiar_palavra"] = 0.5`, automatic; `agora = 06:15`. Assert: config written with `limiar_palavra == 0.3`, one `wake_threshold_changed` notice `{old: 0.5, new: 0.3}`, journal line `acao == "aplicar"`.
5. **Other paths:** (a) empty results folder → the morning step uploads (VM "none"), no config change; (b) replace the verifier file with other bytes → sha mismatch → upload, no apply; (c) `limiar_palavra_manual: True` → nothing.

- [ ] **Step 1: Write the e2e test; run it; fix every failure in the code of Tasks 1–3 (not in the test) until it passes.**
- [ ] **Step 2: Desk check.** Trace the same learning by hand, hop by hop, in `desk-check.md`: for each hop a row `| Hop | File:function (line) | Input | Output | OK / bug |`, with the real values of the e2e run (thresholds, sha prefix, hours, proposal, config before/after, notice). Read each function in full while tracing (not only the lines the test touches). For each bug found: fix it in this branch with its own test, and list it in a "Bugs found" section (what, where, fix commit). End with "Not covered" (what the desk check could not run: real Docker containers, the Pi 3 timing, a real phone notice).
- [ ] **Step 3: Run `FRIDAY_TEST_DIR=ha-friday-wt-wtdaily scripts/test-all.sh`, expect ALL GREEN.**
- [ ] **Step 4: Commit** `test: end-to-end desk test of the daily wake threshold` (and the bug fixes in their own commits).

### Task 5: Documentation and PR

**Files:**
- Modify: `docs/how-it-works/voice-turns-and-identity.md` §2 (steps 2 and 7; Conditions; Notices: the threshold-changed notice is now also sent by the morning step; Decision log line: "Applied" stays false on the VM, the Pi notice tells the owner).

- [ ] **Step 1: Invoke the skill `writing-friday-how-it-works` with the Skill tool and follow it.** Write: step 2 "after a voice learning, and each morning when the VM has no verifier or another verifier"; step 7 "each morning at 06:15 (retries every 30 min until 09:30 when a conversation or a voice learning is open), and at a voice learning"; the safety line "the morning step has no new voice; its safety is the night brake". Bump "Last change" to the day of the commit. Run `python3 -I scripts/check_how_it_works.py`, `python3 scripts/sweep.py docs/`, `python3 scripts/public_surface.py` (all OK).
- [ ] **Step 2: Commit** `docs: the wake threshold follows the room each morning`.
- [ ] **Step 3:** `git fetch origin && git rebase origin/master`, run test-all again (ALL GREEN), push, `gh pr create` READY (not draft), English title "fix: apply the night wake threshold each morning", body: what changed, the e2e result, link to `desk-check.md` with its "Bugs found" list, "No version bump / release notes: owner decides. Release notes line for Behaviour changes: The wake word threshold now follows the room each morning, with no voice learning." Body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
