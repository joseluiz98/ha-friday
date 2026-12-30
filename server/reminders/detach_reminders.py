#!/usr/bin/env python3
"""Makes each reminder independent of the conversation where a person asked for it (30/12/2026).

OpenClaw keeps, in a job that the brain made with its own scheduler tool, a link to that conversation. It archives a
conversation after 30 days, and then it pauses the job at its next run. To enable the job again does not help. The link
cannot be removed, so this script makes an equal job with no link and removes the old one.
`friday-reminder-links.timer` runs it each night with --apply, inside the friday container:
  sudo docker exec -i -e HOME=/share/openclaw-poc/home friday python3 - [--apply] < server/reminders/detach_reminders.py

By hand, one job (linked or not) gets a fixed text, so no model runs at its time:
  ... python3 - --text ID "TEXT" [--business-day DAY] [--apply] < server/reminders/detach_reminders.py

It changes nothing without --apply. The new job must exist, with the same next run, before the old one is removed.
A job that was turned off stays as it is, but one that OpenClaw paused for this reason goes on again.
Exit 1 when a job was not done: run it again. It finds the new job that the first run made, and does not make another.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

COPIED = {"name", "displayName", "description", "enabled", "deleteAfterRun", "agentId", "schedule", "wakeMode", "payload", "delivery", "trigger",
          "failureAlert"}
# made by the scheduler, or part of the link
LEFT = {"id", "createdAtMs", "updatedAtMs", "state", "sessionTarget", "sessionKey", "owner", "createdActor", "sourceConversation", "operatorSource",
        "ownerProfileId", "scheduledToolPolicy", "inferenceBinding", "toolsAllowProvenance"}
PAUSED = "is paused because the conversation"
MARGIN_MS = 5 * 60 * 1000
ARCHIVE_MS = 30 * 86400 * 1000
BUSINESS_DAY = "/srv/friday/home/.openclaw/workspace/friday/skills/criar-lembrete/business_day.py"


def call(method: str, params: dict) -> dict:
    out = subprocess.run(["openclaw", "gateway", "call", method, "--params", json.dumps(params), "--json"],
                         capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def read_jobs(db: str | None = None) -> list[dict]:
    """The gateway does not show the link in `cron.list`, so the jobs come from its database (read only)."""
    db = db or os.path.expanduser("~/.openclaw/state/openclaw.sqlite")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        return [{**json.loads(job), "state": json.loads(state or "{}")}
                for job, state in con.execute("select job_json, state_json from cron_jobs")]
    finally:
        con.close()


def reaches_a_person(job: dict) -> bool:
    """It rings at home, or its text goes to a chat."""
    delivery = job.get("delivery") or {}
    dest = (delivery.get("completionDestination") or {}).get("to") or ""
    return dest.partition("?")[0].endswith("/reminder") or (delivery.get("mode") == "announce" and bool(delivery.get("channel")))


def to_detach(jobs: list[dict]) -> list[dict]:
    out = []
    for job in jobs:
        state = job.get("state") or {}
        paused = PAUSED in str(state.get("lastError") or "")
        # a job that rings one time before the archive does not need this, and can use its conversation
        soon = ((job.get("schedule") or {}).get("kind") == "at" and not paused
                and (state.get("nextRunAtMs") or 0) - (job.get("createdAtMs") or 0) <= ARCHIVE_MS)
        if job.get("sourceConversation") and reaches_a_person(job) and (job.get("enabled") or paused) and not soon:
            out.append(job)
    return out


def detached(job: dict, text: str | None = None, day: int | None = None) -> dict:
    unknown = set(job) - COPIED - LEFT
    if unknown:  # a new version of OpenClaw: do not lose a field in silence
        raise ValueError(f"unknown field: {', '.join(sorted(unknown))}")
    new = {**{k: v for k, v in job.items() if k in COPIED}, "enabled": True, "sessionTarget": "isolated"}
    if reaches_a_person(job) and "/reminder" in json.dumps(job["delivery"]):
        new["failureAlert"] = False  # the voice gateway tells about a failure, with the text of the reminder
    if text is None:
        return new
    if new.pop("trigger", None) and day is None:
        raise ValueError("this job has a script that chooses the day: give --business-day")
    if day is None:
        new["payload"] = {"kind": "command", "argv": ["printf", "%s", text]}
        return new
    window = f"{min(day, 28) - 6}-{day}"  # cron_days() of business_day.py, for a window inside the month
    if (str(new["schedule"].get("expr")).split() + [""] * 5)[2:4] != [window, "*"] or day < 7:
        raise ValueError(f"--business-day {day} needs a job that runs on the days {window} of each month")
    tag = f"{datetime.now(timezone(timedelta(hours=-3))).date()}-{job['id'][:6]}"
    new["payload"] = {"kind": "command", "argv": ["python3", BUSINESS_DAY, str(day), "previous", "*", tag, text]}
    return new


def twin(old: dict, new: dict, jobs: list[dict]) -> dict | None:
    """The equal job that an earlier run made, when it could not remove the old one: do not make a third."""
    def same(job):
        payload = job.get("payload") or {}
        schedule = job.get("schedule") or {}
        return job.get("name"), schedule.get("expr"), schedule.get("at"), payload.get("message"), (payload.get("argv") or [None])[-1]
    return next((j for j in jobs if j["id"] != old["id"] and j.get("enabled") and not j.get("sourceConversation")
                 and same(j) == same(new)), None)


def move(job: dict, call=call, now_ms: int | None = None, jobs: list[dict] = (), text: str | None = None,
         day: int | None = None) -> str:
    now_ms = now_ms or int(time.time() * 1000)
    before = job["state"].get("nextRunAtMs")
    if before and before - now_ms < MARGIN_MS:
        raise ValueError("it rings in less than 5 minutes: run this again later")
    wanted = detached(job, text, day)
    new = twin(job, wanted, jobs)
    if not new:
        answer = call("cron.add", wanted)
        new = answer.get("job", answer)
    after = (new.get("state") or {}).get("nextRunAtMs")
    if not after or (before and before != after):
        call("cron.remove", {"id": new["id"]})
        raise ValueError(f"the new job has another next run ({before} -> {after}): removed it, the old one stays")
    call("cron.remove", {"id": job["id"]})
    return new["id"]


def main(argv: list[str], jobs=read_jobs, call=call) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="change the jobs (default: only show them)")
    parser.add_argument("--text", nargs=2, metavar=("ID", "TEXT"), help="give one job a fixed text")
    parser.add_argument("--business-day", type=int, help="with --text: the day, moved to the business day before it")
    args = parser.parse_args(argv)
    every = jobs()
    rows, failed, text = to_detach(every), False, None
    if args.text:
        text = args.text[1]
        rows = [job for job in every if len(args.text[0]) >= 8 and job["id"].startswith(args.text[0])]
        if len(rows) != 1:
            print(f"FAIL {args.text[0]}: {len(rows)} jobs have this id")
            return 1
        if not rows[0].get("enabled") and rows[0] not in to_detach(every):
            print(f"FAIL {args.text[0]}: this job was turned off")
            return 1
    if not rows:
        print("nothing to do")
    for job in rows:
        ms = job["state"].get("nextRunAtMs")
        when = datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else "paused"
        try:
            print(f"ok {job['id']} -> {move(job, call, jobs=every, text=text, day=args.business_day)} {job.get('name')} ({when})" if args.apply
                  else f"{job['id']} {detached(job, text, args.business_day)['name']} ({when})")
        except Exception as exc:  # one bad job must not stop the others
            failed = True
            print(f"FAIL {job['id']} {job.get('name')}: {type(exc).__name__}: {exc}")
    if rows and not args.apply:
        print("nothing changed (pass --apply to change)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
