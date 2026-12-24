"""The search for the guilty package after a failure in alpha (spec 2026-12-23 §12). Pure: no I/O, no clock.

The search is a dict in the state: `queue` = the groups still to try, `group` and `set` = the open try (the set that has
only that group), `tries` = tries so far. All its packages are suspects, and a new set leaves them out, except the group
that it tries. There is one way in and one way on: a group failed.
"""
from __future__ import annotations

from friday_agent_core.system_ota import GUILTY_TRIES

from .proof import split

PASS_S = 3600        # a group that is healthy this long is not guilty; its set goes on with the normal proof


def names(search: dict | None) -> set[str]:
    """Every suspect."""
    return {n for group in [*search["queue"], search["group"]] for n in group} if search else set()


def pins(search: dict | None, trying: bool) -> set[str]:
    """What a new set leaves out. `trying` = an alpha can try a group now: the open one, else the next one."""
    if not search or not trying:
        return names(search)
    return {n for group in (search["queue"] if search["set"] else search["queue"][1:]) for n in group}


def failed(search: dict | None, group: list[str], deps: dict[str, list[str]], tried: bool,
           ) -> tuple[dict | None, list[str], bool]:
    """(search, packages to hold now, gave up). `tried` = the group of the open try; else a group from outside (the
    first failure, or a group that had passed). It is divided; one that cannot be divided is held."""
    search = search or {"queue": [], "group": [], "set": None, "tries": 0, "deps": {}}
    search["deps"].update(deps)
    if tried:
        search.update(group=[], set=None)
    first, second = split(group, {k: set(v) for k, v in search["deps"].items()})
    last = search["tries"] >= GUILTY_TRIES
    gave_up = bool(second) and last
    if second and not last:
        search["queue"][:0] = [first, second]
        return search, [], False
    # the groups never tried are not proven guilty of anything: they are not held
    return (None if last or not names(search) else search), sorted(group), gave_up


def opened(search: dict, number: str, group: set[str]) -> None:
    """A set closed with this group: the next one of the queue, or the open one with a severe update more."""
    if not search["set"]:
        search["queue"].pop(0)
        search["tries"] += 1
    search.update(group=sorted(group), set=number)


def reopen(search: dict) -> None:
    """The open try ends without an answer: its group is the next one again."""
    if search["set"]:
        search["queue"].insert(0, search["group"])
        search.update(group=[], set=None)


def passed(search: dict) -> dict | None:
    """The open try, or else the next group, is not guilty. None = nothing is left to try."""
    if search["set"]:
        search.update(group=[], set=None)
    else:
        search["queue"].pop(0)
    return search if search["queue"] else None
