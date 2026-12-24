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
        "install_requested": False,
        "parts": {"python": {"set": "2027.01.06.1", "sha256": "c" * 64, "can_back": True}},
    }
    d.update(over)
    return d


def _item(**over):
    d = {"name": "dpkg-repack", "version": "1.0+deb12u1", "sha256": "b" * 64, "size": 1234,
         "url": "/v1/system/file/" + "b" * 64}
    d.update(over)
    return d


def _wheel(**over):
    return _item(**{"name": "tool-lib", "version": "1.0", "filename": "tool_lib-1.0-py3-none-any.whl", **over})


def _note(**over):
    return {"name": "tool", "old": "1.0", "new": "2.0", "security": False, **over}


def _offer(**over):
    d = {"action": "install", "part": "packages", "send": [], "set": "2027.01.06.2", "kind": "set", "install": [_item()],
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


def test_report_names_one_of_the_parts():
    assert c.PARTS == ("packages", "python")
    assert c.parse_report(_report(part="python"))["part"] == "python"
    with pytest.raises(ValueError, match="part"):
        c.parse_report(_report(part="kernel"))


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
    out = c.parse_offer(_offer(reason="r" * 900, notes=[_note()] * (c.NOTES_MAX + 1)))
    assert len(out["reason"]) == c.FREE_TEXT_MAX
    assert out["notes"] == [_note()] * c.NOTES_MAX == [_note()] * 300


def test_offer_notes_are_objects_and_a_new_package_has_no_old_version():
    note = _note(old="", security=True)
    assert c.parse_offer(_offer(notes=[note | {"extra": 1}]))["notes"] == [note]


@pytest.mark.parametrize("field, value", [
    ("name", "../x"), ("old", None), ("old", "1 0"), ("new", ""), ("security", "yes")])
def test_offer_refuses_a_bad_note_by_name(field, value):
    with pytest.raises(ValueError, match=field):
        c.parse_offer(_offer(notes=[_note(**{field: value})]))


def test_offer_refuses_a_note_that_is_text():
    with pytest.raises(ValueError):
        c.parse_offer(_offer(notes=["tool 1.0 → 2.0"]))


def test_status_install_requested_is_optional():
    assert c.parse_status(_status(install_requested=True))["install_requested"] is True
    d = _status()
    del d["install_requested"]
    assert c.parse_status(d)["install_requested"] is False
    with pytest.raises(ValueError, match="install_requested"):
        c.parse_status(_status(install_requested="yes"))


# --- fix round 1: exact matches, dots-only ids, limits, URL that names the hash --------------------

@pytest.mark.parametrize("field, make", [
    ("set", lambda: c.parse_status(_status(set="2027.01.06.2\n"))),
    ("packages_sha256", lambda: c.parse_status(_status(packages_sha256="a" * 64 + "\n"))),
    ("sat_id", lambda: c.parse_status(_status(sat_id="sat-test-1\n"))),
    ("id", lambda: c.parse_report(_report(id="rep-1\n"))),
    ("set", lambda: c.parse_report(_report(set="2027.01.06.2\n"))),
    ("set", lambda: c.parse_offer(_offer(set="2027.01.06.2\n"))),
    ("latest", lambda: c.parse_offer(_offer(latest="2027.01.06.2\n"))),
    ("name", lambda: c.parse_offer(_offer(install=[_item(name="dpkg-repack\n")]))),
    ("version", lambda: c.parse_offer(_offer(install=[_item(version="1.0\n")]))),
    ("remove", lambda: c.parse_offer(_offer(remove=["dpkg\n"]))),
])
def test_a_trailing_newline_is_refused(field, make):
    with pytest.raises(ValueError, match=field):
        make()


@pytest.mark.parametrize("value", [".", "..", "..."])
def test_a_satellite_id_of_dots_only_is_refused(value):
    with pytest.raises(ValueError, match="sat_id"):
        c.parse_status(_status(sat_id=value))
    with pytest.raises(ValueError, match="sat_id"):
        c.parse_report(_report(sat_id=value))


def test_a_name_of_128_characters_is_kept_and_129_is_refused():
    ok = "a" * 128
    assert c.parse_offer(_offer(install=[_item(name=ok)]))["install"][0]["name"] == ok
    with pytest.raises(ValueError, match="name"):
        c.parse_offer(_offer(install=[_item(name="a" * 129)]))


def test_a_version_of_128_characters_is_kept_and_129_is_refused():
    ok = "1" * 128
    assert c.parse_offer(_offer(install=[_item(version=ok)]))["install"][0]["version"] == ok
    with pytest.raises(ValueError, match="version"):
        c.parse_offer(_offer(install=[_item(version="1" * 129)]))


def test_an_install_list_of_2000_is_kept_and_2001_is_refused():
    assert len(c.parse_offer(_offer(install=[_item()] * 2000))["install"]) == 2000
    with pytest.raises(ValueError, match="install"):
        c.parse_offer(_offer(install=[_item()] * 2001))


def test_a_remove_list_of_2000_is_kept_and_2001_is_refused():
    assert len(c.parse_offer(_offer(remove=["dpkg"] * 2000))["remove"]) == 2000
    with pytest.raises(ValueError, match="remove"):
        c.parse_offer(_offer(remove=["dpkg"] * 2001))


def test_a_size_of_2_gib_is_kept_and_more_is_refused():
    two_gib = 2 * 1024 ** 3
    assert c.parse_offer(_offer(install=[_item(size=two_gib)]))["install"][0]["size"] == two_gib
    with pytest.raises(ValueError, match="size"):
        c.parse_offer(_offer(install=[_item(size=two_gib + 1)]))


def test_the_url_must_be_the_file_route_with_the_hash_of_the_item():
    sha = "c" * 64
    item = _item(sha256=sha, url="/v1/system/file/" + sha)
    assert c.parse_offer(_offer(install=[item]))["install"][0]["url"] == "/v1/system/file/" + sha


def test_the_url_may_name_the_satellite_in_its_query():
    sha = "c" * 64
    url = "/v1/system/file/" + sha + "?sat_id=sat-test-1"
    assert c.parse_offer(_offer(install=[_item(sha256=sha, url=url)]))["install"][0]["url"] == url


@pytest.mark.parametrize("url", [
    "/v1/system/file/" + "d" * 64,                      # the hash of another file
    "/v1/system/file/" + "C" * 64,                      # upper case hex
    "/v1/system/file/" + "b" * 64 + "/extra",           # a path under the hash
    "/v1/system/file/" + "b" * 64 + "?sat_id=...",      # dots-only satellite in the query
    "/v1/system/file/" + "b" * 64 + "?sat_id=a b",      # a space
    "/v1/system/file/" + "b" * 64 + "\n",              # trailing newline
    "/v1/system/file/%2e%2e/" + "b" * 64,               # encoded dots
    "/v1/system/file/" + "b" * 64 + "?x=1",             # another query key
])
def test_a_url_outside_the_exact_form_is_refused(url):
    with pytest.raises(ValueError, match="url"):
        c.parse_offer(_offer(install=[_item(url=url)]))


# --- parts ------------------------------------------------------------------------------------------

def test_a_message_without_the_new_fields_is_accepted():
    status, offer = _status(), _offer()
    del status["parts"], offer["part"], offer["send"]
    assert c.parse_status(status)["parts"] == {}
    assert c.parse_offer(offer) == _offer()


def test_a_status_keeps_the_known_parts_only():
    mine = {"set": None, "sha256": "c" * 64, "can_back": False}
    assert c.parse_status(_status(parts={"python": mine | {"x": 1}, "kernel": 5}))["parts"] == {"python": mine}
    assert c.parse_status(_status(parts={}))["parts"] == {}


@pytest.mark.parametrize("field, parts", [
    ("parts", None), ("parts", ["python"]), ("set", {"python": "x"}), ("set", {"python": {}}),
    ("set", {"python": {"set": "x", "sha256": "c" * 64, "can_back": True}}),
    ("sha256", {"python": {"set": None, "sha256": "C" * 64, "can_back": True}}),
    ("can_back", {"python": {"set": None, "sha256": "c" * 64, "can_back": 1}})])
def test_a_status_with_a_bad_part_is_refused_by_name(field, parts):
    with pytest.raises(ValueError, match=field):
        c.parse_status(_status(parts=parts))


def test_an_offer_names_its_part_and_the_lists_that_the_server_needs():
    out = c.parse_offer(_offer(part="python", install=[_wheel()], send=["packages"]))
    assert out["part"] == "python" and out["send"] == ["packages"] and out["install"] == [_wheel()]
    for field, value in [("part", "kernel"), ("send", ["kernel"]), ("send", "python"), ("send", ["python"] * 3)]:
        with pytest.raises(ValueError, match=field):
            c.parse_offer(_offer(**{field: value}))


@pytest.mark.parametrize("name", [
    None, "", "tool.tar.gz", "../tool.whl", "a b.whl", "tool.whl\n", "a" * 197 + ".whl"])
def test_a_wheel_needs_a_safe_file_name(name):
    with pytest.raises(ValueError, match="filename"):
        c.parse_offer(_offer(part="python", install=[_wheel(filename=name)]))
    assert c.parse_offer(_offer(part="python", install=[_wheel(filename="a" * 196 + ".whl")]))


def test_a_debian_package_has_no_file_name():
    assert "filename" not in c.parse_offer(_offer(install=[_item(filename="tool.whl")]))["install"][0]
