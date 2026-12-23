"""Security and severe flaws of a package update (spec 2026-12-23 §5.1; plan Task 5).

The pages are fake: `fetch` is a dict of recorded pages. `compare` is the real `dpkg --compare-versions` of the test
container. Every test that needs a file uses pytest's tmp_path, which the container drops.
"""
import json
import logging
import subprocess
from types import SimpleNamespace

import pytest

from friday_server_agent.system_ota import flaws as fl

TRACKER = fl.TRACKER_URL
KEV = fl.KEV_URL


def osv(cve):
    return fl.OSV_URL.format(cve=cve)


def dpkg_compare(a, op, b):
    result = subprocess.run(["dpkg", "--compare-versions", a, op, b], capture_output=True, text=True)
    if result.stderr or result.returncode > 1:  # dpkg only warns about a version it cannot read
        raise ValueError(result.stderr)
    return result.returncode == 0


@pytest.fixture(autouse=True)
def small_lists(monkeypatch):
    """The fake lists are tiny: lower the sizes under which a real list is refused."""
    monkeypatch.setattr(fl, "MIN_TRACKER_SOURCES", 1, raising=False)
    monkeypatch.setattr(fl, "MIN_KEV", 0, raising=False)


class Web:
    """Fake fetch: url -> bytes or an exception. Records every URL asked, in order."""

    def __init__(self, pages):
        self.pages = dict(pages)
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page


def blob(doc):
    return json.dumps(doc).encode()


def tracker_doc(**sources):
    """sources: name -> {cve: fixed_version} for the release trixie (the real shape, reduced in the test)."""
    return {src: {cve: {"releases": {"trixie": {"status": "resolved", "fixed_version": fv, "urgency": "high"}}}
                  for cve, fv in cves.items()} for src, cves in sources.items()}


def pkg(name, old, new, origin="Debian:13.1/stable", security=False, source=None, old_source=None,
        new_source=None):
    source = source or name
    new_source = new if new_source is None else new_source
    return SimpleNamespace(name=name, old=old, new=new, origin=origin, security=security, source=source,
                           old_source=old if old_source is None else old_source, new_source=new_source,
                           stanza=f"Package: {name}\nSource: {source} ({new_source})\n", sha256="", size=0, url="")


def cvss(vector):
    return blob({"id": "x", "severity": [{"type": "CVSS_V3", "score": vector}]})


# as apt prints them in an `Inst` line
SECURITY = "Debian-Security:13/stable-security"
COMBINED = "Debian:13.1/stable, Debian-Security:13/stable-security"
REMOTE = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
LOCAL = "CVSS:3.1/AV:L/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"


NO_KEV = blob({"vulnerabilities": []})


class HttpError(OSError):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


def fixes(tmp_path, pages_by_cve, clock=lambda: 1_000_000.0):
    """Flaws over an openssl update that fixes these CVEs, after refresh()."""
    tr = tracker_doc(openssl={cve: "3.0.14-1" for cve in pages_by_cve})
    pages = {TRACKER: blob(tr), KEV: NO_KEV, **{osv(cve): page for cve, page in pages_by_cve.items()}}
    f, web = flaws(tmp_path, pages, clock)
    f.refresh({"openssl"})
    return f, web


UPDATE = pkg("openssl", "3.0.13-1", "3.0.14-1")


def osv_calls(web):
    return [u for u in web.calls if u not in (TRACKER, KEV)]


def flaws(tmp_path, pages, clock=lambda: 1_000_000.0):
    web = Web(pages)
    return fl.Flaws(web, str(tmp_path), dpkg_compare, clock=clock), web


def test_debian_security_origin_is_security(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: blob({}), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin=SECURITY)) == (True, False, [])


