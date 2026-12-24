"""The search for the guilty package after a failure in alpha (spec 2026-12-23 §12). Pure: no I/O, no clock.

The search is a dict in the state: `queue` = the groups still to try, `group` and `set` = the open try (the set that has
only that group), `tries` = tries so far. All its packages are suspects, and a new set leaves them out, except the group
that it tries. A package leaves the search only when it is held or when nobody doubts it any more (rules.py).
"""
from __future__ import annotations

from collections.abc import Collection

from friday_agent_core.system_ota import GUILTY_TRIES

from .proof import split

PASS_S = 3600        # an alpha that is healthy this long with a version that failed there clears it


def names(search: dict | None) -> set[str]:
    """Every suspect."""
    return {n for group in [*search["queue"], search["group"]] for n in group} if search else set()


def failed(search: dict | None, group: list[str], deps: dict[str, list[str]]) -> tuple[dict | None, list[str], bool]:
    """(search, packages to hold now, gave up). A group failed: it is divided; one that cannot be divided is held.
    When it was in the open try, that try is over, and what is left of its group waits again."""
    search = search or {"queue": [], "group": [], "set": None, "tries": 0, "deps": {}}
    search["deps"].update(deps)
    if set(group) & set(search["group"]):
        rest = [n for n in search["group"] if n not in group]
        search["queue"][:0] = [rest] if rest else []
        search.update(group=[], set=None)
    first, second = split(group, {k: set(v) for k, v in search["deps"].items()})
    last = search["tries"] >= GUILTY_TRIES
    if second and not last:
        search["queue"][:0] = [first, second]
        return search, [], False
    if last:         # the other groups are not proven guilty: they are not held, and one new try has all of them
        rest = sorted(names(search))
        search.update(queue=[rest] if rest else [], group=[], set=None, tries=0)
    return search if names(search) else None, sorted(group), bool(second)


def opened(search: dict, number: str, group: Collection[str]) -> None:
    """A set closed with this group: the next one of the queue, or the open one with a severe update more."""
    if not search["set"]:
        search["queue"].pop(0)
        search["tries"] += 1
    search.update(group=sorted(group), set=number)


def reopen(search: dict) -> None:
    """The open try ends without an answer: its group is the next one again, and it does not count."""
    if search["set"]:
        search["queue"].insert(0, search["group"])
        search.update(group=[], set=None, tries=search["tries"] - 1)


def only(search: dict | None, doubted: Collection[str]) -> dict | None:
    """The search with only the packages that somebody still doubts; None when none is left. An open try whose group
    has none of them has passed."""
    if not search:
        return None
    search["queue"] = [left for group in search["queue"] if (left := [n for n in group if n in doubted])]
    if not any(n in doubted for n in search["group"]):
        search.update(group=[], set=None)
    return search if names(search) else None
