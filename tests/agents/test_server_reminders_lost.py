import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))

from friday_server_agent import collectors as c  # noqa: E402
from friday_server_agent import reminders as r  # noqa: E402

NOW = 1_800_000_000_000
HOOK = "http://127.0.0.1:7860/reminder"


PREAMBLE = "This is a scheduled reminder for Remedio. Instructions for the agent.\n\ntext"


def job(job_id, name, to=HOOK, message=PREAMBLE):
    body = {"name": name, "enabled": True, "delivery": {"completionDestination": {"to": to}},
            "payload": {"message": message}}
    return (job_id, json.dumps(body))


def run(job_id, ended, summary=None, suppress=None, delivered=True, announce=True):
    detail = {"status": "ok", "summary": summary, "delivered": delivered}
    if announce:
        detail["delivery"] = {"intended": {"channel": "telegram"}}
    if suppress:
        detail["deliverySuppressionReason"] = suppress
    return (job_id, ended, json.dumps(detail))


def test_empty_run_is_lost():
    cache = r.remember([job("j1", "Remedio")], {})
    out = r.lost([run("j1", NOW - 1000)], cache, NOW)
    assert len(out) == 1
    assert out[0]["name"] == "Remedio"
    assert out[0]["message"] == "text"
    assert out[0]["delivered"] is True


def test_silent_no_reply_is_not_lost():
    cache = r.remember([job("j1", "Remedio")], {})
    assert r.lost([run("j1", NOW - 1000, suppress="silent")], cache, NOW) == []


def test_run_with_summary_is_not_lost():
    cache = r.remember([job("j1", "Remedio")], {})
    assert r.lost([run("j1", NOW - 1000, summary="Tomar o remedio")], cache, NOW) == []


def test_run_without_announce_delivery_is_ignored():
    cache = r.remember([job("j1", "Dreaming")], {})
    assert r.lost([run("j1", NOW - 1000, announce=False)], cache, NOW) == []


def test_one_shot_deleted_job_uses_the_cache():
    cache = r.remember([job("j1", "Remedio")], {})
    # the job row is gone (one-shot deleted after running); only the run remains
    out = r.lost([run("j1", NOW - 1000)], cache, NOW)
    assert out[0]["name"] == "Remedio" and out[0]["message"] == "text"


def test_unknown_job_is_reported_without_name():
    out = r.lost([run("j9", NOW - 1000)], {}, NOW)
    assert len(out) == 1
    assert out[0]["name"] is None and out[0]["message"] is None


def test_remember_caches_only_reminder_jobs_and_strips_the_preamble():
    rows = [
        job("a", "Remedio", message=PREAMBLE),
        job("b", "Other", to="http://127.0.0.1:7860/other", message="P\n\nno"),
        job("c", "Solo", message="no blank line"),
    ]
    now = time.time()
    cache = r.remember(rows, {"old": {"name": "x", "message": "y", "seen": now - 31 * 86400}})
    assert set(cache) == {"a", "c"}
    assert cache["a"]["name"] == "Remedio" and cache["a"]["message"] == "text"
    assert cache["c"]["message"] == "no blank line"
    assert cache["a"]["seen"] >= now - 5


def test_lost_reminder_that_names_its_satellite_is_reported():
    cache = r.remember([job("j1", "Remedio", to=HOOK + "?satellite=sat-0a1b2c")], {})
    assert r.lost([run("j1", NOW - 1000)], cache, NOW)[0]["name"] == "Remedio"


def test_cache_roundtrip_and_bad_file(tmp_path):
    path = tmp_path / "c.json"
    cache = {"a": {"name": "n", "message": "m", "seen": 1}}
    r.save_cache(path, cache)
    assert r.load_cache(path) == cache
    path.write_text("{nope", encoding="utf-8")
    assert r.load_cache(path) == {}
    assert r.load_cache(tmp_path / "missing.json") == {}


def test_old_run_expires():
    cache = r.remember([job("j1", "Remedio")], {})
    assert r.lost([run("j1", NOW - r.LOST_WINDOW_MS - 1)], cache, NOW) == []


