#!/usr/bin/env python3
"""Nightly job of "something new" (spec 2026-12-22): writes the short playful item of the good morning.

A model picks the theme and writes the text. A second call checks each fact against Wikipedia, and this code checks that
the quoted proof is really in the article. Only a text that passes goes into stock.json. The voice gateway reads the
stock and appends to events.ndjson what it offered and what it told; it never writes the stock. Stdlib only."""
import http.client
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

import run_lucid as rl

STATE_DIR = Path(os.environ.get("FRIDAY_SOMETHING_NEW", "/srv/friday/state/something-new"))
HERE = Path(__file__).resolve().parent
WRITER, WRITER_FALLBACK = "gemini-3.1-pro-preview", "gemini-3.8-flash"  # owner's blind test, 22/12/2026: 5 x 2
CHECKER = "gemini-3.8-flash"
SPARES = 2        # items left over for later requests, besides the one of the day
MAX_UNDATED = 5   # nobody is listening: stop writing until some are told
MAX_TRIES = 8     # texts written in one night, at most
MAX_OFFERS = 3    # offered and never recognised as told: out of the stock
DEADLINE_S = 4500  # no new text after this
# (queue, timeout, wait): shorter than the memory run, so that one text, its second writer and its check fit in 3700 s
CALL_STEPS = (("flex", 600, 20), ("standard", 300, 20), ("standard", 300, 0))
REMEMBERED = 180  # items, about six months: after that a theme can come back
THEMES_SHOWN, TEXTS_SHOWN = 60, 5
MIN_WORDS, MAX_WORDS = 20, 70
ARTICLE_MAX = 8000
WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro",
          "dezembro")
_DATED = re.compile(  # on norm(text)
    r"\b(?:hoje(?! em dia)|amanha|ontem|(?:segunda|terca|quarta|quinta|sexta) feira|sabado|domingo|fim de semana|feriado|"
    r"(?:sua|nesta|esta|essa|nossa|boa|na) (?:segunda|terca|quarta|quinta|sexta)(?! (?:vez|parte|posicao|serie))|"
    r"(?<!cidade )(?<!terra )natal|reveillon|ano novo|carnaval|pascoa|aniversario|neste dia|nesta data|dia \d+|"
    r"dia (?:mundial|nacional|internacional|d[aeo]s?)|(?:neste|nesta|no|na|deste|desta) (?:verao|outono|inverno|primavera))\b")
# on the text as it is: without the accent, "março" and "marco", or "maio" and "maiô", are equal
_MONTH_OR_DATE = re.compile(r"\b\d{1,2}/\d{1,2}\b|\b(?<!rio de )(?:" + "|".join(MONTHS) + r")\b", re.I)
_GOOD_MORNING = re.compile(r"\bbo(?:m dia|a tarde|a noite)\b")
# words that say the kind of theme, not the theme
_GENERIC = set("origem palavra palavras expressao historia dia mundial nacional internacional ciencia curiosidade curioso "
               "mania manias sobre como porque invencao descoberta aniversario nome cheiro sono vida".split())
_MARKUP = re.compile("[*_#<>\\[\\]{}|`\U0001F000-\U0001FFFF\u2600-\u27BF]")


# ---------------------------------------------------------------- text
def norm(text):
    text = "".join(c for c in unicodedata.normalize("NFD", str(text).casefold()) if unicodedata.category(c) != "Mn")
    return " ".join(re.findall(r"\w+", text))


def _words(text, size=4):
    return {w for w in norm(text).split() if len(w) >= size}


def is_dated(text):
    """The text names a day, a month or a date of the year, so it does not fit another day."""
    return bool(_DATED.search(norm(text)) or _MONTH_OR_DATE.search(unicodedata.normalize("NFC", text)))


def numbers(text):
    """The numbers of a text as whole values: "1.500", "1,500", "1 500" and "1500" are equal, and "3.000" is not "3"."""
    text = re.sub(r"(?<![\d.,])(\d{1,3})((?:[., \u00a0\u202f]\d{3})+)(?!\d)", lambda m: m[1] + re.sub(r"\D", "", m[2]), text)
    return {n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


def day_in_words(day):
    return f"{WEEKDAYS[day.weekday()]}, {day.day} de {MONTHS[day.month - 1]} de {day.year}"


# ---------------------------------------------------------------- state
def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def read_stock(state=None):
    try:
        items = json.loads((Path(state or STATE_DIR) / "stock.json").read_text(encoding="utf-8"))["items"]
        return [i for i in items if isinstance(i, dict) and i.get("id") and i.get("text")]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"stock not readable, starting again: {type(e).__name__}", file=sys.stderr)
        return []


