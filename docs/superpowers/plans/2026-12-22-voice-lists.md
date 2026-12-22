# Lists by Voice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** F.R.I.D.A.Y. reads, adds to, checks off, moves and creates Home Assistant lists by voice, at most 5 items at a time.

**Architecture:** `lists.py` holds the matching, the parts of 5, the five operations and the texts the model reads; it has no network and no pipecat. `lists_client.py` makes the Home Assistant REST calls. `bot.py` declares the five tools in place of the four `todo__*` tools of the Home Assistant MCP.

**Tech Stack:** Python 3.13+, `unittest`, `aiohttp` (imported only when the client makes a call), Pipecat 1.12 `FunctionSchema`.

**Spec:** `docs/superpowers/specs/2026-12-22-voice-lists-design.md`. Read it first.

## Global Constraints

- Work in the worktree `/config/dev/ha-friday-wt-lists`, branch `feat/voice-lists`. Never edit files on the VM. No deploy, merge, tag or container restart.
- No call to a paid model. No test writes to a real Home Assistant list.
- Never print tokens or read `/srv/friday/secrets`.
- Code, names, comments and commits in English. Texts the model reads in pt-BR, as facts: no orders ("você deve", "sempre", "nunca"), no ready phrases, and none of the words "satélite", "cérebro", "modelo", "ferramenta", "servidor", "Home Assistant".
- No house data in the repo: test lists and items are invented ("Mercado", "Oficina", "leite").
- `lists.py` and its tests import only the standard library, so they run on HAOS: `cd voice_gateway && python3 -m unittest -q test_lists test_lists_client`. HAOS has no `aiohttp` or `loguru`.
- The part size is 5, fixed in code. A list name has 1 to 40 characters, an item 1 to 200.
- Commits end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- If the code found differs from what this plan states, stop and report. Do not guess.

## Review Focus

1. **Plural and singular:** "risca as pilhas" with the item "Pilha AA" finds it. (Task 1)
2. **An item checked off between two parts:** "próximos" skips no item and repeats none. (Task 3)
3. **`items` arrives as one string, not an array:** Gemini does not enforce the schema; the string is one item. (Task 1)
4. **Home Assistant stops in the middle of a request with several items:** the items done are reported as done, the others as not changed or not known. (Task 3)
5. **"Minha lista" with no name:** the shopping list is used and the result says its name. (Task 3)

---

### Task 1: Names and matching

**Files:**
- Create: `voice_gateway/lists.py`
- Test: `voice_gateway/test_lists.py`

**Interfaces — Produces:**

```python
PART = 5
@dataclass(frozen=True)
class HouseList: id: str; name: str; default: bool = False
@dataclass(frozen=True)
class Item: uid: str; text: str; done: bool = False
def words(text: str) -> tuple[str, ...]
def pick(query: str, options: list, text: Callable) -> tuple[object | None, list]   # (match, candidates)
def find_list(query: str | None, lists: list[HouseList]) -> tuple[HouseList | None, list[HouseList]]
def as_items(value) -> list[str]
```

- [ ] **Step 1: Write the failing tests**

```python
I = lambda *t: [ls.Item(str(n), x) for n, x in enumerate(t)]
def found(q, *t):
    m, c = ls.pick(q, I(*t), lambda i: i.text)
    return m and m.text, [x.text for x in c]

class TestMatching(unittest.TestCase):
    def test_words(self):
        self.assertEqual(ls.words("  O Café da Cápsula! "), ("cafe", "capsula"))
        self.assertEqual(ls.words("Pilhas"), ls.words("pilha"))
        self.assertEqual(ls.words("gás"), ("gas",))            # 3 letters: the final s stays
        self.assertEqual(ls.words("o de a"), ())
    def test_equal_text_wins_over_part(self):
        self.assertEqual(found("café", "Café de cápsula", "Café"), ("Café", []))
    def test_part_of_the_name(self):
        self.assertEqual(found("feedback de luz", "Leite", "Feedback na luz do volume"), ("Feedback na luz do volume", []))
    def test_plural(self):
        self.assertEqual(found("pilhas", "Pilha AA", "Leite"), ("Pilha AA", []))
    def test_two_candidates_change_nothing(self):
        self.assertEqual(found("saco", "Saco de lixo", "Leite", "Saco de pão"), (None, ["Saco de lixo", "Saco de pão"]))
    def test_same_text_twice_uses_the_first(self):
        m, c = ls.pick("café", I("Café", "café"), lambda i: i.text)
        self.assertEqual((m.uid, c), ("0", []))
    def test_no_match(self):
        self.assertEqual(found("arroz", "Leite"), (None, []))
        self.assertEqual(found("o", "O leite"), (None, []))    # only an article: no match

class TestLists(unittest.TestCase):
    L = [ls.HouseList("todo.a", "Shopping list", True), ls.HouseList("todo.b", "Ideias de automação"),
         ls.HouseList("todo.c", "Ideias de jardim")]
    def test_find(self):
        for q, want in ((None, "todo.a"), ("", "todo.a"), ("minha lista", "todo.a"), ("lista de compras", "todo.a"),
                        ("shopping list", "todo.a"), ("IDEIAS DE AUTOMACAO", "todo.b"), ("jardim", "todo.c")):
            self.assertEqual(ls.find_list(q, self.L)[0].id, want, q)
    def test_ambiguous_and_unknown(self):
        self.assertEqual([x.id for x in ls.find_list("ideias", self.L)[1]], ["todo.b", "todo.c"])
        self.assertEqual(ls.find_list("viagem", self.L), (None, []))
    def test_no_name_and_no_default(self):
        self.assertEqual(ls.find_list(None, self.L[1:]), (None, []))
    def test_as_items(self):
        self.assertEqual(ls.as_items("leite"), ["leite"])
        self.assertEqual(ls.as_items([" leite ", "", None, 3, "pão"]), ["leite", "pão"])
        self.assertEqual(ls.as_items(None), [])
```

