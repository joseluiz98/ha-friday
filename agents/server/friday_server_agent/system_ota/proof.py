"""Pure rules of the System OTA on the VM (spec 2026-12-23 §5.2–5.4, §12): proof time, channels, held sets, limits.

No I/O and no clock: every rule takes `now` in seconds from the VM clock. The satellites' clocks (a Pi 3 starts with
the wrong time after a power cut) never reach these rules.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from friday_agent_core.system_ota import (
    ALPHA_SEEN_S, CHANNELS, DAILY_LIMIT, DAY_S, PROOF_GAP_S, PROOF_S, PROOF_SEVERE_S, number_key,
)


@dataclass
class Proof:
    started_at: float | None = None  # the first healthy report on this set
    healthy_s: float = 0.0           # healthy time with an alpha satellite on and healthy
    last_ok_at: float | None = None  # the last healthy report, None after a report that was not healthy
    failed: bool = False             # an alpha satellite failed on this set
    stopped: bool = False            # the owner stopped the promotion of this set
    promoted: bool = False           # the owner promoted it by hand (no alpha satellite to prove it)
    severe: bool = False             # a severe flaw: 24 h of proof instead of 48


def tick(p: Proof, alpha_ok: bool, now: float) -> Proof:
    """Records one report on a set. Only the time between two healthy reports at most PROOF_GAP_S apart counts.

    `alpha_ok` means: at least one alpha satellite is on and healthy on this set now, worked out by the caller over
    all the alpha satellites. It is not the health of the one satellite that reports. A report that is not healthy
    breaks the chain, so the healthy time after it starts again from zero.
    """
    if not alpha_ok:
        return replace(p, last_ok_at=None)
    healthy = p.healthy_s
    if p.last_ok_at is not None and 0 <= now - p.last_ok_at <= PROOF_GAP_S:
        healthy += now - p.last_ok_at
    started = p.started_at if p.started_at is not None else now
    return replace(p, started_at=started, healthy_s=healthy, last_ok_at=now)


def complete(p: Proof) -> bool:
    return p.healthy_s >= (PROOF_SEVERE_S if p.severe else PROOF_S)


def proven(p: Proof) -> bool:
    """By its time, or by the owner. Whether it may go to stable also depends on `failed` and `stopped`."""
    return complete(p) or p.promoted


def paused(proofs: dict[str, Proof], names: Callable[[str], set[str]]) -> dict[str, str]:
    """{set: the stopped set that pauses it}. A stop holds the promotion of its changes: no set from that one on that
    holds one of these packages goes to stable, or the next set would carry the fault there. `names(set)` = packages."""
    out: dict[str, str] = {}
    for stop in (s for s, p in proofs.items() if p.stopped):
        for n in proofs:
            if n == stop or number_key(n) > number_key(stop) and names(n) & names(stop):
                out.setdefault(n, stop)
    return out


def _in_proof(n: str, proofs: dict[str, Proof]) -> bool:
    """A set still waiting for its proof, or stopped: a stopped set is never stable, so it counts as in proof."""
    p = proofs.get(n)
    return p is not None and (p.stopped or not proven(p))


def alphas(devices: dict[str, dict], now: float) -> list[str]:
    """The satellites on alpha that the VM has seen lately. An old record does not make a tester."""
    return sorted(sid for sid, d in devices.items()
                  if d.get("channel") == "alpha" and now - d["last_seen"] <= ALPHA_SEEN_S)


def target_for(channel: str, sets: list[str], proofs: dict[str, Proof], held: set[str]) -> str | None:
    """The newest set this device may get on `channel`; `sets` is oldest first.

    alpha: any set that is not held, failed or stopped. It needs no proof.
    stable: a set with a complete proof or promoted by hand, not held, failed or stopped. A stop holds until resumed.

    The caller compares the result with number_key. A satellite keeps what it has: a target below its own set does not
    move it down; only an explicit go back does.
    """
    if channel not in CHANNELS:
        raise ValueError(f"channel: {channel!r} is not one of {', '.join(CHANNELS)}")
    for n in reversed(sets):
        if n in held:
            continue
        p = proofs.get(n)
        if channel == "alpha":
            if p is not None and (p.failed or p.stopped):
                continue
            return n
        if p is None or p.failed or p.stopped or not proven(p):
            continue
        return n
    return None


def suspects(failed: list[str], proofs: dict[str, Proof], sets: list[str]) -> list[str]:
    """The sets to hold after a failure: the failed one, and each older set still in proof.

    The VM cannot tell which of the two is guilty while both are in proof, so both wait.
    """
    out: set[str] = set()
    for f in failed:
        if f not in sets:
            continue
        out.add(f)
        for older in sets[:sets.index(f)]:
            if _in_proof(older, proofs):
                out.add(older)
    return [n for n in sets if n in out]


def components(packages: list[str], deps: dict[str, Iterable[str]]) -> list[list[str]]:
    """The packages in the smallest groups that keep each one with what it needs (within the list)."""
    names = sorted(set(packages))
    parent = {n: n for n in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for pkg in names:
        for dep in deps.get(pkg, ()):
            if dep in parent:
                parent[find(pkg)] = find(dep)
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    return list(groups.values())


def split(packages: list[str], deps: dict[str, Iterable[str]]) -> tuple[list[str], list[str]]:
    """Two groups of about the same size. A package stays in the group of what it needs (within the list).

    The second group is empty when the set cannot be divided: one package, or packages that all depend on each other.
    """
    first: list[str] = []
    second: list[str] = []
    for group in sorted(components(packages, deps), key=lambda g: (-len(g), g[0])):
        (first if len(first) <= len(second) else second).extend(group)
    return sorted(first), sorted(second)


def may_install(history: list[float], now: float, severe: bool) -> bool:
    """True when a satellite may start one more installation now. A severe set ignores the daily limit.

    The window is 24 h back from `now`: an installation exactly 24 h old no longer counts.
    """
    if severe:
        return True
    recent = [t for t in history if now - t < DAY_S]
    return len(recent) < DAILY_LIMIT
