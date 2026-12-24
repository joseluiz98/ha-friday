import json
import sqlite3
import sys
import time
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
