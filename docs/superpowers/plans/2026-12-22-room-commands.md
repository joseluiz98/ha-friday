# Commands for Another Room Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From one room, a person sets the volume, the timers and the do-not-disturb of another room, and sends it a spoken message.

**Architecture:** `rooms.py` finds a room by name and talks to its satellite through the local port, with the injected dependencies object that `parar_timers.py` and `anuncios.py` already use. `bot.py` adds the field `comodo` to the tools that exist and one new tool, `say_in_room`. A request with no room keeps the present path untouched.

**Tech Stack:** Python 3.13+, `unittest`, Pipecat 1.12 `FunctionSchema`.

**Spec:** `docs/superpowers/specs/2026-12-22-room-commands-design.md`. Read it first.

## Global Constraints

- Worktree `/config/dev/ha-friday-wt-rooms`, branch `feat/room-commands`. No deploy, merge, tag, push or restart. No change under `satellite/`.
- No paid model. No test talks to a real satellite.
- Code, names, comments and commits in English. Texts the model reads in pt-BR, as facts: no orders, no ready phrases; new texts have none of the words "satélite", "cérebro", "modelo", "ferramenta", "servidor".
- No house data: test rooms are "Sala", "Escritório", "Quarto"; test ids are `sat-000001`, `sat-000002`, `sat-000003`.
- `rooms.py` imports only the standard library, `parar_timers` and `anuncios`.
- A request with no `comodo` gives the same calls and the same results as before.
- If the code found differs from what this plan states, stop and report.

## Review Focus

1. **The own room by its name:** "volume 5 na sala", said in the living room, takes the present path (beep, no speech). (Task 2)
2. **A routine taught by demonstration with a volume in another room:** it must not change the volume of this room. (Task 3)
3. **"Cancela" after a timer made in another room:** the id goes to that room. (Task 2)
4. **One satellite off in "casa toda":** the others change, and the result names the one with no answer. (Task 1)
5. **A message to a room with do-not-disturb on:** the result says that it did not play. (Task 1)

---

### Task 1: Rooms

**Files:** Create `voice_gateway/rooms.py`, `voice_gateway/test_rooms.py`. Modify `voice_gateway/parar_timers.py`: rename `_falar_com` to `falar_com` and `_norm` to `norm` (update their uses and tests).

**Interfaces — Consumes:** a `deps` object: `deps.satelites` (`{sid: {"comodo", "senha", "ip"}}`), `deps.ip_wifi(sid)`, `await deps.comandar(ip, senha, command) -> dict`, `await deps.status(ip, senha) -> dict` (has `nao_perturbe`), and one method that Task 2 adds to the real class: `await deps.mudar_config(ip, senha, changes) -> dict`. `anuncios.anunciar({"text": str, "satellites": [sid]}, deps) -> {"satelites": {sid: answer}}`.

**Produces:**

```python
class RoomError(ValueError):            # .rooms: list[str], sorted
def find_room(name: str | None, satellites: dict, own: str | None) -> str    # sid; None or blank gives own; raises RoomError
def words(text: str) -> tuple[str, ...]                                      # norm, split, articles out; the reminders use it too
def other_rooms(satellites: dict, own: str | None) -> list[str]              # sorted room names, without own
async def send_command(deps, sid: str, command: dict) -> dict | None         # 3 s limit; None = no answer
async def set_do_not_disturb(deps, sids: list[str], on: bool) -> dict
async def say_in_room(deps, sid: str, message: str) -> dict
```

`set_do_not_disturb` reads the status of each satellite, writes `{"nao_perturbe": on}` only when it differs, all satellites at once. Result: `{"ok": bool, "nao_perturbe": on, "mudou": [rooms], "ja_estava": [rooms], "sem_resposta": [rooms]}`; `ok` is false when no room answered; empty lists are left out.

`say_in_room` result: `{"ok": bool, "comodo": room, "situacao": text}`:

| Answer of `anunciar` | `ok` | `situacao` |
|---|---|---|
| `vou_tocar` | true | `o recado está tocando agora` |
| `na_fila` | true | `o recado toca assim que terminar o que está em curso lá` |
| `calado` | false | `o não perturbe está ligado lá: o recado não tocou` |
| `reenviando` | false | `ainda sem confirmação de que o recado tocou; novas tentativas seguem por até 5 minutos` |
| anything else, or `ValueError` | false | `o recado não tocou` |

- [ ] **Step 1: Write the failing tests** (`unittest.IsolatedAsyncioTestCase`, a fake `deps` as in `test_parar_timers.py`; patch `anuncios.anunciar` for the message tests):
  - `test_find_room`: with rooms Sala, Escritório, Quarto and own `sat-000001` (Sala): `None`, `""`, `"Sala"`, `"na sala"`, `"sala de estar"` give `sat-000001`; `"escritorio"`, `"no Escritório"` give `sat-000002`; `"cozinha"` raises `RoomError` with `rooms == ["Escritório", "Quarto", "Sala"]`.
  - `test_equal_name_wins`: rooms "Quarto" and "Quarto de hóspedes": `"quarto"` gives the first; `"hóspedes"` the second. With only "Quarto azul" and "Quarto verde", `"quarto"` raises.
  - `test_no_own_room_and_no_name_raises`; `test_satellite_with_no_room_uses_its_id`.
  - `test_send_command_uses_wifi_when_the_cable_fails`; `test_send_command_no_answer_is_none`.
  - `test_dnd_writes_only_what_changes`; `test_dnd_one_satellite_off`: two changed, one in `sem_resposta`, `ok` true; `test_dnd_nobody_answers`: `ok` false.
  - `test_message_table`: one case for each row of the table, with the exact text.
