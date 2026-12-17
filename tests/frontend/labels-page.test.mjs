// Smoke test of the page's rendering and flow with a stand-in for the DOM (no browser here): what each view prints, which
// buttons exist for which clip, what is sent to the server. What it cannot show: how it looks and sounds.
import test from "node:test";
import assert from "node:assert/strict";

let Page;
globalThis.HTMLElement = class {
  attachShadow() {
    this.shadowRoot = { innerHTML: "", getElementById: () => null, querySelectorAll: () => [], querySelector: () => null };
    return this.shadowRoot;
  }
  dispatchEvent() {}
};
globalThis.customElements = { define: (_name, cls) => { Page = cls; } };
globalThis.window = { innerWidth: 390 };
globalThis.URL.createObjectURL = () => "blob:test";
globalThis.URL.revokeObjectURL = () => {};
await import("../../custom_components/friday/frontend/friday-labels.js");

const ID = (c) => c.repeat(24);
const CLIPS = [
  { id: ID("a"), kind: "activation", sat: "sat-aaaaaa", at: "2026-12-01T10:15:00-03:00", seconds: 3.5, labelled: false, has_context: true },
  { id: ID("b"), kind: "gate", sat: null, at: "2026-12-01T10:16:00-03:00", seconds: 1, labelled: true, has_context: false },
];
const ANSWERS = [["who", "tv"], ["for_her", "no"], ["wake_said", "no"], ["whole", "whole"]];

function page() {
  const sent = [];
  const hass = {
    dockedSidebar: "docked",
    callWS: async (m) => {
      sent.push(m);
      if (m.type === "friday/labels/list") return m.sample ? CLIPS : CLIPS;
      if (m.type === "friday/labels/label") return { ok: true };
      return { content_type: "audio/wav", wav_base64: "UklGRg==" };
    },
  };
  const el = new Page();
  el.clientWidth = 390;
  el.narrow = true;
  el.hass = hass;
  return { el, sent, html: () => el.shadowRoot.innerHTML };
}

test("a phone gets one column with the menu button and the list first", async () => {
  const { html } = page();
  await new Promise((r) => setTimeout(r, 10));
  assert.match(html(), /class="compact"/);
  assert.match(html(), /id="menu"/);
  assert.match(html(), /Rótulos de voz/);
  assert.match(html(), /class="row"/);
  assert.doesNotMatch(html(), /id="save"/);              // the clip card only after a clip is picked
});

test("a clip with a context offers the two extra listens; a gate clip does not; no path is shown", async () => {
  const { el, html } = page();
  await el._select(CLIPS[0]);
  assert.match(html(), /‹ Lista/);
  assert.match(html(), /Ouvir mais \(15 s\)/);
  assert.match(html(), /Contexto/);
  assert.match(html(), /id="save" disabled/);            // nothing answered yet
  assert.doesNotMatch(html(), /\.wav\b|\/srv|incoming|sat-aaaaaa/);
  await el._select(CLIPS[1]);
  assert.doesNotMatch(html(), /Ouvir mais/);
});

test("a round saves only on the click and ends with the summary", async () => {
  const { el, sent, html } = page();
  await el._startBatch();
  assert.match(html(), /Salvar e próxima/);
  assert.match(html(), /data-s="current"/);
  assert.match(html(), /1\/2/);
  for (let i = 0; i < 2; i += 1) {
    ANSWERS.forEach(([k, v]) => el._batch.answer(k, v));
    assert.equal(sent.filter((m) => m.type === "friday/labels/label").length, i);   // answering sends nothing
    await el._batchSave();
  }
  assert.match(html(), /2 de 2/);
  assert.match(html(), /Mais 10/);
  assert.match(html(), /Voltar/);
  assert.deepEqual(sent.filter((m) => m.type === "friday/labels/label").map((m) => m.clip), [ID("a"), ID("b")]);
  const asked = sent.find((m) => m.sample);
  assert.equal(asked.sample, 10);
});
