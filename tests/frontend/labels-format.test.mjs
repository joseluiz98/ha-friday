import test from "node:test";
import assert from "node:assert/strict";
import {
  KINDS, QUESTIONS, TEXTS, kindLabel, clipSubtitle, clipTitle, answersComplete, labelMessage, nextUnlabelled, base64ToBytes, errorText, scrollToClip,
} from "../../custom_components/friday/frontend/labels-format.js";
import { translator } from "../../custom_components/friday/frontend/i18n.js";

const FULL = { who: "owner", for_her: "yes", wake_said: "unknown", whole: "whole" };
const PT = translator(TEXTS, "pt-BR");
const EN = translator(TEXTS, "en");

test("both languages of the label page have the same keys, none empty", () => {
  assert.deepEqual(Object.keys(TEXTS["pt-BR"]).sort(), Object.keys(TEXTS.en).sort());
  for (const l of ["en", "pt-BR"]) for (const v of Object.values(TEXTS[l])) assert.ok(v.trim());
});

test("every question offers Não sei (not sure) in both languages", () => {
  for (const q of QUESTIONS) {
    const unknown = q.options.find(([v]) => v === "unknown");
    assert.ok(unknown, q.key);
    assert.equal(PT(unknown[1]), "Não sei");
    assert.equal(EN(unknown[1]), "Not sure");
  }
  assert.deepEqual(QUESTIONS.map((q) => q.key), ["who", "for_her", "wake_said", "whole"]);
});

test("the kinds match the server's", () => {
  assert.deepEqual(KINDS.map(([k]) => k), ["", "activation", "near_miss", "barred", "gate", "session"]);
  assert.equal(kindLabel("near_miss", PT), "Quase ativações");
  assert.equal(kindLabel("near_miss", EN), "Near misses");
});

test("save needs the four answers; Não sei counts", () => {
  assert.equal(answersComplete({ ...FULL, whole: undefined }), false);
  assert.equal(answersComplete({ ...FULL, who: "mother" }), false);
  assert.equal(answersComplete(FULL), true);
  assert.equal(labelMessage("a".repeat(24), { who: "owner" }), null);
  assert.deepEqual(labelMessage("a".repeat(24), { ...FULL, extra: 1 }),
    { type: "friday/labels/label", clip: "a".repeat(24), ...FULL });
});

test("next open clip comes after the current one, then wraps", () => {
  const clips = [{ id: "1", labelled: true }, { id: "2", labelled: false }, { id: "3", labelled: true }, { id: "4", labelled: false }];
  assert.equal(nextUnlabelled(clips, "2").id, "4");
  assert.equal(nextUnlabelled(clips, "4").id, "2");
  assert.equal(nextUnlabelled([{ id: "1", labelled: false }], "1"), null);
});

test("subtitle and bytes", () => {
  assert.equal(clipSubtitle({ kind: "gate", sat: null, seconds: 2.5 }, PT, "pt-BR"), "Áudio do portão de voz · 2,5 s");
  assert.equal(clipSubtitle({ kind: "gate", sat: null, seconds: 2.5 }, EN, "en"), "Voice gate audio · 2.5 s");
  assert.deepEqual([...base64ToBytes("UklGRg==")], [82, 73, 70, 70]);
});

test("errors are in the language of the page", () => {
  assert.match(errorText({ code: "not_connected" }, PT), /não está conectado/);
  assert.match(errorText({ code: "weird" }, PT), /Não foi possível/);
  assert.match(errorText({ code: "not_connected" }, EN), /not connected/);
  assert.match(errorText({ code: "weird" }, EN), /Could not talk/);
});

import { ListenBatch, BATCH_SIZE } from "../../custom_components/friday/frontend/labels-format.js";

const mk = (n) => Array.from({ length: n }, (_, i) => ({ id: String(i + 1), kind: "activation", labelled: false }));

test("a batch is ten clips and shows its progress", () => {
  assert.equal(BATCH_SIZE, 10);
  const b = new ListenBatch(mk(10));
  assert.equal(b.current.id, "1");
  assert.equal(b.progressText, "1/10");
  assert.equal(b.done, false);
});

test("save needs all four answers and nothing is saved before the click", () => {
  const b = new ListenBatch(mk(3));
  assert.equal(b.canSave, false);
  b.answer("who", "owner"); b.answer("for_her", "yes"); b.answer("wake_said", "unknown");
  assert.equal(b.canSave, false);
  assert.equal(b.saveMessage(), null);
  b.answer("whole", "whole");
  assert.equal(b.canSave, true);
  assert.deepEqual(b.saveMessage(), { type: "friday/labels/label", clip: "1", who: "owner", for_her: "yes", wake_said: "unknown", whole: "whole" });
  assert.equal(b.saved, 0);                       // still nothing counted until the server accepted it
});

test("saved moves on with clean answers; skip moves on and saves nothing", () => {
  const b = new ListenBatch(mk(3));
  for (const [k, v] of [["who", "tv"], ["for_her", "no"], ["wake_said", "no"], ["whole", "whole"]]) b.answer(k, v);
  b.markSaved();
  assert.equal(b.saved, 1); assert.equal(b.current.id, "2"); assert.equal(b.progressText, "2/3");
  assert.equal(b.canSave, false);                 // the answers of the first clip do not carry over
  b.skip();
  assert.equal(b.saved, 1); assert.equal(b.skipped, 1); assert.equal(b.current.id, "3");
  b.skip();
  assert.equal(b.done, true); assert.equal(b.current, null);
});

