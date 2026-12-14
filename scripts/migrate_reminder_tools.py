#!/usr/bin/env python3
"""One-time migration: reminder jobs stop carrying the `message` tool (hotfix 2026-12-03).

Runs inside the friday container, once, at deploy:
  sudo docker exec -e HOME=/share/openclaw-poc/home friday python3 /path/migrate_reminder_tools.py [--apply]

Dry-run by default: prints the plan and changes nothing. With --apply, runs `openclaw cron edit <id> --tools ...`
for each job that changes and prints `ok <id>` or `FAIL <id>`. Exit 1 if any edit failed.

Rules: a job is a reminder iff its completionDestination.to ends with `/reminder`. A `["*"]` wildcard becomes the
curated REMINDER_TOOLS list; an explicit list containing `message` loses only `message` (order kept); anything else
is left alone.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys

_CRIAR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "brain", "skills", "criar-lembrete",
                      "criar.py")
_spec = importlib.util.spec_from_file_location("criar", _CRIAR)
_criar = importlib.util.module_from_spec(_spec)
sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder
_spec.loader.exec_module(_criar)
REMINDER_TOOLS: list[str] = _criar.REMINDER_TOOLS


def _is_reminder(job: dict) -> bool:
    delivery = job.get("delivery") or {}
    destination = delivery.get("completionDestination") or {}
    return str(destination.get("to") or "").endswith("/reminder")


def _target(tools: list[str]) -> list[str] | None:
    if tools == ["*"]:
        return list(REMINDER_TOOLS)
    if "message" in tools:
        return [tool for tool in tools if tool != "message"]
    return None


def plan(jobs: list[dict]) -> list[dict]:
    rows = []
    for job in jobs:
        if not _is_reminder(job):
            continue
        tools = (job.get("payload") or {}).get("toolsAllow")
        if not isinstance(tools, list):
            continue
        after = _target(tools)
        if after is None:
            continue
        rows.append({"id": job["id"], "name": job.get("name", ""), "before": list(tools), "after": after})
    return rows


def _list_jobs() -> list[dict]:
    out = subprocess.run(["openclaw", "cron", "list", "--json"], capture_output=True, text=True, timeout=120,
                         check=True)
    return json.loads(out.stdout)["jobs"]


def _edit(job_id: str, tools_csv: str) -> None:
    subprocess.run(["openclaw", "cron", "edit", job_id, "--tools", tools_csv, "--json"],
                   capture_output=True, text=True, timeout=120, check=True)


def main(argv: list[str], list_jobs=_list_jobs, edit=_edit) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="edit the jobs (default: dry-run)")
    args = parser.parse_args(argv)

    rows = plan(list_jobs())
    if not rows:
        print("nothing to migrate")
        return 0
    for row in rows:
        print(f"{row['id']} {row['name']}: {','.join(row['before'])} -> {','.join(row['after'])}")
    if not args.apply:
        print("dry-run: nothing changed (pass --apply to edit)")
        return 0

    failed = False
    for row in rows:
        try:
            edit(row["id"], ",".join(row["after"]))
            print(f"ok {row['id']}")
        except Exception as exc:  # one bad job must not stop the others
            failed = True
            print(f"FAIL {row['id']}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
