# Reminders by Voice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The voice makes, lists, changes and cancels reminders in about 2 to 4 s, with no turn of the brain.

**Architecture:** `reminders.py` turns what a person says into a job of the OpenClaw scheduler, finds jobs and writes the results; it has no network. `reminders_client.py` runs `openclaw gateway call` in the same container. The job kind is `command`, so its text is delivered with no model.

**Tech Stack:** Python 3.13+, `unittest`, `asyncio.create_subprocess_exec`, OpenClaw 2026.11.6, Pipecat 1.12 `FunctionSchema`.

**Spec:** `docs/superpowers/specs/2026-12-22-voice-reminders-design.md`. Read it first.

## Global Constraints

- Worktree `/config/dev/ha-friday-wt-vreminders`, branch `feat/voice-reminders`. It already has PR #103. Before Task 1 the controller merges `feat/room-commands` into it (`voice_gateway/rooms.py`: `find_room`, `RoomError`, `words`).
- No deploy, merge to master, tag, push, restart. No paid model. No test calls the real scheduler.
- Code, names, comments and commits in English. Texts the model reads in pt-BR, as facts: no orders, no ready phrases, and none of the words "satélite", "cérebro", "modelo", "ferramenta", "servidor", with one exception: `D_CREATE` names `perguntar_ao_cerebro`, which the voice needs to act.
- No house data; the Telegram chat comes from `TELEGRAM_JOSE` of `bot.py` and is never logged.
- `reminders.py` and `reminders_client.py` import only the standard library, `rooms` and `satelite_modo`.
- Time zone `America/Sao_Paulo`. Text of 1 to 300 characters, in one line.
- If the code found differs from what this plan states, stop and report.

## Review Focus

1. **"Às 9" said at 9:30:** the reminder is for tomorrow at 09:00, and the result says it. (Task 1)
2. **`weekdays` arrives as one string ("segunda e quarta"):** it is two days. (Task 1)
3. **Quotes, `$`, `%`, line breaks and accents in the text:** they arrive as said; no shell runs them. (Task 1)
4. **The scheduler does not answer after the request was sent:** she does not say that it was made, and does not say that it was not. (Task 2)
5. **"Cancela o lembrete da ração" with two reminders about it:** nothing is cancelled. (Task 2)

---

### Task 1: Times and jobs

**Files:** Create `voice_gateway/reminders.py`, `voice_gateway/test_reminders.py`.

**Interfaces — Produces:**

```python
WEBHOOK_URL = "http://127.0.0.1:7860/reminder"
TIMEZONE = "America/Sao_Paulo"
def schedule_from(args: dict, now: datetime) -> dict          # {"kind":"at","at":"…Z"} or {"kind":"cron","expr","tz"}; ValueError(reason)
def has_time(args: dict) -> bool                              # any of in_minutes, date, time, weekdays, month_day
def build_job(text: str, schedule: dict, chat: str, sid: str | None) -> dict
def webhook(sid: str | None) -> str                           # WEBHOOK_URL or WEBHOOK_URL + "?satellite=" + sid
def is_reminder(job: dict) -> bool                            # enabled, and the completionDestination path ends in /reminder
def text_of(job: dict) -> str                                 # command: last argv; agentTurn: message after the preamble; else the name
def with_text(job: dict, text: str) -> dict                   # the new payload, same kind; agentTurn keeps preamble and toolsAllow
def when_text(next_ms: int) -> str                            # "quarta-feira, 23 de dezembro, às 09:30"
def repeats_text(schedule: dict) -> str | None                # None for one-time
```

Job, exact shape (tested on the scheduler on 22/12):

```python
{"name": text[:60], "enabled": True, "agentId": "friday", "sessionTarget": "isolated", "wakeMode": "now",
 "schedule": schedule, "payload": {"kind": "command", "argv": ["printf", "%s", text]},
 "delivery": {"mode": "announce", "channel": "telegram", "to": chat,
              "completionDestination": {"mode": "webhook", "to": webhook(sid)}}}   # plus "deleteAfterRun": True for "at"
```

