"""Home Assistant calls for the house lists (spec 2026-12-22, part 5)."""
import asyncio
import json
import time

from lists import HouseList, Item

TIMEOUT_S = 3
CREATE_READS = 15
CREATE_POLL_S = 0.2
CREATE_WAIT_S = 5
GATEWAY_ERRORS = (502, 503, 504)  # no proof that nothing changed
FLOW_PATH = "/api/config/config_entries/flow"
LISTS_TEMPLATE = ('{% set ns=namespace(l=[]) %}{% for p in ["shopping_list","local_todo"] %}'
                  '{% for e in integration_entities(p) if e.startswith("todo.") %}'
                  '{% set ns.l=ns.l+[{"id":e,"name":state_attr(e,"friendly_name"),"default":p=="shopping_list"}] %}'
                  '{% endfor %}{% endfor %}{{ ns.l|to_json }}')


class ListsError(Exception):
    """kind: "refused" (HA said no, nothing changed) or "unknown" (no usable answer)."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


def _http_request(base_url: str, token: str):
    async def request(method, path, body):
        import aiohttp

        try:
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"},
                                             timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as session:
                async with session.request(method, base_url + path, json=body) as response:
                    data = await response.text()
                    if response.content_type == "application/json":
                        try:
                            data = json.loads(data)
                        except ValueError:
                            pass  # the reader of the answer rejects it
                    return response.status, data
        except aiohttp.ClientError as exc:
            raise OSError(type(exc).__name__) from None

    return request


class ListsClient:
    def __init__(self, base_url: str, token: str, request=None, sleep=asyncio.sleep, clock=time.monotonic):
        self._request = request or _http_request(base_url.removesuffix("/"), token)
        self._sleep = sleep
        self._clock = clock

    async def _call(self, method: str, path: str, body=None):
        # Only the error's type goes on: its text or cause could hold the token.
        try:
            status, data = await self._request(method, path, body)
        except (asyncio.TimeoutError, OSError) as exc:
            raise ListsError("unknown", f"{method} {path}: {type(exc).__name__}") from None
        if status >= 400:
            raise ListsError("unknown" if status in GATEWAY_ERRORS else "refused", f"{method} {path}: HTTP {status}")
        return data

    async def _service(self, service: str, body: dict):
        return await self._call("POST", f"/api/services/todo/{service}", body)

    async def lists(self) -> list[HouseList]:
        data = await self._call("POST", "/api/template", {"template": LISTS_TEMPLATE})
        try:
            rows = json.loads(data)
            if not isinstance(rows, list):
                raise TypeError
            return [HouseList(r["id"], r["name"], r["default"]) for r in rows if r["name"] is not None]
        except (ValueError, TypeError, KeyError):
            raise ListsError("unknown", "malformed list of lists") from None

    async def items(self, list_id: str) -> list[Item]:
        data = await self._service("get_items?return_response",
                                   {"entity_id": list_id, "status": ["needs_action", "completed"]})
        try:
            return [Item(i["uid"], i["summary"], i["status"] == "completed")
                    for i in data["service_response"][list_id]["items"]]
        except (TypeError, KeyError):
            raise ListsError("unknown", "malformed items") from None

    async def add(self, list_id: str, text: str) -> None:
        await self._service("add_item", {"entity_id": list_id, "item": text})

    async def set_done(self, list_id: str, uid: str, done: bool) -> None:
        await self._service("update_item", {"entity_id": list_id, "item": uid,
                                            "status": "completed" if done else "needs_action"})

    async def remove(self, list_id: str, uid: str) -> None:
        await self._service("remove_item", {"entity_id": list_id, "item": [uid]})

    async def _close_flow(self, path: str) -> None:
        try:
            await self._call("DELETE", path)
        except ListsError:
            pass  # the refusal is what the caller must hear

    async def create(self, name: str) -> HouseList:
        before = {x.id for x in await self.lists()}
        flow = await self._call("POST", FLOW_PATH, {"handler": "local_todo"})
        try:
            path = f"{FLOW_PATH}/{flow['flow_id']}"
        except (TypeError, KeyError):
            raise ListsError("unknown", "no flow to create the list") from None
        try:
            result = await self._call("POST", path, {"todo_list_name": name})
        except ListsError as exc:
            if exc.kind == "refused":
                await self._close_flow(path)
            raise
        kind = result.get("type") if isinstance(result, dict) else None
        if kind == "form":
            await self._close_flow(path)
        if kind in ("form", "abort"):
            raise ListsError("refused", f"list not created: {kind}")
        # The entity shows up a moment after the flow ends.
        start = self._clock()
        for read in range(CREATE_READS):
            if read:
                await self._sleep(CREATE_POLL_S)
            left = CREATE_WAIT_S - (self._clock() - start)
            if left <= 0:
                break
            try:
                for found in await asyncio.wait_for(self.lists(), left):
                    if found.id not in before and found.name == name:
                        return found
            except (ListsError, asyncio.TimeoutError):
                pass
        raise ListsError("unknown", "the new list did not appear")
