import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  TEXTS, actionMessage, actionsOfSet, askText, blockedText, dateText, errorText, eventText, faultText, healthText, heldPackageText, noticeText,
  placeOf, proofCells, proofText, reasonText, resultText, satelliteText, setStateText, splitChanges, stateOf, stateText, stoppedBy, verdict,
} from "../../custom_components/friday/frontend/system-ota-format.js";
import { translator } from "../../custom_components/friday/frontend/i18n.js";
import { HOUR, NOW, change, doubted, event, failedAlone, inProof, noAlpha, notice, second, set, stopped, target, view } from "./system-ota-data.mjs";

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
    for (const e of [...refusals, "failed", "stopped", "installing"]) { readable(resultText({ ok: false, error: e }, {}, view(), t), e); assert.notEqual(resultText({ ok: false, error: e }, {}, view(), t), t("refusal.other"), e); }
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
      readable(resultText({ ok: false, error: odd }, {}, view(), t), "refusal");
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
  const stop = of(stopped());   // no other request: the stop has the title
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
  const seen = [];
  const real = Date.prototype.toLocaleString;
  Date.prototype.toLocaleString = function (language) { seen.push(language); return "x"; };
  try { for (const l of ["en-GB", "pt-BR", undefined]) dateText(NOW, l); } finally { Date.prototype.toLocaleString = real; }
  assert.deepEqual(seen, ["en-GB", "pt-BR", "en"]);   // the region of the person
  assert.equal(dateText(null, "en"), "");
});

// ---- the top of the page, for every state x reason x notice kind (alpha satellite, health ok)
// true = something waits for the person, false = nothing does, null = the page cannot tell, so it claims neither

const STATES = ["error", "no_alpha", "held", "waiting", "in_proof", "current"];
const QUIET = [null, "", "blocked", "plan_failed", "installing", "send_packages", "ota", "refused", "daily_limit", "changed", "reminder", "owner", "fault"];
const SAME = (v) => Object.fromEntries(STATES.map((s) => [s, v]));
const ASKS = { error: true, no_alpha: true, current: false };           // these three do not look at the reason
const WAITS = {
  ...Object.fromEntries(QUIET.map((r) => [r, { ...SAME(false), ...ASKS }])),
  up_to_date: { ...SAME(false), ...ASKS, waiting: null },               // an old answer: the satellite did not ask since
  auto_off: { ...SAME(true), ...ASKS },
  unhealthy: { ...SAME(true), ...ASKS },
  voice_off: { ...SAME(true), ...ASKS, held: null },                    // held: maybe nothing is left to install
  brand_new: { ...SAME(null), ...ASKS },
};
const NOTICES = {
  none: false, source_error: false, new_debian: false, first_of_model: false, held_14_days: false,
  no_safe_moment: true, refused: true, search_stuck: true, brand_new: null,
};
const QUIET_TONE = { held: "held", waiting: "proof", in_proof: "proof", current: "ok" };
const either = (a, b) => (a === true || b === true ? true : a === null || b === null ? null : false);

function expected(state, reason, kind, away) {
  // no answer: its health and voice are old news, and nobody can tell whether a person must do something
  const own = away && !(WAITS[reason][state] === true && !["unhealthy", "voice_off"].includes(reason) || ["error", "no_alpha"].includes(state))
    ? null : WAITS[reason][state];
  const waits = either(own, NOTICES[kind]);
  let tone = state === "error" ? "error" : waits === true ? "you" : QUIET_TONE[state];
  if (away && waits !== true) return { waits, tone: "idle" };
  if (waits !== true && ["owner", "fault"].includes(reason) && state !== "current") tone = "proof";   // it goes back
  if (tone === "ok" && (kind === "source_error" || waits === null)) tone = "idle";
  return { waits, tone };
}

