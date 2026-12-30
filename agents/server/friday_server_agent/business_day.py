#!/usr/bin/env python3
"""A monthly reminder that moves when its day is not a business day.

  python3 business_day.py DAY (previous|next) (MONTHS|*) TEXT

The scheduler runs this on each day of a window around DAY. It prints TEXT on the right day, and NO_REPLY (nothing is
sent) on the others. It keeps the date of its last run: if the server was off on the right day, the next run rings.
`agents/server/friday_server_agent/business_day.py` is an equal copy (a test compares them): change the two.
"""
import calendar
import hashlib
import os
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


def rings(today: date, last_run: date | None, day: int, move: str, months: str) -> bool:
    return any(t == today or (last_run is not None and last_run < t < today) for t in targets(today, day, move, months)
               if last_run != today)


def main(argv: list[str], today: date | None = None) -> int:
    day, move, months, text = argv
    today = today or datetime.now(ZoneInfo(TIMEZONE)).date()
    path = os.path.join(STATE, hashlib.sha256("\0".join(argv).encode()).hexdigest()[:16])
    try:
        with open(path, encoding="utf-8") as fh:
            last_run = date.fromisoformat(fh.read().strip())
    except (OSError, ValueError):
        last_run = None
    ring = rings(today, last_run, int(day), move, months)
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
