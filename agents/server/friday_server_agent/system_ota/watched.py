"""Third-party items that only a release of ours changes, and whose new versions the owner is told (spec 2026-12-23
§8.5: the music player). An item with `watch` ("<owner>/<repo>") and `version` in the inventory has the public releases
of that repository read once a day. Nothing here ever offers or installs."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Callable

from packaging.version import InvalidVersion, Version

from . import packages as pk

LOG = logging.getLogger("friday_server_agent.system_ota")
RELEASES_URL = "https://api.github.com/repos/{repo}/releases?per_page=30"
EVERY_S = 24 * 3600


def _version(tag: str) -> Version | None:
    try:
        return Version(tag)
    except InvalidVersion:
        return None


class Watched:
    def __init__(self, fetch: Callable[[str], bytes], state_path: str, clock: Callable[[], float] = time.time):
        self._fetch, self._path, self._clock = fetch, state_path, clock
        self._items: list[dict] = []
        try:
            with open(state_path, encoding="utf-8") as f:
                self._state = dict(json.load(f))      # repo -> {"at", "version", "since"}
        except (OSError, ValueError, TypeError):
            self._state = {}

    def look(self, items: list[dict]) -> None:
        """A repository that does not answer is asked again at the next look, and keeps what was known."""
        self._items = [i for i in items if i.get("watch")]
        for repo in {i["watch"] for i in self._items}:
            known, now = self._state.get(repo, {}), self._clock()
            if now - known.get("at", 0) < EVERY_S:
                continue
            try:
                found = [v for release in json.loads(self._fetch(RELEASES_URL.format(repo=repo)))
                         if not release["draft"] and not release["prerelease"]
                         and (v := _version(release["tag_name"])) and not v.is_prerelease]
            except (OSError, ValueError, KeyError, TypeError) as err:
                LOG.warning("System OTA: releases of %s not read (%s)", repo, type(err).__name__)
                continue
            newest = str(max(found)) if found else None
            since = known.get("since") if newest == known.get("version") else now
            self._state = {**self._state, repo: {"at": now, "version": newest, "since": since}}
            try:
                os.makedirs(os.path.dirname(self._path), exist_ok=True)
                pk._write(self._path, json.dumps(self._state))
            except OSError as err:
                LOG.warning("System OTA: watched releases not saved (%s)", type(err).__name__)

    def notices(self) -> list[dict]:
        """One for each item whose repository has a newer release than the version that our release has."""
        out, state = [], self._state
        for item in self._items:
            known = state.get(item["watch"], {})
            if known.get("version") and Version(known["version"]) > Version(item["version"]):
                name = item["name"].rsplit("/", 1)[-1].removesuffix(".tar.gz")
                out.append({"kind": "new_version", "sat_id": None, "detail": f"{name} {known['version']}",
                            "since": known["since"]})
        return out
