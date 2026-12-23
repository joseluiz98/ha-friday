// Smoke test of the page's rendering and flow with a stand-in for the DOM (no browser here): what each view prints, which
// buttons exist for which clip, what is sent to the server. What it cannot show: how it looks and sounds.
import test from "node:test";
import assert from "node:assert/strict";

let Page;
const SCROLLS = [];
globalThis.HTMLElement = class {
  attachShadow() {
    // the clip card stand-in only records how the page asked to scroll to it
    const card = { scrollIntoView: (opts) => SCROLLS.push(opts) };
    this.shadowRoot = {
      innerHTML: "", getElementById: () => null, querySelectorAll: () => [],
      querySelector: (sel) => (sel === ".card" ? card : null),
    };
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

function page({ failLabel = false, language = "pt-BR" } = {}) {
  const sent = [];
  const hass = {
    dockedSidebar: "docked",
    language,
    callWS: async (m) => {
      sent.push(m);
      if (m.type === "friday/labels/list") return m.sample ? CLIPS : CLIPS;
      if (m.type === "friday/labels/label") {
        if (failLabel) throw new Error("boom");
        return { ok: true };
      }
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

test("the page speaks the language of the person who looks at it", async () => {
  const { html } = page({ language: "en" });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(html(), /Voice clip labels/);
  assert.doesNotMatch(html(), /Rótulos|Salvar|Não sei|Trecho|Escute/);
  const other = page({ language: "de" });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(other.html(), /Voice clip labels/);
});

test("a language change on an open page draws it again and keeps the clip", async () => {
  const { el, html } = page();
  await el._select(CLIPS[0]);
  assert.match(html(), /Salvar/);
  el.hass = { ...el.hass, language: "en" };
  assert.equal(el._selected.id, ID("a"));
  assert.match(html(), /Save/);
  assert.doesNotMatch(html(), /Salvar/);
  assert.match(html(), /Listen longer \(15 s\)/);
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

test("after a saved clip the page scrolls to the top of the next one; a failed save does not scroll", async () => {
  const { el } = page();
  await el._select(CLIPS[0]);
  SCROLLS.length = 0;
  ANSWERS.forEach(([k, v]) => el._answers[k] = v);
  await el._save();
  assert.deepEqual(SCROLLS[0], { block: "start", behavior: "smooth" });
  const bad = page({ failLabel: true });
  await bad.el._select(CLIPS[0]);
  SCROLLS.length = 0;
  ANSWERS.forEach(([k, v]) => bad.el._answers[k] = v);
  await bad.el._save();
  assert.equal(SCROLLS.length, 0);
  assert.match(bad.el._errorText(), /./);
});

test("in a round the page scrolls after a save and after Pular, not after a failed save", async () => {
  const { el } = page();
  await el._startBatch();
  SCROLLS.length = 0;
  await el._batchSkip();
  assert.equal(SCROLLS.length, 1);
  ANSWERS.forEach(([k, v]) => el._batch.answer(k, v));
  await el._batchSave();
  assert.equal(SCROLLS.length, 2);
  const bad = page({ failLabel: true });
  await bad.el._startBatch();
  SCROLLS.length = 0;
  ANSWERS.forEach(([k, v]) => bad.el._batch.answer(k, v));
  await bad.el._batchSave();
  assert.equal(SCROLLS.length, 0);
});

test("a round in English draws its buttons and its summary in English, with no key and no Portuguese", async () => {
  const { el, html } = page({ language: "en" });
  const body = () => html().split("</style>")[1];   // the markup, not the stylesheet
  await el._startBatch();
  assert.match(html(), /Save and next/);
  assert.match(html(), /Skip/);
  assert.match(html(), /Clip 1\/2/);
  const notPt = /Rótulos|Salvar|Não sei|Trecho|Escute|Pular|Voltar|Mais 10|trechos|pulad|Sim\b|Não\b/;
  assert.doesNotMatch(body(), notPt);
  assert.doesNotMatch(body(), /\b(save_next|done_of|done_labelled|progress_aria|kind\.|chip\.|q\.|err\.)/);
  ANSWERS.forEach(([k, v]) => el._batch.answer(k, v));
  await el._batchSave();
  ANSWERS.forEach(([k, v]) => el._batch.answer(k, v));
  await el._batchSave();
  assert.match(html(), /2 of 2/);
  assert.match(html(), /clips labelled/);
  assert.match(html(), /10 more/);
  assert.match(html(), /Back/);
  assert.doesNotMatch(html(), notPt);
  assert.doesNotMatch(body(), />(done_of|done_labelled|more|back)</);
});

test("a save error keeps its code and shows in the new language after a language change", async () => {
  const bad = page({ failLabel: true, language: "pt-BR" });
  await bad.el._select(CLIPS[0]);
  ANSWERS.forEach(([k, v]) => bad.el._answers[k] = v);
  await bad.el._save();
  assert.match(bad.html(), /Não foi possível falar com o servidor/);
  bad.el.hass = { ...bad.el.hass, language: "en" };
  assert.match(bad.html(), /Could not talk to the server/);
  assert.doesNotMatch(bad.html(), /Não foi possível/);
});
