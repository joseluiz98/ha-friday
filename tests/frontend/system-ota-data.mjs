// Invented answers of the server for the tests of the System OTA page, with every key of `view()`.
export const HOUR = 3600;
export const NOW = Date.UTC(2027, 0, 8, 15, 0) / 1000;

export const target = (over = {}) => ({
  sat_id: "sat-aaaaaa", name: "Mark Test 1", room: "Oficina", channel: "alpha", set: "2027.01.06", state: "current",
  proof: null, held: [], can_go_back: false, health: "ok", reason: "up_to_date", blocked: null, ...over,
});
export const second = (over = {}) => target({ sat_id: "sat-bbbbbb", name: "Mark Test 2", room: "Varanda", channel: "stable", ...over });
export const change = (name, over = {}) => ({ name, old: "1.0-1", new: "1.0-2", security: false, cves: [], ...over });
export const set = (over = {}) => ({
  number: "2027.01.06", closed_at: NOW - 50 * HOUR, state: "stable", severe: false,
  changes: [change("tzdata"), change("openssl", { old: "3.5.9", new: "3.5.10", security: true, cves: ["CVE-2027-0001"] })],
  waiting: [], blocked: [], stopped_by: null, held: [], ...over,
});
export const event = (over = {}) => ({
  at: NOW - HOUR, sat_id: "sat-aaaaaa", set: "2027.01.06", part: "packages", result: "installed", stage: "", error: "",
  trigger: "auto", ...over,
});
export const notice = (kind, over = {}) => ({ kind, sat_id: "sat-aaaaaa", detail: "", since: NOW - 90 * HOUR, ...over });
export const view = (over = {}) => ({
  targets: [target(), second()], sets: [set()], history: [event()], audit: {}, notices: [], ...over,
});

export const inProof = () => view({
  targets: [target({ state: "in_proof", proof: { done_s: 31.9 * HOUR, total_s: 48 * HOUR }, can_go_back: true }),
    second({ state: "in_proof", set: "2027.01.02", proof: { done_s: 31.9 * HOUR, total_s: 48 * HOUR } })],
  sets: [set({ state: "in_proof" }), set({ number: "2027.01.02" })],
});
export const noAlpha = () => view({
  targets: [target({ channel: "stable", state: "no_alpha", set: "2027.01.02", proof: { done_s: 0, total_s: 48 * HOUR } }),
    second({ state: "no_alpha", set: "2027.01.02", proof: { done_s: 0, total_s: 48 * HOUR } })],
  sets: [set({ state: "waiting" }), set({ number: "2027.01.02" })],
});
export const stopped = () => view({
  targets: [target(), second({ state: "held", set: "2027.01.02", held: ["2027.01.05"], can_go_back: true })],
  sets: [set({ state: "stopped", stopped_by: "2027.01.05" }),
    set({ number: "2027.01.05", state: "stopped", stopped_by: "2027.01.05" }), set({ number: "2027.01.02" })],
});
// The newest set failed on an alpha satellite that is gone: the server would accept Promote.
export const failedAlone = () => view({
  targets: [second({ state: "held", set: "2027.01.02", held: ["openssl"] })],
  sets: [set({ state: "failed", can_promote: true }), set({ number: "2027.01.02", can_promote: false })],
});
// The newest set passed its proof on one alpha satellite and failed on another one that is gone.
export const doubted = () => {
  const v = failedAlone();
  v.sets[0].state = "held";
  return v;
};

// ---- a server with more than one part (stage 2)
const PART = ["set", "state", "proof", "held", "can_go_back", "reason", "blocked"];
// A satellite whose top fields are the ones of its worst part, as lanes.py makes it.
export const withParts = (one, parts, worst = 0) => {
  const all = Object.entries(parts).map(([part, over]) => ({ ...one, reason: "up_to_date", ...over, part }));
  return { ...all[worst], part: undefined, parts: all.map((p) => ({ part: p.part, ...Object.fromEntries(PART.map((k) => [k, p[k]])) })) };
};
export const server = (over = {}) => withParts(target({ sat_id: "server", name: "server", room: null, channel: "alpha", last_seen: NOW, away: false, set: null, reason: null }),
  { server: { reason: null, ...over } });
