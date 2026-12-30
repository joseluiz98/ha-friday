"""Reminders by voice: a spoken time becomes a job of the OpenClaw scheduler, and a job becomes words. No network:
the scheduler is given to `Reminders`."""
import asyncio
import logging
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import rooms
from satelite_modo import _MONTHS, _WEEKDAYS

TOOLS = ("create_reminder", "list_reminders", "change_reminder", "cancel_reminder")

WEBHOOK_URL = "http://127.0.0.1:7860/reminder"
TIMEZONE = "America/Sao_Paulo"

_LOCAL = ZoneInfo(TIMEZONE)
_DAY_KEYS = ("in_minutes", "date", "weekdays", "month_day")
_MAX_MINUTES = 527040
_MAX_TEXT = 300
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
# the opening of PREAMBLE in the brain skill criar-lembrete
_PREAMBLE_OPENING = "This is a scheduled reminder for "
_WORK = "\n\nBefore the reply, do this: "  # WORK_OPENING there: what the brain does at that time, not a text to say
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_INVALID = "data ou hora inválida"
_PART = 5
_NO_MATCH = "nenhum lembrete combina"
_REFUSED = "o agendamento foi recusado: nada mudou"
_NO_ANSWER = "sem resposta: não se sabe se mudou"
_UNREADABLE = "não foi possível ler os lembretes agora"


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


def _local_moment(value) -> datetime | None:
    """The `at` of a stored schedule, in local time; None when it cannot be read."""
    try:
        moment = datetime.fromisoformat(value)
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(_LOCAL)
    except (TypeError, ValueError, OverflowError):
        return None


def schedule_for_change(args: dict, schedule: dict, now: datetime) -> dict:
    """The new schedule of a reminder: what was not said stays as in `schedule`."""
    ways = [key for key in _DAY_KEYS if _given(args, key)]
    if ways == ["in_minutes"] or len(ways) > 1 or (ways and _given(args, "time")):
        return schedule_from(args, now)
    moment = _local_moment(schedule.get("at")) if schedule.get("kind") == "at" else None
    fields = str(schedule.get("expr") or "").split()
    # the fields of another zone (or of none: the scheduler's own) are not the hour said here
    plain = (schedule.get("kind") == "cron" and schedule.get("tz") == TIMEZONE and len(fields) == 5
             and all(re.fullmatch(r"[0-9]{1,2}", item) for item in fields[:2]))
    if ways:
        if moment:
            said = f"{moment:%H:%M}"
        elif plain:
            said = f"{int(fields[1])}:{int(fields[0]):02d}"
        else:
            raise ValueError("falta a hora")
        return schedule_from({**args, "time": said}, now)
    clock = _clock(args.get("time"))
    if schedule.get("kind") == "at":
        if not moment:
            raise ValueError(_INVALID)
        new = datetime.combine(moment.date(), clock, _LOCAL)
        if new <= now:
            raise ValueError("esse horário já passou")
        return _at(new)
    if not plain:
        raise ValueError("esse lembrete tem um padrão próprio: a hora nova precisa dos dias")
    return {**schedule, "expr": " ".join([str(clock.minute), str(clock.hour), *fields[2:]])}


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
           "failureAlert": False,  # the route /reminder tells about a failure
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


def business_day(job: dict) -> list[str] | None:
    """[day, previous | next, months] of a monthly reminder that moves when its day is not a business day
    (`business_day.py` of the brain skill)."""
    payload = _dict(_dict(job).get("payload"))
    argv = payload.get("argv")
    if payload.get("kind") != "command" or not isinstance(argv, list) or len(argv) != 6:
        return None
    return [str(item) for item in argv[2:5]] if str(argv[1]).endswith("/criar-lembrete/business_day.py") else None


def has_work(job: dict) -> bool:
    return _WORK in _str(_dict(_dict(job).get("payload")).get("message"))


def text_of(job: dict) -> str:
    job = _dict(job)
    payload = _dict(job.get("payload"))
    text = ""
    if payload.get("kind") == "command":
        argv = payload.get("argv")
        text = _str(argv[-1]) if isinstance(argv, list) and argv else ""
    elif payload.get("kind") == "agentTurn":
        text = _split_message(_str(payload.get("message")))[1].partition(_WORK)[0]
    return text or _str(job.get("name"))


def with_text(job: dict, text: str) -> dict:
    payload = job.get("payload") or {}
    if business_day(job):
        return {**payload, "argv": [*payload["argv"][:-1], _one_line(text)]}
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


