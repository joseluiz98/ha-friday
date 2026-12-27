// The System OTA page with a stand-in for the DOM: what each state prints, and what a press sends. A press goes through
// the page's own click listener and only reaches a button that is printed and not disabled.
import test from "node:test";
import assert from "node:assert/strict";
import { NOW, change, doubted, event, failedAlone, house, inProof, noAlpha, notice, second, server, set, stopped, target, view } from "./system-ota-data.mjs";

let Page;
globalThis.HTMLElement = class {
  attachShadow() {
    const on = {};
    this.shadowRoot = {
      innerHTML: "", on, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
      addEventListener: (name, fn) => { on[name] = fn; },
    };
    return this.shadowRoot;
  }
  dispatchEvent(e) { (this.events ??= []).push(e.type); }
};
globalThis.customElements = { define: (_name, cls) => { Page = cls; } };
globalThis.window = { innerWidth: 390 };
const watchers = {};
globalThis.document = {
  visibilityState: "visible", addEventListener: (n, fn) => { watchers[n] = fn; }, removeEventListener: (n) => { delete watchers[n]; },
};
const timers = new Map();
let timerId = 0;
globalThis.setInterval = (fn, ms) => { timers.set(++timerId, { fn, ms }); return timerId; };
globalThis.clearInterval = (id) => timers.delete(id);
await import("../../custom_components/friday/frontend/friday-system-ota.js");

const settle = () => new Promise((r) => setTimeout(r, 5));

