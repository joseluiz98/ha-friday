"""The voice's reminders and the brain skill criar-lembrete make jobs that the other side understands. Here because
the voice test container has only voice_gateway/, without the skill."""
import asyncio
import importlib.util
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "voice_gateway"
SID = "sat-0a1b2c"


def _load_reminders():
    """voice_gateway/reminders.py, with the example house config only while it is imported."""
    before = os.environ.get("FRIDAY_LOCAL_CONFIG")
    os.environ["FRIDAY_LOCAL_CONFIG"] = str(GATEWAY / "local.example.env")
    sys.path.append(str(GATEWAY))
    try:
        import reminders
        return reminders
    finally:
        sys.path.remove(str(GATEWAY))
        if before is None:
            del os.environ["FRIDAY_LOCAL_CONFIG"]
        else:
            os.environ["FRIDAY_LOCAL_CONFIG"] = before


def _load_skill():
    sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder (install renders every file there)
    spec = importlib.util.spec_from_file_location("criar", ROOT / "brain/skills/criar-lembrete/criar.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reminders = _load_reminders()
skill = _load_skill()


def test_same_webhook_as_the_brain_skill():
    assert reminders.WEBHOOK_URL == skill.WEBHOOK_URL
    assert reminders.TIMEZONE == skill.TIMEZONE
    assert reminders.webhook(SID) == skill._webhook(SID)
    assert reminders.webhook(None) == skill._webhook("telegram")


def test_text_of_a_job_of_the_skill_is_read_and_changed():
    job = skill.build_job("Ração", "comprar ração\n\ne areia", at=None, cron="0 10 * * *", telegram_chat="123",
                          origin=SID, work="ver o preço")
    assert reminders.is_reminder(job)
    assert reminders.text_of(job) == "comprar ração\n\ne areia"
    assert reminders.with_text(job, "dar banho") == {**job["payload"], "message": skill.PREAMBLE + "\n\ndar banho"}


def test_a_simple_reminder_is_the_same_job_in_the_two_ways():
    schedule = {"kind": "cron", "expr": "0 10 * * *", "tz": skill.TIMEZONE}
    asked = skill.build_job("dar banho", "dar banho", at=None, cron="0 10 * * *", telegram_chat="123", origin=SID)
    assert asked == reminders.build_job("dar banho", schedule, "123", SID)


def _business_day_job(**kw):
    return {"id": "abcdef12-0", **skill.build_job("Nota", "emitir a nota", at=None, cron=None, telegram_chat="123",
                                                  origin=SID, day=20, clock="09:00", **kw)}


def test_the_voice_reads_and_changes_a_business_day_reminder():
    job = _business_day_job(months="1,7")
    assert reminders.business_day(job) == (20, "previous", "1,7") and reminders.text_of(job) == "emitir a nota"
    assert reminders.with_text(job, "nova")["argv"] == [*job["payload"]["argv"][:-1], "nova"]
    form = reminders.Reminders(None, "123", dict, SID)._form({**job, "state": {"nextRunAtMs": 1_799_928_000_000}})
    assert form["repeats"] == "todo dia 20 de janeiro e julho, ou no dia útil anterior"
    assert form["when"] == "quarta-feira, 20 de janeiro, às 09:00"  # the next run, on day 14, is only a check


def test_a_new_day_by_voice_ends_the_business_day_rule():
    class Scheduler:
        async def list(self):
            return [_business_day_job()]

        async def update(self, job_id, patch):
            self.patch = patch
            return {"id": job_id, **patch}

    for args, payload in (({"month_day": 10}, {"kind": "command", "argv": ["printf", "%s", "emitir a nota"]}), ({"time": "10:00"}, None)):
        scheduler = Scheduler()
        out = asyncio.run(reminders.Reminders(scheduler, "123", dict, SID).run("change_reminder", {"which": "nota", **args}))
        assert out["ok"] and scheduler.patch.get("payload") == payload


def test_the_agent_the_voice_and_the_skill_cut_the_work_at_the_same_place():
    sys.path.insert(0, str(ROOT / "agents/server"))
    from friday_server_agent import reminders as agent
    assert agent.WORK == reminders._WORK == "\n\n" + skill.WORK_OPENING


def test_the_repair_uses_the_program_of_the_skill():
    spec = importlib.util.spec_from_file_location("detach", ROOT / "server/reminders/detach_reminders.py")
    detach = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(detach)
    assert detach.BUSINESS_DAY.endswith("/skills/criar-lembrete/business_day.py")
    old = {"id": "abcdef12", "name": "n", "delivery": {}, "schedule": _business_day_job()["schedule"]}
    made = detach.detached(old, "emitir a nota", 20)["payload"]
    assert skill.business_day.rule(made) == (20, "previous", "*") and made["argv"][-1] == "emitir a nota"
