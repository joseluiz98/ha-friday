"""System OTA shared contract (plan 2026-12-23 Task 3): constants, set numbers and wire checks.

The names of the test data are invented; the values are the ones of the plan's Global Constraints.
"""
import fnmatch
from datetime import date

import pytest

from friday_agent_core import system_ota as c

HOUR = 3600
DAY = 24 * HOUR


def _status(**over):
    d = {
        "sat_id": "sat-test-1", "channel": "alpha", "set": "2027.01.06.2",
        "packages_sha256": "a" * 64, "board": "pi3", "model": "Test model",
        "health": "ok", "installing": False, "booted_at_boot_id": "boot-1",
    }
    d.update(over)
    return d


def _item(**over):
    d = {"name": "dpkg-repack", "version": "1.0+deb12u1", "sha256": "b" * 64, "size": 1234,
         "url": "/v1/system/file/2027.01.06.2/dpkg-repack_1.0_all.deb"}
    d.update(over)
    return d


def _offer(**over):
    d = {"action": "install", "set": "2027.01.06.2", "kind": "set", "install": [_item()],
         "remove": [], "reboot": False, "manual": False, "not_before": 0, "reason": "",
         "latest": "2027.01.06.2", "notes": []}
    d.update(over)
    return d


def _report(**over):
    d = {"id": "rep-1", "sat_id": "sat-test-1", "set": "2027.01.06.2", "part": "packages",
         "result": "installed", "stage": "install", "error": None}
    d.update(over)
    return d


# --- set numbers ---------------------------------------------------------------------------------

def test_first_number_of_the_day_is_the_date():
    assert c.next_number(date(2027, 1, 6), []) == "2027.01.06"


def test_next_number_after_the_first_one_of_the_day():
    assert c.next_number(date(2027, 1, 6), ["2027.01.06.1"]) == "2027.01.06.2"


def test_next_number_counts_past_nine():
    assert c.next_number(date(2027, 1, 6), ["2027.01.06.9"]) == "2027.01.06.10"


def test_next_number_ignores_other_days():
    assert c.next_number(date(2027, 1, 6), ["2027.01.05", "2027.01.05.3"]) == "2027.01.06"


def test_number_key_orders_suffix_numerically():
    assert c.number_key("2027.01.06.10") > c.number_key("2027.01.06.9")
    assert c.number_key("2027.01.06") < c.number_key("2027.01.06.1")
    assert c.number_key("2027.01.06.1") == (2027, 1, 6, 1)


@pytest.mark.parametrize("bad", ["2027-01-06", "2027.1.6", "2027.01.06.", "2027.01.06.x", "", "2027.01.06 "])
def test_number_key_refuses_a_bad_number(bad):
    with pytest.raises(ValueError):
        c.number_key(bad)


# --- constants -----------------------------------------------------------------------------------

def test_constants_have_the_plan_values():
    assert c.LOOK_S == 6 * HOUR
    assert c.IDLE_S == 30 * 60
    assert c.REMINDER_GUARD_S == HOUR
    assert c.DAILY_LIMIT == 2
    assert c.PROOF_S == 48 * HOUR
    assert c.PROOF_SEVERE_S == 24 * HOUR
    assert c.PROOF_GAP_S == 5 * 60
    assert c.ALPHA_SEEN_S == 7 * DAY
    assert c.FAULT_S == 10 * 60
    assert c.HEALTH_LIMIT_S == 3 * 60
    assert c.HEALTH_AFTER_BOOT_S == 10 * 60
    assert c.NO_SAFE_MOMENT_S == 3 * DAY
    assert c.HELD_S == 14 * DAY
    assert c.GUILTY_TRIES == 6
    assert c.NO_ANSWER_S == 15 * 60


def test_boot_packages_are_the_kernel_and_firmware_patterns():
    expected = ["linux-image-*", "linux-headers-*", "linux-base*", "linux-kbuild-*",
                "raspi-firmware", "firmware-*", "bluez-firmware", "rpi-eeprom"]
    assert tuple(expected) == c.BOOT_PACKAGES
    assert fnmatch.fnmatch("linux-image-6.12.0-rpi-v8", "linux-image-*")
    assert not fnmatch.fnmatch("python3-numpy", "linux-image-*")


# --- wire: status --------------------------------------------------------------------------------

def test_status_keeps_the_wire_fields_and_drops_unknown_ones():
    out = c.parse_status(_status(extra_field="x", another={"a": 1}))
    assert out == _status()


def test_status_accepts_no_set_yet():
    assert c.parse_status(_status(set=None))["set"] is None


