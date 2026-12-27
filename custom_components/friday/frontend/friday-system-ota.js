import {
  TEXTS, actionMessage, actionsOfSet, askText, behindText, changeText, changesSummary, channelText, dateText, errorText, eventText, faultText,
  heldPackageText, isServer, leftOutText, list, notComparedText, noticesOf, ownRisk, partText, placeOf, proofCells, proofText, resultText,
  satelliteText, setStateText, showAllText, splitChanges, splitSets, stillOffered, testingText, verdict,
} from "./system-ota-format.js";
import { translator } from "./i18n.js";
import { isCompact, showMenuButton } from "./labels-format.js";

// "System OTA": admin-only page of the F.R.I.D.A.Y. integration. It shows and controls the automatic updates of the
// system packages and Python libraries of the satellites, and of the server. The server has the rules; the page shows its
// view and sends four actions.
//
// Design, in 5 lines:
// 1. The first thing is one plain sentence: is all current, and does something wait for you. Its button is right there.
// 2. The one memorable thing is the proof rail: a cell for each healthy hour (48, or 24), filled as the hours pass. Each
//    part in proof has its own rail.
// 3. All the rest is quiet: satellites, set and history are rows on plain surfaces, in the order in which a person asks.
// 4. A question opens in the place of its button and tells the price first; the answer stays at the bottom, in reach.
// 5. Only Home Assistant theme variables, the system font and inline SVG; a state has a shape and a word, not only a colour.
const CSS = `
  :host {
    --so-accent: var(--primary-color);
    --so-on-accent: var(--text-primary-color, #fff);
    --so-surface: var(--card-background-color, var(--primary-background-color));
    --so-line: var(--divider-color, rgba(127,127,127,.3));
    --so-muted: var(--secondary-text-color);
    --so-tint: color-mix(in srgb, var(--primary-color) 13%, transparent);
    --so-ok: var(--success-color, #43a047);
    --so-you: var(--warning-color, #ffa600);
    --so-bad: var(--error-color, #db4437);
    display: block; height: 100%; min-height: 0; box-sizing: border-box; overflow: auto;
    background: var(--primary-background-color); color: var(--primary-text-color);
    font-size: 15px; line-height: 1.45; overflow-wrap: anywhere;
  }
  *, *::before, *::after { box-sizing: border-box; }
  button { font: inherit; color: inherit; cursor: pointer; -webkit-tap-highlight-color: transparent; }
  button:disabled { opacity: .45; cursor: default; }
  button:focus-visible, summary:focus-visible { outline: 2px solid var(--so-accent); outline-offset: 2px; }
  h1, h2, h3, p, ul { margin: 0; padding: 0; }
  ul { list-style: none; }
  svg { display: block; flex: none; }

  .top { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 12px; min-height: 56px; padding: 6px 16px;
         background: var(--so-surface); border-bottom: 1px solid var(--so-line); }
  .top h1 { font-size: 20px; font-weight: 600; letter-spacing: -.01em; }
  .iconbtn { width: 44px; height: 44px; flex: none; border: 0; border-radius: 50%; background: none; display: grid; place-items: center; }
  .iconbtn:hover { background: var(--so-tint); }
  .cta, .ghost { min-height: 44px; padding: 0 20px; border-radius: 22px; }
  .cta { border: 0; background: var(--so-accent); color: var(--so-on-accent); font-weight: 600; }
  .ghost { border: 1px solid var(--so-line); background: none; }
  .ghost:hover:not(:disabled) { background: var(--so-tint); }
  .link { min-height: 44px; padding: 0; border: 0; background: none; color: var(--so-accent); font-weight: 600; text-align: left; }
  .btns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }

  .page { max-width: 1120px; margin: 0 auto; padding: 0 20px 32px; }
  .cols { display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 6fr); gap: 0 40px; align-items: start; }

  /* ---- the verdict ---- */
  .verdict { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 0 16px; padding: 28px 0 24px; }
  .verdict > svg { margin-top: 1px; }
  .verdict h2 { font-size: 28px; font-weight: 600; line-height: 1.2; letter-spacing: -.02em; text-wrap: balance; }
  .verdict p { max-width: 62ch; margin-top: 6px; }
  .verdict .also { margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--so-line); }
  .proof { margin-top: 18px; max-width: 620px; }
  .rail { display: flex; gap: 2px; height: 26px; }
  .rail i { flex: 1; min-width: 1px; border-radius: 2px; background: color-mix(in srgb, var(--primary-text-color) 14%, transparent); }
  .rail i.on { background: var(--so-accent); }
  .proof b { display: block; margin-top: 8px; font-size: 17px; font-variant-numeric: tabular-nums; }
  .proof .hours { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 0 12px; margin: 6px 0 14px; }
  .proof .hours b { margin: 0; font-size: 15px; }
  .small { color: var(--so-muted); font-size: 13px; }

  /* tones: the shape of the mark says the same as its colour */
  [data-tone=ok] { --tone: var(--so-ok); }
  [data-tone=proof] { --tone: var(--so-accent); }
  [data-tone=you], [data-tone=stopped] { --tone: var(--so-you); }
  [data-tone=error] { --tone: var(--so-bad); }
  [data-tone=held], [data-tone=idle] { --tone: var(--so-muted); }
  [data-tone] > svg { color: var(--tone); }

  /* ---- sections and rows ---- */
  section { margin-bottom: 28px; }
  section > h2 { margin-bottom: 8px; font-size: 17px; font-weight: 600; }
  .sheet { background: var(--so-surface); border: 1px solid var(--so-line); border-radius: 12px; }
  .sheet > * + * { border-top: 1px solid var(--so-line); }
  .row { display: grid; grid-template-columns: 24px minmax(0, 1fr); gap: 0 12px; padding: 14px 16px; }
  .head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 12px; }
  .head h3 { margin-right: auto; font-size: 16px; font-weight: 600; }
  .row p, .set p { margin-top: 2px; }
  .state { font-weight: 600; font-size: 14px; font-variant-numeric: tabular-nums; }
  .part { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--so-line); }
  .part h4 { margin: 0 auto 0 0; font-size: 15px; font-weight: 600; }
  .part .state { display: inline-flex; align-items: baseline; gap: 6px; }
  .part .state svg { align-self: center; color: var(--tone); }
  .ask { margin-top: 14px; padding: 14px 16px; border: 2px solid var(--so-you); border-radius: 12px; background: var(--so-surface); outline: 0; }

  /* ---- a set ---- */
  .set { padding: 16px; }
  .set .number { font-size: 20px; font-variant-numeric: tabular-nums; }
  .set .extra { margin-top: 10px; }
  .pk { margin-top: 12px; border-top: 1px solid var(--so-line); }
  .pk li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0 12px; align-items: center; padding: 8px 0;
           border-bottom: 1px solid var(--so-line); }
  .pk li:last-child { border-bottom: 0; }
  .pk b { font-weight: 600; }
  .pk .ver { grid-column: 1 / -1; color: var(--so-muted); font-size: 13px; font-variant-numeric: tabular-nums; }
  .sec { display: inline-flex; align-items: center; gap: 4px; font-size: 13px; font-weight: 600; }
  .sec svg { color: var(--so-ok); }
  .set > .small + p { margin-top: 2px; }
  summary { min-height: 48px; padding: 12px 16px; cursor: pointer; }
  summary::marker { color: var(--so-muted); }
  summary .state { float: right; font-weight: 400; color: var(--so-muted); font-size: 13px; line-height: 1.65; }
  summary .of { padding-left: 8px; }

  /* ---- history ---- */
  .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
  .chip { min-height: 40px; padding: 0 16px; border: 1px solid var(--so-line); border-radius: 20px; background: none; }
  .chip[aria-pressed=true] { background: var(--so-tint); border-color: var(--so-accent); font-weight: 600; }
  .log li { display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 0 12px; padding: 10px 16px; }
  .log .when { color: var(--so-muted); font-size: 13px; line-height: 1.7; font-variant-numeric: tabular-nums; }
  .log .when span { display: block; line-height: 1.35; }

  /* ---- the answer to an action: always in sight ---- */
  .note { position: sticky; bottom: 0; z-index: 2; background: var(--so-surface); border-top: 1px solid var(--so-line);
          padding: 8px 20px calc(8px + env(safe-area-inset-bottom, 0px)); }
  .note > div { display: flex; align-items: center; gap: 12px; max-width: 1080px; min-height: 44px; margin: 0 auto; }
  .note p { flex: 1; }
  .note .link { flex: none; }

  /* ---- one column (phone in portrait is the first target) ---- */
  .compact .top { padding: 6px 12px; }
  .compact .page { padding: 0 16px 24px; }
  .compact .cols { grid-template-columns: minmax(0, 1fr); }
  .compact .verdict { padding: 22px 0; gap: 0 12px; }
  .compact .verdict h2 { font-size: 25px; }
  .compact .proof, .compact .verdict .btns, .compact .verdict .ask, .compact .verdict .also { grid-column: 1 / -1; }
  .compact summary .long { float: none; display: block; padding-left: 17px; }
  .compact .log li { grid-template-columns: minmax(0, 1fr); }
  .compact .log .when { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 12px; }
  .compact .note { padding-left: 16px; padding-right: 16px; }
`;

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const svg = (size, body) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"
  fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
