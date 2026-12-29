"""The microphone changed while the satellite is on: the agent's part (mic_watch), the VM's route (mic_sets) and the
upload (spec 2026-12-29-since-boot-diagnostics §5)."""
import json
import os
import sys
from pathlib import Path

from aiohttp import web

ROOT = Path(__file__).resolve().parents[2]
for p in ("satellite", "server", "common"):
    sys.path.insert(0, str(ROOT / "agents" / p))
from friday_satellite_agent import mic_watch as mw  # noqa: E402
from friday_server_agent import mic_sets as server  # noqa: E402


class Sat:
    """One MicWatch with everything around it faked."""

    def __init__(self, tmp_path, started="jabra", board=None, state=None, got="ok"):
        self.board, self.state, self.got, self.busy, self.t = board or started, state or {}, got, False, 0.0
        self.did, self.sets, self.restart_ok = [], tmp_path / "sets", True
        self.sets.mkdir(exist_ok=True)

        async def busy():
            return self.busy

        async def get(b):
            self.did.append(f"get {b}")
            if self.got == "ok":
                (self.sets / f"{b}.tar").write_bytes(b"x")
            return self.got

        async def restart():
            self.did.append("program")
            return {"ok": self.restart_ok}

        async def send():
            self.did.append("send")
            return True

        async def log(_m):
            pass
        self.w = mw.MicWatch(started, lambda: self.board, busy, get, restart, send, lambda: self.did.append("agent"), log,
                             state=lambda: self.state, sent_path=str(tmp_path / "a" / "sent"), sets=str(self.sets),
                             clock=lambda: self.t)

    async def run(self, n=1, every=10.0):
        self.did.clear()
        for _ in range(n):
            await self.w.step(); self.t += every
        return list(self.did)


async def test_a_new_board_restarts_the_agent_once_it_is_stable(tmp_path):
    s = Sat(tmp_path, "jabra", "xvf3800")
    assert await s.run(1) == []
    assert await s.run(1) == ["agent"]


async def test_a_board_that_comes_and_goes_restarts_nothing(tmp_path):
    s = Sat(tmp_path, "xvf3800")
    for b in ("none", "xvf3800", "jabra", "xvf3800", "none"):
        s.board = b
        assert await s.run() == []


async def test_nothing_restarts_in_a_conversation_and_then_it_does(tmp_path):
    s = Sat(tmp_path, "jabra", "xvf3800"); s.busy = True
    assert await s.run(5) == []
    s.busy = False
    assert await s.run(1) == ["agent"]


BORROWED = {"mic": "xvf3800", "since": 1, "borrowed": "jabra"}


async def test_a_borrowed_set_is_sent_first_and_then_the_right_one_is_fetched(tmp_path):
    s = Sat(tmp_path, "xvf3800", state=BORROWED)
    assert await s.run(12) == ["send"]                    # the other satellite needs it, and does the same
    assert await s.run(3) == ["get xvf3800", "program"]   # and not again while the program starts
    s.state = {"mic": "xvf3800", "since": 2}
    assert await s.run(3) == ["send"]


async def test_no_set_on_the_vm_asks_less_and_less(tmp_path):
    s = Sat(tmp_path, "xvf3800", state=BORROWED, got="none")
    assert (await s.run(360)).count("get xvf3800") == 4   # 1 h: at 2, 7, 17 and 37 min


async def test_a_set_that_never_installs_stops_the_restarts(tmp_path):
    s = Sat(tmp_path, "xvf3800", state=dict(BORROWED))
    did = []
    for i in range(1000):                                 # the program refuses it at each start, and borrows again
        now = await s.run()
        did += now
        if "program" in now:
            (s.sets / "xvf3800.tar").unlink(); s.state["since"] = 100 + i
    assert did.count("program") == mw.MAX_INSTALLS


async def test_a_refused_restart_is_tried_again(tmp_path):
    s = Sat(tmp_path, "xvf3800", state=BORROWED); s.restart_ok = False
    (s.sets / "xvf3800.tar").write_bytes(b"x")
    assert await s.run(3) == ["send", "program", "program", "program"]


