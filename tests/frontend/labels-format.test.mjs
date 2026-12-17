import test from "node:test";
import assert from "node:assert/strict";
import {
  KINDS, QUESTIONS, kindLabel, clipSubtitle, answersComplete, labelMessage, nextUnlabelled, base64ToBytes, errorText,
} from "../../custom_components/friday/frontend/labels-format.js";

const FULL = { who: "owner", for_her: "yes", wake_said: "unknown", whole: "whole" };

test("every question offers Não sei", () => {
  for (const q of QUESTIONS) assert.ok(q.options.some(([v, t]) => v === "unknown" && t === "Não sei"), q.key);
  assert.deepEqual(QUESTIONS.map((q) => q.key), ["who", "for_her", "wake_said", "whole"]);
});

test("the kinds match the server's", () => {
  assert.deepEqual(KINDS.map(([k]) => k), ["", "activation", "near_miss", "barred", "gate", "session"]);
  assert.equal(kindLabel("near_miss"), "Quase ativações");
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
  assert.equal(clipSubtitle({ kind: "gate", sat: null, seconds: 2.5 }), "Áudio do portão de voz · 2,5 s");
  assert.deepEqual([...base64ToBytes("UklGRg==")], [82, 73, 70, 70]);
});

test("errors are in Portuguese", () => {
  assert.match(errorText({ code: "not_connected" }), /não está conectado/);
  assert.match(errorText({ code: "weird" }), /Não foi possível/);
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
  assert.equal(b.summaryText, "1 de 3 trechos rotulados.");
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