def _property(kind: str, description: str, **more) -> dict:
    return {"type": kind, "description": description, **more}


def tool_specs() -> list[dict]:
    """The four tools as the voice declares them. `name="..."` is what scripts/public_surface.py reads."""
    text = _property("string", P_TEXT)
    which = _property("string", P_WHICH)
    times = {"in_minutes": _property("integer", P_IN_MINUTES),
             "date": _property("string", P_DATE),
             "time": _property("string", P_TIME),
             "weekdays": _property("array", P_WEEKDAYS, items={"type": "string"}),
             "month_day": _property("integer", P_MONTH_DAY)}
    room = _property("string", P_REMINDER_ROOM)
    return [
        dict(name="create_reminder", description=D_CREATE,
             properties={"text": text, **times, "room": room}, required=["text"]),
        dict(name="list_reminders", description=D_LIST,
             properties={"about": _property("string", P_ABOUT), "more": _property("boolean", P_MORE)}, required=[]),
        dict(name="change_reminder", description=D_CHANGE,
             properties={"which": which, "text": text, **times, "room": room}, required=["which"]),
        dict(name="cancel_reminder", description=D_CANCEL, properties={"which": which}, required=["which"]),
    ]


def _business_day_text(rule: list[str], schedule: dict) -> str:
    day, move, months = rule
    fields = str(schedule.get("expr") or "").split()
    at = f", às {int(fields[1]):02d}:{int(fields[0]):02d}" if len(fields) == 5 and fields[0].isdigit() and fields[1].isdigit() else ""
    when = "do mês" if months == "*" else "de " + _listed([_MONTHS[int(m) - 1] for m in months.split(",")])
    return f"todo dia {day} {when}, ou no dia útil {'seguinte' if move == 'next' else 'anterior'}{at}"


class _Problem(Exception):
    def __init__(self, reason: str, **extra):
        super().__init__(reason)
        self.result = {"ok": False, "reason": reason, **extra}


def _checked(make, *args):
    """For the functions above, whose ValueError carries the reason."""
    try:
        return make(*args)
    except ValueError as error:
        raise _Problem(str(error)) from None


def _answered(answer: dict) -> dict:
    """The job of an answer of the scheduler: at the top or under "job"."""
    return answer["job"] if isinstance(answer.get("job"), dict) else answer


def _next_ms(job: dict):
    for value in (_dict(job.get("state")).get("nextRunAtMs"), job.get("nextRunAtMs")):
        if type(value) in (int, float):
            return value
    return None


def _nearest_first(job: dict):
    next_ms = _next_ms(job)
    return next_ms is None, next_ms or 0


