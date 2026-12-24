import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  TEXTS, actionMessage, actionsOfSet, askText, blockedText, dateText, errorText, eventText, faultText, healthText, noticeText,
  placeOf, proofCells, proofText, reasonText, resultText, setStateText, splitChanges, stateOf, stateText, stoppedBy, verdict,
} from "../../custom_components/friday/frontend/system-ota-format.js";
import { translator } from "../../custom_components/friday/frontend/i18n.js";
import { HOUR, change, event, inProof, noAlpha, notice, second, set, stopped, target, view } from "./system-ota-data.mjs";

const PT = translator(TEXTS, "pt-BR");
const EN = translator(TEXTS, "en");
const BOTH = [["pt-BR", PT], ["en", EN]];
const SERVER = new URL("../../agents/server/friday_server_agent/system_ota/", import.meta.url);
const source = ["view", "orchestrator", "rules", "look"].map((n) => readFileSync(new URL(`${n}.py`, SERVER), "utf8")).join("\n");
const keys = (pattern) => [...new Set([...source.matchAll(pattern)].map((m) => m[1]))];

// A text for a person: not empty, no key, no hole that was not filled.
function readable(text, key, vars = "") {
  assert.ok(text && text.trim().length > 3, `${key}: ${text}`);
  assert.doesNotMatch(text, /\{\w+\}|undefined|null|\w+_\w+/, `${key}: ${text}${vars}`);
}

test("both languages have the same keys, none empty, with the same holes", () => {
  assert.deepEqual(Object.keys(TEXTS["pt-BR"]).sort(), Object.keys(TEXTS.en).sort());
  for (const [key, text] of Object.entries(TEXTS.en)) {
    const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    assert.ok(text.trim() && TEXTS["pt-BR"][key].trim(), key);
    assert.deepEqual([...new Set(holes(TEXTS["pt-BR"][key]))], [...new Set(holes(text))], key);
  }
});