def read_events(state=None):
    """Lines of events.ndjson: {"event": "offered"|"told", "id", "ts"} from the voice, {"event": "made", ...} from here."""
    try:
        lines = (Path(state or STATE_DIR) / "events.ndjson").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("id") and r.get("event"):
            out.append(r)
    return out


def append_event(record, state=None):
    path = Path(state or STATE_DIR) / "events.ndjson"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab+") as f:
        f.seek(0, os.SEEK_END)
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":  # a write cut in the middle must not swallow this line
                f.write(b"\n")
        f.write((json.dumps(record, ensure_ascii=False) + "\n").encode())


def usable(stock, events, day):
    """The items that can still be told on `day`: not told, not of another day, not offered again and again."""
    told = {e["id"] for e in events if e["event"] == "told"}
    offers = {}
    for e in events:
        if e["event"] == "offered":
            offers[e["id"]] = offers.get(e["id"], 0) + 1
    return [i for i in stock if i["id"] not in told and offers.get(i["id"], 0) < MAX_OFFERS
            and i.get("day") in (None, day.isoformat())]


def history(stock, events):
    """What the listener knows or will hear, oldest first. A text of a past day that was never offered does not count."""
    keep = {e["id"] for e in events if e["event"] in ("told", "offered")} | {i["id"] for i in stock}
    seen, out = set(), []
    for e in events:
        if e["event"] == "made" and e["id"] in keep and e["id"] not in seen:
            seen.add(e["id"])
            out.append(e)
    return out[-REMEMBERED:]


# ---------------------------------------------------------------- Wikipedia
class WikipediaDown(Exception):
    """No answer from Wikipedia: nothing can be checked, so the night stops."""


class Wikipedia:
    """Plain text of an article, in Portuguese and in English. Sends only the title that the model gave."""

    def __init__(self, urlopen=urllib.request.urlopen, sleep=time.sleep):
        self._open, self._sleep, self._cache = urlopen, sleep, {}

    def _api(self, lang, **params):
        url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {"action": "query", "format": "json", "formatversion": 2, **params})
        req = urllib.request.Request(url, headers={"User-Agent": "friday-something-new/1.0"})
        for wait in (20, 60, None):
            self._sleep(1)
            try:
                with self._open(req, timeout=20) as r:
                    return json.loads(r.read().decode("utf-8")).get("query") or {}
            except urllib.error.HTTPError as e:
                e.close()
                if wait is None or e.code not in (429, 500, 502, 503, 504):
                    raise WikipediaDown(f"HTTP {e.code}") from None
                self._sleep(wait)
            except (OSError, ValueError, http.client.HTTPException) as e:
                if wait is None:
                    raise WikipediaDown(type(e).__name__) from None
                self._sleep(wait)

    def _page(self, lang, title):
        pages = self._api(lang, prop="extracts|langlinks", explaintext=1, redirects=1, lllang="en", titles=title).get("pages")
        page = pages[0] if pages else {}
        return None if page.get("missing") or not page.get("extract") else page

    def article(self, title):
        """[(language, title, text)]; empty when there is no such article."""
        title = " ".join(str(title or "").split())[:200]
        if not title:
            return []
        if title not in self._cache:
            page = self._page("pt", title)
            if page is None:
                found = self._api("pt", list="search", srsearch=title, srlimit=1).get("search") or []
                page = self._page("pt", found[0]["title"]) if found else None
            out = []
            if page:
                out.append(("pt", page["title"], page["extract"]))
                links = page.get("langlinks") or []
                english = self._page("en", links[0]["title"]) if links and links[0].get("title") else None
                if english:
                    out.append(("en", english["title"], english["extract"]))
            self._cache[title] = out
        return self._cache[title]


def relevant(text, claims, limit=ARTICLE_MAX):
    """The start of the article and the paragraphs with most words of the claims, in the order of the article."""
    if len(text) <= limit:
        return text
    paragraphs = [p.strip()[:2000] for p in text.split("\n") if p.strip()]
    wanted = _words(claims) | set(re.findall(r"\d+", claims))
    order = sorted(range(len(paragraphs)), key=lambda i: (i > 1, -len(wanted & set(norm(paragraphs[i]).split())), i))
    chosen, size = set(), 0
    for i in order:
        if size + len(paragraphs[i]) <= limit:
            chosen.add(i)
            size += len(paragraphs[i])
    return "\n".join(paragraphs[i] for i in sorted(chosen))


# ---------------------------------------------------------------- one item
class Refused(Exception):
    """The text does not go into the stock; the message is the reason."""


