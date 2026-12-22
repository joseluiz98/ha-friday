"""Reminders by voice: times and jobs of the scheduler.
cd voice_gateway && python3 -m unittest -q test_reminders"""
import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import reminders

_spec = importlib.util.spec_from_file_location(
    "criar_lembrete", Path(__file__).resolve().parents[1] / "brain/skills/criar-lembrete/criar.py")
skill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(skill)

LOCAL = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 12, 22, 9, 30, tzinfo=LOCAL)  # a Tuesday
SID = "sat-0a1b2c"


def at(moment: str) -> dict:
    return {"kind": "at", "at": moment}


def cron(expr: str) -> dict:
    return {"kind": "cron", "expr": expr, "tz": "America/Sao_Paulo"}


def ms(*moment) -> int:
    return int(datetime(*moment, tzinfo=LOCAL).timestamp() * 1000)


def agent_job(message: str) -> dict:
    return {"name": "ração", "payload": {"kind": "agentTurn", "message": message,
                                         "toolsAllow": ["read", "web_search"], "thinking": "low"}}


class Times(unittest.TestCase):
    def schedule(self, now=NOW, **args):
        return reminders.schedule_from(args, now)

    def refused(self, reason, **args):
        with self.assertRaises(ValueError) as raised:
            self.schedule(**args)
        self.assertEqual(str(raised.exception), reason, args)

    def test_schedule_table(self):
        self.assertEqual(self.schedule(in_minutes=120), at("2026-12-22T14:30:00Z"))
        self.assertEqual(self.schedule(in_minutes=527040), at("2027-12-23T12:30:00Z"))
        self.assertEqual(self.schedule(date="2026-12-31", time="23:30"), at("2027-01-01T02:30:00Z"))
        self.refused("esse horário já passou", date="2026-12-22", time="09:00")
        self.assertEqual(self.schedule(time="9:45"), at("2026-12-22T12:45:00Z"))
        self.assertEqual(self.schedule(time="09:00"), at("2026-12-23T12:00:00Z"))
        self.assertEqual(self.schedule(time="09:30"), at("2026-12-23T12:30:00Z"))
        self.assertEqual(self.schedule(weekdays=["sexta", "segunda", "sexta"], time="08:05"), cron("5 8 * * 1,5"))
        every = ["domingo", "segunda", "terça", "quarta", "quinta", "sexta", "sábado"]
        self.assertEqual(self.schedule(weekdays=every, time="07:00"), cron("0 7 * * *"))
        self.assertEqual(self.schedule(month_day=31, time="00:00"), cron("0 0 31 * *"))
        for args in ({}, {"date": "2026-12-23"}, {"weekdays": ["segunda"]}, {"month_day": 5}, {"in_minutes": ""}):
            self.refused("falta a hora", **args)
        for args in ({"in_minutes": 5, "date": "2026-12-23"}, {"date": "2026-12-23", "weekdays": "segunda"},
                     {"weekdays": "segunda", "month_day": 5}, {"in_minutes": 5, "time": "10:00"}):
            self.refused("mais de um jeito de dizer o dia", **args)
        for args in ({"time": "24:00"}, {"time": "10:60"}, {"time": "dez horas"}, {"time": 10},
                     {"date": "2026-02-30", "time": "10:00"}, {"date": "amanhã", "time": "10:00"},
                     {"date": "9999-12-31", "time": "23:00"}, {"in_minutes": 527041}, {"in_minutes": 1.5},
                     {"month_day": 32, "time": "10:00"}):
            self.refused("data ou hora inválida", **args)

    def test_empty_values_are_absent(self):
        args = {"in_minutes": None, "date": "", "weekdays": [], "month_day": "", "time": "10:00"}
        self.assertEqual(self.schedule(**args), at("2026-12-22T13:00:00Z"))

    def test_now_of_any_zone(self):
        utc = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)  # still the 22nd, 22:00, here
        self.assertEqual(self.schedule(now=utc, time="23:00"), at("2026-12-23T02:00:00Z"))

    def test_weekdays(self):
        for days in (["segunda", "quarta"], "segunda e quarta", "segunda-feira, quarta-feira", ["SEG", "Qua"],
                     "segundas e quartas-feiras"):
            self.assertEqual(self.schedule(weekdays=days, time="10:00"), cron("0 10 * * 1,3"), days)
        self.assertEqual(self.schedule(weekdays=["sábado", "domingo"], time="10:00"), cron("0 10 * * 0,6"))
        self.assertEqual(self.schedule(weekdays="Sabados, TERCA", time="10:00"), cron("0 10 * * 2,6"))
        for days in (["feriado"], "todo dia", "dias úteis", "e", [1], 1, "sábado-feira"):
            self.refused("data ou hora inválida", weekdays=days, time="10:00")

    def test_numbers_as_text(self):
        self.assertEqual(self.schedule(in_minutes="120"), at("2026-12-22T14:30:00Z"))
        self.assertEqual(self.schedule(in_minutes=120.0), at("2026-12-22T14:30:00Z"))
        self.assertEqual(self.schedule(month_day="5", time="10:00"), cron("0 10 5 * *"))
        for bad in (True, 0, -1, "0", "-1"):
            self.refused("data ou hora inválida", in_minutes=bad)
            self.refused("data ou hora inválida", month_day=bad, time="10:00")

    def test_has_time(self):
        for key in ("in_minutes", "date", "time", "weekdays", "month_day"):
            self.assertTrue(reminders.has_time({key: "1"}), key)
        self.assertFalse(reminders.has_time({"text": "x", "time": "", "weekdays": [], "date": None}))