class Reminders:
    """The four operations of one conversation."""

    def __init__(self, scheduler, chat: str, satellites, own: str | None,
                 now=lambda: datetime.now(timezone.utc)):
        self._scheduler, self._chat, self._satellites, self._own, self._now = scheduler, chat, satellites, own, now
        self._read_ids: set = set()
        self._lock = asyncio.Lock()

    async def run(self, tool: str, args: dict) -> dict:
        if tool not in TOOLS:
            return {"ok": False, "reason": _REFUSED}
        try:
            async with self._lock:
                return await getattr(self, "_" + tool)(_dict(args))
        except _Problem as problem:
            return problem.result
        except rooms.RoomError as error:
            reason = "mais de um cômodo combina" if error.many else "nenhum cômodo com esse nome"
            return {"ok": False, "reason": reason, "rooms": error.rooms}
        except Exception as error:
            # by `kind`, not by class: this module does not import the client
            kind = getattr(error, "kind", None)
            if kind not in ("refused", "unknown"):
                logging.warning("reminders: %s failed (%s)", tool, type(error).__name__)
            if tool == "list_reminders":
                return {"ok": False, "reason": _UNREADABLE}
            return {"ok": False, "reason": _REFUSED if kind == "refused" else _NO_ANSWER}

    async def _create_reminder(self, args: dict) -> dict:
        schedule = _checked(schedule_from, args, self._now())
        text = _checked(_one_line, args.get("text"))
        sid = self._room_of(args)
        job = build_job(text, schedule, self._chat, self._own if sid is None else sid)
        return {"ok": True, "reminder": self._form(_answered(await self._scheduler.add(job)))}

    async def _list_reminders(self, args: dict) -> dict:
        jobs = await self._jobs()
        wanted = set(rooms.words(str(args.get("about") or "")))
        jobs = [job for job in jobs if wanted <= set(rooms.words(text_of(job)))]
        if args.get("more") not in (True, "true"):
            self._read_ids.clear()
        unread = [job for job in jobs if job["id"] not in self._read_ids]
        part = unread[:_PART]
        self._read_ids.update(job["id"] for job in part)
        return {"ok": True, "total": len(jobs), "reminders": [self._form(job) for job in part],
                "remaining": len(unread) - len(part)}

    async def _change_reminder(self, args: dict) -> dict:
        new_text = args.get("text") not in (None, "")
        new_time = has_time(args)
        new_room = bool(rooms.words(str(args.get("room") or "")))
        if not (new_text or new_time or new_room):
            raise _Problem("nada para mudar foi informado")
        text = _checked(_one_line, args.get("text")) if new_text else None
        sid = self._room_of(args)
        job = await self._find(args.get("which"))
        patch = {}
        if new_text:
            patch["payload"] = _checked(with_text, job, text)
            patch["name"] = text[:60]
        if new_time:
            schedule = _checked(schedule_for_change, args, _dict(job.get("schedule")), self._now())
            patch["schedule"] = schedule
            patch["deleteAfterRun"] = schedule["kind"] == "at"
            if business_day(job) and any(_given(args, key) for key in _DAY_KEYS):
                # the day that was said replaces the rule: the program would be silent on it
                patch["payload"] = {"kind": "command", "argv": _checked(_argv, text or text_of(job))}
        if new_room:
            patch["delivery"] = {"completionDestination": {"mode": "webhook", "to": webhook(sid)}}
        answer = await self._scheduler.update(job["id"], patch)
        return {"ok": True, "reminder": self._form(_answered(answer))}

    async def _cancel_reminder(self, args: dict) -> dict:
        job = await self._find(args.get("which"))
        before = self._form(job)
        await self._scheduler.remove(job["id"])
        return {"ok": True, "cancelled": before}

    async def _jobs(self) -> list[dict]:
        """The reminders, nearest first. A read that fails changed nothing, whatever the call was."""
        try:
            jobs = await self._scheduler.list()
        except Exception as error:
            if getattr(error, "kind", None) not in ("refused", "unknown"):
                logging.warning("reminders: list failed (%s)", type(error).__name__)
            raise _Problem(_UNREADABLE) from None
        return sorted((job for job in jobs if is_reminder(job) and isinstance(job.get("id"), str)),
                      key=_nearest_first)

    async def _find(self, which) -> dict:
        said = str(which or "").strip()
        wanted = rooms.words(said)
        if not wanted:
            raise _Problem(_NO_MATCH)
        jobs = await self._jobs()
        found = [job for job in jobs if len(said) >= 8 and job["id"].lower().startswith(said.lower())]
        if not found:
            found = [job for job in jobs if rooms.words(text_of(job)) == wanted] or [
                job for job in jobs if set(wanted) <= set(rooms.words(text_of(job)))]
        if not found:
            raise _Problem(_NO_MATCH)
        if len(found) > 1:
            raise _Problem("mais de um lembrete combina",
                           candidates=[self._form(job) for job in found[:_PART]], total=len(found))
        return found[0]

    def _room_of(self, args: dict) -> str | None:
        """The satellite of the room that was said; None when no room was said."""
        name = str(args.get("room") or "")
        return rooms.find_room(name, self._satellites(), self._own) if rooms.words(name) else None

    def _room_name(self, job: dict) -> str | None:
        """Never raises: it also runs after a write was accepted."""
        try:
            sid = parse_qs(urlsplit(_destination(job)).query).get("satellite", [None])[0]
            return _str(_dict(_dict(self._satellites()).get(sid)).get("comodo")) or None
        except Exception:
            return None

    def _form(self, job: dict) -> dict:
        form = {"id": _str(job.get("id"))[:8], "text": text_of(job)}
        next_ms = _next_ms(job)
        rule = business_day(job)
        if next_ms is not None and not rule:  # the next run of such a job is only a check of the day
            try:
                form["when"] = when_text(next_ms)
            except (ValueError, OverflowError, OSError):
                pass
        schedule = _dict(job.get("schedule"))
        repeats = _business_day_text(rule, schedule) if rule else repeats_text(schedule) if schedule else None
        if repeats:
            form["repeats"] = repeats
        room = self._room_name(job)
        if room:
            form["room"] = room
        return form
