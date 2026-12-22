"""Lists by voice (spec 2026-12-22): match what a person says to a list or item name.
Text matching and the operations; the Home Assistant calls are in lists_client.py."""
import asyncio
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable

PART = 5
CANDIDATES = 5
PROBLEM_TEXTS = 5
ITEM_CHARS = 200
NAME_CHARS = 40
NAMES_TIMEOUT_S = 1
DEADLINE_S = 20  # no write starts later: the answer must arrive before the tool's 30 s
TOOLS = ("read_list", "add_to_list", "check_off_list_items", "move_list_items", "create_list")
# Any of these in a result means that not all of the request was done.
PROBLEMS = ("not_found", "ambiguous", "in_both", "not_changed", "not_known")

R_NO_LIST = "nenhuma lista com esse nome"
R_MANY_LISTS = "mais de uma lista combina com esse nome"
R_NO_ITEMS = "nenhum item foi informado"
R_SAME_LIST = "as duas listas são a mesma"
R_BAD_NAME = "o nome da lista tem de 1 a 40 caracteres"
R_NOT_CHANGED = "nada mudou: as listas recusaram o pedido"
R_NOT_KNOWN = "sem resposta das listas: não se sabe se mudou"
R_UNREADABLE = "não foi possível ler as listas agora"

D_READ = ("Lê os itens abertos de uma lista da casa, até 5 por vez. O resultado traz o total e quantos ainda "
          "faltam (remaining).")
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

ARTICLES = {"o", "a", "os", "as", "um", "uma", "de", "da", "do", "das", "dos", "na", "no", "nas", "nos"}
LIST_WORDS = {"lista", "minha", "nossa", "meu"}
SHOPPING = ("shopping", "list")


@dataclass(frozen=True)
class HouseList:
    id: str
    name: str
    default: bool = False


@dataclass(frozen=True)
class Item:
    uid: str
    text: str
    done: bool = False


def _singular(w: str) -> str:
    if len(w) <= 3:
        return w
    if w.endswith(("oes", "aes")):
        w = w[:-3] + "ao"
    elif w.endswith(("ais", "eis", "ois", "uis")):
        w = w[:-2] + "l"
    elif w.endswith("ns"):
        w = w[:-2] + "m"
    elif w.endswith("s"):
        w = w[:-1]
    if w.endswith(("re", "ze")):
        w = w[:-1]
    return w


def words(text: str) -> tuple[str, ...]:
    t = unicodedata.normalize("NFKD", text.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = "".join(c if c.isalnum() else " " for c in t)
    return tuple(_singular(w) for w in t.split() if w not in ARTICLES)


def _name_words(text: str) -> tuple[str, ...]:
    return tuple(w for w in words(text) if w not in LIST_WORDS)


def _pick(q: tuple, options: list, key: Callable) -> tuple[object | None, list]:
    if not q:
        return None, []
    for o in options:
        if key(o) == q:
            return o, []
    part = [o for o in options if set(q) <= set(key(o))]
    if len(part) == 1:
        return part[0], []
    return None, part


def pick(query: str, options: list, text: Callable) -> tuple[object | None, list]:
    return _pick(words(query), options, lambda o: words(text(o)))


def find_list(query: str | None, lists: list[HouseList]) -> tuple[HouseList | None, list[HouseList]]:
    rest = _name_words(query or "")
    default_list = next((x for x in lists if x.default), None)
    if not rest:
        return default_list, []
    named = _equal_list(rest, lists)
    if named:
        return named, []
    return _pick(rest, lists, lambda x: _name_words(x.name))


def _equal_list(rest: tuple, lists: list[HouseList]) -> HouseList | None:
    """The list these name words mean as a whole; a part of a name does not count."""
    for x in lists:
        if _name_words(x.name) == rest:
            return x
    if rest == ("compra",):  # the default list also answers to this while it has its first name
        return next((x for x in lists if x.default and words(x.name) == SHOPPING), None)
    return None


def as_items(value) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, (list, tuple)) else [value]
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def _existing(name: str, lists: list[HouseList]) -> HouseList | None:
    """The list that a new one with this name would repeat."""
    rest = _name_words(name)
    if rest:
        return _equal_list(rest, lists)
    # A name of list words only ("Lista") is compared as it is.
    return next((x for x in lists if _item_key(x.name) == _item_key(name)), None)


