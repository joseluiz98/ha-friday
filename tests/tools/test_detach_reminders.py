"""server/reminders/detach_reminders.py: an equal job with no link to a conversation, and never a lost reminder."""
import importlib.util
import json
import pathlib
import sqlite3
import time

import pytest

spec = importlib.util.spec_from_file_location("detach", pathlib.Path(__file__).resolve().parents[2] / "server/reminders/detach_reminders.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)

NEXT = int(time.time() * 1000) + 10 * 86_400_000
VOICE = "agent:friday:openai-user:voz-1"


def job(**kw):
    out = {"id": "old", "name": "Pay the bill", "enabled": True, "agentId": "friday", "createdAtMs": 1, "sessionTarget": "current", "sessionKey": VOICE,
           "schedule": {"kind": "cron", "expr": "0 9 5 * *", "tz": "America/Sao_Paulo"}, "wakeMode": "now", "trigger": {"script": "x"},
           "payload": {"kind": "agentTurn", "message": "Pay it", "toolsAllow": ["read"]},
           "delivery": {"mode": "announce", "channel": "telegram", "to": "1",
                        "completionDestination": {"mode": "webhook", "to": "http://127.0.0.1:7860/reminder?satellite=sat-0a1b2c"}},
           "owner": {"sessionKey": VOICE}, "ownerProfileId": "gateway-owner", "scheduledToolPolicy": {"mode": "account"}, "inferenceBinding": {"provider": "google"},
           "sourceConversation": {"sessionKey": VOICE}, "state": {"nextRunAtMs": NEXT}}
    out.update(kw)
    return {k: v for k, v in out.items() if v is not None}


class Gateway:
    def __init__(self, next_run=NEXT, fail=()):
        self.calls, self.next_run, self.fail = [], next_run, fail

    def __call__(self, method, params):
        self.calls.append((method, params.get("id")))
        if method in self.fail:
            raise RuntimeError("no answer")
        self.added = params if method == "cron.add" else getattr(self, "added", None)
        return {"id": "new", "state": {"nextRunAtMs": self.next_run}} if method == "cron.add" else {"removed": True}


def test_the_new_job_is_equal_but_has_no_link():
    new = d.detached(job())
    for key in ("name", "schedule", "payload", "delivery", "trigger", "wakeMode", "agentId"):
        assert new[key] == job()[key]
    assert new["sessionTarget"] == "isolated" and not d.LEFT - {"sessionTarget"} & set(new)


def test_only_a_linked_reminder_is_changed():
    keep = [job(sourceConversation=None), job(enabled=False),
            job(delivery={"mode": "none"}), job(delivery={"completionDestination": {"to": "http://x/other"}})]
    assert d.to_detach(keep) == []
    paused = job(enabled=False, state={"lastError": 'Automation "x" is paused because the conversation that created it, ...'})
    assert d.to_detach([*keep, job(), paused]) == [job(), paused]
    assert d.detached(paused)["enabled"] is True


def test_a_linked_job_that_only_goes_to_telegram_is_changed_too():
    telegram = job(delivery={"mode": "announce", "channel": "telegram", "to": "1"})
    assert d.to_detach([telegram]) == [telegram]
    assert "failureAlert" not in d.detached(telegram) and d.detached(job())["failureAlert"] is False


def test_a_one_time_job_is_changed_only_when_it_rings_after_the_archive():
    once = {"schedule": {"kind": "at", "at": "x"}, "createdAtMs": NEXT - 5 * 86_400_000}
    assert d.to_detach([job(**once)]) == []
    late = job(**{**once, "createdAtMs": NEXT - 40 * 86_400_000})
    assert d.to_detach([late]) == [late]


def test_a_job_gets_a_fixed_text_by_hand():
    gw = Gateway()
    plain = job(id="abcdef123456", sourceConversation=None, trigger=None)
    assert d.main(["--apply", "--text", "abcdef12", "Pay it now"], lambda: [plain, job()], gw) == 0
    assert gw.added["payload"] == {"kind": "command", "argv": ["printf", "%s", "Pay it now"]}
    assert gw.calls == [("cron.add", None), ("cron.remove", "abcdef123456")]


def test_a_job_with_a_script_for_the_day_needs_the_day():
    gw = Gateway()
    one = job(id="abcdef123456", schedule={"kind": "cron", "expr": "0 9 14-20 * *", "tz": "America/Sao_Paulo"})
    assert d.main(["--apply", "--text", "abcdef12", "Pay"], lambda: [one], gw) == 1 and gw.calls == []
    assert d.main(["--apply", "--text", "abcdef12", "Pay", "--business-day", "20"], lambda: [one], gw) == 0
    assert "trigger" not in gw.added
    assert gw.added["payload"]["argv"] == [
        "python3", d.BUSINESS_DAY, "20", "previous", "*", gw.added["payload"]["argv"][5], "Pay"]


def test_the_business_day_needs_the_days_of_its_window():
    gw = Gateway()
    one = job(id="abcdef123456", trigger=None, schedule={"kind": "cron", "expr": "0 9 20 * *"})
    assert d.main(["--apply", "--text", "abcdef12", "Pay", "--business-day", "20"], lambda: [one], gw) == 1 and gw.calls == []


def test_a_job_that_was_turned_off_does_not_get_a_text():
    gw = Gateway()
    assert d.main(["--apply", "--text", "abcdef12", "x"], lambda: [job(id="abcdef123456", enabled=False)], gw) == 1 and gw.calls == []


def test_an_id_that_is_not_there_changes_nothing():
    gw = Gateway()
    assert d.main(["--apply", "--text", "zzzzzzzz", "x"], lambda: [job()], gw) == 1 and gw.calls == []


def test_the_old_job_goes_only_after_the_new_one_exists():
    gw = Gateway()
    assert d.main(["--apply"], lambda: [job()], gw) == 0
    assert gw.calls == [("cron.add", None), ("cron.remove", "old")]


@pytest.mark.parametrize("gw,calls", [
    (Gateway(fail=("cron.add",)), [("cron.add", None)]),
    (Gateway(next_run=NEXT + 60_000), [("cron.add", None), ("cron.remove", "new")]),
    (Gateway(next_run=None), [("cron.add", None), ("cron.remove", "new")])])
def test_the_old_job_stays_when_the_new_one_is_not_right(gw, calls):
    assert d.main(["--apply"], lambda: [job()], gw) == 1
    assert gw.calls == calls


def test_a_second_run_does_not_make_a_third_job():
    first = Gateway(fail=("cron.remove",))
    assert d.main(["--apply"], lambda: [job()], first) == 1
    made = {**first.added, "id": "new", "state": {"nextRunAtMs": NEXT}}
    second = Gateway()
    assert d.main(["--apply"], lambda: [job(), made], second) == 0
    assert second.calls == [("cron.remove", "old")]


def test_a_job_with_an_unknown_field_or_about_to_ring_is_not_touched(capsys):
    gw = Gateway()
    soon = job(id="soon", state={"nextRunAtMs": int(time.time() * 1000) + 60_000})
    assert d.main(["--apply"], lambda: [job(newField=1), soon], gw) == 1
    assert gw.calls == [] and "newField" in capsys.readouterr().out


def test_it_changes_nothing_without_apply(capsys):
    gw = Gateway()
    assert d.main([], lambda: [job()], gw) == 0
    assert gw.calls == [] and "nothing changed" in capsys.readouterr().out


def test_the_jobs_come_from_the_database(tmp_path):
    db = tmp_path / "openclaw.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table cron_jobs(job_json text, state_json text)")
    con.execute("insert into cron_jobs values(?, ?)", (json.dumps(job(state=None)), json.dumps({"nextRunAtMs": NEXT})))
    con.commit()
    con.close()
    assert d.read_jobs(str(db)) == [job()]


def test_a_folder_of_the_installer_is_in_the_update_and_in_the_drift_check():
    root = pathlib.Path(__file__).resolve().parents[2]
    folders = (root / "server/install.sh").read_text(encoding="utf-8").split("for d in ", 1)[1].split(";", 1)[0].split()
    shipped = json.loads((root / "ota/release.json").read_text(encoding="utf-8"))["components"]["server"]
    drift = (root / "scripts/drift.py").read_text(encoding="utf-8")
    assert "reminders" in folders
    for folder in folders:
        assert f"server/{folder}" in shipped and f'"{folder}"' in drift, folder