test("the table: state x reason x notice x away -> tone and whether something waits, alone and beside a healthy satellite", () => {
  let n = 0;
  for (const state of STATES) for (const reason of Object.keys(WAITS)) for (const kind of Object.keys(NOTICES)) for (const away of [undefined, false, true]) {
    const one = target({ state, reason: reason === "null" ? null : reason, ...(away === undefined ? {} : { away, last_seen: NOW }) });
    const ok = second();
    const notices = kind === "none" ? [] : [notice(kind)];
    for (const targets of [[one], [one, ok], [ok, one]]) for (const [language, t] of BOTH) {
      const v = verdict(view({ targets, notices }), t, language);
      const label = `${state} / ${reason} / ${kind} / ${away} / ${targets.length} / ${language}`;
      assert.deepEqual({ waits: v.waits, tone: v.tone }, expected(state, reason, kind, away), label);
      if (away) assert.notEqual(v.title, t("verdict.current"), label);
      assert.equal(v.body.includes(t("nothing_waits")), v.waits === false, label);
      readable(`${v.title} ${v.body} ${v.more.map((m) => m.title + m.body).join(" ")}`, label);
      n += 1;
    }
  }
  assert.equal(n, STATES.length * Object.keys(WAITS).length * Object.keys(NOTICES).length * 6 * 3);
});