def test_raspberry_pi_package_without_a_label_is_security(tmp_path):
    # the Pi label is not trusted: the Debian list decides, after the +rpt suffix leaves both sides
    tr = tracker_doc(openssl={"CVE-2024-0001": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0001"): cvss(LOCAL)})
    f.refresh({"openssl"})
    c = pkg("libssl3", "3.0.13-1+rpt1", "3.0.15-1+rpt1", origin="Raspberry Pi Foundation:trixie", source="openssl")
    security, severe, cves = f.classify(c)
    assert security is True
    assert cves == ["CVE-2024-0001"]


def test_kev_is_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0002": "3.0.14-1"})
    web_pages = {TRACKER: blob(tr), KEV: blob({"vulnerabilities": [{"cveID": "CVE-2024-0002"}]})}
    f, web = flaws(tmp_path, web_pages)
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (True, True, ["CVE-2024-0002"])
    assert osv("CVE-2024-0002") not in web.calls  # KEV decides: no OSV question needed


def test_remote_without_password_is_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0003": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0003"): cvss(REMOTE)})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (True, True, ["CVE-2024-0003"])


def test_local_flaw_is_not_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0004": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0004"): cvss(LOCAL)})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (True, False, ["CVE-2024-0004"])


def test_cve_without_cvss3_is_not_severe_unless_kev(tmp_path):
    v2_only = blob({"id": "x", "severity": [{"type": "CVSS_V2", "score": "AV:N/AC:L/Au:N/C:C/I:C/A:C"}]})
    tr = tracker_doc(openssl={"CVE-2024-0005": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}), osv("CVE-2024-0005"): v2_only})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1"))[1] is False


def test_tracker_away_keeps_the_label_and_is_not_severe(tmp_path, caplog):
    f, _ = flaws(tmp_path, {TRACKER: OSError("tracker down"), KEV: blob({"vulnerabilities": []})})
    with caplog.at_level(logging.WARNING):
        f.refresh({"openssl"})  # must not raise
    assert len(caplog.records) == 1  # one line for the failed source
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin=SECURITY)) == (True, False, [])
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (False, False, [])


def test_requests_carry_only_the_cve(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0006": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0006"): cvss(REMOTE)})
    f.refresh({"openssl"})
    f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1"))
    assert web.calls[:2] == [TRACKER, KEV]
    assert web.calls[2:] == [osv("CVE-2024-0006")]
    for url in web.calls:
        assert "openssl" not in url and "libssl" not in url


def test_new_package_on_the_satellite_is_not_security(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0007": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "", "3.0.14-1", origin=SECURITY)) == (False, False, [])


def test_fixed_version_zero_is_never_affected(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0008": "0"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (False, False, [])


def test_fix_outside_the_update_is_not_security(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0009": "3.0.16-1"})  # fixed after the new version
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (False, False, [])


def test_refresh_reads_once_a_day(tmp_path):
    now = [1_000_000.0]
    tr = tracker_doc(openssl={})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})}, clock=lambda: now[0])
    f.refresh({"openssl"})
    f.refresh({"openssl"})
    assert web.calls.count(TRACKER) == 1
    now[0] += 25 * 3600
    f.refresh({"openssl"})
    assert web.calls.count(TRACKER) == 2


def test_refresh_asks_again_when_a_new_source_is_needed(tmp_path):
    tr = tracker_doc(openssl={}, zlib={})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    f.refresh({"openssl", "zlib"})
    assert web.calls.count(TRACKER) == 2


def test_failed_read_keeps_the_last_good_data(tmp_path, caplog):
    now = [1_000_000.0]
    tr = tracker_doc(openssl={"CVE-2024-0011": "3.0.14-1"})
    web = Web({TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}), osv("CVE-2024-0011"): cvss(LOCAL)})
    f = fl.Flaws(web, str(tmp_path), dpkg_compare, clock=lambda: now[0])
    f.refresh({"openssl"})
    now[0] += 2 * 86400
    web.pages[TRACKER] = ValueError("not json")
    web.pages[KEV] = OSError("down")
    with caplog.at_level(logging.WARNING):
        f.refresh({"openssl"})  # must not raise
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1"))[2] == ["CVE-2024-0011"]


def test_refresh_survives_a_malformed_tracker(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: b'["not", "a", "dict"]', KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})  # no raise
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (False, False, [])


