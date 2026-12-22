"""Reminders by voice: a spoken time becomes a job of the OpenClaw scheduler, and a job becomes words. No network."""
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from satelite_modo import _MONTHS, _WEEKDAYS

WEBHOOK_URL = "http://127.0.0.1:7860/reminder"
TIMEZONE = "America/Sao_Paulo"

_LOCAL = ZoneInfo(TIMEZONE)
_DAY_KEYS = ("in_minutes", "date", "weekdays", "month_day")
_MAX_MINUTES = 527040
_MAX_TEXT = 300
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
# the opening of PREAMBLE in the brain skill criar-lembrete
_PREAMBLE_OPENING = "This is a scheduled reminder for "
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_INVALID = "data ou hora inválida"


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _day_aliases() -> dict:
    """Spoken day -> cron day (domingo = 0)."""
    aliases = {}
    for index, name in enumerate(_WEEKDAYS):
        full = _fold(name)
        base = full.removesuffix("-feira")
        forms = [base, base + "s", base[:3]]
        if base != full:
            forms += [full, base + "-feiras", base + "s-feiras"]
        aliases.update(dict.fromkeys(forms, (index + 1) % 7))
    return aliases


_DAYS = _day_aliases()


def _given(args: dict, key: str) -> bool:
    return args.get(key) not in (None, "", [])


def has_time(args: dict) -> bool:
    return any(_given(args, key) for key in (*_DAY_KEYS, "time"))


def _number(value, top: int) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        value = int(value)
    elif isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is not int or not 1 <= value <= top:
        raise ValueError(_INVALID)
    return value


def _clock(value) -> time:
    found = re.fullmatch(r"([0-9]{1,2}):([0-9]{2})", value.strip()) if isinstance(value, str) else None
    if not found or int(found[1]) > 23 or int(found[2]) > 59:
        raise ValueError(_INVALID)
    return time(int(found[1]), int(found[2]))


def _date(value) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value.strip()):
        raise ValueError(_INVALID)
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(_INVALID) from None


def _weekdays(value) -> list[int]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)) or not all(isinstance(item, str) for item in items):
        raise ValueError(_INVALID)
    said = [word.strip() for item in items for word in re.split(r",|\be\b", _fold(item)) if word.strip()]
    if not said or any(word not in _DAYS for word in said):
        raise ValueError(_INVALID)
    return sorted({_DAYS[word] for word in said})


def _at(moment: datetime) -> dict:
    try:
        utc = moment.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError(_INVALID) from None
    return {"kind": "at", "at": utc.strftime("%Y-%m-%dT%H:%M:%SZ")}


def _cron(clock: time, day: str = "*", weekday: str = "*") -> dict:
    return {"kind": "cron", "expr": f"{clock.minute} {clock.hour} {day} * {weekday}", "tz": TIMEZONE}


def schedule_from(args: dict, now: datetime) -> dict:
    """The schedule of what was said; `now` is aware. ValueError carries the reason."""
    ways = [key for key in _DAY_KEYS if _given(args, key)]
    if len(ways) > 1 or (ways == ["in_minutes"] and _given(args, "time")):
        raise ValueError("mais de um jeito de dizer o dia")
    if ways == ["in_minutes"]:
        minutes = _number(args["in_minutes"], _MAX_MINUTES)
        return _at(now.astimezone(timezone.utc) + timedelta(minutes=minutes))
    if not _given(args, "time"):
        raise ValueError("falta a hora")
    clock = _clock(args["time"])
    if ways == ["weekdays"]:
        days = _weekdays(args["weekdays"])
        return _cron(clock, weekday="*" if len(days) == 7 else ",".join(map(str, days)))
    if ways == ["month_day"]:
        return _cron(clock, day=str(_number(args["month_day"], 31)))
    local = now.astimezone(_LOCAL)
    day = _date(args["date"]) if ways else local.date()
    moment = datetime.combine(day, clock, _LOCAL)
    if moment <= local:
        if ways:
            raise ValueError("esse horário já passou")
        moment += timedelta(days=1)
    return _at(moment)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value) -> str:
    return value if isinstance(value, str) else ""