test("a short or empty batch", () => {
  assert.equal(new ListenBatch(mk(4)).progressText, "1/4");
  const none = new ListenBatch([]);
  assert.equal(none.empty, true); assert.equal(none.done, true);
});

test("the next batch asks for ten new clips", () => {
  assert.deepEqual(ListenBatch.request("barred"), { type: "friday/labels/list", sample: 10, kind: "barred" });
  assert.deepEqual(ListenBatch.request(""), { type: "friday/labels/list", sample: 10 });
});

import {
  isCompact, paneFor, showMenuButton, listenSources, sourceMessage, peaks, formatClock, KIND_CHIPS, COMPACT_MAX_WIDTH,
} from "../../custom_components/friday/frontend/labels-format.js";

test("progress ticks follow what happened to each clip", () => {
  const b = new ListenBatch(mk(4));
  assert.deepEqual(b.ticks, ["current", "todo", "todo", "todo"]);
  b.skip();
  for (const [k, v] of [["who", "tv"], ["for_her", "no"], ["wake_said", "no"], ["whole", "whole"]]) b.answer(k, v);
  b.markSaved();
  assert.deepEqual(b.ticks, ["skipped", "saved", "current", "todo"]);
  b.skip(); b.skip();
  assert.deepEqual(b.ticks, ["skipped", "saved", "skipped", "skipped"]);
});

test("one column on a phone, two on a desktop", () => {
  assert.equal(isCompact(390, false), true);
  assert.equal(isCompact(COMPACT_MAX_WIDTH, false), true);
  assert.equal(isCompact(COMPACT_MAX_WIDTH + 1, false), false);
  assert.equal(isCompact(1400, true), true);       // HA says narrow
  assert.equal(isCompact(0, false), false);        // not measured yet: wide
  assert.equal(paneFor(false, false), "both");
  assert.equal(paneFor(false, true), "both");
  assert.equal(paneFor(true, false), "list");
  assert.equal(paneFor(true, true), "detail");
  assert.equal(showMenuButton(true, "docked"), true);
  assert.equal(showMenuButton(false, "always_hidden"), true);
  assert.equal(showMenuButton(false, "docked"), false);
});

test("context buttons only for a clip that has a context", () => {
  assert.deepEqual(listenSources({ has_context: false }, PT).map((x) => x.key), ["clip"]);
  assert.deepEqual(listenSources({}, PT).map((x) => x.key), ["clip"]);
  const all = listenSources({ has_context: true }, PT);
  assert.deepEqual(all.map((x) => x.label), ["Trecho", "Ouvir mais (15 s)", "Contexto"]);
  assert.deepEqual(listenSources({ has_context: true }, EN).map((x) => x.label), ["Clip", "Listen longer (15 s)", "Context"]);
  assert.deepEqual(sourceMessage("a".repeat(24), "tail"), { type: "friday/labels/context", clip: "a".repeat(24), seconds: 15 });
  assert.deepEqual(sourceMessage("a".repeat(24), "full"), { type: "friday/labels/context", clip: "a".repeat(24) });
  assert.deepEqual(sourceMessage("a".repeat(24), "clip"), { type: "friday/labels/audio", clip: "a".repeat(24) });
  assert.ok(KIND_CHIPS.near_miss && KIND_CHIPS[""]);
});

test("waveform peaks are scaled, floored and sized", () => {
  const samples = new Float32Array(1000);
  samples[10] = 0.5; samples[510] = -0.25;
  const p = peaks(samples, 10, 0.1);
  assert.equal(p.length, 10);
  assert.equal(p[0], 1);                 // the loudest slice is 1
  assert.equal(p[5], 0.5);               // half as loud
  assert.equal(p[9], 0.1);               // silence keeps the floor
  assert.deepEqual(peaks(new Float32Array(0), 4, 0.1), [0.1, 0.1, 0.1, 0.1]);
  assert.deepEqual(peaks(new Float32Array(50), 4, 0.1), [0.1, 0.1, 0.1, 0.1]);
});

test("clock", () => {
  assert.equal(formatClock(3.9), "0:03");
  assert.equal(formatClock(75), "1:15");
  assert.equal(formatClock(NaN), "0:00");
});

test("scrollToClip asks the card to scroll to its start, instantly with reduced motion", () => {
  const calls = [];
  const root = { querySelector: (sel) => (sel === ".card" ? { scrollIntoView: (o) => calls.push(o) } : null) };
  assert.equal(scrollToClip(root, { matchMedia: () => ({ matches: false }) }), true);
  assert.equal(scrollToClip(root, { matchMedia: () => ({ matches: true }) }), true);
  assert.equal(scrollToClip(root, undefined), true);
  assert.deepEqual(calls, [
    { block: "start", behavior: "smooth" }, { block: "start", behavior: "auto" }, { block: "start", behavior: "smooth" },
  ]);
  assert.equal(scrollToClip({ querySelector: () => null }, {}), false);
});

test("the date of a clip uses the region of the person, and midnight is 00", () => {
  const seen = [];
  const real = Date.prototype.toLocaleString;
  Date.prototype.toLocaleString = function (language, options) { seen.push([language, options.hourCycle]); return "x"; };
  try {
    for (const l of ["en-GB", "pt-BR", undefined]) clipTitle({ at: "2026-12-01T00:05:09-03:00" }, l);
  } finally { Date.prototype.toLocaleString = real; }
  assert.deepEqual(seen, [["en-GB", "h23"], ["pt-BR", "h23"], ["en", "h23"]]);
});
