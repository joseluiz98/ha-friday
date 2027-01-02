"""System OTA orchestrator: the rules between holds, the search, the proof and the ways back (spec 2026-12-23 §5, §12).
Same world as test_system_ota_orchestrator.py: real store, rules, freeze and Notifier; false apt, flaw lists and clock.
"""
import http.client
import os
import threading
from types import SimpleNamespace

import pytest

from friday_agent_core.system_ota import DAY_S, parse_offer
from friday_server_agent.system_ota import packages as pk
from friday_server_agent.system_ota import store, web
from tests.agents.test_system_ota_orchestrator import (  # noqa: F401 (world is a fixture)
    BASE, HOUR, NOON, STEP, World, names, pair, texts, world,
)

DEAD = "program not answering"      # what the satellite says of a program that gives no answer at all


def prove(world, *sats, hours=49):
    world.pass_time(hours * HOUR, *sats)


def fault(world, sat, text="no network"):
    """A fault that lasts long enough for the way back; gives the offer."""
    sat.health = text
    sat.status()
    world.stay(10 * 60, sat)
    return sat.status()


def fail(world, sat, number=None, error="x"):
    """The satellite tries what is offered, fails its health and goes back by itself."""
    offer = sat.status()
    assert offer["action"] == "install", offer
    sat.report("went_back", number or offer["set"], error)
    sat.status()                     # sends its package list again
    return offer


def notices(world, kind):
    return [n for n in world.ota.view()["notices"] if n["kind"] == kind]


def target(world, sat_id):
    return next(t for t in world.ota.view()["targets"] if t["sat_id"] == sat_id)


def set_view(world, number):
    return next(s for s in world.ota.view()["sets"] if s["number"] == number)


# ---- C1: a set that failed does not come back under a new number

