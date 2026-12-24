"""Something new (spec 2026-12-22): the short playful item of the good morning, written and checked at night by
server/cataloger/something_new.py. This side picks an item, gives it to the voice model and notes what she really said.
It only reads stock.json and only appends to events.ndjson."""
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone

STATE_DIR = os.environ.get("FRIDAY_SOMETHING_NEW", "/srv/friday/state/something-new")
TOOL = "tell_something_new"
MAX_OFFERS = 3  # equal to the nightly job: offered and never recognised as told
BRT = timezone(timedelta(hours=-3))
DESCRIPTION = (
    "Devolve o \"algo novo\": um texto curto e bem-humorado sobre um tema surpresa, escrito para a pessoa se divertir e já "
    "com os fatos conferidos. É o que atende um pedido de algo novo, de uma curiosidade ou de uma novidade qualquer, sem "
    "assunto definido. Notícias, piadas e perguntas sobre um assunto específico não vêm daqui.")
NOT_TOLD = ("a pessoa ainda não ouviu este texto; a graça está nele completo. Só os fatos que estão nele foram "
            "conferidos")
SPEECH_MAX = 1500  # characters after the call: longer than a whole good morning; later talk does not count
AFTER_NOON = "o texto foi escrito para a manhã, e agora são {time}"
EMPTY = "não há nenhum algo novo pronto agora; o próximo é preparado de madrugada"


def tool_spec():
    return dict(name="tell_something_new", description=DESCRIPTION, properties={}, required=[])


def _words(text):
    text = "".join(c for c in unicodedata.normalize("NFD", str(text).casefold()) if unicodedata.category(c) != "Mn")
    return {w for w in re.findall(r"\w+", text) if len(w) >= 5}


def was_told(text, spoken):
    """She said this item: 40% of its longer words, and a quarter of those that come only in its second half, are in what
    she said. The second half tells a whole item from one that the person cut at the start."""
    parts = str(text).split()
    words, start = _words(text), _words(" ".join(parts[:len(parts) // 2]))
    end, said = words - start, _words(spoken)
    return bool(words) and len(words & said) >= 0.4 * len(words) and len(end & said) >= 0.25 * len(end)


def read(state_dir=None):
    """(items, ids already told, {id: times offered}). Anything missing or broken counts as nothing."""
    folder = state_dir or STATE_DIR
    try:
        with open(os.path.join(folder, "stock.json"), encoding="utf-8") as f:
            items = [i for i in json.load(f)["items"] if isinstance(i, dict) and i.get("id") and i.get("text")]
    except (OSError, ValueError, KeyError, TypeError):
        items = []
    told, offers = set(), {}
    try:
        with open(os.path.join(folder, "events.ndjson"), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r["event"] == "told":
                        told.add(r["id"])
                    elif r["event"] == "offered":
                        offers[r["id"]] = offers.get(r["id"], 0) + 1
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return items, told, offers


def choose(items, told, offers, today, skip=()):
    """The item of today first, then the least offered, then the oldest. None when nothing fits."""
    fit = [(0 if i.get("day") == today else 1, offers.get(i["id"], 0), n, i) for n, i in enumerate(items)
           if i["id"] not in told and i["id"] not in skip and offers.get(i["id"], 0) < MAX_OFFERS
           and i.get("day") in (None, today)]
    return min(fit, key=lambda x: x[:3])[3] if fit else None


class Teller:
    """One conversation: gives items and follows her speech to know which one the person heard."""

    def __init__(self, state_dir=None, now=lambda: datetime.now(BRT)):
        self._dir, self._now = state_dir or STATE_DIR, now
        self._given, self._waiting, self._spoken = set(), {}, ""

    def give(self):
        """Result of the tool. Reads and writes files: call it in a thread."""
        now = self._now()
        item = choose(*read(self._dir), now.date().isoformat(), self._given)
        if item is None:
            return {"erro": EMPTY}
        self._given.add(item["id"])
        try:
            self._note("offered", item["id"])
        except OSError:
            pass  # the person still hears it; only the count of the offers is lost
        self._spoken = ""
        self._waiting[item["id"]] = item["text"]
        result = {"algo_novo": item["text"], "situacao": NOT_TOLD}
        if now.hour >= 12 and re.search(r"\bbom dia\b", item["text"], re.I):
            result["hora"] = AFTER_NOON.format(time=f"{now:%H:%M}")
        return result

    def said(self, text):
        """A piece of what she says. Returns the ids that the person has now heard (note them with `note_told`)."""
        if not self._waiting or len(self._spoken) >= SPEECH_MAX:
            return []
        self._spoken += text
        heard = [i for i, t in list(self._waiting.items()) if was_told(t, self._spoken)]
        for i in heard:
            del self._waiting[i]
        return heard

    def cut(self):
        """A person cut her: what she says after this is another answer. An item not heard so far stays in the stock."""
        self._waiting.clear()

    def note_told(self, ids):
        for i in ids:
            self._note("told", i)

    def _note(self, event, item_id):
        line = json.dumps({"event": event, "id": item_id, "ts": self._now().isoformat(timespec="seconds")}) + "\n"
        with open(os.path.join(self._dir, "events.ndjson"), "ab+") as f:
            f.seek(0, os.SEEK_END)
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # a write cut in the middle must not swallow this line
                    f.write(b"\n")
            f.write(line.encode())