Times. `now` is aware; all other times are local.

| Arguments | Schedule |
|---|---|
| `in_minutes` (1 to 527040) | at `now` + minutes |
| `date` "YYYY-MM-DD" + `time` "HH:MM" | at that moment; past gives `esse horário já passou` |
| `time` only | today if it is still to come, else tomorrow |
| `weekdays` + `time` | cron `M H * * d,d` (dom=0 … sáb=6, ascending); seven days give `M H * * *` |
| `month_day` (1 to 31) + `time` | cron `M H D * *` |
| a day but no `time`, or nothing | `falta a hora` |
| two of `in_minutes`, `date`, `weekdays`, `month_day` | `mais de um jeito de dizer o dia` |
| anything that does not parse | `data ou hora inválida` |

- [ ] **Step 1: Write the failing tests**, with `now` = Tuesday 22/12/2026 09:30 local:
  - `test_schedule_table`: one case for each row. `time "09:00"` gives `2026-12-23T12:00:00Z`; `"9:45"` gives `2026-12-22T12:45:00Z`; `in_minutes 120` gives `2026-12-22T14:30:00Z`.
  - `test_weekdays`: `["segunda", "quarta"]`, `"segunda e quarta"`, `"segunda-feira, quarta-feira"` and `["SEG", "Qua"]` give `1,3`; `["sábado", "domingo"]` gives `0,6`; `["feriado"]` raises.
  - `test_numbers_as_text`: `in_minutes "120"` and `month_day "5"` work; `True`, `0`, `-1` raise.
  - `test_job_shape`: equal to the dictionary above, with and without `sid`; `deleteAfterRun` only for `at`.
  - `test_text_is_never_a_shell`: ``'diga "oi"; $HOME `id` 100% ção'`` is the third `argv` item, unchanged; a line break becomes a space; an empty text and 301 characters raise.
  - `test_same_webhook_as_the_brain_skill`: `WEBHOOK_URL` and the query equal the ones of `brain/skills/criar-lembrete/criar.py` (load it with `importlib`).
  - `test_text_of_and_with_text`: a command job; an agentTurn with `PREAMBLE` of the skill; an agentTurn with no preamble; after `with_text` the preamble and `toolsAllow` are the same.
  - `test_when_text` and `test_repeats_text`: `toda segunda-feira e quarta-feira`, `todo dia`, `de segunda-feira a sexta-feira` for `1,2,3,4,5` and `1-5`, `todo dia 5 do mês`, and for another expression `num padrão próprio`.
- [ ] **Step 2:** Run `cd voice_gateway && python3 -m unittest -q test_reminders`. Expected: import error.
- [ ] **Step 3:** Implement. Use the names of days and months of `satelite_modo.py`.
- [ ] **Step 4:** Run again. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): turn a spoken time into a reminder job`.

### Task 2: The scheduler client and the four operations

**Files:** Create `voice_gateway/reminders_client.py`, `voice_gateway/test_reminders_client.py`. Modify `voice_gateway/reminders.py`, `voice_gateway/test_reminders.py`.

**Interfaces — Produces:**

```python
class SchedulerError(Exception): kind: str                    # "refused" or "unknown"
class Scheduler:
    def __init__(self, run=None, timeout_s: float = 10.0)     # run: async (argv) -> (exit_code, stdout)
    async def list(self) -> list[dict]                        # cron.list {} -> ["jobs"]
    async def add(self, job: dict) -> dict                    # cron.add
    async def update(self, job_id: str, patch: dict) -> dict  # cron.update {"id", "patch"}
    async def remove(self, job_id: str) -> None               # cron.remove {"id"}
# in reminders.py
TOOLS = ("create_reminder", "list_reminders", "change_reminder", "cancel_reminder")
class Reminders:
    def __init__(self, scheduler, chat: str, satellites, own: str | None, now=…)   # satellites: () -> dict of the registry
    async def run(self, tool: str, args: dict) -> dict        # never raises