class Changes(unittest.TestCase):
    ONCE = at("2026-12-31T13:00:00Z")  # 10:00 here
    WEEKLY = {"kind": "cron", "expr": "5 8 * * 1,5", "tz": "America/Sao_Paulo"}
    OWN = "esse lembrete tem um padrão próprio: a hora nova precisa dos dias"

    def change(self, schedule, **args):
        return reminders.schedule_for_change(args, schedule, NOW)

    def refused(self, reason, schedule, **args):
        with self.assertRaises(ValueError) as raised:
            self.change(schedule, **args)
        self.assertEqual(str(raised.exception), reason, (schedule, args))

    def test_time_of_a_repeating_one_keeps_the_days_and_the_zone(self):
        self.assertEqual(self.change(self.WEEKLY, time="10:30"), cron("30 10 * * 1,5"))
        other = cron("0 9 5 */2 *")
        self.assertEqual(self.change(other, time="07:00"), {**other, "expr": "0 7 5 */2 *"})

    def test_a_repeating_one_of_another_zone_needs_day_and_time(self):
        utc = {"kind": "cron", "expr": "0 9 * * 1", "tz": "UTC"}
        for schedule in (utc, {"kind": "cron", "expr": "0 9 * * 1"}):
            self.refused(self.OWN, schedule, time="10:00")
            for day in ({"date": "2026-12-30"}, {"weekdays": "sexta"}, {"month_day": 5}):
                self.refused("falta a hora", schedule, **day)
            self.assertEqual(self.change(schedule, weekdays="sexta", time="07:00"), cron("0 7 * * 5"))

    def test_time_of_an_own_pattern_needs_the_days(self):
        for schedule in (cron("*/5 * * * *"), cron("0 10,18 * * *"), cron("0 0 10 * * *"),
                         {"kind": "every", "everyMs": 60000}, {}):
            self.refused(self.OWN, schedule, time="10:00")

    def test_time_of_a_one_time_one_keeps_the_local_date(self):
        self.assertEqual(self.change(self.ONCE, time="08:00"), at("2026-12-31T11:00:00Z"))
        late = at("2027-01-01T01:00:00Z")  # still the 31st here
        self.assertEqual(self.change(late, time="20:00"), at("2026-12-31T23:00:00Z"))
        self.refused("esse horário já passou", at("2026-12-22T15:00:00Z"), time="09:00")

    def test_day_alone_keeps_the_hour(self):
        for schedule, hour in ((self.ONCE, (10, 0)), (self.WEEKLY, (8, 5))):
            clock = "%02d:%02d" % hour
            for args in ({"date": "2026-12-30"}, {"weekdays": "sexta"}, {"month_day": 5}):
                self.assertEqual(self.change(schedule, **args),
                                 reminders.schedule_from({**args, "time": clock}, NOW), (schedule, args))
        self.assertEqual(self.change(self.ONCE, weekdays="sexta"), cron("0 10 * * 5"))
        self.assertEqual(self.change(self.WEEKLY, date="2026-12-30"), at("2026-12-30T11:05:00Z"))
        self.refused("esse horário já passou", self.WEEKLY, date="2026-12-22")
        self.refused("falta a hora", cron("*/5 * * * *"), weekdays="sexta")

    def test_in_minutes_as_in_create(self):
        self.assertEqual(self.change(self.WEEKLY, in_minutes=120), at("2026-12-22T14:30:00Z"))
        self.refused("mais de um jeito de dizer o dia", self.ONCE, in_minutes=5, time="10:00")
        self.refused("mais de um jeito de dizer o dia", self.ONCE, date="2026-12-30", weekdays="sexta")

    def test_day_and_time_change_the_kind(self):
        self.assertEqual(self.change(self.WEEKLY, date="2026-12-30", time="10:00"), at("2026-12-30T13:00:00Z"))
        self.assertEqual(self.change(self.ONCE, weekdays="sexta", time="07:00"), cron("0 7 * * 5"))
        self.assertEqual(self.change(self.ONCE, month_day=5, time="07:00"), cron("0 7 5 * *"))

    def test_other_iso_forms_of_at(self):
        for moment in ("2026-12-31T13:00:00.000Z", "2026-12-31T10:00:00-03:00", "2026-12-31T13:00:00+00:00"):
            self.assertEqual(self.change(at(moment), time="08:00"), at("2026-12-31T11:00:00Z"), moment)

    def test_odd_at(self):
        for moment in ("soon", "", 5, None, ["x"], "0001-01-01T00:00:00+12:00"):
            self.refused("data ou hora inválida", at(moment), time="08:00")
            self.refused("falta a hora", at(moment), weekdays="sexta")


