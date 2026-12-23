"""Security and severe flaws of a package update (spec 2026-12-23 §5.1; plan Task 5).

The sources are fake: `fetch` is a dict of recorded pages, and `compare` is a plain numeric comparison that stands in
for `dpkg --compare-versions`. Every test that needs a file uses pytest's tmp_path, which the container drops.
"""
import json
import logging
from types import SimpleNamespace

import pytest

from friday_server_agent.system_ota import flaws as fl

TRACKER = fl.TRACKER_URL
KEV = fl.KEV_URL


def osv(cve):
    return fl.OSV_URL.format(cve=cve)


def numeric_compare(a, op, b):
    """Stand-in for dpkg: compares the numbers of a version, in order."""
    import re
    key = lambda v: tuple(int(x) for x in re.findall(r"\d+", v))
    ka, kb = key(a), key(b)
    return {"lt": ka < kb, "le": ka <= kb, "eq": ka == kb}[op]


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


def pkg(name, old, new, origin="Debian", stanza=None):
    return SimpleNamespace(name=name, old=old, new=new, origin=origin, security=False,
                           stanza=stanza if stanza is not None else f"Package: {name}\n",
                           sha256="", size=0, url="")


def cvss(vector):
    return blob({"id": "x", "severity": [{"type": "CVSS_V3", "score": vector}]})


REMOTE = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
LOCAL = "CVSS:3.1/AV:L/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"


def flaws(tmp_path, pages, clock=lambda: 1_000_000.0):
    web = Web(pages)
    return fl.Flaws(web, str(tmp_path), numeric_compare, clock=clock), web


def test_debian_security_origin_is_security(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: blob({}), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian-Security")) == (True, False, [])


def test_raspberry_pi_package_without_a_label_is_security(tmp_path):
    # the Pi label is not trusted: the Debian list decides, after the +rpt suffix leaves both sides
    tr = tracker_doc(openssl={"CVE-2024-0001": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0001"): cvss(LOCAL)})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1+rpt1", "3.0.15-1+rpt1", origin="Raspberry Pi", stanza="Package: libssl3\nSource: openssl\n")
    security, severe, cves = f.classify(c)
    assert security is True
    assert cves == ["CVE-2024-0001"]


def test_kev_is_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0002": "3.0.14-1"})
    web_pages = {TRACKER: blob(tr), KEV: blob({"vulnerabilities": [{"cveID": "CVE-2024-0002"}]})}
    f, web = flaws(tmp_path, web_pages)
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (True, True, ["CVE-2024-0002"])
    assert osv("CVE-2024-0002") not in web.calls  # KEV decides: no OSV question needed


def test_remote_without_password_is_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0003": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0003"): cvss(REMOTE)})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (True, True, ["CVE-2024-0003"])


def test_local_flaw_is_not_severe(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0004": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0004"): cvss(LOCAL)})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (True, False, ["CVE-2024-0004"])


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
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian-Security")) == (True, False, [])
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (False, False, [])


def test_requests_carry_only_the_cve(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0006": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0006"): cvss(REMOTE)})
    f.refresh({"openssl"})
    f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian"))
    assert web.calls[:2] == [TRACKER, KEV]
    assert web.calls[2:] == [osv("CVE-2024-0006")]
    for url in web.calls:
        assert "openssl" not in url and "libssl" not in url


def test_new_package_on_the_satellite_is_not_security(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0007": "3.0.14-1"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "", "3.0.14-1", origin="Debian-Security")) == (False, False, [])


def test_fixed_version_zero_is_never_affected(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0008": "0"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (False, False, [])


def test_fix_outside_the_update_is_not_security(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0009": "3.0.16-1"})  # fixed after the new version
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (False, False, [])


def test_source_version_in_parentheses_is_compared(tmp_path):
    # the binary version (3.0.14-1) is before the fix, the source version in the stanza (3.0.14-2) is after it
    tr = tracker_doc(openssl={"CVE-2024-0010": "3.0.14-2"})
    f, _ = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                            osv("CVE-2024-0010"): cvss(LOCAL)})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian", stanza="Package: libssl3\nSource: openssl (3.0.14-2)\n")
    assert f.classify(c) == (True, False, ["CVE-2024-0010"])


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
    f = fl.Flaws(web, str(tmp_path), numeric_compare, clock=lambda: now[0])
    f.refresh({"openssl"})
    now[0] += 2 * 86400
    web.pages[TRACKER] = ValueError("not json")
    web.pages[KEV] = OSError("down")
    with caplog.at_level(logging.WARNING):
        f.refresh({"openssl"})  # must not raise
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian"))[2] == ["CVE-2024-0011"]


def test_refresh_survives_a_malformed_tracker(tmp_path):
    f, _ = flaws(tmp_path, {TRACKER: b'["not", "a", "dict"]', KEV: blob({"vulnerabilities": []})})
    f.refresh({"openssl"})  # no raise
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (False, False, [])


def test_osv_is_asked_one_time_per_cve(tmp_path):
    tr = tracker_doc(openssl={"CVE-2024-0012": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0012"): cvss(REMOTE)})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")
    assert f.classify(c)[1] is True
    assert f.classify(c)[1] is True
    # a new process reads the same cache file: still no second question
    again = fl.Flaws(web, str(tmp_path), numeric_compare, clock=lambda: 1_000_000.0)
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
    assert f.classify(pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")) == (False, False, [])


def test_failed_osv_is_not_cached_and_is_not_severe(tmp_path, caplog):
    tr = tracker_doc(openssl={"CVE-2024-0015": "3.0.14-1"})
    f, web = flaws(tmp_path, {TRACKER: blob(tr), KEV: blob({"vulnerabilities": []}),
                              osv("CVE-2024-0015"): OSError("osv down")})
    f.refresh({"openssl"})
    c = pkg("openssl", "3.0.13-1", "3.0.14-1", origin="Debian")
    with caplog.at_level(logging.WARNING):
        assert f.classify(c) == (True, False, ["CVE-2024-0015"])
    assert len(caplog.records) == 1  # one line for the source, not one per CVE
    web.pages[osv("CVE-2024-0015")] = cvss(REMOTE)  # asked again next time, because the answer was not read
    assert f.classify(c)[1] is True