test("test_no_raw_key_reaches_the_page: what the server code can say has its own text", () => {
  const states = keys(/^STATES = \(([^)]*)\)/gm)[0].match(/\w+/g);
  const setStates = ["failed", "stopped", "held", "stable", "in_proof", "waiting"];
  const reasons = [...keys(/_nothing\(d, "(\w+)"/g), "plan_failed", "reminder", "owner", "fault"];
  const results = [...keys(/result="(\w+)"/g), "installed", "went_back", "failed", "refused", "promote", "stop", "resume", "go_back"];
  const notices = keys(/add\("(\w+)"/g);
  const refusals = keys(/"ok": False, "error": "(\w+)"/g);
  assert.ok(states.length === 6 && reasons.length > 12 && notices.length >= 7 && results.length > 10 && refusals.length >= 3);
  for (const [, t] of BOTH) {
    for (const s of states) { readable(stateText(s, t), s); assert.notEqual(stateText(s, t), t("state.other")); }
    for (const s of setStates) { readable(setStateText(set({ state: s }), t), s); assert.notEqual(setStateText(set({ state: s }), t), t("set.other")); }
    for (const r of reasons) { readable(reasonText(r, t), r); assert.notEqual(reasonText(r, t), t("reason.other"), r); }
    for (const r of results) {
      const e = event({ result: r });
      readable(eventText(e, view(), t), r);
      assert.notEqual(eventText(e, view(), t), eventText(event({ result: "zzz" }), view(), t), r);
    }
    for (const kind of notices) {
      const n = noticeText(notice(kind, { detail: "trixie" }), view(), t);
      readable(n.text, kind);
      assert.notEqual(n.text, t("notice.other"), kind);
    }
    for (const e of [...refusals, "failed", "stopped"]) { readable(resultText({ ok: false, error: e }, {}, t), e); assert.notEqual(resultText({ ok: false, error: e }, {}, t), t("refusal.other"), e); }
  }
});

test("a key of a newer server shows a plain general text", () => {
  for (const [, t] of BOTH) {
    for (const odd of ["brand_new_key", "constructor", "toString", null, undefined, 7]) {
      readable(stateText(odd, t), "state");
      readable(setStateText(set({ state: odd }), t), "set");
      readable(reasonText(odd, t), "reason");
      readable(healthText(odd, t), "health");
      readable(eventText(event({ result: odd, trigger: odd }), view(), t), "event");
      readable(noticeText(notice(odd), view(), t).text, "notice");
      readable(resultText({ ok: false, error: odd }, {}, t), "refusal");
      readable(errorText({ code: odd }, t), "error");
      readable(verdict(view({ targets: [target({ state: odd })] }), t).title, "verdict");
    }
  }
});

test("proof text and one cell for each hour", () => {
  assert.equal(proofText({ done_s: 31.9 * HOUR, total_s: 48 * HOUR }, PT), "31 de 48 h");
  assert.equal(proofText({ done_s: 31.9 * HOUR, total_s: 48 * HOUR }, EN), "31 of 48 h");
  const cells = proofCells({ done_s: 31.9 * HOUR, total_s: 48 * HOUR });
  assert.equal(cells.length, 48);
  assert.equal(cells.filter(Boolean).length, 31);
  assert.equal(proofCells({ done_s: 99 * HOUR, total_s: 24 * HOUR }).filter(Boolean).length, 24);
  assert.equal(proofText({ done_s: 99 * HOUR, total_s: 24 * HOUR }, EN), "24 of 24 h");
  assert.ok(proofCells({ done_s: 0, total_s: 1e12 }).length <= 72);
});

test("the verdict says if all is current and if something waits for the person", () => {
  const of = (v) => verdict(v, PT);
  assert.deepEqual([of(view()).title, of(view()).waits], ["Tudo em dia", false]);
  assert.match(of(view()).body, /Nada espera por você/);
  assert.equal(of(inProof()).waits, false);
  assert.equal(of(inProof()).tone, "proof");
  const none = of(noAlpha());
  assert.equal(none.waits, true);
  assert.match(none.body, /alpha/);
  assert.deepEqual(none.action, { action: "promote", set: "2027.01.06" });
  const stop = of(stopped());
  assert.equal(stop.title, "A promoção está parada");
  assert.match(stop.body, /2027\.01\.05/);
  assert.deepEqual(stop.action, { action: "resume", set: "2027.01.05" });
  const broken = of(view({ targets: [target({ state: "error" }), second({ state: "no_alpha" })] }));
  assert.deepEqual([broken.tone, broken.waits], ["error", true]);
  assert.match(broken.body, /Oficina/);
  assert.match(broken.body, /tomada/);
  assert.equal(of(view({ targets: [target({ state: "waiting", reason: "auto_off" })] })).waits, true);
  assert.equal(of(view({ targets: [target({ state: "waiting", reason: null })] })).waits, false);
  assert.equal(of(view({ targets: [target({ state: "held", held: ["openssl"] })] })).waits, false);
});

test("a notice that needs the person is told at the top too", () => {
  const v = verdict(view({ notices: [notice("search_stuck"), notice("no_safe_moment")] }), PT);
  assert.equal(v.waits, true);
  assert.doesNotMatch(v.body, /Nada espera/);
  assert.equal(verdict(view({ notices: [notice("new_debian"), notice("first_of_model")] }), PT).waits, false);
});

test("a house without satellites is not told that all is current", () => {
  assert.notEqual(verdict(view({ targets: [] }), PT).title, "Tudo em dia");
});

test("an answer without some fields does not break the page", () => {
  for (const v of [{}, { targets: null, sets: null }, { targets: [{}], sets: [{}], notices: [{}], history: [{}] }]) {
    for (const [, t] of BOTH) readable(verdict(v, t).title, "verdict");
    stoppedBy(v);
  }
});

test("the promotion that is stopped: every set that stops one, once", () => {
  assert.deepEqual(stoppedBy(stopped()), ["2027.01.05"]);
  assert.deepEqual(stoppedBy(view()), []);
  // a satellite that only waits for the stop is "stopped", not "held"
  assert.equal(stateOf(stopped().targets[1], stopped()), "stopped");
  assert.equal(stateOf(target({ state: "held", held: ["openssl"] }), stopped()), "held");
});

test("which actions a set has", () => {
  assert.deepEqual(actionsOfSet(set({ state: "in_proof" })), ["promote", "stop"]);
  assert.deepEqual(actionsOfSet(set({ state: "waiting" })), ["promote", "stop"]);
  for (const state of ["failed", "held", "stable", "stopped", "zzz"]) assert.deepEqual(actionsOfSet(set({ state })), [], state);
});

test("the message of each action", () => {
  assert.deepEqual(actionMessage({ action: "go_back", set: "2027.01.06", sat_id: "sat-aaaaaa" }),
    { type: "friday/system_ota/action", action: "go_back", set: "2027.01.06", sat_id: "sat-aaaaaa" });
  assert.deepEqual(actionMessage({ action: "stop", set: "2027.01.06" }), { type: "friday/system_ota/action", action: "stop", set: "2027.01.06" });
});

test("the questions say what the action does", () => {
  const stop = askText({ action: "stop", set: "2027.01.06" }, view(), PT);
  assert.match(stop, /graves/);
  assert.match(stop, /Retomar/);
  assert.match(stop, /mesmos pacotes/);
  const back = askText({ action: "go_back", set: "2027.01.06", sat_id: "sat-aaaaaa" }, view(), PT);
  assert.match(back, /Oficina/);
  assert.match(back, /todos os satélites/);
  assert.match(back, /mais novo/);
  assert.match(back, /minutos/);
  assert.match(askText({ action: "promote", set: "2027.01.06" }, view(), PT), /sem/);
  for (const action of ["stop", "go_back", "promote"]) readable(askText({ action, set: "2027.01.06", sat_id: "sat-aaaaaa" }, view(), EN), action);
});

test("security changes come first, and a long list is cut", () => {
  const many = [...Array(100)].map((_, i) => change(`lib${String(i).padStart(3, "0")}`));
  const flaws = ["zlib1g", "openssl"].map((n) => change(n, { security: true }));
  const cut = splitChanges([...many, ...flaws]);
  assert.deepEqual(cut.first.map((c) => c.name), ["openssl", "zlib1g"]);
  assert.equal(cut.rest.length, 100);
  assert.equal(splitChanges(many).first.length, 5);
  assert.equal(splitChanges(many).rest.length, 95);
  assert.deepEqual(splitChanges([change("b"), change("a", { security: true })]), { first: [change("a", { security: true }), change("b")], rest: [] });
  assert.deepEqual(splitChanges(undefined), { first: [], rest: [] });
});

test("faults that we know are translated, others are quoted", () => {
  assert.doesNotMatch(faultText("low voltage", PT), /voltage/);
  assert.doesNotMatch(faultText("no wake word loaded", PT), /wake/);
  assert.equal(faultText("weird: 42", PT), "Mensagem do sistema: “weird: 42”");
  assert.equal(faultText("", PT), "");
  assert.match(blockedText("removes:pipewire", PT), /pipewire/);
  assert.doesNotMatch(blockedText("removes:pipewire", PT), /removes/);
  assert.match(blockedText("unsolvable:E: broken", PT), /“E: broken”/);
  readable(blockedText("zzz", PT), "blocked");
});

test("a satellite has the name of its room", () => {
  assert.equal(placeOf("sat-aaaaaa", view(), PT), "Oficina");
  assert.equal(placeOf("sat-aaaaaa", view({ targets: [target({ room: null })] }), PT), "Mark Test 1");
  assert.equal(placeOf("sat-gone", view(), PT), "Um satélite");
  assert.equal(noticeText(notice("no_safe_moment"), view(), PT).text.includes("Oficina"), true);
});

test("dates follow the language; a missing one is empty", () => {
  if (Intl.DateTimeFormat.supportedLocalesOf("pt-BR").length) {   // a node built with English only cannot tell
    assert.match(dateText(Date.UTC(2027, 0, 8, 15) / 1000, "pt-BR"), /08\/01/);
  }
  assert.match(dateText(Date.UTC(2027, 0, 8, 15) / 1000, "en"), /Jan/);
  assert.equal(dateText(null, "en"), "");
});
