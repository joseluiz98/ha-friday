"""The box of the Python libraries of a satellite, with the real `uv` and the real rules. PyPI is a local one with
invented libraries and upload times."""
import gzip
import hashlib
import json
import random
import shutil
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from friday_agent_core.system_ota import DAY_S
from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import pypi
from friday_server_agent.system_ota import python_box as pb
from friday_server_agent.system_ota.python_box import PythonBox
from tests.agents.local_pypi import DAY, LocalPyPI, Missing, iso
from tests.agents.test_system_ota_orchestrator import HOUR, NOON, Sat, World

NOW = NOON

pytestmark = pytest.mark.skipif(not shutil.which("uv"), reason="uv is not installed")


@pytest.fixture
def shop(monkeypatch):
    shop = LocalPyPI(NOW)
    monkeypatch.setattr(pypi, "FILES", shop.url, raising=False)
    yield shop
    shop.close()


@pytest.fixture
def box(shop, tmp_path):
    made = []

    def make(pinned=(), checker=None):
        folder = tmp_path / f"box{len(made)}"        # nothing kept from a box before it
        made.append(folder)
        return PythonBox(str(folder), shop.index(folder / "index"), shop.flaws(folder / "flaws"), lambda: set(pinned),
                         checker, run=shop.run, clock=lambda: shop.now)
    return make


def wire(python="3.13", **installed):
    return gzip.compress(json.dumps({"schema": 1, "python": python, "platform": "aarch64", "packages": {
        n.replace("_", "-"): v for n, v in installed.items()}}, sort_keys=True).encode(), mtime=0)


def snap(python_box, **installed):
    return python_box.snapshot(wire(**installed))


def found(candidates):
    return {c.name: (c.old, c.new) for c in candidates}


def ask(python_box, held=(), **installed):
    """What this satellite can have, and what the box says about the rest."""
    s = snap(python_box, **installed)
    python_box.refresh(s)
    got = found(python_box.candidates(s, set(held)))
    return got, {b["name"]: b["reason"] for b in python_box.blocked()}


def close(tmp_path, shop, python_box, candidates, number="s1"):
    set_dir = str(tmp_path / number)
    left_out = python_box.freeze(candidates, str(tmp_path / "pool"), set_dir, shop.download)
    return set_dir, left_out


def basics(shop):
    for name in ("alpha", "beta"):
        shop.publish(name, "1.0")
        shop.publish(name, "1.1")


# ---- a week of waiting, and the only way around it

def test_a_version_waits_seven_days(shop, box):
    shop.publish("alpha", "1.0")
    shop.publish("alpha", "1.1", age=7.1)
    shop.publish("alpha", "1.2", age=6.9)

    assert ask(box(), alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})


def test_a_young_installed_version_opens_no_door(shop, box):
    """A release of ours brought 1.1. Each of the others is younger than a week, and some are older than 1.1."""
    basics(shop)
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", age=2)
    shop.publish("fresh", "2.0", age=3)
    shop.publish("fresh", "2.1", age=1)

    assert ask(box(), fresh="1.1", alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})


def test_a_young_installed_version_moves_to_one_that_waited(shop, box):
    """A correction of an old branch came out after the new branch."""
    shop.publish("fresh", "1.1", age=2)
    shop.publish("fresh", "2.0", age=30)

    assert ask(box(), fresh="1.1") == ({"fresh": ("1.1", "2.0")}, {})

    shop.publish("limit", "1.0", "fresh<2")
    basics(shop)
    assert ask(box(), fresh="1.1", limit="1.0", alpha="1.0") == (
        {"alpha": ("1.0", "1.1")}, {"fresh": "blocked by limit"})


def test_a_file_added_later_to_an_old_version_waits(shop, box):
    """The version is old, and a better file for this machine came an hour ago."""
    shop.publish("alpha", "1.0")
    shop.publish("alpha", "1.1", age=30)
    late = shop.publish("alpha", "1.1", age=0.04, tag="cp313-cp313-manylinux_2_28_aarch64")
    python_box = box()

    got = python_box.candidates(snap(python_box, alpha="1.0"), set())

    assert [c.filename for c in got] == ["alpha-1.1-py3-none-any.whl"] != [late]


def test_a_version_whose_file_for_this_machine_is_young_waits(shop, box):
    shop.publish("alpha", "1.0")
    shop.publish("alpha", "1.1", age=30, tag="cp313-cp313-manylinux_2_28_x86_64")
    shop.publish("alpha", "1.1", age=1, tag="cp313-cp313-manylinux_2_28_aarch64")

    assert ask(box(), alpha="1.0") == ({}, {})


def test_a_new_dependency_waits_too(shop, box):
    shop.publish("beta", "1.0")
    shop.publish("beta", "1.1", "helper")
    shop.publish("beta", "1.2", "helper>=0.2")
    shop.publish("helper", "0.1")
    shop.publish("helper", "0.2", age=1)

    assert ask(box(), beta="1.0") == ({"beta": ("1.0", "1.1"), "helper": ("", "0.1")}, {"beta": "blocked by the resolver"})