- [ ] **Step 2:** Run `cd voice_gateway && python3 -m unittest -q test_lists`. Expected: import error, no module `lists`.
- [ ] **Step 3: Implement in `lists.py`.** `words`: NFKD without accents, casefold, split on anything that is not a letter or digit, drop `{"o","a","os","as","um","uma","de","da","do","das","dos","na","no","nas","nos"}`, and drop one final "s" from words longer than 3 letters. `pick`: options with the same `words` win (the first one); else the options whose words contain every word of the query; one gives the match, more give the candidates; a query with no words gives `(None, [])`. `find_list`: remove also "lista", "minha", "nossa", "meu"; when nothing is left, return the default list; a query equal to "compras" also matches the default list.
- [ ] **Step 4:** Run the same command. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): match list and item names by what a person says`.

### Task 2: Home Assistant client

**Files:**
- Create: `voice_gateway/lists_client.py`
- Test: `voice_gateway/test_lists_client.py`

**Interfaces:**
- Consumes: `HouseList`, `Item` from Task 1.
- Produces:

```python
class ListsError(Exception):          # .kind is "refused" (HA said no: nothing changed) or "unknown" (no answer)
    def __init__(self, kind: str, detail: str = "")
class ListsClient:
    def __init__(self, base_url: str, token: str, request=None, sleep=asyncio.sleep)
    async def lists(self) -> list[HouseList]
    async def items(self, list_id: str) -> list[Item]                 # open and done, in the order of HA
    async def add(self, list_id: str, text: str) -> None
    async def set_done(self, list_id: str, uid: str, done: bool) -> None
    async def remove(self, list_id: str, uid: str) -> None
    async def create(self, name: str) -> HouseList
```

`request` is `async (method, path, body) -> (status, data)`. The default one uses `aiohttp`, imported inside the function, with a limit of 3 s for each call and the bearer token.

Calls, all checked on HA 2026.12.3 on 22/12 except the two of `create`:

| Method | Call |
|---|---|
| `lists` | `POST /api/template` with `{"template": LISTS_TEMPLATE}`; the answer is JSON text |
| `items` | `POST /api/services/todo/get_items?return_response`, `{"entity_id": id, "status": ["needs_action", "completed"]}`; read `service_response[id]["items"]`, fields `uid`, `summary`, `status` |
| `add` | `POST /api/services/todo/add_item`, `{"entity_id": id, "item": text}` |
| `set_done` | `POST /api/services/todo/update_item`, `{"entity_id": id, "item": uid, "status": "completed" or "needs_action"}` |
| `remove` | `POST /api/services/todo/remove_item`, `{"entity_id": id, "item": [uid]}` |
| `create` | `POST /api/config/config_entries/flow` `{"handler": "local_todo"}`, then `POST /api/config/config_entries/flow/<flow_id>` `{"todo_list_name": name}` |

```python
LISTS_TEMPLATE = ('{% set ns=namespace(l=[]) %}{% for p in ["shopping_list","local_todo"] %}'
  '{% for e in integration_entities(p) if e.startswith("todo.") %}'
  '{% set ns.l=ns.l+[{"id":e,"name":state_attr(e,"friendly_name"),"default":p=="shopping_list"}] %}'
  '{% endfor %}{% endfor %}{{ ns.l|to_json }}')