def test_status_refuses_a_bad_set_number_by_name():
    with pytest.raises(ValueError, match="set"):
        c.parse_status(_status(set="2027-01-06"))


def test_status_refuses_a_bad_sha256_by_name():
    with pytest.raises(ValueError, match="packages_sha256"):
        c.parse_status(_status(packages_sha256="A" * 64))
    with pytest.raises(ValueError, match="packages_sha256"):
        c.parse_status(_status(packages_sha256="a" * 63))


def test_status_refuses_an_unknown_channel():
    with pytest.raises(ValueError, match="channel"):
        c.parse_status(_status(channel="beta"))


def test_status_refuses_a_missing_field_by_name():
    d = _status()
    del d["installing"]
    with pytest.raises(ValueError, match="installing"):
        c.parse_status(d)


def test_status_refuses_a_text_where_a_yes_no_is_due():
    with pytest.raises(ValueError, match="installing"):
        c.parse_status(_status(installing="yes"))


def test_status_limits_free_text():
    out = c.parse_status(_status(model="m" * 1000, health="h" * 1000))
    assert len(out["model"]) == c.FREE_TEXT_MAX and len(out["health"]) == c.FREE_TEXT_MAX


# --- wire: report --------------------------------------------------------------------------------

def test_report_keeps_the_wire_fields_and_drops_unknown_ones():
    assert c.parse_report(_report(junk=1)) == _report()


def test_report_refuses_an_unknown_result_by_name():
    with pytest.raises(ValueError, match="result"):
        c.parse_report(_report(result="maybe"))


def test_report_refuses_another_part_by_name():
    with pytest.raises(ValueError, match="part"):
        c.parse_report(_report(part="python"))


def test_report_limits_error_text():
    out = c.parse_report(_report(result="failed", error="e" * 900))
    assert len(out["error"]) == c.FREE_TEXT_MAX


def test_report_refuses_a_bad_satellite_id_by_name():
    with pytest.raises(ValueError, match="sat_id"):
        c.parse_report(_report(sat_id="../etc"))


# --- wire: offer ---------------------------------------------------------------------------------

def test_offer_keeps_the_wire_fields_and_drops_unknown_ones():
    out = c.parse_offer(_offer(junk=True, install=[_item(extra="x")]))
    assert out == _offer()


def test_offer_bootstrap_is_a_kind_of_its_own():
    assert c.parse_offer(_offer(kind="bootstrap"))["kind"] == "bootstrap"


def test_offer_go_back_needs_its_set():
    assert c.parse_offer(_offer(action="go_back", install=[]))["action"] == "go_back"
    with pytest.raises(ValueError, match="set"):
        c.parse_offer(_offer(action="go_back", set=None))


def test_offer_none_has_no_set_and_no_kind():
    out = c.parse_offer(_offer(action="none", set=None, kind=None, install=[], latest=None))
    assert out["action"] == "none" and out["set"] is None


def test_offer_refuses_an_unknown_action_by_name():
    with pytest.raises(ValueError, match="action"):
        c.parse_offer(_offer(action="reinstall"))


def test_offer_refuses_a_bad_package_name_by_name():
    with pytest.raises(ValueError, match="name"):
        c.parse_offer(_offer(install=[_item(name="Bad_Name")]))


def test_offer_refuses_a_bad_version_by_name():
    with pytest.raises(ValueError, match="version"):
        c.parse_offer(_offer(install=[_item(version="1.0 rc")]))


def test_offer_refuses_a_bad_sha256_by_name():
    with pytest.raises(ValueError, match="sha256"):
        c.parse_offer(_offer(install=[_item(sha256="zz")]))


def test_offer_refuses_a_url_outside_the_file_route_by_name():
    with pytest.raises(ValueError, match="url"):
        c.parse_offer(_offer(install=[_item(url="https://example.invalid/x.deb")]))
    with pytest.raises(ValueError, match="url"):
        c.parse_offer(_offer(install=[_item(url="/v1/system/file/../../etc/passwd")]))


def test_offer_refuses_a_negative_not_before_by_name():
    with pytest.raises(ValueError, match="not_before"):
        c.parse_offer(_offer(not_before=-1))


def test_offer_refuses_a_bad_set_number_by_name():
    with pytest.raises(ValueError, match="set"):
        c.parse_offer(_offer(set="nope"))


def test_offer_limits_reason_and_notes():
    out = c.parse_offer(_offer(reason="r" * 900, notes=["n" * 900] * 50))
    assert len(out["reason"]) == c.FREE_TEXT_MAX
    assert len(out["notes"]) == c.NOTES_MAX
    assert all(len(n) == c.FREE_TEXT_MAX for n in out["notes"])