def test_the_lowest_version_that_ends_a_flaw_does_not_wait(shop, box):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.0.5", age=3)            # does not have the fix
    shop.publish("fresh", "1.1", age=2, yanked=True)
    shop.publish("fresh", "1.2", age=1)
    shop.publish("fresh", "1.3", age=1.5)
    shop.publish("fresh", "2.0", age=0.1)
    shop.flaw("fresh", ["1.0", "1.0.5"], "1.1")

    assert ask(box(), fresh="1.0") == ({"fresh": ("1.0", "1.2")}, {})


def test_the_fix_brings_only_the_file_that_came_with_it(shop, box):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", age=3)
    shop.publish("fresh", "1.1", age=0.1, tag="cp313-cp313-manylinux_2_28_aarch64")
    shop.flaw("fresh", ["1.0"], "1.1")
    python_box = box()

    got = python_box.candidates(snap(python_box, fresh="1.0"), set())

    assert [c.filename for c in got] == ["fresh-1.1-py3-none-any.whl"]


def test_a_fix_that_waited_already_follows_the_normal_rule(shop, box):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", age=20)
    shop.publish("fresh", "1.2", age=8)
    shop.publish("fresh", "1.3", age=1)
    shop.flaw("fresh", ["1.0"], "1.1")

    assert ask(box(), fresh="1.0") == ({"fresh": ("1.0", "1.2")}, {})


def test_an_old_version_of_another_branch_that_has_the_flaw_is_no_fix(shop, box):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "2.0", age=20)
    shop.publish("fresh", "1.5", age=1)
    shop.publish("fresh", "2.1", age=0.5)
    shop.flaw("fresh", ["1.0", "2.0"], "1.5", "2.1")

    assert ask(box(), fresh="1.0") == ({"fresh": ("1.0", "1.5")}, {})


def test_a_fix_that_does_not_fit_is_told_and_the_others_go_on(shop, box):
    """It needs a library of today: nothing but the fix itself skips the wait."""
    basics(shop)
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", "helper", age=1)
    shop.publish("helper", "0.1", age=1)
    shop.flaw("fresh", ["1.0"], "1.1")
    shop.publish("other", "1.0")
    shop.publish("other", "1.1", age=1)
    shop.flaw("other", ["1.0"], "1.1", number=2)

    assert ask(box(), fresh="1.0", other="1.0", alpha="1.0") == (
        {"alpha": ("1.0", "1.1"), "other": ("1.0", "1.1")}, {"fresh": "fix 1.1 blocked by the resolver"})


def test_a_fix_outside_a_declared_limit_names_who_blocks(shop, box):
    shop.publish("pipecat-ai", "1.0", "pillow<13")
    shop.publish("pillow", "12.0")
    shop.publish("pillow", "12.1")
    shop.publish("pillow", "13.0", age=2)
    shop.flaw("pillow", ["12.0", "12.1"], "13.0")

    assert ask(box(pinned={"pipecat-ai"}), pipecat_ai="1.0", pillow="12.0") == (
        {"pillow": ("12.0", "12.1")}, {"pillow": "fix 13.0 blocked by pipecat-ai"})


def test_no_answer_about_the_flaws_of_a_new_version_chooses_nothing_young(shop, box):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", age=1)
    shop.publish("fresh", "1.2", age=0.5)
    shop.flaw("fresh", ["1.0"], "1.1")
    shop.down = ("fresh/1.1/",)

    assert ask(box(), fresh="1.0") == ({}, {"fresh": "no answer about its flaws"})


def test_no_answer_about_the_flaws_is_a_line_of_the_source(shop, box):
    basics(shop)
    python_box = box()
    s = snap(python_box, alpha="1.0", beta="1.0")
    assert python_box.refresh(s) == []

    shop.down = ("beta/1.0/",)
    python_box = box()
    assert python_box.refresh(s) == ["PyPI flaws: no answer about beta"]


