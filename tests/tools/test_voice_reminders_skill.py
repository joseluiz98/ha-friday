"""The voice's reminders and the brain skill criar-lembrete make jobs that the other side understands. Here because
the voice test container has only voice_gateway/, without the skill."""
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
                          origin=SID)
    assert reminders.is_reminder(job)
    assert reminders.text_of(job) == "comprar ração\n\ne areia"
    assert reminders.with_text(job, "dar banho") == {**job["payload"], "message": skill.PREAMBLE + "\n\ndar banho"}
