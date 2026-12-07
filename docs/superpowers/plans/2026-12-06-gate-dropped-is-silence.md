# Dropped Audio Counts as Silence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A segment the voice gate drops stops holding the satellite's conversation open, using the quiet-room timers.

**Architecture:** The gateway sends one notice per gate verdict over the existing RTVI server message. The satellite state machine records when the quiet began and, on a drop, restores that deadline. A replay of the 06/12 incident is written first and proves both the failure and the fix.

**Tech Stack:** Python; pipecat (voice gateway, tests run in the friday image on the VM); pure-Python `maestro` on the satellite.

**Spec:** `docs/superpowers/specs/2026-12-06-gate-dropped-is-silence-design.md`

## Global Constraints

- No new parameter, setting, constant in seconds, entity or switch.
- Durations are read from `self.a.continuacao_s` and `self.a.espera_resposta_s` **at the moment the deadline is applied**. Never store a computed duration or a literal 5/8; store only the instant the quiet began.
- Notice on the wire: `{"evento": "voice_gate", "verdict": "accepted" | "short" | "ended" | "dropped"}`; satellite event `("voice_gate", verdict)`.
- Unknown notices and no notices must behave exactly as today (old satellite / old gateway / gate off).
- Brain-pending, tool, unspoken-answer, timer, delivery and voice-learning behaviour unchanged. Every wake word treated the same.
- Household audio never enters git. Nothing writes to production: the replay stubs refine, storage and logging.
- git and PR text in English. No merge, tag or publish without the owner's OK.

## Review Focus

- The owner changes `continuacao_s` or `espera_resposta_s` mid-conversation: the new value applies (Task 3).
- The verdict arrives after the satellite's own end of speech: the caller's follow-up still counts (Task 3).
- A verdict arrives while she speaks or a recado holds the mic: ignored (Task 3).
- A tool is running or the brain is pending when a drop arrives: no close (Task 3).
- The scorer is unavailable: the gate fails open and notices `accepted`, so nothing closes early (Task 2).

---

### Task 1: Incident replay, reproducing the failure on current code

**Files:**
- Create: `tools/voice_gate_replay/replay.py`
- Create: `tools/voice_gate_replay/incident_20261206.json`

**Interfaces:**
- Produces: `python replay.py --fixtures DIR --sat-id ID [--logged-only]`, run in the friday image with `--network host`, with `voice_gateway/` and `satellite/program/` importable. Prints one line per verdict (`turn, logged, rescored, best score`) and a last line `closed_at=HH:MM:SS reason=<como_fechou> duration_s=<float>`. Exit 0.

**Inputs:**
- `incident_20261206.json`: `{"events": [{"t": "22:24:02.350", "name": "...", "value": ...}], "verdicts": [{"t": "22:24:44.128", "turn": 2, "action": "dropped"}]}`.
  - Events: every `"evento"` line of the satellite journal from 22:24:02 to 22:27:56 (`journalctl -u friday-satelite -o short-iso-precise`, on the satellite). Keep only name, value and time; drop scores, ids and any other field of `palavra`.
  - Verdicts: the `voice-gate [voz-20261206-222402] action=` lines of the bot log on the VM (`docker inspect -f {{.LogPath}} friday`, read with `grep -a`). The turn 1 `accepted` is dated 22:24:06 (first window), not the record time. `trimmed` maps to `ended`.
  - No audio, names, ids or addresses in the file (`python3 scripts/sweep.py` must pass).
- WAVs: `/srv/friday/state/voice-gate/fixtures/20261206-222402/voz-*_t<turn>_*.wav`.

**Behaviour:**
- Maestro: `Maestro(Ajustes(...), mudo_inicial=False)` built from `configuracao.PADROES` for every `Ajustes` field it names, with `speech_max_s=0` (as on that satellite); `turnos_pi(True)` right after the `palavra` event. Virtual clock, a `tique` every 0.1 s. Stop at the first `registrar` action.
- Each verdict is fed as `evento("voice_gate", t, verdict)` at its logged time (current code ignores it).
- Unless `--logged-only`, each WAV of at least 1.5 s is scored by a real `PortaoDeVoz` as a follow-up turn (send an empty first turn before, so it is not turn 1; real `cliente_pontuar`; `refinar`, `guarda`, `reportar` and `ao_registrar` stubs that write nothing) and its action is compared with the logged one. The maestro always receives the logged verdict; disagreements are printed.
- Missing fixture folder: print `SKIP: no fixtures` and exit 0.