class Jobs(unittest.TestCase):
    def test_job_shape(self):
        for schedule, sid, url in (
                (at("2026-12-22T14:30:00Z"), SID, "http://127.0.0.1:7860/reminder?satellite=sat-0a1b2c"),
                (cron("0 10 * * *"), None, "http://127.0.0.1:7860/reminder")):
            expected = {"name": "x" * 60, "enabled": True, "agentId": "friday", "sessionTarget": "isolated",
                        "wakeMode": "now", "schedule": schedule,
                        "payload": {"kind": "command", "argv": ["printf", "%s", "x" * 70]},
                        "delivery": {"mode": "announce", "channel": "telegram", "to": "123",
                                     "completionDestination": {"mode": "webhook", "to": url}}}
            if schedule["kind"] == "at":
                expected["deleteAfterRun"] = True
            self.assertEqual(reminders.build_job("x" * 70, schedule, "123", sid), expected)

    def test_text_is_never_a_shell(self):
        def argv(text):
            return reminders.build_job(text, cron("0 10 * * *"), "123", None)["payload"]["argv"]

        said = 'diga "oi"; $HOME `id` 100% ção'
        self.assertEqual(argv(said), ["printf", "%s", said])
        self.assertEqual(argv(" uma\r\nduas\ttrês\u2028quatro\n")[2], "uma duas três quatro")
        self.assertEqual(argv("x" * 300)[2], "x" * 300)
        for bad in ("", "  \n ", "x" * 301):
            with self.assertRaisesRegex(ValueError, "^o texto do lembrete está vazio ou passa de 300 caracteres$"):
                argv(bad)

    def test_same_webhook_as_the_brain_skill(self):
        self.assertEqual(reminders.WEBHOOK_URL, skill.WEBHOOK_URL)
        self.assertEqual(reminders.TIMEZONE, skill.TIMEZONE)
        self.assertEqual(reminders.webhook(SID), skill._webhook(SID))
        self.assertEqual(reminders.webhook(None), skill._webhook("telegram"))

    def test_is_reminder(self):
        job = reminders.build_job("ração", cron("0 10 * * *"), "123", SID)
        self.assertTrue(reminders.is_reminder(job))
        self.assertFalse(reminders.is_reminder({**job, "enabled": False}))
        self.assertFalse(reminders.is_reminder({"enabled": True}))
        other = {"completionDestination": {"mode": "webhook", "to": "http://127.0.0.1:7860/other?x=/reminder"}}
        self.assertFalse(reminders.is_reminder({**job, "delivery": other}))

    def test_text_of_and_with_text(self):
        command = reminders.build_job("comprar\nração", cron("0 10 * * *"), "123", None)
        self.assertEqual(reminders.text_of(command), "comprar ração")
        self.assertEqual(reminders.with_text(command, "dar\nbanho"),
                         {"kind": "command", "argv": ["printf", "%s", "dar banho"]})

        brain = agent_job(skill.PREAMBLE + "\n\ncomprar ração\n\ne areia")
        self.assertEqual(reminders.text_of(brain), "comprar ração\n\ne areia")
        self.assertEqual(reminders.with_text(brain, "dar banho"),
                         {**brain["payload"], "message": skill.PREAMBLE + "\n\ndar banho"})

        bare = agent_job("comprar ração")
        self.assertEqual(reminders.text_of(bare), "comprar ração")
        self.assertEqual(reminders.with_text(bare, "dar banho"), {**bare["payload"], "message": "dar banho"})

        event = {"name": "ração", "payload": {"kind": "systemEvent", "text": "outra coisa"}}
        self.assertEqual(reminders.text_of(event), "ração")
        for job, text in ((event, "dar banho"), (command, ""), (brain, "x" * 301)):
            with self.assertRaises(ValueError):
                reminders.with_text(job, text)

    def test_odd_jobs_never_raise(self):
        hook = {"completionDestination": {"mode": "webhook", "to": "http://127.0.0.1:7860/reminder"}}
        for job in (None, [], "job", 5, {}, {"delivery": "x"}, {"delivery": [1]}, {"payload": "x"},
                    {"enabled": True, "delivery": {"completionDestination": "x"}},
                    {"enabled": True, "delivery": {"completionDestination": {"to": 5}}},
                    {"name": 5, "payload": ["x"]}, {"payload": {"kind": "command", "argv": []}},
                    {"payload": {"kind": "command", "argv": [1, 2]}},
                    {"payload": {"kind": "command", "argv": "printf"}},
                    {"payload": {"kind": "command", "argv": {"a": 1}}},
                    {"payload": {"kind": "agentTurn", "message": 5}},
                    {"payload": {"kind": ["command"]}}):
            self.assertIs(reminders.is_reminder(job), False, job)
            self.assertEqual(reminders.text_of(job), "", job)
        odd = {"enabled": True, "delivery": hook, "name": "ração", "payload": {"kind": "command", "argv": [1]}}
        self.assertTrue(reminders.is_reminder(odd))
        self.assertEqual(reminders.text_of(odd), "ração")

    def test_text_that_is_not_a_string(self):
        for bad in (None, 5, ["x"], {"a": 1}):
            with self.assertRaisesRegex(ValueError, "^o texto do lembrete está vazio ou passa de 300 caracteres$"):
                reminders.build_job(bad, cron("0 10 * * *"), "123", None)

    def test_command_with_another_program_is_not_edited_in_place(self):
        job = {"payload": {"kind": "command", "argv": ["sh", "-c", "echo oi"]}}
        self.assertEqual(reminders.with_text(job, "$(id)")["argv"], ["printf", "%s", "$(id)"])