@pytest.mark.parametrize("seed", range(60))
def test_nothing_young_is_ever_installed_but_the_lowest_fix(shop, box, tmp_path, seed):
    """The property itself: invented indexes, two satellites in one set, and what each one would install. What they get
    also holds together."""
    rnd = random.Random(seed)
    names = [f"lib-{c}" for c in "abcdef"]
    versions = {n: [f"{major}.{minor}" for major in (1, 2) for minor in range(rnd.randint(1, 3))] for n in names}
    for n in names:
        for v in versions[n]:
            needs = [f"{o}{rnd.choice(['', '>=1.0', '<2', '>=2.0', '<1.1'])}" for o in names
                     if o != n and rnd.random() < 0.15]
            age, yanked = rnd.choice([0.1, 1, 3, 6.9, 7.1, 20, 60]), rnd.random() < 0.1
            for tag in rnd.sample(["py3-none-any", "cp313-cp313-manylinux_2_28_aarch64",
                                   "cp312-cp312-manylinux_2_17_aarch64"], rnd.randint(1, 2)):
                shop.publish(n, v, *needs, age=age if rnd.random() < 0.7 else rnd.choice([0.1, 5, 30]), tag=tag,
                             yanked=yanked)
        if rnd.random() < 0.4:
            fixed = rnd.choice(versions[n])
            shop.flaw(n, versions[n][:versions[n].index(fixed)], fixed)
    python_box = box()
    satellites = [snap(python_box, **{n: rnd.choice(versions[n]) for n in rnd.sample(names, rnd.randint(2, 5))})
                  for _ in range(2)]
    union = []
    for s in satellites:
        try:
            union += python_box.candidates(s, set(rnd.sample(names, rnd.choice([0, 0, 1]))))
        except pypi.Unsolvable:        # what is there today does not hold together
            pass
    set_dir, _ = close(tmp_path, shop, python_box, union)

    def lowest_fix(name, installed):
        flawed = [affected for n, affected, _ in shop.vulns if n == name and installed in affected]
        ends = [v for v in versions[name] if Version(v) > Version(installed) and flawed and v not in flawed[0]
                and any(not f["yanked"] and "cp312" not in filename
                        for filename, f in shop.of(name).items() if f["version"] == v)]
        return min(ends, key=Version, default=None)

    def allowed(c):
        file = shop.files[c.filename]
        return (not file["yanked"] and "cp312" not in c.filename and not (c.old and Version(c.new) <= Version(c.old))
                and (file["at"] <= NOW - 7 * DAY or c.old and c.new == lowest_fix(c.name, c.old)))

    assert [c for c in union if not allowed(c)] == []          # what the VM chooses
    for s in satellites:
        plan = python_box.plan(s, set_dir, set(), [])
        assert [c for c in plan.install if not allowed(c)] == []      # and what the satellite gets
        after = {**s.packages, **{c.name: c.new for c in plan.install}}
        for name, version in after.items():
            for req in map(Requirement, shop.requires[name, version]):
                holds = req.name in after and req.specifier.contains(after[req.name])
                today = s.packages.get(name) == version and not (
                    req.name in s.packages and req.specifier.contains(s.packages[req.name]))
                assert holds or today, (name, version, str(req), after)


def test_a_page_with_another_date_opens_no_door(shop, box, monkeypatch):
    """What this program keeps about a version only says what to ask; the limit of uv and the date in its answer count."""
    basics(shop)
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", age=2)
    shop.publish("fresh", "2.0", age=1)
    shop.flaw("fresh", ["1.0"], "1.1")
    page = shop.page

    def says(days):
        dates = {iso(NOW - age * DAY): iso(NOW - days * DAY) for age in (1, 2)}

        def changed(url):
            text = page(url).decode()
            for old, new in dates.items():
                text = text.replace(old, new)
            return text.encode()
        monkeypatch.setattr(shop, "page", changed)

    says(30)                # as if both had waited: uv does not give them
    got, blocked = ask(box(), fresh="1.0", alpha="1.0")
    assert got == {"alpha": ("1.0", "1.1")} and blocked == {"fresh": "fix 1.1 blocked by the resolver"}
    says(0)                 # as if both came out now: only the fix may come
    assert ask(box(), fresh="1.0", alpha="1.0") == ({"alpha": ("1.0", "1.1"), "fresh": ("1.0", "1.1")}, {})


def test_a_fix_in_a_set_is_young_for_a_satellite_that_does_not_need_it(shop, box, tmp_path):
    shop.publish("fresh", "1.0")
    shop.publish("fresh", "1.1", yanked=True)       # it has the fix, and this one got it before it was taken back
    shop.publish("fresh", "1.2", age=1)
    shop.flaw("fresh", ["1.0"], "1.1")
    python_box = box()
    flawed, other = snap(python_box, fresh="1.0"), snap(python_box, fresh="1.1")
    set_dir, _ = close(tmp_path, shop, python_box, python_box.candidates(flawed, set()))

    assert found(python_box.plan(flawed, set_dir, set(), []).install) == {"fresh": ("1.0", "1.2")}
    assert python_box.plan(other, set_dir, set(), []).install == []
    shop.now += 7 * DAY
    assert found(python_box.plan(other, set_dir, set(), []).install) == {"fresh": ("1.1", "1.2")}


# ---- what may never be chosen

def test_never_lower_than_installed(shop, box):
    shop.publish("alpha", "1.0")
    shop.publish("alpha", "2.0")
    shop.publish("limit", "1.0")
    shop.publish("limit", "1.1", "alpha<2")
    python_box = box()

    assert ask(python_box, alpha="2.0", limit="1.0") == ({}, {"limit": "blocked by the resolver"})
    assert python_box.newer("1.10", "1.9") and python_box.newer("2.0", "2.0rc1")
    assert not python_box.newer("1.0", "1.0.0") and not python_box.newer("bad version", "1.0")