def test_later_good_run_clears_earlier_lost():
    cache = r.remember([job("j1", "Remedio")], {})
    rows = [run("j1", NOW - 5000), run("j1", NOW - 1000, summary="ok")]
    assert r.lost(rows, cache, NOW) == []
    rows = [run("j1", NOW - 5000), run("j1", NOW - 1000, suppress="silent")]
    assert r.lost(rows, cache, NOW) == []


def test_later_empty_run_after_a_good_one_is_lost():
    cache = r.remember([job("j1", "Remedio")], {})
    rows = [run("j1", NOW - 5000, summary="ok"), run("j1", NOW - 1000)]
    out = r.lost(rows, cache, NOW)
    assert len(out) == 1
    assert out[0]["at"] == r.lost([run("j1", NOW - 1000)], cache, NOW)[0]["at"]


def test_not_delivered_flag_is_carried():
    cache = r.remember([job("j1", "Remedio")], {})
    out = r.lost([run("j1", NOW - 1000, delivered=False)], cache, NOW)
    assert out[0]["delivered"] is False


def test_lost_is_newest_first_and_capped():
    cache = r.remember([job("j1", "Remedio")], {})
    rows = [run("j1", NOW - 1000 * (i + 1)) for i in range(12)]
    out = r.lost(rows, cache, NOW)
    assert len(out) == r.MAX_ITEMS
    assert out[0]["at"] > out[-1]["at"]


def _make_db(path, jobs, runs):
    con = sqlite3.connect(path)
    con.execute("create table cron_jobs (job_id TEXT, job_json TEXT, state_json TEXT)")
    con.execute("create table task_runs (runtime TEXT, source_id TEXT, status TEXT, ended_at INTEGER, "
                "detail_json TEXT)")
    con.executemany("insert into cron_jobs values (?, ?, ?)", [(i, j, "{}") for i, j in jobs])
    con.executemany("insert into task_runs values ('cron', ?, 'succeeded', ?, ?)", runs)
    con.commit()
    con.close()


def test_sample_publishes_flag_and_attributes(tmp_path):
    now_ms = int(time.time() * 1000)
    db = tmp_path / "openclaw.sqlite"
    _make_db(db, [job("j1", "Remedio")], [run("j1", now_ms - 1000)])
    cache_path = tmp_path / "c.json"
    out = r.sample(str(db), cache_path=cache_path)
    assert out["reminder_delivery_problem"] is True
    assert out["reminder_delivery_problem_attributes"]["items"][0]["name"] == "Remedio"
    assert cache_path.exists()


def test_sample_without_lost_runs_publishes_false_and_none(tmp_path):
    now_ms = int(time.time() * 1000)
    db = tmp_path / "openclaw.sqlite"
    _make_db(db, [job("j1", "Remedio")], [run("j1", now_ms - 1000, summary="ok")])
    out = r.sample(str(db), cache_path=tmp_path / "c.json")
    assert out["reminder_delivery_problem"] is False
    assert out["reminder_delivery_problem_attributes"] is None


def test_descriptor_for_the_binary_sensor():
    found = [d for d in c.capabilities(False) if d.get("key") == "reminder_delivery_problem"]
    assert len(found) == 1
    assert found[0]["platform"] == "binary_sensor" and found[0]["device_class"] == "problem"


def test_sample_survives_missing_task_runs_table(tmp_path):
    now_ms = int(time.time() * 1000)
    db = tmp_path / "openclaw.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table cron_jobs (job_id TEXT, job_json TEXT, state_json TEXT)")
    body = {"name": "Remedio", "enabled": True, "delivery": {"completionDestination": {"to": HOOK}},
            "payload": {"message": "P\n\ntext"}}
    con.execute("insert into cron_jobs values (?, ?, ?)",
                ("j1", json.dumps(body), json.dumps({"nextRunAtMs": now_ms + 3_600_000})))
    con.commit()
    con.close()
    out = r.sample(str(db), cache_path=tmp_path / "c.json")
    assert [item["name"] for item in out["reminders"]] == ["Remedio"]
    assert out["reminder_delivery_problem"] is None
    assert out["reminder_delivery_problem_attributes"] is None