async def test_a_voice_learning_that_starts_during_the_download_is_not_cut(tmp_path):
    s = Sat(tmp_path, "xvf3800", state=BORROWED); s.t = 1000.0
    await s.run(1)
    get = s.w._get

    async def slow(b):
        s.busy = True
        return await get(b)
    s.w._get = slow; s.t += 200
    assert await s.run(5) == ["get xvf3800"]
    s.busy = False
    assert await s.run(1) == ["program"]


async def test_a_program_that_did_not_change_the_set_starts_again(tmp_path):
    s = Sat(tmp_path, "xvf3800", state={"mic": "jabra", "since": 1})
    assert await s.run(5) == []
    assert (await s.run(1000)).count("program") == mw.MAX_INSTALLS


async def test_the_voices_are_sent_once_per_change(tmp_path):
    s = Sat(tmp_path, "jabra", state={"mic": "jabra", "since": 5})
    assert await s.run(4) == ["send"]
    assert await Sat(tmp_path, "jabra", state={"mic": "jabra", "since": 5}).run(2) == []   # also after a restart


class FakeUpdater:
    sat_id = "sat-cccccc"

    def __init__(self, url):
        self._url, self.http = url, type("H", (), {"_ssl": staticmethod(lambda fp: False)})()

    def settings(self):
        return {"url": self._url, "fingerprint": "a" * 64}

    def token(self):
        return "tok"


def vm(tmp_path, sets):
    for i, (sat, board, data) in enumerate(sets):
        d = tmp_path / sat / "mic_sets"; d.mkdir(parents=True, exist_ok=True)
        (d / f"{board}.tar").write_bytes(data); os.utime(d / f"{board}.tar", (1000 + i, 1000 + i))
    app = web.Application()
    server.add_routes(app, lambda sat, tok: sat == "sat-cccccc" and tok == "tok", str(tmp_path))
    return app


async def test_the_newest_set_of_any_satellite_travels_whole(tmp_path, aiohttp_server):
    srv = await aiohttp_server(vm(tmp_path / "in", [
        ("sat-aaaaaa", "xvf3800", b"old"), ("sat-bbbbbb", "xvf3800", b"n" * 200_000), ("not-a-sat", "xvf3800", b"no")]))
    dest = tmp_path / "sets"
    u = FakeUpdater(f"http://127.0.0.1:{srv.port}")
    assert await mw.fetch(u, "xvf3800", str(dest)) == "ok"
    assert (dest / "xvf3800.tar").read_bytes() == b"n" * 200_000
    assert await mw.fetch(u, "jabra", str(dest)) == "none"
    assert [p.name for p in dest.iterdir()] == ["xvf3800.tar"]


async def test_the_route_needs_the_satellites_bearer_and_a_known_board(tmp_path, aiohttp_client):
    c = await aiohttp_client(vm(tmp_path, [("sat-aaaaaa", "xvf3800", b"x")]))
    ok = {"Authorization": "Bearer tok"}
    q = {"sat_id": "sat-cccccc", "board": "xvf3800"}
    assert (await c.get("/v1/training/mic_set", params=q)).status == 401
    assert (await c.get("/v1/training/mic_set", params={**q, "sat_id": "../x"}, headers=ok)).status == 401
    assert (await c.get("/v1/training/mic_set", params={**q, "board": "../x"}, headers=ok)).status == 400
    assert (await c.get("/v1/training/mic_set", params=q, headers=ok)).status == 200


async def test_an_offline_vm_never_raises(tmp_path):
    assert await mw.fetch(FakeUpdater("http://127.0.0.1:9"), "jabra", str(tmp_path / "s")) == "error"


def test_the_state_file(tmp_path):
    p = tmp_path / "s.json"
    assert mw.read_state(str(p)) == {}
    p.write_text("[]"); assert mw.read_state(str(p)) == {}
    p.write_text(json.dumps({"mic": "jabra"})); assert mw.read_state(str(p)) == {"mic": "jabra"}
