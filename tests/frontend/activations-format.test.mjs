import test from "node:test";
import assert from "node:assert/strict";
import { causeText, rowsFromHistory, fmt, activationEntities, satelliteLabel, playNote, contextName, recordingDay, contextState, tr, daysToList, localDay, CONTEXT_RETRY_MS } from "../../custom_components/friday/frontend/activations-format.js";

test("rows from history, newest first, old events keep only word/score", () => {
  const resp = { "event.friday_sat_8295e1_activation": [
    { s: "2026-11-03T12:39:20.245+00:00", a: { event_type: "conversation", word: "friday", score: 0.62 }, lu: 1 },
    { s: "2026-11-03T12:43:22.000+00:00", a: { event_type: "rejected", word: "friday", score: 0.86, cause: "no_voice",
      threshold: 0.35, voice: 0.52, voice_threshold: 0.6, recording: "sem_voz_20261103_094322.wav" }, lu: 2 } ] };
  const rows = rowsFromHistory(resp, ["event.friday_sat_8295e1_activation"]);
  assert.equal(rows[0].type, "rejected"); assert.equal(rows[0].recording, "sem_voz_20261103_094322.wav");
  assert.equal(rows[1].voice, null); assert.equal(fmt(rows[1].voice), "—");
});
test("a state restored after unavailable (entry reload, HA restart) is the same event: one row", () => {
  const ev = { s: "2026-11-22T07:18:40.906+00:00", a: { event_type: "conversation", word: "friday", score: 0.7 } };
  const resp = { "event.friday_sat_8295e1_activation": [
    { ...ev, lu: 1 }, { s: "unavailable", a: {}, lu: 2 }, { ...ev, lu: 3 }, { s: "unavailable", a: {}, lu: 4 },
    { ...ev, lu: 5 },
    { s: "2026-11-22T08:00:00.000+00:00", a: { event_type: "rejected", score: 0.4 }, lu: 6 } ],
    "event.friday_sat_173bbf_activation": [{ ...ev, lu: 7 }] };
  const rows = rowsFromHistory(resp, ["event.friday_sat_8295e1_activation", "event.friday_sat_173bbf_activation"]);
  assert.equal(rows.length, 3);  // two events of MK1, one of MK2 at the same instant is another satellite's event
  assert.equal(rows.filter((r) => r.entityId === "event.friday_sat_8295e1_activation").length, 2);
});
test("cause words", () => { assert.equal(causeText("no_voice"), "no human voice"); assert.equal(causeText(undefined), ""); });
test("skips non-timestamp states", () => {
  const rows = rowsFromHistory({ e: [{ s: "unknown", a: {}, lu: 1 }] }, ["e"]);
  assert.equal(rows.length, 0);
});

test("activationEntities finds every activation event, sorted, ignoring other events", () => {
  const states = {
    "event.friday_sat_1d2e3f_activation": {}, "event.friday_sat_0a1b2c_activation": {},
    "event.friday_sat_0a1b2c_timer": {}, "sensor.friday_sat_0a1b2c_activation": {},
  };
  assert.deepEqual(activationEntities(states), [
    "event.friday_sat_0a1b2c_activation", "event.friday_sat_1d2e3f_activation"]);
  assert.deepEqual(activationEntities(undefined), []);
});
test("satelliteLabel prefers name_by_user, then name, then the entity id", () => {
  const id = "event.friday_sat_0a1b2c_activation";
  const mk = (dev) => ({ entities: { [id]: { device_id: "d1" } }, devices: { d1: dev } });
  assert.equal(satelliteLabel(mk({ name_by_user: "Office", name: "Satellite 0a1b2c" }), id), "Office");
  assert.equal(satelliteLabel(mk({ name_by_user: null, name: "Satellite 0a1b2c" }), id), "Satellite 0a1b2c");
  assert.equal(satelliteLabel(mk({}), id), id);
  assert.equal(satelliteLabel({ entities: {}, devices: {} }, id), id);
  assert.equal(satelliteLabel({}, id), id);
});

test("playNote names what the proxy answered", () => {
  assert.equal(playNote(404), "recording not ready");
  assert.equal(playNote(403), "satellite refused");
  assert.equal(playNote(502), "satellite offline");
  assert.equal(playNote(500), "error 500");
  assert.equal(playNote(200), "");
});

