"""One-time migration: reminder jobs stop carrying the `message` tool (hotfix 2026-12-03)."""
import copy
import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
_criar_spec = importlib.util.spec_from_file_location("criar", ROOT / "brain/skills/criar-lembrete/criar.py")
criar = importlib.util.module_from_spec(_criar_spec)
_criar_spec.loader.exec_module(criar)
REMINDER_TOOLS = criar.REMINDER_TOOLS

_spec = importlib.util.spec_from_file_location("migrate_reminder_tools", ROOT / "scripts/migrate_reminder_tools.py")
migrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate)

WEBHOOK = "http://127.0.0.1:7860/reminder"


def _reminder(job_id, tools):
    return {"id": job_id, "name": f"Lembrete {job_id}",
            "payload": {"kind": "agentTurn", "toolsAllow": tools},
            "delivery": {"mode": "announce", "channel": "telegram", "to": "123",
                         "completionDestination": {"mode": "webhook", "to": WEBHOOK}}}


def _dreaming():
    return {"id": "dream", "name": "Memory Dreaming",
            "payload": {"kind": "agentTurn", "toolsAllow": ["read", "message"]},
            "delivery": {"mode": "none"}}


def _apply_fake(plan_rows, jobs):
    """Simulates `openclaw cron edit`: applies each change to a copy of the jobs."""
    by_id = {j["id"]: copy.deepcopy(j) for j in jobs}
    for row in plan_rows:
        by_id[row["id"]]["payload"]["toolsAllow"] = list(row["after"])
    return list(by_id.values())


def test_wildcard_job_gets_curated_list():
    rows = migrate.plan([_reminder("a", ["*"])])
    assert rows == [{"id": "a", "name": "Lembrete a", "before": ["*"], "after": REMINDER_TOOLS}]


def test_explicit_list_loses_only_message_and_keeps_order():
    rows = migrate.plan([_reminder("b", ["read", "message", "web_search"])])
    assert rows[0]["after"] == ["read", "web_search"]
    assert rows[0]["before"] == ["read", "message", "web_search"]


def test_job_that_names_its_satellite_is_a_reminder():
    job = _reminder("s", ["read", "message"])
    job["delivery"]["completionDestination"]["to"] += "?satellite=sat-0a1b2c"
    assert [row["id"] for row in migrate.plan([job])] == ["s"]


def test_job_without_reminder_webhook_is_untouched():
    assert migrate.plan([_dreaming()]) == []


def test_already_fixed_job_is_not_listed():
    assert migrate.plan([_reminder("c", list(REMINDER_TOOLS))]) == []


def test_job_without_tools_list_is_not_listed():
    job = _reminder("d", ["*"])
    del job["payload"]["toolsAllow"]
    assert migrate.plan([job]) == []


def test_idempotent():
    jobs = [_reminder("a", ["*"]), _reminder("b", ["read", "message"]), _dreaming()]
    rows = migrate.plan(jobs)
    assert rows
    assert migrate.plan(_apply_fake(rows, jobs)) == []


def test_dry_run_calls_no_edit():
    def edit(job_id, tools):
        raise AssertionError("dry-run must not edit")

    rc = migrate.main([], list_jobs=lambda: [_reminder("a", ["*"])], edit=edit)
    assert rc == 0


def test_apply_calls_edit_with_comma_joined_tools(capsys):
    calls = []
    rc = migrate.main(["--apply"], list_jobs=lambda: [_reminder("a", ["read", "message", "web_search"])],
                      edit=lambda job_id, tools: calls.append((job_id, tools)))
    assert rc == 0
    assert calls == [("a", "read,web_search")]
    assert "ok a" in capsys.readouterr().out


def test_apply_failure_returns_1(capsys):
    def edit(job_id, tools):
        raise RuntimeError("boom")

    rc = migrate.main(["--apply"], list_jobs=lambda: [_reminder("a", ["*"])], edit=edit)
    assert rc == 1
    assert "FAIL a" in capsys.readouterr().out