def test_a_pre_release_is_never_chosen(shop, box):
    basics(shop)
    shop.publish("alpha", "2.0rc1")

    assert ask(box(), alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})        # and the rc is not "blocked"


def test_a_library_that_is_a_pre_release_today_can_move(shop, box, tmp_path):
    shop.publish("early", "0.1b1")
    shop.publish("early", "0.1b2")
    python_box = box()
    s = snap(python_box, early="0.1b1")

    got = python_box.candidates(s, set())
    set_dir, _ = close(tmp_path, shop, python_box, got)

    assert found(got) == found(python_box.plan(s, set_dir, set(), []).install) == {"early": ("0.1b1", "0.1b2")}


def test_a_yanked_version_is_never_chosen(shop, box):
    """An installed one that was taken back stays when nothing above it fits, and the others go on."""
    basics(shop)
    shop.publish("gone", "1.1", yanked=True)
    shop.publish("gone", "1.2", yanked=True)
    assert ask(box(), gone="1.1", alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})

    shop.publish("gone", "1.3")
    assert ask(box(), gone="1.1") == ({"gone": ("1.1", "1.3")}, {})

    shop.publish("limit", "1.0", "gone<1.3")
    assert ask(box(), gone="1.1", limit="1.0", alpha="1.0") == (
        {"alpha": ("1.0", "1.1")}, {"gone": "blocked by limit"})


def test_a_version_for_another_python_is_never_chosen(shop, box):
    basics(shop)
    shop.publish("alpha", "1.2", python=">=3.14")
    shop.publish("alpha", "1.3", tag="cp314-cp314-manylinux_2_28_aarch64")

    assert ask(box(), alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})


# ---- what the index does not have

def test_what_pypi_does_not_have_stays_and_never_stops_the_others(shop, box):
    basics(shop)
    shop.publish("built", "1.0", tag=None)                      # only a source package
    shop.publish("patched", "1.0")
    shop.publish("patched", "1.1")
    shop.publish("user", "1.0", "built", "our-own")             # needs two of them
    shop.publish("user", "1.1", "built", "our-own>=1")

    assert ask(box(), our_own="3.0", built="1.0", patched="1.0+ours", user="1.0", alpha="1.0") == (
        {"alpha": ("1.0", "1.1"), "user": ("1.0", "1.1")}, dict.fromkeys(("built", "our-own", "patched"), "not on PyPI"))


def test_a_version_that_pypi_took_away_moves_up(shop, box):
    basics(shop)

    assert ask(box(), alpha="0.9", beta="1.0") == ({"alpha": ("0.9", "1.1"), "beta": ("1.0", "1.1")}, {})
    assert ask(box(), alpha="9.0", beta="1.0") == ({"beta": ("1.0", "1.1")}, {"alpha": "not on PyPI"})


def test_a_library_that_stays_keeps_what_it_needs(shop, box):
    """Not even a library outside the resolve gets a neighbour that it cannot work with."""
    basics(shop)
    shop.publish("built", "1.0", "alpha<1.1", tag=None)

    assert ask(box(), built="1.0", alpha="1.0", beta="1.0") == (
        {"beta": ("1.0", "1.1")}, {"alpha": "blocked by built", "built": "not on PyPI"})


def test_a_local_version_is_not_replaced_by_the_set_of_another_satellite(shop, box, tmp_path):
    basics(shop)
    python_box = box()
    set_dir, _ = close(tmp_path, shop, python_box, python_box.candidates(snap(python_box, alpha="1.0"), set()))

    assert python_box.plan(snap(python_box, alpha="1.0+ours"), set_dir, set(), []).install == []


def test_a_library_that_only_has_source_is_never_built_for_a_satellite(shop, box):
    basics(shop)
    shop.publish("docopt", "0.6.2", tag=None)
    shop.publish("docopt", "0.6.3", tag=None)
    shop.publish("user", "1.0", "docopt")
    shop.publish("user", "1.1", "docopt")

    got, blocked = ask(box(), docopt="0.6.2", user="1.0", alpha="1.0")

    assert got == {"alpha": ("1.0", "1.1"), "user": ("1.0", "1.1")} and blocked == {"docopt": "not on PyPI"}
    assert all("--no-binary" not in cmd for cmd, _ in shop.commands)


def test_a_version_that_no_offer_can_carry_stays(shop, box):
    """The satellite refuses the whole offer for one bad version text."""
    basics(shop)
    shop.publish("epoch", "1.0")
    shop.publish("epoch", "1!1.0")

    assert ask(box(), epoch="1.0", alpha="1.0") == (
        {"alpha": ("1.0", "1.1")}, {"epoch": "its file cannot be sent"})


# ---- held and pinned