def test_osv_is_asked_one_time_per_cve(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0012": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0012"): cvss(REMOTE)})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1", "3.0.14-1")
    assert f.classify(c)[1] is True
    assert f.classify(c)[1] is True
    # a new process reads the same cache file: still no second question
    again = fl.Flaws(web, str(tmp_path), dpkg_compare, clock=lambda: 1_000_000.0)
    assert again.classify(c)[1] is True
    assert web.calls.count(osv("CVE-2024-0012")) == 1


def test_cache_file_keeps_only_the_needed_sources_and_release(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0013": "3.0.14-1"}, unrelated={"CVE-2024-9999": "1.0"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    saved = json.loads((tmp_path / "flaws.json").read_text(encoding="utf-8"))
    assert "unrelated" not in json.dumps(saved)
    assert "CVE-2024-9999" not in json.dumps(saved)
    assert "CVE-2024-0013" in json.dumps(saved)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["flaws.json"]  # no temporary file left behind


def test_bookworm_fix_does_not_count_for_trixie(tmp_path):
    tr = {"openssl": {"CVE-2024-0014": {"releases": {
        "bookworm": {"status": "resolved", "fixed_version": "3.0.14-1", "urgency": "high"},
        "trixie": {"status": "open", "urgency": "high"}}}}}
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1")) == (False, False, [])


def test_failed_osv_is_not_cached_and_is_not_severe(tmp_path, caplog):
    tr = tracker_doc(openssl={"CVE-2024-0015": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0015"): OSError("osv down")})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1", "3.0.14-1")
    with caplog.at_level(logging.WARNING):
        assert f.classify(c) == (True, False, ["CVE-2024-0015"])
    assert len(caplog.records) == 1  # one line for the source, not one per CVE
    web.pages[osv("CVE-2024-0015")] = cvss(REMOTE)  # asked again after a refresh, because the answer was not read
    f.refresh({"openssl"})
    assert f.classify(c)[1] is True


@pytest.mark.parametrize("origin", [SECURITY, COMBINED])
def test_apt_origin_of_the_security_archive_is_security(tmp_path, origin):
    f, _ = flaws(tmp_path, {TRACKER: OSError("down"), KEV: NO_KEV})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin=origin))[0] is True


def test_security_label_of_the_candidate_is_security(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: OSError("down"), KEV: NO_KEV})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", security=True))[0] is True


@pytest.mark.parametrize("fixed, expected", [
    ("2:1.02.200-1", []),                          # another epoch: below every lvm2 source version
    ("2.03.31-2+deb13u1", ["CVE-2024-0100"]),      # fixed by this update
    ("2.03.20-1", []),                             # old flaw, fixed long before the old source version
])
def test_source_versions_are_compared_not_binary_versions(tmp_path, fixed, expected):
    tr = tracker_doc(lvm2={"CVE-2024-0100": fixed})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": [{"cveID": "CVE-2024-0100"}]})})
    f.refresh({"lvm2"})
    c = pkg("dmsetup", "2:1.02.205-2", "2:1.02.205-2+deb13u1", source="lvm2",
            old_source="2.03.31-2", new_source="2.03.31-2+deb13u1")
    assert f.classify(c)[2] == expected


@pytest.mark.parametrize("old, new, fixed, expected", [
    ("3.0.14-1+rpt1", "3.0.15-1+rpt1", "3.0.14-1", []),
    ("3.0.14-1+rpt1+deb13u1", "3.0.15-1+rpt1", "3.0.14-1+deb13u1", []),
    ("1:3.0.13-1+rpt1", "1:3.0.14-1+rpt1", "3.0.14-1", ["CVE-2024-0101"]),   # the rebuild raised the epoch
    ("3.0.13-1", "1:3.0.14-1+rpt1", "3.0.14-1", ["CVE-2024-0101"]),
    # dpkg puts +rpt1 above +deb13u1: the fix is seen only when the suffix leaves, also from the middle
    ("3.0.14-1+rpt1", "3.0.15-1", "3.0.14-1+deb13u1", ["CVE-2024-0101"]),
    ("3.0.14-1+rpt1+deb12u1", "3.0.15-1", "3.0.14-1+deb13u1", ["CVE-2024-0101"]),
])
def test_raspberry_pi_rebuild_versions(tmp_path, old, new, fixed, expected):
    f, _ = flaws(tmp_path, {TRACKER: blob(tracker_doc(openssl={"CVE-2024-0101": fixed})),
                            KEV: blob({"vulnerabilities": [{"cveID": "CVE-2024-0101"}]})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", old, new))[2] == expected


def test_epoch_counts_without_a_raspberry_pi_suffix(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: blob(tracker_doc(openssl={"CVE-2024-0102": "3.0.14-1"})), KEV: NO_KEV})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "1:3.0.13-1", "1:3.0.15-1"))[2] == []


