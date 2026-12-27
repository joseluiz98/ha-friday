"""The parts of the System OTA together (spec 2026-12-23 §5). Each part is a lane: one SystemOta with its own sets,
proof, holds and search, so a failure of one part cannot hold another. Here is only what the lanes share: the numbers,
the daily limit, one offer at a time for each satellite, which part a fault is of, and one page.

A satellite says one thing about its health and one about an installation. The lane that it is about hears it. For the
others the satellite is like one with the voice switched off: no proof, and no fault.
"""
from __future__ import annotations

import logging
import threading
import time

from friday_agent_core import third_party
from friday_agent_core.system_ota import PARTS, number_key, parse_report, parse_status

from .orchestrator import SystemOta
from .rules import HEALTHY, VOICE_OFF, new_device
from .store import EVENTS_SHOWN
from .view import STATES

LOG = logging.getLogger("friday_server_agent.system_ota")
MAIN = PARTS[0]        # the part of stage 1: a satellite always has it, and it hears what is of nobody
_IN_PART = ("part", "set", "state", "proof", "held", "can_go_back", "reason", "blocked")


def taken(lanes: dict[str, SystemOta]) -> list[str]:
    """The numbers of all sets: one number names one set, whatever its part."""
    return [n for lane in lanes.values() for n in lane.store.numbers()]


def others(lanes: dict[str, SystemOta], part: str, sat_id: str) -> dict:
    """What the other parts did and do on this satellite."""
    found = [d for p, lane in lanes.items() if p != part and (d := lane.store.data["devices"].get(sat_id))]
    return {"history": [at for d in found for at in d["history"]],
            "busy": any(d["installing"] or d["offer_open"] or d["go_back"] for d in found)}


def _weight(offer: dict) -> int:
    """The smallest is what the satellite hears. That one part has nothing to do says less than why another waits."""
    if offer["reason"] == "installing":
        return 0
    return 1 if offer["action"] != "none" else {"busy": 3, "up_to_date": 4}.get(offer["reason"], 2)


