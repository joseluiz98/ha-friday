"""The monthly reminder that moves when its day is not a business day."""
import importlib.util
import pathlib
from datetime import date, timedelta

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL = ROOT / "brain/skills/criar-lembrete/business_day.py"
spec = importlib.util.spec_from_file_location("business_day", SKILL)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "STATE", str(tmp_path / "state"))


TAG = "2027-06-10-ab12"


def run(day, capsys, tag=TAG, months="*"):
    assert b.main(["20", "previous", months, tag, "nota"], today=day) == 0
    return capsys.readouterr().out


def test_the_agent_and_the_voice_have_an_equal_copy():
    for folder in ("agents/server/friday_server_agent", "voice_gateway"):
        assert SKILL.read_bytes() == (ROOT / folder / "business_day.py").read_bytes()


def test_known_days():
    assert b._easter(2027) == date(2027, 3, 28) and b._easter(2026) == date(2026, 4, 5)
    assert b.target(2026, 6, 20, "previous") == date(2026, 6, 19)  # Saturday
    assert b.target(2026, 11, 20, "previous") == date(2026, 11, 19)  # holiday
    assert b.target(2027, 6, 5, "next") == date(2027, 6, 7)
    assert b.target(2027, 2, 31, "previous") == date(2027, 2, 26)  # the last day of a short month


@pytest.mark.parametrize("move", ["previous", "next"])
def test_the_scheduler_runs_on_every_right_day(move):
    for day in range(1, 32):
        days, _ = b.cron_days(day, move, "*")
        first, last = map(int, days.split("-")) if days != "*" else (1, 31)
        for year in range(2026, 2061):
            for month in range(1, 13):
                found = b.target(year, month, day, move)
                assert first <= found.day <= last and (days == "*" or found.month == month), (day, found)


def test_it_rings_one_time_in_the_window(capsys):
    days = [date(2027, 6, 14) + timedelta(days=n) for n in range(7)]  # 20/06/2027 is a Sunday
    assert [d for d in days if run(d, capsys) == "nota"] == [date(2027, 6, 18)]


def test_it_rings_later_when_the_server_was_off_on_the_right_day(capsys):
    assert run(date(2027, 6, 21), capsys) == "nota"  # also in its first month
    assert run(date(2027, 6, 21), capsys) == "NO_REPLY"
    assert run(date(2027, 7, 21), capsys) == "nota"


def test_a_reminder_made_after_the_right_day_waits_for_the_next_month(capsys):
    assert run(date(2027, 6, 19), capsys, tag="2027-06-18-ab12") == "NO_REPLY"
    assert run(date(2027, 6, 18), capsys, tag="2027-06-18-cd34") == "nota"  # made on the right day, before its time


def test_two_equal_reminders_ring_the_two(capsys):
    assert [run(date(2027, 6, 18), capsys, tag=f"2027-06-10-{t}") for t in ("a", "b")] == ["nota", "nota"]


def test_only_the_months_that_were_asked(capsys):
    assert run(date(2027, 1, 20), capsys, months="7") == "NO_REPLY"
    assert b.next_target(date(2027, 1, 21), 20, "previous", "1,7") == date(2027, 7, 20)


def test_it_rings_with_no_place_for_its_state(capsys, monkeypatch):
    monkeypatch.setattr(b, "STATE", "/proc/none")
    assert run(date(2027, 1, 20), capsys) == "nota"
