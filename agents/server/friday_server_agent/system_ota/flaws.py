"""Security and severe flaws of one package update (spec 2026-12-23 §5.1; plan Task 5).

classify() answers two questions about a package update: is it a security update, and is it severe. The data comes
from three public sources. refresh() reads the first two once a day; classify() asks OSV, one time per CVE, only for
the flaws that the update fixes. Every request carries only a URL: no package name and no identity.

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

_CVE = re.compile(r"^CVE-\d{4}-\d{4,}$")
# Raspberry Pi builds add +rpt1 to the version: it is not part of the Debian version, so it is removed from both sides
_RPT = re.compile(r"\+rpt\d+$")
_SOURCE = re.compile(r"^Source:\s*(\S+)(?:\s*\(([^)]+)\))?\s*$", re.MULTILINE)
# CVSS 3 metrics of a flaw that a stranger can exploit alone: remote, no complexity, no login, no user action,
# and total loss of confidentiality, integrity and availability
_SEVERE_METRICS = {"AV": "N", "AC": "L", "PR": "N", "UI": "N", "C": "H", "I": "H", "A": "H"}


def _strip(version: str) -> str:
    return _RPT.sub("", version)


def _source(c) -> tuple[str, str]:
    """Source package name and version. The stanza's Source line names the source of a binary package; its version
    in parentheses is the source version, which the tracker uses. Without one, the binary version is the same."""
    m = _SOURCE.search(c.stanza or "")
    if not m:
        return c.name, c.new
    return m.group(1), m.group(2) or c.new


def _vector_severe(score: str) -> bool:
    if not score.startswith("CVSS:3"):
        return False
    metrics = dict(part.split(":", 1) for part in score.split("/")[1:] if ":" in part)
    return all(metrics.get(k) == v for k, v in _SEVERE_METRICS.items())


class Flaws:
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
        self._osv: dict[str, bool] = {}                # CVE -> severe by CVSS 3, asked once
        self._load()

    def refresh(self, sources: set[str]) -> None:
        """Reads the tracker and KEV once a day. A source that is not yet covered is read at once. A failed read keeps
        the last good data and logs one line; it never raises."""
        now = self._clock()
        wanted = set(sources)
        if self._tracker_at is None or now - self._tracker_at >= DAY_S or not wanted <= self._kept:
            self._read_tracker(wanted, now)
        if self._kev_at is None or now - self._kev_at >= DAY_S:
            self._read_kev(now)

    def classify(self, c) -> tuple[bool, bool, list[str]]:
        """(security, severe, CVE ids the update fixes). A package new on the satellite has no old version to compare,
        so it is not security."""
        if not c.old:
            return False, False, []
        src, src_version = _source(c)
        new = _strip(src_version)
        old = _strip(c.old)
        fixed = sorted(
            cve for cve, fv in self._tracker.get(src, {}).items()
            if self._compare(old, "lt", _strip(fv)) and self._compare(_strip(fv), "le", new)
        )
        security = c.origin == SECURITY_ORIGIN or bool(fixed)
        return security, self._severe(fixed), fixed

    def _read_tracker(self, wanted: set[str], now: float) -> None:
        try:
            data = json.loads(self._fetch(TRACKER_URL))
            reduced: dict[str, dict[str, str]] = {}
            for src in wanted:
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
        self._tracker, self._tracker_at, self._kept = reduced, now, set(wanted)
        self._save()

    def _read_kev(self, now: float) -> None:
        try:
            doc = json.loads(self._fetch(KEV_URL))
            kev = {v["cveID"] for v in doc["vulnerabilities"]}
        except Exception as e:
            log.warning("system_ota flaws: CISA KEV not read (%s); keeps the last good data", type(e).__name__)
            return
        self._kev, self._kev_at = kev, now
        self._save()

    def _severe(self, cves: list[str]) -> bool:
        if any(cve in self._kev for cve in cves):
            return True
        failed = 0
        for cve in cves:
            answer = self._osv_answer(cve)
            if answer is None:
                failed += 1  # a CVE we could not ask is not severe for now; the others are still asked
            elif answer:
                return True
        if failed:
            log.warning("system_ota flaws: OSV answer not read for %d fixed flaw(s); asked again later", failed)
        return False

    def _osv_answer(self, cve: str) -> bool | None:
        """Severe by CVSS 3 (AV:N, AC:L, PR:N, UI:N, C:H, I:H, A:H), asked once per CVE and kept. None = not read."""
        if not _CVE.match(cve):
            return False
        if cve in self._osv:
            return self._osv[cve]
        try:
            doc = json.loads(self._fetch(OSV_URL.format(cve=cve)))
            severe = any(_vector_severe(str(s.get("score") or ""))
                         for s in doc.get("severity") or [] if s.get("type") == "CVSS_V3")
        except Exception:  # the caller logs one line; nothing is cached, so the CVE is asked again
            return None
        self._osv[cve] = severe
        self._save()
        return severe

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
            tracker = state.get("tracker", {})
            kept = set(state.get("kept", []))
            kev = set(state.get("kev", []))
            osv = dict(state.get("osv", {}))
            if not isinstance(tracker, dict):
                raise TypeError("tracker")
        except (AttributeError, TypeError, ValueError) as e:
            log.warning("system_ota flaws: cache has an unknown shape (%s); starts empty", type(e).__name__)
            return
        self._tracker, self._tracker_at, self._kept = tracker, state.get("tracker_at"), kept
        self._kev, self._kev_at, self._osv = kev, state.get("kev_at"), osv

    def _save(self) -> None:
        """Writes the whole state to a temporary file in the same folder, then renames it over the old one: a reader
        never sees half a file."""
        state = {"tracker": self._tracker, "tracker_at": self._tracker_at, "kept": sorted(self._kept),
                 "kev": sorted(self._kev), "kev_at": self._kev_at, "osv": self._osv}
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