def test_remember_drops_entry_with_non_numeric_seen():
    cache = {"a": {"name": "x", "message": "y", "seen": "x"},
             "b": {"name": "x", "message": "y"},
             "c": {"name": "x", "message": "y", "seen": True},
             "fresh": {"name": "x", "message": "y", "seen": time.time()}}
    out = r.remember([], cache)
    assert "a" not in out and "b" not in out and "c" not in out
    assert "fresh" in out


def test_keys_constant_matches_the_published_keys(tmp_path):
    now_ms = int(time.time() * 1000)
    db = tmp_path / "openclaw.sqlite"
    _make_db(db, [job("j1", "Remedio")], [run("j1", now_ms - 1000, summary="ok")])
    assert set(r.KEYS) == set(r.sample(str(db), cache_path=tmp_path / "c.json").keys())


def test_remember_keeps_whole_text_of_legacy_multi_paragraph_job():
    msg = "Verifique a previsão do tempo para hoje em Contagem, MG.\n\nInstruções: avise se chover."
    cache = r.remember([job("a", "Previsao", message=msg)], {})
    assert cache["a"]["message"] == msg


def test_remember_strips_preamble_of_skill_job():
    msg = "This is a scheduled reminder for X. Do the thing.\n\ncomprar mamão"
    cache = r.remember([job("a", "Mamao", message=msg)], {})
    assert cache["a"]["message"] == "comprar mamão"


def test_run_of_existing_non_reminder_job_is_ignored(tmp_path):
    now_ms = int(time.time() * 1000)
    db = tmp_path / "openclaw.sqlite"
    dreaming = json.dumps({"name": "Dreaming", "enabled": True, "delivery": {"mode": "none"},
                           "payload": {"message": "sonhe"}})
    _make_db(db, [("j2", dreaming), job("j1", "Remedio")],
             [run("j2", now_ms - 1000), run("j9", now_ms - 2000)])
    out = r.sample(str(db), cache_path=tmp_path / "c.json")
    items = out["reminder_delivery_problem_attributes"]["items"]
    assert [item["job_id"] for item in items] == ["j9"]


def test_remember_keeps_the_text_of_a_command_job():
    body = {"name": "curto", "enabled": True, "delivery": {"completionDestination": {"to": HOOK}},
            "payload": {"kind": "command", "argv": ["printf", "%s", "comprar ração"]}}
    empty = {**body, "payload": {"kind": "command", "argv": []}}
    cache = r.remember([("a", json.dumps(body)), ("b", json.dumps(empty))], {})
    assert cache["a"]["message"] == "comprar ração"
    assert cache["b"]["message"] == ""
    assert r.lost([run("a", NOW - 1000)], cache, NOW)[0]["message"] == "comprar ração"


DAY = 86_400_000


SEEN = {"j1": {"linked": (NOW - 2 * DAY) / 1000}}  # a night passed since the link was seen


def risky(state=None, hook=HOOK, **kw):
    body = {"name": "Bill", "enabled": True, "createdAtMs": NOW - DAY, "schedule": {"kind": "cron"},
            "payload": {"kind": "agentTurn", "message": "Pay it"}, "delivery": {"completionDestination": {"to": hook}}}
    body.update(kw)
    return ("j1", json.dumps(body), json.dumps({"nextRunAtMs": NOW + 5 * DAY, "lastStatus": "ok", **(state or {})}))


LINK = {"sourceConversation": {"sessionKey": "agent:friday:openai-user:voz-1"}}


def test_a_recurring_reminder_with_a_link_is_told_before_it_stops():
    out = r.at_risk([risky(**LINK)], NOW, SEEN)
    assert [(i["reason"], i["name"], i["message"], i["at"]) for i in out] == [("will_stop", "Bill", "Pay it", r._iso(NOW + 5 * DAY))]


