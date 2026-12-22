"""Reminders by voice: the calls to the scheduler and the four operations. Never the real scheduler.
cd voice_gateway && python3 -m unittest -q test_reminders_client"""
import asyncio
import copy
import inspect
import json
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import reminders
import reminders_client
import rooms
from reminders_client import Scheduler, SchedulerError

NOW = datetime(2026, 12, 22, 9, 30, tzinfo=ZoneInfo("America/Sao_Paulo"))  # a Tuesday
ROOM, FAR = "sat-0a1b2c", "sat-3d4e5f"
SATELLITES = {ROOM: {"comodo": "Quarto"}, FAR: {"comodo": "Sala de estar"}}
NO_ANSWER = "sem resposta: não se sabe se mudou"
REFUSED = "o agendamento foi recusado: nada mudou"
UNREADABLE = "não foi possível ler os lembretes agora"


def ms(*moment) -> int:
    return int(datetime(*moment, tzinfo=ZoneInfo("America/Sao_Paulo")).timestamp() * 1000)


def answering(code=0, out=b"{}"):
    calls = []

    async def run(argv):
        calls.append(argv)
        return code, out

    return run, calls


class Annotations(unittest.TestCase):
    def test_no_annotation_needs_a_builtin_that_a_method_hides(self):
        # Python 3.11 reads annotations while the class is built, so after `def list` the name `list` is the method.
        # 3.14 reads them only when asked: ask for each one.
        for module in (reminders, reminders_client, rooms):
            for _, owner in inspect.getmembers(module, inspect.isclass):
                if owner.__module__ != module.__name__:
                    continue
                for value in vars(owner).values():
                    if inspect.isfunction(value):
                        value.__annotations__