def test_a_held_library_stays_and_the_others_go_on(shop, box, tmp_path):
    basics(shop)
    python_box = box()
    s = snap(python_box, alpha="1.0", beta="1.0")

    assert found(python_box.candidates(s, {"alpha", "a-package-of-debian"})) == {"beta": ("1.0", "1.1")}
    set_dir, _ = close(tmp_path, shop, python_box, python_box.candidates(s, set()))
    assert [c.name for c in python_box.plan(s, set_dir, {"alpha"}, []).install] == ["beta"]


def test_a_held_new_dependency_keeps_what_needs_it(shop, box):
    """Up to the libraries that are installed: through a new one, and through an extra."""
    basics(shop)
    shop.publish("helper", "0.1")
    shop.publish("middle", "0.1", "helper; extra == 'fast'")
    shop.publish("gamma", "1.0")
    shop.publish("gamma", "1.1", "middle[fast]")
    shop.publish("delta", "1.0")
    shop.publish("delta", "1.1", "gamma>=1.1")
    has = {"alpha": "1.0", "gamma": "1.0", "delta": "1.0"}

    assert set(ask(box(), **has)[0]) == {"alpha", "gamma", "delta", "middle", "helper"}
    assert ask(box(), held={"helper"}, **has)[0] == {"alpha": ("1.0", "1.1")}


def test_a_held_library_that_is_missing_today_stops_nobody(shop, box):
    """What needs it is installed without it already."""
    basics(shop)
    shop.publish("user", "1.0", "helper")
    shop.publish("helper", "0.1")

    assert ask(box(), held={"helper"}, user="1.0", alpha="1.0") == ({"alpha": ("1.0", "1.1")}, {})


def test_a_pinned_library_stays(shop, box):
    basics(shop)
    shop.flaw("alpha", ["1.0"], "1.1")

    assert ask(box(pinned={"Alpha"}), alpha="1.0", beta="1.0")[0] == {"beta": ("1.0", "1.1")}


# ---- what the box tells

def test_the_look_says_who_blocks(shop, box, tmp_path):
    basics(shop)
    shop.publish("pipecat-ai", "1.0", "pillow<13")
    for version in ("12.0", "12.1", "13.0"):
        shop.publish("pillow", version)
    python_box = box(pinned={"pipecat-ai"})
    s = snap(python_box, pipecat_ai="1.0", pillow="12.0")
    python_box.refresh(s)

    got = python_box.candidates(s, set())

    assert found(got) == {"pillow": ("12.0", "12.1")}                  # it moves inside the limit
    assert python_box.blocked() == [{"name": "pillow", "reason": "blocked by pipecat-ai"}]
    assert close(tmp_path, shop, python_box, got)[1] == []             # nothing was left out of the set


def test_the_list_is_that_of_the_last_full_look(shop, box):
    basics(shop)
    shop.publish("limit", "1.0", "alpha<1.1")
    python_box = box()
    one, two = snap(python_box, alpha="1.0", limit="1.0"), snap(python_box, own="1.0", beta="1.0")
    for s in (one, two):
        python_box.refresh(s)
    for s in (one, two):
        python_box.candidates(s, set())
    everything = [{"name": "alpha", "reason": "blocked by limit"}, {"name": "own", "reason": "not on PyPI"}]
    assert python_box.blocked() == everything

    python_box.candidates(one, {"alpha"})                              # the same look asks again, for one try
    assert python_box.blocked() == everything
    python_box.refresh(two)                                            # a new look, and only one satellite is there
    assert python_box.blocked() == everything                          # until it has an answer
    python_box.candidates(two, set())
    assert python_box.blocked() == [{"name": "own", "reason": "not on PyPI"}]


# ---- closed sets

def test_a_new_dependency_is_in_the_plan(shop, box, tmp_path):
    shop.publish("beta", "2.0")
    shop.publish("beta", "2.1", "helper[fast]>=0.1")
    shop.publish("helper", "0.1", "quick; extra == 'fast'", "slow; extra == 'full'")
    shop.publish("quick", "1.0")
    shop.publish("slow", "1.0")
    python_box = box()
    s = snap(python_box, beta="2.0")

    got = python_box.candidates(s, set())
    set_dir, _ = close(tmp_path, shop, python_box, got)
    plan = python_box.plan(s, set_dir, set(), [])

    assert found(got) == found(plan.install) == {"beta": ("2.0", "2.1"), "helper": ("", "0.1"), "quick": ("", "1.0")}
    assert {c.name: python_box.depends(c) for c in plan.install} == {"beta": ["helper", "quick"], "helper": [], "quick": []}
    assert plan.blocked is None and plan.remove == [] and not plan.reboot
    assert {c.filename for c in plan.install} == {"beta-2.1-py3-none-any.whl", "helper-0.1-py3-none-any.whl",
                                                 "quick-1.0-py3-none-any.whl"}