def test_nothing_closes_while_a_fault_is_judged(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    assert fault(world, alpha)["action"] == "go_back"
    world.newer(libthing1="2.0")
    assert world.close() is None
    alpha.health = "ok"
    alpha.go_back(before, None)
    alpha.status()
    new = world.close()
    assert world.held() == {"tool"} and names(alpha.status()) == ["libthing1"]
    assert [c["name"] for c in world.store.record(new)["changes"]] == ["libthing1"]
    assert stable.status()["action"] == "none"


def test_a_failure_also_fails_the_newer_set_with_the_same_change(world):
    alpha, stable, first = pair(world)
    world.sat("sat-other", "alpha")
    offer = alpha.status()
    world.newer(libthing1="2.0")
    second = world.close()
    alpha.report("went_back", offer["set"], "x")
    assert world.failed(first) and world.failed(second) and world.held() == {"tool"}
    third = world.close()
    assert [c["name"] for c in world.store.record(third)["changes"]] == ["libthing1"]


def test_a_fault_that_is_never_judged_counts_as_guilty_after_a_day(world):
    """The satellite went off, or its voice was switched off, before the way back was proved."""
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    assert fault(world, alpha)["action"] == "go_back"
    world.now += DAY_S + 60
    world.ota.watch()
    assert world.failed(number) and world.held() == {"tool"}
    world.newer(libthing1="2.0")
    stable.status()
    assert world.close()


def test_a_failure_while_apt_works_closes_nothing(world, monkeypatch):
    alpha, _, number = pair(world)
    alpha.status()
    world.newer(libthing1="2.0")
    real = pk.freeze

    def slow(*args):
        alpha.report("went_back", number, "x")
        return real(*args)

    monkeypatch.setattr(pk, "freeze", slow)
    assert world.close() is None
    monkeypatch.setattr(pk, "freeze", real)
    third = world.close()
    assert [c["name"] for c in world.store.record(third)["changes"]] == ["libthing1"]


# ---- C2: a restart in the middle of a write

def test_a_record_without_a_saved_proof_works(world, monkeypatch):
    world.flaws.severe = {"tool"}
    alpha = world.sat()
    world.newer(tool="2.0")
    real = world.store.write_record

    def cut(record):
        real(record)
        raise KeyboardInterrupt

    monkeypatch.setattr(world.store, "write_record", cut)
    with pytest.raises(KeyboardInterrupt):
        world.close()
    world.start()
    world.ota.watch()
    assert world.close() is None and world.ota.overall() != "current"
    alpha.apply(alpha.status())
    prove(world, alpha, hours=25)            # severe comes from the record
    assert world.ota.view()["sets"][0]["state"] == "stable"


@pytest.mark.parametrize("text", ["{", "[]", '{"proofs": 3, "devices": [], "held": null}'])
def test_a_corrupt_state_starts_clean(world, text):
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    with open(os.path.join(world.store.root, "state.json"), "w", encoding="utf-8") as f:
        f.write(text)
    world.start()
    world.ota.watch()
    assert world.close() is None and world.ota.view()["sets"][0]["number"] == number
    prove(world, alpha, stable)
    assert stable.status()["set"] == number


# ---- I1, D5: holds

def test_a_hold_keeps_the_highest_version(world):
    """The older set still in proof has tool 2.0; the one that failed has 3.0: 3.0 stays held."""
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    world.newer(tool="3.0")
    second = world.close()
    fail(world, alpha, second)
    assert world.failed(first) and world.store.data["held"]["tool"]["version"] == "3.0"
    assert world.close() is None and world.held() == {"tool"}


def test_only_a_strictly_newer_version_ends_a_hold(world):
    alpha, _, number = pair(world, tool="2.0+b1")
    fail(world, alpha)
    world.newer(tool="2.0")                  # another version, but older
    assert world.close() is None and world.held() == {"tool"}
    world.newer(tool="2.0+b10")
    assert world.close() and world.held() == set()


# ---- D1, D2: which alpha proves a set

def test_a_set_goes_on_while_newer_sets_come(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    prove(world, alpha, stable, hours=30)
    world.newer(libthing1="2.0")
    second = world.close()
    alpha.apply(alpha.status())
    prove(world, alpha, stable, hours=20)
    assert alpha.set == second and stable.status()["set"] == first


def test_an_alpha_without_the_change_does_not_prove_it(world):
    alpha, stable, first = pair(world)       # the alpha never installs this one
    prove(world, alpha, stable)
    assert world.store.data["proofs"][first]["healthy_s"] == 0
    assert stable.status()["action"] == "none"


def test_a_set_that_only_changes_a_stable_satellite_needs_no_promote(world):
    world.apt.upstream["only-there"] = "1.0"
    alpha = world.sat()
    stable = world.sat("sat-stable", "stable", installed={**BASE, "only-there": "1.0"})
    world.newer(only_there="2.0")
    number = world.close()
    assert alpha.status()["reason"] == "up_to_date" and stable.status()["action"] == "none"
    assert target(world, "sat-alpha")["state"] == "in_proof"
    prove(world, alpha, stable)
    assert stable.status()["set"] == number and target(world, "sat-alpha")["state"] == "current"


# ---- D3, D4, I2: the search

def search_of_two(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    fail(world, alpha)
    first = world.close()
    return alpha, stable, number, first


def test_a_group_passes_after_one_hour_and_its_set_goes_on(world):
    alpha, stable, _, first = search_of_two(world)
    one = names(alpha.status())
    alpha.apply(alpha.status())
    world.pass_time(50 * 60, alpha, stable)
    assert world.close() is None
    world.pass_time(20 * 60, alpha, stable)
    assert stable.status()["action"] == "none"          # one hour is enough for the search only
    second = world.close()
    assert second and alpha.status()["reason"] == "daily_limit"      # it holds for tries too
    world.now += DAY_S
    assert not set(names(alpha.status())) & set(one)
    alpha.apply(alpha.status())
    world.pass_time(2 * HOUR, alpha, stable)
    assert world.store.data["search"] is None
    prove(world, alpha, stable)
    assert stable.status()["set"] == second


def test_a_group_that_passed_and_fails_later_goes_back_to_the_search(world):
    alpha, stable, _, first = search_of_two(world)
    one = names(alpha.status())
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    world.pass_time(70 * 60, alpha, stable)
    assert fault(world, alpha)["action"] == "go_back"
    alpha.health = "ok"
    alpha.go_back(before, None)
    alpha.status()
    assert world.failed(first) and world.held() == set(one)
    second = world.close()
    assert second and not set(names(alpha.status())) & set(one)


def test_a_late_failure_puts_the_running_group_back_in_the_queue(world):
    """The set of the running group also has the change that failed (for the stable one): it fails without guilt."""
    alpha, stable, _, first = search_of_two(world)
    other = world.sat("sat-other", "alpha")
    one = names(other.status())
    alpha.apply(alpha.status())
    world.pass_time(70 * 60, alpha, stable)
    second = world.close()
    rest = world.store.data["search"]["group"]
    other.report("went_back", first, "x")
    other.status()
    assert world.failed(first) and world.failed(second) and world.held() == set(one)
    assert world.store.data["search"]["queue"] == [rest] and not world.store.data["search"]["set"]
    third = world.close()
    assert [c["name"] for c in world.store.record(third)["changes"]] == rest


def test_a_severe_update_joins_the_running_try(world):
    alpha, stable, _, first = search_of_two(world)
    one = names(alpha.status())
    rest = {"tool", "libthing1"} - set(one)
    alpha.apply(alpha.status())
    world.apt.upstream["dpkg-repack"] = "1.1"
    assert world.close() is None             # a normal one waits for the end of the search
    world.flaws.severe = {"dpkg-repack"}
    second = world.close()
    changed = {c["name"] for c in world.store.record(second)["changes"]}
    assert "dpkg-repack" in changed and not changed & rest
    assert world.store.data["search"]["set"] == second and world.store.data["search"]["tries"] == 1
    assert names(alpha.status()) == ["dpkg-repack"]


def test_a_normal_update_does_not_enter_a_try(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    fail(world, alpha)
    world.apt.upstream["dpkg-repack"] = "1.1"
    first = world.close()
    assert len(world.store.record(first)["changes"]) == 1
    assert world.store.record(first)["changes"][0]["name"] != "dpkg-repack"


def test_a_new_dependency_of_the_group_enters_its_try(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    fail(world, alpha)
    world.apt.deps = {"tool": ["dpkg-repack"], "libthing1": ["dpkg-repack"]}
    world.apt.upstream["dpkg-repack"] = "1.1"
    first = world.close()
    changed = {c["name"] for c in world.store.record(first)["changes"]}
    assert len(changed) == 2 and "dpkg-repack" in changed


@pytest.mark.parametrize("why", ["gone", "ill", "voice_off"])
def test_a_search_without_an_alpha_does_not_stop_the_updates(world, why):
    alpha, stable, _, first = search_of_two(world)
    suspects = {"tool", "libthing1"}
    if why == "gone":
        world.now += 8 * DAY_S
    else:
        alpha.health = "no network" if why == "ill" else "voice_off"
        alpha.status()
    stable.status()
    assert world.close() is None             # nothing new: the try stays open
    world.apt.upstream["dpkg-repack"] = "1.1"
    second = world.close()
    assert {c["name"] for c in world.store.record(second)["changes"]} == {"dpkg-repack"}
    alpha.health = "ok"
    alpha.status()
    third = world.close()                    # the search goes on
    assert {c["name"] for c in world.store.record(third)["changes"]} & suspects
    assert world.store.data["search"]["set"] == third


def test_a_look_right_after_a_report_waits_for_the_list_of_the_alpha(world):
    alpha, _, number = pair(world, tool="2.0", libthing1="2.0")
    alpha.status()
    alpha.report("went_back", number, "x")
    world.apt.upstream["dpkg-repack"] = "1.1"
    assert world.close() is None             # the alpha is there: a normal set must not go before the search
    alpha.status()
    first = world.close()
    assert world.store.data["search"]["set"] == first


def test_a_search_that_does_not_move_for_3_days_is_a_notice(world):
    alpha, stable, _, first = search_of_two(world)
    alpha.health = "no network"
    world.now += 3 * DAY_S - 60
    alpha.status()
    assert not notices(world, "search_stuck")
    world.now += 120
    assert len(notices(world, "search_stuck")) == 1


def test_a_second_alpha_with_the_same_failure_starts_no_second_search(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    other = world.sat("sat-other", "alpha")
    alpha.status()
    other.status()
    alpha.report("went_back", number, "x")
    before = [list(g) for g in world.store.data["search"]["queue"]]
    other.report("went_back", number, "x")
    assert world.store.data["search"]["queue"] == before and world.held() == set()


# ---- D8: a stop pauses the promotion from that set on

def test_a_stop_also_pauses_the_newer_sets_with_the_change(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    world.ota.action("stop", first)
    world.flaws.severe = {"libthing1"}
    world.newer(libthing1="2.0")
    second = world.close()
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    assert stable.status()["action"] == "none"
    assert set_view(world, second)["stopped_by"] == first and set_view(world, second)["state"] == "stopped"
    assert target(world, "sat-stable")["state"] == "held" and first in target(world, "sat-stable")["held"]
    assert world.ota.action("promote", second) == {"ok": False, "error": "stopped"}
    world.ota.action("resume", first)
    assert stable.status()["set"] == second and set_view(world, second)["stopped_by"] is None


def test_a_newer_version_of_a_stopped_change_is_paused_too(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    world.ota.action("stop", first)
    world.newer(tool="3.0")
    world.close()
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    assert stable.status()["action"] == "none"


def test_a_stop_leaves_the_older_set_and_other_packages_alone(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    prove(world, alpha)
    world.newer(libthing1="2.0")
    second = world.close()
    world.ota.action("stop", second)
    assert stable.status()["set"] == first


# ---- I3: a hold of one satellite ends

def test_a_stable_hold_ends_when_it_has_a_newer_set(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    fail(world, stable)
    assert target(world, "sat-stable")["state"] == "held"
    world.newer(tool="3.0")
    world.close()
    assert target(world, "sat-stable")["state"] == "held"      # closing a newer set does not end it
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    stable.apply(stable.status())
    assert target(world, "sat-stable")["state"] == "current"
    assert world.store.data["devices"]["sat-stable"]["held_sets"] == []


# ---- I4: files

def test_cleaning_keeps_what_a_stable_satellite_still_needs(world):
    alpha, stable, first = pair(world)
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    world.newer(libthing1="2.0")
    second = world.close()
    alpha.apply(alpha.status())
    prove(world, alpha)
    world.ota.action("stop", second)
    world.newer(libthing1="3.0")
    world.close()
    alpha.apply(alpha.status())              # it has the third one and had the second: only stable needs the first
    prove(world, alpha)
    world.now += 8 * DAY_S                   # the stable one was away and is not seen lately
    alpha.status()
    world.ota.look()
    kept = set(os.listdir(os.path.join(world.store.files, "sets")))
    assert first in kept
    offer = stable.status()
    assert offer["set"] == first
    assert world.ota.package_file("sat-stable", offer["install"][0]["sha256"])


def test_cleaning_keeps_the_sets_of_a_satellite_that_is_away(world):
    alpha, stable, first = pair(world)
    stable.apply(stable.status() if world.ota.action("promote", first)["ok"] else None)
    for version in ("3.0", "4.0"):
        world.newer(tool=version)
        world.ota.action("promote", world.close())
        world.now += 8 * DAY_S
        alpha.status()
        alpha.apply(alpha.status())
    world.ota.look()
    assert first in os.listdir(os.path.join(world.store.files, "sets"))


# ---- I5, I6: Telegram

def test_two_flushes_at_one_time_send_once(world):
    alpha, _, number = pair(world)
    fail(world, alpha)
    inside, go, sent = threading.Event(), threading.Event(), []

    def run(cmd, **kw):
        sent.append(cmd[-1])
        inside.set()
        go.wait(5)
        return type("R", (), {"returncode": 0})()

    world.ota.notifier._run = run
    first = threading.Thread(target=world.ota.watch)
    first.start()
    assert inside.wait(5)
    second = threading.Thread(target=world.ota.watch)
    second.start()
    second.join(0.3)
    go.set()
    first.join(5)
    second.join(5)
    assert len(sent) == 1 and world.store.data["pushes"] == []


def test_severe_without_an_alpha_is_told_once_for_each_case(world):
    world.flaws.severe = {"tool"}
    stable = world.sat("sat-stable", "stable")
    world.newer(tool="2.0")
    world.close()
    world.newer(libthing1="2.0")
    world.close()                            # a new set with the same severe change
    assert len(texts(world, "correção grave")) == 1
    world.flaws.severe = {"tool", "libthing1"}
    world.newer(libthing1="3.0")
    world.close()
    assert len(texts(world, "correção grave")) == 2
    alpha = world.sat()                      # an alpha ends the case
    world.ota.watch()
    alpha.channel = "stable"
    alpha.status()
    world.ota.watch()
    assert len(texts(world, "correção grave")) == 3


# ---- I7, M1, M2, M7: the ways back

def test_the_way_back_of_the_owner_waits_for_a_reminder_and_the_ota(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.ota.action("go_back", number, "sat-alpha")
    world.reminder = world.now + 600
    offer = alpha.status()
    assert offer["action"] == "go_back" and 590 <= offer["not_before"] <= 601
    world.busy = {"sat-alpha"}
    assert (alpha.status()["action"], alpha.status()["reason"]) == ("none", "ota")


@pytest.mark.parametrize("health, waits", [("no network", True), (DEAD, False)])
def test_a_way_back_after_a_fault_waits_unless_the_program_is_dead(world, health, waits):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.reminder = world.now + 30 * 60
    offer = fault(world, alpha, health)
    assert offer["action"] == "go_back" and (offer["not_before"] > 0) is waits


def test_a_way_back_that_is_refused_again_and_again_ends_after_a_day(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    assert fault(world, alpha)["action"] == "go_back"
    for turn in range(5):                    # dpkg in use or low voltage for some hours is no reason to give up
        assert alpha.status()["action"] == "go_back"
        alpha.report("refused", number, "low voltage")
        assert alpha.status()["action"] == "none"
        world.now += HOUR
        world.ota.watch()
    assert alpha.status()["action"] == "go_back" and world.sent == []
    world.now += 20 * HOUR
    world.ota.watch()
    assert alpha.status()["action"] == "none"
    world.ota.watch()
    assert len(texts(world, "a volta também falhou")) == 1
    assert world.failed(number) and world.held() == {"tool"} and world.ota.overall() == "error"
    prove(world, alpha, hours=2)
    assert len(texts(world, "a volta também falhou")) == 1


def test_a_refused_way_back_of_the_owner_does_not_call_the_satellite_broken(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.ota.action("go_back", number, "sat-alpha")
    for turn in range(3):
        assert alpha.status()["action"] == "go_back"
        alpha.report("refused", number, "low voltage")
        world.now += HOUR
    assert alpha.status()["action"] == "go_back"
    world.now += DAY_S
    world.ota.watch()
    assert world.sent == [f"F.R.I.D.A.Y.: oficina não conseguiu voltar atrás da atualização do sistema {number} "
                          "(low voltage) e continua com ela."]
    assert not world.failed(number) and alpha.status()["action"] == "none"


def test_an_ill_alpha_that_cannot_go_back_is_an_error_told_once(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.store.data["devices"]["sat-alpha"]["can_back"] = False
    assert fault(world, alpha)["action"] == "none"
    assert world.ota.overall() == "error"
    prove(world, alpha, hours=2)
    assert len(texts(world, "não consegue funcionar")) == 1
    alpha.health = "ok"
    alpha.status()
    assert world.ota.overall() != "error"


def test_a_way_back_without_a_number_is_for_the_set_that_goes_back(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.ota.action("go_back", number, "sat-alpha")
    alpha.status()
    alpha.report("went_back", None)
    assert world.ota.view()["history"][0]["set"] == number
    assert world.store.data["devices"]["sat-alpha"]["go_back"] is None


# ---- I8: what a report may do

def test_a_report_of_a_set_that_was_never_offered_is_only_recorded(world):
    alpha, stable, number = pair(world)
    alpha.report("went_back", number, "x")   # not offered yet
    assert not world.failed(number) and world.held() == set() and world.sent == []
    alpha.report("failed", "2020.01.01", "x")
    alpha.report("installed", "2020.01.01")
    assert target(world, "sat-alpha")["set"] is None and world.ota.overall() != "error"
    assert [e["set"] for e in world.ota.view()["history"][:2]] == ["2020.01.01"] * 2


def test_a_report_that_comes_after_a_newer_offer_still_counts(world):
    alpha, stable, first = pair(world)
    alpha.status()
    world.newer(tool="3.0")
    world.close()
    alpha.status()                           # the report of the first one was lost on the way
    alpha.report("went_back", first, "x")
    assert world.failed(first)


def test_report_ids_survive_a_restart(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("refused", number, "x", rid="r-0")
    for n in range(1, 50):
        alpha.report("refused", number, "x", rid=f"r-{n}")
    world.start()
    assert alpha.report("refused", number, "x", rid="r-0") == {"ok": True, "duplicate": True}


# ---- messages of the satellite client

def test_a_press_in_home_assistant_is_an_install_request_once(world):
    alpha, _, number = pair(world)
    world.auto = False
    assert alpha.status()["reason"] == "auto_off"
    offer = alpha.status(install_requested=True)
    assert offer["set"] == number and offer["manual"] is True
    alpha.report("went_back", number, "x")
    assert world.held() == {"tool"}
    assert not world.store.data["devices"]["sat-alpha"]["install_requested"]
    alpha.status(install_requested=True)     # the same press
    assert not world.store.data["devices"]["sat-alpha"]["install_requested"]
    alpha.status()
    alpha.status(install_requested=True)     # a new one
    events = [e for e in world.store.events() if e["result"] == "install_requested"]
    assert len(events) == 2


def test_a_repeated_press_does_not_clear_the_hold_of_a_set_that_went_back(world):
    alpha, stable, number = pair(world)
    world.ota.action("promote", number)
    assert stable.status(install_requested=True)["set"] == number
    stable.report("went_back", number, "x")
    assert stable.status(install_requested=True)["action"] == "none"
    assert world.store.data["devices"]["sat-stable"]["held_sets"] == [number]
    stable.status()
    assert stable.status(install_requested=True)["set"] == number


def test_a_press_stays_when_apt_could_not_make_the_plan(world, monkeypatch):
    """The satellite forgets it with this answer, so the server keeps it: the owner presses one time."""
    alpha, _, number = pair(world)
    world.auto = False

    def plan(*args):
        raise pk.AptError("no answer")

    real = world.apt.plan
    monkeypatch.setattr(world.apt, "plan", plan)
    assert alpha.status(install_requested=True)["reason"] == "plan_failed"
    monkeypatch.setattr(world.apt, "plan", real)
    offer = alpha.status()
    assert (offer["action"], offer["set"], offer["manual"]) == ("install", number, True)


def test_a_press_is_only_for_the_set_of_that_moment(world, monkeypatch):
    """apt gives no plan for days, and then another set closes that the owner never saw."""
    alpha, _, number = pair(world)
    world.auto = False
    real = world.apt.plan
    monkeypatch.setattr(world.apt, "plan", lambda *args: (_ for _ in ()).throw(pk.AptError("no answer")))
    assert alpha.status(install_requested=True)["reason"] == "plan_failed"
    world.stay(DAY_S, alpha)
    world.newer(libthing1="2.0")
    second = world.close()
    monkeypatch.setattr(world.apt, "plan", real)
    offer = alpha.status()
    assert (offer["action"], offer["reason"], offer["latest"]) == ("none", "auto_off", second)
    assert alpha.status(install_requested=True)["manual"] is True      # a press for this one


def test_a_press_with_nothing_to_install_is_not_for_a_later_set(world):
    alpha = world.sat()
    world.auto, alpha.health = False, "voice_off"
    assert alpha.status(install_requested=True)["reason"] == "voice_off"
    world.newer(tool="2.0")
    world.close()
    alpha.health = "ok"
    assert alpha.status()["reason"] == "auto_off"


def test_a_press_that_an_older_release_saved_is_for_the_set_that_is_there(world, monkeypatch):
    """That state has no set of the press. The update of the server must not lose the press, nor keep it for ever."""
    alpha, _, number = pair(world)
    world.auto = False
    world.busy.add("sat-alpha")
    assert alpha.status(install_requested=True)["reason"] == "ota"
    world.store.data["devices"]["sat-alpha"].pop("pressed_set", None)
    world.store.save()
    world.start()
    world.busy.clear()
    offer = alpha.status()
    assert (offer["set"], offer["manual"]) == (number, True)
    world.newer(libthing1="2.0")
    world.close()
    assert alpha.status()["reason"] == "auto_off"


def test_a_press_without_a_possible_installation_is_over(world, monkeypatch):
    alpha, _, number = pair(world)
    real = world.apt.plan
    monkeypatch.setattr(world.apt, "plan", lambda *args: pk.Plan(blocked="removes:tool"))
    assert alpha.status(install_requested=True)["reason"] == "blocked"
    monkeypatch.setattr(world.apt, "plan", real)
    world.newer(tool="3.0")
    world.close()
    assert alpha.status(install_requested=True)["manual"] is False


def test_a_press_keeps_the_reminder_rule(world):
    alpha, _, number = pair(world)
    world.reminder = world.now + 600
    assert alpha.status(install_requested=True)["not_before"] > 0


def test_voice_off_is_not_a_fault_and_gets_no_offer(world):
    alpha, stable, number = pair(world)
    alpha.health = "voice_off"
    assert alpha.status()["reason"] == "voice_off"
    alpha.health = "ok"
    alpha.apply(alpha.status())
    alpha.health = "voice_off"
    done = world.store.data["proofs"][number]["healthy_s"]
    prove(world, alpha, stable, hours=2)
    assert world.store.data["proofs"][number]["healthy_s"] == done
    assert alpha.status()["action"] == "none" and world.sent == [] and not world.failed(number)
    assert target(world, "sat-alpha")["health"] == "voice_off"
    assert target(world, "sat-alpha")["reason"] == "voice_off"


def test_a_real_offer_passes_the_shared_parser_with_its_notes(world):
    world.flaws.security = {"tool"}
    many = {f"pkg{i:03}": "1.0" for i in range(110)}
    world.apt.upstream.update(many)
    alpha = world.sat(installed={**BASE, **many})
    world.apt.upstream.update({n: "2.0" for n in many}, tool="2.0")
    world.close()
    raw = world.ota.status(alpha.message())
    assert parse_offer(raw)["notes"] == raw["notes"] and len(raw["notes"]) == 111
    assert {"name": "tool", "old": "1.0", "new": "2.0", "security": True} in raw["notes"]


# ---- the view

def test_a_plan_that_cannot_be_made_is_in_the_view(world, monkeypatch):
    alpha, _, number = pair(world)

    def broken(*args):
        raise pk.AptError("no answer")

    monkeypatch.setattr(world.apt, "plan", broken)
    assert alpha.status()["reason"] == "plan_failed"
    assert target(world, "sat-alpha")["reason"] == "plan_failed"
    assert target(world, "sat-alpha")["state"] == "waiting"


def test_the_reason_of_a_block_is_in_the_view_and_goes_away_with_the_target(world, monkeypatch):
    alpha, _, number = pair(world)
    real = world.apt.plan
    monkeypatch.setattr(world.apt, "plan", lambda *a: pk.Plan(blocked="removes:tool"))
    assert alpha.status()["reason"] == "blocked"
    shown = target(world, "sat-alpha")
    assert (shown["state"], shown["blocked"]) == ("held", "removes:tool")
    world.ota.action("stop", number)
    alpha.status()
    assert target(world, "sat-alpha")["blocked"] is None
    monkeypatch.setattr(world.apt, "plan", real)
    world.ota.action("resume", number)
    world.newer(tool="3.0")
    world.close()
    alpha.apply(alpha.status())
    assert target(world, "sat-alpha")["state"] == "in_proof"


def test_a_source_error_is_one_line_for_each_source_without_our_paths(world):
    alpha = world.sat()
    source = "http://extra.example.invalid/repo trixie"
    world.apt.errors = [f"{source}: bad file /var/lib/friday-system-ota/boxes/1/lists/x"]
    world.close()
    world.now += DAY_S + 60
    alpha.status()
    world.apt.errors = [f"{source}: 503 from file:/var/lib/friday-system-ota/tmp"]
    world.close()
    (notice,) = notices(world, "source_error")
    assert source in notice["detail"] and "503" in notice["detail"] and "friday-system-ota" not in notice["detail"]


def test_a_refresh_that_raises_names_its_source(world, monkeypatch):
    alpha = world.sat()

    def refresh(snap):
        raise pk.AptError("http://deb.debian.org/debian trixie: apt left no package list")

    monkeypatch.setattr(world.apt, "refresh", refresh)
    world.newer(tool="2.0")
    assert world.close() is None
    world.now += DAY_S + 60
    alpha.status()
    (notice,) = notices(world, "source_error")
    assert "no package list" in notice["detail"]


def test_a_set_that_changes_nothing_here_leaves_the_satellite_current(world):
    world.apt.upstream["only-there"] = "1.0"
    alpha = world.sat(installed={**BASE, "only-there": "1.0"})
    stable = world.sat("sat-stable", "stable")
    world.newer(only_there="2.0")
    world.ota.action("promote", world.close())
    assert stable.status()["reason"] == "up_to_date"
    assert target(world, "sat-stable")["state"] == "current"


# ---- threads, downloads, long files

def test_the_plans_stand_two_threads(world):
    alpha, stable, number = pair(world)
    world.ota.action("promote", number)
    errors = []

    def ask(sat):
        try:
            for turn in range(30):
                world.ota.install(sat.id)
                world.ota.status(sat.message())
        except Exception as err:  # noqa: BLE001
            errors.append(err)

    threads = [threading.Thread(target=ask, args=(s,)) for s in (alpha, stable, alpha, stable)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []


def test_a_broken_http_answer_is_an_error_of_the_source(monkeypatch, tmp_path):
    def urlopen(*args, **kw):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(web.urllib.request, "urlopen", urlopen)
    with pytest.raises(OSError):
        web.fetch_page("http://example.invalid/x")
    with pytest.raises(OSError):
        web.download("http://example.invalid/x", str(tmp_path / "f"), 10)


def test_the_view_reads_only_the_end_of_the_events(world, monkeypatch):
    world.sat()
    for n in range(3000):
        world.store.event(sat_id="sat-alpha", set=None, result=f"r{n}", error="e" * 200)
    events = world.store.events()
    assert len(events) == 200 and events[-1]["result"] == "r2999"
    with open(os.path.join(world.store.root, "events.ndjson"), encoding="utf-8") as f:
        assert sum(1 for _ in f) >= 3000
    monkeypatch.setattr(store, "EVENTS_READ", 1000)
    assert 0 < len(world.store.events()) < 5


def test_six_tries_name_the_room_when_only_one_satellite_is_concerned(world):
    many = {f"pkg{i:03}": "1.0" for i in range(100)}
    world.apt.upstream.update(many)
    alpha = world.sat(installed={**BASE, **many})
    world.sat("sat-stable", "stable")
    world.apt.upstream.update({n: "2.0" for n in many})
    world.close()
    for _ in range(7):
        fail(world, alpha)
        world.now += DAY_S
        alpha.status()
        world.close()
    (text,) = texts(world, "depois de 6 tentativas")
    assert "retido em oficina nas" in text


# ---- N1: only the alpha that a version failed on clears it for stable

def two_alphas(world):
    """The second alpha and the stable one have a package that the first alpha does not have."""
    world.apt.upstream["other"] = "1.0"
    more = {**BASE, "other": "1.0"}
    return (world.sat(), world.sat("sat-other", "alpha", installed=more),
            world.sat("sat-stable", "stable", installed=more))


def live(world, hours, sats, bad=lambda sat, offer: None):
    """The satellites live on: each installs what it is offered, or `bad` gives the result that it reports."""
    end, looked = world.now + hours * HOUR, 0
    while world.now < end:
        world.now += STEP
        if world.now - looked >= HOUR:
            world.ota.look()
            looked = world.now
        for sat in sats:
            offer = sat.status()
            if offer["action"] == "install":
                result = bad(sat, offer)
                if result:
                    sat.report(result, offer["set"], "boom")
                else:
                    sat.apply(offer)
        world.ota.watch()


def test_a_version_that_broke_an_alpha_never_reaches_stable_through_another_one(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0", libthing1="2.0")
    world.close()
    good.apply(good.status())
    bad.report("failed", bad.status()["set"], "boom")
    bad.health = "no network"
    world.newer(other="2.0")
    live(world, 120, [good, bad, stable])
    assert (stable.installed["tool"], stable.installed["libthing1"]) == ("1.0", "1.0")
    assert notices(world, "search_stuck") and target(world, "sat-stable")["state"] == "held"
    world.apt.upstream["dpkg-repack"] = "1.1"          # the other updates go on
    good.installed["other"] = "2.0"
    live(world, 60, [good, stable])
    assert stable.installed["dpkg-repack"] == "1.1" and stable.installed["tool"] == "1.0"
    world.newer(tool="3.0")                            # and so does a newer version
    live(world, 60, [good, stable])
    assert (stable.installed["tool"], stable.installed["libthing1"]) == ("3.0", "1.0")


def test_a_group_does_not_pass_before_its_own_alpha_installed_it(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0", libthing1="2.0")
    world.close()
    good.apply(good.status())
    fail(world, bad)
    first = world.close()
    for _ in range(60):
        world.now += STEP
        good.status()
        bad.status()                                   # it is offered the try, and does not start it
        assert world.store.data["search"]["set"] == first
    bad.apply(bad.status())
    world.pass_time(70 * 60, good, bad)
    assert first and world.store.data["search"]["set"] is None
    live(world, 80, [good, bad, stable])
    assert (stable.installed["tool"], stable.installed["libthing1"]) == ("2.0", "2.0")


def test_a_version_waits_for_an_alpha_that_became_stable(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0")
    number = world.close()
    good.apply(good.status())
    bad.status()
    bad.channel = "stable"                             # N8: the offer was for an alpha
    bad.status()
    bad.report("went_back", number, "boom")
    live(world, 60, [good, bad, stable])
    assert world.failed(number) and stable.installed["tool"] == bad.installed["tool"] == "1.0"


def test_a_failure_of_a_stable_offer_stays_there_when_the_channel_changes(world):
    alpha, stable, number = pair(world)
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    stable.status()
    stable.channel = "alpha"
    stable.installing = True
    stable.status()
    stable.installing = False
    stable.report("went_back", number, "x")
    assert not world.failed(number)


def test_promote_wins_over_a_failure_of_an_alpha(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0", libthing1="2.0")
    world.close()
    good.apply(good.status())
    fail(world, bad)
    attempt = world.close()
    one = world.store.data["search"]["group"]
    assert world.ota.action("promote", attempt)["ok"]
    assert set(one) <= set(names(stable.status()))


# ---- N2: a second satellite fails on other packages of the same set

def test_a_second_failure_of_a_set_adds_its_own_packages(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0", other="2.0")
    first = world.close()
    good.status()
    assert set(names(bad.status())) == {"tool", "other"}
    good.report("went_back", first, "x")
    good.status()
    world.apt.upstream["libthing1"] = "2.0"
    second = world.close()                             # has `other`, that is not a suspect yet
    assert second
    bad.report("failed", first, "x")
    bad.health = "no network"
    assert world.failed(second)
    live(world, 100, [good, bad, stable])
    assert (stable.installed["tool"], stable.installed["other"]) == ("1.0", "1.0")
    assert stable.installed["libthing1"] == "2.0"


# ---- N3: no verdict, because the satellite is off

def test_a_satellite_that_is_off_keeps_its_way_back(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    assert fault(world, alpha)["action"] == "go_back"
    world.pass_time(DAY_S + HOUR, stable)
    assert world.failed(number) and world.sent == [] and world.ota.overall() != "error"
    world.newer(libthing1="2.0")
    assert world.close()                               # it blocks nobody
    assert alpha.status()["action"] == "go_back"
    alpha.health = "ok"
    alpha.go_back(before, None)
    alpha.status()
    world.ota.watch()
    assert len(world.sent) == 1 and "voltou atrás" in world.sent[0]
    assert alpha.status()["action"] != "go_back"


# ---- N4, N5: the button

def test_go_back_is_refused_from_the_offer_to_the_result(world):
    alpha, _, first = pair(world)
    alpha.apply(alpha.status())
    world.newer(libthing1="2.0")
    second = world.close()
    refused = {"ok": False, "error": "installing"}
    offer = alpha.status()
    assert world.ota.action("go_back", None, "sat-alpha") == refused
    assert not target(world, "sat-alpha")["can_go_back"]
    alpha.installing = True
    alpha.status()
    assert world.ota.action("go_back", None, "sat-alpha") == refused
    alpha.installing = False
    alpha.apply(offer)
    assert world.ota.action("go_back", None, "sat-alpha") == {"ok": True}
    assert alpha.status()["set"] == second and alpha.set == second


def test_a_pending_way_back_is_the_reason_in_the_view(world):
    world.reminder = world.now + 600
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.store.data["devices"]["sat-alpha"]["reason"] = "reminder"       # the answer before the owner pressed
    assert world.ota.action("go_back", None, "sat-alpha")["ok"]
    assert target(world, "sat-alpha")["reason"] == "owner"


@pytest.mark.parametrize("end", ["done", "refused"])
def test_the_reason_of_a_way_back_ends_with_it(world, end):
    alpha, _, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    world.ota.action("go_back", None, "sat-alpha")
    assert alpha.status()["action"] == "go_back"
    if end == "done":
        alpha.go_back(before, None)
    else:
        alpha.report("refused", number, "low voltage")
        world.now += DAY_S
        world.ota.watch()
    assert target(world, "sat-alpha")["reason"] is None        # before its next status


def test_a_satellite_that_is_off_is_away_in_the_view(world):
    world.sat()
    seen = world.now
    world.now += DAY_S
    assert (target(world, "sat-alpha")["last_seen"], target(world, "sat-alpha")["away"]) == (seen, False)
    world.now += 1
    assert target(world, "sat-alpha")["away"] is True


def test_go_back_also_holds_the_newer_sets_with_the_same_change(world):
    alpha, stable, first = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    world.newer(libthing1="2.0")
    second = world.close()
    assert world.ota.action("go_back", None, "sat-alpha")["ok"]
    alpha.status()
    alpha.go_back(before, None)
    assert alpha.status()["action"] == "none"
    assert set_view(world, second)["state"] == "held"
    world.newer(tool="3.0")
    assert world.close() and alpha.status()["action"] == "install"


# ---- N6: an alpha that cannot install the try

@pytest.mark.parametrize("why", ["blocked", "plan_failed", "refused", "never_idle"])
def test_an_alpha_that_cannot_try_does_not_stop_the_updates(world, monkeypatch, why):
    alpha, stable, _, first = search_of_two(world)
    if why == "refused":
        for _ in range(3):
            alpha.status()
            alpha.report("refused", first, "no space")
            world.now += HOUR
    elif why == "never_idle":
        alpha.status()
        world.now += 3 * DAY_S
    else:
        def plan(*args):
            if why == "blocked":
                return pk.Plan(blocked="removes:tool")
            raise pk.AptError("no answer")
        monkeypatch.setattr(world.apt, "plan", plan)
    alpha.status()
    stable.status()
    world.apt.upstream["dpkg-repack"] = "1.1"
    second = world.close()
    assert [c["name"] for c in world.store.record(second)["changes"]] == ["dpkg-repack"]


def test_a_try_that_was_put_aside_goes_on_with_the_same_set(world):
    alpha, stable, _, first = search_of_two(world)
    alpha.health = "no network"
    alpha.status()
    assert world.close() is None and world.store.data["search"]["set"] is None
    alpha.health = "ok"
    alpha.status()
    assert world.close() is None
    assert world.store.data["search"]["set"] == first and world.store.data["search"]["tries"] == 1


# ---- N7: an alpha that is broken and has no way back

def test_a_set_stays_out_of_stable_while_it_breaks_an_alpha(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0")
    first = world.close()
    good.apply(good.status())
    bad.apply(bad.status())
    world.store.data["devices"]["sat-other"]["can_back"] = False
    bad.health = "no network"
    prove(world, good, bad, stable, hours=60)
    assert not world.failed(first) and world.ota._proofs()[first].healthy_s >= 48 * HOUR
    assert stable.status()["action"] == "none" and set_view(world, first)["state"] == "held"
    bad.health = "ok"
    bad.status()
    assert stable.status()["set"] == first


# ---- N9, N10: once

def test_a_newer_version_may_cure_a_broken_alpha_and_is_not_barred(world):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0")
    world.close()
    bad.apply(bad.status())
    world.store.data["devices"]["sat-other"]["can_back"] = False
    fault(world, bad)
    world.newer(tool="3.0")
    second = world.close()
    good.apply(good.status())
    prove(world, good, bad, stable)
    assert stable.status()["set"] == second


def test_a_health_that_goes_up_and_down_is_told_once(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.store.data["devices"]["sat-alpha"]["can_back"] = False
    for _ in range(3):
        fault(world, alpha)
        assert world.ota.overall() == "error"
        alpha.health = "ok"
        alpha.status()
    world.ota.watch()
    assert len(world.sent) == 1


@pytest.mark.parametrize("with_number", [True, False])
def test_a_late_report_of_a_way_back_is_only_recorded(world, with_number):
    alpha, _, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    fault(world, alpha)
    alpha.installed, alpha.set, alpha.health = before, None, "ok"
    alpha.status()
    history = list(world.store.data["devices"]["sat-alpha"]["history"])
    world.newer(tool="3.0")
    newer = world.close()
    alpha.status()
    alpha.report("went_back", number if with_number else None)
    world.ota.watch()
    assert len(world.sent) == 1 and not world.failed(newer)
    assert world.store.data["devices"]["sat-alpha"]["history"] == history
    assert world.ota.view()["history"][0]["set"] == number


# ---- a doubt always has a way out, and a stop stops only its own packages

def test_a_stop_on_the_open_try_does_not_stop_the_other_updates(world):
    alpha, stable, _, first = search_of_two(world)
    group = world.store.data["search"]["group"]
    world.ota.action("stop", first)
    alpha.status()
    world.apt.upstream["dpkg-repack"] = "1.1"
    live(world, 60, [alpha, stable])                   # the other group is tried, then the normal set closes
    assert alpha.installed["dpkg-repack"] == "1.1" and alpha.installed[group[0]] == "1.0"
    assert world.store.data["search"]["queue"] == [group] and not world.store.data["search"]["set"]
    world.ota.action("resume", first)
    live(world, 60, [alpha, stable])
    assert world.store.data["search"] is None and stable.installed[group[0]] == "2.0"


@pytest.mark.parametrize("how", ["refused", "back_failed", "install_failed"])
def test_an_alpha_that_is_well_again_on_the_version_clears_its_doubt(world, how):
    alpha, stable, number = pair(world)
    offer = alpha.status()
    if how == "install_failed":
        alpha.installed["tool"], alpha.set = "2.0", number
        alpha.report("failed", number, "boom")
    else:
        alpha.apply(offer)
        assert fault(world, alpha)["action"] == "go_back"
        for _ in range(3 if how == "refused" else 1):
            alpha.report("refused" if how == "refused" else "failed", number, "low voltage")
        world.now += DAY_S
        world.ota.watch()
    assert world.failed(number) and world.store.data["devices"]["sat-alpha"]["doubts"]
    alpha.health = "ok"
    alpha.status()
    world.pass_time(50 * 60, alpha, stable)
    assert world.store.data["devices"]["sat-alpha"]["doubts"]
    world.pass_time(20 * 60, alpha, stable)
    assert not world.store.data["devices"]["sat-alpha"]["doubts"] and world.held() == set()
    live(world, 60, [alpha, stable])
    assert stable.installed["tool"] == "2.0"


def test_two_packages_of_a_doubt_that_was_cleared_reach_stable(world):
    alpha, stable, number = pair(world, tool="2.0", libthing1="2.0")
    offer = alpha.status()
    alpha.installed.update(tool="2.0", libthing1="2.0")
    alpha.set = number
    alpha.report("failed", number, "boom")
    live(world, 60, [alpha, stable])
    assert (stable.installed["tool"], stable.installed["libthing1"]) == ("2.0", "2.0") and offer


def test_a_lost_report_of_a_way_back_does_not_hide_the_next_failure(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    fault(world, alpha)
    alpha.installed, alpha.set = dict(before), None
    alpha.status()                                     # its report never comes
    world.stay(10 * 60, alpha)
    alpha.status()                                     # still ill: the set is free again
    alpha.health = "ok"
    assert alpha.status()["set"] == number
    alpha.report("went_back", number, "x")
    assert world.failed(number) and world.store.data["devices"]["sat-alpha"]["doubts"]


def test_go_back_right_after_the_offer_is_made_is_refused(world, monkeypatch):
    alpha, _, _ = pair(world)
    alpha.apply(alpha.status())
    world.newer(libthing1="2.0")
    world.close()
    answers, real = [], world.ota._offer

    def offer(sat_id):
        out = real(sat_id)
        answers.append(world.ota.action("go_back", None, sat_id))
        return out

    alpha.status()
    world.store.data["devices"]["sat-alpha"]["offer_open"] = False
    monkeypatch.setattr(world.ota, "_offer", offer)
    assert world.ota.status(alpha.message())["action"] == "install"
    assert answers == [{"ok": False, "error": "installing"}]


@pytest.mark.parametrize("way_back", [False, True])
def test_a_report_that_could_not_be_used_counts_when_it_comes_again(world, monkeypatch, way_back):
    alpha, _, number = pair(world)
    offer = alpha.status()
    if way_back:
        alpha.apply(offer)
        fault(world, alpha)
    result, real = "failed" if way_back else "went_back", world.store.record

    def broken(number):
        raise OSError("disk")

    monkeypatch.setattr(world.store, "record", broken)
    with pytest.raises(OSError):
        alpha.report(result, number, "x", rid="r-1")
    monkeypatch.setattr(world.store, "record", real)
    assert alpha.report(result, number, "x", rid="r-1") == {"ok": True}
    assert world.failed(number) and world.store.data["devices"]["sat-alpha"]["doubts"]


def test_an_alpha_that_is_silent_after_a_reboot_doubts_the_set(world):
    world.apt.reboot = True
    alpha, stable, number = pair(world)
    other = world.sat("sat-other", "alpha")
    other.apply(other.status())
    alpha.status()
    alpha.installing = True
    alpha.status()
    world.now += 16 * 60
    world.ota.watch()
    assert world.failed(number) and world.ota.overall() == "error"
    prove(world, other, stable, hours=8 * 24)
    assert stable.status()["action"] == "none"
    alpha.installing, alpha.installed["tool"], alpha.set = False, "2.0", number
    live(world, 60, [alpha, other, stable])            # it is back, and well
    assert stable.installed["tool"] == "2.0"


def test_an_alpha_does_not_doubt_a_package_that_it_does_not_have(world):
    good, bad, stable = two_alphas(world)
    world.newer(other="2.0")
    first = world.close()                              # nothing for the first alpha, and still in proof
    world.newer(tool="2.0")
    world.close()
    fail(world, good)
    assert world.failed(first) and list(world.store.data["devices"]["sat-alpha"]["doubts"]) == ["tool 2.0"]
    live(world, 60, [good, bad, stable])
    assert stable.installed["other"] == "2.0" and stable.installed["tool"] == "1.0"


@pytest.mark.parametrize("why", ["gone", "stable"])
def test_an_alpha_can_clear_its_doubt_when_another_doubter_is_gone(world, why):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0", libthing1="2.0")
    number = world.close()
    good.status()
    bad.status()
    fail(world, good)
    bad.report("went_back", number, "x")
    if why == "stable":
        bad.channel = "stable"
        bad.status()
    else:
        world.now += 8 * DAY_S
    live(world, 80, [good, stable])
    assert good.installed["tool"] == good.installed["libthing1"] == "2.0"
    assert not world.store.data["devices"]["sat-alpha"]["doubts"]
    assert stable.installed["tool"] == stable.installed["libthing1"] == "1.0"     # the other one still doubts them
    ready = [s["number"] for s in world.ota.view()["sets"] if s["can_promote"] and s["state"] == "held"]
    assert ready and world.ota.action("promote", ready[0]) == {"ok": True}        # the owner can answer for it
    assert stable.status()["set"] == ready[0]


# ---- the owner's way out

@pytest.mark.parametrize("why", ["gone", "stable"])
def test_a_failed_set_can_be_promoted_when_nobody_can_clear_it(world, why):
    good, bad, stable = two_alphas(world)
    world.newer(tool="2.0")
    number = world.close()
    fail(world, bad)
    refused = {"ok": False, "error": "failed"}
    assert world.ota.action("promote", number) == refused and not set_view(world, number)["can_promote"]
    if why == "gone":
        world.pass_time(6 * DAY_S, good, stable)
        assert world.ota.action("promote", number) == refused
        world.now += DAY_S + HOUR
        good.status()
    else:
        bad.channel = "stable"
        bad.status()
    stable.status()
    world.ota.look()                                   # the cleaning keeps its files
    assert set_view(world, number)["can_promote"]
    assert world.ota.action("promote", number) == {"ok": True}
    offer = stable.status()
    assert offer["set"] == number and names(offer) == ["tool"] and world.held() == set()
    assert world.ota.package_file("sat-stable", offer["install"][0]["sha256"])


def test_can_promote_says_what_the_action_does(world):
    alpha, stable, number = pair(world)
    assert set_view(world, number)["can_promote"]
    world.ota.action("stop", number)
    assert not set_view(world, number)["can_promote"]
    assert world.ota.action("promote", number) == {"ok": False, "error": "stopped"}


def test_the_reason_of_a_way_back_ends_when_the_satellite_left_the_set(world):
    alpha, _, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    fault(world, alpha)
    assert target(world, "sat-alpha")["reason"] == "fault"
    alpha.go_back(before, None)
    alpha.status()                                     # still ill: the verdict takes 10 minutes
    assert world.store.data["devices"]["sat-alpha"]["go_back"]
    assert target(world, "sat-alpha")["reason"] == "up_to_date"


def test_a_set_that_the_owner_went_back_from_cannot_be_promoted(world):
    alpha, stable, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    world.ota.action("go_back", None, "sat-alpha")
    alpha.status()
    alpha.go_back(before, None)
    assert world.ota.action("promote", number) == {"ok": False, "error": "failed"}
    assert not set_view(world, number)["can_promote"]
    assert not world.store.data["proofs"][number]["promoted"]


# ---- a package that a satellite cannot repack has no way back

def cannot(sat, name):
    """The helper refuses a set that changes this package."""
    offer = sat.status()
    assert name in names(offer), offer
    sat.report("refused", offer["set"], f"cannot repack {name}", stage="back")
    sat.status()
    return offer


def test_a_full_card_holds_no_package(world):
    alpha, _, number = pair(world)
    alpha.status()
    alpha.report("refused", number, "no space", stage="check")
    alpha.status()
    assert world.close() is None and target(world, "sat-alpha")["held"] == []
    assert not world.store.data["cannot_repack"] and not world.failed(number) and world.sent == []
    world.now += HOUR
    assert alpha.status()["set"] == number


def test_a_package_without_a_way_back_is_held_and_the_rest_goes_on(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    world.flaws.severe = {"libthing1"}
    cannot(alpha, "tool")
    second = world.close()
    assert [c["name"] for c in world.store.record(second)["changes"]] == ["libthing1"]
    assert not world.failed(first) and world.store.data["search"] is None
    assert not world.store.data["devices"]["sat-alpha"]["doubts"]
    held = {"name": "tool", "version": "2.0", "since": NOON, "reason": "no_way_back"}
    assert set_view(world, first)["held"] == set_view(world, second)["held"] == [held]
    assert target(world, "sat-alpha")["held"] == ["tool"] and target(world, "sat-alpha")["state"] == "held"
    offer = alpha.status()                             # at once: it does not wait an hour as after a refusal
    assert (offer["set"], names(offer)) == (second, ["libthing1"])
    alpha.apply(offer)
    assert world.close() is None                       # and no set after set
    prove(world, alpha, stable)
    assert names(stable.status()) == ["libthing1"]


def test_the_hold_without_a_way_back_ends_with_another_version(world):
    alpha, stable, _ = pair(world, tool="2.0", libthing1="2.0")
    cannot(alpha, "tool")
    world.close()
    alpha.apply(alpha.status())
    world.newer(tool="3.0")
    assert world.close() is None                       # a newer version there does not help here
    alpha.installed["tool"] = "1.1"                    # by hand
    alpha.status()
    third = world.close()
    assert target(world, "sat-alpha")["held"] == [] and names(alpha.status()) == ["tool"]
    assert alpha.status()["set"] == third


def test_the_hold_without_a_way_back_ends_when_the_satellite_is_gone(world):
    alpha, stable, _ = pair(world, tool="2.0", libthing1="2.0")
    cannot(alpha, "tool")
    world.close()
    world.now += 8 * DAY_S
    stable.status()
    number = world.close()
    assert "tool" in {c["name"] for c in world.store.record(number)["changes"]}
    assert target(world, "sat-stable")["held"] == []


def test_a_set_that_cannot_go_without_the_package_is_refused_with_the_notice(world):
    alpha, stable, number = pair(world)
    for _ in range(4):
        alpha.status()
        alpha.report("refused", number, "cannot repack tool", stage="back")
        alpha.status()
        assert world.close() is None
        world.now += HOUR
    assert notices(world, "refused")[0]["detail"] == "cannot repack tool"
    assert target(world, "sat-alpha")["state"] == "held" and not world.failed(number)


def test_a_stable_satellite_waits_for_the_set_without_the_package(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    alpha.apply(alpha.status())
    prove(world, alpha, stable)
    cannot(stable, "tool")
    second = world.close()
    assert stable.status()["action"] == "none" and target(world, "sat-stable")["state"] == "held"
    prove(world, alpha, stable)
    assert (stable.status()["set"], names(stable.status())) == (second, ["libthing1"])


def test_a_failure_does_not_blame_a_package_that_had_no_way_back(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    cannot(alpha, "tool")
    world.close()
    fail(world, alpha)
    assert list(world.store.data["devices"]["sat-alpha"]["doubts"]) == ["libthing1 2.0"]
    assert world.held() == {"libthing1"}


def days(world, count, sat, name, stuck=True):
    """The satellite lives on, and refuses each set that changes the package while it is `stuck`. Gives the days on which
    it refused."""
    refused = []
    for day in range(count):
        for _ in range(3):
            world.ota.look()
            offer = sat.status()
            if offer["action"] == "install" and name in names(offer) and stuck:
                sat.report("refused", offer["set"], f"cannot repack {name}", stage="back")
                refused.append(day)
            elif offer["action"] == "install":
                sat.apply(offer)
            sat.status()
        world.ota.watch()
        world.now += DAY_S
    return refused


def test_a_cause_that_passed_ends_the_hold_without_a_way_back(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    cannot(alpha, "tool")
    days(world, 6, alpha, "tool", stuck=False)
    assert alpha.installed["libthing1"] == "2.0" and alpha.installed["tool"] == "1.0"
    days(world, 3, alpha, "tool", stuck=False)
    assert alpha.installed["tool"] == "2.0" and target(world, "sat-alpha")["held"] == []
    assert world.store.data["cannot_repack"] == {}


def test_a_package_that_is_really_stuck_is_tried_each_week_and_told_after_14_days(world):
    world.apt.upstream["other"] = "1.0"
    alpha = world.sat(installed={**BASE, "other": "1.0"})
    world.newer(tool="2.0", libthing1="2.0")
    world.close()
    cannot(alpha, "tool")
    since = world.store.data["cannot_repack"]["tool"]["since"]
    for week in range(3):                              # something else comes each week, so the sets go on without it
        world.newer(other=f"{week + 2}.0")
        refused = days(world, 7, alpha, "tool")
        assert alpha.installed["other"] == f"{week + 2}.0"
        assert week == 0 or refused and refused[0] == 0
    assert world.store.data["cannot_repack"]["tool"]["since"] == since
    assert texts(world, "14 dias") == [
        "F.R.I.D.A.Y.: tool está retido há 14 dias nas atualizações do sistema. Motivo: o satélite não consegue guardar "
        "uma cópia da versão atual para voltar atrás."]
    assert [n["since"] for n in notices(world, "held_14_days")] == [since]


def test_a_severe_flaw_tries_the_package_at_once_and_once_for_each_version(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    world.flaws.severe = {"tool"}
    cannot(alpha, "tool")                              # this version was tried
    second = world.close()
    assert world.store.record(second)["severe"] is False
    alpha.apply(alpha.status())
    assert world.close() is None
    for version in ("3.0", "4.0"):
        world.newer(tool=version, libthing1=version)
        number = world.close()
        assert world.store.record(number)["severe"] and "tool" in names(alpha.status())
        cannot(alpha, "tool")
        rest = world.close()                           # refused again: held again, and the rest goes on
        assert [c["name"] for c in world.store.record(rest)["changes"]] == ["libthing1"]
        assert world.close() is None
        alpha.apply(alpha.status())
        world.now += DAY_S                             # the daily limit is for the normal sets
        alpha.status()
    world.newer(tool="5.0")
    assert world.close()
    alpha.apply(alpha.status())                        # the cause has passed
    assert alpha.installed["tool"] == "5.0"
    alpha.status()
    world.ota.watch()
    assert world.store.data["cannot_repack"] == {}


def test_a_normal_newer_version_does_not_try_the_package_before_a_week(world):
    alpha, stable, first = pair(world, tool="2.0", libthing1="2.0")
    cannot(alpha, "tool")
    world.close()
    alpha.apply(alpha.status())
    world.newer(tool="3.0")
    assert world.close() is None


# ---- each refused try is reported

def test_the_same_refusal_in_a_row_is_one_line_of_the_history(world):
    alpha, stable, number = pair(world)
    for error in ("dpkg is in use", "dpkg is in use", "dpkg is in use", "low voltage", "dpkg is in use"):
        alpha.status()
        alpha.report("refused", number, error, stage="check")
        world.now += HOUR
    lines = [e["error"] for e in world.ota.view()["history"] if e["result"] == "refused"]
    assert lines == ["dpkg is in use", "low voltage", "dpkg is in use"]
    assert len([e for e in world.store.events() if e["result"] == "refused"]) == 5
    assert len(notices(world, "refused")) == 1


# ---- packages that need each other are tried together

def tied(world, monkeypatch):
    """apt installs these two only together, as when each needs the exact version of the other."""
    pair_, real = {"tool", "libthing1"}, world.apt._changes

    def changes(snap, available, held, required):
        found = real(snap, available, held, required)
        return [c for c in found if c.name not in pair_] if held & pair_ else found

    monkeypatch.setattr(world.apt, "_changes", changes)


@pytest.mark.parametrize("known", [True, False])
def test_packages_that_need_each_other_are_not_separated_for_ever(world, monkeypatch, known):
    tied(world, monkeypatch)
    if known:
        world.apt.deps = {"tool": ["libthing1"], "libthing1": ["tool"]}
    world.apt.upstream["other"] = "1.0"
    more = {**BASE, "other": "1.0"}
    alpha, stable = world.sat(installed=more), world.sat("sat-stable", "stable", installed=more)
    world.newer(tool="2.0", libthing1="2.0", other="2.0")
    number = world.close()
    fail(world, alpha)
    world.ota._note_cannot_repack("sat-alpha", "tool", world.ota._offered(
        world.store.data["devices"]["sat-alpha"], number))
    live(world, 30, [alpha, stable])                   # one of the two cannot be tried now
    assert alpha.installed["tool"] == alpha.installed["libthing1"] == "1.0"
    if known:
        assert ["libthing1", "tool"] in [sorted(g) for g in world.store.data["search"]["queue"]]
    world.now += 7 * DAY_S                             # its way back is tried again
    alpha.status()
    live(world, 80, [alpha, stable])
    assert alpha.installed["tool"] == alpha.installed["libthing1"] == "2.0"
    assert stable.installed == alpha.installed and world.store.data["search"] is None


def test_packages_that_only_go_together_and_fail_are_held_in_the_end(world, monkeypatch):
    tied(world, monkeypatch)                           # and no dependency says so
    alpha, stable, _ = pair(world, tool="2.0", libthing1="2.0")
    live(world, 24 * 8, [alpha, stable], bad=lambda sat, offer: "went_back" if "tool" in names(offer) else None)
    assert world.held() == {"tool", "libthing1"} and world.store.data["search"] is None
    assert stable.installed["tool"] == "1.0"


# ---- the silence after a reboot

def test_the_time_that_the_server_was_off_is_not_silence_of_the_satellite(world):
    world.apt.reboot = True
    alpha, _, number = pair(world)
    offer = alpha.status()
    alpha.installing = True
    alpha.status()
    world.now += 3 * HOUR                              # a power cut of the server
    world.start()
    world.ota.watch()
    world.now += 14 * 60
    world.ota.watch()
    assert world.sent == [] and not world.failed(number) and world.ota.overall() != "error"
    alpha.installing = False
    alpha.apply(offer)
    assert target(world, "sat-alpha")["state"] == "in_proof"


def test_a_satellite_that_stays_silent_after_a_start_of_the_server_is_told(world):
    world.apt.reboot = True
    alpha, _, number = pair(world)
    alpha.status()
    alpha.installing = True
    alpha.status()
    world.now += 3 * HOUR
    world.start()
    world.now += 16 * 60
    world.ota.watch()
    assert world.failed(number) and len(texts(world, "não respondeu")) == 1


# ---- final review, 24/12

@pytest.mark.parametrize("reboot", [False, True])
def test_silence_in_any_installation_is_told_and_keeps_the_set_from_stable(world, reboot):
    world.apt.reboot = reboot
    alpha, stable, number = pair(world)
    other = world.sat("sat-other", "alpha")
    other.apply(other.status())
    alpha.status()
    alpha.installing = True
    alpha.status()
    world.now += 16 * 60
    world.ota.watch()
    assert len(texts(world, "não respondeu")) == 1 and world.failed(number)
    prove(world, other, stable, hours=8 * 24)
    assert stable.status()["action"] == "none"


def test_silence_in_a_way_back_names_the_set_that_it_leaves(world):
    alpha, _, number = pair(world)
    alpha.apply(alpha.status())
    world.newer(libthing1="2.0")
    newer = world.close()
    world.busy = {"sat-alpha"}                         # the newer set is not offered
    alpha.status()
    world.busy = set()
    world.ota.action("go_back", number, "sat-alpha")
    assert alpha.status()["action"] == "go_back"
    alpha.installing = True
    alpha.status()
    world.now += 16 * 60
    world.ota.watch()
    assert len(texts(world, number + ".")) == 1 and newer != number


def test_a_satellite_that_was_off_had_no_fault_meanwhile(world):
    alpha, _, _ = pair(world)
    alpha.apply(alpha.status())
    alpha.health = "no wake word loaded"
    alpha.status()
    world.now += 3 * HOUR                              # off
    assert alpha.status()["action"] == "none"          # it starts, and is not ready yet
    world.pass_time(9 * 60, alpha)
    assert alpha.status()["action"] == "none"
    world.pass_time(61, alpha)
    assert alpha.status()["action"] == "go_back"


def test_a_satellite_that_was_off_after_the_way_back_frees_no_set(world):
    alpha, _, number = pair(world)
    before = dict(alpha.installed)
    alpha.apply(alpha.status())
    assert fault(world, alpha)["action"] == "go_back"
    alpha.go_back(before, None)
    alpha.status()
    world.now += 3 * HOUR
    alpha.status()
    assert world.store.data["devices"]["sat-alpha"]["go_back"]
    alpha.health = "ok"
    alpha.status()
    assert world.failed(number) and world.held() == {"tool"}


@pytest.mark.parametrize("auto", [True, False])
def test_a_bootstrap_does_not_use_up_the_press(world, auto):
    world.auto = auto
    alpha = world.sat(installed={"tool": "1.0", "libthing1": "1.0"})
    world.newer(tool="2.0")
    world.close()
    offer = alpha.status(install_requested=True)
    assert offer["kind"] == "bootstrap" and offer["manual"] is True
    normal = alpha.apply(offer)
    assert (normal["action"], normal["kind"], normal["manual"]) == ("install", "set", True)
    alpha.apply(normal)
    world.newer(libthing1="2.0")
    world.close()
    assert alpha.status()["manual"] is False


def test_a_press_brings_the_tool_back_when_the_set_is_there(world):
    """Somebody removed it: there is no set to install after the bootstrap."""
    alpha = world.sat(installed={"tool": "1.0", "libthing1": "1.0"})
    world.newer(tool="2.0")
    world.close()
    alpha.apply(alpha.apply(alpha.status()))
    del alpha.installed["dpkg-repack"]
    world.auto = False
    assert alpha.status()["reason"] == "auto_off"
    offer = alpha.status(install_requested=True)
    assert (offer["kind"], offer["manual"]) == ("bootstrap", True)


def test_the_first_package_list_asks_for_a_look(world):
    wakes = []
    world.ota._wake = lambda: wakes.append(world.store.data["devices"]["sat-alpha"]["snapshot_sha"])
    alpha = world.sat()
    assert len(wakes) == 1 and wakes[0]                # the look can use the list now
    alpha.installed["tool"] = "1.1"
    alpha.status()
    assert len(wakes) == 1


def test_a_disk_that_is_almost_full_closes_no_set(world, monkeypatch):
    alpha = world.sat()
    world.newer(tool="2.0")
    monkeypatch.setattr(pk.shutil, "disk_usage", lambda path: SimpleNamespace(free=pk.FREE_MIN))
    assert world.close() is None and world.store.numbers() == []
    pool = world.store.pool
    assert not os.path.isdir(pool) or not os.listdir(pool)     # nothing was downloaded
    world.now += 25 * HOUR
    alpha.status()
    assert world.close() is None
    assert "3 GB" in notices(world, "source_error")[0]["detail"]
    monkeypatch.undo()
    assert world.close()
