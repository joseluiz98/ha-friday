"""System OTA pure rules on the VM (plan 2026-12-23 Task 3): proof time, channels, held sets, limits.

Each test feeds the rules with the VM clock in seconds; no test reads a real clock.
"""
import pytest

from friday_server_agent.system_ota import proof as pr
from friday_agent_core import system_ota as c

H = 3600
D = 24 * H


def feed(p, start, seconds, alpha_ok, step=300):
    """A report every `step` seconds from `start` for `seconds`; returns the proof and the end time."""
    for k in range(0, seconds + 1, step):
        p = pr.tick(p, alpha_ok, start + k)
    return p, start + seconds


# --- proof ---------------------------------------------------------------------------------------

def test_alpha_off_does_not_count():
    p, t = feed(pr.Proof(), 0, 20 * H, True)
    p, t = feed(p, t, 30 * H, False)
    p, t = feed(p, t, 20 * H, True)
    assert p.healthy_s == 40 * H
    assert not pr.complete(p)


def test_a_gap_longer_than_five_minutes_does_not_count():
    p = pr.tick(pr.Proof(), True, 0)
    p = pr.tick(p, True, 10 * 60)
    assert p.healthy_s == 0
    assert p.started_at == 0


def test_started_at_is_the_first_healthy_report():
    p = pr.tick(pr.Proof(), False, 0)
    assert p.started_at is None
    p = pr.tick(p, True, 100)
    assert p.started_at == 100


def test_normal_set_completes_at_48_h():
    p, t = feed(pr.Proof(), 0, 48 * H - 300, True)
    assert not pr.complete(p)
    p, t = feed(p, t, 300, True)
    assert pr.complete(p)


def test_severe_needs_24_h():
    p, t = feed(pr.Proof(severe=True), 0, 23 * H, True)
    assert not pr.complete(p)
    p, t = feed(p, t, H, True)
    assert pr.complete(p)
    q, _ = feed(pr.Proof(severe=False), 0, 24 * H, True)
    assert not pr.complete(q)


def test_newer_set_does_not_restart_the_older_one():
    old, t = feed(pr.Proof(), 0, 10 * H, True)
    proofs = {"2027.01.05": old}
    proofs["2027.01.06"] = pr.tick(pr.Proof(), True, t)  # the newer set starts later
    old, _ = feed(proofs["2027.01.05"], t, 10 * H, True)
    proofs["2027.01.05"] = old
    assert proofs["2027.01.05"].started_at == 0
    assert proofs["2027.01.05"].healthy_s == 20 * H
    assert proofs["2027.01.06"].started_at == t


# --- channels ------------------------------------------------------------------------------------

SETS = ["2027.01.05", "2027.01.06", "2027.01.07"]
NOW = 100 * D


def test_stable_gets_the_newest_complete_proof():
    done = pr.Proof(healthy_s=48 * H)
    part = pr.Proof(healthy_s=10 * H)
    assert pr.target_for("stable", SETS, {"2027.01.05": done, "2027.01.06": part}, set()) == "2027.01.05"
    assert pr.target_for("stable", SETS, {"2027.01.05": done, "2027.01.06": pr.Proof(healthy_s=48 * H)},
                         set()) == "2027.01.06"


def test_two_alphas_both_get_it_at_once():
    devices = {"sat-a": {"channel": "alpha", "last_seen": NOW},
               "sat-b": {"channel": "alpha", "last_seen": NOW - H},
               "sat-c": {"channel": "stable", "last_seen": NOW}}
    assert pr.alphas(devices, NOW) == ["sat-a", "sat-b"]
    assert pr.target_for("alpha", SETS, {}, set()) == "2027.01.07"


def test_alpha_takes_the_newest_not_held_failed_or_stopped():
    proofs = {"2027.01.07": pr.Proof(failed=True), "2027.01.06": pr.Proof(stopped=True)}
    assert pr.target_for("alpha", SETS, proofs, set()) == "2027.01.05"
    assert pr.target_for("alpha", SETS, {}, {"2027.01.07"}) == "2027.01.06"


def test_no_alpha_waits_until_promoted():
    proofs = {"2027.01.07": pr.Proof(healthy_s=10 * H)}
    assert pr.target_for("stable", SETS, proofs, set()) is None
    proofs["2027.01.07"] = pr.Proof(healthy_s=10 * H, promoted=True)
    assert pr.target_for("stable", SETS, proofs, set()) == "2027.01.07"


def test_record_not_seen_for_7_days_is_not_an_alpha():
    devices = {"sat-old": {"channel": "alpha", "last_seen": NOW - c.ALPHA_SEEN_S - 60},
               "sat-new": {"channel": "alpha", "last_seen": NOW - 6 * D}}
    assert pr.alphas(devices, NOW) == ["sat-new"]


def test_held_set_is_never_a_target():
    proofs = {"2027.01.07": pr.Proof(promoted=True), "2027.01.06": pr.Proof(promoted=True)}
    assert pr.target_for("stable", SETS, proofs, {"2027.01.07"}) == "2027.01.06"


def test_stopped_set_never_reaches_stable():
    p, _ = feed(pr.Proof(stopped=True), 0, 10 * H, True)
    assert not pr.complete(p)
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": p}, set()) is None
    promoted = pr.Proof(stopped=True, promoted=True, healthy_s=10 * H)
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": promoted}, set()) is None


# --- failures ------------------------------------------------------------------------------------