def test_a_library_of_another_board_is_not_in_the_plan(shop, box, tmp_path):
    basics(shop)
    shop.publish("usb-board", "1.0")
    shop.publish("usb-board", "1.1", "board-helper")
    shop.publish("board-helper", "1")
    python_box = box()
    set_dir, _ = close(tmp_path, shop, python_box,
                       python_box.candidates(snap(python_box, alpha="1.0", usb_board="1.0"), set()))

    plan = python_box.plan(snap(python_box, alpha="1.0"), set_dir, set(), [])

    assert [c.name for c in plan.install] == ["alpha"]


def two_pillows(shop, python_box, tmp_path):
    """A set of two satellites: one may have pillow 13, and pipecat of the other needs one below it."""
    basics(shop)
    shop.publish("pipecat-ai", "1.0", "pillow<13")
    for version in ("12.0", "12.1", "13.0"):
        shop.publish("pillow", version)
    shop.publish("art", "1.0")
    shop.publish("art", "1.1", "pillow>=13")
    free = snap(python_box, pillow="12.0", art="1.0", alpha="1.0")
    limited = snap(python_box, pillow="12.0", art="1.0", alpha="1.0", pipecat_ai="1.0")
    both = [*python_box.candidates(free, set()), *python_box.candidates(limited, set())]
    return free, limited, close(tmp_path, shop, python_box, both)[0], both


def test_each_satellite_gets_the_highest_version_that_fits_it(shop, box, tmp_path):
    python_box = box()
    free, limited, set_dir, _ = two_pillows(shop, python_box, tmp_path)

    assert found(python_box.plan(free, set_dir, set(), []).install) == {
        "alpha": ("1.0", "1.1"), "art": ("1.0", "1.1"), "pillow": ("12.0", "13.0")}
    assert found(python_box.plan(limited, set_dir, set(), []).install) == {
        "alpha": ("1.0", "1.1"), "pillow": ("12.0", "12.1")}


def test_only_what_cannot_fit_is_left_out(shop, box, tmp_path):
    """One library that no version of the set can satisfy does not take the others with it."""
    for name in ("two", "three"):
        shop.publish(name, "1.0")
    shop.publish("two", "2.0")
    shop.publish("one", "1.0")
    shop.publish("one", "2.0", "two>=2")
    shop.publish("three", "2.0", "two<2", "four>=5")
    shop.publish("four", "5.0")
    shop.publish("four", "1.0")
    python_box = box()
    union = [*python_box.candidates(snap(python_box, one="1.0", two="1.0"), set()),
             *python_box.candidates(snap(python_box, three="1.0", four="5.0", two="1.0"), {"two"})]
    set_dir, _ = close(tmp_path, shop, python_box, union)
    assert {c.name for c in union} == {"one", "two", "three"}

    plan = python_box.plan(snap(python_box, one="1.0", two="1.0", three="1.0", four="1.0"), set_dir, set(), [])

    assert found(plan.install) == {"one": ("1.0", "2.0"), "two": ("1.0", "2.0")}


def test_a_set_that_does_not_fit_at_all_is_blocked(shop, box, tmp_path):
    shop.publish("pipecat-ai", "1.0", "pillow<13")
    shop.publish("pillow", "12.0")
    shop.publish("pillow", "13.0")
    python_box = box()
    set_dir, _ = close(tmp_path, shop, python_box, python_box.candidates(snap(python_box, pillow="12.0"), set()))

    plan = python_box.plan(snap(python_box, pillow="12.0", pipecat_ai="1.0"), set_dir, set(), [])

    assert plan.install == [] and plan.blocked == "unsolvable:pipecat-ai needs pillow<13"


def test_a_requirement_that_is_not_met_today_blocks_nothing(shop, box, tmp_path):
    basics(shop)
    shop.publish("beta", "1.2", "alpha>=1.1")
    shop.publish("odd", "1.0", "alpha<0.5", "never-there")
    python_box = box()
    set_dir, _ = close(tmp_path, shop, python_box,
                       python_box.candidates(snap(python_box, alpha="1.0", beta="1.0"), set()))

    plan = python_box.plan(snap(python_box, alpha="1.0", beta="1.0", odd="1.0"), set_dir, set(), [])

    assert found(plan.install) == {"alpha": ("1.0", "1.1"), "beta": ("1.0", "1.2")}


def test_a_satellite_with_another_python_gets_only_files_of_its_own(shop, box, tmp_path):
    basics(shop)
    shop.publish("fast", "1.0", tag="cp313-cp313-manylinux_2_28_aarch64")
    shop.publish("fast", "1.1", tag="cp313-cp313-manylinux_2_28_aarch64")
    python_box = box()
    set_dir, _ = close(tmp_path, shop, python_box,
                       python_box.candidates(snap(python_box, fast="1.0", alpha="1.0"), set()))

    plan = python_box.plan(python_box.snapshot(wire(python="3.14", fast="1.0", alpha="1.0")), set_dir, set(), [])

    assert [c.name for c in plan.install] == ["alpha"]


