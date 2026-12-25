"""Shared contract of the System OTA (spec 2026-12-23 §5, §7, §12; plan Global Constraints).

The VM and the satellite both import this module, so it holds only what they share: the values of the rules, the
set numbers and the checks of the wire messages. The satellite's root helper imports it with the system Python, so
it uses the standard library only. It does no I/O and reads no clock: `now` is always a parameter, in seconds.
"""
from __future__ import annotations

import re
from datetime import date

# --- rules (seconds unless the name says otherwise) ---------------------------------------------

LOOK_S = 6 * 3600                  # the VM reads the package sources this often
IDLE_S = 30 * 60                   # a satellite starts an installation only after this much idle time
REMINDER_GUARD_S = 3600            # no start with a reminder or alarm in the next hour
DAILY_LIMIT = 2                    # installations per satellite in any 24 h, except a severe set
DAY_S = 24 * 3600
PROOF_S = 48 * 3600                # healthy time with an alpha satellite before a set is stable
PROOF_SEVERE_S = 24 * 3600         # the same for a severe flaw
PROOF_GAP_S = 5 * 60               # two healthy reports count only when at most this far apart
ALPHA_SEEN_S = 7 * DAY_S           # a satellite not seen for this long is not an alpha tester
FAULT_S = 10 * 60                  # a fault during the proof waits this long before the set fails
HEALTH_LIMIT_S = 3 * 60            # the health check of an installation gives up after this
HEALTH_AFTER_BOOT_S = 10 * 60      # the same, right after a reboot
NO_SAFE_MOMENT_S = 3 * DAY_S       # without a safe moment this long, the owner is told
HELD_S = 14 * DAY_S                # a held set stays held this long
GUILTY_TRIES = 6                   # tries to find the guilty package before the group stays held
NO_ANSWER_S = 15 * 60              # a satellite silent this long after a reboot is urgent

# Packages that change the boot: a set with one of these reboots the satellite and is never a "bootstrap" tool.
BOOT_PACKAGES: tuple[str, ...] = (
    "linux-image-*", "linux-headers-*", "linux-base*", "linux-kbuild-*",
    "raspi-firmware", "firmware-*", "bluez-firmware", "rpi-eeprom",
)

# --- wire checks ------------------------------------------------------------------------------------

FREE_TEXT_MAX = 200                # longer free text is cut, not refused
NOTES_MAX = 300                    # changes listed beyond this count are dropped (a first set has about 110)
FIELD_MAX = 128                    # longer package names and versions are refused, not cut
FILENAME_MAX = 200                 # the same for the name of a wheel
LIST_MAX = 2000                    # longer install and remove lists are refused, not cut
SIZE_MAX = 2 * 1024 ** 3           # a file over 2 GiB is refused
FILE_URL_PREFIX = "/v1/system/file/"

PARTS = ("packages", "python")     # what has sets of its own; an offer without a part is of the first one
CHANNELS = ("alpha", "stable")
RESULTS = ("installed", "went_back", "failed", "refused")
ACTIONS = ("none", "install", "go_back")
KINDS = ("set", "bootstrap")

# Every pattern is used with fullmatch: `$` would also accept a newline at the end.
_SET = re.compile(r"\d{4}\.\d{2}\.\d{2}(\.\d+)?", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]+(:[a-z0-9]+)?")
_VERSION = re.compile(r"[A-Za-z0-9.+~:-]+")
_WHEEL = re.compile(r"[A-Za-z0-9_.+!-]+\.whl")   # pip reads the name, version and machine from it
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
# The file route: the hash of the file, and optionally the satellite it is for. Nothing else is allowed.
_FILE_URL = re.compile(re.escape(FILE_URL_PREFIX) + r"([0-9a-f]{64})(?:\?sat_id=([A-Za-z0-9_.:-]{1,64}))?")


def next_number(day: date, existing: list[str]) -> str:
    """The number of a new set: the date, then .1, .2 ... for later sets of the same day.

    The new number is always the newest of its day, so the order of the numbers matches the order of the sets.
    """
    prefix = day.strftime("%Y.%m.%d")
    today = [n for n in existing if n == prefix or n.startswith(prefix + ".")]
    if not today:
        return prefix
    top = max(number_key(n) for n in today)
    return f"{prefix}.{top[3] + 1}"


def number_key(s: str) -> tuple[int, int, int, int]:
    """A sortable key of a set number. The date without a suffix sorts before .1."""
    if not isinstance(s, str) or not _SET.fullmatch(s):
        raise ValueError(f"bad set number: {s!r}")
    parts = s.split(".")
    suffix = int(parts[3]) if len(parts) == 4 else 0
    return int(parts[0]), int(parts[1]), int(parts[2]), suffix


# --- parsers ----------------------------------------------------------------------------------------
# Each parser keeps the fields of the wire shape, drops the rest, and raises ValueError with the name of
# the bad field. The satellite and the VM both call them on what came over the network.

def _need(d: dict, field: str):
    if not isinstance(d, dict):
        raise ValueError(f"{field}: not an object")
    if field not in d:
        raise ValueError(f"{field}: missing")
    return d[field]


def _text(value, field: str, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field}: not text")
    return value[:FREE_TEXT_MAX]


def _pattern(value, field: str, pattern: re.Pattern, *, nullable: bool = False, limit: int = FIELD_MAX) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > limit or not pattern.fullmatch(value):
        raise ValueError(f"{field}: bad value")
    return value


def _ident(value, field: str) -> str:
    """A satellite or report id: the pattern, and not made of dots only (a path part such as '..')."""
    value = _pattern(value, field, _ID)
    if set(value) <= {"."}:
        raise ValueError(f"{field}: dots only")
    return value


