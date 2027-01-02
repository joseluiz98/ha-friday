"""What the owner sees of the System OTA: the state of each target, the notices and the page (spec 2026-12-23 §13).
It only reads the state. SystemOta (orchestrator.py) has the helpers that it uses."""
from __future__ import annotations

import json

from friday_agent_core.system_ota import DAY_S, HELD_S, NO_SAFE_MOMENT_S, PROOF_S, PROOF_SEVERE_S, number_key

from .. import satellite_names
from . import proof as pr
from . import suspects
from .look import _OUR_PATH, SETS_SHOWN
from .rules import AWAY_S

SOURCE_ERROR_AFTER_S = 24 * 3600    # a source that fails this long is shown
STATES = ("error", "held", "no_alpha", "waiting", "in_proof", "current")   # worst first
SEARCH_STUCK_S = 3 * DAY_S          # a search for the guilty package that does not move
REFUSED_TOLD = 3                    # this many refusals in a row are a notice


def _once(events):
    """Without the older ones of the same refusal in a row: a satellite reports each try."""
    last: dict[str, tuple] = {}
    for e in events:
        what = tuple(e.get(k) for k in ("result", "set", "stage", "error"))
        if e.get("result") != "refused" or last.get(e.get("sat_id")) != what:
            yield e
        last[e.get("sat_id")] = what


