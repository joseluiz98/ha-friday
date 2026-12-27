"""The parts of the System OTA together (spec 2026-12-23 §5). Each part is a lane: one SystemOta with its own sets,
proof, holds and search, so a failure of one part cannot hold another. Here is only what the lanes share: the numbers,
the daily limit, one offer at a time for each satellite, which part a fault is of, and one page.

A satellite says one thing about its health and one about an installation. The lane that it is about hears it. For the
others the satellite is like one with the voice switched off: no proof, and no fault.

The server (server_part.py) is no lane: it has one target and its own rules. Its numbers, its look and its page are here.

A fault has one owner at a time, but any set there can be the cause. So from its start until its verdict, or until the
satellite is well again, no unproven set that this alpha has gets proof, from any alpha: others() says `fault`, and
rules.py holds the proofs.
"""
from __future__ import annotations

import logging
import threading
import time

from friday_agent_core import third_party
from friday_agent_core.system_ota import DAY_S, PARTS, number_key, parse_report, parse_status

from ..ota import notify as nt
from .orchestrator import SystemOta
from .rules import HEALTHY, VOICE_OFF
from .store import EVENTS_SHOWN, Unreadable
from .view import STATES

LOG = logging.getLogger("friday_server_agent.system_ota")
MAIN = PARTS[0]        # the part of stage 1: a satellite always has it, and it hears what is of nobody
SERVER = "server"       # the part, and the sat_id of its only target
_IN_PART = ("part", "set", "state", "proof", "held", "can_go_back", "reason", "blocked")


def taken(lanes: dict[str, SystemOta]) -> list[str]:
    """The numbers of all sets: one number names one set, whatever its part."""
    return [n for lane in lanes.values() for n in lane.store.numbers()]


def others(lanes: dict[str, SystemOta], part: str, sat_id: str) -> dict:
    """What the other parts did and do on this satellite, and if it has a fault that no part has cleared. One lane alone
    has no such fault: it holds its own sets."""
    there = {p: d for p, lane in lanes.items() if (d := lane.store.data["devices"].get(sat_id))}
    works = {p: d for p, d in there.items() if sat_id not in lanes[p].deaf}
    return {"history": [at for p, d in there.items() if p != part for at in d["history"]],
            "busy": any(_active(d) for p, d in works.items() if p != part),
            "fault": len(lanes) > 1 and any(d["sick"] or d["broken"] or _judging(d) for d in works.values())}


def _active(d: dict) -> bool:
    return bool(d["installing"] or d["offer_open"] or d["go_back"])


def _judging(d: dict) -> bool:
    """It goes back because of a fault, and nobody knows yet if its set is guilty."""
    return bool(d["go_back"]) and d["go_back"]["why"] == "fault" and not d["go_back"]["judged"]


def _turn(d: dict) -> tuple:
    """Who goes first when nothing is open: the part whose last try was not refused, then the one that waits longer."""
    return bool(d["refused"]), d["refused_at"] if d["refused"] else 0, max(d["history"], default=0)


def _weight(offer: dict) -> int:
    """The smallest is what the satellite hears. That one part has nothing to do says less than why another waits."""
    if offer["reason"] == "installing":
        return 0
    return 1 if offer["action"] != "none" else {"busy": 3, "up_to_date": 4}.get(offer["reason"], 2)


