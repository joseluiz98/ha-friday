import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  TEXTS, actionMessage, actionsOfSet, askText, behindText, blockedText, changeText, changesSummary, dateText, errorText, eventText, faultText, healthText,
  heldPackageText, notComparedText, noticeText, noticesOf, partText, placeOf, proofCells, proofText, reasonText, resultText, satelliteText,
  setStateText, splitChanges, splitSets, stateOf, stateText, stillOffered, stoppedBy, testingText, verdict,
} from "../../custom_components/friday/frontend/system-ota-format.js";
import { translator } from "../../custom_components/friday/frontend/i18n.js";
import {
  HOUR, NOW, change, doubted, event, failedAlone, house, inProof, noAlpha, notice, proofOf, second, server, set, stopped, target, view, withParts,
} from "./system-ota-data.mjs";

const PT = translator(TEXTS, "pt-BR");
const EN = translator(TEXTS, "en");
const BOTH = [["pt-BR", PT], ["en", EN]];
const SERVER = new URL("../../agents/server/friday_server_agent/system_ota/", import.meta.url);
const file = (name) => readFileSync(new URL(name, SERVER), "utf8");
const source = ["view", "orchestrator", "rules", "look"].map((n) => file(`${n}.py`)).join("\n");
const found = (text, pattern) => [...new Set([...text.matchAll(pattern)].map((m) => m[1]))];
const keys = (pattern) => found(source, pattern);
// The code of one function, without its docstring: the keys are looked for only where they are given out.
function body(text, name) {
  const at = text.indexOf(`def ${name}(`);
  assert.ok(at >= 0, name);
  return text.slice(at, text.slice(at + 4).search(/\n {0,4}(def |class |# ----|@)/) + at + 4).replace(/"""[\s\S]*?"""/g, "");
}
const LANES = file("lanes.py"), PART_OF_SERVER = file("server_part.py"), PYTHON_BOX = file("python_box.py"), PYTHON_TESTS = file("python_tests.py");
const INSTALLER = file("../ota/server_install.py"), PROXMOX = file("../ota/proxmox.py");
const NOTICE_KINDS = [...new Set([...keys(/add\("(\w+)"/g), ...found(LANES + file("watched.py"), /"kind": "(\w+)"/g),
  ...found(body(PART_OF_SERVER, "notices").match(/kind = .*/)[0], /(?<!== )"(\w+)"/g).filter((k) => k !== "error")])];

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
  const notices = NOTICE_KINDS;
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
const QUIET = [null, "", "blocked", "plan_failed", "installing", "send_packages", "ota", "refused", "daily_limit", "changed", "reminder", "owner", "fault", "busy"];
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
  no_safe_moment: true, refused: true, search_stuck: true, brand_new: null, new_version: false, part_off: true, held_by_fault: true,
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
  for (const k of NOTICE_KINDS) assert.ok(k in NOTICES, k);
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

test("a set of the server that a newer version replaced has its own words and no button", () => {
  const old = set({ part: "server", state: "replaced", can_promote: false });
  assert.equal(setStateText(old, PT), "Trocado por uma versão mais nova");
  assert.equal(setStateText(old, EN), "Replaced by a newer version");
  assert.deepEqual(actionsOfSet(old), []);
  const now = view();
  assert.deepEqual(verdict({ ...now, sets: [...now.sets, old] }, PT), verdict(now, PT));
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

// ---- the parts and the server (stage 2): what their code can say

const texts = (v, t, language) => {
  const top = verdict(v, t, language);
  return [top, ...top.more].flatMap((m) => [m.title, m.body]).concat(v.targets.flatMap((one) => {
    const row = satelliteText(one, v, t, language);
    return [row.word, ...row.lines.map((l) => l.text), ...row.parts.flatMap((p) => [p.word, ...p.lines.map((l) => l.text)])];
  })).join(" ");
};

test("every reason of the server has its own text in both languages", () => {
  const change = ["switch_image", "_switch_image", "renew_agent"].map((n) => body(INSTALLER, n)).join("\n");
  const reasons = [...new Set([
    ...found(body(PART_OF_SERVER, "_why_not"), /return "(\w+)"/g),
    ...found(body(PART_OF_SERVER, "target"), /else "(\w+)" if s\["step"\]/g),
    ...found(PART_OF_SERVER, /go_back(?:"\] = |=)\{"why": "(\w+)"/g),
    ...found(body(INSTALLER, "_not_now"), /return "(\w+)"/g),
    ...found(change, /"deferred"(?:, "stage":|,) "(\w+)"(?!:)/g),
    ...found(change, /"blocked", "preflight", "([\w ]+)"/g),
    ...found(change, /"blocked", "stage": "(\w+)"/g),
    ...found(body(INSTALLER, "_snapshot"), /StepFailed\("(\w+)"/g),
    ...found(PROXMOX, /Readiness\(False, "(\w+)"/g),
  ])];
  // the table of the server target (docs/protocol.md)
  for (const r of ["heavy_idle", "busy", "busy_run", "pending_run", "unread_result", "self_update", "ota", "satellite", "reminder", "daily_limit", "proof", "auto_off",
    "no_alpha", "stopped", "installing", "owner", "fault", "disk", "snapshot", "snapshot_unsupported", "missing_privileges", "container not healthy"]) assert.ok(reasons.includes(r), r);
  for (const [language, t] of BOTH) for (const r of reasons) {
    const text = reasonText(r, t, "server");
    readable(text, r);
    assert.notEqual(text, t("reason.other"), r);
    assert.doesNotMatch(text, /this satellite|deste satélite/, r);
    const n = noticeText({ kind: "no_safe_moment", sat_id: "server", detail: r, since: NOW }, view(), t, language);
    assert.ok(n.text.endsWith(text), r);
    // Install passes the idle time and the limit of the day, and nothing else
    assert.equal(/Install|Instalar/.test(n.what), ["heavy_idle", "daily_limit"].includes(r), r);
    // what ends by itself does not ask for a person
    assert.equal(n.needsYou, /heavy_idle|daily_limit|snapshot|disk|privileges|healthy/.test(r), r);
  }
  assert.notEqual(reasonText("daily_limit", PT, "server"), reasonText("daily_limit", PT));
  assert.match(reasonText("daily_limit", EN, "server"), /24 hours/);
  assert.match(reasonText("daily_limit", PT, "server"), /24 horas/);
});

test("every notice has a text in both languages, for a satellite, for the server and for no target", () => {
  for (const k of ["part_off", "held_by_fault", "new_version", "held_14_days", "source_error", "no_safe_moment"]) assert.ok(NOTICE_KINDS.includes(k), k);
  for (const [language, t] of BOTH) for (const kind of NOTICE_KINDS) for (const sat_id of ["sat-aaaaaa", "server", null]) {
    const n = noticeText({ kind, sat_id, detail: "2027.01.06, 2027.01.07", since: NOW, part: "python" }, view(), t, language);
    readable(`${n.text} ${n.what}`, `${kind} ${sat_id}`);
    assert.notEqual(n.text, t("notice.other"), kind);
  }
});

test("a fault that holds sets: which satellite, since when, which sets, and that a person must look", () => {
  for (const [language, t] of BOTH) {
    const n = noticeText(house().notices[0], house(), t, language);
    for (const part of ["Varanda", "2027.01.07", dateText(NOW - 30 * HOUR, language)]) assert.ok(n.text.includes(part), part);
    assert.equal(n.needsYou, true);
    assert.equal(n.since, "");       // the sentence has it
    assert.match(n.what, /after 7 days without contact it no longer counts|depois de 7 dias sem contato, ele deixa de contar/);
  }
});

test("every reason why a library stays has a text with its name in both languages", () => {
  const code = body(PYTHON_BOX, "candidates") + body(PYTHON_BOX, "_behind") + body(PART_OF_SERVER, "_behind");
  const reasons = found(code, /f?"([^"\n]* [^"\n]*)"/g).filter((r) => !r.includes(", ") && r !== "the resolver").map((r) => r.replace(/\{blocked\([^}]*\}/, "blocked by lib-by").replace(/\{fix\}/, "9.8.7").replace(/\{[^}]*\}/, "lib-by"));
  assert.deepEqual([...new Set(reasons)].sort(), ["blocked by lib-by", "fix 9.8.7 blocked by lib-by", "its file cannot be sent", "no answer about its flaws", "not on PyPI"]);
  for (const [, t] of BOTH) for (const reason of [...reasons, "blocked by the resolver", "fix 9.8.7 blocked by the resolver"]) {
    const text = behindText({ name: "lib-name", reason }, t);
    readable(text, reason);
    assert.notEqual(text, t("behind.other", { name: "lib-name" }), reason);
    assert.ok(text.includes("lib-name") && !/resolver/.test(text), text);
    if (/lib-by/.test(reason)) assert.ok(text.includes("lib-by"), text);
    if (/^fix/.test(reason)) assert.ok(text.includes("9.8.7"), text);
  }
  readable(behindText({ name: "lib-name", reason: "brand new" }, PT), "other");
});

test("every refusal, part and place of a change has a text in both languages", () => {
  const refusals = [...new Set([...found(LANES, /"error": "(\w+)"/g), ...found(body(PART_OF_SERVER, "action"), /error = "(\w+)"/g),
    ...found(body(PART_OF_SERVER, "_no_promote"), /"(failed|unknown_set|stopped)"/g)])];
  assert.ok(refusals.length >= 7 && refusals.includes("unknown_part"), refusals.join());
  const parts = readFileSync(new URL("../../common/friday_agent_core/system_ota.py", new URL("../", SERVER)), "utf8").match(/^PARTS = \(([^)]*)\)/m)[1].match(/\w+/g);
  const where = found(PART_OF_SERVER, /"where": "(\w+)"|IMAGE = "(\w+)"/g).concat("image", "gateway", "agent").filter(Boolean);
  for (const [, t] of BOTH) {
    for (const e of refusals) for (const sat_id of ["server", "sat-aaaaaa"]) {
      const text = resultText({ ok: false, error: e }, { action: "go_back", set: "2027.01.06", sat_id }, view(), t);
      readable(text, e);
      assert.notEqual(text, t("refusal.other"), e);
      if (sat_id === "server") assert.doesNotMatch(text, /satellite|satélite/, e);
    }
    for (const p of [...parts, "server"]) assert.notEqual(partText(p, t), t("part.other"), p);
    readable(partText("brand_new", t), "part");
    for (const w of where) assert.ok(!changeText(change("x", { where: w }), t).version.includes(t("where.other")), w);
  }
});

// Every `SetFailed(f"<what>: ...")`, with the names of the steps and of the scripts in the place of the variables.
const BUILD = file("server_build.py");
const STEPS = found(body(BUILD, "test_agent"), /\], "([\w ]+)"\)/g);
const SCRIPTS = body(BUILD, "test").match(/for script in \(([^)]*)\)/)[1].match(/[\w.]+/g);
const FAILS = found(BUILD, /SetFailed\)?\(f"((?:[\w ]|\{\w+\})+): /g).flatMap((r) => (r.includes("{what}") ? STEPS.map((s) => r.replace("{what}", s))
  : r === "{script}" ? SCRIPTS : [r]));

test("what the tests on the server refuse was on no satellite", () => {
  assert.equal([...BUILD.matchAll(/SetFailed\)?\(/g)].length - 1, [...BUILD.matchAll(/SetFailed\)?\(f"(?:[\w ]|\{\w+\})+: /g)].length);   // -1: the class
  const reasons = [...found(body(PYTHON_TESTS, "_program") + body(PYTHON_TESTS, "_scores") + body(PYTHON_TESTS, "_hold"), /return (?:"|\(f")([a-z][a-z ]+)/g),
    ...FAILS.map((r) => `${r}: audio`), "no answer after 3 tries"];
  for (const r of ["build: audio", "agent pip: audio", "agent pip check: audio", "agent import: audio", "test_openclaw_pin.sh: audio", "test_python_version.sh: audio",
    "versions: audio", "pip check: audio", "gateway tests: audio", "program tests", "does not install", "wake word score", "no wake word score", "wake word engine"]) assert.ok(reasons.includes(r), r);
  for (const [language, t] of BOTH) for (const reason of reasons) for (const part of ["python", "server"]) {
    const text = heldPackageText({ name: "lib-one", version: "2.0", since: NOW, reason: reason === "wake word score" ? "wake word score: worst 0.050, changed 1" : reason }, t, language, part);
    readable(text.replace(/“.*”/, ""), reason);       // what the system said is quoted as it is
    assert.match(text, /did not pass the tests|não passou nos testes/, reason);
    if (t === PT) assert.doesNotMatch(text, /\b[Ee]la\b|interrompida/, reason);      // "retido", and the name can be anything
  }
  for (const reason of ["owner", "fault", "container not healthy in 120s"]) {
    const text = heldPackageText({ name: "Debian", version: "", since: NOW, reason }, EN, "en", "server");
    assert.doesNotMatch(text, /satellite|Debian/);
    assert.match(text, /^Group of system packages is held since/);
  }
});

// ---- parts of a satellite

const both = (packages, python, over = {}, worst = 0) => withParts(target({ away: false, last_seen: NOW, ...over }), { packages, python }, worst);

test("a satellite with two parts: one entry for each, with its own state and its own way back", () => {
  const v = house();
  const row = satelliteText(v.targets[1], v, PT, "pt-BR");
  assert.equal(row.word, "");                       // the parts say it
  assert.deepEqual(row.parts.map((p) => [p.part, p.set, p.can_go_back, p.word]),
    [["packages", "2027.01.02", true, "Vai mudar"], ["python", null, false, "Espera a prova, 20 de 48 h"]]);
  assert.match(row.parts[0].lines[0].text, /amanhã/);
  assert.deepEqual(row.parts[1].lines, []);
  // one part, or none (a server of stage 1), is the row of before
  assert.deepEqual(satelliteText(target(), v, PT).parts, []);
});

test("what is of the whole satellite is told one time", () => {
  const sick = both({ state: "waiting", reason: "unhealthy" }, { state: "waiting", reason: "unhealthy" }, { health: "no network" });
  const v = verdict(view({ targets: [sick] }), PT);
  assert.deepEqual([v.title, v.more.length, v.tone], ["Oficina não está funcionando bem", 0, "you"]);
  const row = satelliteText(sick, view(), PT);
  assert.deepEqual([row.word, row.lines.length, row.parts.flatMap((p) => p.lines).length], ["Com problema", 1, 0]);
  const gone = both({ state: "waiting", reason: null }, { state: "current" }, { away: true });
  assert.equal(verdict(view({ targets: [gone] }), PT, "pt-BR").more.length, 0);
  assert.deepEqual(satelliteText(gone, view(), PT).parts.map((p) => p.word), ["", ""]);
  const off = both({ state: "waiting", reason: "auto_off" }, { state: "waiting", reason: "auto_off" });
  assert.match(verdict(view({ targets: [off, server({ state: "waiting", reason: "auto_off" })] }), PT).body, /\(Oficina, Servidor\)/);
  // both parts of one satellite have the same notice
  const twice = ["packages", "python"].map((part) => notice("first_of_model", { detail: "Pi 9", part }));
  assert.equal(noticesOf(view({ notices: twice }), PT).length, 1);
  assert.match(verdict(view({ notices: ["packages", "python"].map((part) => notice("no_safe_moment", { part })) }), PT).body, /Um aviso abaixo/);
});

test("a part that installs or goes back explains the bad health of the satellite to the other part", () => {
  for (const reason of ["installing", "fault"]) {
    const one = both({ state: "current" }, { state: "waiting", reason }, { health: "program not answering" }, 1);
    assert.equal(verdict(view({ targets: [one] }), PT).waits, false, reason);
    assert.notEqual(satelliteText(one, view(), PT).tone, "you", reason);
  }
  const broken = both({ state: "error", reason: "unhealthy" }, { state: "waiting", reason: "unhealthy" }, { health: "program not answering" });
  assert.deepEqual([verdict(view({ targets: [broken] }), PT).tone, verdict(view({ targets: [broken] }), PT).more.length], ["error", 0]);
});

test("a part that waits for another part does not take the title", () => {
  const one = both({ state: "waiting", reason: "installing" }, { state: "waiting", reason: "busy" });
  const v = verdict(view({ targets: [one] }), PT);
  assert.match(v.title, /sendo instalada/);
  assert.doesNotMatch(v.body, /Outra atualização/);
  assert.match(satelliteText(one, view(), PT).parts[1].lines[0].text, /Outra atualização deste satélite vai primeiro/);
});

test("one proof for each part, and the server has its own words", () => {
  const v = verdict({ ...house(), targets: [house().targets[0], server({ state: "in_proof", set: "2027.01.07.1", proof: proofOf(9, 24) })], notices: [] }, PT, "pt-BR");
  assert.equal(v.title, "2 atualizações estão em prova");
  assert.deepEqual(v.proofs.map((p) => [p.label, proofText(p.proof, PT)]), [["Bibliotecas Python, Oficina", "20 de 48 h"], ["Servidor", "9 de 24 h"]]);
  const alone = verdict(view({ targets: [target(), server({ state: "in_proof", proof: proofOf(9) })] }), PT);
  assert.match(alone.body, /^O servidor já usa/);
  assert.doesNotMatch(alone.body, /satélites/);
  assert.deepEqual(verdict(inProof(), PT).proofs.map((p) => p.label), [""]);
  // another part waits: the title is about it, and the two proofs keep their rails and names
  const waits = verdict(house(), PT);
  assert.equal(waits.title, "Uma atualização está esperando");
  assert.deepEqual(waits.proofs.map((p) => p.label), ["Bibliotecas Python, Oficina", "Servidor"]);
});

test("without an alpha each part has its own Promote", () => {
  const v = verdict(view({
    targets: [withParts(second({ away: false }), { packages: { state: "no_alpha", set: "2027.01.02" }, python: { state: "no_alpha", set: null } }), server({ state: "no_alpha", reason: "no_alpha" })],
    sets: [set({ number: "2027.01.08", part: "server", state: "waiting", can_promote: true }), set({ number: "2027.01.07", part: "python", state: "waiting", can_promote: true }),
      set({ part: "packages", state: "waiting", can_promote: true }), set({ number: "2027.01.02", part: "packages" })],
  }), PT);
  assert.deepEqual([v, ...v.more].map((m) => m.action.set), ["2027.01.06", "2027.01.07", "2027.01.08"]);
  assert.deepEqual([v, ...v.more].map((m) => m.title.split(":")[0]), ["Pacotes do sistema", "Bibliotecas Python", "Servidor"]);
});

test("a set of one part says nothing about a satellite that waits in another part", () => {
  const sets = [set({ number: "2027.01.07", part: "python", state: "failed", can_promote: true }), set({ part: "packages" })];
  const v = verdict(view({ targets: [withParts(second({ away: false }), { packages: { state: "held", set: "2027.01.02" }, python: { state: "current" } })], sets }), PT);
  assert.equal(v.title, PT("verdict.held"));
});

test("the server is never called a satellite, in any state", () => {
  for (const [language, t] of BOTH) for (const over of [{ state: "error", health: "not answering" }, { state: "error", health: "ok" }, { state: "current", health: "not answering" },
    { state: "waiting", reason: "owner" }, { state: "waiting", reason: "fault" }, { state: "waiting", reason: null }, { state: "waiting", reason: "installing", health: "not answering" },
    { state: "held", held: ["Debian"] }, { state: "in_proof", proof: proofOf(3) }, { state: "current", blocked: "disk: less than 10 GB free on the VM" }]) {
    const v = view({ targets: [{ ...server(over), ...(over.health ? { health: over.health } : {}) }], sets: [set({ part: "server" })], notices: [] });
    const text = texts(v, t, language);
    readable(text, JSON.stringify(over));
    assert.doesNotMatch(text, /satellite|satélite|Debian|unknown|conhece/i, JSON.stringify(over));
  }
  const failedLook = satelliteText(server({ state: "waiting", reason: "ota", blocked: "disk: less than 10 GB free on the VM" }), view(), PT);
  assert.match(failedLook.lines[0].text, /última busca .* Pouco espaço livre/);
  assert.match(failedLook.lines[1].text, /vai primeiro/);
  // the title says that nothing goes on by itself: the row must not say the opposite
  const stuck = satelliteText(server({ state: "error", blocked: "disk: less than 10 GB free on the VM" }), view(), PT);
  assert.deepEqual(stuck.lines.map((l) => l.text), ["Pouco espaço livre no servidor."]);
});

test("the questions and answers about the server speak of the server", () => {
  const v = house();
  for (const [, t] of BOTH) for (const ask of [{ action: "go_back", set: "2027.01.07.1", sat_id: "server" }, { action: "promote", set: "2027.01.07.1" }, { action: "stop", set: "2027.01.07.1" }]) {
    readable(askText(ask, v, t), ask.action);
    assert.match(askText(ask, v, t), /server|servidor/);
    readable(resultText({ ok: true }, ask, v, t), ask.action);
  }
  assert.doesNotMatch(askText({ action: "go_back", set: "2027.01.07.1", sat_id: "server" }, v, PT), /satélite/);
  assert.match(askText({ action: "go_back", set: "2027.01.07", sat_id: "sat-aaaaaa" }, v, PT), /satélites/);
  assert.equal(stillOffered({ action: "go_back", set: "2027.01.07", sat_id: "sat-aaaaaa" }, v), true);
  assert.equal(stillOffered({ action: "go_back", set: "2027.01.06", sat_id: "sat-aaaaaa" }, v), false);     // the packages have no way back there
  assert.deepEqual(actionsOfSet(set({ part: "server", state: "in_proof", can_promote: false })), []);
  assert.deepEqual(actionsOfSet(set({ part: "server", state: "waiting", can_promote: false })), ["stop"]);
  assert.equal(eventText(event({ sat_id: "server", part: "server", set: "2027.01.05", result: "failed", stage: "test" }), v, EN), "Set 2027.01.05 did not pass the tests, and did not go to the server");
  // the tool for the way back comes first, with the number of the same set
  assert.equal(eventText(event({ stage: "bootstrap" }), v, PT), "Oficina já pode receber o conjunto 2027.01.06: agora sabe voltar atrás");
  assert.equal(eventText(event({ stage: "bootstrap" }), v, EN), "Oficina is ready for set 2027.01.06: it can go back now");
  assert.equal(eventText(event(), v, EN), "Oficina installed set 2027.01.06");       // the real set, and an old event
  // the server went back from the set, and its control program gets its old libraries
  const agentBack = (result, t) => eventText(event({ sat_id: "server", part: "server", stage: "agent_back", trigger: "auto", result }), v, t);
  assert.equal(agentBack("installed", EN), "The control program of the server went back from set 2027.01.06");
  assert.equal(agentBack("installed", PT), "O programa de controle do servidor voltou atrás do conjunto 2027.01.06");
  for (const result of ["failed", "went_back"]) {
    assert.equal(agentBack(result, EN), "The server could not go back from set 2027.01.06");
    assert.equal(agentBack(result, PT), "O servidor não conseguiu voltar atrás do conjunto 2027.01.06");
  }
  // only its control program did not take the new libraries: the image of the set stays
  for (const result of ["failed", "went_back"]) {
    const own = (t) => eventText(event({ sat_id: "server", part: "server", stage: "agent", trigger: "auto", result }), v, t);
    assert.equal(own(EN), "The control program of the server could not take its libraries of set 2027.01.06");
    assert.equal(own(PT), "O programa de controle do servidor não aceitou as bibliotecas do conjunto 2027.01.06");
  }
  const failed = (over) => eventText(event({ sat_id: "server", part: "server", result: "failed", ...over }), v, EN);
  for (const trigger of ["owner", "fault"]) assert.equal(failed({ trigger, stage: "rollback" }), "The server could not go back from set 2027.01.06");
  assert.equal(failed({ stage: "rollback" }), "Set 2027.01.06 did not work on the server");
  assert.equal(eventText(event({ sat_id: "server", part: "server" }), v, PT), "O servidor instalou o conjunto 2027.01.06");
});

test("the test of a set, and the scores that it did not compare", () => {
  const v = house();
  assert.match(testingText(v.testing[0], EN, "en"), /tests the libraries of set 2027\.01\.08 since Jan 08, .*hours/);
  readable(testingText({ set: "2027.01.08" }, PT), "no time");
  const one = verdict({ ...view(), testing: v.testing }, PT);
  assert.deepEqual([one.title, one.waits, one.tone], ["Bibliotecas novas estão em teste", false, "proof"]);
  assert.match(notComparedText(v.sets[1], v, PT), /Varanda/);
  assert.equal(notComparedText(v.sets[0], v, PT), "");
  assert.equal(notComparedText({ not_compared: [] }, v, PT), "");
  assert.equal(notComparedText({ not_compared: ["sat-gone"] }, v, PT), "");
});

test("sets: the newest of each part, what they change in the words of the part", () => {
  const { newest, older } = splitSets(house());
  assert.deepEqual(newest.map((s) => s.number), ["2027.01.07.1", "2027.01.07"]);         // the packages have nothing left to do
  assert.deepEqual(older.map((s) => s.number), ["2027.01.06", "2027.01.05", "2027.01.02"]);
  assert.deepEqual(splitSets(view()).newest.length, 1);
  assert.equal(changesSummary(newest[1], PT), "Muda 2 bibliotecas, 1 com correção de segurança.");
  assert.equal(changesSummary(newest[0], EN), "It changes 4 items, 1 with a security fix.");
  const base = changeText(newest[0].changes[0], PT);
  assert.deepEqual([base.name, /novo/.test(base.version), /1a2b3c4d5e6f/.test(base.version)], ["Base do sistema", false, true]);
  assert.equal(changeText(newest[0].changes[2], PT).version, "4.1 → 4.2, voz");
});

test("a package that is held and in no set gives its reason to the notice of 14 days", () => {
  const held = [{ part: "python", name: "math-lib", version: "2.0", since: NOW, reason: "no_way_back" }];
  const n = (part) => noticeText(notice("held_14_days", { sat_id: null, detail: "math-lib", part }), view({ held }), PT).text;
  assert.match(n("python"), /cópia/);
  assert.doesNotMatch(n("packages"), /cópia/);
});
