"""Brain reminders that ring at home: OpenClaw cron jobs whose completion goes to the house channel (/reminder).

Read-only (sqlite `mode=ro`). Published as the hidden `reminders` state; the integration shows the next one on
each satellite. A reminder is never edited from here.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import business_day

LOG = logging.getLogger("friday_server_agent")
DB = os.environ.get("FRIDAY_OPENCLAW_DB", "/srv/friday/home/.openclaw/state/openclaw.sqlite")
MAX_ITEMS = 10
DESCRIPTOR = {"key": "reminders", "platform": "sensor", "name": "Reminders", "hidden": True, "available": True}
LOST_WINDOW_MS = 24 * 3600 * 1000
ARCHIVE_MS = 30 * 86400 * 1000  # OpenClaw archives a conversation after 30 days with no use
REPAIR_MS = 26 * 3600 * 1000  # friday-reminder-links.timer had one night to remove the link
RETRY_MS = 3600 * 1000  # a failed job that runs again so soon is a retry
CACHE_PATH = os.environ.get("FRIDAY_REMINDER_CACHE", "/srv/friday/state/reminder-jobs.json")
CACHE_TTL_S = 30 * 86400
KEYS = ["reminders", "reminder_delivery_problem", "reminder_delivery_problem_attributes"]
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
WORK = "\n\nBefore the reply, do this: "  # WORK_OPENING of the brain skill criar-lembrete
PREAMBLE_OPENING = "This is a scheduled reminder for "


def _rings_at_home(dest: str) -> bool:
    """The webhook of a reminder may name the satellite to ring: `/reminder?satellite=<id>`."""
    return dest.partition("?")[0].endswith("/reminder")


def pending(rows, now_ms: int) -> list[dict]:
    """rows = (job_json, state_json); upcoming home reminders sorted by time."""
    out = []
    for job_json, state_json in rows:
        try:
            job, st = json.loads(job_json), json.loads(state_json or "{}")
        except (TypeError, ValueError):
            continue
        dest = ((job.get("delivery") or {}).get("completionDestination") or {}).get("to") or ""
        nxt = st.get("nextRunAtMs")
        if not job.get("enabled") or not _rings_at_home(dest) or not isinstance(nxt, (int, float)) or nxt < now_ms:
            continue
        out.append({"at": _iso(_right_day(job.get("payload") or {}, nxt)),
                    "name": job.get("name") or job.get("displayName")})
    return sorted(out, key=lambda r: r["at"])[:MAX_ITEMS]


def _right_day(payload: dict, next_ms: int) -> int:
    """A job of business_day.py runs on each day of a window and is silent on the wrong ones: the time of the right one."""
    argv = payload.get("argv")
    if payload.get("kind") != "command" or not isinstance(argv, list) or len(argv) != 6 or not str(argv[1]).endswith("/business_day.py"):
        return next_ms
    try:
        run = datetime.fromtimestamp(next_ms / 1000, ZoneInfo(business_day.TIMEZONE))
        day = business_day.next_target(run.date(), int(argv[2]), argv[3], argv[4])
        return int(run.replace(year=day.year, month=day.month, day=day.day).timestamp() * 1000)
    except (ValueError, TypeError):
        return next_ms


def next_at(db: str = DB) -> float | None:
    """Time of the next reminder of the house, or None: there is none, or the database cannot be read."""
    now_ms = int(time.time() * 1000)
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            rows = con.execute("select job_json, state_json from cron_jobs").fetchall()
        finally:
            con.close()
    except sqlite3.Error as err:
        LOG.warning("next reminder unknown: %s", type(err).__name__)
        return None
    items = pending(rows, now_ms)
    return datetime.fromisoformat(items[0]["at"]).timestamp() if items else None


def _message_text(message: str) -> str:
    """Skill jobs store PREAMBLE + blank line + user text: keep the text after the first blank line.
    Legacy jobs (no preamble) keep the whole message."""
    if not message.startswith(PREAMBLE_OPENING):
        return message
    parts = _BLANK_LINE.split(message, maxsplit=1)
    return parts[1].partition(WORK)[0] if len(parts) == 2 else message


def _job_text(payload: dict) -> str:
    """A `command` job (made by the voice) prints its last argument; the others carry a message."""
    if payload.get("kind") == "command":
        argv = payload.get("argv")
        return str(argv[-1]) if isinstance(argv, list) and argv else ""
    return _message_text(payload.get("message") or "")


def _fresh(entry) -> bool:
    """A cache entry counts only if it is a dict with a numeric (not bool) `seen` inside the TTL."""
    if not isinstance(entry, dict):
        return False
    seen = entry.get("seen")
    if isinstance(seen, bool) or not isinstance(seen, (int, float)):
        return False
    return time.time() - seen <= CACHE_TTL_S


def remember(job_rows, cache: dict) -> dict:
    """job_rows = (job_id, job_json) for every job; caches the name and text of the reminder jobs.

    One-shot jobs are deleted after they run, so their name and text are only known while they still exist.
    """
    now = time.time()
    for job_id, job_json in job_rows:
        try:
            job = json.loads(job_json)
        except (TypeError, ValueError):
            continue
        dest = ((job.get("delivery") or {}).get("completionDestination") or {}).get("to") or ""
        if not _rings_at_home(dest):
            continue
        before = cache.get(job_id)
        cache[job_id] = {"name": job.get("name") or job.get("displayName"),
                         "message": _job_text(job.get("payload") or {}), "seen": now}
        if job.get("sourceConversation"):
            cache[job_id]["linked"] = (before.get("linked") if isinstance(before, dict) else None) or now
    for job_id in [k for k, v in cache.items() if not _fresh(v)]:
        del cache[job_id]
    return cache


def load_cache(path) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(path, cache: dict) -> None:
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def _announced(detail: dict) -> bool:
    delivery = detail.get("delivery")
    return isinstance(delivery, dict) and delivery.get("intended") is not None


def _has_summary(detail: dict) -> bool:
    return bool(str(detail.get("summary") or "").strip())


def _silent(detail: dict) -> bool:
    return detail.get("deliverySuppressionReason") == "silent"


def lost(run_rows, cache: dict, now_ms: int, skip=frozenset()) -> list[dict]:
    """run_rows = (source_id, ended_at_ms, detail_json) from task_runs; newest lost reminders first.
    skip = ids of existing jobs that are not reminders (e.g. delivery mode none): their runs are ignored."""
    by_job: dict[str, list[tuple[int, dict]]] = {}
    for source_id, ended_at, detail_json in run_rows:
        if not isinstance(ended_at, (int, float)):
            continue
        try:
            detail = json.loads(detail_json or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(detail, dict):
            by_job.setdefault(source_id, []).append((int(ended_at), detail))

    found = []
    for job_id, runs in by_job.items():
        if job_id in skip:
            continue
        for ended, detail in runs:
            if not _announced(detail) or ended < now_ms - LOST_WINDOW_MS:
                continue
            if _has_summary(detail) or _silent(detail):
                continue
            if any(e > ended and (_has_summary(d) or _silent(d)) for e, d in runs):
                continue
            entry = cache.get(job_id) if isinstance(cache.get(job_id), dict) else {}
            found.append((ended, {"job_id": job_id, "name": entry.get("name"), "at": _iso(ended),
                                  "message": entry.get("message"), "delivered": bool(detail.get("delivered")),
                                  "reason": "no_text"}))
    found.sort(key=lambda item: item[0], reverse=True)
    return [item for _, item in found][:MAX_ITEMS]


def at_risk(job_rows, now_ms: int, cache: dict) -> list[dict]:
    """job_rows = (job_id, job_json, state_json). Two problems that no run shows (30/12):
    `failed`: in the last 24 h the scheduler paused the reminder, or its run failed, and no retry comes soon;
    `will_stop`: the job has a link to the conversation where it was asked. OpenClaw pauses it when that conversation is
    archived, so it is known days or months before. A nightly timer corrects it (`server/reminders/detach_reminders.py`):
    this tells only when a night passed and the link is still there."""
    out = []
    for job_id, job_json, state_json in job_rows:
        try:
            job, st = json.loads(job_json), json.loads(state_json or "{}")
        except (TypeError, ValueError):
            continue
        delivery, payload, schedule = (job.get(k) or {} for k in ("delivery", "payload", "schedule"))
        if not _rings_at_home((delivery.get("completionDestination") or {}).get("to") or ""):
            continue
        ran, nxt = (v if isinstance(v, (int, float)) else 0 for v in (st.get("lastRunAtMs"), st.get("nextRunAtMs")))
        on = bool(job.get("enabled"))
        if (st.get("lastStatus") in ("error", "skipped") and ran >= now_ms - LOST_WINDOW_MS
                and not (on and now_ms - RETRY_MS < nxt < now_ms + RETRY_MS)):
            reason, at = "failed", ran
        elif (on and nxt and job.get("sourceConversation") and _linked_ms(cache, job_id) < now_ms - REPAIR_MS and payload.get("kind") != "command"
              and (schedule.get("kind") != "at" or nxt - (job.get("createdAtMs") or 0) > ARCHIVE_MS)):
            reason, at = "will_stop", nxt
        else:
            continue
        out.append({"job_id": job_id, "name": job.get("name") or job.get("displayName"), "at": _iso(at),
                    "message": _job_text(payload), "delivered": bool(st.get("lastDelivered")), "reason": reason})
    return out


def _linked_ms(cache: dict, job_id: str) -> float:
    entry = cache.get(job_id)
    since = entry.get("linked") if isinstance(entry, dict) else None
    return since * 1000 if isinstance(since, (int, float)) else float("inf")


def sample(db: str = DB, cache_path: str = CACHE_PATH) -> dict:
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        jobs = con.execute("select job_id, job_json, state_json from cron_jobs").fetchall()
        cache = remember([(job_id, job_json) for job_id, job_json, _ in jobs], load_cache(cache_path))
        save_cache(cache_path, cache)
        others = {job_id for job_id, _, _ in jobs} - set(cache)  # existing jobs that are not reminders
        # The new feature must never break `reminders`: a missing or drifted task_runs only blanks its own keys.
        try:
            runs = con.execute(
                "select source_id, ended_at, detail_json from task_runs "
                "where runtime='cron' and status='succeeded' and ended_at >= ?",
                (now_ms - LOST_WINDOW_MS,)).fetchall()
            items = lost(runs, cache, now_ms, skip=others)
        except sqlite3.Error:
            items = None
    finally:
        con.close()
    if items is not None:
        order = ("failed", "no_text", "will_stop")  # the cut must not hide a reminder that already failed
        items = sorted(items + at_risk(jobs, now_ms, cache), key=lambda i: order.index(i["reason"]))[:MAX_ITEMS]
    problem, attributes = (None, None) if items is None else (bool(items), {"items": items} if items else None)
    return {
        "reminders": pending([(job_json, state_json) for _, job_json, state_json in jobs], now_ms),
        "reminder_delivery_problem": problem,
        "reminder_delivery_problem_attributes": attributes,
    }
