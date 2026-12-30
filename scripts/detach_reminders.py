#!/usr/bin/env python3
"""Makes each reminder independent of the conversation where a person asked for it (30/12/2026).

OpenClaw keeps, in a job that the brain made with its own scheduler tool, a link to that conversation. It archives a
conversation after 30 days, and then it pauses the job at its next run. To enable the job again does not help. The link
cannot be removed, so this script makes an equal job with no link and removes the old one.

Runs inside the friday container:
  sudo docker exec -i -e HOME=/share/openclaw-poc/home friday python3 - [--apply] < scripts/detach_reminders.py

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
from datetime import datetime, timezone

COPIED = {"name", "displayName", "description", "enabled", "deleteAfterRun", "agentId", "schedule", "wakeMode", "payload", "delivery", "trigger",
          "failureAlert"}
# made by the scheduler, or part of the link
LEFT = {"id", "createdAtMs", "updatedAtMs", "state", "sessionTarget", "sessionKey", "owner", "createdActor", "sourceConversation", "operatorSource",
        "scheduledToolPolicy", "inferenceBinding", "toolsAllowProvenance"}
PAUSED = "is paused because the conversation"
MARGIN_MS = 5 * 60 * 1000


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


def to_detach(jobs: list[dict]) -> list[dict]:
    out = []
    for job in jobs:
        dest = ((job.get("delivery") or {}).get("completionDestination") or {}).get("to") or ""
        paused = PAUSED in str((job.get("state") or {}).get("lastError") or "")
        if dest.partition("?")[0].endswith("/reminder") and job.get("sourceConversation") and (job.get("enabled") or paused):
            out.append(job)
    return out


def detached(job: dict) -> dict:
    unknown = set(job) - COPIED - LEFT
    if unknown:  # a new version of OpenClaw: do not lose a field in silence
        raise ValueError(f"unknown field: {', '.join(sorted(unknown))}")
    return {**{k: v for k, v in job.items() if k in COPIED}, "enabled": True, "sessionTarget": "isolated"}


def twin(job: dict, jobs: list[dict]) -> dict | None:
    """The equal job that an earlier run made, when it could not remove the old one: do not make a third."""
    same = lambda j: (j.get("name"), j.get("schedule"), (j.get("payload") or {}).get("message"))  # noqa: E731
    return next((j for j in jobs if j.get("enabled") and not j.get("sourceConversation") and same(j) == same(job)), None)


def move(job: dict, call=call, now_ms: int | None = None, jobs: list[dict] = ()) -> str:
    now_ms = now_ms or int(time.time() * 1000)
    before = job["state"].get("nextRunAtMs")
    if before and before - now_ms < MARGIN_MS:
        raise ValueError("it rings in less than 5 minutes: run this again later")
    new = twin(job, jobs)
    if not new:
        answer = call("cron.add", detached(job))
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
    args = parser.parse_args(argv)
    every = jobs()
    rows, failed = to_detach(every), False
    if not rows:
        print("nothing to do")
    for job in rows:
        ms = job["state"].get("nextRunAtMs")
        when = datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else "paused"
        try:
            print(f"ok {job['id']} -> {move(job, call, jobs=every)} {job.get('name')} ({when})" if args.apply
                  else f"{job['id']} {detached(job)['name']} ({when})")
        except Exception as exc:  # one bad job must not stop the others
            failed = True
            print(f"FAIL {job['id']} {job.get('name')}: {type(exc).__name__}: {exc}")
    if rows and not args.apply:
        print("nothing changed (pass --apply to change)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