class SystemOtaView:
    def _state(self, sat_id: str, d: dict, numbers: list[str]) -> str:
        """The first of STATES that applies. A change that this satellite still lacks is never `current`."""
        data, proofs = self.store.data, self._proofs()
        if d["broken"]:
            return "error"
        ahead = [n for n in numbers if (not d["set"] or number_key(n) > number_key(d["set"]))
                 and self._changes_here(sat_id, n)]
        target = self._target(sat_id, d, numbers)
        newest = ahead[-1] if ahead else None
        barred = set(data["held_sets"]) | {n for n, p in proofs.items() if p.stopped}
        if d["channel"] == "stable":
            barred = self._barred(proofs)
        if d["held_sets"] or d["blocked"] or newest in barred or any(
                h["version"] and self._lacks(sat_id, n, h["version"]) for n, h in self._holds().items()) or any(
                self._lacks(sat_id, n, self._doubt(n)) for g in (data["search"] or {}).get("queue", []) for n in g):
            return "held"
        judging = self._judging()
        if newest and d["channel"] == "stable" and target != newest and not proofs[newest].failed \
                and not pr.alphas(data["devices"], self._clock()):
            return "no_alpha"
        if target or d["go_back"]:
            return "waiting"
        if newest and proofs[newest].failed and newest not in judging:
            return "held"        # its packages are suspects, or wait for the next look
        if newest or self._proving(sat_id, d, proofs):
            return "in_proof"
        return "current"

    @staticmethod
    def _reason(d: dict) -> str | None:
        """Why the satellite installs nothing now. A way back counts from the press until the satellite left the set,
        not from the last answer to it."""
        if d["go_back"] and d["set"] == d["go_back"]["set"]:
            return d["go_back"]["why"]
        return None if d["reason"] in ("owner", "fault") else d["reason"]

    def _proving(self, sat_id: str, d: dict, proofs: dict) -> str | None:
        """The newest set that this alpha proves now."""
        if d["channel"] != "alpha":
            return None
        return next((n for n in reversed(proofs) if not proofs[n].failed and not pr.proven(proofs[n])
                     and (d["set"] == n or not self._changes_here(sat_id, n))), None)

    def overall(self) -> str:
        with self.store.lock:
            numbers = self.store.numbers()
            states = {self._state(s, d, numbers) for s, d in self._seen().items()}
        return next((s for s in STATES if s in states), "current")

    def _notices(self) -> list[dict]:
        data, now = self.store.data, self._clock()
        out = []

        def add(kind, sat_id, detail, since):
            out.append({"kind": kind, "sat_id": sat_id, "detail": detail, "since": since})

        seen = self._seen()
        for sat_id, lines in data["source_errors"].items():
            for error in lines.values():
                if sat_id in seen and now - error["since"] >= SOURCE_ERROR_AFTER_S:
                    add("source_error", sat_id, error["text"], error["since"])
        if data["debian"]:
            add("new_debian", None, data["debian"]["codename"], data["debian"]["since"])
        for sat_id, d in seen.items():
            if d["waiting_since"] and now - d["waiting_since"] >= NO_SAFE_MOMENT_S:
                add("no_safe_moment", sat_id, "", d["waiting_since"])
            if d["refused"] >= REFUSED_TOLD:
                add("refused", sat_id, d["refused_why"], d["refused_at"])
            model = (d["model"], d["board"])
            if d["model"] and not d["installed_count"] and not any(
                    o["installed_count"] for s, o in data["devices"].items()
                    if s != sat_id and (o["model"], o["board"]) == model):
                add("first_of_model", sat_id, " / ".join(m for m in model if m), None)
        for name, held in sorted(self._holds().items()):
            if now - held["since"] >= HELD_S:
                add("held_14_days", None, name, held["since"])
        search = data["search"]
        if search and now - search["since"] >= SEARCH_STUCK_S:
            add("search_stuck", None, ", ".join(sorted(suspects.names(search))), search["since"])
        return out

    def view_damaged(self) -> dict:
        """The page of a part that cannot show itself (lanes.py): each satellite with an error, from its record only."""
        return {"sets": [], "history": [], "audit": {}, "notices": [], "targets": [{
            "sat_id": sat_id, "name": satellite_names.name_by_user(sat_id) or sat_id, "room": self._room(sat_id),
            "channel": d["channel"], "set": d["set"], "state": "error", "proof": None, "held": [], "can_go_back": False,
            "health": d["said"], "reason": None, "last_seen": d["last_seen"],
            "away": self._clock() - d["last_seen"] > AWAY_S, "blocked": None}
            for sat_id, d in sorted(self._seen().items())]}

    def view(self) -> dict:
        with self.store.lock:
            data, numbers, proofs = self.store.data, self.store.numbers(), self._proofs()
            paused, held, barred = self._paused(proofs), self._holds(), self._barred(proofs)
            alone = set(self._cannot_repack())          # the newest set shows them too: it was closed without them
            waiting = {n for group in (data["search"] or {}).get("queue", []) for n in group}
            # a set tells about the version that it has: under one with an older version a failure would look like its own
            tells = {n: {name for name, new in self._versions_of(n)
                         if name in held and held[name]["version"] in (new, None)}
                     | (alone if n == numbers[-1] else set()) for n in numbers[-SETS_SHOWN:]}
            targets, audit = [], {}
            for sat_id, d in sorted(self._seen().items()):
                state = self._state(sat_id, d, numbers)
                shown = self._proving(sat_id, d, proofs) if d["channel"] == "alpha" else next(
                    (n for n in reversed(numbers) if not proofs[n].failed and self._changes_here(sat_id, n)), None)
                proof = proofs.get(shown)
                running = state in ("in_proof", "no_alpha") and proof and not pr.proven(proof)
                stops = {paused[n] for n in paused if d["channel"] == "stable" and self._changes_here(sat_id, n)}
                targets.append({
                    "sat_id": sat_id, "name": satellite_names.name_by_user(sat_id) or sat_id,
                    "room": self._room(sat_id), "channel": d["channel"], "set": d["set"], "state": state,
                    "proof": {"done_s": int(proof.healthy_s),
                              "total_s": PROOF_SEVERE_S if proof.severe else PROOF_S} if running else None,
                    "held": sorted(set(d["held_sets"]) | set(held) | waiting | stops),
                    "can_go_back": self._can_go_back(d), "health": d["said"],
                    "reason": self._reason(d), "last_seen": d["last_seen"],
                    "away": self._clock() - d["last_seen"] > AWAY_S,
                    "blocked": _OUR_PATH.sub("(file)", d["blocked"]) if d["blocked"] else None})
                if d["audit"]:
                    audit[sat_id] = d["audit"]
            sets = []
            for n in reversed(numbers[-SETS_SHOWN:]):
                record, proof = self.store.record(n), proofs[n]
                state = ("failed" if proof.failed else "stopped" if n in paused else "held"
                         if n in barred and (pr.proven(proof) or n in data["held_sets"]) else "stable"
                         if pr.proven(proof)
                         else "in_proof" if proof.started_at else "waiting")
                sets.append({
                    "number": n, "closed_at": record["closed_at"], "state": state, "severe": record["severe"],
                    "changes": record["changes"], "waiting": [], "blocked": record["blocked"],
                    "stopped_by": paused.get(n), "can_promote": self._no_promote(n, proofs, paused) is None,
                    # the satellites where the test could not compare each activation word with today's
                    "not_compared": sorted({w["sat_id"] for w in record.get("scores", []) if "not_compared" in w}),
                    "held": [{"name": name, **{k: held[name][k] for k in ("version", "since", "reason")}}
                             for name in sorted(tells[n])]})
            # what failed the tests got into no set, so no set tells why it is held
            told = set().union(*tells.values())
            left = [{"name": name, **{k: held[name][k] for k in ("version", "since", "reason")}}
                    for name in sorted(set(held) - told)]
            history = [{k: e.get(k) for k in ("at", "sat_id", "set", "part", "result", "stage", "error", "trigger")}
                       for e in _once(reversed(self.store.events()))]
            return json.loads(json.dumps({"targets": targets, "sets": sets, "history": history, "audit": audit,
                                          "notices": self._notices(), "testing": self.testing, "held": left}))