def _one_line(text: str) -> str:
    line = _CONTROLS.sub(" ", _str(text)).strip()
    if not 1 <= len(line) <= _MAX_TEXT:
        raise ValueError("o texto do lembrete está vazio ou passa de 300 caracteres")
    return line


def _argv(text: str) -> list[str]:
    return ["printf", "%s", _one_line(text)]


def webhook(sid: str | None) -> str:
    return f"{WEBHOOK_URL}?satellite={sid}" if sid else WEBHOOK_URL


def build_job(text: str, schedule: dict, chat: str, sid: str | None) -> dict:
    argv = _argv(text)
    job = {"name": argv[-1][:60], "enabled": True, "agentId": "friday", "sessionTarget": "isolated",
           "wakeMode": "now", "schedule": schedule, "payload": {"kind": "command", "argv": argv},
           "delivery": {"mode": "announce", "channel": "telegram", "to": chat,
                        "completionDestination": {"mode": "webhook", "to": webhook(sid)}}}
    if schedule["kind"] == "at":
        job["deleteAfterRun"] = True
    return job


def _destination(job: dict) -> str:
    return _str(_dict(_dict(_dict(job).get("delivery")).get("completionDestination")).get("to"))


def is_reminder(job: dict) -> bool:
    return bool(_dict(job).get("enabled")) and _destination(job).partition("?")[0].endswith("/reminder")


def _split_message(message: str) -> tuple[str, str]:
    """(preamble with its blank line, text of the person); no preamble gives ("", message)."""
    if message.startswith(_PREAMBLE_OPENING):
        blank = _BLANK_LINE.search(message)
        if blank:
            return message[:blank.end()], message[blank.end():]
    return "", message


def text_of(job: dict) -> str:
    job = _dict(job)
    payload = _dict(job.get("payload"))
    text = ""
    if payload.get("kind") == "command":
        argv = payload.get("argv")
        text = _str(argv[-1]) if isinstance(argv, list) and argv else ""
    elif payload.get("kind") == "agentTurn":
        text = _split_message(_str(payload.get("message")))[1]
    return text or _str(job.get("name"))


def with_text(job: dict, text: str) -> dict:
    payload = job.get("payload") or {}
    if payload.get("kind") == "command":
        # never edit another argv in place: its last item may be read by a shell
        return {**payload, "argv": _argv(text)}
    if payload.get("kind") == "agentTurn":
        preamble = _split_message(payload.get("message") or "")[0]
        return {**payload, "message": preamble + _one_line(text)}
    raise ValueError("o texto deste lembrete não pode ser trocado")


def when_text(next_ms: int) -> str:
    local = datetime.fromtimestamp(next_ms / 1000, _LOCAL)
    return f"{_WEEKDAYS[local.weekday()]}, {local.day} de {_MONTHS[local.month - 1]}, às {local:%H:%M}"


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " e " + names[-1]


def repeats_text(schedule: dict) -> str | None:
    """How a job repeats; None for one-time."""
    if schedule.get("kind") == "at":
        return None
    own = "num padrão próprio"
    fields = str(schedule.get("expr") or "").split()
    if len(fields) != 5 or not (fields[0].isdigit() and fields[1].isdigit()) or fields[3] != "*":
        return own
    day, weekday = fields[2], fields[4]
    if day != "*":
        return f"todo dia {day} do mês" if day.isdigit() and weekday == "*" else own
    if weekday == "*":
        return "todo dia"
    if weekday == "1-5":
        return "de segunda-feira a sexta-feira"
    if not re.fullmatch(r"[0-7](,[0-7])*", weekday):
        return own
    days = sorted({int(item) % 7 for item in weekday.split(",")})
    if len(days) == 7:
        return "todo dia"
    if days == [1, 2, 3, 4, 5]:
        return "de segunda-feira a sexta-feira"
    every = "todo" if days[0] in (0, 6) else "toda"
    return f"{every} {_listed([_WEEKDAYS[(item - 1) % 7] for item in days])}"