def _item_key(text: str) -> tuple[str, ...]:
    return words(text) or (text.casefold(),)


def _open(items: list[Item]) -> list[Item]:
    return [i for i in items if not i.done]


def _unique(said: list[str]) -> list[str]:
    first = {}
    for text in said:
        first.setdefault(_item_key(text), text)
    return list(first.values())


def _match(said: list[str], there: list[Item]) -> tuple[list[Item], list[str], list[dict]]:
    """Each text is matched against what the ones before it left: (found, not found, ambiguous).
    A repeated text counts once: it must not fall back to another item."""
    left = list(there)
    found, missing, ambiguous = [], [], []
    for text in _unique(said):
        item, candidates = pick(text, left, lambda i: i.text)
        if item:
            found.append(item)
            left.remove(item)
        elif candidates:
            ambiguous.append({"said": text, "candidates": [c.text for c in candidates[:CANDIDATES]],
                              "total": len(candidates)})
        else:
            missing.append(text)
    return found, missing, ambiguous


def _capital(text: str) -> str:
    first = text.split()[0]
    return text[0].upper() + text[1:] if first == first.lower() else text  # "iPhone" stays


def _result(**keys) -> dict:
    ok = not any(keys.get(k) for k in PROBLEMS)
    if keys.get("not_known"):  # then the number of open items is not known either
        keys.pop("total", None)
        keys.pop("remaining", None)
    for key in ("not_changed", "not_known", "in_both"):
        if len(keys.get(key, ())) > PROBLEM_TEXTS:
            keys[f"{key}_total"] = len(keys[key])
            keys[key] = keys[key][:PROBLEM_TEXTS]
    return {"ok": ok, **{k: v for k, v in keys.items() if v != []}}


def _text(description: str) -> dict:
    return {"type": "string", "description": description}


def _flag(description: str) -> dict:
    return {"type": "boolean", "description": description}


def _texts(description: str) -> dict:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def tool_specs(names: list[str]) -> list[dict]:
    """What the voice reads about each tool; names are the lists that exist now, when known."""
    read = f"{D_READ} Listas que existem agora: {', '.join(names)}." if names else D_READ
    rows = (
        (read, {"list": _text(P_LIST), "more": _flag(P_MORE)}, []),
        (D_ADD, {"list": _text(P_LIST), "items": _texts(P_ITEMS_ADD)}, ["items"]),
        (D_CHECK, {"list": _text(P_LIST), "items": _texts(P_ITEMS_FIND), "all": _flag(P_ALL)}, []),
        (D_MOVE, {"from_list": _text(P_FROM), "to_list": _text(P_TO), "items": _texts(P_ITEMS_FIND),
                  "all": _flag(P_ALL)}, ["from_list", "to_list"]),
        (D_CREATE, {"name": _text(P_NAME), "items": _texts(P_ITEMS_ADD)}, ["name"]),
    )
    return [{"name": name, "description": d, "properties": p, "required": r}
            for name, (d, p, r) in zip(TOOLS, rows)]


def without_old_tools(tools: list) -> list:
    """The Home Assistant list tools, which these replace, left out."""
    return [t for t in tools if not t.name.startswith("todo__")]


def log_summary(result: dict) -> str:
    """A result as one log line: counts and the reason, no item text and no list name."""
    parts = [f"ok={result.get('ok')}"]
    for key, value in result.items():
        if isinstance(value, list):
            parts.append(f"{key}={result.get(f'{key}_total', len(value))}")
        elif key in ("checked_off_count", "moved_count"):
            parts.append(f"{key.removesuffix('_count')}={value}")
    if result.get("reason"):
        parts.append(f"reason={result['reason']}")
    return " ".join(parts)


