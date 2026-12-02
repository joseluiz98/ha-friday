"""The satellite tells the room when the F.R.I.D.A.Y. server cannot be reached (phrase no_server)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "satellite"))
from friday_satellite_agent import server_watch as sw  # noqa: E402


class Program:
    def __init__(self):
        self.calls = []

    async def command(self, body):
        self.calls.append(body)
        return {"ok": True}


def cfg(tmp_path, url="https://192.0.2.251:7443"):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"endereco_friday": url}))
    return str(p)


def test_null_in_config_falls_back_to_house_json(tmp_path):
    # 17/11: firstboot writes endereco_friday null into config.json; the address lives in house.json (image build)
    conf = cfg(tmp_path, None)
    house = tmp_path / "house.json"
    house.write_text(json.dumps({"endereco_friday": "https://192.0.2.251:7443"}))
    assert sw.server_target(conf, str(house)) == ("192.0.2.251", 7443)
    assert sw.server_target(conf, str(tmp_path / "nohouse.json")) is None
    assert sw.server_target(cfg(tmp_path, "https://vm.local"), str(house)) == ("vm.local", 443)


def test_target_comes_from_endereco_friday(tmp_path):
    assert sw.server_target(cfg(tmp_path)) == ("192.0.2.251", 7443)
    assert sw.server_target(cfg(tmp_path, "https://vm.local")) == ("vm.local", 443)
    assert sw.server_target(str(tmp_path / "missing.json")) is None
    assert sw.server_target(cfg(tmp_path, "")) is None


def down(on):
    return {"acao": "server_down", "on": on}


SPEAK = {"acao": "play_phrases", "keys": ["no_server"]}


async def test_three_failures_speak_once_then_rearm_after_a_success(tmp_path):
    up = [False]
    seen = []

    async def probe(host, port):
        seen.append((host, port))
        return up[0]

    program = Program()
    w = sw.ServerWatch(cfg(tmp_path), program, probe=probe)
    for _ in range(2):
        await w.step()
    assert program.calls == []
    for _ in range(4):
        await w.step()
    assert program.calls == [SPEAK, down(True), down(True), down(True), down(True)]
    assert seen[0] == ("192.0.2.251", 7443)
    up[0] = True
    await w.step()
    assert program.calls[-1] == down(False) and w.fails == 0 and not w.told
    up[0] = False
    for _ in range(3):
        await w.step()
    assert program.calls[-2:] == [SPEAK, down(True)]  # spoken again for the new outage


async def test_a_refusing_program_does_not_break_the_loop(tmp_path):
    class Down(Program):
        async def command(self, body):
            raise OSError("down")

    async def probe(host, port):
        return False

    w = sw.ServerWatch(cfg(tmp_path), Down(), probe=probe)
    for _ in range(5):
        await w.step()
    assert w.told


async def test_tcp_reachable_refuses_a_closed_port():
    assert await sw.tcp_reachable("127.0.0.1", 1, timeout=1) is False


async def test_a_fresh_agent_clears_a_stale_light_on_its_first_good_check(tmp_path):
    async def probe(host, port):
        return True
    program = Program()
    await sw.ServerWatch(cfg(tmp_path), program, probe=probe).step()
    assert program.calls == [{"acao": "server_down", "on": False}]


async def test_a_refused_phrase_still_lights_the_ring(tmp_path):
    class Mute(Program):
        async def command(self, body):
            if body["acao"] == "play_phrases":
                raise OSError("busy")
            return await super().command(body)

    async def probe(host, port):
        return False
    program = Mute()
    w = sw.ServerWatch(cfg(tmp_path), program, probe=probe)
    for _ in range(3):
        await w.step()
    assert program.calls == [{"acao": "server_down", "on": True}]


async def test_a_program_refusal_is_logged_once_per_outage(tmp_path, caplog):
    class Old(Program):
        async def command(self, body):
            self.calls.append(body)
            return {"ok": False, "erro": "acao desconhecida"}

    async def probe(host, port):
        return False

    caplog.set_level("WARNING", logger="friday_satellite_agent")
    w = sw.ServerWatch(cfg(tmp_path), Old(), probe=probe)
    for _ in range(3):
        await w.step()
    refusals = [r for r in caplog.records if "refused" in r.getMessage()]
    assert len(refusals) == 1
    for _ in range(3):
        await w.step()
    assert len([r for r in caplog.records if "refused" in r.getMessage()]) == 1


async def test_an_old_program_refusal_is_logged_once_across_outages(tmp_path, caplog):
    class Old(Program):  # refuses everything, on and off, like a program without the action
        async def command(self, body):
            self.calls.append(body)
            return {"ok": False, "erro": "acao desconhecida"}

    up = [False]

    async def probe(host, port):
        return up[0]

    caplog.set_level("WARNING", logger="friday_satellite_agent")
    w = sw.ServerWatch(cfg(tmp_path), Old(), probe=probe)
    for _ in range(3):
        await w.step()
    up[0] = True
    for _ in range(3):
        await w.step()
    up[0] = False
    for _ in range(3):
        await w.step()
    assert len([r for r in caplog.records if "refused" in r.getMessage()]) == 1


async def test_the_refusal_is_logged_again_after_the_program_accepted(tmp_path, caplog):
    class Flaky(Program):
        accept = False

        async def command(self, body):
            self.calls.append(body)
            return {"ok": True} if self.accept else {"ok": False, "erro": "acao desconhecida"}

    up = [False]

    async def probe(host, port):
        return up[0]

    caplog.set_level("WARNING", logger="friday_satellite_agent")
    program = Flaky()
    w = sw.ServerWatch(cfg(tmp_path), program, probe=probe)
    for _ in range(3):
        await w.step()
    program.accept = True  # the program was upgraded
    up[0] = True
    await w.step()
    program.accept = False  # ...and then rolled back
    for _ in range(2):
        await w.step()
    assert len([r for r in caplog.records if "refused" in r.getMessage()]) == 2


async def test_a_program_port_down_is_logged_once_until_it_answers(tmp_path, caplog):
    class Flaky(Program):
        broken = True

        async def command(self, body):
            if self.broken:
                raise OSError("connection refused")
            return await super().command(body)

    up = [False]

    async def probe(host, port):
        return up[0]

    caplog.set_level("WARNING", logger="friday_satellite_agent")
    program = Flaky()
    w = sw.ServerWatch(cfg(tmp_path), program, probe=probe)
    for _ in range(3):
        await w.step()
    up[0] = True
    for _ in range(2):
        await w.step()
    assert len([r for r in caplog.records if "server_down refused:" in r.getMessage()]) == 1
    program.broken = False
    await w.step()  # a good reply re-arms the warning
    program.broken = True
    for _ in range(2):
        await w.step()
    assert len([r for r in caplog.records if "server_down refused:" in r.getMessage()]) == 2
