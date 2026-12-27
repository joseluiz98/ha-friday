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
