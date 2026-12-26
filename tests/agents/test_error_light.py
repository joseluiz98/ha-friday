"""The red light that does not need our program (spec 2026-12-23 §12; plan Task 10)."""

import ast
import importlib.machinery
import importlib.util
import json
import os
import struct
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "agents" / "satellite" / "friday-error-light"


def load(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_OTA_ROOT", str(tmp_path))
    loader = importlib.machinery.SourceFileLoader("error_light", str(SCRIPT))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("error_light", loader))
    sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
    try:
        loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


class Board:
    def __init__(self):
        self.transfers, self.released = [], 0

    def ctrl_transfer(self, *args):
        self.transfers.append(args)


def fake_usb(monkeypatch, board):
    usb, core, util = (types.ModuleType(n) for n in ("usb", "usb.core", "usb.util"))
    core.find = lambda **kw: board if kw == {"idVendor": 0x2886, "idProduct": 0x001A} else None

    def release(dev):
        dev.released += 1

    util.dispose_resources = release
    usb.core, usb.util = core, util
    for name, mod in (("usb", usb), ("usb.core", core), ("usb.util", util)):
        monkeypatch.setitem(sys.modules, name, mod)


def jabra(tmp_path, name="hidraw3"):
    """The sysfs entry of a Jabra and a file in the place of its hidraw device."""
    sys_dir = tmp_path / "sys/class/hidraw" / name / "device"
    sys_dir.mkdir(parents=True)
    (sys_dir / "uevent").write_text("HID_NAME=Jabra SPEAK 410 USB\n")
    (tmp_path / "dev").mkdir(exist_ok=True)
    node = tmp_path / "dev" / name
    node.write_bytes(b"")
    return node


def no_usb(monkeypatch):
    monkeypatch.setitem(sys.modules, "usb", None)  # `import usb.core` raises ImportError


def mic(mod, monkeypatch, pcm):
    monkeypatch.setattr(mod, "record", lambda: pcm)


SOUND, SILENCE = b"\x01\x00" * 8000, b"\x00\x00" * 8000


# ------------------------------------------------------------------------------------------- the two boards

def test_standalone_light_writes_the_jabra_report(tmp_path, monkeypatch):
    no_usb(monkeypatch)  # the Jabra needs no library
    mod, node = load(tmp_path, monkeypatch), jabra(tmp_path)
    mic(mod, monkeypatch, SOUND)
    light = mod.find_light()
    light.on()
    assert node.read_bytes() == bytes([3, 0x10, 0])
    node.write_bytes(b"")
    light.off()
    assert node.read_bytes() == bytes([3, 0, 0])


@pytest.mark.parametrize("heard", [SILENCE, None])  # muted, or no way to know: a report would open the microphone
def test_it_writes_nothing_with_the_mute_button_on(tmp_path, monkeypatch, heard):
    no_usb(monkeypatch)
    mod, node = load(tmp_path, monkeypatch), jabra(tmp_path)
    mic(mod, monkeypatch, heard)
    light = mod.find_light()
    light.on()
    light.off()
    assert node.read_bytes() == b""


def test_the_jabra_is_written_once_and_again_after_it_is_plugged_again(tmp_path, monkeypatch):
    """Each write needs the microphone to be asked first: not at each check, or it would fight the program for it."""
    no_usb(monkeypatch)
    mod, node = load(tmp_path, monkeypatch), jabra(tmp_path)
    asked = []
    monkeypatch.setattr(mod, "record", lambda: asked.append(1) or SOUND)
    light = mod.find_light()
    light.on()
    node.write_bytes(b"")
    light.on()
    assert node.read_bytes() == b"" and len(asked) == 1
    (tmp_path / "sys/class/hidraw/hidraw3").rename(tmp_path / "sys/class/hidraw/hidraw4")
    node.rename(tmp_path / "dev/hidraw4")
    light.on()
    assert (tmp_path / "dev/hidraw4").read_bytes() == bytes([3, 0x10, 0])


def test_standalone_light_writes_the_xvf_colour(tmp_path, monkeypatch):
    board = Board()
    fake_usb(monkeypatch, board)
    mod = load(tmp_path, monkeypatch)
    light = mod.find_light()
    light.on()
    # vendor OUT, request 0, wValue = command id, wIndex = resource id (LED servicer 20: colour 16, effect 12)
    assert [t[:5] for t in board.transfers] == [(0x40, 0, 16, 20, struct.pack("<I", 0x400000)),
                                                (0x40, 0, 12, 20, bytes([3]))]
    assert board.released == 1  # not held between writes
    board.transfers.clear()
    light.off()
    assert [t[:5] for t in board.transfers] == [(0x40, 0, 12, 20, bytes([0]))]
    assert all(t[3] != 48 for t in board.transfers)  # 48 = SAVE/CLEAR/REBOOT: never