class Client(unittest.IsolatedAsyncioTestCase):
    async def kind(self, coro) -> str:
        with self.assertRaises(SchedulerError) as raised:
            await coro
        return raised.exception.kind

    async def test_argv_of_the_four_methods(self):
        for call, method, params, out in (
                (lambda s: s.list(), "cron.list", {}, {"jobs": []}),
                (lambda s: s.add({"name": "ração"}), "cron.add", {"name": "ração"}, {"id": "a1"}),
                (lambda s: s.update("a1", {"name": "x"}), "cron.update", {"id": "a1", "patch": {"name": "x"}},
                 {"id": "a1"}),
                (lambda s: s.remove("a1"), "cron.remove", {"id": "a1"}, {"ok": True, "removed": True})):
            run, calls = answering(out=json.dumps(out).encode())
            await call(Scheduler(run))
            self.assertEqual(len(calls), 1)
            argv = calls[0]
            self.assertEqual(argv[:5] + argv[6:], ["openclaw", "gateway", "call", method, "--params", "--json"])
            self.assertEqual(json.loads(argv[5]), params)

    async def test_answers(self):
        run, _ = answering(out=b'{"jobs": [{"id": "a1"}]}')
        self.assertEqual(await Scheduler(run).list(), [{"id": "a1"}])
        run, _ = answering(out=b'{"job": {"id": "a1"}}')
        self.assertEqual(await Scheduler(run).add({}), {"job": {"id": "a1"}})

    async def test_log_lines_around_the_answer(self):
        out = ('[gateway] connected {x}\n{"level": "info"}\n{\n  "jobs": [\n    {\n      "id": "a1"\n    }\n  ]\n}\n'
               'done\n')
        run, _ = answering(out=out)
        self.assertEqual(await Scheduler(run).list(), [{"id": "a1"}])

    async def test_only_the_json_of_a_refusal_is_refused(self):
        refusal = b'{"ok": false, "error": {"type": "gateway_request_error", "code": "INVALID_REQUEST"}}'
        run, _ = answering(code=1, out=b"[gateway] x\n" + refusal)
        self.assertEqual(await self.kind(Scheduler(run).add({})), "refused")
        self.assertEqual(await self.kind(Scheduler(run).list()), "refused")
        for out in (b"", b"error", b'{"id": "a1"}', b'{"ok": false}', b'{"ok": false, "error": "x"}',
                    b'{"ok": false, "error": {"type": "transport_error"}}',
                    b'{"error": {"type": "gateway_request_error"}}'):
            run, _ = answering(code=1, out=out)
            self.assertEqual(await self.kind(Scheduler(run).add({})), "unknown", out)

    def pages(self, *answers):
        asked = []

        async def run(argv):
            asked.append(json.loads(argv[5]))
            return 0, json.dumps(answers[min(len(asked), len(answers)) - 1])

        return Scheduler(run), asked

    async def test_list_reads_all_pages(self):
        scheduler, asked = self.pages({"jobs": [{"id": "a"}], "hasMore": True, "nextOffset": 1},
                                      {"jobs": [{"id": "b"}], "hasMore": True, "nextOffset": 2},
                                      {"jobs": [{"id": "c"}], "hasMore": False, "nextOffset": None})
        self.assertEqual(await scheduler.list(), [{"id": "a"}, {"id": "b"}, {"id": "c"}])
        self.assertEqual(asked, [{}, {"offset": 1}, {"offset": 2}])

    async def test_list_stops_when_the_offset_does_not_advance(self):
        for extra, calls in (({"hasMore": True, "nextOffset": 0}, 1), ({"hasMore": True, "nextOffset": None}, 1),
                             ({"hasMore": True, "nextOffset": "1"}, 1), ({"hasMore": False, "nextOffset": 1}, 1),
                             ({"hasMore": True, "nextOffset": 1}, 2), ({}, 1)):
            scheduler, asked = self.pages({"jobs": [], **extra})
            await scheduler.list()
            self.assertEqual(len(asked), calls, extra)

    async def test_list_reads_at_most_10_pages(self):
        scheduler, asked = self.pages(*[{"jobs": [{"id": str(n)}], "hasMore": True, "nextOffset": n + 1}
                                        for n in range(20)])
        self.assertEqual(len(await scheduler.list()), 10)
        self.assertEqual(len(asked), 10)

    async def test_list_has_a_limit_for_all_pages_together(self):
        asked = []

        async def run(argv):
            asked.append(json.loads(argv[5]))
            await asyncio.sleep(0.05)  # each page well inside the limit of one call
            return 0, json.dumps({"jobs": [], "hasMore": True, "nextOffset": len(asked)})

        scheduler = Scheduler(run, timeout_s=1.0, list_timeout_s=0.12)
        self.assertEqual(await self.kind(scheduler.list()), "unknown")
        self.assertLess(len(asked), 5)

    def test_default_limit_of_a_list(self):
        self.assertEqual(Scheduler()._list_timeout_s, 15.0)

    async def test_list_with_a_broken_page_is_unknown(self):
        scheduler, _ = self.pages({"jobs": [], "hasMore": True, "nextOffset": 1}, {"ok": True})
        self.assertEqual(await self.kind(scheduler.list()), "unknown")

    async def test_broken_or_unexpected_answer_is_unknown(self):
        for out in (b"", b"ok", b'{"jobs": [', b'{\n  "id": "a1",\n', b"\xff\xfe", b"[]", b"{}", b'{"id": 5}',
                    b'{"job": "a1"}', b'{"jobs": {}}', b'{"jobs": [1]}'):
            run, _ = answering(out=out)
            scheduler = Scheduler(run)
            for call in (scheduler.list(), scheduler.add({}), scheduler.update("a1", {}), scheduler.remove("a1")):
                self.assertEqual(await self.kind(call), "unknown", out)

    async def test_remove_that_removed_nothing_is_refused(self):
        run, _ = answering(out=b'{"ok": true, "removed": false}')
        self.assertEqual(await self.kind(Scheduler(run).remove("a1")), "refused")

    async def test_error_text_has_no_data(self):
        for code, out in ((1, b"segredo da saida"), (0, b'{"segredo": ')):
            run, _ = answering(code, out)
            with self.assertRaises(SchedulerError) as raised:
                await Scheduler(run).add({"name": "segredo do texto"})
            self.assertNotIn("segredo", str(raised.exception) + repr(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__context__ is None or raised.exception.__suppress_context__)

    async def test_program_that_cannot_start_is_unknown(self):
        scheduler = Scheduler(lambda argv: reminders_client.run_command(["/nonexistent/openclaw"]))
        self.assertEqual(await self.kind(scheduler.list()), "unknown")

    async def test_default_runner_gives_code_and_output(self):
        self.assertEqual(await reminders_client.run_command(["sh", "-c", "cat; echo oi; echo no >&2; exit 3"]),
                         (3, b"oi\n"))

    def recording(self):
        started = []
        real = asyncio.create_subprocess_exec

        async def spy(*argv, **kwargs):
            started.append(await real(*argv, **kwargs))
            return started[-1]

        patch = mock.patch.object(asyncio, "create_subprocess_exec", spy)
        patch.start()
        self.addCleanup(patch.stop)
        return started

    async def test_timeout_kills_the_process_and_its_children(self):
        started = self.recording()
        # the second command keeps the shell alive, so `sleep` is a child that also holds the pipe
        scheduler = Scheduler(lambda argv: reminders_client.run_command(["sh", "-c", "sleep 5; true"]), 0.2)
        began = asyncio.get_running_loop().time()
        self.assertEqual(await self.kind(scheduler.add({})), "unknown")
        self.assertLess(asyncio.get_running_loop().time() - began, 2)
        self.assertEqual(started[0].returncode, -9)

    async def test_cancel_kills_the_process(self):
        started = self.recording()
        task = asyncio.create_task(reminders_client.run_command(["sleep", "5"]))
        while not started:
            await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(started[0].returncode, -9)


class FakeScheduler:
    def __init__(self, *jobs):
        self.jobs, self.calls, self.fail, self.next_ms = list(jobs), [], {}, ms(2026, 12, 23, 9, 30)

    def _call(self, method, *args):
        self.calls.append((method, *args))
        if method in self.fail:
            raise self.fail[method]

    async def list(self):
        self._call("list")
        return copy.deepcopy(self.jobs)

    async def add(self, job):
        self._call("add", job)
        made = {**job, "id": "abcdef01-2222", "state": {"nextRunAtMs": self.next_ms}}
        self.jobs.append(made)
        return copy.deepcopy(made)

    async def update(self, job_id, patch):
        self._call("update", job_id, patch)
        job = next(job for job in self.jobs if job["id"] == job_id)
        for key, value in patch.items():
            job[key] = {**job[key], **value} if key == "delivery" else value
        job["state"] = {"nextRunAtMs": self.next_ms}
        return {"job": copy.deepcopy(job)}

    async def remove(self, job_id):
        self._call("remove", job_id)
        self.jobs = [job for job in self.jobs if job["id"] != job_id]


def job(number: int, text: str, day: int | None = 23, sid=ROOM, schedule=None) -> dict:
    schedule = schedule or {"kind": "at", "at": "2026-12-23T12:00:00Z"}
    made = {**reminders.build_job(text, schedule, "123", sid), "id": f"{number:08d}-aaaa-bbbb", "state": {}}
    if day:
        made["state"] = {"nextRunAtMs": ms(2026, 12, day, 10, 0)}
    return made


class Operations(unittest.IsolatedAsyncioTestCase):
    def make(self, *jobs, own=ROOM):
        self.scheduler = FakeScheduler(*jobs)
        self.reminders = reminders.Reminders(self.scheduler, "123", lambda: SATELLITES, own, now=lambda: NOW)
        return self.reminders

    def writes(self):
        return [call for call in self.scheduler.calls if call[0] != "list"]

    async def refused(self, reason, tool, args):
        self.assertEqual(await self.reminders.run(tool, args), {"ok": False, "reason": reason}, args)

    async def test_create_says_what_the_scheduler_accepted(self):
        self.make()
        result = await self.reminders.run("create_reminder", {"text": "comprar ração", "time": "09:00"})
        self.assertEqual(result, {"ok": True, "reminder": {
            "id": "abcdef01", "text": "comprar ração", "when": "quarta-feira, 23 de dezembro, às 09:30",
            "room": "Quarto"}})
        self.assertEqual(self.writes(), [("add", reminders.build_job(
            "comprar ração", {"kind": "at", "at": "2026-12-23T12:00:00Z"}, "123", ROOM))])

    async def test_create_repeating(self):
        self.make()
        result = await self.reminders.run("create_reminder",
                                          {"text": "lixo", "weekdays": "segunda", "time": "20:00"})
        self.assertEqual(result["reminder"]["repeats"], "toda segunda-feira")

    async def test_next_run_in_other_places(self):
        said = "quarta-feira, 23 de dezembro, às 09:30"
        next_ms = ms(2026, 12, 23, 9, 30)
        base = {"id": "abcdef01-2222", "payload": {"kind": "command", "argv": ["x"]}}
        for answer, when in (({**base, "nextRunAtMs": next_ms}, said),
                             ({"job": {**base, "state": {"nextRunAtMs": next_ms}}}, said),
                             ({"job": {**base, "nextRunAtMs": next_ms}}, said),
                             (base, None), ({**base, "state": "x"}, None),
                             ({**base, "nextRunAtMs": "soon"}, None), ({**base, "nextRunAtMs": 10 ** 30}, None)):
            self.make()

            async def add(_, answer=answer):
                return answer

            self.scheduler.add = add
            result = await self.reminders.run("create_reminder", {"text": "x", "time": "10:00"})
            self.assertTrue(result["ok"], answer)
            self.assertEqual(result["reminder"].get("when"), when, answer)

    async def test_create_in_another_room(self):
        self.make()
        result = await self.reminders.run("create_reminder", {"text": "x", "time": "10:00", "room": "na sala"})
        self.assertEqual(result["reminder"]["room"], "Sala de estar")
        self.assertEqual(self.writes()[0][1]["delivery"]["completionDestination"]["to"], reminders.webhook(FAR))

    async def test_create_with_unknown_room_makes_nothing(self):
        self.make()
        result = await self.reminders.run("create_reminder", {"text": "x", "time": "10:00", "room": "garagem"})
        self.assertEqual(result, {"ok": False, "reason": "nenhum cômodo com esse nome",
                                  "rooms": ["Quarto", "Sala de estar"]})
        self.assertEqual(self.scheduler.calls, [])

    async def test_two_rooms_match(self):
        self.scheduler = FakeScheduler()
        rooms = {"a": {"comodo": "quarto azul"}, "b": {"comodo": "quarto verde"}}
        made = reminders.Reminders(self.scheduler, "123", lambda: rooms, None, now=lambda: NOW)
        result = await made.run("create_reminder", {"text": "x", "time": "10:00", "room": "quarto"})
        self.assertEqual(result, {"ok": False, "reason": "mais de um cômodo combina",
                                  "rooms": ["quarto azul", "quarto verde"]})

    async def test_create_from_the_page(self):
        self.make(own=None)
        result = await self.reminders.run("create_reminder", {"text": "x", "time": "10:00"})
        self.assertNotIn("room", result["reminder"])
        self.assertEqual(self.writes()[0][1]["delivery"]["completionDestination"]["to"], reminders.WEBHOOK_URL)

    async def test_create_refuses_before_the_scheduler(self):
        self.make()
        await self.refused("falta a hora", "create_reminder", {"text": "x"})
        await self.refused("esse horário já passou", "create_reminder",
                           {"text": "x", "date": "2026-12-21", "time": "10:00"})
        await self.refused("o texto do lembrete está vazio ou passa de 300 caracteres", "create_reminder",
                           {"time": "10:00"})
        self.assertEqual(self.scheduler.calls, [])

    async def test_create_no_answer_is_not_known(self):
        for failure, reason in ((SchedulerError("unknown"), NO_ANSWER), (SchedulerError("refused"), REFUSED)):
            self.make()
            self.scheduler.fail["add"] = failure
            await self.refused(reason, "create_reminder", {"text": "x", "time": "10:00"})

    async def test_list_order_parts_and_filter(self):
        other = {"id": "99999999-x", "enabled": True, "name": "sonho", "payload": {"kind": "agentTurn"}}
        texts = ["Comprar ração", "b", "c", "d", "e", "f", "g"]
        jobs = [job(n, text, day=31 - n) for n, text in enumerate(texts)]
        self.make(other, *jobs, job(7, "sem data", day=None))
        first = await self.reminders.run("list_reminders", {})
        self.assertEqual((first["ok"], first["total"], first["remaining"]), (True, 8, 3))
        self.assertEqual([r["text"] for r in first["reminders"]], ["g", "f", "e", "d", "c"])
        rest = await self.reminders.run("list_reminders", {"more": True})
        self.assertEqual([r["text"] for r in rest["reminders"]], ["b", "Comprar ração", "sem data"])
        self.assertEqual((rest["total"], rest["remaining"]), (8, 0))
        self.assertNotIn("when", rest["reminders"][-1])
        self.assertEqual((await self.reminders.run("list_reminders", {"more": True}))["reminders"], [])
        again = await self.reminders.run("list_reminders", {})
        self.assertEqual(again["reminders"], first["reminders"])
        found = await self.reminders.run("list_reminders", {"about": "a ração"})
        self.assertEqual((found["total"], found["remaining"]), (1, 0))
        self.assertEqual(found["reminders"][0]["text"], "Comprar ração")

    async def test_list_cannot_be_read(self):
        for failure in (SchedulerError("unknown"), SchedulerError("refused")):
            for tool, args in (("list_reminders", {}), ("cancel_reminder", {"which": "x"}),
                               ("change_reminder", {"which": "x", "time": "10:00"})):
                self.make()
                self.scheduler.fail["list"] = failure
                with self.assertNoLogs():
                    await self.refused(UNREADABLE, tool, args)
                self.assertEqual(self.writes(), [])

    async def test_list_broken_in_an_unexpected_way_logs_the_type_only(self):
        for tool, args in (("list_reminders", {}), ("cancel_reminder", {"which": "x"})):
            self.make()
            self.scheduler.fail["list"] = RuntimeError("segredo")
            with self.assertLogs(level="WARNING") as logs:
                await self.refused(UNREADABLE, tool, args)
            self.assertIn("RuntimeError", "".join(logs.output))
            self.assertNotIn("segredo", "".join(logs.output))

    async def test_find_by_id_and_by_words(self):
        for which in ("00000002", "00000002-AAAA", "areia do gato", "Areia"):
            self.make(job(1, "comprar ração"), job(2, "comprar areia do gato"))
            result = await self.reminders.run("cancel_reminder", {"which": which})
            self.assertEqual(result["cancelled"], {
                "id": "00000002", "text": "comprar areia do gato",
                "when": "quarta-feira, 23 de dezembro, às 10:00", "room": "Quarto"}, which)
            self.assertEqual(self.writes(), [("remove", "00000002-aaaa-bbbb")])

    async def test_an_equal_text_wins(self):
        self.make(job(1, "comprar ração do gato"), job(2, "Comprar a ração"))
        result = await self.reminders.run("cancel_reminder", {"which": "comprar ração"})
        self.assertEqual(result["cancelled"]["id"], "00000002")

    async def test_two_matches_cancel_nothing(self):
        self.make(*[job(n, f"ração {n}", day=30 - n) for n in range(7)])
        for tool, args in (("cancel_reminder", {"which": "ração"}),
                           ("change_reminder", {"which": "ração", "time": "10:00"})):
            result = await self.reminders.run(tool, args)
            self.assertEqual((result["ok"], result["reason"], result["total"]),
                             (False, "mais de um lembrete combina", 7))
            self.assertEqual([r["text"] for r in result["candidates"]],
                             ["ração 6", "ração 5", "ração 4", "ração 3", "ração 2"])
        self.assertEqual(self.writes(), [])

    async def test_no_match(self):
        for which in ("banho", "0000000", "99999999", "", None, "de"):
            self.make(job(1, "comprar ração"))
            await self.refused("nenhum lembrete combina", "cancel_reminder", {"which": which})
            self.assertEqual(self.writes(), [])

    async def test_change_text_only(self):
        self.make(job(1, "comprar ração"))
        text = "comprar areia " + "x" * 60
        result = await self.reminders.run("change_reminder", {"which": "ração", "text": text})
        self.assertEqual(result["reminder"]["text"], text)
        self.assertEqual(self.writes(), [("update", "00000001-aaaa-bbbb", {
            "payload": {"kind": "command", "argv": ["printf", "%s", text]}, "name": text[:60]})])

    async def test_change_time_only(self):
        self.make(job(1, "ração"))
        result = await self.reminders.run("change_reminder", {"which": "ração", "weekdays": "sexta", "time": "10:00"})
        self.assertEqual(result["reminder"]["repeats"], "toda sexta-feira")
        self.assertEqual(result["reminder"]["when"], "quarta-feira, 23 de dezembro, às 09:30")
        self.assertEqual(self.writes()[0][2], {
            "schedule": {"kind": "cron", "expr": "0 10 * * 5", "tz": "America/Sao_Paulo"}, "deleteAfterRun": False})
        await self.reminders.run("change_reminder", {"which": "ração", "time": "11:00"})
        self.assertEqual(self.writes()[1][2], {
            "schedule": {"kind": "cron", "expr": "0 11 * * 5", "tz": "America/Sao_Paulo"}, "deleteAfterRun": False})
        await self.reminders.run("change_reminder", {"which": "ração", "date": "2026-12-22", "time": "10:00"})
        self.assertEqual(self.writes()[2][2], {
            "schedule": {"kind": "at", "at": "2026-12-22T13:00:00Z"}, "deleteAfterRun": True})

    async def test_change_day_only_keeps_the_hour(self):
        self.make(job(1, "ração", schedule={"kind": "at", "at": "2026-12-23T12:00:00.000Z"}))
        result = await self.reminders.run("change_reminder", {"which": "ração", "date": "2026-12-30"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.writes()[0][2]["schedule"], {"kind": "at", "at": "2026-12-30T12:00:00Z"})

    async def test_change_with_an_odd_at_writes_nothing(self):
        self.make(job(1, "ração", schedule={"kind": "at", "at": "soon"}))
        await self.refused("data ou hora inválida", "change_reminder", {"which": "ração", "time": "10:00"})
        await self.refused("falta a hora", "change_reminder", {"which": "ração", "weekdays": "sexta"})
        self.assertEqual(self.writes(), [])

    async def test_change_room_only(self):
        self.make(job(1, "ração"))
        result = await self.reminders.run("change_reminder", {"which": "ração", "room": "sala"})
        self.assertEqual(result["reminder"]["room"], "Sala de estar")
        self.assertEqual(self.writes()[0][2], {"delivery": {"completionDestination": {
            "mode": "webhook", "to": reminders.webhook(FAR)}}})

    async def test_change_nothing(self):
        self.make(job(1, "ração"))
        for args in ({"which": "ração"}, {"which": "ração", "text": "", "time": "", "room": " ", "weekdays": []}):
            await self.refused("nada para mudar foi informado", "change_reminder", args)
        self.assertEqual(self.scheduler.calls, [])

    async def test_change_refuses_before_the_write(self):
        self.make(job(1, "ração"), {**job(2, "evento"), "payload": {"kind": "systemEvent", "text": "e"},
                                    "name": "evento"})
        await self.refused("data ou hora inválida", "change_reminder", {"which": "ração", "time": "25:00"})
        await self.refused("o texto do lembrete está vazio ou passa de 300 caracteres", "change_reminder",
                           {"which": "ração", "text": 5})
        await self.refused("o texto deste lembrete não pode ser trocado", "change_reminder",
                           {"which": "evento", "text": "outro"})
        result = await self.reminders.run("change_reminder", {"which": "ração", "room": "garagem"})
        self.assertEqual(result["reason"], "nenhum cômodo com esse nome")
        self.assertEqual(self.writes(), [])

    async def test_write_with_no_answer(self):
        for method, tool, args in (("update", "change_reminder", {"which": "ração", "room": "sala"}),
                                   ("remove", "cancel_reminder", {"which": "ração"})):
            for failure, reason in ((SchedulerError("unknown"), NO_ANSWER), (SchedulerError("refused"), REFUSED)):
                self.make(job(1, "ração"))
                self.scheduler.fail[method] = failure
                await self.refused(reason, tool, args)

    async def test_run_never_raises(self):
        for tool in reminders.TOOLS:
            for args in (None, [], {"text": 5}, {"which": 5, "about": 5, "room": 5, "time": 5, "more": "x"}):
                self.make(job(1, "ração"))
                result = await self.reminders.run(tool, args)
                self.assertIn(result["ok"], (True, False), (tool, args))
                self.assertEqual(self.writes(), [])
        self.make()
        await self.refused(REFUSED, "drop_reminders", {})

    async def test_unexpected_error_is_not_known_and_logs_no_data(self):
        self.make()
        self.scheduler.fail["add"] = RuntimeError("segredo")
        with self.assertLogs(level="WARNING") as logs:
            await self.refused(NO_ANSWER, "create_reminder", {"text": "segredo", "time": "10:00"})
        self.assertNotIn("segredo", "".join(logs.output))

    async def test_cancel_of_the_call_passes(self):
        self.make()
        self.scheduler.fail["add"] = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.reminders.run("create_reminder", {"text": "x", "time": "10:00"})

    async def test_one_call_after_the_other(self):
        self.make(job(1, "ração"))
        release = asyncio.Event()
        remove = self.scheduler.remove

        async def slow(job_id):
            await release.wait()
            await remove(job_id)

        self.scheduler.remove = slow
        first = asyncio.create_task(self.reminders.run("cancel_reminder", {"which": "ração"}))
        second = asyncio.create_task(self.reminders.run("cancel_reminder", {"which": "ração"}))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.scheduler.calls), 1)
        release.set()
        self.assertTrue((await first)["ok"])
        self.assertEqual(await second, {"ok": False, "reason": "nenhum lembrete combina"})


if __name__ == "__main__":
    unittest.main()