- [ ] **Step 2:** Run `cd voice_gateway && python3 -m unittest -q test_rooms test_parar_timers`. Expected: import error for `rooms`.
- [ ] **Step 3: Implement.** Match by words after `norm`, without `o a os as no na nos nas do da dos das de em`. Equal words win; else the rooms whose words all are in the request, or that contain all words of the request; exactly one acts.
- [ ] **Step 4:** Run again. Expected: OK. (`parar_timers` keeps its behaviour.)
- [ ] **Step 5:** Commit `feat(voice): find a room and talk to its satellite`.

### Task 2: The tools

**Files:** Modify `voice_gateway/satelite_modo.py`, `voice_gateway/bot.py`. Test: `voice_gateway/test_rooms_wiring.py`, `voice_gateway/test_satelite_modo.py`.

**Interfaces — Consumes:** Task 1. **Produces:** `sm.contexto_satelite(..., other_rooms=())` (new last keyword), `DepsAnuncio.mudar_config` (`PUT http://{ip}:8700/config`, same style and limits as `comandar`; an HTTP status other than 200 raises).

Texts, exact:

```python
P_COMODO = "Cômodo, quando o pedido cita outro; sem ele, vale aqui."
P_CASA_TODA = "true vale para a casa toda."
D_SAY_IN_ROOM = ("Fala um recado em voz alta em outro cômodo da casa, uma vez, agora. O resultado diz se tocou; com o não "
                 "perturbe ligado lá, o recado não toca.")
P_ROOM = "Cômodo onde o recado toca."
P_MESSAGE = "O recado, como a pessoa de lá vai ouvir."
# contexto_satelite, only when there are other rooms:
"Você também está em outros cômodos: {rooms}. Volume, timers, não perturbe e recados podem valer para eles."
```

- [ ] **Step 1: Write the failing tests:**
  - `test_context_names_the_other_rooms`, and with none the text is equal to the one before.
  - `test_new_texts_are_facts`: the forbidden words of the Global Constraints are in none of the texts above.
  - Static, as in `test_voice_skills_wiring.py`: the schemas of `volume_do_satelite`, `criar_timer`, `consultar_timers`, `cancelar_timer` and `nao_perturbe` have `comodo` and do not require it; `nao_perturbe` has `casa_toda`; `say_in_room` requires `room` and `message`, is registered through `takeover_session.tool(` with `cancel_on_interruption=False`, and is in the list for satellites only; no volume field for the whole house exists.
  - `test_say_in_room_is_not_a_house_command`: `sm.e_comando_da_casa("say_in_room")` is false.
- [ ] **Step 2:** Run `python3 -m unittest -q test_rooms_wiring test_satelite_modo`. Expected: failures.
- [ ] **Step 3: Implement.** One helper in the conversation resolves the room: `RoomError` gives `{"ok": False, "erro": "nenhum cômodo com esse nome" or "mais de um cômodo combina", "comodos": [...]}` (for the volume, `aplicado` in place of `ok`).
  - Own room: the present path, line by line.
  - Volume in another room: `rooms.send_command`, `sm.resultado_volume`, plus `comodo`, without `confirmacao`; a spoken answer (`run_llm` stays default); `volume_set` and `deferred_volume` do not change.
  - Timers in another room: the same command through `rooms.send_command`; `comodo` in the result; a named timer also gets its recorded voice, with the id of that satellite. A dict of the conversation keeps `timer id -> sid` from each result with timers of another room; an `id` with no `comodo` uses it.
  - Do-not-disturb: `casa_toda` or another room uses `rooms.set_do_not_disturb`; the own satellite always goes through the present path, and its room is added to `mudou` or `ja_estava`. `casa_toda` counts only when it is `True`.
  - Message: the own room gives `{"ok": False, "erro": "a pessoa já está nesse cômodo"}`.
- [ ] **Step 4:** Run the tests of this task, `test_rooms`, `test_parar_timers` and `python3 -m py_compile bot.py`. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): volume, timers, do-not-disturb and messages for another room`.

### Task 3: Taught routines, and the page

**Files:** Modify `voice_gateway/voice_skills.py`, `voice_gateway/test_voice_skills.py`. Create `docs/how-it-works/room-commands.md`; modify `docs/how-it-works/README.md`.

- [ ] **Step 1: Write the failing tests:** `test_volume_step_with_a_room_is_refused`: the validation error is `passo 1: o volume de outro cômodo não pode ser passo de habilidade`; `test_demonstration_leaves_out_a_volume_with_a_room`: `demonstration_block` keeps the other calls; a volume step with no room is still valid.
- [ ] **Step 2:** Run `python3 -m unittest -q test_voice_skills`. Expected: 2 failures. (On HAOS, if the module needs a package that is missing, report it; the controller runs it on the VM.)
- [ ] **Step 3:** Implement, then run again. Expected: OK.
- [ ] **Step 4:** Write the page with the skill `writing-friday-how-it-works` (rules in `docs/how-it-works/README.md`). Subjects: how a room is found, each command, the whole house, the message, taught routines, logs, open items ("Not tested in the house"). Run `python3 -I scripts/check_how_it_works.py` and `python3 scripts/sweep.py`. Expected: OK and clean.
- [ ] **Step 5:** Commit `feat(voice): a routine keeps the volume of its own room` with the page.

### Task 4: Full suite and pull request (controller)

- [ ] Rebase on `origin/master`. Run `FRIDAY_TEST_DIR=ha-friday-rooms bash scripts/test-all.sh` in the background; expected `ALL GREEN`; then remove only `~/ha-friday-rooms` and `~/ha-friday-rooms-all` on the VM. Run `python3 scripts/public_surface.py`.
- [ ] Push, open a ready PR `feat(voice): commands for another room` with changes, tests, limits, the text for the release notes, `House side: none`, the live test of the spec as promotion gate. Wait for the checks. Do not merge.