def test_without_a_board_or_the_library_it_ends_quietly(tmp_path, monkeypatch, capsys):
    no_usb(monkeypatch)
    mod = load(tmp_path, monkeypatch)
    assert mod.main() == 0
    assert "no board" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------- when it runs

class Light:
    def __init__(self):
        self.calls = []

    def on(self):
        self.calls.append("on")

    def off(self, open_mic=False):
        self.calls.append("off")

    def forget(self):
        pass


def run(mod, answers, states=None, redraw=lambda: False):
    """`answers`: what the program says at each check (None = no answer). Time passes only in `sleep`."""
    light, now = Light(), [0.0]
    seen = []

    def program():
        seen.append(now[0])
        return answers(now[0])

    def sleep(seconds):
        now[0] += seconds
        assert now[0] < 3600, "it never ended"

    mod.watch(light, program=program, failed=states or (lambda: True), redraw=redraw, clock=lambda: now[0],
              sleep=sleep)
    return light.calls, seen


def over(end):
    """A result that stays `failed` until `end` seconds, read from the clock of `run`."""
    now = [0.0]

    def answers(fn):
        def program(t):
            now[0] = t
            return fn(t)
        return program

    return answers, lambda: now[0] < end


def watched(mod, fn, end=600, **kw):
    answers, states = over(end)
    return run(mod, answers(fn), states, **kw)


