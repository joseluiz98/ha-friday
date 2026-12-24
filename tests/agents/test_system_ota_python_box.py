"""The box of the Python libraries of a satellite. The index, the flaws and uv are false; names are invented."""
import gzip
import hashlib
import json
import subprocess
from datetime import datetime, timezone

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import pypi
from friday_server_agent.system_ota.python_box import PythonBox

NOW = datetime(2026, 6, 30, 12, tzinfo=timezone.utc).timestamp()
DAY = 86400


def data(name, version):
    return f"wheel of {name} {version}".encode()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class World:
    """The false index and uv. `releases[name][version] = (age in days, requires, yanked)`. uv answers with the pin of
    a `==` line, else `best[name]`, else the newest version a week old; then what those require."""

    def __init__(self, releases, best=()):
        self.releases, self.best, self.commands, self.error = releases, dict(best), [], ""

    # the index
    def newest(self, name, now, pre=False):
        old = [v for v, (age, _, yanked) in self.releases.get(name, {}).items()
               if age >= 7 and not yanked and (pre or not Version(v).is_prerelease)]
        return max(old, key=Version, default=None)

    def requires(self, name, version, target):
        return [Requirement(r) for r in self.releases.get(name, {}).get(version, (0, (), False))[1]]

    def uploaded(self, name, version):
        found = self.releases.get(name, {}).get(version)
        return found and NOW - found[0] * DAY

    def yanked(self, name, version):
        return self.releases.get(name, {}).get(version, (0, (), False))[2]

    # uv
    def run(self, cmd, timeout):
        with open(cmd[cmd.index("compile") + 1], encoding="utf-8") as f:
            lines = f.read().split()
        self.commands.append((cmd, lines))
        if self.error:
            return subprocess.CompletedProcess(cmd, 2, "", self.error)
        got, todo = {}, []
        for line in lines:
            name, sep, version = line.partition("==")
            if not sep:
                name = line.partition(">=")[0]
                version = self.best.get(name) or self.newest(name, NOW) or line.partition(">=")[2]
            got[name] = version
            todo.append(name)
        while todo:
            name = todo.pop()
            for req in self.requires(name, got[name], None):
                if req.name not in got:
                    got[req.name] = self.best.get(req.name) or self.newest(req.name, NOW)
                    todo.append(req.name)
        lock = 'lock-version = "1.0"\n' + "".join(
            f'[[packages]]\nname = "{n}"\nversion = "{v}"\nwheels = [{{ url = "https://files.example/'
            f'{n.replace("-", "_")}-{v}-py3-none-any.whl", size = {len(data(n, v))}, upload-time = 2026-01-01T00:00:00Z, '
            f'hashes = {{ sha256 = "{hashlib.sha256(data(n, v)).hexdigest()}" }} }}]\n' for n, v in got.items())
        with open(cmd[cmd.index("-o") + 1], "w", encoding="utf-8") as f:
            f.write(lock)
        return subprocess.CompletedProcess(cmd, 0, "", "")


class Flaws:
    def __init__(self, fixes=()):
        self.found = dict(fixes)

    def fixes(self, installed):
        return {n: v for n, v in self.found.items() if n in installed}


def fetch(url, path, max_bytes):
    name, version = url.rsplit("/", 1)[1].split("-")[:2]
    with open(path, "wb") as f:
        f.write(data(name.replace("_", "-"), version))


def old(*requires, age=30, yanked=False):
    return age, requires, yanked


def releases():
    return {"alpha": {"1.0": old(), "1.1": old()}, "beta": {"2.0": old(), "2.1": old()},
            "fresh": {"1.0": old(), "1.1": old(age=2)}}


def box(tmp_path, world, pinned=(), flaws=(), checker=None):
    return PythonBox(str(tmp_path / "box"), world, Flaws(flaws), lambda: set(pinned), checker,
                     run=world.run, clock=lambda: NOW)


def snap(python_box, **installed):
    wire = {"schema": 1, "python": "3.13", "platform": "aarch64",
            "packages": {n.replace("_", "-"): v for n, v in installed.items()}}
    return python_box.snapshot(gzip.compress(json.dumps(wire).encode()))


def found(candidates):
    return {c.name: (c.old, c.new) for c in candidates}


def close(tmp_path, python_box, candidates, number="s1"):
    set_dir = str(tmp_path / number)
    blocked = python_box.freeze(candidates, str(tmp_path / "pool"), set_dir, fetch)
    return set_dir, blocked


def option(world, name):
    cmd = world.commands[-1][0]
    return [cmd[i + 1] for i, word in enumerate(cmd) if word == name]


def test_a_version_waits_seven_days(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world)

    assert found(python_box.candidates(snap(python_box, fresh="1.0"), set())) == {}
    assert option(world, "--exclude-newer") == [iso(NOW - 7 * DAY)]
    assert option(world, "--exclude-newer-package") == []


def test_an_installed_version_younger_than_a_week_does_not_stop_the_set(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world)

    python_box.candidates(snap(python_box, fresh="1.1", alpha="1.0"), set())

    assert option(world, "--exclude-newer-package") == [f"fresh={iso(NOW - 2 * DAY + 1)}"]