def _choice(value, field: str, choices: tuple, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if value not in choices:
        raise ValueError(f"{field}: not one of {', '.join(choices)}")
    return value


def _flag(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field}: not a yes/no value")
    return value


def _count(value, field: str, max_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field}: not a count of 0 or more")
    if max_value is not None and value > max_value:
        raise ValueError(f"{field}: over the limit")
    return value


def _list(value, field: str, max_items: int | None = None) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{field}: not a list")
    if max_items is not None and len(value) > max_items:
        raise ValueError(f"{field}: more than {max_items} entries")
    return value


def _parse_parts(value) -> dict[str, dict]:
    """The parts after `packages`, which has its fields in the status itself. A satellite of stage 1 has none."""
    if not isinstance(value, dict):
        raise ValueError("parts: not an object")
    return {part: {
        "set": _pattern(_need(value[part], "set"), "set", _SET, nullable=True),
        "sha256": _pattern(_need(value[part], "sha256"), "sha256", _SHA256),
        "can_back": _flag(_need(value[part], "can_back"), "can_back"),
    } for part in PARTS[1:] if part in value}


def parse_status(d) -> dict:
    """What a satellite sends about itself on each report."""
    return {
        "sat_id": _ident(_need(d, "sat_id"), "sat_id"),
        "channel": _choice(_need(d, "channel"), "channel", CHANNELS),
        "set": _pattern(_need(d, "set"), "set", _SET, nullable=True),
        "packages_sha256": _pattern(_need(d, "packages_sha256"), "packages_sha256", _SHA256),
        "board": _text(_need(d, "board"), "board", required=False),
        "model": _text(_need(d, "model"), "model", required=False),
        "health": _text(_need(d, "health"), "health"),
        "installing": _flag(_need(d, "installing"), "installing"),
        "booted_at_boot_id": _text(_need(d, "booted_at_boot_id"), "booted_at_boot_id"),
        # the owner pressed Install in Home Assistant; an older satellite does not send it
        "install_requested": _flag(d.get("install_requested", False), "install_requested"),
        "parts": _parse_parts(d.get("parts", {})),
    }


def parse_report(d) -> dict:
    """What a satellite sends after an installation step ends, with its result."""
    return {
        "id": _ident(_need(d, "id"), "id"),
        "sat_id": _ident(_need(d, "sat_id"), "sat_id"),
        "set": _pattern(_need(d, "set"), "set", _SET, nullable=True),
        "part": _choice(_need(d, "part"), "part", PARTS),
        "result": _choice(_need(d, "result"), "result", RESULTS),
        "stage": _text(_need(d, "stage"), "stage"),
        "error": _text(_need(d, "error"), "error", required=False),
    }


def _parse_item(d, part: str) -> dict:
    sha = _pattern(_need(d, "sha256"), "sha256", _SHA256)
    url = _need(d, "url")
    match = _FILE_URL.fullmatch(url) if isinstance(url, str) else None
    if match is None or match.group(1) != sha:
        raise ValueError("url: not the file route of this item")
    if match.group(2) is not None:
        _ident(match.group(2), "url")
    return {
        "name": _pattern(_need(d, "name"), "name", _PACKAGE),
        "version": _pattern(_need(d, "version"), "version", _VERSION),
        "sha256": sha,
        "size": _count(_need(d, "size"), "size", SIZE_MAX),
        "url": url,
        **({"filename": _pattern(_need(d, "filename"), "filename", _WHEEL, limit=FILENAME_MAX)}
           if part == "python" else {}),
    }


def _parse_note(d) -> dict:
    """One change of the set. The receiver writes the text, in the language of its reader."""
    old = _need(d, "old")
    return {
        "name": _pattern(_need(d, "name"), "name", _PACKAGE),
        "old": "" if old == "" else _pattern(old, "old", _VERSION),   # "" = the satellite does not have it yet
        "new": _pattern(_need(d, "new"), "new", _VERSION),
        "security": _flag(_need(d, "security"), "security"),
    }


def parse_offer(d) -> dict:
    """What the VM offers a satellite: nothing, an installation, or a way back. Times are seconds from now."""
    action = _choice(_need(d, "action"), "action", ACTIONS)
    set_number = _pattern(_need(d, "set"), "set", _SET, nullable=True)
    kind = _choice(_need(d, "kind"), "kind", KINDS, nullable=True)
    if action != "none" and (set_number is None or kind is None):
        raise ValueError("set: an installation or a way back needs a set and its kind")
    part = _choice(d.get("part", PARTS[0]), "part", PARTS)
    install = _list(_need(d, "install"), "install", LIST_MAX)
    remove = _list(_need(d, "remove"), "remove", LIST_MAX)
    notes = _list(_need(d, "notes"), "notes")
    return {
        "action": action,
        "part": part,
        "set": set_number,
        "kind": kind,
        "install": [_parse_item(i, part) for i in install],
        "remove": [_pattern(r, "remove", _PACKAGE) for r in remove],
        "reboot": _flag(_need(d, "reboot"), "reboot"),
        "manual": _flag(_need(d, "manual"), "manual"),
        "not_before": _count(_need(d, "not_before"), "not_before"),
        "reason": _text(_need(d, "reason"), "reason"),
        "latest": _pattern(_need(d, "latest"), "latest", _SET, nullable=True),
        "notes": [_parse_note(n) for n in notes[:NOTES_MAX]],
        # the parts whose list the VM needs; an older server only says `send_packages`
        "send": [_choice(p, "send", PARTS) for p in _list(d.get("send", []), "send", len(PARTS))],
    }