- [ ] **Step 1: Write the data file and the script.**
- [ ] **Step 2: Run it on the VM against this branch (no product change yet)**

Run: copy the tree to the VM with `rsync`, then `sudo docker run --rm --network host --entrypoint /opt/pc/bin/python -v /srv/friday/state/voice-gate/fixtures:/fx:ro -v $HOME/<tree>:/w -w /w <friday image> tools/voice_gate_replay/replay.py --fixtures /fx/20261206-222402 --sat-id <MK2 id>`
Expected: last line `closed_at=22:27:56 reason=sem_resposta`, duration about 234.
If it does not reproduce, stop and report: nothing later proves anything.

- [ ] **Step 3: Record the output in the task report, including every rescore that disagrees.**
- [ ] **Step 4: Commit** `test: replay of the 06/12 stuck conversation`

---

### Task 2: Gateway notices

**Files:**
- Modify: `voice_gateway/voice_gate.py` (`PortaoDeVoz.__init__`, `_executar`, `_encerrar`)
- Modify: `voice_gateway/satelite_modo.py`, `voice_gateway/bot.py` (where `PortaoDeVoz` is built)
- Test: `voice_gateway/test_voice_gate.py` (`TestPortaoDeVoz`; `montar` gains `avisar`)

**Interfaces:**
- Produces: `PortaoDeVoz(..., avisar=None)`, `avisar: async (verdict: str) -> None`; `satelite_modo.msg_voice_gate(verdict: str) -> dict`.

**Behaviour:**
- When `_executar` really pushes the start frame: `short` if `t.d.registro()["action"] == "forwarded_short"`, else `accepted`. Once per segment.
- In `_encerrar`: `dropped` for action `dropped`; `ended` for `trimmed`.
- Notices leave in the order produced, through `_segundo_plano`; an exception in `avisar` is logged and never reaches the pipeline.
- `bot.py`: `avisar=lambda v: avisar_pi(sm.msg_voice_gate(v))`.

- [ ] **Step 1: Failing tests** (`avisos` collects the calls)
  - `test_accepted_notice_once_per_segment`: accept window 0, feed more audio, stop → `["accepted"]`.
  - `test_dropped_follow_up_notifies`: second turn, 6 s, all windows 0.1 → last notice `"dropped"`.
  - `test_trim_notifies_ended`: accept, then rejected windows until the trim → `["accepted", "ended"]`.
  - `test_short_follow_up_notifies_short`: second turn of 1.0 s → last notice `"short"`.
  - `test_fail_open_notifies_accepted`: scorer raises → `["accepted"]`.
  - `test_avisar_that_raises_does_not_break_the_turn`: same frames come out.
  - In `test_satelite_modo.py`: `msg_voice_gate("dropped") == {"evento": "voice_gate", "verdict": "dropped"}`.
