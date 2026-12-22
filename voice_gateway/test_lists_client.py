import asyncio
import json
import sys
import traceback
import types
import unittest
from unittest import mock

from lists import HouseList, Item
from lists_client import LISTS_TEMPLATE, ListsClient, ListsError

TOKEN = "secret-token-123"
BASE = "http://ha.invalid:8123"


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    async def __call__(self, method, path, body):
        self.calls.append((method, path, body))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def rows(*names):
    return 200, json.dumps([{"id": f"todo.{n.lower()}" if n else "todo.x", "name": n, "default": False}
                            for n in names])


class ClientCase(unittest.IsolatedAsyncioTestCase):
    def client(self, *answers, sleep_takes=0):
        self.fake = Fake(*answers)
        self.slept = []
        self.now = 100.0

        async def sleep(seconds):
            self.slept.append(seconds)
            self.now += sleep_takes

        return ListsClient(BASE, TOKEN, request=self.fake, sleep=sleep, clock=lambda: self.now)

    async def fails(self, coro, kind):
        with self.assertRaises(ListsError) as ctx:
            await coro
        self.assertEqual(ctx.exception.kind, kind)
        return ctx.exception


class ReadTests(ClientCase):
    async def test_lists_reads_both_integrations(self):
        answer = json.dumps([{"id": "todo.shopping_list", "name": "Shopping", "default": True},
                             {"id": "todo.garden", "name": "Garden", "default": False},
                             {"id": "todo.broken", "name": None, "default": False}])
        client = self.client((200, answer))
        self.assertEqual(await client.lists(), [HouseList("todo.shopping_list", "Shopping", True),
                                                HouseList("todo.garden", "Garden", False)])
        self.assertEqual(self.fake.calls, [("POST", "/api/template", {"template": LISTS_TEMPLATE})])
        self.assertNotIn("alexa", LISTS_TEMPLATE)

    async def test_items_keep_order_and_status(self):
        found = [{"uid": "2", "summary": "soap", "status": "needs_action"},
                 {"uid": "1", "summary": "rice", "status": "completed"}]
        client = self.client((200, {"service_response": {"todo.a": {"items": found}}}))
        self.assertEqual(await client.items("todo.a"), [Item("2", "soap", False), Item("1", "rice", True)])
        self.assertEqual(self.fake.calls, [("POST", "/api/services/todo/get_items?return_response",
                                            {"entity_id": "todo.a", "status": ["needs_action", "completed"]})])

    async def test_malformed_read_is_unknown(self):
        for data in ("not json", "{}", "[1]", None):
            await self.fails(self.client((200, data)).lists(), "unknown")
        for data in ("text", {}, {"service_response": {"todo.a": {"items": [{}]}}}):
            await self.fails(self.client((200, data)).items("todo.a"), "unknown")


class WriteTests(ClientCase):
    async def test_writes_send_the_uid(self):
        client = self.client((200, []), (200, []), (200, []), (200, []))
        await client.set_done("todo.a", "u1", True)
        await client.set_done("todo.a", "u1", False)
        await client.remove("todo.a", "u1")
        await client.add("todo.a", "soap")
        self.assertEqual(self.fake.calls, [
            ("POST", "/api/services/todo/update_item",
             {"entity_id": "todo.a", "item": "u1", "status": "completed"}),
            ("POST", "/api/services/todo/update_item",
             {"entity_id": "todo.a", "item": "u1", "status": "needs_action"}),
            ("POST", "/api/services/todo/remove_item", {"entity_id": "todo.a", "item": ["u1"]}),
            ("POST", "/api/services/todo/add_item", {"entity_id": "todo.a", "item": "soap"}),
        ])