test("the reasons and notices of the table are the ones of the server", () => {
  for (const r of keys(/_nothing\(d, "(\w+)"/g)) assert.ok(r in WAITS, r);
  for (const k of keys(/add\("(\w+)"/g)) assert.ok(k in NOTICES, k);
});

test("a promise of 30 minutes only for a satellite that has it", () => {
  const top = (reason, over = {}) => verdict(view({ targets: [target({ state: "waiting", reason, ...over }), second()] }), PT);
  assert.match(top(null).body, /30 minutos/);
  for (const reason of ["refused", "daily_limit", "plan_failed", "ota", "installing", "blocked", "up_to_date"]) {
    assert.doesNotMatch(top(reason).body, /30 minutos/, reason);
    assert.match(top(reason).body, /Oficina: /, reason);
  }
  assert.match(top("daily_limit").body, /amanhã/);
  assert.match(top("voice_off").title, /voz/);
  assert.match(top("installing").title, /sendo instalada/);
  assert.doesNotMatch(resultText({ ok: true }, { action: "promote", set: "2027.01.06" }, view(), PT), /Cada satélite instala depois/);
  assert.match(resultText({ ok: true }, { action: "promote", set: "2027.01.06" }, view(), PT), /desligadas/);
});

test("a satellite that goes back is told at the top and in its row, in every state", () => {
  for (const state of ["waiting", "held"]) for (const reason of ["owner", "fault"]) {
    const s = target({ state, reason });
    const v = verdict(view({ targets: [s, second()] }), PT);
    assert.match(v.title, /Oficina vai voltar/);
    assert.doesNotMatch(v.body, /30 minutos/);
    const row = satelliteText(s, view({ targets: [s] }), PT);
    assert.equal(row.word, "Vai voltar");
    assert.ok(row.lines.some((l) => /[Vv]olt/.test(l.text)));
    assert.ok(verdict({ ...stopped(), targets: [s] }, PT).more.some((m) => /Oficina vai voltar/.test(m.title)));   // under a stop too
  }
  // with the voice off it does not go back by itself
  const mute = target({ state: "waiting", reason: "owner", health: "voice_off" });
  const v = verdict(view({ targets: [mute] }), PT);
  assert.equal(v.waits, true);
  assert.doesNotMatch(JSON.stringify([v, satelliteText(mute, view(), PT)]), /assim que ninguém/);
});

test("not up to date for sure when a source cannot be read", () => {
  const v = verdict(view({ notices: [notice("source_error")] }), PT);
  assert.notEqual(v.title, "Tudo em dia");
  assert.match(v.body, /fonte/);
});

test("a stop does not hide another request, and every stop has its Resume", () => {
  const none = noAlpha();
  const v = verdict({ ...none, sets: [...none.sets, set({ number: "2027.01.01", state: "stopped", stopped_by: "2027.01.01" })] }, PT);
  assert.deepEqual(v.action, { action: "promote", set: "2027.01.06" });
  assert.deepEqual(v.more.map((m) => m.action), [{ action: "resume", set: "2027.01.01" }]);
  const off = { ...stopped(), targets: [target({ state: "waiting", reason: "auto_off" })] };
  assert.match(verdict(off, PT).body, /Instalar/);
  assert.equal(verdict(off, PT).more.length, 1);
});

test("a sick satellite is never green, also with nothing to install", () => {
  for (const state of ["current", "in_proof", "held", "waiting"]) {
    const s = target({ state, health: "no wake word loaded" });
    const v = verdict(view({ targets: [second(), s] }), PT);
    assert.deepEqual([v.waits, v.tone], [true, "you"], state);
    assert.match(v.title, /Oficina/);
    assert.equal(satelliteText(s, view(), PT).tone, "you");
    assert.notEqual(satelliteText(s, view(), PT).word, "Em dia");
  }
  // the server cures this one by itself
  assert.equal(verdict(view({ targets: [target({ state: "waiting", reason: "fault", health: "no network" })] }), PT).waits, false);
  // the voice off with nothing to install is the owner's choice
  assert.equal(verdict(view({ targets: [target({ health: "voice_off", reason: "voice_off" })] }), PT).waits, false);
});

test("the page does not claim more than the server said", () => {
  assert.equal(verdict(view({ sets: [set({ state: "brand_new" })] }), PT).waits, null);
  // held, no alpha, and a newer set without a proof: it may need Promote, and the view does not say so
  assert.equal(verdict(view({ targets: [second({ state: "held", set: "2027.01.02", held: ["openssl"] })],
    sets: [set({ state: "waiting" }), set({ number: "2027.01.02" })] }), PT).waits, null);
  for (const [, t] of BOTH) {
    assert.doesNotMatch(t("left_out", { name: "x" }), /tenta de novo|tries again/);
    assert.doesNotMatch(t("set.failed") + t("set.held"), /nenhum|no satellite|mais novo|newer/);
  }
});

test("the row of a satellite agrees with the top", () => {
  const row = (over) => satelliteText(target(over), view(), PT);
  assert.deepEqual([row({ state: "waiting", reason: "auto_off" }).word, row({ state: "waiting", reason: "auto_off" }).tone], ["Espera por você", "you"]);
  assert.deepEqual([row({ state: "waiting", reason: "voice_off" }).word, row({ state: "waiting", reason: "voice_off" }).tone], ["Voz desligada", "you"]);
  const broken = row({ state: "error", health: "program not answering", reason: "unhealthy" });
  assert.deepEqual(broken.lines.map((l) => l.text), ["Sem resposta do programa do satélite."]);
});

test("a satellite that gives no answer: since when, at the top and in its row", () => {
  const when = dateText(NOW, "pt-BR");
  for (const over of [{ state: "current" }, { state: "waiting", reason: null }, { state: "waiting", reason: "daily_limit" },
    { state: "in_proof", health: "no network" }, { state: "waiting", reason: "voice_off", health: "voice_off" }]) {
    const s = target({ ...over, away: true, last_seen: NOW });
    const v = verdict(view({ targets: [second(), s] }), PT, "pt-BR");
    assert.equal(v.title, "Oficina não responde");
    assert.ok(v.body.includes(when));
    assert.match(v.body, /quando voltar/);
    assert.match(v.body, /Confira se/);
    const row = satelliteText(s, view(), PT, "pt-BR");
    assert.equal(row.word, "Não responde");
    assert.deepEqual(row.lines.map((l) => l.text), [`Sem resposta desde ${when}.`]);
  }
});

test("no answer: a worse thing keeps the title, and what the owner asked is still told", () => {
  const broken = target({ state: "error", away: true, last_seen: NOW });
  const v = verdict(view({ targets: [broken] }), PT, "pt-BR");
  assert.equal(v.tone, "error");
  assert.equal(satelliteText(broken, view(), PT, "pt-BR").word, "Precisa de você");
  const stop = verdict({ ...stopped(), targets: [target({ away: true, last_seen: NOW })] }, PT, "pt-BR");
  assert.equal(stop.title, "A promoção está parada");
  assert.ok(stop.more.some((m) => m.title === "Oficina não responde"));
  const back = target({ state: "waiting", reason: "owner", away: true, last_seen: NOW });
  const text = JSON.stringify([verdict(view({ targets: [back] }), PT, "pt-BR"), satelliteText(back, view(), PT, "pt-BR")]);
  assert.match(text, /conjunto anterior quando voltar a responder/);
  assert.doesNotMatch(text, /assim que ninguém/);
});

test("no answer without a time has no hole in its sentence", () => {
  const s = target({ away: true });
  readable(verdict(view({ targets: [s] }), EN, "en").body, "away");
  assert.deepEqual(satelliteText(s, view(), EN, "en").lines.map((l) => l.text), ["No answer."]);
});

test("a satellite that installs is not sick: the installation restarts its program", () => {
  for (const state of ["waiting", "in_proof", "held"]) {
    const s = target({ state, reason: "installing", health: "program not answering" });
    const v = verdict(view({ targets: [s, second()] }), PT);
    assert.equal(v.waits, false, state);
    assert.doesNotMatch(v.title, /não está funcionando/);
    const row = satelliteText(s, view(), PT);
    assert.notEqual(row.tone, "you");
    assert.deepEqual(row.lines.map((l) => l.text), [PT("reason.installing")]);
  }
  const broken = target({ state: "error", reason: "installing", health: "program not answering" });
  assert.equal(verdict(view({ targets: [broken] }), PT).tone, "error");
});

test("Promote follows the server when it says so", () => {
  const of = (state, can_promote) => actionsOfSet(set({ state, can_promote }));
  assert.deepEqual(of("in_proof", true), ["promote", "stop"]);
  assert.deepEqual(of("in_proof", false), ["stop"]);
  assert.deepEqual(of("failed", true), ["promote"]);
  assert.deepEqual(of("failed", false), []);
  assert.deepEqual(of("stable", true), []);          // it is approved already
  assert.deepEqual(of("waiting", undefined), ["promote", "stop"]);   // an older server
  assert.deepEqual(of("failed", undefined), []);
});

test("a failed set that nobody can prove: told at the top without alarm, only when nothing else is there", () => {
  const v = verdict(failedAlone(), PT);
  assert.deepEqual([v.tone, v.waits, v.more.length], ["held", true, 0]);
  assert.deepEqual(v.action, { action: "promote", set: "2027.01.06" });
  assert.match(v.body, /falhou/);
  assert.match(v.body, /ninguém mais pode prov/i);
  // something else keeps the title, and the page does not say that nothing waits
  const busy = verdict({ ...failedAlone(), targets: [...failedAlone().targets, target({ state: "waiting", reason: null })] }, PT);
  assert.notEqual(busy.title, v.title);
  assert.equal(busy.waits, true);
  assert.doesNotMatch(busy.body, /Nada espera/);
  assert.equal(verdict({ ...failedAlone(), targets: [target({ state: "error" }), ...failedAlone().targets] }, PT).tone, "error");
  // nobody needs that set any more
  assert.deepEqual([verdict({ ...failedAlone(), targets: [target()] }, PT).title], ["Tudo em dia"]);
  // an older server
  const old = failedAlone();
  delete old.sets[0].can_promote;
  assert.equal(verdict(old, PT).title, PT("verdict.held"));
});

test("without an alpha the button at the top never promotes a failed set", () => {
  const v = verdict(view({ targets: [second({ state: "no_alpha", set: "2027.01.02" })],
    sets: [set({ state: "failed", can_promote: true }), set({ number: "2027.01.05", state: "waiting", can_promote: true })] }), PT);
  assert.deepEqual(v.action, { action: "promote", set: "2027.01.05" });
});

test("the question for a failed set says that it failed", () => {
  const ask = { action: "promote", set: "2027.01.06" };
  assert.match(askText(ask, failedAlone(), PT), /FALHOU/);
  assert.match(askText(ask, failedAlone(), EN), /FAILED/);
  assert.doesNotMatch(askText(ask, noAlpha(), PT), /FALHOU/);
  assert.equal(resultText({ ok: true }, ask, failedAlone(), PT), PT("done.promote", { set: "2027.01.06" }));
});

const heldPackage = (over = {}) => ({ name: "libdemo1", version: "2.0-1", since: NOW - 20 * 24 * HOUR, reason: "no network", ...over });

test("a held package says why, and only a failure is called a failure", () => {
  for (const [language, t] of BOTH) {
    const of = (over) => heldPackageText(heldPackage(over), t, language);
    const failed = of({});
    assert.match(failed, /failed|falhou/);
    assert.ok(failed.includes("libdemo1 2.0-1") && failed.includes(t("fault.no network")));
    for (const version of [null, "2.0-1", undefined]) {
      const text = of({ reason: "no_way_back", version });
      readable(text, "no_way_back");
      assert.match(text, /libdemo1/);
      assert.match(text, /7 da?[iy]a?s/);
      assert.doesNotMatch(text, /failed|falhou/);
    }
    // a key of a newer server: held, and no reason is claimed
    const odd = of({ reason: "brand_new_key" });
    readable(odd, "odd");
    assert.doesNotMatch(odd, /failed|falhou/);
    readable(of({ version: null }), "failed without a version");
  }
});

test("the notice of 14 days fits the reason that the view gives", () => {
  const text = (held, t = PT) => {
    const n = noticeText(notice("held_14_days", { sat_id: null, detail: "libdemo1" }), view({ sets: [set({ held })] }), t);
    readable(`${n.text} ${n.what}`, "held_14_days");
    return `${n.text} ${n.what}`;
  };
  assert.match(text([heldPackage()]), /falhou/);
  assert.match(text([heldPackage({ reason: "no_way_back", version: null })]), /cópia/);
  assert.match(text([heldPackage({ reason: "no_way_back", version: null })], EN), /copy/);
  assert.doesNotMatch(text([heldPackage({ reason: "no_way_back" })]), /falhou|versão mais nova/);
  for (const held of [[], [heldPackage({ name: "other" })], [heldPackage({ reason: "brand_new_key" })]]) {
    assert.doesNotMatch(text(held), /falhou|cópia|versão mais nova/);
    assert.doesNotMatch(text(held, EN), /failed|copy|newer version/);
  }
});

test("a proven set gets Promote only when something holds it", () => {
  assert.deepEqual(actionsOfSet(set({ state: "stable", can_promote: true })), []);
  assert.deepEqual(actionsOfSet(set({ state: "held", can_promote: true })), ["promote"]);
  assert.deepEqual(actionsOfSet(set({ state: "held", can_promote: false })), []);
});

test("a proven set that a gone satellite holds: a choice at the top, and a question with both facts", () => {
  for (const [, t] of BOTH) {
    const v = verdict(doubted(), t);
    assert.deepEqual([v.tone, v.waits, v.more.length], ["held", true, 0]);
    assert.deepEqual(v.action, { action: "promote", set: "2027.01.06" });
    readable(`${v.title} ${v.body}`, "doubted");
    assert.notEqual(v.body, verdict(failedAlone(), t).body);       // this one has a proof
    assert.doesNotMatch(v.body + t("doubted"), /no longer|saiu/);   // the server does not say that the other one is gone
  }
  const ask = askText({ action: "promote", set: "2027.01.06" }, doubted(), PT);
  assert.match(ask, /passou na prova/);
  assert.match(ask, /FALHOU/);
  assert.match(askText({ action: "promote", set: "2027.01.06" }, doubted(), EN), /passed its proof.*FAILED/);
  const busy = verdict({ ...doubted(), targets: [...doubted().targets, target({ state: "waiting", reason: null })] }, PT);
  assert.equal(busy.title, PT("verdict.held"));       // the order of the states, as for any held set
  assert.equal(busy.waits, true);
  assert.doesNotMatch(busy.body, /Nada espera/);
});

test("a package that cannot be copied is told in the language of the person", () => {
  assert.match(faultText("cannot repack libdemo1", PT), /cópia.*libdemo1/);
  assert.match(faultText("cannot repack libdemo1", EN), /copy of libdemo1/);
  assert.match(noticeText(notice("refused", { detail: "cannot repack libdemo1" }), view(), PT).detail, /cópia/);
  assert.match(faultText("cannot repack a b", PT), /Mensagem do sistema/);     // not a package name
});
