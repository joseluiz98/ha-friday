"""Satellite side of the room wake rates (Task 11b): the program asks on loopback, the agent uploads the new verifier
and the word's base model to the VM and hands back the fires per hour by word threshold."""
import json
import sys
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "common"))
from friday_satellite_agent import local, wake_rates as wr  # noqa: E402


class FakeUpdater:
    sat_id = "sat-cccccc"

    def __init__(self, url, token="tok", fp="a" * 64):
        self._s, self._t = {"url": url, "fingerprint": fp}, token
        self.http = type("H", (), {"_ssl": staticmethod(lambda fp: False)})()   # plain HTTP in the test

    def settings(self):
        return self._s

    def token(self):
        return self._t

ANSWER = {"ok": True, "queued": True, "hours": 300.0, "min_hours": 34}
RESULT = {"ok": True, "hours": 300.0, "rates": {"0.2": 0.05, "0.3": 0.0}}


def _files(tmp_path):
    (tmp_path / "friday.onnx").write_bytes(b"onnx")
    (tmp_path / ".verificador-friday-x.pkl").write_bytes(b"pkl")
    return {"word": "friday", "words": ["friday", "sexta_feira"], "voice_threshold": 0.6,
            "model": str(tmp_path / "friday.onnx"), "verifier": str(tmp_path / ".verificador-friday-x.pkl")}


async def _server(aiohttp_server, status=200, seen=None):
    app = web.Application()

    async def h(request):
        assert request.headers["Authorization"] == "Bearer tok" and request.query["sat_id"] == "sat-cccccc"
        form = await request.post()
        if seen is not None:
            seen.update(meta=json.loads(form["meta"]), model=form["model"].file.read(),
                        verifier=form["verifier"].file.read())
        return web.json_response(ANSWER, status=status)

    async def g(request):
        assert request.headers["Authorization"] == "Bearer tok" and request.query["sat_id"] == "sat-cccccc"
        if request.query["word"] == "none":
            return web.json_response({"ok": False, "error": "none"}, status=404)
        return web.json_response(RESULT, status=status)

    app.router.add_post("/v1/training/wake_rates", h)
    app.router.add_get("/v1/training/wake_rates", g)
    return await aiohttp_server(app)


async def test_fetch_uploads_model_and_verifier(tmp_path, aiohttp_server):
    seen = {}
    srv = await _server(aiohttp_server, seen=seen)
    r = await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), _files(tmp_path), models_dir=str(tmp_path))
    assert r == ANSWER
    assert seen == {"meta": {"word": "friday", "words": ["friday", "sexta_feira"], "voice_threshold": 0.6},
                    "model": b"onnx", "verifier": b"pkl"}


async def test_fetch_passes_the_threshold_in_use(tmp_path, aiohttp_server):
    seen = {}
    srv = await _server(aiohttp_server, seen=seen)
    await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), dict(_files(tmp_path), previous=0.42),
                   models_dir=str(tmp_path))
    assert seen["meta"]["previous"] == 0.42


async def test_fetch_passes_the_satellite_name(tmp_path, aiohttp_server):
    """Owner 16/12: the VM's notices name the satellite; an empty name is not sent (the VM uses the id)."""
    seen = {}
    srv = await _server(aiohttp_server, seen=seen)
    await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), dict(_files(tmp_path), device=" Sala "),
                   models_dir=str(tmp_path))
    assert seen["meta"]["device"] == "Sala"
    await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), dict(_files(tmp_path), device=""),
                   models_dir=str(tmp_path))
    assert "device" not in seen["meta"]


async def test_fetch_reads_only_the_models_folder(tmp_path, aiohttp_server):
    srv = await _server(aiohttp_server)
    body = dict(_files(tmp_path), verifier="/etc/passwd")
    r = await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), body, models_dir=str(tmp_path))
    assert r == {"ok": False, "error": "bad_request"}


async def test_fetch_never_raises(tmp_path, aiohttp_server):
    body = _files(tmp_path)
    assert (await wr.upload(FakeUpdater(""), body, models_dir=str(tmp_path)))["error"] == "no_credentials"
    srv = await _server(aiohttp_server, status=500)
    assert (await wr.upload(FakeUpdater(f"http://127.0.0.1:{srv.port}"), body, models_dir=str(tmp_path)))["error"] == "http 500"
    assert (await wr.upload(FakeUpdater("http://127.0.0.1:1"), body, models_dir=str(tmp_path)))["ok"] is False


async def test_local_wake_rates_route(aiohttp_client):
    calls = []

    async def on_wake_rates(body):
        calls.append(body)
        return ANSWER

    c = await aiohttp_client(local.make_app("pw", lambda *a: None, None, None, on_wake_rates, on_wake_rates))
    url = local.PATH_WAKE_RATES
    assert (await c.post(url, json={"word": "friday"})).status == 401
    h = {"Authorization": "Bearer pw"}
    assert (await c.post(url, data=b"x", headers=h)).status == 400
    r = await c.post(url, json={"word": "friday"}, headers=h)
    assert r.status == 200 and await r.json() == ANSWER and calls == [{"word": "friday"}]


async def test_result_reads_the_last_night_measure(aiohttp_server):
    srv = await _server(aiohttp_server)
    up = FakeUpdater(f"http://127.0.0.1:{srv.port}")
    assert await wr.result(up, {"word": "friday"}) == RESULT
    assert await wr.result(up, {"word": "none"}) == {"ok": False, "error": "none"}
    assert (await wr.result(FakeUpdater(""), {"word": "friday"}))["error"] == "no_credentials"
    assert (await wr.result(FakeUpdater("http://127.0.0.1:1"), {"word": "friday"}))["ok"] is False


async def test_local_result_route(aiohttp_client):
    async def on_result(body):
        return RESULT if body.get("word") == "friday" else {"ok": False}
    c = await aiohttp_client(local.make_app("pw", lambda *a: None, None, None, None, on_result))
    r = await c.post(local.PATH_WAKE_RATES_RESULT, json={"word": "friday"}, headers={"Authorization": "Bearer pw"})
    assert r.status == 200 and await r.json() == RESULT
    assert (await c.post(local.PATH_WAKE_RATES, json={}, headers={"Authorization": "Bearer pw"})).status == 404