class ErrorTests(ClientCase):
    async def test_http_error_is_refused(self):
        for status in (400, 401, 404, 500, 501, 505):
            await self.fails(self.client((status, None)).add("todo.a", "soap"), "refused")
            await self.fails(self.client((status, None)).lists(), "refused")

    async def test_gateway_error_is_unknown(self):
        for status in (502, 503, 504):
            await self.fails(self.client((status, None)).add("todo.a", "soap"), "unknown")
            await self.fails(self.client((status, None)).lists(), "unknown")

    async def test_no_answer_is_unknown(self):
        for error in (asyncio.TimeoutError(), OSError("down")):
            await self.fails(self.client(error).add("todo.a", "soap"), "unknown")
            await self.fails(self.client(error).items("todo.a"), "unknown")

    async def test_cancel_passes_through(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.client(asyncio.CancelledError()).add("todo.a", "soap")

    async def test_the_error_text_has_no_token(self):
        for answer in (OSError(f"Bearer {TOKEN}"), (401, f"bad {TOKEN}"), (200, TOKEN)):
            with self.assertNoLogs():
                with self.assertRaises(ListsError) as ctx:
                    await self.client(answer).lists()
            error = ctx.exception
            self.assertNotIn(TOKEN, "".join(traceback.format_exception(error)) + repr(error))


FORM = (200, {"type": "form", "flow_id": "f1"})
CREATED = (200, {"type": "create_entry"})
FLOW = "/api/config/config_entries/flow"


class CreateTests(ClientCase):
    async def test_create_waits_for_the_entity(self):
        client = self.client(rows("Old"), FORM, CREATED,
                             rows("Old"), OSError(), rows("Old", "Garden"))
        self.assertEqual(await client.create("Garden"), HouseList("todo.garden", "Garden"))
        self.assertEqual(self.slept, [0.2, 0.2])
        self.assertEqual(self.fake.calls[1:3], [("POST", FLOW, {"handler": "local_todo"}),
                                                ("POST", f"{FLOW}/f1", {"todo_list_name": "Garden"})])

    async def test_create_ignores_a_list_that_already_existed(self):
        client = self.client(rows("Garden"), FORM, CREATED, *[rows("Garden")] * 15)
        await self.fails(client.create("Garden"), "unknown")

    async def test_create_that_never_appears_is_unknown(self):
        client = self.client(rows("Old"), FORM, CREATED, *[rows("Old")] * 15)
        await self.fails(client.create("Garden"), "unknown")
        self.assertEqual(self.fake.answers, [])
        self.assertEqual(self.slept, [0.2] * 14)

    async def test_create_refused_closes_the_flow(self):
        client = self.client(rows(), FORM, FORM, (200, {}))
        await self.fails(client.create("Garden"), "refused")
        self.assertEqual(self.fake.calls[-1], ("DELETE", f"{FLOW}/f1", None))

        client = self.client(rows(), FORM, FORM, OSError())
        await self.fails(client.create("Garden"), "refused")

        client = self.client(rows(), FORM, (200, {"type": "abort"}))
        await self.fails(client.create("Garden"), "refused")
        self.assertEqual(len(self.fake.calls), 3)

    async def test_create_refused_by_http_closes_the_flow(self):
        for closing in ((200, {}), OSError()):
            client = self.client(rows(), FORM, (400, None), closing)
            error = await self.fails(client.create("Garden"), "refused")
            self.assertIn("HTTP 400", str(error))
            self.assertEqual(self.fake.calls[-1], ("DELETE", f"{FLOW}/f1", None))

    async def test_create_stops_waiting_after_5_seconds(self):
        client = self.client(rows(), FORM, CREATED, *[rows()] * 3, sleep_takes=2)
        await self.fails(client.create("Garden"), "unknown")
        self.assertEqual(self.fake.answers, [])

    async def test_create_cuts_a_read_that_passes_the_limit(self):
        answers = Fake(rows(), FORM, CREATED)
        times = iter([0, 4.99])  # start of the wait, then 0.01 s left

        async def request(method, path, body):
            if answers.answers:
                return await answers(method, path, body)
            await asyncio.sleep(60)

        async def sleep(seconds):
            pass

        client = ListsClient(BASE, TOKEN, request=request, sleep=sleep, clock=lambda: next(times, 5))
        await asyncio.wait_for(self.fails(client.create("Garden"), "unknown"), 1)

    async def test_create_without_a_flow_id_is_unknown(self):
        await self.fails(self.client(rows(), (200, {})).create("Garden"), "unknown")


class ClientError(Exception):
    pass


class DefaultRequestTests(unittest.IsolatedAsyncioTestCase):
    def aiohttp(self, content_type="application/json", text="{}", error=None):
        seen = self.seen = {}

        class Response:
            status = 200

            async def __aenter__(self):
                if error:
                    raise error
                return self

            async def __aexit__(self, *exc):
                return False

            async def text(self):
                return text

        Response.content_type = content_type

        class Session:
            def __init__(self, **kwargs):
                seen.update(kwargs)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def request(self, method, url, json=None):
                seen.update(method=method, url=url, json=json)
                return Response()

        fake = types.SimpleNamespace(ClientSession=Session, ClientError=ClientError,
                                     ClientTimeout=lambda total: total)
        return mock.patch.dict(sys.modules, {"aiohttp": fake})

    async def test_call_has_url_token_and_limit(self):
        with self.aiohttp():
            await ListsClient(BASE + "/", TOKEN).add("todo.a", "soap")
        self.assertEqual(self.seen["url"], BASE + "/api/services/todo/add_item")
        self.assertEqual(self.seen["headers"], {"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(self.seen["timeout"], 3)
        self.assertEqual(self.seen["json"], {"entity_id": "todo.a", "item": "soap"})

    async def test_template_text_and_json_answers_are_read(self):
        with self.aiohttp("text/plain", '[{"id": "todo.a", "name": "A", "default": false}]'):
            self.assertEqual(await ListsClient(BASE, TOKEN).lists(), [HouseList("todo.a", "A")])
        with self.aiohttp(text='{"service_response": {"todo.a": {"items": []}}}'):
            self.assertEqual(await ListsClient(BASE, TOKEN).items("todo.a"), [])

    async def test_client_error_is_unknown(self):
        with self.aiohttp(error=ClientError(TOKEN)):
            with self.assertRaises(ListsError) as ctx:
                await ListsClient(BASE, TOKEN).add("todo.a", "soap")
        self.assertEqual(ctx.exception.kind, "unknown")
        self.assertNotIn(TOKEN, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
