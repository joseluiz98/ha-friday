import test from "node:test";
import assert from "node:assert/strict";

// Minimal DOM: just enough for the card to render its HTML into a fake shadow root.
globalThis.HTMLElement = class { attachShadow() { this.shadowRoot = { innerHTML: "", querySelectorAll: () => [] }; return this.shadowRoot; } };
let Card;
globalThis.customElements = { define: (_n, c) => { Card = c; } };
globalThis.window = globalThis;
await import("../../custom_components/friday/frontend/friday-activations-card.js");

const ENT = "event.friday_sat_a_activation";
const now = Date.now();
const iso = (ms) => new Date(ms).toISOString();
const stamp = (ms) => {
  const d = new Date(ms), p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
};
function make({ language = "en", browse, history, recent = true } = {}) {
  const calls = [];
  const rec = `sem_voz_${stamp(now - 5e3)}.wav`;
  const hass = {
    language, states: { [ENT]: { last_changed: "x" } }, entities: { [ENT]: { device_id: "dev1" } },
    devices: { dev1: { name: "MK1" } },
    callWS: async (msg) => {
      calls.push(msg);
      if (msg.type === "media_source/browse_media") return browse(msg);
      return history ?? { [ENT]: [{ s: iso(now - 5e3), a: { event_type: "rejected", word: "friday", recording: rec }, lu: 1 }] };
    },
  };
  const card = new Card();
  card.setConfig({});
  card.hass = hass;
  return { card, calls, rec, html: () => card.shadowRoot.innerHTML };
}
const settle = () => new Promise((r) => setTimeout(r, 20));
const listing = (names) => ({ children: names.map((n) => ({ media_content_id: `media-source://friday/dev1/20261122/${n}` })) });

test("row with a listed context file shows Play and a Context button (localized)", async () => {
  const a = make({ browse: (m) => listing([`contexto_sem_voz_${stamp(now - 5e3)}.wav`]) });
  await settle();
  assert.match(a.html(), /class="play"/);
  assert.match(a.html(), /class="ctx"[^>]*>Context</);
  assert.match(a.html(), /MK1/);  // the satellite chip/label still renders (own `label` helper)
  const b = make({ language: "pt-BR", browse: () => listing([`contexto_sem_voz_${stamp(now - 5e3)}.wav`]) });
  await settle();
  assert.match(b.html(), /class="ctx"[^>]*>Contexto</);
});

test("listed day without the context file: Play only", async () => {
  const a = make({ browse: () => listing([]) });
  await settle();
  assert.match(a.html(), /class="play"/);
  assert.doesNotMatch(a.html(), /class="ctx"/);
});

test("today is listed again on the next load, a failed listing is not retried at once", async () => {
  let fail = false, n = 0;
  const a = make({ browse: () => { n++; if (fail) throw new Error("offline"); return listing([]); } });
  await settle();
  assert.equal(n, 1);
  fail = true;
  await a.card._load(); await settle();
  assert.equal(n, 2);  // today's listing is refreshed
  await a.card._load(); await a.card._load(); await settle();
  assert.equal(n, 2);  // failed at the last load: negative-cached for a minute
  assert.doesNotMatch(a.html(), /class="ctx"/);  // the earlier successful listing is kept
});

test("a satellite's days are listed in parallel", async () => {
  const day = (ms) => `sem_voz_${stamp(ms)}.wav`;
  const history = { [ENT]: [
    { s: iso(now - 5e3), a: { event_type: "rejected", recording: day(now - 5e3) }, lu: 1 },
    { s: iso(now - 30 * 3600e3), a: { event_type: "rejected", recording: day(now - 30 * 3600e3) }, lu: 2 }] };
  let inFlight = 0, peak = 0;
  const a = make({ history, browse: async () => { inFlight++; peak = Math.max(peak, inFlight); await settle(); inFlight--; return listing([]); } });
  await settle(); await settle();
  assert.equal(peak, 2);
});

test("day that cannot be listed (satellite offline): Context stays enabled", async () => {
  const a = make({ browse: () => { throw new Error("offline"); } });
  await settle();
  assert.match(a.html(), /class="ctx"[^>]*>Context</);
});

test("newest row: Context shows as pending, a click says so, and today is re-listed ~5 s later", async () => {
  let files = [];
  const a = make({ browse: () => listing(files) });
  a.card._recheckMs = 30;
  await settle();
  assert.match(a.html(), /class="ctx pending"[^>]*>Context</);
  assert.doesNotMatch(a.html(), /no context recording/);
  files = [`contexto_${a.rec}`];  // the satellite finished writing it
  await new Promise((r) => setTimeout(r, 120));
  assert.match(a.html(), /class="ctx"[^>]*>Context</);
  assert.doesNotMatch(a.html(), /class="ctx pending"/);
});

test("clicking a pending Context before the file exists shows the pending note", async () => {
  const a = make({ browse: () => listing([]) });
  a.card._recheckMs = 1e9;
  await settle();
  const fetched = [];
  globalThis.fetch = async (u) => { fetched.push(u); return { ok: false, status: 404 }; };
  a.card._hass.callWS = async (m) => (m.type === "auth/sign_path" ? { path: "/signed" } : { children: [] });
  await a.card._play({ currentTarget: { dataset: { key: `${ENT}|${a.card._rows[0].when.getTime()}`, entity: ENT, rec: `contexto_${a.rec}`, pending: "1" } } });
  assert.match(a.html(), /context not ready yet/);
  assert.doesNotMatch(a.html(), /no context recording/);
});

test("at most 2 day listings at once per satellite", async () => {
  const day = (i) => now - i * 24 * 3600e3;
  const history = { [ENT]: [0, 1, 2, 3, 4].map((i) => ({ s: iso(day(i)), a: { event_type: "rejected",
    recording: `sem_voz_${stamp(day(i))}.wav` }, lu: i + 1 })) };
  let inFlight = 0, peak = 0, total = 0;
  make({ history, browse: async () => { total++; inFlight++; peak = Math.max(peak, inFlight); await settle(); inFlight--; return listing([]); } });
  await settle(); await settle(); await settle(); await settle();
  assert.equal(total, 5);
  assert.equal(peak, 2);
});

test("Context button behaves the same for the principal word and an extra word", async () => {
  for (const [word, prefix] of [["friday", ""], ["sexta_feira", "sexta_feira_"]]) {
    const rec = `${prefix}${stamp(now - 5e3)}.wav`;
    const history = { [ENT]: [{ s: iso(now - 5e3), a: { event_type: "conversation", word, recording: rec }, lu: 1 }] };
    const a = make({ history, browse: () => listing([`contexto_${rec}`]) });
    await settle();
    assert.match(a.html(), /class="play"/, word);
    assert.match(a.html(), /class="ctx"[^>]*>Context</, word);
    const b = make({ history, browse: () => listing([]) });
    b.card._recheckMs = 1e9;
    await settle();
    assert.match(b.html(), /class="ctx pending"/, word);
  }
});