test("context name and day come from the recording name", () => {
  assert.equal(contextName("sem_voz_20261121_101010.wav"), "contexto_sem_voz_20261121_101010.wav");
  assert.equal(contextName("quase_20261121_101010.wav"), null);
  assert.equal(contextName("sexta_feira_quase_20261121_101010.wav"), null);
  assert.equal(contextName("contexto_20261121_101010.wav"), null);
  assert.equal(contextName(null), null);
  assert.equal(recordingDay("sem_voz_20261121_101010.wav"), "20261121");
  assert.equal(recordingDay("weird.wav"), null);
});
test("context state: ready only when listed; unknown when the day could not be listed", () => {
  const known = { "20261121": new Set(["contexto_20261121_101010.wav"]) };
  assert.equal(contextState("20261121_101010.wav", known), "ready");
  assert.equal(contextState("sem_voz_20261121_101010.wav", known), "none");
  assert.equal(contextState("sem_voz_20261122_101010.wav", known), "unknown");
  assert.equal(contextState("quase_20261121_101010.wav", known), "none");
  assert.equal(contextState(null, known), "none");
});
test("inline strings follow the user's language", () => {
  assert.equal(tr({ language: "pt-BR" }, "activation_context"), "Contexto");
  assert.equal(tr({ locale: { language: "pt" } }, "activation_context_missing"), "sem áudio de contexto");
  assert.equal(tr({ language: "en" }, "activation_context"), "Context");
  assert.equal(tr(undefined, "activation_context_missing"), "no context recording");
});
const rowOf = (entityId, recording) => ({ entityId, recording });
test("days to list: new days, today again, past days cached, failures not retried for a minute", () => {
  const rows = [rowOf("e1", "20261121_101010.wav"), rowOf("e1", "sem_voz_20261121_111010.wav"),
    rowOf("e1", "20261122_101010.wav"), rowOf("e2", "quase_20261122_101010.wav"), rowOf("e2", null)];
  const todo = (known, failed, now = 1e6) => daysToList(rows, known, failed, now, "20261122");
  assert.deepEqual(todo({}, {}), [["e1", "20261121"], ["e1", "20261122"]]);
  const known = { e1: { "20261121": new Set(), "20261122": new Set() } };
  assert.deepEqual(todo(known, {}), [["e1", "20261122"]]);  // the past day is cached, today is listed again
  assert.deepEqual(todo(known, { "e1|20261122": 1e6 - 1 }), []);
  assert.deepEqual(todo(known, { "e1|20261122": 1e6 - CONTEXT_RETRY_MS }), [["e1", "20261122"]]);
  assert.equal(localDay(new Date(2026, 10, 2)), "20261102");
});

test("context state: a young row whose context is not listed yet is pending", () => {
  const known = { "20261121": new Set() };
  const rec = "sem_voz_20261121_101010.wav";
  assert.equal(contextState(rec, known, 1000, 1000 + 30e3), "pending");
  assert.equal(contextState(rec, known, 1000, 1000 + 61e3), "none");
  assert.equal(contextState(rec, { "20261121": new Set(["contexto_" + rec]) }, 1000, 1000 + 1e3), "ready");
  assert.equal(contextState(rec, {}, 1000, 1000 + 1e3), "unknown");
});
test("pending strings in both languages", () => {
  assert.equal(tr({ language: "en" }, "activation_context_pending"), "context not ready yet");
  assert.equal(tr({ language: "pt-BR" }, "activation_context_pending"), "contexto ainda não está pronto");
});

test("context rules are the same for every word", () => {
  for (const w of ["", "sexta_feira_", "qualquer_"]) {
    const act = `${w}20261121_101010.wav`;
    assert.equal(contextName(act), `contexto_${act}`);
    assert.equal(contextState(act, { "20261121": new Set([`contexto_${act}`]) }, 0, 1e9), "ready");
    assert.equal(contextState(act, { "20261121": new Set() }, 0, 1e9), "none");
    assert.equal(contextState(act, { "20261121": new Set() }, 1000, 1000 + 5e3), "pending");
    assert.equal(contextName(`${w}quase_20261121_101010.wav`), null);
    const sh = `sombra_${w}20261121_101010.wav`;
    assert.equal(contextName(sh), `contexto_${sh}`);
  }
});