def test_a_version_that_fixes_a_flaw_does_not_wait(tmp_path):
    world = World(releases(), best={"fresh": "1.1"})
    python_box = box(tmp_path, world, flaws={"fresh": "1.1", "alpha": "1.1"})

    got = python_box.candidates(snap(python_box, fresh="1.0", alpha="1.0"), set())

    assert found(got)["fresh"] == ("1.0", "1.1")
    assert option(world, "--exclude-newer-package") == [f"fresh={iso(NOW)}"]     # alpha 1.1 is old enough anyway


def test_never_lower_than_installed(tmp_path):
    world = World(releases(), best={"alpha": "1.0"})
    python_box = box(tmp_path, world)

    assert python_box.candidates(snap(python_box, alpha="1.1"), set()) == []
    assert world.commands[-1][1] == ["alpha>=1.1"]
    assert python_box.newer("1.10", "1.9") and python_box.newer("2.0", "2.0rc1")
    assert not python_box.newer("1.0", "1.0.0")


def test_a_pre_release_is_never_chosen(tmp_path):
    world = World({"alpha": {"1.0": old(), "1.1": old(), "2.0rc1": old()}})
    python_box = box(tmp_path, world)
    got = python_box.candidates(snap(python_box, alpha="1.0"), set())

    assert option(world, "--prerelease") == ["explicit"]      # only a line that names a pre-release may get one
    assert found(got) == {"alpha": ("1.0", "1.1")}
    assert close(tmp_path, python_box, got)[1] == []          # the rc is not "blocked"


def test_a_library_that_is_a_pre_release_today_can_move(tmp_path):
    world = World({"early": {"0.1b1": old(), "0.1b2": old()}}, best={"early": "0.1b2"})
    python_box = box(tmp_path, world)
    s = snap(python_box, early="0.1b1")

    got = python_box.candidates(s, set())
    set_dir, _ = close(tmp_path, python_box, got)

    assert found(got) == found(python_box.plan(s, set_dir, set(), []).install) == {"early": ("0.1b1", "0.1b2")}


def test_a_yanked_version_is_never_chosen(tmp_path):
    """The installed one was taken back and there is nothing above it: it stays, and the set goes on."""
    world = World({**releases(), "gone": {"1.0": old(), "1.1": old(yanked=True)}})
    python_box = box(tmp_path, world)

    got = python_box.candidates(snap(python_box, gone="1.1", alpha="1.0"), set())

    assert found(got) == {"alpha": ("1.0", "1.1")}
    assert "gone==1.1" in world.commands[-1][1]


def test_a_held_library_stays_and_the_others_go_on(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world)
    s = snap(python_box, alpha="1.0", beta="2.0")

    got = python_box.candidates(s, {"alpha", "a-package-of-debian"})

    assert found(got) == {"beta": ("2.0", "2.1")}
    set_dir, _ = close(tmp_path, python_box, got)
    assert [c.name for c in python_box.plan(s, set_dir, {"alpha"}, []).install] == ["beta"]


def test_a_held_new_dependency_keeps_what_needs_it(tmp_path):
    world = World({**releases(), "beta": {"2.0": old(), "2.1": old("helper")}, "helper": {"0.1": old()}})
    python_box = box(tmp_path, world)

    got = python_box.candidates(snap(python_box, alpha="1.0", beta="2.0"), {"helper"})

    assert found(got) == {"alpha": ("1.0", "1.1")}


def test_a_pinned_library_stays(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world, pinned={"Alpha"}, flaws={"alpha": "1.1"})
    s = snap(python_box, alpha="1.0", beta="2.0")

    got = python_box.candidates(s, set())

    assert found(got) == {"beta": ("2.0", "2.1")}
    assert "alpha==1.0" in world.commands[-1][1] and option(world, "--exclude-newer-package") == []


def test_the_set_says_who_blocks(tmp_path):
    world = World({"pipecat-ai": {"1.0": old("pillow<13")}, "pillow": {"12.0": old(), "12.1": old(), "13.0": old()},
                   "lonely": {"1.0": old(), "2.0": old()}, **releases()}, best={"pillow": "12.0", "lonely": "1.0"})
    python_box = box(tmp_path, world, pinned={"pipecat-ai"})
    got = python_box.candidates(snap(python_box, pipecat_ai="1.0", pillow="12.0", lonely="1.0", alpha="1.0"), set())

    _, blocked = close(tmp_path, python_box, got)

    assert sorted(blocked) == [("lonely", "blocked by the resolver"), ("pillow", "blocked by pipecat-ai")]


def test_a_library_that_moves_inside_the_limit_is_not_left_out(tmp_path):
    """What freeze() gives back stays out of the set, so it never names a library that the set changes."""
    world = World({"pipecat-ai": {"1.0": old("pillow<13")}, "pillow": {"12.0": old(), "12.1": old(), "13.0": old()}},
                  best={"pillow": "12.1"})
    python_box = box(tmp_path, world)
    got = python_box.candidates(snap(python_box, pipecat_ai="1.0", pillow="12.0"), set())

    assert found(got) == {"pillow": ("12.0", "12.1")}
    assert close(tmp_path, python_box, got)[1] == []