def test_failure_during_two_proofs_holds_both():
    sets = ["2027.01.06", "2027.01.07"]
    proofs = {"2027.01.06": pr.Proof(started_at=0, healthy_s=10 * H),
              "2027.01.07": pr.Proof(started_at=5 * H, healthy_s=5 * H)}
    guilty = pr.suspects(["2027.01.07"], proofs, sets)
    assert guilty == ["2027.01.06", "2027.01.07"]
    assert pr.target_for("alpha", sets, proofs, set(guilty)) is None


def test_failure_does_not_hold_a_complete_older_set():
    sets = ["2027.01.06", "2027.01.07"]
    proofs = {"2027.01.06": pr.Proof(healthy_s=48 * H), "2027.01.07": pr.Proof(healthy_s=H)}
    assert pr.suspects(["2027.01.07"], proofs, sets) == ["2027.01.07"]


# --- limits and splits ---------------------------------------------------------------------------

def test_third_installation_of_the_day_waits():
    assert not pr.may_install([NOW - 3600, NOW - 1800], NOW, severe=False)
    assert pr.may_install([NOW - 3600], NOW, severe=False)
    assert pr.may_install([NOW - D - 60, NOW - 3600], NOW, severe=False)


def test_severe_ignores_the_limit():
    assert pr.may_install([NOW - 3600, NOW - 1800], NOW, severe=True)


def test_split_keeps_a_package_with_its_dependency():
    first, second = pr.split(["libA", "libB", "libC", "libD"], {"libA": {"libB"}, "libC": {"libOutside"}})
    assert ("libA" in first) == ("libB" in first)
    assert sorted(first + second) == ["libA", "libB", "libC", "libD"]
    assert first and second


# --- fix round 1 -----------------------------------------------------------------------------------

def test_a_stopped_set_never_reaches_stable_even_when_complete_or_promoted():
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": pr.Proof(stopped=True, healthy_s=48 * H)},
                         set()) is None
    promoted = pr.Proof(stopped=True, promoted=True, healthy_s=48 * H)
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": promoted}, set()) is None


def test_a_resumed_set_reaches_stable_again():
    resumed = pr.Proof(stopped=False, healthy_s=48 * H)
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": resumed}, set()) == "2027.01.06"


def test_a_stopped_complete_older_set_is_still_held_with_a_failure():
    sets = ["2027.01.06", "2027.01.07"]
    proofs = {"2027.01.06": pr.Proof(stopped=True, healthy_s=48 * H),
              "2027.01.07": pr.Proof(started_at=0, healthy_s=H)}
    assert pr.suspects(["2027.01.07"], proofs, sets) == ["2027.01.06", "2027.01.07"]


def test_a_failed_set_never_reaches_stable_even_when_complete_or_promoted():
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": pr.Proof(failed=True, healthy_s=48 * H)},
                         set()) is None
    promoted = pr.Proof(failed=True, promoted=True)
    assert pr.target_for("stable", ["2027.01.06"], {"2027.01.06": promoted}, set()) is None


def test_the_proof_counts_while_one_alpha_is_healthy_and_another_is_sick():
    # alpha_ok is "at least one alpha satellite is on and healthy on this set now", over all alphas.
    states = {"sat-sick": "sick", "sat-ok": "ok"}
    p = pr.Proof()
    for k in range(0, 2 * H + 1, 300):
        p = pr.tick(p, any(s == "ok" for s in states.values()), k)
    assert p.healthy_s == 2 * H


def test_the_proof_pauses_when_no_alpha_is_healthy():
    p = pr.Proof()
    for k in range(0, 2 * H + 1, 300):
        p = pr.tick(p, any(s == "ok" for s in {"sat-sick": "sick", "sat-off": "off"}.values()), k)
    assert p.healthy_s == 0


def test_an_unknown_channel_is_refused():
    with pytest.raises(ValueError, match="channel"):
        pr.target_for("beta", ["2027.01.06"], {}, set())


def test_a_day_old_installation_no_longer_counts():
    # exactly 24 h old: out of the window; 1 s younger: still in it
    assert pr.may_install([NOW - c.DAY_S, NOW - c.DAY_S + 1], NOW, severe=False) is True
    assert pr.may_install([NOW - c.DAY_S, NOW - c.DAY_S + 1, NOW - c.DAY_S + 2], NOW, severe=False) is False
    assert pr.may_install([NOW - c.DAY_S, NOW - 3600], NOW, severe=False) is True


def test_a_split_of_one_package_cannot_divide():
    assert pr.split(["libA"], {}) == (["libA"], [])


def test_a_split_of_tied_packages_cannot_divide():
    assert pr.split(["libA", "libB"], {"libA": {"libB"}}) == (["libA", "libB"], [])


def test_a_stop_pauses_itself_and_the_newer_sets_with_one_of_its_packages():
    packages = {"2027.01.05": {"libA"}, "2027.01.06": {"libA", "libB"}, "2027.01.07": {"libB", "libC"},
                "2027.01.08": {"libC"}}
    proofs = {n: pr.Proof(promoted=True, stopped=n == "2027.01.06") for n in packages}
    paused = pr.paused(proofs, packages.get)
    assert paused == {"2027.01.06": "2027.01.06", "2027.01.07": "2027.01.06"}
    assert pr.target_for("stable", ["2027.01.05", "2027.01.06", "2027.01.07"], proofs, set(paused)) == "2027.01.05"