class Words(unittest.TestCase):
    def test_when_text(self):
        self.assertEqual(reminders.when_text(ms(2026, 12, 23, 9, 30)), "quarta-feira, 23 de dezembro, às 09:30")
        self.assertEqual(reminders.when_text(ms(2027, 3, 1, 0, 5)), "segunda-feira, 1 de março, às 00:05")

    def test_repeats_text(self):
        for expr, words in (
                ("0 10 * * 1,3", "toda segunda-feira e quarta-feira"),
                ("0 10 * * 1,3,5", "toda segunda-feira, quarta-feira e sexta-feira"),
                ("0 10 * * 0,6", "todo domingo e sábado"),
                ("0 10 * * *", "todo dia"),
                ("0 10 * * 0,1,2,3,4,5,6", "todo dia"),
                ("0 10 * * 1,2,3,4,5", "de segunda-feira a sexta-feira"),
                ("0 10 * * 1-5", "de segunda-feira a sexta-feira"),
                ("0 10 5 * *", "todo dia 5 do mês"),
                ("*/5 * * * *", "num padrão próprio"),
                ("0 10 5 1 *", "num padrão próprio"),
                ("0 10 5 * 1", "num padrão próprio"),
                ("0 10 * * 1-3", "num padrão próprio"),
                ("0 0 10 * * *", "num padrão próprio")):
            self.assertEqual(reminders.repeats_text(cron(expr)), words, expr)
        self.assertEqual(reminders.repeats_text({"kind": "every", "everyMs": 60000}), "num padrão próprio")
        self.assertIsNone(reminders.repeats_text(at("2026-12-22T14:30:00Z")))


if __name__ == "__main__":
    unittest.main()
