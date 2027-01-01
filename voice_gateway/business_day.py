#!/usr/bin/env python3
"""A monthly reminder that moves when its day is not a business day.

  python3 business_day.py DAY (previous|next) (MONTHS|*) TAG TEXT

The scheduler runs this on each day of a window around DAY. It prints TEXT on the right day, and NO_REPLY (nothing is
sent) on the others. It keeps the date of its last run: if the server was off on the right day, the next run rings.
TAG is the day when the reminder was made and a random part: the name of its state.
`agents/server/friday_server_agent/` and `voice_gateway/` have an equal copy (a test compares them): change the three.
"""
import calendar
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

STATE = os.environ.get("FRIDAY_BUSINESS_DAY_STATE", "/srv/friday/state/business-day")
TIMEZONE = "America/Sao_Paulo"
WINDOW = 6  # days: more than the longest run of days off (weekend + carnival, or Easter + 21/04)
_FIXED = {(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)}


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    return date(year, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)


def is_business_day(day: date) -> bool:
    """Brazilian national holidays, with carnival and Corpus Christi (the banks are closed)."""
    moving = {_easter(day.year) + timedelta(days=n) for n in (-48, -47, -2, 60)}
    return day.weekday() < 5 and (day.month, day.day) not in _FIXED and day not in moving


def target(year: int, month: int, day: int, move: str) -> date:
    found = date(year, month, min(day, calendar.monthrange(year, month)[1]))
    while not is_business_day(found):
        found += timedelta(days=1 if move == "next" else -1)
    return found


def targets(around: date, day: int, move: str, months: str) -> list[date]:
    """The right days from the month before `around` to 13 months after it."""
    wanted = set(range(1, 13)) if months == "*" else {int(m) for m in months.split(",")}
    first = around.year * 12 + around.month - 2
    return [target(n // 12, n % 12 + 1, day, move) for n in range(first, first + 15) if n % 12 + 1 in wanted]


def next_target(today: date, day: int, move: str, months: str) -> date:
    return min(t for t in targets(today, day, move, months) if t >= today)


def cron_days(day: int, move: str, months: str) -> tuple[str, str]:
    """(days, months) of the cron expression. A window that goes into another month runs every day, in silence."""
    first, last = (day, day + WINDOW) if move == "next" else (min(day, 28) - WINDOW, day)
    return (f"{first}-{last}", months) if first >= 1 and last <= (28 if move == "next" else 31) else ("*", "*")


def arguments(program: str, day: int, move: str, months: str, text: str) -> list[str]:
    tag = f"{datetime.now(ZoneInfo(TIMEZONE)).date()}-{secrets.token_hex(3)}"
    return ["python3", program, str(day), move, months, tag, text]


def rule(payload) -> tuple[int, str, str] | None:
    """(day, move, months) of a job that runs this program."""
    argv = payload.get("argv") if isinstance(payload, dict) and payload.get("kind") == "command" else None
    if not isinstance(argv, list) or len(argv) != 7 or not str(argv[1]).endswith("/business_day.py"):
        return None
    if not re.fullmatch(r"[0-9]{1,2}", str(argv[2])) or not re.fullmatch(r"\*|[0-9]{1,2}(,[0-9]{1,2})*", str(argv[4])):
        return None
    return int(argv[2]), argv[3], argv[4]


def right_ms(payload, next_ms):
    """The next run of such a job is only a check of the day: this is the time when it rings."""
    found = rule(payload)
    if not found:
        return next_ms
    run = datetime.fromtimestamp(next_ms / 1000, ZoneInfo(TIMEZONE))
    day = next_target(run.date(), *found)
    return int(run.replace(year=day.year, month=day.month, day=day.day).timestamp() * 1000)


def rings(today: date, last_run: date | None, made: date, day: int, move: str, months: str) -> bool:
    if last_run == today:
        return False
    return any(t == today or (last_run or made) < t < today for t in targets(today, day, move, months))


def main(argv: list[str], today: date | None = None) -> int:
    day, move, months, tag, text = argv
    today = today or datetime.now(ZoneInfo(TIMEZONE)).date()
    path = os.path.join(STATE, os.path.basename(tag))
    try:
        with open(path, encoding="utf-8") as fh:
            last_run = date.fromisoformat(fh.read().strip())
    except (OSError, ValueError):
        last_run = None
    ring = rings(today, last_run, date.fromisoformat(tag[:10]), int(day), move, months)
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(today.isoformat())
    except OSError:
        pass  # it still rings on the right day
    sys.stdout.write(text if ring else "NO_REPLY")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