class Lanes:
    def __init__(self, lanes: dict[str, SystemOta], off: dict[str, str] | None = None, watched=None,
                 clock=time.time, server=None):
        """`packages` is always there. Make it before any thread uses a lane, with the lanes in the order of PARTS and
        with `taken` and `others` of this module, bound to the same dict. `off`: part -> why it did not start.
        `watched`: the releases that are only told (watched.Watched). `server`: server_part.ServerPart. Nothing of it is
        called with the lock of the lanes held: its callbacks take that lock, and the one of the OTA."""
        self.lanes, self.watched, self.off, self.server = lanes, watched, off or {}, server
        self._clock = clock
        self._off = [self._part_off(part, why, clock()) for part, why in self.off.items()]
        self._broke: dict[str, dict] = {}       # the cycle of the server that raises now -> its notice
        # The server looks before the Python part, whose tests take hours: a severe fix must not wait for them. All looks
        # are in one thread, so two sets never get one number, whatever the order.
        self._looks = {MAIN: lanes[MAIN], **({SERVER: server} if server else {}), **lanes}
        self._lock = lanes[MAIN].store.lock
        self._looking = threading.Lock()                 # two looks could give one number to two sets
        for lane in lanes.values():
            lane.store.lock = self._lock                 # a lane reads the state of the others: two locks could block
            lane._planning = lanes[MAIN]._planning       # one plan at a time: the other request thread stays free

    @staticmethod
    def _part_off(part: str, why: str, since: float) -> dict:
        return {"kind": "part_off", "sat_id": None, "detail": why, "since": since, "part": part}

    # ---- what a satellite sends

    def status(self, data: dict) -> dict:
        s = parse_status(data)
        said = {MAIN: {"set": s["set"], "sha256": s["packages_sha256"], "can_back": True}, **s["parts"]}
        with self._lock:
            devices = {}
            for part, lane in self.lanes.items():
                if part in said:
                    d = lane._device(s["sat_id"])
                    if not s["installing"]:      # a lane reads the others before they hear this status
                        d["installing"] = False
                        if s["health"] == HEALTHY:
                            d["sick"] = None
                        elif s["health"] != VOICE_OFF:
                            d["sick"] = d["sick"] or {"since": lane._clock(), "told": False}
                    devices[part] = dict(d)
                else:
                    self._safe(part, lane.absent, s["sat_id"])
            whose = self._whose(s, said, devices)
        # what goes back is first, then what the fault is of (it can go back now), then the open offer
        order = sorted(devices, key=lambda p: (not devices[p]["go_back"], p != whose, not devices[p]["offer_open"],
                                               _turn(devices[p])))
        offers, failed = [], None
        for part in order:
            mine = said[part]
            try:
                offers.append(self.lanes[part].hear({**s, "set": mine["set"], "packages_sha256": mine["sha256"]},
                                                    concerned=whose in (None, part), can_back=mine["can_back"]))
                self.lanes[part].deaf.discard(s["sat_id"])
            except Exception as err:  # noqa: BLE001 - a damaged part does not stop the updates of another
                LOG.warning("System OTA %s: status failed: %s", part, type(err).__name__)
                failed = err
                if not (s["installing"] and whose == part):      # what it had open there may never end
                    self.lanes[part].deaf.add(s["sat_id"])
        if not offers:
            raise failed
        return {**min(offers, key=_weight), "send": [part for offer in offers for part in offer["send"]]}

    @staticmethod
    def _safe(part: str, call, *args, default=None):
        """What one part says. A damaged part does not stop the others."""
        try:
            return call(*args)
        except Exception as err:  # noqa: BLE001
            LOG.warning("System OTA %s: %s failed: %s", part, call.__name__, type(err).__name__)
            return default

    def _whose(self, s: dict, said: dict, devices: dict[str, dict]) -> str | None:
        """The part that an installation or a fault is of. None: nothing is wrong, so it is about all of them.

        A fault is of the part that goes back already, until that is judged, also when the satellite is well again. Else
        of a part that is broken there, else of the newest unproven installation that can go back: when the fault stays
        after that, the next one is asked. Last comes one that cannot go back: the owner is told."""
        works = {p: d for p, d in devices.items() if s["sat_id"] not in self.lanes[p].deaf}
        if s["installing"]:
            return max(devices, key=lambda p: (p in works and _active(devices[p]), devices[p]["installing"],
                                               devices[p]["offer_open"], bool(devices[p]["go_back"])))
        judging = [p for p, d in works.items() if _judging(d)]
        if s["health"] == VOICE_OFF or s["health"] == HEALTHY and not judging:
            return None
        if owner := judging or [p for p, d in works.items() if d["go_back"]] or [
                p for p, d in works.items() if d["broken"]]:
            return owner[0]
        unproven = [p for p in works if self._safe(p, self.lanes[p].unproven, said[p]["set"])]
        return max(unproven, key=lambda p: (works[p]["can_back"] and said[p]["can_back"], works[p]["installed_at"],
                                            PARTS.index(p)), default=MAIN)

    def report(self, data: dict) -> dict:
        part = parse_report(data)["part"]
        if part not in self.lanes:      # an error would keep it on the satellite for ever, with all the later reports
            LOG.warning("System OTA: a report of the part %s, which did not start here", part)
            return {"ok": True}
        try:
            return self.lanes[part].report(data)
        except ValueError as err:       # the report is good (parse_report): not a 400, the satellite sends it again
            raise RuntimeError(f"{part} is damaged") from err

    def put_packages(self, sat_id: str, raw: bytes, part: str = MAIN) -> None:
        if part not in self.lanes:
            raise ValueError("part")
        self.lanes[part].put_packages(sat_id, raw)

    def package_file(self, sat_id: str, sha256: str) -> str | None:
        return next((path for lane in self.lanes.values() if (path := lane.package_file(sat_id, sha256))), None)

    # ---- the owner

    def action(self, name: str, set_number: str | None, sat_id: str | None = None, part: str | None = None) -> dict:
        """Without `part`, the number says it, or the target."""
        server = self.server
        if server and (part == SERVER or part is None and (sat_id == SERVER or set_number in server.store.numbers())):
            return server.action(name, set_number)
        with self._lock:
            part = part or next((p for p, lane in self.lanes.items() if set_number in lane.store.numbers()), MAIN)
            if part not in self.lanes:
                return {"ok": False, "error": "unknown_part"}
            if name == "go_back":       # an offer that is only open does not count: the way back goes before it
                there = [lane.store.data["devices"].get(sat_id) for p, lane in self.lanes.items()
                         if p != part and sat_id not in lane.deaf]
                if any(d and (d["installing"] or d["go_back"]) for d in there):
                    return {"ok": False, "error": "installing"}
            return self.lanes[part].action(name, set_number, sat_id)

    def overall(self) -> str:
        states = [self._safe(part, lane.overall, default="error") for part, lane in self._looks.items()]
        return "error" if self._broke else min(states, key=STATES.index)

    def _server_view(self) -> dict:
        """A cycle that raises can leave an old state there that looks good."""
        view = self._safe(SERVER, self.server.view) or self.server.view_damaged()
        if self._broke:
            view["targets"] = [{**target, "state": "error"} for target in view["targets"]]
        return view

    def entity(self) -> dict | None:
        """The `System` entity of the server; None when it cannot say it."""
        return self._safe(SERVER, self.server.entity)

    def view(self) -> dict:
        """The page: the shape of one lane. A target shows its part in the worst state, and each one in `parts`."""
        with self._lock:
            views = {part: self._safe(part, lane.view) or lane.view_damaged() for part, lane in self.lanes.items()}
        if self.server:
            views[SERVER] = self._server_view()
        found: dict[str, list[dict]] = {}
        audit: dict[str, dict] = {}
        for part, view in views.items():
            for target in view["targets"]:
                found.setdefault(target["sat_id"], []).append({**target, "part": part})
            for sat_id, lines in view["audit"].items():
                audit.setdefault(sat_id, lines)
        targets = []
        for _, parts in sorted(found.items()):
            worst = min(parts, key=lambda t: (STATES.index(t["state"]), t["reason"] == "busy"))
            targets.append({**{k: v for k, v in worst.items() if k != "part"},
                            "parts": [{k: t[k] for k in _IN_PART} for t in parts]})

        def joined(what: str) -> list[dict]:
            return [{**line, "part": part} for part, view in views.items() for line in view[what]]

        told = self._off + list(self._broke.values()) + (self.watched.notices() if self.watched else [])
        behind = [{**line, "part": part} for part, lane in self.lanes.items()
                  for line in getattr(lane.box, "blocked", list)()]
        with self._lock:
            told += self._held_by_fault()
        held = [{**line, "part": part} for part, view in views.items() for line in view.get("held", [])]
        return {"targets": targets, "audit": audit, "notices": joined("notices") + told, "behind": behind, "held": held,
                "sets": sorted(joined("sets"), key=lambda s: number_key(s["number"]), reverse=True),
                "history": sorted(joined("history"), key=lambda e: e["at"], reverse=True)[:EVENTS_SHOWN],
                "testing": [{**view["testing"], "part": part} for part, view in views.items()
                            if view.get("testing")]}

    def _held_by_fault(self) -> list[dict]:
        """A notice for each part with sets that wait for more than a day, because an alpha had a fault and nobody knows
        that it has passed. Not when a part is broken there: the owner was told."""
        out, now = [], self.lanes[MAIN]._clock()
        for sat_id in sorted({s for lane in self.lanes.values() for s in lane._seen()}) if len(self.lanes) > 1 else []:
            there = {p: d for p, lane in self.lanes.items() if (d := lane._seen().get(sat_id))}
            if any(d["broken"] or d["channel"] != "alpha" for d in there.values()):
                continue
            for part, d in there.items():
                if d["sick"] and now - d["sick"]["since"] >= DAY_S and (
                        held := self._safe(part, self.lanes[part].unproven_there, sat_id)):
                    out.append({"kind": "held_by_fault", "sat_id": sat_id, "detail": ", ".join(held),
                                "since": d["sick"]["since"], "part": part})
        return out

    def _tell_held(self) -> None:
        """One message for each fault, whatever the number of parts."""
        with self._lock:
            for sat_id in {n["sat_id"] for n in self._held_by_fault()}:
                sick = [d["sick"] for lane in self.lanes.values()
                        if (d := lane.store.data["devices"].get(sat_id)) and d["sick"]]
                if not any(s["told"] for s in sick):
                    main = self.lanes[MAIN]
                    main._tell(nt.format_system_held_by_fault(main._name(sat_id)))
                    for s in sick:
                        s["told"] = True

    # ---- the cycles

    def _each(self, parts: dict, cycle: str, *args) -> list:
        """One part after the other. A failure of one does not stop the others, and is raised at the end."""
        out, failed = [], None
        for part, lane in parts.items():
            try:
                out.append(getattr(lane, cycle)(*args))
                if part == SERVER:
                    self._broke.pop(cycle, None)
            except Exception as err:  # noqa: BLE001
                why = str(err) if isinstance(err, Unreadable) else type(err).__name__
                LOG.warning("System OTA %s: cycle failed: %s", part, why)
                failed = failed or err
                if part == SERVER and cycle not in self._broke:
                    self._broke = {**self._broke, cycle: self._part_off(SERVER, why, self._clock())}
        if failed:
            raise failed
        return out

    def look(self, full: bool = False) -> bool:
        with self._looking:
            try:
                return False not in self._each(self._looks, "look", full)     # the server says nothing: it looks daily
            finally:
                self._look_watched()

    def _look_watched(self) -> None:
        try:
            if self.watched:
                self.watched.look(third_party.load())
        except Exception as err:  # noqa: BLE001 - only a notice
            LOG.warning("System OTA: watched releases failed: %s", type(err).__name__)

    def watch(self) -> None:
        self._safe(MAIN, self._tell_held)       # first: watch() of a lane saves this and sends the message
        self._each(self.lanes, "watch")

    def watch_server(self) -> None:
        """In a thread of its own: a change of the server takes 20 minutes."""
        self._each({SERVER: self.server}, "watch")

    def close(self) -> None:
        if self.server:
            self.server.close()

    @property
    def blind(self) -> bool:
        return any(lane.blind for lane in self._looks.values())

    @property
    def damaged(self) -> bool:
        return any(lane.store.damaged for lane in self._looks.values())