def _strings(value):
    return value.strip() if isinstance(value, str) else ""


def parse_draft(raw):
    data = json.loads(raw)
    data = data[0] if isinstance(data, list) and data else data
    if not isinstance(data, dict):
        raise Refused("answer is not an object")
    theme, text = _strings(data.get("tema")), " ".join(_strings(data.get("texto")).split())
    facts = [{"claim": _strings(f.get("afirmacao")), "article": _strings(f.get("artigo"))}
             for f in data.get("fatos") or [] if isinstance(f, dict)]
    if not theme or not text:
        raise Refused("theme or text missing")
    return {"theme": theme[:80], "text": text, "facts": facts[:6], "dated": data.get("depende_do_dia") is True}


def check_form(draft, past, any_day):
    """Rules that code can judge. Raises Refused."""
    n = len(draft["text"].split())
    if not MIN_WORDS <= n <= MAX_WORDS:
        raise Refused(f"{n} words")
    if _MARKUP.search(draft["text"]) or re.search(r"https?:|www\.", draft["text"]):
        raise Refused("markup, emoji or link")
    if any_day and (draft["dated"] or is_dated(draft["text"]) or _GOOD_MORNING.search(norm(draft["text"]))):
        raise Refused("tied to a day")
    if past and past[-1].get("text", "").rstrip().endswith("?") and draft["text"].endswith("?"):
        raise Refused("two offers or questions in a row")
    theme, articles = _words(draft["theme"]) - _GENERIC, {norm(f["article"]) for f in draft["facts"] if f["article"]}
    for old in past:
        before = _words(old.get("theme", "")) - _GENERIC
        shared = len(theme & before)
        if norm(old.get("theme", "")) == norm(draft["theme"]) or shared >= 2 and shared >= 0.6 * min(len(theme), len(before)):
            raise Refused(f"theme already used: {old.get('theme')}")
        if articles & {norm(a) for a in old.get("articles", [])}:
            raise Refused(f"article already used: {old.get('theme')}")


def check_verdict(verdict, excerpts, draft):
    """Every claim confirmed, each with a proof that is really in one excerpt; each fact that the writer declared; and
    each number of the text inside a proof. Raises Refused."""
    claims = verdict.get("afirmacoes") if isinstance(verdict, dict) else None
    if not isinstance(claims, list):
        raise Refused("the check gave no list")
    sources, proofs, declared = [f" {norm(e)} " for e in excerpts], [], set()
    for c in claims:
        c = c if isinstance(c, dict) else {}
        name, raw = _strings(c.get("afirmacao"))[:120], _strings(c.get("prova"))
        if c.get("situacao") != "confirmada":
            raise Refused(f"{c.get('situacao')}: {name}")
        if len(norm(raw)) < 12 or not any(f" {norm(raw)} " in source for source in sources):
            raise Refused(f"proof not in the article: {name}")
        proofs.append(raw)
        declared.add(c.get("declarado"))
    missing = set(range(1, len(draft["facts"]) + 1)) - declared
    if missing:
        raise Refused(f"declared fact not checked: {draft['facts'][min(missing) - 1]['claim'][:120]}")
    loose = numbers(draft["text"]) - set().union(*map(numbers, proofs))
    if loose:
        raise Refused(f"number with no proof: {', '.join(sorted(loose))}")