```

- [ ] **Step 1: Write the failing tests** with a fake `request` that records calls and returns queued answers:
  - `test_lists_reads_both_integrations`: two rows give two `HouseList`; a row with a null name is left out; the template text has no "alexa".
  - `test_items_keep_order_and_status`: `needs_action` gives `done=False`, `completed` gives `done=True`.
  - `test_writes_send_the_uid`: `set_done`, `remove` and `add` send exactly the bodies of the table.
  - `test_http_error_is_refused`: status 500 raises `ListsError` with `kind == "refused"`.
  - `test_no_answer_is_unknown`: `asyncio.TimeoutError` and `OSError` from `request` raise `kind == "unknown"`.
  - `test_create_waits_for_the_entity`: `lists` returns the new name only on the third read; `create` returns that `HouseList`, with `sleep(0.2)` two times.
  - `test_create_that_never_appears_is_unknown`: after 15 reads, `kind == "unknown"`.
  - `test_create_refused_closes_the_flow`: the second answer has `type: "form"`, or `type: "abort"`; `kind == "refused"`; for `form`, a `DELETE` of the flow is sent.
  - `test_the_error_text_has_no_token`.
- [ ] **Step 2:** Run `python3 -m unittest -q test_lists_client`. Expected: import error.
- [ ] **Step 3: Implement.** One private method makes the call and maps errors: status 400 or more is `refused`; a timeout, `OSError` or `aiohttp.ClientError` is `unknown`. A malformed read answer is `unknown`. `create` finds the new list by equal name among the ids that did not exist before it.
- [ ] **Step 4:** Run it again. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): Home Assistant client for the house lists`.

### Task 3: The five operations

**Files:**
- Modify: `voice_gateway/lists.py`
- Test: `voice_gateway/test_lists.py`

**Interfaces:**
- Consumes: Tasks 1 and 2. `lists.py` must not import `lists_client.py`; it reads the `kind` attribute of the exception (`getattr(e, "kind", "unknown")`).
- Produces:

```python
class HouseLists:
    def __init__(self, client)
    async def names(self) -> list[str]                       # [] on any failure or after 1 s
    async def run(self, tool: str, args: dict) -> dict       # dispatch by tool name; never raises
TOOLS = ("read_list", "add_to_list", "check_off_list_items", "move_list_items", "create_list")
```

One `HouseLists` lives for one conversation. An `asyncio.Lock` runs one operation at a time. Lists and items are read again in each operation; nothing is cached except the uids already read aloud, per list.

Result keys. Empty ones are left out; `ok` is false when nothing was done or any item failed or was ambiguous.

| Tool | Keys |
|---|---|
| `read_list` | `ok, list, total, items, remaining` |
| `add_to_list` | `ok, list, added, already_there, not_changed, not_known, total` |
| `check_off_list_items` | `ok, list, checked_off, not_found, ambiguous, not_changed, not_known, remaining`; with `all`: `checked_off_count` instead of `checked_off` |
| `move_list_items` | `ok, from_list, to_list, moved, in_both, not_found, ambiguous, not_changed, not_known`; with `all`: `moved_count` instead of `moved` |
| `create_list` | `ok, created, list` and the keys of `add_to_list` when there are items |

An `ambiguous` entry is `{"said": str, "candidates": [up to 5 texts], "total": int}`. Problems with the whole request are `{"ok": False, "reason": str}`, plus `lists` (names) for a list problem. Reasons, exact:

```python
R_NO_LIST = "nenhuma lista com esse nome"
R_MANY_LISTS = "mais de uma lista combina com esse nome"
R_NO_ITEMS = "nenhum item foi informado"
R_SAME_LIST = "as duas listas são a mesma"
R_BAD_NAME = "o nome da lista tem de 1 a 40 caracteres"
R_NOT_CHANGED = "nada mudou: as listas recusaram o pedido"
R_NOT_KNOWN = "sem resposta das listas: não se sabe se mudou"
R_UNREADABLE = "não foi possível ler as listas agora"
```