```

The command is `["openclaw", "gateway", "call", method, "--params", json, "--json"]`, with the environment of the process. Exit code other than 0 is `refused`; the time limit (the process is killed), `OSError` or an answer that is not JSON is `unknown`. For `list`, both mean that the list could not be read. No log line has the parameters or the output of an error.

Results. `id` is the first 8 characters of the job id. A reminder is `{"id", "text", "when", "repeats"?, "room"?}`; `room` is the name of the room in the webhook, when it is in the registry.

| Tool | Arguments | Result |
|---|---|---|
| `create_reminder` | `text`, times, `room` | `{"ok": true, "reminder": {…}}` |
| `list_reminders` | `about`, `more` | `{"ok": true, "total", "reminders": up to 5, "remaining"}`, nearest first; `about` filters by words; `more` gives the ones not read yet in this conversation |
| `change_reminder` | `which`, `text`, times, `room` | `{"ok": true, "reminder": {…}}` with the new state |
| `cancel_reminder` | `which` | `{"ok": true, "cancelled": {…}}` |

Problems: `{"ok": false, "reason": …}`. Reasons: the ones of Task 1; `o texto do lembrete está vazio ou passa de 300 caracteres`; `nenhum lembrete combina`; `mais de um lembrete combina` with `candidates` (up to 5) and `total`; `nada para mudar foi informado`; `nenhum cômodo com esse nome` or `mais de um cômodo combina`, with `rooms`; `o agendamento foi recusado: nada mudou`; `sem resposta: não se sabe se mudou`; `não foi possível ler os lembretes agora`.

- [ ] **Step 1: Write the failing tests** (fake `run`; in-memory fake scheduler):
  - Client: exact `argv` for the four methods; exit code 1 is `refused`; a timeout kills the process and is `unknown`; broken JSON is `unknown`; the error text has neither the parameters nor the output.
  - `test_create_says_what_the_scheduler_accepted`: `when` comes from `nextRunAtMs` of the answer.
  - `test_create_in_another_room`, `test_create_with_unknown_room_makes_nothing`, `test_create_from_the_page` (no own room: the webhook has no query).
  - `test_create_no_answer_is_not_known`.
  - `test_list_order_parts_and_filter`: 7 reminders and one job that is not a reminder: 5, then 2 with `more`; `about: "ração"` finds `Comprar ração`.
  - `test_find_by_id_and_by_words`; an equal text wins over a part; `test_two_matches_cancel_nothing`; `test_no_match`.
  - `test_change_text_only`, `test_change_time_only` (one-time to repeating sends `deleteAfterRun: False`, and back `True`), `test_change_room_only` (the patch has only `delivery.completionDestination`), `test_change_nothing`.
  - `test_run_never_raises`: `args` as `None`, `[]`, `{"text": 5}`; an unknown tool.
- [ ] **Step 2:** Run `python3 -m unittest -q test_reminders test_reminders_client`. Expected: failures.
- [ ] **Step 3:** Implement. Match with `rooms.words`: all words of the request are in the text.
- [ ] **Step 4:** Run again. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): make, list, change and cancel reminders in the scheduler`.

### Task 3: The tools, the alert and the page

**Files:** Modify `voice_gateway/bot.py`, `voice_gateway/satelite_modo.py`, `voice_gateway/reminders.py` (texts), `agents/server/friday_server_agent/reminders.py`, `docs/how-it-works/reminders.md`. Test: `voice_gateway/test_reminders_wiring.py`, `tests/agents/test_server_reminders_lost.py`.

**Interfaces — Produces:** `def tool_specs() -> list[dict]` in `reminders.py` (`name`, `description`, `properties`, `required`).

Texts, exact:

```python
D_CREATE = ("Cria um lembrete, que na hora marcada é falado em casa e chega pelo Telegram com o texto pedido. O resultado traz "
            "o dia e a hora que ficaram valendo. Sem hora no pedido, não há lembrete: a hora é uma informação da pessoa. Um "
            "lembrete que precise pesquisar ou fazer algo na hora marcada é com perguntar_ao_cerebro.")
D_LIST = "Lista os lembretes marcados, os mais próximos primeiro, até 5 por vez. O resultado traz o total e quantos ainda faltam."
D_CHANGE = "Muda o texto, o dia, a hora, a repetição ou o cômodo de um lembrete que já existe. O que não for informado fica como está."
D_CANCEL = "Cancela um lembrete. Se mais de um combinar com o pedido, nenhum é cancelado e o resultado traz os candidatos."
P_TEXT = "O que lembrar, como a pessoa vai ouvir na hora."
P_IN_MINUTES = "Daqui a quantos minutos."
P_DATE = "Dia, no formato AAAA-MM-DD. Sem dia, vale a próxima vez que o relógio marcar a hora."
P_TIME = "Hora, no formato HH:MM."
P_WEEKDAYS = "Para repetir: dias da semana, como 'segunda'. Os sete dias valem por todo dia."
P_MONTH_DAY = "Para repetir todo mês: o dia do mês."
P_REMINDER_ROOM = "Cômodo onde toca, quando o pedido cita outro; sem ele, toca aqui."
P_WHICH = "O id do lembrete, ou parte do texto dele."
P_ABOUT = "Parte do texto, para procurar um lembrete."
P_MORE = "true traz os próximos, os que ainda não vieram nesta conversa."
```

Two texts that exist change, and only in these words:
- `DESCRICAO_CRIAR_TIMER`: `é lembrete, e lembrete é com o cérebro.` becomes `é lembrete, e lembrete é com create_reminder.`
- `SYSTEM_INSTRUCTION`: `Se o {DONO} pedir\npara você lembrar de algo, passe o pedido ao cérebro.` becomes `Guardar uma informação na memória também\né com o cérebro; um lembrete com hora é com create_reminder.`

- [ ] **Step 1: Write the failing tests:** the four names in `tool_specs()` equal `TOOLS`; required: `text` for create, `which` for change and cancel, none for list; the texts have no forbidden word (the exception is `D_CREATE`); the two old sentences are gone and the new ones are there; static: each tool is registered through `takeover_session.tool(`, all but `list_reminders` with `cancel_on_interruption=False`, all with `timeout_secs=30`, for a satellite and for the page; `sm.e_comando_da_casa(name)` is false for each; and in the agent, `remember` keeps the text of a `command` job (last `argv` item).
- [ ] **Step 2:** Run `python3 -m unittest -q test_reminders_wiring test_satelite_modo`, and `python3 -m pytest -q tests/agents/test_server_reminders_lost.py` from the root if pytest is there (if not, say so; the controller runs it on the VM). Expected: failures.
- [ ] **Step 3:** Implement. One handler for the four names; the log line has the session, the tool, `ok` and the job id, never the text.
- [ ] **Step 4:** Run the tests and `python3 -m py_compile bot.py`. Expected: OK.
- [ ] **Step 5:** Update `docs/how-it-works/reminders.md` with the skill `writing-friday-how-it-works`: the two ways to make a reminder, what each voice tool does, the time table, another room (remove the limit that says that it is not possible), what happens at its time for each kind, logs, open items. Run `python3 -I scripts/check_how_it_works.py` and `python3 scripts/sweep.py`. Expected: OK and clean.
- [ ] **Step 6:** Commit `feat(voice): reminder tools for the voice`.

### Task 4: Full suite and pull request (controller)

- [ ] `FRIDAY_TEST_DIR=ha-friday-vreminders bash scripts/test-all.sh` in the background; expected `ALL GREEN`; then remove only `~/ha-friday-vreminders` and `~/ha-friday-vreminders-all` on the VM. Run `python3 scripts/public_surface.py`.
- [ ] Push, open a ready PR `feat(voice): reminders by voice without the brain`. The body says that it needs #103 and the room commands first, and has changes, tests, limits, release-note text, `House side` and the live test of the spec as promotion gate. Do not merge.