- [ ] **Step 2: Run** the voice gateway step of `scripts/test-all.sh` (friday image on the VM). Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: the voice gate tells the satellite each verdict`

---

### Task 3: Satellite silence deadline

**Files:**
- Modify: `satellite/program/maestro.py` (`_zerar`, `_trata`: `voice_gate`, `fala_comecou`, `fala_parou`, `ela_comecou`, `ela_parou`; `_tique`)
- Modify: `satellite/program/conexao.py` (`traduzir_rtvi`)
- Test: create `satellite/program/test_maestro_voice_gate.py`; modify `satellite/program/test_conexao.py`

**Interfaces:**
- Consumes: the notice of Task 2.
- Produces: `traduzir_rtvi` returns `("voice_gate", verdict)` for the four verdicts, `None` otherwise; `Maestro.evento("voice_gate", now, verdict) -> list`.

**State** (all cleared in `_zerar`): `_silence_ref: tuple[str, float] | None` = (`"continuacao"` | `"resposta_curta"`, instant the quiet began); `_gate_seen: bool`; `_segment_accepted: bool`; `_short_used: bool`; `_stopped_at: float | None`.

**Rules:**
- Deadline of a ref = `t0 + (self.a.continuacao_s if kind == "continuacao" else self.a.espera_resposta_s)`, computed when applied.
- `ela_parou`, where it arms `continuacao`: `_silence_ref = ("continuacao", agora)`, `_segment_accepted = _short_used = False`.
- `ela_comecou`: `_silence_ref = None`.
- `fala_comecou`: `_segment_accepted = False`. `fala_parou` (not recado, mic open): `_stopped_at = agora`; if `_segment_accepted`, `_silence_ref = ("resposta_curta", agora)`.
- A notice is ignored unless the state is open (`ABERTO`), no recado and she is not speaking. Any handled notice sets `_gate_seen`.
- `accepted`: `_segment_accepted = True`, `_short_used = False`, `_silence_ref = None`; if someone is speaking, `_prazo = None`; else if `_stopped_at` is set, `_silence_ref = ("resposta_curta", _stopped_at)` and `_prazo` stays.
- `ended`: `_segment_accepted = False`, `_silence_ref = ("resposta_curta", agora)`, apply it.
- `dropped`: `_segment_accepted = False`; apply `_silence_ref` if any.
- `short`: if not `_short_used`: set it, `_silence_ref = ("resposta_curta", _stopped_at or agora)`, apply; else as `dropped`.
- "Apply": only if `_espera_curta_vale()`. `_prazo = (kind, deadline)`. If `deadline <= agora`, expire it now **ignoring** that someone is speaking, through the same code as `_tique` (so the brain-pending and unspoken-answer guards still hold); closes as `silencio` (`continuacao`) or `calada` (`resposta_curta`), `som="fim"`.
- `_tique`: a `continuacao`/`resposta_curta` deadline that expires while someone is speaking, with `_gate_seen` and `_silence_ref` set, is **kept** (not consumed), whatever `keep_listening_while_speaking` says, except when `pendentes > 0` or an unspoken answer is held, which stay as today.

- [ ] **Step 1: Failing tests.** Helper: `Maestro(Ajustes(continuacao_s=5, espera_resposta_s=8, speech_max_s=0, only_wake_word_interrupts=True))`, open by `palavra`, `turnos_pi(True)`, `conectou`, `accepted`, `fala_parou`, her answer ending at t=38 with TV speech inherited (`fala_comecou` during the recado).
  - `test_drop_after_her_answer_closes_at_once`: `tique` 43.5 → no close; `voice_gate dropped` at 44 → `como_fechou == "silencio"`.
  - `test_drop_before_the_deadline_keeps_it`: drop at 40; `fala_parou` 41; drop at 41.5 → still open; `tique` 43 → closes `silencio`.
  - `test_expiry_while_speaking_waits_then_accept_cancels`: `tique` 43.5, `accepted` at 44, `tique` 60 → open.
  - `test_one_false_accept_costs_one_deadline`: `accepted` 50, `ended` 56, `tique` 64.5 → open, `dropped` 68 → closes `calada`.
  - `test_short_renews_once`: `fala_parou` 40 then `short` → deadline 48; `fala_comecou` 44, `fala_parou` 46, `short` → deadline still 48.
  - `test_verdict_after_end_of_speech_counts`: `fala_comecou` 40, `fala_parou` 41, `accepted` 41.5, `dropped` 43 → open until 49.
  - `test_deadlines_follow_the_live_settings`: after her answer set `m.a = Ajustes(continuacao_s=20, ...)`; drop at 44 → open; drop at 58.5 → closes `silencio`.
  - `test_ignored_while_she_speaks_or_in_a_recado`.
  - `test_brain_pending_and_tool_running_are_not_closed`.
  - `test_delivery_conversation_unchanged`.
  - `test_without_notices_behaves_as_today`: TV held, `tique` 100 → open.
  - `test_conexao`: the four verdicts translate; `{"evento": "voice_gate", "verdict": "x"}` → `None`.
- [ ] **Step 2: Run** `cd satellite/program && python3 -m unittest -q test_maestro_voice_gate test_conexao`. Expected: FAIL.
- [ ] **Step 3: Implement.** Confirm that `friday_satelite.py` passes the new connection event to `_despachar` unchanged (it logs every event to the journal).
- [ ] **Step 4: Run** `cd satellite/program && python3 -m unittest -q`. Expected: OK, no existing test changed.
- [ ] **Step 5: Commit** `feat: dropped audio counts as silence on the satellite`

---

### Task 4: Replay on the finished code, suite, notes, PR

**Files:**
- Modify: `docs/release-notes/<version chosen by the owner>.md` (skill `writing-friday-release-notes`)

- [ ] **Step 1: Run the Task 1 command again.** Expected: `closed_at=22:24:44 reason=silencio`, duration about 42.
- [ ] **Step 2: Run** `scripts/test-all.sh` (over 10 minutes: background, no `timeout`). Expected: `ALL GREEN`.
- [ ] **Step 3: Release notes** and a promotion-gate item: with the TV talking, a conversation closes seconds after her answer; a follow-up from the sofa is still heard.
- [ ] **Step 4: Commit, push, open the PR (ready)** with the replay output before and after. Check every CI job. No merge.
