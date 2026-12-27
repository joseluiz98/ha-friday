"""Decision log of the automatic voice processes (owner, 15/12: no automatic process may fall into oblivion)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_agent_core.notices import Outbox  # noqa: E402
from friday_server_agent import voice_decisions as vd  # noqa: E402

DAY = 86400.0
NOW = 1_800_000_000.0


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(vd, "DIR", str(tmp_path / "voice-decisions"))
    return tmp_path / "voice-decisions"


def _lines(log):
    return [json.loads(x) for x in (log / "decisions.ndjson").read_text().splitlines()]


def test_record_appends_one_json_line(log):
    vd.record("gate_threshold", "sat-aaaaaa", 0.25, 0.27, {"windows": 40, "percentile": 0.95}, True, "calibration",
              now=NOW)
    vd.record("enrolment", "sat-aaaaaa", None, 2, {"windows": 120}, True, "voices changed", now=NOW + 1)
    rows = _lines(log)
    assert [r["process"] for r in rows] == ["gate_threshold", "enrolment"]
    assert rows[0] == {"ts": NOW, "time": rows[0]["time"], "process": "gate_threshold", "sat": "sat-aaaaaa",
                       "old": 0.25, "new": 0.27, "measures": {"windows": 40, "percentile": 0.95},
                       "applied": True, "reason": "calibration"}


@pytest.mark.parametrize("measures", [{"vector": [0.1, 0.2]}, {"x": {"y": 1}}, {"text": "a" * 201}])
def test_record_refuses_vectors_and_long_text(log, measures):
    with pytest.raises(ValueError):
        vd.record("gate_threshold", "sat-aaaaaa", 0.25, 0.27, measures, True, "x", now=NOW)
    assert not (log / "decisions.ndjson").exists()


def test_record_refuses_unknown_process_and_list_values(log):
    with pytest.raises(ValueError):
        vd.record("something", "sat-aaaaaa", 1, 2, {}, True, "x", now=NOW)
    with pytest.raises(ValueError):
        vd.record("gate_threshold", "sat-aaaaaa", [1.0], 2, {}, True, "x", now=NOW)


def test_record_converts_numpy_like_floats(log):
    class F32(float):
        pass
    vd.record("gate_threshold", "sat-aaaaaa", F32(0.25), F32(0.3), {"p": F32(0.5)}, False, "notified", now=NOW)
    assert _lines(log)[0]["new"] == pytest.approx(0.3)


def test_last_run_per_process(log):
    assert vd.last_runs() == {}
    vd.record("profile_growth", "sat-aaaaaa", 3, 5, {"cos": 0.99}, True, "daily", now=NOW)
    vd.record("profile_growth", "sat-bbbbbb", 1, 1, {"cos": 1.0}, True, "daily", now=NOW + 10)
    vd.record("gate_threshold", "sat-aaaaaa", 0.25, 0.25, {}, True, "x", now=NOW + 5)
    assert vd.last_runs() == {"profile_growth": NOW + 10, "gate_threshold": NOW + 5}


def test_last_runs_skips_a_broken_line(log):
    vd.record("profile_growth", "sat-aaaaaa", 3, 5, {}, True, "daily", now=NOW)
    with open(log / "decisions.ndjson", "a") as f:
        f.write("{not json\n")
    assert vd.last_runs() == {"profile_growth": NOW}


def test_watchdog_one_notice_per_stale_episode_and_rearm(log, tmp_path):
    outbox = Outbox(str(tmp_path / "notices.json"), clock=lambda: NOW)
    vd.record("profile_growth", "sat-aaaaaa", 3, 5, {}, True, "daily", now=NOW)
    assert vd.watchdog(outbox, now=NOW + 2 * DAY) == []
    assert vd.watchdog(outbox, now=NOW + vd.STALE_DAYS * DAY + 1) == ["profile_growth"]
    assert vd.watchdog(outbox, now=NOW + vd.STALE_DAYS * DAY + 2) == []  # one notice for the episode
    kinds = [n["kind"] for n in outbox.due(NOW)]
    assert kinds == ["voice_process_stale"]
    vd.record("profile_growth", "sat-aaaaaa", 5, 6, {}, True, "daily", now=NOW + 5 * DAY)  # runs again: re-armed
    assert vd.watchdog(outbox, now=NOW + 5 * DAY + 1) == []
    assert vd.watchdog(outbox, now=NOW + (5 + vd.STALE_DAYS) * DAY + 1) == ["profile_growth"]


def test_watchdog_quiet_before_first_record(log, tmp_path):
    outbox = Outbox(str(tmp_path / "notices.json"), clock=lambda: NOW)
    assert vd.watchdog(outbox, now=NOW + 30 * DAY) == []  # nothing ever ran: nothing to miss yet


def test_watchdog_watches_only_nightly_processes(log, tmp_path):
    outbox = Outbox(str(tmp_path / "notices.json"), clock=lambda: NOW)
    vd.record("gate_threshold", "sat-aaaaaa", 0.25, 0.26, {}, True, "calibration", now=NOW)  # on demand, not nightly
    assert vd.watchdog(outbox, now=NOW + 30 * DAY) == []


def test_watchdog_names_every_stale_process(log, tmp_path):
    outbox = Outbox(str(tmp_path / "notices.json"), clock=lambda: NOW)
    vd.record("profile_growth", "sat-aaaaaa", 3, 5, {}, True, "daily", now=NOW - 4 * DAY)
    vd.record("wake_threshold", "sat-aaaaaa", 0.3, 0.3, {}, True, "nightly", now=NOW - 5 * DAY)
    assert vd.watchdog(outbox, now=NOW) == ["profile_growth", "wake_threshold"]
    [n] = outbox.due(NOW)
    assert "o aprendizado das vozes que já conheço" in n["message"] and "o ajuste de quando eu acordo" in n["message"]