def test_a_one_time_reminder_with_a_link_is_told_only_when_it_rings_after_the_archive():
    once = {"schedule": {"kind": "at"}, **LINK}
    assert r.at_risk([risky(**once)], NOW, SEEN) == []
    assert r.at_risk([risky(state={"nextRunAtMs": NOW + 40 * DAY}, **once)], NOW, SEEN)[0]["reason"] == "will_stop"


def test_a_reminder_that_nothing_threatens_is_quiet():
    assert r.at_risk([risky(), risky(enabled=False, **LINK), risky(hook="http://x/other", **LINK),
                      risky(payload={"kind": "command", "argv": ["x"]}, **LINK), ("j2", "broken", None)], NOW, SEEN) == []


def test_a_paused_or_failed_reminder_is_told_for_one_day():
    paused = {"lastStatus": "skipped", "lastRunAtMs": NOW - 1000, "nextRunAtMs": None}
    assert r.at_risk([risky(state=paused, enabled=False, **LINK)], NOW, SEEN)[0]["reason"] == "failed"
    assert r.at_risk([risky(state={"lastStatus": "error", "lastRunAtMs": NOW - 1000})], NOW, SEEN)[0]["at"] == r._iso(NOW - 1000)
    assert r.at_risk([risky(state={**paused, "lastRunAtMs": NOW - 2 * DAY}, enabled=False)], NOW, SEEN) == []


def test_a_failed_reminder_that_runs_again_soon_is_a_retry():
    assert r.at_risk([risky(state={"lastStatus": "error", "lastRunAtMs": NOW - 1000, "nextRunAtMs": NOW + 60_000})], NOW, SEEN) == []


def test_the_sensor_goes_on_for_a_reminder_that_will_stop(tmp_path):
    db = tmp_path / "o.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table cron_jobs(job_id text, job_json text, state_json text)")
    con.execute("create table task_runs(source_id text, runtime text, status text, ended_at int, detail_json text)")
    now = int(time.time() * 1000)
    con.execute("insert into cron_jobs values(?, ?, ?)", risky(state={"nextRunAtMs": now + 5 * DAY}, **LINK))
    con.commit()
    con.close()
    (tmp_path / "cache.json").write_text(json.dumps({"j1": {"linked": now / 1000 - 2 * 86400, "seen": now / 1000}}))
    out = r.sample(str(db), str(tmp_path / "cache.json"))
    assert out["reminder_delivery_problem"] is True
    assert out["reminder_delivery_problem_attributes"]["items"][0]["reason"] == "will_stop"


def test_a_new_link_is_quiet_until_the_night_repair_had_its_time():
    assert r.at_risk([risky(**LINK)], NOW, {"j1": {"linked": (NOW - DAY) / 1000}}) == []
    assert r.at_risk([risky(**LINK)], NOW, {}) == []


def test_the_cache_keeps_when_the_link_was_first_seen():
    row = [risky(**LINK)[:2]]
    first = r.remember(row, {})["j1"]["linked"]
    assert r.remember(row, {"j1": {"linked": first - 50, "seen": time.time()}})["j1"]["linked"] == first - 50
    assert "linked" not in r.remember([risky()[:2]], {})["j1"]


def test_a_business_day_reminder_shows_its_right_day():
    argv = ["python3", "/x/criar-lembrete/business_day.py", "20", "previous", "*", "2027-01-01-ab", "Emitir a nota"]
    check = datetime(2027, 6, 14, 12, tzinfo=timezone.utc)  # 20/06/2027 is a Sunday: the right day is Friday 18
    row = risky(state={"nextRunAtMs": int(check.timestamp() * 1000)}, payload={"kind": "command", "argv": argv})
    assert r.pending([row[1:]], NOW)[0]["at"] == "2027-06-18T12:00:00+00:00"


def test_the_work_of_a_brain_job_is_not_its_text():
    assert r._message_text(PREAMBLE + r.WORK + "search the price") == "text"
