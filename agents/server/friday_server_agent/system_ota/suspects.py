"""The search for the guilty package after a failure in alpha (spec 2026-12-23 §12). Pure: no I/O, no clock.

The search is a dict in the state: `queue` = the groups still to try, `group` and `set` = the try that runs now,
`tries` = try sets closed so far. The groups after the next one are pinned when its set closes, so the set has only that group.
"""
from __future__ import annotations

from friday_agent_core.system_ota import GUILTY_TRIES

from .proof import split


def start(versions: dict[str, str], deps: dict[str, list[str]]) -> tuple[dict | None, list[str]]:
    """(search, names to hold now). `versions` = the changed packages. No search when they cannot be divided."""
    first, second = split(list(versions), {k: set(v) for k, v in deps.items()})
    if not second:
        return None, first
    return {"queue": [first, second], "group": None, "set": None, "tries": 0, "versions": versions,
            "deps": deps}, []


def pins(search: dict) -> set[str]:
    """What the next try leaves out: the groups after the one it has."""
    rest = search["queue"] if search["group"] else search["queue"][1:]
    return {name for group in rest for name in group}


def next_try(search: dict) -> None:
    """Takes the next group. The caller closes its set and writes `set`; a group whose set could not be closed
    (a download, a restart of the VM) is still the one to try."""
    if not search["group"]:
        search["group"] = search["queue"].pop(0)


def passed(search: dict) -> dict | None:
    """The try proved its group. None = nothing is left to try."""
    search.update(group=None, set=None)
    return search if search["queue"] else None


def failed(search: dict) -> tuple[dict | None, list[str], bool]:
    """(search, names to hold, gave up). The failed group is divided; one that cannot be divided is held."""
    group = search["group"]
    first, second = split(group, {k: set(v) for k, v in search["deps"].items()})
    held: list[str] = []
    if not second:
        held = group
    elif search["tries"] >= GUILTY_TRIES:
        return None, group, True
    else:
        search["queue"][:0] = [first, second]
    search.update(group=None, set=None)
    if not search["queue"] or search["tries"] >= GUILTY_TRIES:
        search = None     # the groups never tried are not proven guilty of anything: they are not held
    return search, held, False
