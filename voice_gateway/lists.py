"""Lists by voice (spec 2026-12-22): match what a person says to a list or item name.
Text matching only; the Home Assistant client and the operations come in later parts."""
import unicodedata
from dataclasses import dataclass
from typing import Callable

PART = 5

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
    for x in lists:
        if _name_words(x.name) == rest:
            return x, []
    if rest == ("compra",) and default_list and words(default_list.name) == SHOPPING:
        return default_list, []
    return _pick(rest, lists, lambda x: _name_words(x.name))


def as_items(value) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, (list, tuple)) else [value]
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]