def test_it_waits_a_minute_for_the_program_before_it_draws(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    calls, seen = watched(mod, lambda t: {"mudo": False} if t >= 50 else None, end=200)
    assert calls == [] and 50 in seen


def test_it_goes_on_at_a_slow_pace_once_the_program_answers(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    calls, seen = watched(mod, lambda t: {"mudo": False} if t >= 90 else None, end=240)
    assert calls == ["on", "on", "on", "off"]  # at 60, 70 and 80 s, then off
    assert seen[seen.index(90):][:3] == [90, 150, 210]


def test_it_draws_again_when_the_program_falls_silent(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    calls, _ = watched(mod, lambda t: {"mudo": False} if t < 100 else None, end=140)
    assert calls[:2] == ["on", "on"] and calls[-1] == "off"  # silent from the check at 120 s; off with the result


@pytest.mark.parametrize("status", [{"mudo": True}, {"mudo": False, "system_error": True}])
def test_a_program_that_keeps_the_ring_is_not_written_over(tmp_path, monkeypatch, status):
    """Muted, or already showing this error."""
    mod = load(tmp_path, monkeypatch)
    calls, _ = watched(mod, lambda t: status if t >= 70 else None, end=300)
    assert calls == ["on"]


@pytest.mark.parametrize("status", [{"mudo": False}, {"mudo": True}, {"mudo": False, "system_error": True}])
def test_after_it_wrote_it_asks_the_program_to_draw_again_and_writes_nothing(tmp_path, monkeypatch, status):
    mod = load(tmp_path, monkeypatch)
    asked = []
    calls, _ = watched(mod, lambda t: status if t >= 70 else None, end=300, redraw=lambda: not asked.append(1))
    assert calls == ["on"] and asked == [1]  # once: only after our own write


@pytest.mark.parametrize("taken,calls", [(True, ["on"]), (False, ["on", "off"])])
def test_a_result_that_stops_to_be_failed_leaves_the_ring_to_a_program_that_is_up(tmp_path, monkeypatch, taken, calls):
    """It came up since the last check: our `off` would blank the frame that it drew."""
    mod = load(tmp_path, monkeypatch)
    light, clock = Light(), [0.0]
    mod.watch(light, program=lambda: None, failed=lambda: clock[0] < 70, redraw=lambda: taken, clock=lambda: clock[0],
              sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    assert light.calls == calls


def test_a_program_that_answers_before_we_drew_is_not_asked(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    asked = []
    watched(mod, lambda t: {"mudo": False}, end=200, redraw=lambda: not asked.append(1))
    assert asked == []


@pytest.mark.parametrize("body,expected", [(b'{"ok": true}', True), (b'{"ok": false}', False), (None, False)])
def test_redraw_is_a_command_with_the_programs_password(tmp_path, monkeypatch, body, expected):
    mod = load(tmp_path, monkeypatch)
    cfg = tmp_path / "etc/friday-satelite/config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"porta_local": 8799, "senha_porta_local": "invented"}))
    asked = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return body

    def urlopen(req, timeout):
        asked.append((req.get_method(), req.full_url, req.get_header("Authorization"), json.loads(req.data)))
        if body is None:
            raise mod.urllib.error.URLError("refused")
        return Reply()

    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    assert mod.redraw() is expected
    assert asked == [("POST", "http://127.0.0.1:8799/command", "Bearer invented", {"acao": "ring_redraw"})]


def test_the_jabra_is_written_again_after_the_program_had_it(tmp_path, monkeypatch):
    no_usb(monkeypatch)
    mod, node = load(tmp_path, monkeypatch), jabra(tmp_path)
    mic(mod, monkeypatch, SOUND)
    light = mod.find_light()
    light.on()
    light.forget()  # the program answered: it may have written since
    node.write_bytes(b"")
    light.on()
    assert node.read_bytes() == bytes([3, 0x10, 0])


def test_a_silent_jabra_is_not_recorded_at_each_check(tmp_path, monkeypatch):
    """The capture is direct: a program that starts during our record cannot open the microphone."""
    no_usb(monkeypatch)
    mod = load(tmp_path, monkeypatch)
    jabra(tmp_path)
    now, asked = [0.0], []
    monkeypatch.setattr(mod, "record", lambda: asked.append(now[0]) or SILENCE)
    light = mod.Jabra(clock=lambda: now[0])
    for now[0] in range(0, 130, 10):
        light.on()
    assert asked == [0, 60, 120]


@pytest.mark.parametrize("fails_until", [0, 80])
def test_it_ends_when_the_result_is_no_longer_failed(tmp_path, monkeypatch, fails_until):
    mod = load(tmp_path, monkeypatch)
    now = []
    light, clock = Light(), [0.0]
    mod.watch(light, program=lambda: now.append(1), failed=lambda: clock[0] < fails_until, clock=lambda: clock[0],
              sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    assert light.calls == (["on", "on", "off"] if fails_until else [])


def test_failed_is_what_the_result_file_says(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    assert not mod.failed()
    path = tmp_path / "var/lib/friday/system-ota.json"
    path.parent.mkdir(parents=True)
    for state, expected in (("failed", True), ("went_back", False), ("refused", False), ("installed", False)):
        path.write_text(json.dumps({"state": state}))
        assert mod.failed() is expected


def test_a_failed_state_of_any_part_counts(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    folder = tmp_path / "var/lib/friday"
    folder.mkdir(parents=True)
    (folder / "system-ota-python.json").write_text(json.dumps({"state": "failed"}))
    assert mod.failed()  # the file of the other part does not exist
    (folder / "system-ota.json").write_text("cut")
    assert mod.failed()


def test_the_program_is_asked_with_its_own_password(tmp_path, monkeypatch):
    mod = load(tmp_path, monkeypatch)
    cfg = tmp_path / "etc/friday-satelite/config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"porta_local": 8799, "senha_porta_local": "invented"}))
    asked = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"estado": "parada", "mudo": false}'

    def urlopen(req, timeout):
        asked.append((req.full_url, req.get_header("Authorization")))
        return Reply()

    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    assert mod.program() == {"estado": "parada", "mudo": False}
    assert asked == [("http://127.0.0.1:8799/status", "Bearer invented")]

    def refused(req, timeout):
        raise mod.urllib.error.URLError("refused")

    monkeypatch.setattr(mod.urllib.request, "urlopen", refused)
    assert mod.program() is None


def test_it_imports_nothing_of_ours():
    """It must work when the release and its libraries do not: standard library, and python3-usb inside a function."""
    tree = ast.parse(SCRIPT.read_text())

    def names(nodes):
        for node in nodes:
            if isinstance(node, ast.Import):
                yield from (a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                yield node.module.split(".")[0]

    assert set(names(ast.walk(tree))) <= set(sys.stdlib_module_names) | {"usb"}
    assert "usb" not in set(names(tree.body))
    assert "SAVE" not in SCRIPT.read_text().upper().replace("NEVER SAVE", "")