async function page(data, { language = "pt-BR", answer = async () => ({ ok: true }) } = {}) {
  const box = { data, answer, sent: [], views: 0 };
  const el = new Page();
  el.clientWidth = 390;
  el.narrow = true;
  el.hass = { dockedSidebar: "docked", language, callWS: async (m) => {
    if (m.type === "friday/system_ota/view") { box.views += 1; if (box.data instanceof Error) throw box.data; return structuredClone(box.data); }
    box.sent.push(m);
    return box.answer(m);
  } };
  await settle();
  const html = () => el.shadowRoot.innerHTML.replace(/<style>[\s\S]*?<\/style>/, "");
  const text = () => html().replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
  const buttons = (what) => [...html().matchAll(/<button\b[^>]*>/g)].map((m) => m[0]).filter((b) => b.includes(`data-do="${what}"`));
  const press = (what, i = 0) => {
    const tag = buttons(what)[i];
    assert.ok(tag, `no button ${what}`);
    if (/\sdisabled/.test(tag)) return;
    const dataset = Object.fromEntries([...tag.matchAll(/data-(\w+)="([^"]*)"/g)].map((m) => [m[1], m[2]]));
    const button = { dataset };
    el.shadowRoot.on.click({ target: { closest: () => button } });
  };
  return { el, box, html, text, buttons, press };
}
const away = (code = "not_connected") => Object.assign(new Error("x"), { code });

test("nothing to do: it says so first, and offers no action", async () => {
  const { text, buttons } = await page(view());
  assert.match(text(), /System OTA\s+Tudo em dia/);
  assert.match(text(), /Nada espera por você/);
  for (const what of ["ask", "run"]) assert.equal(buttons(what).length, 0, what);
});

test("a set in proof shows its hours, once as a rail", async () => {
  const { html, text } = await page(inProof());
  assert.match(text(), /Oficina Em prova, 31 de 48 h/);
  assert.match(text(), /Varanda Espera a prova, 31 de 48 h/);   // stable proves nothing, it waits
  assert.equal(html().match(/class="rail"/g).length, 1);
  assert.equal(html().match(/<i class="on">/g).length, 31);
  const en = await page(inProof(), { language: "en" });
  assert.match(en.text(), /31 of 48 h/);
  assert.doesNotMatch(en.text(), /prova|conjunto|satélite/i);
});

test("no alpha: the reason and Promote", async () => {
  const { text, buttons } = await page(noAlpha());
  assert.match(text(), /nenhum satélite em alpha/i);
  assert.equal(buttons("ask").filter((b) => b.includes('data-action="promote"')).length, 1);
});

test("Promote sends nothing before the confirmation, then says the result", async () => {
  const p = await page(noAlpha());
  p.press("ask");
  assert.deepEqual(p.box.sent, []);
  assert.match(p.text(), /Cancelar/);
  p.press("cancel");
  assert.equal(p.buttons("run").length, 0);
  p.press("ask");
  const views = p.box.views;
  p.press("run");
  await settle();
  assert.deepEqual(p.box.sent, [{ type: "friday/system_ota/action", action: "promote", set: "2027.01.06" }]);
  assert.equal(p.box.views, views + 1);
  assert.match(p.text(), /Conjunto 2027\.01\.06 promovido/);
});

test("Go back asks first, with what it costs", async () => {
  const p = await page(inProof());
  const i = p.buttons("ask").findIndex((b) => b.includes('data-action="go_back"'));
  p.press("ask", i);
  assert.deepEqual(p.box.sent, []);
  assert.match(p.text(), /todos os satélites/);
  assert.match(p.text(), /alguns minutos/);
  p.press("run");
  await settle();
  assert.deepEqual(p.box.sent, [{ type: "friday/system_ota/action", action: "go_back", set: "2027.01.06", sat_id: "sat-aaaaaa" }]);
});

test("Stop tells before the confirmation that later sets stop too", async () => {
  const p = await page(inProof());
  p.press("ask", p.buttons("ask").findIndex((b) => b.includes('data-action="stop"')));
  assert.match(p.text(), /graves/);
  assert.deepEqual(p.box.sent, []);
});

test("a stopped promotion is on top, with its set and Resume", async () => {
  const p = await page(stopped());
  assert.match(p.text(), /System OTA\s+A promoção está parada/);
  assert.match(p.text(), /2027\.01\.05/);
  assert.equal(p.buttons("run").length, 1);
  p.press("run");
  await settle();
  assert.deepEqual(p.box.sent, [{ type: "friday/system_ota/action", action: "resume", set: "2027.01.05" }]);
});

test("a double click sends one action, and the buttons are off while it runs", async () => {
  let done;
  const p = await page(inProof(), { answer: () => new Promise((r) => { done = r; }) });
  p.press("ask");
  const root = p.el.shadowRoot;
  const go = { target: { closest: () => ({ dataset: { do: "run", action: "promote", set: "2027.01.06" } }) } };
  root.on.click(go);
  root.on.click(go);
  assert.equal(p.box.sent.length, 1);
  assert.ok(p.buttons("ask").length > 0);
  for (const b of [...p.buttons("ask"), ...p.buttons("run")]) assert.match(b, /\sdisabled/);
  done({ ok: true });
  await settle();
  assert.doesNotMatch(p.buttons("ask")[0], /\sdisabled/);
});

test("a refused action and a failed one say why", async () => {
  const p = await page(inProof(), { answer: async () => ({ ok: false, error: "stopped" }) });
  p.press("ask");
  p.press("run");
  await settle();
  assert.match(p.text(), /parada/);
  p.box.answer = async () => { throw away("agent_unreachable"); };
  p.press("ask");
  p.press("run");
  await settle();
  assert.match(p.text(), /não respondeu/);
});

test("a question ends when the set no longer has that action", async () => {
  const p = await page(noAlpha());
  p.press("ask");
  p.box.data = view();
  await p.el._load();
  assert.equal(p.buttons("run").length, 0);
  p.box.data = noAlpha();
  await p.el._load();
  assert.equal(p.buttons("run").length, 0);
});

test("data of the server is shown as text", async () => {
  const bad = '<b onclick="x">';
  const p = await page(view({
    targets: [target({ name: bad, room: bad, state: "held", held: [bad], blocked: `removes:${bad}`, health: bad, can_go_back: true, set: bad })],
    sets: [set({ changes: [change(bad, { old: bad, new: bad, security: true, cves: [bad] })], number: bad, state: "in_proof",
      blocked: [{ name: bad, reason: bad }], held: [{ name: bad, version: bad, since: NOW, reason: bad }] })],
    history: [event({ error: bad, set: bad })], audit: { "sat-aaaaaa": { undeclared: [bad], by_hand: [bad], missing: [bad] } },
    notices: [notice("source_error", { detail: bad }), notice("refused", { detail: bad })],
  }));
  assert.doesNotMatch(p.html(), /<b onclick/);
  assert.match(p.html(), /&lt;b onclick=&quot;x&quot;&gt;/);
});

test("the server away: an error at the top, the last data below, no action", async () => {
  const p = await page(inProof());
  p.box.data = away();
  await p.el._load();
  assert.match(p.text(), /System OTA\s+Sem contato com o servidor/);
  assert.match(p.text(), /Oficina/);
  assert.match(p.html(), /role="alert"/);
  for (const b of p.buttons("ask")) assert.match(b, /\sdisabled/);
  p.box.data = inProof();
  p.press("retry");
  await settle();
  assert.doesNotMatch(p.text(), /Sem contato/);
});

test("the server away from the start: the error and no empty lists", async () => {
  const p = await page(away("not_found"));
  assert.match(p.text(), /ainda não tem o System OTA/);
  assert.doesNotMatch(p.text(), /Satélites|Histórico|Tudo em dia/);
});

test("a big first set: security first, the rest behind a button", async () => {
  const many = [...Array(108)].map((_, i) => change(`lib${i}x`));
  const p = await page(view({ sets: [set({ changes: [...many, change("openssl", { security: true })] })] }));
  assert.match(p.text(), /openssl/);
  assert.doesNotMatch(p.text(), /lib7x/);
  assert.match(p.text(), /109/);
  p.press("more");
  assert.match(p.text(), /lib7x/);
});

test("asks when it opens and every 60 s while it is visible", async () => {
  const p = await page(view());
  assert.equal(p.box.views, 1);
  p.el.connectedCallback();
  const { fn, ms } = [...timers.values()].at(-1);
  assert.equal(ms, 60000);
  fn();
  await settle();
  const seen = p.box.views;
  document.visibilityState = "hidden";
  fn();
  await settle();
  assert.equal(p.box.views, seen);
  document.visibilityState = "visible";
  watchers.visibilitychange();
  await settle();
  assert.equal(p.box.views, seen + 1);
  p.el.disconnectedCallback();
  assert.equal(timers.size, 0);
  assert.equal(watchers.visibilitychange, undefined);
});

test("an old answer does not replace a newer one", async () => {
  const p = await page(view());
  const waiting = [];
  p.el._hass.callWS = () => new Promise((r) => waiting.push(r));
  const first = p.el._load();
  const later = p.el._load();
  waiting[1](inProof());
  await later;
  waiting[0](view());
  await first;
  assert.match(p.text(), /31 de 48 h/);
});

test("the history can show one satellite", async () => {
  const p = await page(view({ history: [event(), event({ sat_id: "sat-bbbbbb", result: "went_back", error: "no network" }),
    event({ sat_id: null, result: "closed" })] }));
  assert.match(p.text(), /Varanda voltou atrás/);
  p.press("filter", p.buttons("filter").findIndex((b) => b.includes('data-sat="sat-aaaaaa"')));
  assert.doesNotMatch(p.text(), /Varanda voltou atrás/);
  assert.match(p.text(), /Oficina instalou/);
});

test("the language of the person, also when it changes", async () => {
  const p = await page(view(), { language: "en" });
  assert.match(p.text(), /Everything is up to date/);
  p.el.hass = { ...p.el._hass, language: "pt" };
  assert.match(p.text(), /Tudo em dia/);
});

test("right after Go back the page says that the satellite goes back", async () => {
  const p = await page(inProof());
  p.press("ask", p.buttons("ask").findIndex((b) => b.includes('data-action="go_back"')));
  p.box.data = { ...inProof(), targets: [target({ state: "waiting", reason: "owner" }), second()] };
  p.press("run");
  await settle();
  assert.match(p.text(), /System OTA\s+Oficina vai voltar/);
  assert.match(p.text(), /Oficina Vai voltar/);
  assert.doesNotMatch(p.text(), /vai ser instalada/);
});

test("a second request is drawn under the title with its own button", async () => {
  const none = noAlpha();
  const p = await page({ ...none, sets: [...none.sets, set({ number: "2027.01.01", state: "stopped", stopped_by: "2027.01.01" })] });
  assert.match(p.text(), /System OTA\s+Uma atualização espera por você/);
  assert.match(p.text(), /A promoção está parada/);
  assert.match(p.buttons("run")[0], /data-action="resume" data-set="2027.01.01"/);
  const promotes = (q) => q.buttons("ask").filter((b) => b.includes('data-action="promote"')).length;
  assert.equal(promotes(p), 1);
  // Promote under another title is not repeated in the set either
  assert.equal(promotes(await page({ ...none, targets: [target({ state: "error" }), second({ state: "no_alpha" })] })), 1);
});

test("a satellite without an answer is on the page with the time", async () => {
  const p = await page(view({ targets: [target({ away: true, last_seen: NOW }), second()] }), { language: "en" });
  assert.match(p.text(), /System OTA\s+Oficina gives no answer/);
  assert.match(p.text(), /Oficina No answer/);
  assert.match(p.text(), /No answer since Jan 08/);
  assert.doesNotMatch(p.text(), /Everything is up to date|Nothing waits for you/);
});

test("Go back of a satellite that gives no answer promises nothing before it answers", async () => {
  const p = await page(view({ targets: [target({ away: true, last_seen: NOW, can_go_back: true }), second()] }));
  p.press("ask");
  assert.match(p.text(), /quando voltar a responder/);
  assert.match(p.text(), /alguns minutos/);
  assert.match(p.text(), /todos os satélites/);
  p.press("run");
  await settle();
  assert.match(p.text(), /Oficina volta ao conjunto anterior quando voltar a responder/);
  assert.doesNotMatch(p.text(), /assim que ninguém/);
});

test("a failed set that nobody can prove: a sentence in the set, one Promote, and a question that says FAILED", async () => {
  const p = await page(failedAlone());
  assert.match(p.text(), /Conjunto mais novo.*2027\.01\.06.*ninguém mais pode prov/i);
  const promotes = p.buttons("ask").filter((b) => b.includes('data-action="promote"'));
  assert.equal(promotes.length, 1);
  assert.match(promotes[0], /class="ghost"/);        // it is not urgent
  const noted = await page({ ...failedAlone(), notices: [notice("search_stuck")] });
  assert.match(noted.buttons("ask").find((b) => b.includes('data-action="promote"')), /class="ghost"/);
  p.press("ask");
  assert.match(p.text(), /FALHOU/);
  assert.deepEqual(p.box.sent, []);
  p.press("run");
  await settle();
  assert.deepEqual(p.box.sent, [{ type: "friday/system_ota/action", action: "promote", set: "2027.01.06" }]);
});

test("a package without a way back is in its set with its own sentence, and is no failure", async () => {
  const p = await page(view({ sets: [set({ state: "held", can_promote: true,
    held: [{ name: "libdemo1", version: null, since: NOW, reason: "no_way_back" }] })] }));
  assert.match(p.text(), /libdemo1 espera desde/);
  assert.doesNotMatch(p.text(), /null|no_way_back|Mensagem do sistema|libdemo1[^.]*falhou/);
});

test("a proven set that a gone satellite holds: a sentence in the set, one quiet Promote, its own question", async () => {
  const p = await page(doubted());
  assert.match(p.text(), /Conjunto mais novo.*2027\.01\.06.*passou na prova/i);
  const promotes = p.buttons("ask").filter((b) => b.includes('data-action="promote"'));
  assert.equal(promotes.length, 1);
  assert.match(promotes[0], /class="ghost"/);
  p.press("ask");
  assert.match(p.text(), /FALHOU/);
  assert.deepEqual(p.box.sent, []);
});

test("the package of an error in the history is text", async () => {
  const p = await page(view({ history: [event({ result: "refused", stage: "back", error: "cannot repack <b>x</b>" })],
    notices: [notice("refused", { detail: "cannot repack <b>x</b>" })] }));
  assert.match(p.text(), /cópia de &lt;b&gt;x/);
  assert.doesNotMatch(p.html(), /<b>x/);
});

// Until this page knows the server, it is one more line in the list: no error, and its own button.
for (const language of ["en", "pt-BR"]) {
  for (const over of [{ reason: "heavy_idle", state: "waiting" }, { reason: "container not healthy", state: "waiting" },
    { state: "held", held: ["Debian", "codec"] }, { state: "error", health: "not answering" }, { state: "current", health: "", set: null }]) {
    test(`the server is a target: ${over.state} ${over.reason ?? ""} (${language})`, async () => {
      const server = target({ sat_id: "server", name: "server", room: null, can_go_back: true, reason: null, last_seen: NOW, away: false, ...over,
        parts: [{ part: "server", set: "2027.01.06", state: over.state, proof: null, held: [], can_go_back: true, reason: null, blocked: null }] });
      const data = view({ targets: [target(), server], behind: [], testing: [],
        sets: [set({ part: "server", changes: [change("debian:trixie", { old: "", new: "1a2b3c4d5e6f", where: "image" }), change("codec", { where: "gateway" })] })],
        notices: [{ kind: "part_off", sat_id: null, detail: "KeyError", since: NOW, part: "server" }] });
      const { html, buttons, press, box } = await page(data, { language });
      assert.ok(!/undefined|\[object|NaN/.test(html()), html().match(/.{60}(undefined|\[object|NaN).{20}/)?.[0]);
      assert.equal(server.set ? 1 : 0, buttons("ask").filter((b) => b.includes('data-sat="server"')).length);
      if (!server.set) return;
      press("ask", buttons("ask").findIndex((b) => b.includes('data-sat="server"')));
      await settle();
      press("run");
      await settle();
      assert.deepEqual(box.sent, [{ type: "friday/system_ota/action", action: "go_back", set: "2027.01.06", sat_id: "server" }]);
    });
  }
}

for (const language of ["en", "pt-BR"]) {
  test(`a house with all parts: nothing is missing, and each way back is of its part (${language})`, async () => {
    const p = await page(house(), { language });
    assert.ok(!/undefined|\[object|NaN|null/.test(p.html()));
    assert.doesNotMatch(p.text(), /\w+_\w+/);                      // no raw key
    assert.equal(p.html().match(/class="part"/g).length, 4);        // two satellites, two parts
    const part = language === "en" ? "Python libraries" : "Bibliotecas Python";
    assert.ok(p.html().match(/<section>[\s\S]*?<\/section>/g).filter((s) => s.includes(part)).length >= 3);    // rows, sets, history
    assert.deepEqual(p.buttons("ask").filter((b) => b.includes("go_back")).map((b) => /data-set="([^"]+)" data-sat="([^"]+)"/.exec(b).slice(1)),
      [["2027.01.07", "sat-aaaaaa"], ["2027.01.02", "sat-bbbbbb"], ["2027.01.07.1", "server"]]);
    p.press("ask", p.buttons("ask").findIndex((b) => b.includes('data-set="2027.01.07" data-sat')));
    assert.equal(p.html().match(/class="ask"/g).length, 1);         // the question opens in the place of its own button
    p.press("run");
    await settle();
    assert.deepEqual(p.box.sent, [{ type: "friday/system_ota/action", action: "go_back", set: "2027.01.07", sat_id: "sat-aaaaaa" }]);
  });
}

test("two proofs have two rails, each with its name", async () => {
  const v = house();
  v.targets.splice(1, 1);
  const { html, text } = await page({ ...v, notices: [] });
  assert.equal(html().match(/class="rail"/g).length, 2);
  assert.match(text(), /Bibliotecas Python, Oficina 20 de 48 h/);
  assert.match(text(), /Servidor 9 de 24 h/);
});

test("new data keep the place on the page", async () => {
  const p = await page(house());
  p.el.scrollTop = 900;
  p.box.data = { ...house(), testing: [] };
  await p.el._load();
  assert.doesNotMatch(p.text(), /testa as bibliotecas do conjunto/);
  assert.equal(p.el.scrollTop, 900);
});

test("a library that failed the tests is in no set, and the page still says why", async () => {
  const held = [{ part: "python", name: "math-lib", version: "2.0", since: NOW, reason: "program tests" }];
  for (const sets of [house().sets, []]) {          // also when the first set of all failed
    const { text, html } = await page({ ...house(), sets, held });
    assert.match(text(), /math-lib 2\.0 está retido desde .* não passou nos testes, e ninguém recebeu/);
    assert.match(html(), /data-key="held"/);
  }
  assert.doesNotMatch((await page(house())).html(), /data-key="held"/);
});

test("a sentence as the error of the server is quoted whole and as text, in its notice and in its row", async () => {
  const detail = "lanes/server/sets cannot be read: <b>NotADirectoryError</b>";
  const v = house();
  v.targets[2] = server({ state: "error", blocked: detail });
  v.notices = [notice("part_off", { sat_id: null, part: "server", detail })];
  const { html } = await page(v);
  assert.equal(html().match(/“lanes\/server\/sets cannot be read: &lt;b&gt;NotADirectoryError&lt;\/b&gt;”/g).length, 2);
  assert.doesNotMatch(html(), /<b>NotADirectoryError/);
});
