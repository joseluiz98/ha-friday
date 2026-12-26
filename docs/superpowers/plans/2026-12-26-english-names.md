# English Names (v0.6.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every public name of F.R.I.D.A.Y. is in English before 1.0.0, and the three entities and one setting that nobody needs go away. No setting and no taught routine is lost, also after a rollback.

**Architecture:** Names change at the border, not inside the code. `config_names.py` translates the settings when the satellite reads or writes `config.json` and when the local port answers; the file holds both names. `tool_names.py` holds the voice tool names and translates the taught routines when they are read; the file on disk keeps the old names. Announcement answers change on request (a header), so each side works with an older one.

**Tech Stack:** Python 3.13 (satellite, gateway), Python 3.14 (integration tests), `unittest`, `pytest-homeassistant-custom-component`, Gemini Live (`gemini-4-live`, only in Task 7 and only with the owner's OK).

**Spec:** `docs/evolution/names-before-1.0.0.md` (decided by the owner, 26/12/2026). Read it first.

## Global Constraints

- **Start only when #123 and #124 are in `master`.** #124 changes `configuracao.py`, `capabilities.py`, `bot.py` and `strings.json`. The anchors below were read from `master` cd2013a + #124. Find each one by its text, not by a line number.
- Two pull requests. **PR A** (branch `feat/english-names`): Tasks 1 to 5. **PR B** (branch `feat/english-voice-tools`, from PR A): Tasks 6 to 8. PR B waits for a paid measurement; PR A does not.
- Work in a worktree. Never edit files on the VM, on a satellite or in `/config/custom_components`. No deploy, merge, tag or container restart.
- **No call to a paid model without the owner's OK in the same conversation** (Task 7, Step 5).
- Never read the environment of a production process or container. Never print a token. Never read `/srv/friday/secrets`.
- Code, names, comments and commits in English. Texts that the model reads stay in Portuguese, as facts. Change only the names inside them: no other word (`voice_gateway/test_measured_texts.py` must pass with no change in `measured_texts.json`).
- No house data in the repo: no satellite id, no name of a person, no request that somebody said. Test names are invented.
- Variables, modules and log keys inside the code keep their names. They are out of scope (spec §4).
- Every brief for an implementer or a reviewer names `docs/review-checklist.md`.
- Commits end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- Tests: satellite `cd satellite/program && python3 -m unittest -q <module>` (needs `aiohttp` for `test_porta_local_*`; without it they skip, so read CI too). Agents and integration: `bash scripts/test.sh <path>`. Gateway: `cd voice_gateway && python3 -m unittest -q <module>`.
- If the code differs from what this plan states, stop and report. Do not guess.

## Review Focus

1. **Rollback after a change:** the owner sets the threshold and mute on 0.6.0, then the update goes back. The old program finds both values. (Task 1)
2. **A change made during the rollback:** mute is turned off on the old version, then 0.6.0 comes back. The newest value wins. (Task 1)
3. **The server updates before the satellites:** an announcement to a satellite of v0.5.x gives an English answer, not `error`. (Task 4)
4. **A routine taught before the update**, also after a server rollback: the timer starts and the volume changes. (Task 6)
5. **The brain teaches a routine with an old tool name** from its memory: it is stored and works. (Task 6)

## Not in this plan

- `/doorbell` and `/deliver` (answers `vou_abrir`, `calado`, `sem_satelite`), the commands to the Pi (`acao`, `evento`) and the fields of `/status` and `/wakewords`. They are messages between our own parts, not public names.
- The keys of tool results (`aplicado`, `erro`, `mudou`). The model reads them as text; a change needs its own measurement.
- The removal of the old names from `config.json` and `skills.json`. It comes in a later release, when no stable release before 0.6.0 can come back (`COMPAT_STABLE_RELEASES` = 3).

---

# PR A

### Task 1: Settings of the satellite, English in the file and in the port

**Files:**
- Create: `satellite/program/config_names.py`
- Modify: `satellite/program/configuracao.py` (`PADROES`, `_REGRAS`, `gravar`, `_casa`, `carregar`), `satellite/program/porta_local.py` (`ler_config`, `mudar_config`)
- Test: `satellite/program/test_config_names.py` (create), `satellite/program/test_porta_local_wakewords.py` (add)

**Interfaces — Produces:**

```python
NAMES: dict[str, str]        # name in the program -> English name
RETIRED: frozenset[str]      # settings that are gone
def to_program(data)         # dict of the file or the port -> names of the program; an old name in `data` wins
def with_english(cfg: dict) -> dict   # cfg + each English name next to the old one
def twice(changes) -> list[str]       # settings that a request gives with both names
def message(text: str) -> str         # "limiar_palavra: fora de ..." -> "wake_threshold: fora de ..."
```

- [ ] **Step 1: Write the failing tests** (`test_config_names.py`)

```python
import json, os, tempfile, unittest
import config_names as n
import configuracao as c


class TestFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.p, self.house = os.path.join(self.d.name, "config.json"), os.path.join(self.d.name, "house.json")
        self.cfg = dict(c.carregar(self.p, casa=self.house), limiar_palavra=0.42, limiar_palavra_manual=True,
                        mudo=True, comodo="Oficina")
        c.gravar(self.p, self.cfg)

    def raw(self):
        with open(self.p) as f:
            return json.load(f)

    def write(self, data, path=None):
        with open(path or self.p, "w") as f:
            json.dump(data, f)

    def load(self):
        return c.carregar(self.p, casa=self.house)

    def test_the_file_has_both_names_and_a_rollback_finds_every_value(self):
        raw = self.raw()
        self.assertEqual((raw["wake_threshold"], raw["mute"], raw["room"]), (0.42, True, "Oficina"))
        for old, english in n.NAMES.items():
            if old in self.cfg:
                self.assertEqual(raw[old], self.cfg[old], old)
                self.assertIn(english, raw)
        word = raw["extra_wake_words"][0]
        self.assertEqual((word["name"], word["mode"], word["patience"]), ("sexta_feira", "active", 2))
        self.assertEqual(raw["friday_mode"], "active")
        self.assertEqual(raw["sounds"]["start"], raw["sons"]["inicio"])

    def test_round_trip(self):
        self.assertEqual(self.load(), self.cfg)

    def test_a_change_made_by_an_older_program_wins(self):
        self.write(dict(self.raw(), mudo=False))
        self.assertIs(self.load()["mudo"], False)

    def test_a_file_with_only_english_names_gives_the_same_settings(self):
        self.write({k: v for k, v in self.raw().items() if k not in n.NAMES})
        self.assertEqual(self.load(), self.cfg)

    def test_a_file_with_only_old_names_loads(self):  # every satellite on the day of the update
        self.write({k: v for k, v in self.raw().items() if k not in n.NAMES.values()})
        self.assertEqual(self.load(), self.cfg)

    def test_the_house_file_can_be_in_english(self):
        os.unlink(self.p)
        self.write({"gateway_address": "https://h"}, self.house)
        self.assertEqual(self.load()["endereco_friday"], "https://h")

    def test_a_retired_setting_leaves_the_file(self):
        self.write(dict(self.raw(), volume_sons=-12))
        c.gravar(self.p, self.load())
        self.assertNotIn("volume_sons", self.raw())


class TestTable(unittest.TestCase):
    def test_no_two_settings_share_a_name(self):
        self.assertEqual(len(set(n.NAMES.values())), len(n.NAMES))
        self.assertFalse(set(n.NAMES.values()) & set(c.PADROES))

    def test_message(self):
        self.assertEqual(n.message("limiar_palavra: fora de 0.05..0.99"), "wake_threshold: fora de 0.05..0.99")
        self.assertEqual(n.message("volume: fora de 0..11"), "volume: fora de 0..11")
```

Add to `test_porta_local_wakewords.py`, with the client and the password helper that this file already uses:

```python
# PUT {"wake_threshold": 0.6, "mute": True} -> 200; the answer has wake_threshold 0.6 and limiar_palavra 0.6
# PUT {"limiar_palavra": 0.7} -> 200 (an agent or a gateway of v0.5.x)
# PUT {"extra_wake_words": [{"name": "sexta_feira", "file": "/m/sexta_feira.onnx", "threshold": 0.4, "mode": "shadow"}]}
#     -> 200; palavras_extras[0] == {"nome": "sexta_feira", "arquivo": "/m/sexta_feira.onnx", "limiar": 0.4, "modo": "sombra"}
# PUT {"mute": True, "mudo": False} -> 400, and the file does not change
# PUT {"wake_threshold": 7} -> 400, and "wake_threshold" is in the "erro" text
# PUT {"volume_sons": -5} -> 400
# GET /config: no "senha_porta_local" and no "local_port_password"
```

- [ ] **Step 2: Run them.** `cd satellite/program && python3 -m unittest -q test_config_names`. Expected: `ModuleNotFoundError: No module named 'config_names'`.

- [ ] **Step 3: Write `config_names.py`.** The table is the decision; copy it as it is.

```python
"""English names of the satellite settings (owner, 26/12/2026). The program keeps its own names in memory; the file and
the local port show the English name AND the old one, so a rollback finds every value.

An old name that is in the file wins: only a program older than 0.6.0 can make the two differ."""

NAMES = {
    "espera_inicial_s": "initial_wait_s", "espera_resposta_s": "reply_wait_s", "cerebro_fim_s": "brain_end_wait_s",
    "continuacao_s": "follow_up_window_s", "limiar_palavra": "wake_threshold",
    "limiar_palavra_manual": "wake_threshold_manual", "limiar_voz_palavra": "wake_voice_threshold",
    "janela_voz_palavra": "wake_voice_window", "verificador": "verifier", "limiar_verificador": "verifier_threshold",
    "modo_friday": "friday_mode", "palavras_extras": "extra_wake_words", "volume_alertas": "alarm_volume",
    "nao_perturbe": "do_not_disturb", "mudo": "mute", "sons": "sounds", "sons_turno": "turn_sounds", "comodo": "room",
    "gravar_ativacoes": "record_activations", "gravar_ambiente_ate": "record_ambient_until",
    "gravar_ambiente_janela": "record_ambient_window", "pre_gravacao_s": "pre_roll_s",
    "endereco_friday": "gateway_address", "agente_url": "agent_url", "porta_local": "local_port",
    "senha_porta_local": "local_port_password", "eco_portao_db": "echo_gate_db",
    "xvf_conversa_canal0": "xvf_conversation_channel0",
}
WORD_NAMES = {"nome": "name", "arquivo": "file", "limiar": "threshold", "limiar_manual": "threshold_manual",
              "modo": "mode", "paciencia": "patience", "verificador": "verifier"}
MODES = {"ativa": "active", "sombra": "shadow", "desligada": "off"}
SOUNDS = {"inicio": "start", "fim": "end", "erro": "error", "alarme": "alarm", "lembrete": "reminder",
          "anuncio": "announcement", "nao_perturbe_ligou": "do_not_disturb_on",
          "nao_perturbe_desligou": "do_not_disturb_off", "aprendizagem_intro": "learning_intro",
          "aprendizagem_mudar_lugar": "learning_move", "aprendizagem_fala_livre": "learning_free_speech",
          "aprendizagem_fim": "learning_end", "aprendizagem_cancelada": "learning_cancelled"}
RETIRED = frozenset({"volume_sons"})  # never used by the program
_BACK = {v: k for k, v in NAMES.items()}


def _swap(d, table):
    return {table.get(k, k): v for k, v in d.items()} if isinstance(d, dict) else d


def _value(key, value, to_english):
    """The value of `key` (a name of the program), with the names and the modes inside it in the other language."""
    def pick(table):
        return table if to_english else {v: k for k, v in table.items()}

    def mode(v):
        return pick(MODES).get(v, v) if isinstance(v, str) else v
    if key == "modo_friday":
        return mode(value)
    if key == "sons":
        return _swap(value, pick(SOUNDS))
    if key == "palavras_extras" and isinstance(value, list):
        field, out = "mode" if to_english else "modo", []
        for word in value:
            word = _swap(word, pick(WORD_NAMES))
            out.append({**word, field: mode(word[field])} if isinstance(word, dict) and field in word else word)
        return out
    return value


def to_program(data):
    """A dict of the file or of the port, in the names of the program."""
    if not isinstance(data, dict):
        return data
    out = {k: v for k, v in data.items() if k not in _BACK and k not in RETIRED}
    for english, old in _BACK.items():
        if english in data and old not in data:
            out[old] = _value(old, data[english], False)
    return out


def with_english(cfg):
    """`cfg` of the program with each English name next to the old one."""
    return {**cfg, **{NAMES[k]: _value(k, v, True) for k, v in cfg.items() if k in NAMES}}


def twice(changes):
    """The settings that a request gives with both names."""
    return sorted(k for k in NAMES if isinstance(changes, dict) and k in changes and NAMES[k] in changes)


def message(text):
    """An error text with the English name of the setting."""
    head, sep, rest = text.partition(":")
    return NAMES.get(head, head) + sep + rest
```

- [ ] **Step 4: Use it at the four borders.**
  - `configuracao.py`: `import config_names`. Delete `"volume_sons": -12,` from `PADROES` and its comment; delete its row from `_REGRAS`. `gravar`: `json.dump(config_names.with_english(cfg), ...)`. `_casa` and `carregar`: `config_names.to_program(json.load(f))`.
  - `porta_local.py`: `ler_config` and `mudar_config` remove `senha_porta_local` first and then answer `config_names.with_english(...)`.
  - `mudar_config`: a request with `twice(...)` raises `ValueError("the same setting twice: ...")`. A request with a name of `RETIRED` raises `ValueError(f"chave não alterável: {name}")`: `to_program` drops it in silence, and a silent 200 would be a false answer. Then `validar_mudancas(..., config_names.to_program(mudancas))`. The 400 answer is `{"erro": config_names.message(str(e))}`.

- [ ] **Step 5: Run.** `python3 -m unittest -q test_config_names test_configuracao test_configuracao_escuta test_firstboot test_volume_inicial test_porta_local_wakewords test_porta_local_command test_porta_local_anuncio test_porta_local_timer_voz`, then `python3 -m unittest -q`. Expected: OK. (A prototype of the table and the borders passed the whole existing suite on 26/12: 2137 tests. It did not have the refusal of a retired name nor `message`.)

- [ ] **Step 6: Commit.** `feat(satellite): English names in the settings file and the local port, with the old ones kept`

### Task 2: Entities and settings in Home Assistant (N1, N3, N4, N5)

**Files:**
- Modify: `agents/satellite/friday_satellite_agent/capabilities.py`, `agents/server/friday_server_agent/collectors.py`, `custom_components/friday/__init__.py` (`RETIRED_KEYS`, `_RETIRED_WAKEWORD`), `custom_components/friday/settings.py`, `custom_components/friday/strings.json`, `custom_components/friday/translations/en.json`, `custom_components/friday/translations/pt-BR.json`
- Test: `tests/agents/test_satellite_capabilities.py`, `tests/agents/test_satellite_board.py`, `tests/agents/test_server_collectors.py`, `tests/integration/test_settings.py`, `tests/integration/test_satellite_advanced.py`, `tests/integration/test_general_settings.py`

- [ ] **Step 1: Change the tests first.**
  - Agent: each `wakeword_<w>_sensitivity` becomes `wakeword_<w>_threshold`. Add: `m.to_program(CFG, "wakeword_friday_sensitivity", 0.4) is None`.
  - Board: for `xvf3800`, `beam_lock` and `xvf_sys_delay` have `hidden is True`. `state` and `to_program` keep their results.
  - Server: `memory_views_mode` is not in the descriptors and not in the state.
  - Integration, `test_settings.py`: `advanced_keys` gives `beam_lock` and `xvf_sys_delay` when the satellite has them, and the threshold with the new **and** the old key (a satellite of v0.5.x under a new integration).
  - Integration, `test_general_settings.py`: a registry with `switch` `sat1_beam_lock`, `number` `sat1_xvf_sys_delay` and `sensor` `server_memory_views_mode` has none of them after setup.
- [ ] **Step 2: Run.** `bash scripts/test.sh tests/agents/test_satellite_capabilities.py tests/agents/test_satellite_board.py tests/agents/test_server_collectors.py tests/integration/test_settings.py tests/integration/test_satellite_advanced.py tests/integration/test_general_settings.py`. Expected: the changed tests fail.
- [ ] **Step 3: Implement.**
  - `capabilities.py`: `_WW = ^wakeword_(.+)_(mode|threshold)$`; the descriptor and the state key end in `_threshold`; `hidden=True` on `beam_lock` and `xvf_sys_delay`.
  - `collectors.py`: delete the descriptor and the state line of `memory_views_mode`, and the variable `views` if nothing else uses it.
  - `__init__.py`: add `"beam_lock"`, `"xvf_sys_delay"`, `"memory_views_mode"` to `RETIRED_KEYS`; `_RETIRED_WAKEWORD` accepts `(mode|sensitivity|threshold)`.
  - `settings.py`: `ADVANCED_FIXED` gets `"beam_lock", "xvf_sys_delay"`; `_WAKEWORD_KEYS = ("_mode", "_threshold", "_sensitivity")` with the comment `# _sensitivity: a satellite older than 0.6.0`.
  - Texts, in `data` and `data_description` of the `advanced` step, in the three files. Copy the two `_sensitivity` rows to `_threshold` rows and keep the old rows. New rows:

| Key | English label / help | pt-BR label / help |
|---|---|---|
| `beam_lock` | `Beam lock` / `Holds the listening beam on the caller. It has no effect while two-beam listening is on.` | `Trava de feixe` / `Mantém o feixe de escuta em quem chamou. Não tem efeito com a escuta por dois feixes ligada.` |
| `xvf_sys_delay` | `XVF3800 delay` / `Audio delay of the board, in samples (factory value 12). A wrong value makes the echo cancellation worse.` | `Atraso da XVF3800` / `Atraso de áudio da placa, em amostras (de fábrica, 12). Um valor errado piora o cancelamento de eco.` |

- [ ] **Step 4: Run Step 2 again**, plus `tests/agents/test_entity_placement.py tests/integration/test_entity_placement.py`. Expected: PASS.
- [ ] **Step 5: Commit.** `feat(integration)!: wake word threshold name, and two board settings move to Advanced`

### Task 3: Names on the screen (S1, S2)

**Files:** Modify `agents/server/friday_server_agent/cost.py`, `agents/server/friday_server_agent/collectors.py`, `custom_components/friday/strings.json` + translations only if a text there names Gemini costs. Test: `tests/agents/test_cost.py`, `tests/agents/test_server_collectors.py`, `tests/integration/test_set_alpha_promotion_service.py`.

- [ ] **Step 1: Tests first.** The names are exactly: `Model cost today`, `Model cost this month`, `Model cost month projection`, `Model cost today (voice)` (and `brain`, `lucid`, `embeddings`), `Model cost over budget`, `Monthly model budget`, `Alpha promotion time` (sensor), `Allow alpha promotion` (switch). No descriptor name of the server starts with `Gemini`. The keys do not change.
- [ ] **Step 2: Run** `bash scripts/test.sh tests/agents/test_cost.py tests/agents/test_server_collectors.py`. Expected: FAIL. **Step 3:** change the `name` values. **Step 4:** run again. Expected: PASS.
- [ ] **Step 5: Commit.** `feat(server): cost names without the provider, and two different names for the alpha promotion`

### Task 4: Answers of an announcement (N2)

**Files:**
- Modify: `satellite/program/porta_local.py` (`anuncio`), `voice_gateway/anuncios.py`, `voice_gateway/bot.py` (`DepsAnuncio.enviar`), `voice_gateway/rooms.py` (`MESSAGE_RESULTS`)
- Test: `satellite/program/test_porta_local_anuncio.py`, `voice_gateway/test_anuncios.py`, `voice_gateway/test_rooms.py`, `voice_gateway/test_announce_wiring.py`, `tests/integration/test_announce_service.py`

**Interfaces — Produces:** request header `X-Announcement-Answers: en`. Words: `vou_tocar`→`playing`, `na_fila`→`queued`, `calado`→`do_not_disturb`, `expirado`→`expired`, `pronto`→`ready` (between gateway and satellite only), `reenviando`→`retrying`, `sem_suporte`→`not_supported`, `sem_satelite`→`unknown_satellite`, `erro`→`error`.

- [ ] **Step 1: Tests first.**
  - Satellite: a POST with the header gets `{"resposta": "playing"}`; the same POST without it gets `{"resposta": "vou_tocar"}` (a gateway of v0.5.x).
  - Gateway: `enviar` sends the header (static check in `test_announce_wiring.py`). A satellite that answers `"vou_tocar"`, `"na_fila"`, `"calado"`, `"expirado"` gives `playing`, `queued`, `do_not_disturb`, `expired`. One that answers `"pronto"` or `"ready"` takes part in the stream and gives `playing`. An unknown word gives `error`.
  - `rooms.say_in_room`: `do_not_disturb` still gives "o não perturbe está ligado lá: o recado não tocou".
- [ ] **Step 2: Run** `cd voice_gateway && python3 -m unittest -q test_anuncios test_rooms test_announce_wiring` and `cd satellite/program && python3 -m unittest -q test_porta_local_anuncio`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `porta_local.py`: `ANNOUNCE_ANSWERS` with the five satellite words. The maestro keeps its words; only the answer of the route changes, and only with the header.
  - `anuncios.py`: `OLD_ANSWERS` with the same five words. Translate one time, where the answer of `deps.enviar` comes back. After that, the module, its log lines and `RESPOSTAS_DA_PI` use only English words.
  - `bot.py`: `enviar` returns `not_supported` for 404 and `error` for the other failures.
- [ ] **Step 4: Run Step 2 again** and `bash scripts/test.sh tests/integration/test_announce_service.py`. Expected: PASS. Then `grep -rnE '"(vou_tocar|na_fila|reenviando|sem_suporte)"' voice_gateway --include='*.py'` shows only `OLD_ANSWERS`, the tests and the doorbell code of `canal_casa.py`.
- [ ] **Step 5: Commit.** `feat(announcements)!: answers in English`

### Task 5: The guard, the pages and the notes of PR A

**Files:** Modify `scripts/public_surface.py`, `tests/test_public_surface.py`, `docs/satellite-settings.md`, `docs/how-it-works/announcements.md`, `docs/how-it-works/costs.md`, `docs/how-it-works/direction-of-arrival.md`, `docs/protocol.md`, `docs/evolution/names-before-1.0.0.md`, `docs/release-notes/next.md`.

- [ ] **Step 1: Test first.** In `tests/test_public_surface.py`: with a base that has the settings `limiar_palavra` and `volume_sons`, `names(base) - names()` has `setting:volume_sons` and no `setting:limiar_palavra`. (A rename in `config_names.NAMES` keeps the old name valid, so it is not a removal; also after 1.0.0.)
- [ ] **Step 2: Implement.** `names()` writes each setting as `setting:{table.get(name, name)}`. `table` is the literal `NAMES` of `satellite/program/config_names.py` of the **working tree** (`ast.literal_eval`), for the base also. Run `bash scripts/test.sh tests/test_public_surface.py`. Expected: PASS.
- [ ] **Step 3: Pages.** Invoke the skill `writing-friday-how-it-works` first. `satellite-settings.md`: each "Pi key" shows the English name; one new section tells the rule of the two names (file, port, which wins, when the old ones go). `announcements.md`: the table of answers. `costs.md`: delete the sentence about "still say Gemini". `direction-of-arrival.md`: where "Beam lock" is now. The spec page: "Done in the code" on the finished items.
- [ ] **Step 4: Notes.** Invoke the skill `writing-friday-release-notes` first. Text in `next.md`:
  - `Breaking changes`: `wakeword_<name>_sensitivity` → `wakeword_<name>_threshold` in `friday.set_setting`; `beam_lock`, `xvf_sys_delay` and `memory_views_mode` leave as entities; `volume_sons` is gone; the eight answers of `friday.announce`, old and new. Each with what the owner must do.
  - `Known limits`: until Home Assistant restarts with the new integration, the threshold field is not in "Advanced" of an updated satellite.
  - `Promotion gate`: (a) after the update, the satellite wakes and its threshold, mute, do not disturb, room and volume are as before; Pass: the values of `GET /config` before and after are equal; (b) on the alpha satellite, go back to the last version and look at the same values; (c) an announcement to all satellites gives `playing` for each.
- [ ] **Step 5: Verify.** `python3 scripts/public_surface.py`; `python3 -I scripts/check_how_it_works.py`; `python3 scripts/sweep.py`; `bash scripts/test-all.sh`. Expected: `ALL GREEN`. The guard asks for a breaking number: the last PR of the release sets `0.6.0`.
- [ ] **Step 6:** agent `executor-teste-de-mesa` (Sonnet) on the diff and this plan, then the final review (Opus). Then `python3 scripts/pr_check.py --body FILE` and the pull request (ready, not draft).

---

# PR B

### Task 6: Voice tools and taught routines

**Files:**
- Create: `voice_gateway/tool_names.py`, `voice_gateway/test_tool_names.py`
- Modify: `voice_gateway/bot.py`, `voice_gateway/satelite_modo.py`, `voice_gateway/voice_skills.py`, `voice_gateway/parar_timers.py`, `voice_gateway/rooms.py`, `voice_gateway/reminders.py`, `server/cataloger/lucid_prompt.md`
- Test: also `test_satelite_modo.py`, `test_voice_skills.py`, `test_voice_skills_wiring.py`, `test_parar_timers.py`, `test_rooms.py`, `test_rooms_wiring.py`, `test_reminders_wiring.py`, `test_timer_voz.py`, `test_gemini_watch.py`

**Interfaces — Produces:**

```python
TOOLS = {   # old name: (new name, {old parameter: new parameter})
    "perguntar_ao_cerebro": ("ask_brain", {"pedido": "request"}),
    "encerrar_conversa": ("end_conversation", {}),
    "mandar_resposta_pelo_telegram": ("send_answer_by_telegram", {}),
    "nao_perturbe": ("set_do_not_disturb", {"ligado": "on", "comodo": "room", "casa_toda": "whole_house"}),
    "volume_do_satelite": ("set_volume", {"numero": "number", "percentual": "percent", "ajuste": "change",
                                          "comodo": "room"}),
    "criar_timer": ("create_timer", {"duracao_s": "duration_s", "nome": "name", "comodo": "room"}),
    "consultar_timers": ("list_timers", {"nome": "name", "comodo": "room"}),
    "cancelar_timer": ("cancel_timer", {"nome": "name", "todos": "all", "comodo": "room"}),
    "parar_timers": ("stop_timers", {"nome": "name", "comodo": "room"}),
    "aprendizagem_de_voz": ("voice_learning", {}),
    "comecar_aprendizagem_de_voz": ("start_voice_learning", {"nome": "name"}),
    "instalar_atualizacao": ("install_update", {}),
    "definir_comodo": ("set_room", {}),
}
VALUES = {("set_volume", "change"): {"mais": "up", "menos": "down"}}
def in_english(step: dict) -> dict   # {"tool", "args"} of a routine; an unknown tool or parameter stays as it is
def on_disk(step: dict) -> dict      # the inverse; on_disk(in_english(s)) == s for each old step
```

`run_skill`: `volume_numero` → `volume_number`, `volume_percentual` → `volume_percent`.

- [ ] **Step 1: Write the failing tests** (`test_tool_names.py`)

```python
class TestSteps(unittest.TestCase):
    def test_a_routine_taught_before_the_update(self):
        self.assertEqual(tn.in_english({"tool": "volume_do_satelite", "args": {"numero": 7}}),
                         {"tool": "set_volume", "args": {"number": 7}})
        self.assertEqual(tn.in_english({"tool": "volume_do_satelite", "args": {"ajuste": "mais"}}),
                         {"tool": "set_volume", "args": {"change": "up"}})
        self.assertEqual(tn.in_english({"tool": "criar_timer", "args": {"duracao_s": 60, "nome": "arroz", "music": "jazz"}}),
                         {"tool": "create_timer", "args": {"duration_s": 60, "name": "arroz", "music": "jazz"}})
    def test_other_tools_do_not_change(self):
        step = {"tool": "intent__HassTurnOn", "args": {"name": "Abajur", "nome": "x"}}
        self.assertEqual(tn.in_english(step), step)
    def test_english_steps_do_not_change(self):
        step = {"tool": "create_timer", "args": {"duration_s": 60}}
        self.assertEqual(tn.in_english(step), step)
    def test_the_way_back(self):  # one step per tool, with every parameter
        for old, (_new, params) in tn.TOOLS.items():
            step = {"tool": old, "args": {p: "mais" if p == "ajuste" else 1 for p in params}}
            self.assertEqual(tn.on_disk(tn.in_english(step)), step)

class TestSource(unittest.TestCase):
    def test_no_declared_name_is_in_portuguese(self):  # static: the bot does not start in the tests
        declared = set(re.findall(r'FunctionSchema\(\s*name="([a-z_]+)"', bot_py()))
        self.assertFalse(declared & set(tn.TOOLS))
        self.assertLessEqual({new for new, _ in tn.TOOLS.values()}, declared)
    def test_no_text_names_an_old_tool(self):
        # each ast.Constant str, not a docstring, of bot.py, satelite_modo.py, voice_skills.py and reminders.py:
        # no whole word of TOOLS except "nao_perturbe" (it is also an event and a field)
```

In `test_voice_skills.py`: (a) `load()` of a file with old steps gives English steps; (b) `save(load())` leaves the same steps on disk as before (a server rollback still runs them); (c) `validate` and `upsert` of a candidate with `criar_timer` pass, and `load()` gives `create_timer`; (d) `requested_volume({"volume_number": 7}) == {"number": 7}`; (e) `run_plan` still puts a closing volume in `after_reply`.

- [ ] **Step 2: Run** `cd voice_gateway && python3 -m unittest -q test_tool_names test_voice_skills`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `voice_skills.py`: `load` maps each step with `in_english`, `save` with `on_disk`; `validate` and `upsert` first map the steps of the candidate. `VOLUME_TOOL = "set_volume"`; `FORBIDDEN_STEP_TOOLS` with `ask_brain` and `end_conversation`; `_volume_of_a_room` reads `room`; `requested_volume` reads `volume_number` and `volume_percent`.
  - `bot.py`: the names and the parameters in each `FunctionSchema`, each `register_function`, each `params.function_name == ...`, each `params.arguments.get(...)`, `SYSTEM_INSTRUCTION` and the log texts. The Python function names stay.
  - `satelite_modo.py`: `ACAO_DA_FERRAMENTA`, `HOME_COMMAND_NAMES`, `FORA_DO_CONTADOR`, the names inside the texts, and the parameters that `args_volume` and `args_timer` **read**. What they **return** is the command to the Pi and does not change: `{"numero": 7}`, `{"ajuste": "mais"}`, `{"acao": "timer_criar", "duracao_s": 60}`.
  - `parar_timers.args_parar_timers` reads `name` and `room` and returns `{"nome": ..., "comodo": ...}` as today. `rooms.route` and `rooms.without_room` read `room`.
  - `lucid_prompt.md`: `(ferramenta ask_brain, antes chamada perguntar_ao_cerebro)`. The records of the day before the update still have the old name.
- [ ] **Step 4: Run** the whole gateway suite: `cd voice_gateway && python3 -m unittest -q`. Expected: OK, with `measured_texts.json` not changed.
- [ ] **Step 5: Commit.** `feat(voice)!: tool names in English, and taught routines keep working`

### Task 7: The measurement (paid; STOP before Step 5)

**Files:** Create `tools/tool_names_bench/declarations.py`, `tools/tool_names_bench/bench.py`, `tools/tool_names_bench/cases.json`, `tools/tool_names_bench/test_bench.py`, `tools/tool_names_bench/README.md`.

What it decides: does the model choose the correct tool with the new names as well as with the names of today? Only names, parameters and the two values change; every other word is equal in the two arms.

- [ ] **Step 1: `declarations.py DIR`** prints `{"prompt": ..., "tools": [...]}` for a `voice_gateway` folder. No credential and no import of `bot.py`: parse it with `ast`, and run only the assignments and the functions that build a `FunctionSchema` (with `FunctionSchema = lambda **k: k`) and `SYSTEM_INSTRUCTION`, with `satelite_modo`, `voice_skills`, `memory_views`, `something_new`, `lists` and `reminders` imported and `FRIDAY_LOCAL_CONFIG=local.example.env`. Add the tools and the house prompt of Home Assistant from the two MCP calls of `tools/ops/verificar_mcp.sh`. (Proved on 26/12: 21 of our tools come out this way.) The output has house data: it goes to `$TMPDIR`, never to the repo.
- [ ] **Step 2: `cases.json`**: `[{"name", "text", "tool", "args", "n"}]`, with `tool` and `args` in the new names. The bench gives the old arm the old names with `tool_names.TOOLS`. 23 cases, 60 runs:

| Tools | Cases | Runs for each | What the cases ask |
|---|---|---|---|
| `ask_brain` | 4 | 4 | a search, a fact to keep, a question about the past, a long task |
| `create_timer`, `stop_timers`, `list_timers`, `cancel_timer` | 6 | 3 | with a name, without a name, in another room, a stop of a ringing timer, a list, cancel all |
| `set_volume` | 3 | 3 | a number, louder, a percent |
| `set_do_not_disturb` | 3 | 2 | on, off, the whole house |
| `end_conversation`, `send_answer_by_telegram`, `voice_learning`, `install_update` | 4 | 2 | one for each |
| None of ours | 3 | 1 | turn on a light, lower the TV, a reminder with an hour: the correct tool is Home Assistant's or `create_reminder` |

`set_room` and `start_voice_learning` need a conversation that is already in their flow. They are not measured, and `README.md` says so.
- [ ] **Step 3: `bench.py`**, from `medir_ferramentas.py` of the skill `designing-for-friday`, with these changes: model `gemini-4-live`; arms `--old FILE --new FILE`; each run has its own session; the tokens of `usage_metadata` give the cost in R$ (US$ 0.75 / 3.00 input text / audio, US$ 4.50 / 12.00 output text / audio, for each million; × 7.4); it stops at `--max-brl` before the next run. A run is **right** when the expected tool comes with the expected arguments, no other tool of ours comes, and every argument is in the schema. It is **silent** when there is no tool and no speech.
  1. Stage 1: only the new names, `n` runs for each case.
  2. Stage 2: only the cases with a run that was not right: 6 runs of the old names and 6 more of the new ones.
- [ ] **Step 4: Free tests** (`test_bench.py`, no network): a wrong tool, a missing argument, an extra tool and a silent run are not right; the arm with the old names of a case is correct; stage 2 takes only the failed cases; the run stops before the limit. Run: `python3 -m unittest -q test_bench`. Expected: OK.
- [ ] **Step 5: STOP. Ask the owner**, with this price:

| | Runs | Expected | At most |
|---|---|---|---|
| Stage 1 | 60 | R$ 14 | R$ 17 |
| Stage 2 (up to 5 cases) | 60 | R$ 14 | R$ 17 |
| **Total** | 120 | **R$ 14 to R$ 28** | **R$ 34** (`--max-brl 34`) |

Base: 315 real conversations of 17/12 to 26/12. The first turn costs US$ 0.0316 (median) and US$ 0.0379 (90th percentile), × 7.4. The bench sends text, not audio, so it can cost less.
- [ ] **Step 6: Decide, tool by tool.** A tool passes when all its cases are right in stage 1, or when in stage 2 the new names are right in at least as many of the 6 runs as the old ones, minus 1. A tool that fails keeps its old name in this release: delete its row from `TOOLS`, put back its name and its texts, and run Task 6 Step 4 again. The other tools go on. Write the numbers (no request texts of the house) in the Progress log of this plan.
- [ ] **Step 7: Commit.** `test(voice): bench of the tool names`

### Task 8: Pages, notes and the pull request of PR B

- [ ] **Step 1:** `scripts/what_she_knows.sh timer volume perturbe telegram` one more time. On 26/12 no fact of the brain and no taught rule named a tool; two taught routines used `criar_timer` and `volume_do_satelite`. If a text names an old tool now, it is a House side step.
- [ ] **Step 2: Pages.** `docs/how-it-works/room-commands.md` (`stop_timers`), and each page that `grep -rnwE "<old names>" docs/how-it-works docs/*.md` finds. The spec page: "Done in the code".
- [ ] **Step 3: Notes** in `next.md`. `Breaking changes`: the table of the 13 old and new names (the guard looks for each name); "Taught routines keep working; nothing to do". `Promotion gate`: ask for a timer with a name, stop it when it rings, "volume 5", do not disturb on and off, a question for the brain, and run one taught routine with a volume. Pass: the container log has the English name of each tool and no `ferramenta desconhecida`.
- [ ] **Step 4: Verify.** `bash scripts/test-all.sh` → `ALL GREEN`; `python3 scripts/public_surface.py` with `manifest.json` at `0.6.0` when this is the last PR of the release.
- [ ] **Step 5:** `executor-teste-de-mesa` (Sonnet), final review (Opus), `scripts/pr_check.py`, pull request.

## After the merge (House side; the maintainer, outside the release)

1. `/config/docs/claude/friday-producao.md` (table of settings), `/share/.claude/skills/training-friday-wake-words` and `/share/.claude/skills/designing-for-friday`: the new names. Copy each file to `.bak.AAAAMMDD_english_names` first.
2. The memory note about names: the date of 0.6.0 and what still has an old name.
3. An entry in `docs/evolution/README.md` for the release that deletes the old names from `config.json` and `skills.json`.

## Progress log

- 26/12: plan written. The table and the borders of Task 1 were tried in a throwaway copy of `master` + #124. The whole satellite suite passed (2137 tests, 16 skipped).