export const proofOf = (done, total = 48) => ({ done_s: done * HOUR, total_s: total * HOUR });
// Two satellites with both parts, the server in proof, a set that failed, a test that runs, and notices.
export const house = () => view({
  targets: [
    withParts(target({ away: false, last_seen: NOW }), {
      packages: { state: "current" },
      python: { state: "in_proof", set: "2027.01.07", proof: proofOf(20), can_go_back: true },
    }, 1),
    withParts(second({ away: false, last_seen: NOW }), {
      packages: { state: "waiting", set: "2027.01.02", reason: "daily_limit", can_go_back: true },
      python: { state: "in_proof", set: null, proof: proofOf(20) },
    }),
    server({ state: "in_proof", set: "2027.01.07.1", proof: proofOf(9, 24), can_go_back: true }),
  ],
  sets: [
    set({ number: "2027.01.07.1", part: "server", state: "in_proof", can_promote: false, severe: true, closed_at: NOW - 12 * HOUR, changes: [
      change("example-base:stable-slim", { old: "", new: "1a2b3c4d5e6f", where: "image" }),
      change("libssl3t64", { old: "3.5.9", new: "3.5.10", security: true, cves: ["CVE-2027-0001"], where: "image" }),
      change("codec-lib", { old: "4.1", new: "4.2", where: "gateway" }), change("web-lib", { old: "2.0", new: "2.1", where: "agent" })],
    blocked: [{ name: "image-lib", reason: "fix 12.1 blocked by codec-lib" }] }),
    set({ number: "2027.01.07", part: "python", state: "in_proof", closed_at: NOW - 26 * HOUR, not_compared: ["sat-bbbbbb"], changes: [
      change("cert-lib", { old: "2026.10", new: "2026.12", security: true, cves: ["CVE-2027-0002", "CVE-2027-0003"] }), change("sound-lib", { old: "1.4.0", new: "1.5.0" })] }),
    set({ part: "packages" }),
    set({ number: "2027.01.05", part: "server", state: "failed", changes: [change("voice-lib", { old: "0.9", new: "1.0", where: "gateway" })],
      held: [{ name: "voice-lib", version: "1.0", since: NOW - 60 * HOUR, reason: "gateway tests: audio" }] }),
    set({ number: "2027.01.02", part: "packages" }),
  ],
  history: [
    event({ set: "2027.01.07.1", sat_id: "server", part: "server", at: NOW - 9 * HOUR }),
    event({ set: "2027.01.07.1", sat_id: "server", part: "server", result: "closed", at: NOW - 12 * HOUR }),
    event({ set: "2027.01.07", part: "python", at: NOW - 20 * HOUR }),
    event({ set: "2027.01.07", sat_id: null, part: "python", result: "closed", at: NOW - 26 * HOUR }),
    event({ at: NOW - 49 * HOUR }),
    event({ set: "2027.01.05", sat_id: "server", part: "server", result: "failed", stage: "test", error: "gateway tests: audio", at: NOW - 60 * HOUR }),
  ],
  audit: { "sat-aaaaaa": { undeclared: [], by_hand: ["htop"], missing: [] } },
  notices: [notice("held_by_fault", { sat_id: "sat-bbbbbb", detail: "2027.01.07", part: "python", since: NOW - 30 * HOUR }),
    notice("new_version", { sat_id: null, detail: "sound-player 1.0.1" })],
  behind: [{ part: "python", name: "math-lib", reason: "blocked by sound-lib" }, { part: "python", name: "old-lib", reason: "not on PyPI" }],
  testing: [{ part: "python", set: "2027.01.08", since: NOW - 3 * HOUR }],
});