- [ ] **Step 1: Write the failing tests** with an in-memory `FakeClient` (same methods as `ListsClient`; `fail` maps a method and text to an exception that has a `kind`). Names and assertions:
  - `test_read_parts`: for 0, 1, 5, 6, 10, 11 and 21 open items, call `read_list`, then `more: true` until `remaining == 0`. Each part has at most 5; the parts joined equal the list; with 6 the first `remaining` is 1; with 0, `items` is absent, `total == 0`, `ok` is true.
  - `test_read_without_more_starts_again`.
  - `test_item_checked_off_between_parts_skips_nothing`: 7 items, read, check off the 2nd, `more: true` gives exactly the 6th and 7th.
  - `test_done_items_are_not_read`.
  - `test_no_list_name_uses_the_default`: `list == "Mercado"` in the result.
  - `test_unknown_list_returns_the_names` and `test_ambiguous_list_returns_the_candidates`: no write was made.
  - `test_add`: `["leite", "pão"]` gives the texts "Leite" and "Pão" (first letter upper, rest untouched).
  - `test_add_open_item_is_not_repeated`, also when the same item comes twice in one request.
  - `test_add_done_item_is_opened_again`: `set_done(uid, False)`, no `add`; the text is in `added`.
  - `test_check_off_several`: one clear, one ambiguous, one missing: the clear one is done, `ok` is false, and each is under its key.
  - `test_check_off_all`: `checked_off_count == 3`, `remaining` absent or 0, no `remove` call.
  - `test_check_off_without_items`: `R_NO_ITEMS`.
  - `test_failure_in_the_middle`: 3 items, the 2nd is `refused`, the 3rd is `unknown`: one under each of `checked_off`, `not_changed`, `not_known`.
  - `test_move_adds_before_removing`: the order of calls is `add`, then `remove`.
  - `test_move_whose_remove_fails`: the text is in `in_both`, `ok` is false, and it is still in the origin.
  - `test_move_whose_add_fails_removes_nothing`.
  - `test_move_to_the_same_list`: `R_SAME_LIST`.
  - `test_create_with_items`, `test_create_existing_adds_to_it` (`created` is false), `test_create_bad_name` for `""`, `"x" * 41` and `5`.
  - `test_unreadable_lists`: `R_UNREADABLE` when the first read fails; `names()` gives `[]`.
  - `test_run_never_raises`: `args` as `None`, `[]`, `{"items": 5}`, `{"all": "true"}`; an unknown tool name.
- [ ] **Step 2:** Run `python3 -m unittest -q test_lists`. Expected: failures, no `HouseLists`.
- [ ] **Step 3: Implement.** `all` counts only when it is `True`. In a request with several items, match each one against the items still open after the ones before it. `total` and `remaining` count open items after the change. `move` uses the same rules as `add` in the destination (an equal open item there is not repeated).
- [ ] **Step 4:** Run both test files. Expected: OK.
- [ ] **Step 5:** Commit `feat(voice): read, add, check off, move and create lists in parts of 5`.

### Task 4: Tools in the voice gateway, and the page

**Files:**
- Modify: `voice_gateway/lists.py` (descriptions), `voice_gateway/bot.py` (`build_tools`, the `asyncio.gather` that calls it, the registrations)
- Create: `docs/how-it-works/lists.md`; modify `docs/how-it-works/README.md` (one row)
- Test: `voice_gateway/test_lists_wiring.py`

**Interfaces:**
- Consumes: `HouseLists`, `TOOLS`, `ListsClient`.
- Produces: `def tool_specs(names: list[str]) -> list[dict]` in `lists.py` (`name`, `description`, `properties`, `required`), and `def without_old_tools(tools: list) -> list` (drops tools whose `.name` starts with `todo__`).

Texts, exact:

```python
D_READ = ("Lê os itens abertos de uma lista da casa, até 5 por vez. O resultado traz o total e quantos ainda "
          "faltam (remaining).")          # + " Listas que existem agora: A, B." when names is not empty
D_ADD = "Põe um ou mais itens numa lista da casa. Um item que já está aberto não se repete."
D_CHECK = ("Risca itens de uma lista da casa: 'risca', 'tira', 'já comprei', 'limpa a lista'. O item riscado sai da "
           "leitura e pode ser recuperado no aplicativo; a lista continua existindo.")
D_MOVE = "Passa itens de uma lista da casa para outra."
D_CREATE = ("Cria uma lista da casa e, se houver, já põe itens nela. Apagar uma lista inteira só é possível pelo "
            "aplicativo.")
P_LIST = "Nome da lista. Sem nome, vale a lista de compras."
P_MORE = "true traz os próximos itens, os que ainda não vieram nesta conversa; sem ele, a leitura vem do começo."
P_ITEMS_ADD = "Os itens, um por elemento."
P_ITEMS_FIND = "Os itens, um por elemento, como a pessoa disse; parte do nome basta."
P_ALL = "true vale para todos os itens abertos da lista."
P_FROM, P_TO, P_NAME = "Lista de onde os itens saem.", "Lista para onde os itens vão.", "Nome da lista nova."
```