def test_a_new_dependency_is_in_the_plan(tmp_path):
    world = World({"beta": {"2.0": old(), "2.1": old("helper>=0.1")}, "helper": {"0.1": old()}})
    python_box = box(tmp_path, world)
    s = snap(python_box, beta="2.0")

    got = python_box.candidates(s, set())
    set_dir, _ = close(tmp_path, python_box, got)
    plan = python_box.plan(s, set_dir, set(), [])

    assert found(got) == found(plan.install) == {"beta": ("2.0", "2.1"), "helper": ("", "0.1")}
    assert {c.name: python_box.depends(c) for c in plan.install} == {"beta": ["helper"], "helper": []}
    assert plan.blocked is None and plan.remove == [] and not plan.reboot
    assert {c.filename for c in plan.install} == {"beta-2.1-py3-none-any.whl", "helper-0.1-py3-none-any.whl"}


def test_a_library_of_another_board_is_not_in_the_plan(tmp_path):
    world = World({**releases(), "usb-board": {"1.0": old(), "1.1": old("board-helper")}, "board-helper": {"1": old()}})
    python_box = box(tmp_path, world)
    both = python_box.candidates(snap(python_box, alpha="1.0", usb_board="1.0"), set())
    set_dir, _ = close(tmp_path, python_box, both)

    plan = python_box.plan(snap(python_box, alpha="1.0"), set_dir, set(), [])

    assert [c.name for c in plan.install] == ["alpha"]


def test_a_plan_that_breaks_a_requirement_is_blocked(tmp_path):
    world = World({"pipecat-ai": {"1.0": old("pillow<13")}, "pillow": {"12.0": old(), "13.0": old()}})
    python_box = box(tmp_path, world)
    set_dir, _ = close(tmp_path, python_box, python_box.candidates(snap(python_box, pillow="12.0"), set()))

    plan = python_box.plan(snap(python_box, pillow="12.0", pipecat_ai="1.0"), set_dir, set(), [])

    assert plan.blocked == "unsolvable:pipecat-ai needs pillow<13"


def test_each_file_has_the_hash_of_the_index(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world)
    got = python_box.candidates(snap(python_box, alpha="1.0", beta="2.0"), set())

    set_dir, _ = close(tmp_path, python_box, got)

    for c in got:
        with open(f"{set_dir}/pool/{c.sha256}.whl", "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == c.sha256

    def wrong(url, path, max_bytes):
        with open(path, "wb") as f:
            f.write(b"something else")

    with pytest.raises(pk.PoolError):
        python_box.freeze(got, str(tmp_path / "other-pool"), str(tmp_path / "s2"), wrong)
    assert not (tmp_path / "s2" / "index.json").exists() and not list((tmp_path / "other-pool").iterdir())


def test_no_room_no_set(tmp_path, monkeypatch):
    world = World(releases())
    python_box = box(tmp_path, world)
    got = python_box.candidates(snap(python_box, alpha="1.0"), set())
    monkeypatch.setattr(pk, "FREE_MIN", 10 ** 18)

    with pytest.raises(pk.PoolError):
        close(tmp_path, python_box, got)


def test_no_answer_of_the_index_is_an_error_and_not_nothing_to_do(tmp_path):
    world = World(releases())
    world.error = "error: Request failed"
    python_box = box(tmp_path, world)

    with pytest.raises(pk.AptError):
        python_box.candidates(snap(python_box, alpha="1.0"), set())


def test_what_a_satellite_sends_is_not_trusted(tmp_path):
    python_box = box(tmp_path, World({}))
    good = {"schema": 1, "python": "3.13", "platform": "aarch64", "packages": {"Some_Lib": "1.0"}}
    assert python_box.installed(python_box.snapshot(gzip.compress(json.dumps(good).encode()))) == {"some-lib": "1.0"}
    for bad in ({**good, "schema": 2}, {**good, "platform": "x86_64"}, {**good, "python": "3"},
                {**good, "packages": {"../x": "1.0"}}, {**good, "packages": {"a": "1.0 ; extra"}},
                {**good, "packages": ["a"]}):
        with pytest.raises(ValueError):
            python_box.snapshot(gzip.compress(json.dumps(bad).encode()))
    with pytest.raises(ValueError):
        python_box.snapshot(b"not gzip")


def test_the_rest_of_a_box(tmp_path):
    world = World(releases())
    python_box = box(tmp_path, world, checker=lambda record, set_dir, snaps: {"alpha": "wake scores differ"})
    s = snap(python_box, alpha="1.0")

    assert (python_box.part, python_box.suffix, python_box.tool) == ("python", ".whl", None)
    assert python_box.refresh(s) == [] and python_box.audit(s, None) is None
    assert python_box.sources_of(s) == {"alpha"}
    assert python_box.bootstrap(s, str(tmp_path)) == pk.Plan()
    assert python_box.check({}, str(tmp_path), {}) == {"alpha": "wake scores differ"}
    assert box(tmp_path, world).check({}, str(tmp_path), {}) == {}