const RING = '<circle cx="12" cy="12" r="9"/>';
const MARK = {
  ok: `${RING}<path d="m8 12.3 2.8 2.7L16 9.5"/>`,
  proof: `${RING}<path d="M12 7v5l3.2 2"/>`,
  you: `${RING}<path d="M12 7.5v5.5M12 16.4v.1"/>`,
  stopped: `${RING}<path d="M10 9v6M14 9v6"/>`,
  error: '<path d="M12 3.5 2.8 19.5h18.4zM12 10v4.2M12 16.9v.1"/>',
  held: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  idle: `${RING}<path d="M8.5 12h7"/>`,
};
const SHIELD = '<path d="M12 3.5 5 6v5.5c0 4.3 2.9 7.3 7 9 4.1-1.7 7-4.700 7-9V6z"/>';
const MENU = '<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg>';
const mark = (tone, size) => svg(size, MARK[tone] ?? MARK.idle);

const REFRESH_MS = 60000;
const HISTORY_SHORT = 8;

class FridaySystemOta extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._narrow = false;
    this._compact = false;
    this._view = null;        // the last answer of the server; it stays when the server is away
    this._viewAt = 0;
    this._error = null;       // why the last view did not come
    this._ask = null;         // {action, set, sat_id, at}: the open question; `at` = the place of its button
    this._busy = false;
    this._note = null;        // {text(t), bad}: the answer to the last action
    this._open = new Set();   // what the person opened: "older:<set>", "audit:<sat>:<kind>", "more:<set>", "history"
    this._filter = "";
    this._loads = 0;
    this._inited = false;
    // every visible text: the language of the person who looks at the page, read at each draw
    this._t = (key, vars) => translator(TEXTS, this._hass?.language)(key, vars);
    this._onVisible = () => { if (document.visibilityState === "visible") this._load(); };
    const root = this.attachShadow({ mode: "open" });
    // one listener for all: a draw replaces the buttons, not this
    root.addEventListener("click", (e) => { const b = e.target.closest("[data-do]"); if (b) this._press(b.dataset); });
    root.addEventListener("toggle", (e) => this._toggled(e.target.dataset?.key, e.target.open), true);
  }

  set hass(hass) {
    const before = this._hass?.language;
    this._hass = hass;
    if (this._inited) {
      if (hass.language !== before) this._render();
      return;
    }
    this._inited = true;
    this._measure();
    this._render();
    this._load();
  }
  get hass() { return this._hass; }

  set narrow(v) { this._narrow = !!v; if (this._inited) { this._measure(); this._render(); } }
  get narrow() { return this._narrow; }
  set panel(_) {}
  set route(_) {}

  connectedCallback() {
    this._timer = setInterval(this._onVisible, REFRESH_MS);
    document.addEventListener("visibilitychange", this._onVisible);
    if (typeof ResizeObserver === "undefined") return;
    this._ro = new ResizeObserver(() => {
      const before = this._compact;
      this._measure();
      if (this._inited && before !== this._compact) this._render();
    });
    this._ro.observe(this);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    document.removeEventListener("visibilitychange", this._onVisible);
    this._ro?.disconnect();
  }

  _measure() { this._compact = isCompact(this.clientWidth || window.innerWidth, this._narrow); }

  // ---- data ----
  async _load() {
    if (!this._hass) return;
    const mine = ++this._loads;
    let view = null;
    let error = null;
    try {
      view = await this._hass.callWS({ type: "friday/system_ota/view" });
    } catch (err) {
      error = err; // translated when drawn, so a language change applies
    }
    if (mine !== this._loads) return; // a later question was asked meanwhile
    const same = !error && !this._error && JSON.stringify(view) === JSON.stringify(this._view);
    this._error = error;
    if (view) {
      this._view = view;
      this._viewAt = Date.now() / 1000;
    }
    if (this._ask && !stillOffered(this._ask, this._view)) this._ask = null;
    if (!same) this._render(); // an unchanged page keeps the selection and the focus of the person
  }

  async _run(action) {
    if (this._busy) return;
    this._busy = true;
    this._ask = null;
    this._note = { text: (t) => t("sending") };
    this._render();
    const view = this._view;
    try {
      const result = await this._hass.callWS(actionMessage(action));
      this._note = { text: (t) => resultText(result, action, view, t), bad: !result?.ok };
    } catch (err) {
      this._note = { text: (t) => errorText(err, t), bad: true };
    }
    await this._load(); // the buttons stay off until the page shows what the action changed
    this._busy = false;
    this._render();
  }

  // ---- presses ----
  _press(d) {
    const action = { action: d.action, set: d.set, ...(d.sat ? { sat_id: d.sat } : {}) };
    if (d.do === "menu") this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    if (d.do === "run") this._run(action);
    if (d.do === "retry") this._load();
    if (d.do === "ask" && !this._busy) { this._ask = { ...action, at: d.at }; this._render((el) => el.matches(".ask")); }
    if (d.do === "cancel") { const at = this._ask?.at; this._ask = null; this._render((el) => el.dataset.do === "ask" && el.dataset.at === at); }
    if (d.do === "close") { this._note = null; this._render(); }
    if (d.do === "filter") { this._filter = d.sat ?? ""; this._render((el) => el.dataset.do === "filter" && el.dataset.sat === this._filter); }
    if (d.do === "more") { this._toggled(d.key, !this._open.has(d.key)); this._render((el) => el.dataset.key === d.key); }
  }

  _toggled(key, open) {
    if (key) this._open[open ? "add" : "delete"](key);
  }

  // ---- pieces ----
  _button(kind, cls, { action, set, sat_id }, at) {
    const off = this._busy || this._error ? " disabled" : "";
    return `<button class="${cls}" data-do="${kind}" data-action="${esc(action)}" data-set="${esc(set)}"${sat_id
      ? ` data-sat="${esc(sat_id)}"` : ""} data-at="${esc(at)}"${off}>${esc(this._t(`do.${action}`))}</button>`;
  }

  // The buttons of one place, or the open question of one of them. Resume needs no question: it only undoes a stop.
  _actions(actions, at, cls = "ghost") {
    if (!actions.length) return "";
    const ask = this._ask?.at.startsWith(`${at}/`) ? this._ask : null;
    if (ask) {
      return `<div class="ask" role="group" tabindex="-1"><p>${esc(askText(ask, this._view, this._t))}</p>
        <div class="btns">${this._button("run", "cta", ask, at)}<button class="ghost" data-do="cancel">${esc(this._t("cancel"))}</button></div></div>`;
    }
    return `<div class="btns">${actions.map((a) =>
      this._button(a.action === "resume" ? "run" : "ask", cls, a, `${at}/${a.action}`)).join("")}</div>`;
  }

  _verdictHtml(v) {
    const t = this._t;
    if (this._error) {
      const when = this._view ? t("verdict.away.body", { when: dateText(this._viewAt, this._hass?.language) }) : "";
      return `<div class="verdict" data-tone="error" role="alert">${mark("error", 32)}<div><h2>${esc(t(this._view ? "verdict.away" : "verdict.failed"))}</h2>
        <p>${esc(errorText(this._error, t))} ${esc(when)}</p></div>
        <div class="btns" style="grid-column: 2"><button class="ghost" data-do="retry">${esc(t("retry"))}</button></div></div>`;
    }
    const rail = (proof) => `<div class="rail" aria-hidden="true">${proofCells(proof).map((on) => (on ? '<i class="on"></i>' : "<i></i>")).join("")}</div>`;
    const [first] = v.proofs;
    const proof = !first ? "" : first.label
      ? `<div class="proof">${v.proofs.map((p) => `${rail(p.proof)}<div class="hours"><span>${esc(p.label)}</span><b>${esc(proofText(p.proof, t))}</b></div>`).join("")}</div>`
      : `<div class="proof">${rail(first.proof)}<b>${esc(proofText(first.proof, t))}</b><span class="small">${esc(t(isServer(first.unit)
        ? "proof_left.server" : "proof_left"))}</span></div>`;
    // Promote of a set that failed is a choice, not what the page recommends
    const risky = list(this._view.sets).some((s) => s.number === v.action?.set && ownRisk(s));
    const more = v.more.map((m, i) => `<div class="also"><b>${esc(m.title)}</b><p>${esc(m.body)}</p>${m.action
      ? this._actions([m.action], `also${i}`) : ""}</div>`).join("");
    return `<div class="verdict" data-tone="${v.tone}">${mark(v.tone, 32)}<div><h2>${esc(v.title)}</h2><p>${esc(v.body)}</p></div>
      <div style="grid-column: ${this._compact ? "1 / -1" : "2"}">${proof}${v.action ? this._actions([v.action], "top", risky ? "ghost" : "cta") : ""}${more}</div></div>`;
  }

  _noticesHtml() {
    const t = this._t;
    const items = noticesOf(this._view, t, this._hass?.language);
    if (!items.length) return "";
    return `<section><h2>${esc(t("notices"))}</h2><ul class="sheet">${items.map((n) => `<li class="row" data-tone="${n.needsYou ? "you" : "idle"}">
      ${mark(n.needsYou ? "you" : "idle", 24)}<div><p>${esc(n.text)}</p>${n.detail ? `<p>${esc(n.detail)}</p>` : ""}<p>${n.needsYou ? `<b>${esc(n.what)}</b>` : esc(n.what)}</p>
      ${n.since ? `<p class="small">${esc(t("since", { when: n.since }))}</p>` : ""}</div></li>`).join("")}</ul></section>`;
  }

  _satelliteHtml(s) {
    const t = this._t;
    const { tone, word, lines, parts } = satelliteText(s, this._view, t, this._hass?.language);
    const place = placeOf(s.sat_id, this._view, t);
    const server = isServer(s);
    const device = s.name && s.name !== place && s.name !== s.sat_id ? `${s.name}, ` : "";
    // what a part has, why it waits, and its own way back
    const body = (p, at) => `<p>${esc(p.set ? t("has_set", { set: p.set }) : t(server ? "has_no_set.server" : "has_no_set"))}</p>${this._linesHtml(p.lines)}
      ${p.can_go_back && p.set ? this._actions([{ action: "go_back", set: p.set, sat_id: s.sat_id }], at) : ""}`;
    return `<li class="row" data-tone="${tone}">${mark(tone, 24)}<div><div class="head"><h3>${esc(place)}</h3>${word ? `<span class="state">${esc(word)}</span>` : ""}</div>
      ${server ? "" : `<p class="small">${esc(device)}${esc(channelText(s.channel, t))}</p>`}
      ${parts.length ? this._linesHtml(lines) + parts.map((p) => `<div class="part" data-tone="${p.tone}"><div class="head"><h4>${esc(partText(p.part, t))}</h4>${p.word
        ? `<span class="state">${mark(p.tone, 16)}${esc(p.word)}</span>` : ""}</div>${body(p, `sat:${s.sat_id}:${p.part}`)}</div>`).join("")
        : body({ ...s, lines }, `sat:${s.sat_id}`)}</div></li>`;
  }

  _linesHtml(lines) {
    return lines.map((l) => `<p>${l.strong ? `<b>${esc(l.text)}</b>` : esc(l.text)}</p>`).join("");
  }

  _changeHtml(c) {
    const t = this._t;
    const flaws = list(c.cves).length;
    const { name, version } = changeText(c, t);
    return `<li><b>${esc(name)}</b>${c.security ? `<span class="sec">${svg(16, SHIELD)}${esc(t("security"))}</span>` : "<span></span>"}
      <span class="ver">${esc(version)}${flaws
        ? `, <span title="${esc(list(c.cves).join(" "))}">${esc(t(flaws === 1 ? "fixes_one" : "fixes_many", { n: flaws }))}</span>` : ""}</span></li>`;
  }

  _setBodyHtml(s, skip) {
    const t = this._t;
    const language = this._hass?.language;
    const { first, rest } = splitChanges(s.changes);
    const key = `more:${s.number}`;
    const open = this._open.has(key);
    const extra = [
      ...(s.severe ? [`<b>${esc(t("severe"))}</b>`] : []),
      ...(ownRisk(s) ? [esc(t(ownRisk(s)))] : []),
      ...[notComparedText(s, this._view, t)].filter(Boolean).map(esc),
      ...list(s.held).map((h) => esc(heldPackageText(h, t, language, s.part))),
      ...list(s.blocked).map((b) => esc(leftOutText(b, s.part, t))),
    ];
    const actions = actionsOfSet(s).filter((a) => a !== skip).map((action) => ({ action, set: s.number }));
    const closed = dateText(s.closed_at, language);
    return `${closed ? `<p class="small">${esc(t("closed_at", { when: closed }))}</p>` : ""}<p>${esc(changesSummary(s, t))}</p>
      ${extra.map((x) => `<p class="extra">${x}</p>`).join("")}${this._actions(actions, `set:${s.number}`)}
      ${first.length ? `<ul class="pk">${[...first, ...(open ? rest : [])].map((c) => this._changeHtml(c)).join("")}</ul>` : ""}
      ${rest.length ? `<button class="link" data-do="more" data-key="${esc(key)}" aria-expanded="${open}">${esc(open ? t("show_less")
        : showAllText(first.length + rest.length, s.part, t))}</button>` : ""}`;
  }

  _setsHtml(v) {
    const t = this._t;
    const { newest, older } = splitSets(this._view);
    const tests = list(this._view.testing).map((one) => `<div class="row" data-tone="proof">${mark("proof", 24)}<p>${esc(testingText(one, t, this._hass?.language))}</p></div>`).join("");
    // a library that fails its tests gets into no set, so its reason has a place of its own
    const alone = list(this._view.held);
    const held = alone.length ? this._detailsHtml("held", `${esc(t("held_alone"))} <span class="state">${alone.length}</span>`,
      `<ul class="set" style="padding-top: 0">${alone.map((h) => `<li class="extra">${esc(heldPackageText(h, t, this._hass?.language, h.part))}</li>`).join("")}</ul>`) : "";
    if (!newest.length) return `<section><h2>${esc(t("newest"))}</h2><div class="sheet">${tests || `<div class="set"><b>${esc(t("no_sets"))}</b><p>${esc(t("no_sets_body"))}</p></div>`}${held}</div></section>`;
    // a button that is at the top is not repeated here
    const skip = (s) => [v, ...v.more].find((m) => m.action?.set === s.number)?.action.action;
    const of = (s) => (s.part ? esc(partText(s.part, t)) : "");
    return `<section><h2>${esc(t(newest.length > 1 ? "newest_many" : "newest"))}</h2><div class="sheet">${tests}${held}${newest.map((s) => `<div class="set"><div class="head"><h3 class="number">${esc(s.number)}</h3>
        <span class="state">${esc(setStateText(s, t))}</span></div>${s.part ? `<p><b>${of(s)}</b></p>` : ""}${this._setBodyHtml(s, skip(s))}</div>`).join("")}</div></section>
      ${older.length ? `<section><h2>${esc(t("older"))}</h2><div class="sheet">${older.map((s) => this._detailsHtml(`older:${s.number}`,
        `${esc(s.number)}${s.part ? `<span class="small of">${of(s)}</span>` : ""} <span class="state long">${esc(setStateText(s, t))}</span>`,
        `<div class="set" style="padding-top: 0">${this._setBodyHtml(s, skip(s))}</div>`)).join("")}</div></section>` : ""}`;
  }

  _detailsHtml(key, title, body) {
    return `<details data-key="${esc(key)}"${this._open.has(key) ? " open" : ""}><summary>${title}</summary>${body}</details>`;
  }

  _historyHtml() {
    const t = this._t;
    const all = list(this._view.history);
    const sats = list(this._view.targets);
    const chip = (id, name) => `<button class="chip" data-do="filter" data-sat="${esc(id)}" aria-pressed="${this._filter === id}">${esc(name)}</button>`;
    const chips = sats.length > 1 ? `<div class="chips" role="group" aria-label="${esc(t("filter"))}">${chip("", t("all"))}${sats.map((s) =>
      chip(s.sat_id, placeOf(s.sat_id, this._view, t))).join("")}</div>` : "";
    const events = this._filter ? all.filter((e) => e.sat_id === this._filter) : all;
    const shown = this._open.has("history") ? events : events.slice(0, HISTORY_SHORT);
    const parts = new Set(all.map((e) => e.part)).size > 1;     // with one part its name says nothing
    const rows = shown.map((e) => `<li><div class="when"><time>${esc(dateText(e.at, this._hass?.language))}</time>${parts
      ? `<span>${esc(partText(e.part, t))}</span>` : ""}</div><div>${esc(eventText(e, this._view, t))}
      ${e.error ? `<p class="small">${esc(faultText(e.error, t))}</p>` : ""}</div></li>`).join("");
    return `<section><h2>${esc(t("history"))}</h2>${chips}<ul class="sheet log">${rows || `<li>${esc(t("no_history"))}</li>`}</ul>
      ${events.length > shown.length ? `<button class="link" data-do="more" data-key="history">${esc(t("show_older"))}</button>` : ""}</section>`;
  }

  _auditHtml() {
    const t = this._t;
    const parts = Object.entries(this._view.audit ?? {}).flatMap(([satId, found]) => ["missing", "undeclared", "by_hand"]
      .filter((kind) => list(found?.[kind]).length).map((kind) => this._detailsHtml(`audit:${satId}:${kind}`,
        `${esc(placeOf(satId, this._view, t))}: ${esc(t(`audit.${kind}`))} <span class="state">${list(found[kind]).length}</span>`,
        `<div class="set" style="padding-top: 0"><p>${esc(t(`audit.${kind}.body`))}</p><p class="small">${esc(list(found[kind]).join(", "))}</p></div>`)));
    const behind = list(this._view.behind);
    if (behind.length) {
      parts.push(this._detailsHtml("behind", `${esc(t("behind"))} <span class="state">${behind.length}</span>`,
        `<ul class="set" style="padding-top: 0">${behind.map((b) => `<li class="extra">${esc(behindText(b, t))}</li>`).join("")}</ul>`));
    }
    if (!parts.length) return "";
    return `<section><h2>${esc(t("audit"))}</h2><p class="small" style="margin-bottom: 8px">${esc(t("audit_body"))}</p><div class="sheet">${parts.join("")}</div></section>`;
  }

  // ---- the page ----
  _bodyHtml() {
    const t = this._t;
    if (!this._view) return this._error ? this._verdictHtml() : `<p class="small" style="padding: 28px 0" role="status">${esc(t("loading"))}</p>`;
    const v = verdict(this._view, t, this._hass?.language);
    const sats = list(this._view.targets);
    const satellites = sats.length ? `<section><h2>${esc(t(sats.some(isServer) ? "satellites_server" : "satellites"))}</h2><ul class="sheet">${sats.map((s) => this._satelliteHtml(s)).join("")}</ul></section>` : "";
    const left = this._noticesHtml() + satellites;
    return `${this._verdictHtml(v)}<div class="cols">${this._compact
      ? `<div>${left}${this._setsHtml(v)}${this._historyHtml()}${this._auditHtml()}</div>`
      : `<div>${left}${this._historyHtml()}${this._auditHtml()}</div><div>${this._setsHtml(v)}</div>`}</div>`;
  }

  // Draws all again and keeps the place on the page. `focus(el)` = the element that gets the keyboard focus after a press.
  _render(focus) {
    const root = this.shadowRoot;
    const t = this._t;
    const scroll = this.scrollTop;
    const menu = showMenuButton(this._narrow, this._hass?.dockedSidebar)
      ? `<button class="iconbtn" data-do="menu" aria-label="${esc(t("menu"))}">${MENU}</button>` : "";
    const note = this._note ? `<div class="note" role="status"><div${this._note.bad ? ' data-tone="error"' : ""}>${this._note.bad ? mark("error", 24) : ""}
      <p>${esc(this._note.text(t))}</p>${this._busy ? "" : `<button class="link" data-do="close">${esc(t("close"))}</button>`}</div></div>` : "";
    root.innerHTML = `<style>${CSS}</style><div class="${this._compact ? "compact" : ""}"><div class="top">${menu}<h1>${esc(t("title"))}</h1></div>
      <main class="page">${this._bodyHtml()}</main>${note}</div>`;
    this.scrollTop = scroll;
    const el = focus && [...root.querySelectorAll("[data-do], [data-key], .ask")].find(focus);
    if (el) { el.focus({ preventScroll: true }); el.scrollIntoView?.({ block: "nearest" }); }
  }
}

customElements.define("friday-system-ota", FridaySystemOta);
