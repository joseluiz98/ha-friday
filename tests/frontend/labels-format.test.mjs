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