class Lanes:
    def __init__(self, lanes: dict[str, SystemOta], off: dict[str, str] | None = None, watched=None,
                 clock=time.time):
        """`packages` is always there. Make it before any thread uses a lane, with the lanes in the order of PARTS and
        with `taken` and `others` of this module, bound to the same dict. `off`: part -> why it did not start.
        `watched`: the releases that are only told (watched.Watched)."""
        self.lanes, self.watched, self.off = lanes, watched, off or {}
        self._off = [{"kind": "part_off", "sat_id": None, "detail": why, "since": clock(), "part": part}
                     for part, why in self.off.items()]
        self._lock = lanes[MAIN].store.lock
        self._looking = threading.Lock()                 # two looks could give one number to two sets
        for lane in lanes.values():
            lane.store.lock = self._lock                 # a lane reads the state of the others: two locks could block
            lane._planning = lanes[MAIN]._planning       # one plan at a time: the other request thread stays free

    # ---- what a satellite sends

    def status(self, data: dict) -> dict:
        s = parse_status(data)
        said = {MAIN: {"set": s["set"], "sha256": s["packages_sha256"], "can_back": True}, **s["parts"]}
        with self._lock:
            devices = {}
            for part, lane in self.lanes.items():
                if part in said:
                    devices[part] = dict(lane.store.data["devices"].get(s["sat_id"]) or new_device())
                else:
                    lane.absent(s["sat_id"])
            whose = self._whose(s, said, devices)
        # what goes back is first, then what the fault is of (it can go back now), then the open offer
        order = sorted(devices, key=lambda p: (not devices[p]["go_back"], p != whose, not devices[p]["offer_open"]))
        offers, failed = [], None
        for part in order:
            mine = said[part]
            try:
                offers.append(self.lanes[part].hear({**s, "set": mine["set"], "packages_sha256": mine["sha256"]},
                                                    concerned=whose in (None, part), can_back=mine["can_back"]))
            except Exception as err:  # noqa: BLE001 - a damaged part does not stop the updates of another
                LOG.warning("System OTA %s: status failed: %s", part, type(err).__name__)
                failed = err
        if not offers:
            raise failed
        return {**min(offers, key=_weight), "send": [part for offer in offers for part in offer["send"]]}

    def _whose(self, s: dict, said: dict, devices: dict[str, dict]) -> str | None:
        """The part that an installation or a fault is of. None: nothing is wrong, so it is about all of them.

        A fault is of the part that goes back already, until that is judged. Else of the newest installation without a
        proof, among those that can go back: when the fault stays after that, the next one is asked."""
        if s["installing"]:
            return max(devices, key=lambda p: (devices[p]["installing"], devices[p]["offer_open"],
                                               bool(devices[p]["go_back"])))
        if s["health"] in (HEALTHY, VOICE_OFF):
            return None
        back = [p for p in devices if devices[p]["go_back"]]
        if back:
            return back[0]
        suspects = [p for p in devices if devices[p]["can_back"] and said[p]["can_back"]
                    and self.lanes[p].unproven(said[p]["set"])]
        return max(suspects, key=lambda p: (devices[p]["installed_at"], PARTS.index(p)), default=MAIN)

    def report(self, data: dict) -> dict:
        part = parse_report(data)["part"]
        if part not in self.lanes:      # an error would keep it on the satellite for ever, with all the later reports
            LOG.warning("System OTA: a report of the part %s, which did not start here", part)
            return {"ok": True}
        return self.lanes[part].report(data)

    def put_packages(self, sat_id: str, raw: bytes, part: str = MAIN) -> None:
        if part not in self.lanes:
            raise ValueError("part")
        self.lanes[part].put_packages(sat_id, raw)

    def package_file(self, sat_id: str, sha256: str) -> str | None:
        return next((path for lane in self.lanes.values() if (path := lane.package_file(sat_id, sha256))), None)

    # ---- the owner

    def action(self, name: str, set_number: str | None, sat_id: str | None = None, part: str | None = None) -> dict:
        """Without `part`, the number says it."""
        with self._lock:
            part = part or next((p for p, lane in self.lanes.items() if set_number in lane.store.numbers()), MAIN)
            if part not in self.lanes:
                return {"ok": False, "error": "unknown_part"}
            if name == "go_back":       # an offer that is only open does not count: the way back goes before it
                there = [lane.store.data["devices"].get(sat_id) for p, lane in self.lanes.items() if p != part]
                if any(d and (d["installing"] or d["go_back"]) for d in there):
                    return {"ok": False, "error": "installing"}
            return self.lanes[part].action(name, set_number, sat_id)

    def overall(self) -> str:
        return min((lane.overall() for lane in self.lanes.values()), key=STATES.index)

    def view(self) -> dict:
        """The page: the shape of one lane. A target shows its part in the worst state, and each one in `parts`."""
        with self._lock:
            views = {part: lane.view() for part, lane in self.lanes.items()}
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

        told = self._off + (self.watched.notices() if self.watched else [])
        behind = [{**line, "part": part} for part, lane in self.lanes.items()
                  for line in getattr(lane.box, "blocked", list)()]
        return {"targets": targets, "audit": audit, "notices": joined("notices") + told, "behind": behind,
                "sets": sorted(joined("sets"), key=lambda s: number_key(s["number"]), reverse=True),
                "history": sorted(joined("history"), key=lambda e: e["at"], reverse=True)[:EVENTS_SHOWN],
                "testing": [{**view["testing"], "part": part} for part, view in views.items() if view["testing"]]}

    # ---- the cycles

    def _each(self, call) -> list:
        """One lane after the other. A failure of one does not stop the others, and is raised at the end."""
        out, failed = [], None
        for part, lane in self.lanes.items():
            try:
                out.append(call(lane))
            except Exception as err:  # noqa: BLE001
                LOG.warning("System OTA %s: cycle failed: %s", part, type(err).__name__)
                failed = failed or err
        if failed:
            raise failed
        return out

    def look(self, full: bool = False) -> bool:
        with self._looking:
            try:
                return all(self._each(lambda lane: lane.look(full)))
            finally:
                self._look_watched()

    def _look_watched(self) -> None:
        try:
            if self.watched:
                self.watched.look(third_party.load())
        except Exception as err:  # noqa: BLE001 - only a notice
            LOG.warning("System OTA: watched releases failed: %s", type(err).__name__)

    def watch(self) -> None:
        self._each(lambda lane: lane.watch())

    @property
    def blind(self) -> bool:
        return any(lane.blind for lane in self.lanes.values())

    @property
    def damaged(self) -> bool:
        return any(lane.store.damaged for lane in self.lanes.values())
