"""How a notice names a satellite: its room, else the name the owner gave it in Home Assistant, else its id.

The room is what the satellite sent (`comodo`). The owner's name is `name_by_user` of the device in Home Assistant; the
integration mirrors it in `satellites.json` and the bot keeps a local copy of that file, which is read here. Only the
name and the room are taken from the copy (it also holds the port passwords: nothing else is read, kept or logged). Every failure
gives the id: a notice must never fail for a name.
"""

from __future__ import annotations

import json
import os

CACHE = "/srv/friday/state/satellites.cache.json"  # the bot's copy of satellites.json; FRIDAY_SATELLITES_CACHE overrides
MAX_LEN = 40


def clean(value) -> str | None:
    """One line of text, 1 to 40 characters once trimmed; anything else is no name."""
    if isinstance(value, str) and "\n" not in value and "\r" not in value:
        value = value.strip()
        if 1 <= len(value) <= MAX_LEN:
            return value
    return None


def _field(sat: str, key: str, path: str | None) -> str | None:
    try:
        with open(path or os.environ.get("FRIDAY_SATELLITES_CACHE") or CACHE, encoding="utf-8") as f:
            data = json.load(f)
        return clean(data[sat].get(key))
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None


def name_by_user(sat: str, path: str | None = None) -> str | None:
    return _field(sat, "name_by_user", path)


def room(sat: str, path: str | None = None) -> str | None:
    """The room set for this satellite in Home Assistant, or None."""
    return _field(sat, "comodo", path)


def naming(sat: str, room=None, path: str | None = None) -> str:
    """The room, else the owner's name for the device, else `sat`."""
    return clean(room) or name_by_user(sat, path) or sat