@pytest.mark.parametrize("reply", [blob({"id": "x"}), blob({"severity": [{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N"}]}),
                                   HttpError(404)], ids=["no-severity", "cvss4-only", "not-found"])
def test_answer_without_a_vector_is_asked_again_after_a_day(tmp_path, reply):
    now = [1_000_000.0]
    f, web = fixes(tmp_path, {"CVE-2024-0103": reply}, clock=lambda: now[0])
    assert f.classify(UPDATE)[1] is False
    f.refresh({"openssl"})
    assert f.classify(UPDATE)[1] is False
    again = fl.Flaws(web, str(tmp_path), dpkg_compare, clock=lambda: now[0])
    assert again.classify(UPDATE)[1] is False
    assert len(osv_calls(web)) == 1
    now[0] += 25 * 3600
    web.pages[osv("CVE-2024-0103")] = cvss(REMOTE)
    f.refresh({"openssl"})
    assert f.classify(UPDATE)[1] is True


def test_stops_asking_after_three_failures_until_refresh(tmp_path, caplog):
    cves = {f"CVE-2024-020{i}": OSError("down") for i in range(5)}
    f, web = fixes(tmp_path, cves)
    with caplog.at_level(logging.WARNING):
        f.classify(UPDATE)
        f.classify(UPDATE)
    assert len(osv_calls(web)) == 3
    assert len(caplog.records) == 1
    assert "at least 5 flaw" in caplog.records[0].getMessage()
    f.refresh({"openssl"})
    f.classify(UPDATE)
    assert len(osv_calls(web)) == 6


def test_not_found_and_good_answers_end_the_row_of_failures(tmp_path):
    down = OSError("down")
    f, web = fixes(tmp_path, {"CVE-2024-0210": down, "CVE-2024-0211": down, "CVE-2024-0212": HttpError(404),
                              "CVE-2024-0213": down, "CVE-2024-0214": down, "CVE-2024-0215": cvss(LOCAL),
                              "CVE-2024-0216": down})
    f.classify(UPDATE)
    assert len(osv_calls(web)) == 7


def test_failed_cve_is_asked_one_time_across_packages(tmp_path):
    f, web = fixes(tmp_path, {"CVE-2024-0220": OSError("down")})
    f.classify(UPDATE)
    f.classify(pkg("libssl3", "3.0.13-1", "3.0.14-1", source="openssl"))
    assert len(osv_calls(web)) == 1


@pytest.mark.parametrize("junk", [b"{}", b"[]", blob(tracker_doc(openssl={})), blob(tracker_doc(a={}, b={}, c={}))],
                         ids=["empty", "list", "too-small", "none-wanted"])
def test_junk_tracker_keeps_the_last_good_data(tmp_path, monkeypatch, caplog, junk):
    monkeypatch.setattr(fl, "MIN_TRACKER_SOURCES", 3, raising=False)
    now = [1_000_000.0]
    good = tracker_doc(openssl={"CVE-2024-0230": "3.0.14-1"}, a={}, b={})
    f, web = flaws(tmp_path, {TRACKER: blob(good), KEV: NO_KEV, osv("CVE-2024-0230"): cvss(LOCAL)},
                   clock=lambda: now[0])
    f.refresh({"openssl"})
    now[0] += 25 * 3600
    web.pages[TRACKER] = junk
    with caplog.at_level(logging.WARNING):
        f.refresh({"openssl"})
    assert len(caplog.records) == 1
    assert f.classify(UPDATE)[2] == ["CVE-2024-0230"]


@pytest.mark.parametrize("junk", [b"{}", b"[]", blob({"vulnerabilities": []})])
def test_junk_kev_keeps_the_last_good_data(tmp_path, monkeypatch, caplog, junk):
    monkeypatch.setattr(fl, "MIN_KEV", 1, raising=False)
    now = [1_000_000.0]
    f, web = flaws(tmp_path, {TRACKER: blob(tracker_doc(openssl={"CVE-2024-0231": "3.0.14-1"})),
                              KEV: blob({"vulnerabilities": [{"cveID": "CVE-2024-0231"}]})}, clock=lambda: now[0])
    f.refresh({"openssl"})
    now[0] += 25 * 3600
    web.pages[KEV] = junk
    with caplog.at_level(logging.WARNING):
        f.refresh({"openssl"})
    assert len(caplog.records) == 1
    assert f.classify(UPDATE)[1] is True


def test_refresh_with_fewer_sources_drops_nothing(tmp_path):
    now = [1_000_000.0]
    tr = tracker_doc(openssl={"CVE-2024-0240": "3.0.14-1"}, zlib={}, curl={})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: NO_KEV, osv("CVE-2024-0240"): cvss(LOCAL)},
                   clock=lambda: now[0])
    f.refresh({"openssl", "zlib"})
    f.refresh({"zlib"})
    assert web.calls.count(TRACKER) == 1
    f.refresh({"curl"})          # a new source: read again
    now[0] += 25 * 3600
    f.refresh({"zlib"})          # the daily read
    assert web.calls.count(TRACKER) == 3
    assert f.classify(UPDATE)[2] == ["CVE-2024-0240"]


def test_version_that_cannot_be_compared_skips_only_that_cve(tmp_path, caplog):
    tr = tracker_doc(openssl={"CVE-2024-0250": "not a version", "CVE-2024-0251": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: NO_KEV, osv("CVE-2024-0251"): cvss(LOCAL)})
    f.refresh({"openssl"})
    with caplog.at_level(logging.WARNING):
        assert f.classify(UPDATE)[2] == ["CVE-2024-0251"]
    assert len(caplog.records) == 1
    assert "CVE-2024-0250" in caplog.records[0].getMessage()


def test_cache_is_written_one_time_for_each_classify(tmp_path, monkeypatch):
    f, _ = fixes(tmp_path, {f"CVE-2024-026{i}": cvss(LOCAL) for i in range(4)})
    writes = []
    save = f._save
    monkeypatch.setattr(f, "_save", lambda: (writes.append(1), save()))
    f.classify(UPDATE)
    assert len(writes) == 1
    f.classify(UPDATE)
    assert len(writes) == 1   # nothing new: nothing written


@pytest.mark.parametrize("wrong", [
    {"tracker": {"openssl": ["CVE-2024-0270"]}}, {"tracker": {"openssl": {"CVE-2024-0270": 3}}},
    {"tracker_at": "yesterday"}, {"kept": "openssl"}, {"kev": [1]}, {"kev_at": []},
    {"osv": {"CVE-2024-0270": "no"}}, {"osv_later": {"CVE-2024-0270": "soon"}}, {"osv_later": []},
])
def test_cache_with_wrong_inner_types_starts_empty(tmp_path, caplog, wrong):
    state = {"tracker": {"openssl": {"CVE-2024-0270": "3.0.14-1"}}, "tracker_at": 1_000_000.0, "kept": ["openssl"],
             "kev": [], "kev_at": 1_000_000.0, "osv": {}, "osv_later": {}, **wrong}
    (tmp_path / "flaws.json").write_text(json.dumps(state), encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        f, _ = flaws(tmp_path, {})
    assert len(caplog.records) == 1
    assert f.classify(UPDATE) == (False, False, [])