def test_each_file_has_the_hash_of_the_index(shop, box, tmp_path):
    basics(shop)
    python_box = box()
    got = python_box.candidates(snap(python_box, alpha="1.0", beta="1.0"), set())

    set_dir, _ = close(tmp_path, shop, python_box, got)

    for c in got:
        with open(f"{set_dir}/pool/{c.sha256}.whl", "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == c.sha256

    def wrong(url, path, max_bytes):
        with open(path, "wb") as f:
            f.write(b"something else")

    with pytest.raises(pk.PoolError):
        python_box.freeze(got, str(tmp_path / "other-pool"), str(tmp_path / "s2"), wrong)
    assert not (tmp_path / "s2" / "index.json").exists() and not list((tmp_path / "other-pool").iterdir())


def test_no_room_no_set(shop, box, tmp_path, monkeypatch):
    basics(shop)
    python_box = box()
    got = python_box.candidates(snap(python_box, alpha="1.0"), set())
    monkeypatch.setattr(pk, "FREE_MIN", 10 ** 18)

    with pytest.raises(pk.PoolError):
        close(tmp_path, shop, python_box, got)


def test_no_answer_of_the_index_is_an_error_and_not_nothing_to_do(shop, box):
    basics(shop)
    shop.down = ("alpha/json",)
    python_box = box()
    with pytest.raises(pk.AptError, match="PyPI"):
        python_box.candidates(snap(python_box, alpha="1.0"), set())

    shop.down, shop.host = (), "http://127.0.0.1:9/"          # the pages answer, and uv gets nothing
    python_box = box()
    with pytest.raises(pk.AptError) as err:
        python_box.candidates(snap(python_box, alpha="1.0"), set())
    assert not isinstance(err.value, pypi.Unsolvable)


def test_what_a_satellite_sends_is_not_trusted(shop, box):
    python_box = box()
    good = {"schema": 1, "python": "3.13", "platform": "aarch64", "packages": {"Some_Lib": "1.0"}}
    assert python_box.installed(python_box.snapshot(gzip.compress(json.dumps(good).encode()))) == {"some-lib": "1.0"}
    for bad in ({**good, "schema": 2}, {**good, "platform": "x86_64"}, {**good, "python": "3"},
                {**good, "packages": {"../x": "1.0"}}, {**good, "packages": {"a": "1.0 ; extra"}},
                {**good, "packages": {"a" * 300: "1.0"}}, {**good, "packages": {"a": "1." + "0" * 300}},
                {**good, "packages": {f"a{n}": "1.0" for n in range(501)}}, {**good, "packages": ["a"]}):
        with pytest.raises(ValueError):
            python_box.snapshot(gzip.compress(json.dumps(bad).encode()))
    with pytest.raises(ValueError):
        python_box.snapshot(b"not gzip")


def test_the_rest_of_a_box(shop, box, tmp_path):
    basics(shop)
    python_box = box(checker=lambda record, set_dir, snaps: {"alpha": "wake scores differ"})
    s = snap(python_box, alpha="1.0")

    assert (python_box.part, python_box.suffix, python_box.tool) == ("python", ".whl", None)
    assert python_box.audit(s, None) is None and python_box.sources_of(s) == {"alpha"}
    assert python_box.bootstrap(s, str(tmp_path)) == pk.Plan()
    assert python_box.check({}, str(tmp_path), {}) == {"alpha": "wake scores differ"}
    assert box().check({}, str(tmp_path), {}) == {}


# ---- in the real System OTA

class LibSat(Sat):
    def snapshot(self):
        return wire(**{n.replace("-", "_"): v for n, v in self.installed.items()})


def test_a_look_closes_a_set_and_the_satellites_get_it(shop, box, tmp_path):
    """Look, set, offer, installation, proof; and an error is told with the name of the part."""
    basics(shop)
    shop.publish("limit", "1.0", "beta<1.1")
    world = World(tmp_path)
    world.fetch, world.flaws = shop.download, shop.flaws(tmp_path / "flaws")
    world.ota = world.lane(box(), required=())
    world.store = world.ota.store
    has = {"alpha": "1.0", "beta": "1.0", "limit": "1.0"}
    alpha, stable = LibSat(world, "sat-alpha", "alpha", has), LibSat(world, "sat-stable", "stable", has)
    for sat in (alpha, stable):
        sat.status()

    number = world.close()
    offer = alpha.status()

    assert [(i["name"], i["version"], i["filename"]) for i in offer["install"]] == [
        ("alpha", "1.1", "alpha-1.1-py3-none-any.whl")]
    assert offer["part"] == "python" and world.ota.package_file("sat-alpha", offer["install"][0]["sha256"])
    assert world.store.record(number)["blocked"] == []
    assert world.ota.box.blocked() == [{"name": "beta", "reason": "blocked by limit"}]
    assert stable.status()["action"] == "none"
    alpha.apply(offer)
    world.pass_time(48 * HOUR + 600, alpha, stable)
    assert stable.status()["set"] == number
    assert world.close() is None and world.ota.package_file("sat-alpha", offer["install"][0]["sha256"])

    shop.host = "http://127.0.0.1:9/"
    world.ota.box = box()
    world.now += DAY_S
    world.ota.look()
    errors = world.store.data["source_errors"]["sat-alpha"]
    assert errors and all(source in ("python", "PyPI", "PyPI flaws") for source in errors)


# ---- what one look may take

def test_a_source_that_did_not_answer_is_not_asked_again_in_that_look():
    asked, now = [], [0.0]

    def fetch(url):
        asked.append(url)
        raise OSError("silent") if "down" in url else Missing()
    limit = pypi.Limit(fetch, None, run=lambda cmd, timeout: timeout, clock=lambda: now[0])
    with limit.look():
        for url in ("https://down.invalid/a", "https://down.invalid/b", "https://up.invalid/a",
                    "https://up.invalid/b"):
            with pytest.raises(OSError):
                limit.fetch(url)
        assert asked == ["https://down.invalid/a", "https://up.invalid/a", "https://up.invalid/b"]
        assert limit.run([], 600) == 600
        now[0] = pypi.LOOK_MAX_S - 30
        assert limit.run([], 600) == 30
        now[0] += 30
        for late in (lambda: limit.run([], 600), lambda: limit.fetch("https://up.invalid/c"),
                     lambda: limit.download("https://up.invalid/f", "f", 1)):
            with pytest.raises(OSError, match="too long"):
                late()
    assert limit.run([], 600) == 600      # no look, no limit
    with pytest.raises(OSError, match="silent"):
        limit.fetch("https://down.invalid/c")


@pytest.mark.parametrize("code,again", [(500, True), (403, True), (429, False), (503, False), (None, False)])
def test_only_a_host_that_gives_no_answer_is_left_alone(code, again):
    asked = []

    def fetch(url):
        asked.append(url)
        err = OSError("failed")
        err.code = code
        raise err
    limit = pypi.Limit(fetch, None)
    with limit.look():
        for url in ("https://up.invalid/a", "https://up.invalid/b"):
            with pytest.raises(OSError):
                limit.fetch(url)
    assert len(asked) == (2 if again else 1)


def test_a_plan_reads_only_what_is_kept(shop, tmp_path):
    """A plan is made while a satellite waits for its answer."""
    basics(shop)
    asked = []

    def page(url):
        asked.append(url)
        return shop.page(url)
    limit = pypi.Limit(page, shop.download, run=shop.run)
    python_box = PythonBox(str(tmp_path / "box"), pypi.Index(limit.fetch, str(tmp_path / "index")),
                           pypi.PythonFlaws(limit.fetch, str(tmp_path / "flaws")), lambda: set(), run=limit.run,
                           clock=lambda: shop.now, limit=limit)
    listed = snap(python_box, alpha="1.0")
    set_dir = tmp_path / "set"
    set_dir.mkdir()

    def close(uploaded):
        (set_dir / "index.json").write_text(json.dumps({"schema": 1, "packages": [
            {"name": "alpha", "version": "1.1", "url": shop.url + "a", "sha256": "0" * 64, "size": 1,
             "filename": "alpha-1.1-py3-none-any.whl", "depends": [], "uploaded": uploaded}]}))

    def plan():
        before = len(asked)
        try:
            return [(c.name, c.new) for c in python_box.plan(listed, str(set_dir), set(), []).install]
        finally:
            assert len(asked) == before

    close(0)
    with pytest.raises(pypi.ResolveError):
        plan()                                              # nothing is kept
    python_box.candidates(listed, set())
    assert plan() == [("alpha", "1.1")]
    shutil.rmtree(tmp_path / "flaws")
    close(shop.now)                                         # young: only its flaws can say that it may come
    with pytest.raises(pypi.ResolveError):
        plan()


def test_the_late_fixes_go_in_one_run_of_uv(shop, box):
    for number, name in enumerate(("one", "two")):
        shop.publish(name, "1.0")
        shop.publish(name, "1.1", age=1)
        shop.flaw(name, ["1.0"], "1.1", number=number)

    assert ask(box(), one="1.0", two="1.0") == ({"one": ("1.0", "1.1"), "two": ("1.0", "1.1")}, {})
    assert len(shop.commands) == 2       # the normal rule, then both fixes


def test_blocked_forgets_the_lists_that_no_satellite_has(shop, box):
    basics(shop)
    python_box = box()
    with python_box.looking():
        assert ask(python_box, alpha="1.0", ours="1.0")[1] == {"ours": "not on PyPI"}
    with python_box.looking():
        pass
    assert python_box.blocked() == []


def test_a_uv_cache_over_its_limit_is_removed(box, monkeypatch):
    python_box = box()
    cache = Path(python_box.root) / "uv-cache"
    cache.mkdir(parents=True)
    (cache / "file").write_bytes(b"x" * 10)
    with python_box.looking():
        assert cache.exists()
    monkeypatch.setattr(pypi, "UV_CACHE_MAX", 9)
    with python_box.looking():
        assert not cache.exists()