class Night:
    def __init__(self, key, day, state=None, call=None, wiki=None, clock=time.monotonic):
        self.key, self.day, self.state = key, day, Path(state or STATE_DIR)
        self._call, self.wiki, self._clock = call or rl.call_gemini, wiki or Wikipedia(), clock
        self._started, self._calls = clock(), 0
        self.writer = WRITER

    def late(self):
        return self._clock() - self._started > DEADLINE_S

    def ask(self, model, system, content):
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": content}]}],
                "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 16000}}
        resp = self._call(body, self.key, model=model, steps=CALL_STEPS)
        self._calls += 1
        rl.record_usage(resp.get("usageMetadata") or {}, self.day.isoformat(), f"{int(time.time())}-{self._calls}",
                        model=model, origin="something-new")
        return rl.response_text(resp)

    def write(self, past, any_day):
        when = ("O texto pode ser ouvido em qualquer dia e a qualquer hora: ele não fala de data, de dia da semana, de "
                "época do ano nem de \"hoje\", e não diz \"bom dia\"." if any_day
                else f"Dia em que a pessoa vai ouvir: {day_in_words(self.day)}.")
        themes = "; ".join(p.get("theme", "") for p in past[-THEMES_SHOWN:]) or "nenhum"
        texts = "\n".join(f"- {p.get('text', '')}" for p in past[-TEXTS_SHOWN:]) or "- nenhum"
        content = f"{when}\n\nTemas já contados: {themes}.\n\nOs últimos textos, do mais antigo ao mais novo:\n{texts}"
        system = (HERE / "something_new_prompt.md").read_text(encoding="utf-8")
        try:
            return parse_draft(self.ask(self.writer, system, content))
        except (rl.LucidCallError, ValueError, KeyError, IndexError, TypeError) as e:  # no answer, or one with no text
            if self.writer == WRITER_FALLBACK:
                raise
            print(f"{self.writer} did not answer, using {WRITER_FALLBACK}: {str(e)[:120]}", file=sys.stderr)
            self.writer = WRITER_FALLBACK
            return parse_draft(self.ask(self.writer, system, content))

    def check_facts(self, draft, past):
        """Returns the titles of the articles that were read. Raises Refused."""
        claims = " ".join(f["claim"] for f in draft["facts"]) + " " + draft["text"]
        used = {norm(a) for old in past for a in old.get("articles", [])}
        excerpts, shown, read = [], [], []
        for title in dict.fromkeys(f["article"] for f in draft["facts"] if f["article"]):
            for lang, name, text in self.wiki.article(title):
                if norm(name) in used:  # another title can lead to the same article
                    raise Refused(f"article already used: {name}")
                read.append(name)
                excerpts.append(relevant(text, claims))
                shown.append(f"## {name} ({lang})\n{excerpts[-1]}")
        content = (f"# Texto\n{draft['text']}\n\n# Fatos que quem escreveu declarou\n"
                   + ("\n".join(f"{n}. {f['claim']}" for n, f in enumerate(draft["facts"], 1)) or "nenhum")
                   + "\n\n# Trechos da Wikipédia\n" + ("\n\n".join(shown) or "nenhum artigo encontrado"))
        system = (HERE / "something_new_check_prompt.md").read_text(encoding="utf-8")
        check_verdict(json.loads(self.ask(CHECKER, system, content)), excerpts, draft)
        return read

    def make(self, past, any_day):
        """One item that passed every check. Raises Refused, or the error of the call."""
        draft = self.write(past, any_day)
        check_form(draft, past, any_day)
        read = self.check_facts(draft, past)
        dated = not any_day and (draft["dated"] or is_dated(draft["text"]))
        return {"id": f"{self.day:%Y%m%d}-{int(time.time() * 1000) % 10**8:08d}", "day": self.day.isoformat() if dated else None,
                "theme": draft["theme"], "text": draft["text"], "model": self.writer,
                "articles": list(dict.fromkeys([f["article"] for f in draft["facts"] if f["article"]] + read))}

    def run(self):
        """Fills the stock. Returns (items usable today, texts written, reasons of the refusals)."""
        events = read_events(self.state)
        stock = usable(read_stock(self.state), events, self.day)
        tries, refused = 0, []
        while tries < MAX_TRIES and not self.late():
            undated = [i for i in stock if i["day"] is None]
            for_today = len(undated) >= MAX_UNDATED or any(i.get("made_for") == self.day.isoformat() for i in stock)
            if for_today and len(stock) > SPARES:
                break
            past = history(stock, events)
            tries += 1
            try:
                item = self.make(past, any_day=for_today)
            except (rl.LucidCallError, WikipediaDown) as e:
                refused.append(f"no answer: {type(e).__name__}: {str(e)[:120]}")
                break
            except (Refused, ValueError, KeyError, IndexError, TypeError, AttributeError, OSError) as e:
                refused.append(f"{type(e).__name__}: {str(e)[:160]}")
                continue
            if not for_today:
                item["made_for"] = self.day.isoformat()
            stock.append(item)
            made = {"event": "made", "ts": datetime.now(rl.TZ).isoformat(timespec="seconds"), **item}
            append_event(made, self.state)
            events.append(made)
            _write_json(self.state / "stock.json", {"items": stock})
        _write_json(self.state / "stock.json", {"items": stock})
        return len(stock), tries, refused


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    day = date.fromisoformat(argv[0]) if argv else datetime.now(rl.TZ).date()
    try:
        key = Path(rl.cfg("GEMINI_KEY_FILE")).read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    if not key:
        print("Gemini key missing", file=sys.stderr)
        return 1
    ready, tries, refused = Night(key, day).run()
    for reason in refused:
        print(f"refused: {reason}")
    print(f"{day} ready={ready} written={tries} refused={len(refused)}")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
