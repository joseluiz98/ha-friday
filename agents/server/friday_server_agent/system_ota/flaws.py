"""Security and severe flaws of one package update (spec 2026-12-23 §5.1; plan Task 5).

classify() answers two questions about a package update: is it a security update, and is it severe. The data comes
from three public sources. refresh() reads the first two once a day; classify() asks OSV only for the flaws that the update
fixes, and keeps each answer that has a CVSS 3 vector. Every request carries only a URL: no package name and no identity.

The tracker file is about 100 MB of JSON. It is parsed in memory, reduced to the source packages we keep and the
Debian release we run, and dropped. Only the reduced data is written to disk.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from typing import Callable

log = logging.getLogger(__name__)

TRACKER_URL = "https://security-tracker.debian.org/tracker/data/json"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
OSV_URL = "https://api.osv.dev/v1/vulns/{cve}"
DAY_S = 24 * 3600
CACHE_NAME = "flaws.json"
SECURITY_ORIGIN = "Debian-Security"
OSV_FAILURES = 3             # this many failed questions in a row: OSV is away, stop until the next refresh
# A reply that parses can still be junk. The real lists have about 4300 sources and 1800 flaws.
MIN_TRACKER_SOURCES = 1000
MIN_KEV = 100

_CVE = re.compile(r"^CVE-\d{4}-\d{4,}$")
# Raspberry Pi builds add +rpt1 to the version, also before a Debian suffix (+rpt1+deb13u1)
_RPT = re.compile(r"\+rpt\d+")
_EPOCH = re.compile(r"^\d+:")
# CVSS 3 metrics of a flaw that a stranger can exploit alone: remote, no complexity, no login, no user action,
# and total loss of confidentiality, integrity and availability
_SEVERE_METRICS = {"AV": "N", "AC": "L", "PR": "N", "UI": "N", "C": "H", "I": "H", "A": "H"}


def _vector_severe(score: str) -> bool:
    if not score.startswith("CVSS:3"):
        return False
    metrics = dict(part.split(":", 1) for part in score.split("/")[1:] if ":" in part)
    return all(metrics.get(k) == v for k, v in _SEVERE_METRICS.items())


def _is_map(value, kind) -> bool:
    return isinstance(value, dict) and all(isinstance(v, kind) for v in value.values())


def _is_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


class Flaws:
    """`fetch(url)` returns the body of a public page. It must limit the size and the time of a download, and it must
    not send anything that identifies the house (a generic User-Agent, no cookie, no token). For a page that does not
    exist it raises an error with `code` 404, as urllib does."""

    _ID = _CVE      # what may be asked of OSV

    def __init__(self, fetch: Callable[[str], bytes], cache_dir: str, compare: Callable[[str, str, str], bool],
                 release: str = "trixie", clock: Callable[[], float] = time.time):
        self._fetch = fetch
        self._dir = cache_dir
        self._path = os.path.join(cache_dir, CACHE_NAME)
        self._compare = compare  # dpkg --compare-versions: compare(a, "lt" | "le" | ..., b)
        self._release = release
        self._clock = clock
        self._tracker: dict[str, dict[str, str]] = {}  # source -> {CVE: fixed version}
        self._tracker_at: float | None = None          # time of the last good read of the tracker
        self._kept: set[str] = set()                   # the sources the last good read covers
        self._kev: set[str] = set()
        self._kev_at: float | None = None
        self._osv: dict[str, bool] = {}                # CVE -> severe by CVSS 3, kept for ever
        self._osv_later: dict[str, float] = {}         # CVE -> when OSV had no CVSS 3 vector for it
        self._dirty = False                            # answers not yet written
        self._restart_osv()
        self._load()

    def _restart_osv(self) -> None:
        self._failures = 0                  # failed questions in a row
        self._unanswered: set[str] = set()  # flaws failed or not asked since the last refresh
        self._stop_logged = False

    def refresh(self, sources: set[str]) -> None:
        """Reads the tracker and KEV once a day. The caller passes the union of the sources of all satellites. A
        source that is not in the kept data is read at once; a call with fewer sources drops nothing. A failed read
        keeps the last good data and logs one line; it never raises."""
        self._restart_osv()
        now = self._clock()
        wanted = set(sources)
        if self._tracker_at is None or now - self._tracker_at >= DAY_S or not wanted <= self._kept:
            self._read_tracker(wanted, now)
        if self._kev_at is None or now - self._kev_at >= DAY_S:
            self._read_kev(now)

    def classify(self, c) -> tuple[bool, bool, list[str]]:
        """(security, severe, CVE ids the update fixes). A package new on the satellite has no old version to compare,
        so it is not security. The tracker speaks of source packages, so only source versions are compared."""
        if not c.old_source:
            return False, False, []
        old, new = c.old_source, c.new_source
        # Approximation: a Raspberry Pi rebuild can raise the epoch over the Debian one, so with a +rpt version on
        # either side the epoch is ignored on all sides. A Debian fix that only raised the epoch is then misjudged.
        rebuilt = bool(_RPT.search(old) or _RPT.search(new))

        def plain(version: str) -> str:
            version = _RPT.sub("", version)
            return _EPOCH.sub("", version) if rebuilt else version

        old, new = plain(old), plain(new)
        fixed = []
        for cve, fv in sorted(self._tracker.get(c.source, {}).items()):
            try:
                if self._compare(old, "lt", plain(fv)) and self._compare(plain(fv), "le", new):
                    fixed.append(cve)
            except Exception as e:
                log.warning("system_ota flaws: versions of %s not compared (%s); skips it", cve, type(e).__name__)
        # apt prints the origin as Debian-Security:13/stable-security, alone or after other archives
        security = c.security or SECURITY_ORIGIN in c.origin or bool(fixed)
        severe = self._severe(fixed)
        if self._dirty:
            self._save()
        return security, severe, fixed

    def _read_tracker(self, wanted: set[str], now: float) -> None:
        try:
            data = json.loads(self._fetch(TRACKER_URL))
            if not isinstance(data, dict) or len(data) < MIN_TRACKER_SOURCES:
                raise ValueError("too few sources")
            if wanted and wanted.isdisjoint(data):
                raise ValueError("none of our sources")
            kept = wanted | self._kept
            reduced: dict[str, dict[str, str]] = {}
            for src in kept:
                reduced[src] = {}
                for cve, info in (data.get(src) or {}).items():
                    fixed = str(((info.get("releases") or {}).get(self._release) or {}).get("fixed_version") or "")
                    # "0" means the release was never affected: it is not a fix
                    if fixed and fixed != "0":
                        reduced[src][cve] = fixed
            del data
        except Exception as e:  # network, HTTP, JSON, or a shape we do not know: keep the last good data
            log.warning("system_ota flaws: Debian tracker not read (%s); keeps the last good data", type(e).__name__)
            return
        self._tracker, self._tracker_at, self._kept = reduced, now, kept
        self._save()

    def _read_kev(self, now: float) -> None:
        try:
            doc = json.loads(self._fetch(KEV_URL))
            kev = {v["cveID"] for v in doc["vulnerabilities"]}
            if len(kev) < MIN_KEV:
                raise ValueError("too few flaws")
        except Exception as e:
            log.warning("system_ota flaws: CISA KEV not read (%s); keeps the last good data", type(e).__name__)
            return
        self._kev, self._kev_at = kev, now
        self._save()

    def _severe(self, cves: list[str]) -> bool:
        if any(cve in self._kev for cve in cves):
            return True
        before = len(self._unanswered)
        severe = any([self._osv_answer(cve) for cve in cves])  # a list: each one is asked or counted
        if self._failures >= OSV_FAILURES:
            if not self._stop_logged:
                self._stop_logged = True
                log.warning("system_ota flaws: OSV not read; stops asking until the next refresh, at least "
                            "%d flaw(s) have no severity yet", len(self._unanswered))
        elif len(self._unanswered) > before:
            log.warning("system_ota flaws: OSV answer not read for %d fixed flaw(s); asked again later",
                        len(self._unanswered) - before)
        return severe

    def _osv_answer(self, cve: str) -> bool:
        """Severe by CVSS 3 (AV:N, AC:L, PR:N, UI:N, C:H, I:H, A:H). Only an answer with a vector is kept for ever:
        OSV often gets the vector later, so without one the CVE is asked again after a day. A CVE with no answer is
        not severe for now."""
        if not self._ID.match(cve):
            return False
        if cve in self._osv:
            return self._osv[cve]
        now = self._clock()
        if cve in self._unanswered or now - self._osv_later.get(cve, -DAY_S) < DAY_S:
            return False
        if self._failures >= OSV_FAILURES:
            self._unanswered.add(cve)
            return False
        try:
            doc = json.loads(self._fetch(OSV_URL.format(cve=cve)))
            scores = [str(s.get("score") or "") for s in doc.get("severity") or [] if s.get("type") == "CVSS_V3"]
        except Exception as e:
            if getattr(e, "code", None) != 404:  # 404 = OSV has no record: an answer, not a failure
                self._failures += 1
                self._unanswered.add(cve)
                return False
            scores = []
        self._failures = 0
        self._dirty = True
        vectors = [score for score in scores if score.startswith("CVSS:3")]
        if not vectors:
            self._osv_later[cve] = now
            return False
        self._osv_later.pop(cve, None)
        self._osv[cve] = any(_vector_severe(v) for v in vectors)
        return self._osv[cve]

    def _load(self) -> None:
        try:
            with open(self._path, encoding="utf-8") as f:
                state = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("system_ota flaws: cache not readable (%s); starts empty", type(e).__name__)
            return
        try:
            tracker, kept = state.get("tracker", {}), state.get("kept", [])
            kev, osv = state.get("kev", []), state.get("osv", {})
            later = state.get("osv_later", {})
            times = [state.get("tracker_at"), state.get("kev_at")]
            if not (isinstance(tracker, dict) and all(_is_map(v, str) for v in tracker.values())
                    and _is_list(kept) and _is_list(kev) and _is_map(osv, bool) and _is_map(later, (int, float))
                    and all(t is None or isinstance(t, (int, float)) for t in times)):
                raise TypeError("inner type")
        except (AttributeError, TypeError) as e:  # AttributeError: not an object at all
            log.warning("system_ota flaws: cache has an unknown shape (%s); starts empty", type(e).__name__)
            return
        self._tracker, self._tracker_at, self._kept = tracker, times[0], set(kept)
        self._kev, self._kev_at, self._osv, self._osv_later = set(kev), times[1], osv, later

    def _save(self) -> None:
        """Writes the whole state to a temporary file in the same folder, then renames it over the old one: a reader
        never sees half a file."""
        state = {"tracker": self._tracker, "tracker_at": self._tracker_at, "kept": sorted(self._kept),
                 "kev": sorted(self._kev), "kev_at": self._kev_at, "osv": self._osv, "osv_later": self._osv_later}
        self._dirty = False
        tmp = None
        try:
            os.makedirs(self._dir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self._dir, prefix=".flaws-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(tmp, self._path)
        except OSError as e:
            log.warning("system_ota flaws: cache not written (%s); the data stays in memory", type(e).__name__)
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