`items` is `{"type": "array", "items": {"type": "string"}}`. Required: `add_to_list` `items`; `move_list_items` `from_list`, `to_list`; `create_list` `name`; the other two none.

- [ ] **Step 1: Write the failing tests** in `test_lists_wiring.py` (static, as in `test_voice_skills_wiring.py`; `bot.py` does not start in tests):
  - `test_specs`: the names equal `TOOLS`; `tool_specs(["Mercado"])[0]["description"]` ends with `"Listas que existem agora: Mercado."`; `tool_specs([])` has no "Listas que existem".
  - `test_texts_are_facts`: no description, parameter text or `R_*` reason contains a forbidden word of the Global Constraints.
  - `test_old_tools_leave_the_voice`: from `["todo__get_items", "todo__HassListAddItem", "light__HassLightSet"]` only the light stays.
  - `test_routines_keep_the_old_tools`: in `bot.py`, `nomes_mcp = {t.name for t in ha_tools.standard_tools}` is unchanged, and `_ferramentas_e_inventario` still calls `build_tools(True)`.
  - `test_registered`: the source of `bot.py` registers every name of `ls.TOOLS` through `takeover_session.tool(`; every tool except `read_list` has `cancel_on_interruption=False`.
  - `test_not_a_house_command`: `sm.e_comando_da_casa(name)` is false for every name, so the conversation stays open after a list request.
- [ ] **Step 2:** Run it. Expected: failures.
- [ ] **Step 3: Implement.**
  - `build_tools(..., house_lists=None)`: with `None`, nothing changes. With a `HouseLists`, read `names()` in parallel with `mcp.tools()`, use `without_old_tools(ha_tools.standard_tools)` for the declared tools, and append one `FunctionSchema` for each spec, also when the MCP fails. `nomes_mcp` stays complete, because taught routines run from it.
  - In the conversation: `listas = ls.HouseLists(lc.ListsClient(HA_URL, os.environ["FRIDAY_HA_TOKEN"]))`, passed to the `build_tools` of the `gather`. It applies to a satellite and to the page.
  - One handler for the five names: `r = await listas.run(params.function_name, params.arguments)`, a log line with the session, the tool, `ok` and the counts (no item texts), and `await params.result_callback(r)`. Register with `timeout_secs=30`.
- [ ] **Step 4:** Run `python3 -m unittest -q test_lists test_lists_client test_lists_wiring` and `python3 -m py_compile bot.py`. Expected: OK.
- [ ] **Step 5: Write `docs/how-it-works/lists.md`** with the skill `writing-friday-how-it-works`. Subjects: which lists, reading in parts of 5, how an item is found, what each change does, logs, open items (the creation by voice waits for the live test; a routine taught by demonstration does not learn the new tools). No house data. Run `python3 -I scripts/check_how_it_works.py` and `python3 scripts/sweep.py`. Expected: OK and clean.
- [ ] **Step 6:** Commit `feat(voice): list tools in place of the four Home Assistant ones`.

### Task 5: Full suite and pull request

- [ ] **Step 1:** `git fetch origin && git rebase origin/master`. A conflict: stop and report.
- [ ] **Step 2:** `FRIDAY_TEST_DIR=ha-friday-lists bash scripts/test-all.sh` in the background (about 8 min). Expected last line: `ALL GREEN`. Then remove only `~/ha-friday-lists` and `~/ha-friday-lists-all` on the VM.
- [ ] **Step 3:** Run `python3 scripts/public_surface.py`. Expected: OK. If it calls a removed voice tool breaking, stop and report.
- [ ] **Step 4:** Push and open a PR, ready and not draft. Title: `feat(voice): lists by voice`. The body has: what changes, tests, limits, the text for the release notes (`New features`, and `Behaviour changes` for the removed tools), `House side` (the steps below), the promotion gate of the spec, and the last line `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- [ ] **Step 5:** Wait for the checks of the PR and report. Do not merge.

## After the release (main session, with the owner; not for a subagent)

1. Rename "Shopping list" to "Compras" in Home Assistant.
2. Copy once the open items (`status: needs_action`) of the Alexa lists: shopping, automation ideas, electronics, storage room, car. Create the lists that do not exist; skip equal items; not the travel list; delete nothing at Amazon. Show the owner the result.
3. Live test of the spec, on both satellites. It is the first real creation of a list by voice.