class _Problem(Exception):
    """The whole request cannot be done."""

    def __init__(self, reason: str, lists: list[HouseList] | None = None):
        super().__init__(reason)
        self.answer = {"ok": False, "reason": reason}
        if lists is not None:
            self.answer["lists"] = [x.name for x in lists]


class HouseLists:
    """The list tools of one conversation."""

    def __init__(self, client, clock=time.monotonic):
        self._client = client
        self._clock = clock
        self._deadline = 0.0  # of the request that holds the lock
        self._lock = asyncio.Lock()
        self._read: dict[str, set[str]] = {}  # list id -> uids already read aloud
        self._silent = False  # a write of this request got no usable answer

    async def names(self) -> list[str]:
        try:
            return [x.name for x in await asyncio.wait_for(self._client.lists(), NAMES_TIMEOUT_S)]
        except Exception:
            return []

    async def run(self, tool: str, args: dict) -> dict:
        args = args if isinstance(args, dict) else {}
        deadline = self._clock() + DEADLINE_S  # the wait for the lock counts too
        async with self._lock:
            self._silent, self._deadline = False, deadline
            try:
                if tool not in TOOLS:
                    raise _Problem(R_NOT_KNOWN)
                if self._late():
                    raise _Problem(R_UNREADABLE if tool == "read_list" else R_NOT_CHANGED)
                return await getattr(self, f"_{tool}")(args)
            except _Problem as p:
                return p.answer
            except Exception:
                return {"ok": False, "reason": R_NOT_KNOWN}

    def _late(self) -> bool:
        return self._clock() >= self._deadline

    async def _lists(self) -> list[HouseList]:
        try:
            return await self._client.lists()
        except Exception:
            raise _Problem(R_UNREADABLE) from None

    async def _items(self, house_list: HouseList) -> list[Item]:
        try:
            return await self._client.items(house_list.id)
        except Exception:
            raise _Problem(R_UNREADABLE) from None

    def _resolve(self, name, lists: list[HouseList]) -> HouseList:
        if name is not None and not isinstance(name, str):
            raise _Problem(R_NO_LIST, lists)  # never the default list in place of a bad name
        found, candidates = find_list(name, lists)
        if found:
            return found
        if candidates:
            raise _Problem(R_MANY_LISTS, candidates)
        raise _Problem(R_NO_LIST, lists)

    async def _write(self, method, *args) -> str | None:
        """None when done, else the result key for what was not."""
        if self._silent or self._late():  # each more write could hold the list for another timeout
            return "not_changed"
        try:
            await method(*args)
        except Exception as e:
            if getattr(e, "kind", "unknown") == "refused":
                return "not_changed"
            self._silent = True
            return "not_known"
        return None

    async def _put(self, list_id: str, text: str, there: list[Item], failed: dict) -> tuple[str, str]:
        """Make text an open item of the list: (result key, text). Keeps there and failed up to date."""
        key = _item_key(text)
        if key in failed:
            return failed[key], text
        same = [i for i in there if _item_key(i.text) == key]
        for item in same:
            if not item.done:
                return "already_there", item.text
        if same:
            text = same[0].text
            problem = await self._write(self._client.set_done, list_id, same[0].uid, False)
        else:
            problem = await self._write(self._client.add, list_id, text)
        if problem:
            failed[key] = problem
            return problem, text
        if same:
            there[there.index(same[0])] = Item(same[0].uid, text)
        else:
            there.append(Item("", text))
        return "added", text

    async def _put_all(self, list_id: str, said: list[str], there: list[Item]) -> dict:
        out = {"added": [], "already_there": [], "not_changed": [], "not_known": []}
        failed = {}
        for text in _unique(said):
            if len(text) > ITEM_CHARS:
                out["not_changed"].append(text)
                continue
            key, text = await self._put(list_id, _capital(text), there, failed)
            out[key].append(text)
        return out

    async def _read_list(self, args: dict) -> dict:
        target = self._resolve(args.get("list"), await self._lists())
        there = _open(await self._items(target))
        read = self._read.get(target.id, set()) if args.get("more") is True else set()
        unread = [i for i in there if i.uid not in read]
        part = unread[:PART]
        self._read[target.id] = read | {i.uid for i in part}
        return _result(list=target.name, total=len(there), items=[i.text for i in part],
                       remaining=len(unread) - len(part))

    async def _add_to_list(self, args: dict) -> dict:
        said = as_items(args.get("items"))
        if not said:
            raise _Problem(R_NO_ITEMS)
        target = self._resolve(args.get("list"), await self._lists())
        there = await self._items(target)
        out = await self._put_all(target.id, said, there)
        return _result(list=target.name, **out, total=len(_open(there)))

    async def _check_off_list_items(self, args: dict) -> dict:
        every = args.get("all") is True
        said = as_items(args.get("items"))
        if not (every or said):
            raise _Problem(R_NO_ITEMS)
        target = self._resolve(args.get("list"), await self._lists())
        there = _open(await self._items(target))
        found, missing, ambiguous = (there, [], []) if every else _match(said, there)
        out = {"checked_off": [], "not_changed": [], "not_known": []}
        for item in found:
            problem = await self._write(self._client.set_done, target.id, item.uid, True)
            out[problem or "checked_off"].append(item.text)
        count = len(out["checked_off"])
        if every:
            del out["checked_off"]
            out["checked_off_count"] = count
        return _result(list=target.name, **out, not_found=missing, ambiguous=ambiguous,
                       remaining=len(there) - count)

    async def _move_list_items(self, args: dict) -> dict:
        every = args.get("all") is True
        said = as_items(args.get("items"))
        if not (every or said):
            raise _Problem(R_NO_ITEMS)
        lists = await self._lists()
        origin = self._resolve(args.get("from_list"), lists)
        target = self._resolve(args.get("to_list"), lists)
        if origin.id == target.id:
            raise _Problem(R_SAME_LIST)
        here = _open(await self._items(origin))
        there = await self._items(target)
        found, missing, ambiguous = (here, [], []) if every else _match(said, here)
        out = {"moved": [], "in_both": [], "not_changed": [], "not_known": []}
        failed = {}
        # The destination is written first: a failure leaves the item in both lists, never in none.
        for item in found:
            key, _ = await self._put(target.id, item.text, there, failed)
            if key == "already_there" and self._silent:
                key = "not_changed"  # the remove is not tried
            elif key in ("added", "already_there"):
                problem = await self._write(self._client.remove, origin.id, item.uid)
                # with no answer, the item may be gone from the origin
                key = {None: "moved", "not_changed": "in_both"}.get(problem, problem)
            out[key].append(item.text)
        count = len(out["moved"])
        if every:
            del out["moved"]
            out["moved_count"] = count
        return _result(from_list=origin.name, to_list=target.name, **out,
                       not_found=missing, ambiguous=ambiguous)

    async def _create_list(self, args: dict) -> dict:
        name = args.get("name")
        name = name.strip() if isinstance(name, str) else ""
        if not 0 < len(name) <= NAME_CHARS:
            raise _Problem(R_BAD_NAME)
        said = as_items(args.get("items"))
        lists = await self._lists()
        target = _existing(name, lists)
        created = target is None
        there = [] if created or not said else await self._items(target)
        if created:
            if self._late():
                raise _Problem(R_NOT_CHANGED)
            try:
                target = await self._client.create(name)
            except Exception as e:
                refused = getattr(e, "kind", "unknown") == "refused"
                raise _Problem(R_NOT_CHANGED if refused else R_NOT_KNOWN) from None
        if not said:
            return _result(created=created, list=target.name)
        out = await self._put_all(target.id, said, there)
        return _result(created=created, list=target.name, **out, total=len(_open(there)))
