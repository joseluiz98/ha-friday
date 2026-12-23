import {
  KINDS, KIND_CHIPS, QUESTIONS, TEXTS, ListenBatch, answersComplete, base64ToBytes, clipTitle, errorText,
  formatClock, isCompact, kindLabel, labelMessage, listenSources, nextUnlabelled, paneFor, peaks, secondsText,
  showMenuButton, scrollToClip, sourceMessage,
} from "./labels-format.js";
import { translator } from "./i18n.js";

// "Voice clip labels" (Rótulos de voz in pt-BR): admin-only page of the F.R.I.D.A.Y. integration. It lists the short
// clips the server holds, plays them and stores four answers per clip. "Listen and score" (Escute e pontue) runs
// through a round of 10 random clips without a label.
//
// Everything goes through websocket commands (friday/labels/*); the audio becomes a blob in this page, never a URL.
// Design: the one memorable thing is the waveform you can see, click and listen to; the rest is quiet and uses only
// Home Assistant's theme variables (light and dark), the system font and inline SVG: nothing is fetched from the web.
const CSS = `
  :host {
    --lb-accent: var(--primary-color);
    --lb-on-accent: var(--text-primary-color, #fff);
    --lb-surface: var(--card-background-color, var(--primary-background-color));
    --lb-line: var(--divider-color, rgba(127,127,127,.3));
    --lb-muted: var(--secondary-text-color);
    --lb-tint: color-mix(in srgb, var(--primary-color) 13%, transparent);
    --lb-wave: color-mix(in srgb, var(--primary-text-color) 26%, transparent);
    display: flex; flex-direction: column; height: 100%; min-height: 0; box-sizing: border-box;
    background: var(--primary-background-color); color: var(--primary-text-color);
    font-size: 15px; line-height: 1.4;
  }
  *, *::before, *::after { box-sizing: border-box; }
  button { font: inherit; color: inherit; cursor: pointer; -webkit-tap-highlight-color: transparent; }
  button:focus-visible, .opt:has(input:focus-visible), .wave:focus-visible {
    outline: 2px solid var(--lb-accent); outline-offset: 2px;
  }
  [hidden] { display: none !important; }

  /* ---- top bar ---- */
  .top { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 16px;
         background: var(--lb-surface); border-bottom: 1px solid var(--lb-line); }
  .top h1 { margin: 0 auto 0 0; font-size: 20px; font-weight: 600; letter-spacing: -.01em; }
  .iconbtn { width: 44px; height: 44px; flex: none; border: 0; border-radius: 50%; background: none;
             display: grid; place-items: center; }
  .iconbtn:hover { background: var(--lb-tint); }
  .cta { min-height: 44px; padding: 0 22px; border: 0; border-radius: 22px; background: var(--lb-accent);
         color: var(--lb-on-accent); font-weight: 600; }
  .cta:disabled { opacity: .45; cursor: default; }
  .ghost { min-height: 44px; padding: 0 20px; border: 1px solid var(--lb-line); border-radius: 22px; background: none; }
  .ghost:hover:not(:disabled) { background: var(--lb-tint); }
  .ghost:disabled { opacity: .45; cursor: default; }
  .filters { flex: 1 0 100%; display: flex; gap: 8px; align-items: center; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-right: auto; }
  .chip { min-height: 40px; padding: 0 16px; border: 1px solid var(--lb-line); border-radius: 20px; background: none;
          white-space: nowrap; transition: background-color .12s; }
  .chip[aria-pressed=true] { background: var(--lb-tint); border-color: var(--lb-accent); font-weight: 600; }
  .toggle { display: inline-flex; align-items: center; gap: 8px; min-height: 40px; padding: 0 4px; color: var(--lb-muted);
            white-space: nowrap; }
  .toggle input { width: 20px; height: 20px; accent-color: var(--lb-accent); }

  /* ---- body ---- */
  .body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(300px, 380px) 1fr; grid-template-rows: minmax(0, 1fr); }
  .body.one { grid-template-columns: 1fr; }
  .list { overflow: auto; padding: 8px; border-right: 1px solid var(--lb-line); }
  .body.one .list { border-right: 0; }
  .row { display: grid; grid-template-columns: 10px 1fr auto; align-items: center; gap: 12px; width: 100%; min-height: 56px;
         padding: 8px 12px; border: 0; border-radius: 12px; background: none; text-align: left; }
  .row:hover { background: var(--lb-tint); }
  .row[aria-current=true] { background: var(--lb-tint); box-shadow: inset 3px 0 var(--lb-accent); }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--k, var(--lb-muted)); flex: none; }
  [data-kind=activation] { --k: #43a047; }
  [data-kind=near_miss] { --k: #f9a825; }
  [data-kind=barred] { --k: #e53935; }
  [data-kind=gate] { --k: #1e88e5; }
  [data-kind=session] { --k: #8e24aa; }
  .when { display: block; font-weight: 600; font-variant-numeric: tabular-nums; }
  .sub { display: block; color: var(--lb-muted); font-size: 13px; }
  .len { color: var(--lb-muted); font-size: 13px; font-variant-numeric: tabular-nums; text-align: right; }
  .done { display: block; color: var(--success-color, #43a047); font-weight: 700; }
  .empty { padding: 32px 20px; color: var(--lb-muted); text-align: center; }
  .empty b { display: block; color: var(--primary-text-color); font-size: 17px; margin-bottom: 4px; }
  .empty .cta { margin-top: 16px; }
  .err { color: var(--error-color, #db4437); }

  /* ---- the clip card ---- */
  .stage { overflow: auto; padding: 20px; display: flex; flex-direction: column; align-items: center; }
  .card { width: 100%; max-width: 680px; background: var(--lb-surface); border: 1px solid var(--lb-line); border-radius: 16px; }
  .inner { padding: 20px; }
  .head { display: flex; align-items: center; gap: 10px; margin-bottom: 16px; }
  .head h2 { margin: 0; font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; letter-spacing: -.01em; }
  .kind { display: inline-flex; align-items: center; gap: 8px; margin-left: auto; padding: 4px 12px; border-radius: 14px;
          background: var(--lb-tint); font-size: 13px; }
  .back { margin: 0 0 8px -8px; min-height: 44px; padding: 0 12px; border: 0; background: none; color: var(--lb-accent); font-weight: 600; }

  .player { display: flex; align-items: center; gap: 14px; }
  .play { width: 56px; height: 56px; flex: none; border: 0; border-radius: 50%; background: var(--lb-accent); color: var(--lb-on-accent);
          display: grid; place-items: center; }
  .play:disabled { opacity: .4; cursor: default; }
  .play .pause, .play[data-state=playing] .go { display: none; }
  .play[data-state=playing] .pause { display: block; }
  .wave { position: relative; flex: 1; min-width: 0; height: 56px; border-radius: 8px; cursor: pointer; --p: 0%; touch-action: manipulation; }
  .wave > div { position: absolute; inset: 0; }
  .wave svg { display: block; width: 100%; height: 100%; }
  .wave .base { color: var(--lb-wave); }
  .wave .played { color: var(--lb-accent); clip-path: inset(0 calc(100% - var(--p)) 0 0); }
  .wave[data-state=loading] .base { animation: lb-pulse 1.1s ease-in-out infinite alternate; }
  @keyframes lb-pulse { from { opacity: .5; } to { opacity: 1; } }
  .clock { flex: none; min-width: 72px; text-align: right; color: var(--lb-muted); font-size: 13px; font-variant-numeric: tabular-nums; }
  .sources { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0 20px; }
  .src { min-height: 44px; padding: 0 16px; border: 1px solid var(--lb-line); border-radius: 22px; background: none; }
  .src[aria-pressed=true] { background: var(--lb-tint); border-color: var(--lb-accent); font-weight: 600; }

  fieldset { border: 0; margin: 0 0 20px; padding: 0; min-width: 0; }
  legend { padding: 0; margin-bottom: 8px; font-weight: 600; }
  .opts { display: flex; flex-wrap: wrap; gap: 8px; }
  .opt { position: relative; flex: 1 1 128px; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
         min-height: 48px; padding: 0 14px; border: 1px solid var(--lb-line); border-radius: 12px; background: none;
         text-align: center; cursor: pointer; transition: background-color .12s, border-color .12s; }
  .opt:hover { background: var(--lb-tint); }
  .opt input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
  .opt.unknown { border-style: dashed; color: var(--lb-muted); }
  .opt:has(input:checked) { background: var(--lb-accent); border: 1px solid var(--lb-accent); color: var(--lb-on-accent); font-weight: 600; }
  .opt.unknown:has(input:checked) { background: var(--lb-muted); border-color: var(--lb-muted); color: var(--lb-surface); }
  .opt:has(input:checked)::before { content: "\\2713"; }

  .actions { position: sticky; bottom: 0; padding: 12px 20px; background: var(--lb-surface); border-top: 1px solid var(--lb-line);
             border-radius: 0 0 16px 16px; }
  .status { min-height: 20px; margin-bottom: 8px; font-size: 13px; color: var(--lb-muted); }
  .btns { display: flex; gap: 12px; }
  .btns .cta { flex: 2; }
  .btns .ghost { flex: 1; }

  /* ---- round progress and summary ---- */
  .ticks { display: flex; gap: 4px; flex: 1; min-width: 0; }
  .tick { flex: 1; height: 8px; border-radius: 4px; background: var(--lb-line); }
  .tick[data-s=saved] { background: var(--lb-accent); }
  .tick[data-s=skipped] { background: transparent; border: 1px dashed var(--lb-muted); }
  .tick[data-s=current] { background: var(--lb-tint); border: 2px solid var(--lb-accent); }
  .count { flex: none; font-variant-numeric: tabular-nums; font-weight: 600; }
  .progress { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
  .summary { text-align: center; padding: 32px 20px; }
  .summary .big { display: block; font-size: 56px; font-weight: 700; line-height: 1.1; font-variant-numeric: tabular-nums; letter-spacing: -.02em; }
  .summary p { margin: 4px 0 24px; color: var(--lb-muted); }
  .summary .btns { max-width: 360px; margin: 0 auto; }

  /* ---- one column (phone in portrait is the first target) ---- */
  .compact .top { padding: 8px 12px; }
  .compact .filters { overflow-x: auto; scrollbar-width: none; padding-bottom: 2px; }
  .compact .chips { flex-wrap: nowrap; }
  .compact .chip { min-height: 44px; }
  .compact .toggle { min-height: 44px; }
  .compact .list { padding: 4px 8px 16px; }
  .compact .row { min-height: 60px; }
  .compact .stage { padding: 0; }
  .compact .card { max-width: none; border: 0; border-radius: 0; background: none; }
  .compact .inner { padding: 12px 16px; }
  .compact .actions { padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px)); border-radius: 0; }
  .compact .head h2 { font-size: 20px; }
  .compact .opt { flex-basis: 40%; }
  .compact .play { width: 52px; height: 52px; }
  .compact .clock { min-width: 64px; }

  @media (prefers-reduced-motion: reduce) {
    * { transition: none !important; animation: none !important; }
  }
`;

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const ICON = {
  menu: '<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg>',
  play: '<svg class="go" width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8 5v14l11-7z"/></svg>',
  pause: '<svg class="pause" width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M6 5h4v14H6zm8 0h4v14h-4z"/></svg>',
};

const BARS = 96;
const FLAT = new Array(BARS).fill(0.12);

// The waveform: BARS rounded bars, drawn twice (grey, and in the accent colour clipped to what has played).
function barsSvg(values) {
  const bars = values.map((v, i) => {
    const h = Math.max(4, v * 100);
    return `<rect x="${(i + 0.18).toFixed(2)}" y="${((100 - h) / 2).toFixed(2)}" width="0.64" height="${h.toFixed(2)}" rx="0.32"/>`;
  }).join("");
  return `<svg viewBox="0 0 ${values.length} 100" preserveAspectRatio="none" fill="currentColor" aria-hidden="true">${bars}</svg>`;
}

class FridayLabels extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._narrow = false;
    this._compact = false;
    this._clips = [];
    this._kind = "";
    this._onlyOpen = true;
    this._selected = null;
    this._answers = {};
    this._source = "clip"; // clip | tail | full
    this._audioUrl = null;
    this._audioState = "idle"; // idle | loading | ready | error
    this._audioToken = 0;
    this._autoplay = false;
    this._peaks = null;
    this._note = "";
    this._error = "";
    this._saving = false;
    this._batch = null;
    this._scrollPending = false; // set after a clip is reviewed: the next draw brings the new clip to the top
    this._inited = false;
    // every visible text: the language of the person who looks at the page, read at each draw
    this._t = (key, vars) => translator(TEXTS, this._hass?.language)(key, vars);
    this.attachShadow({ mode: "open" });
  }

  set hass(hass) {
    const before = this._hass?.language;
    this._hass = hass;
    if (this._inited) {
      if (hass.language !== before) this._render(); // the open clip stays selected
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
    if (typeof ResizeObserver === "undefined") return;
    this._ro = new ResizeObserver(() => {
      const before = this._compact;
      this._measure();
      if (this._inited && before !== this._compact) this._render();
    });
    this._ro.observe(this);
  }

  disconnectedCallback() {
    this._ro?.disconnect();
    this._revoke();
  }

  _measure() { this._compact = isCompact(this.clientWidth || window.innerWidth, this._narrow); }

  _revoke() {
    if (this._audioUrl) URL.revokeObjectURL(this._audioUrl);
    this._audioUrl = null;
  }

  // ---- data ----
  async _load() {
    this._error = "";
    this._note = "";
    try {
      const msg = { type: "friday/labels/list", limit: 200 };
      if (this._kind) msg.kind = this._kind;
      this._clips = await this._hass.callWS(msg);
    } catch (err) {
      this._clips = [];
      this._error = err; // translated when drawn, so a language change applies
    }
    if (this._selected && !this._clips.some((c) => c.id === this._selected.id)) await this._select(null);
    else this._render();
  }

  _visible() {
    return this._onlyOpen ? this._clips.filter((c) => !c.labelled || c.id === this._selected?.id) : this._clips;
  }

  _current() { return this._batch ? this._batch.current : this._selected; }
  _answerStore() { return this._batch ? this._batch.answers : this._answers; }

  // ---- audio ----
  async _select(clip, keepNote = false) {
    this._selected = clip;
    this._answers = {};
    if (!keepNote) this._note = "";
    this._error = "";
    await this._play(clip, "clip", () => this._selected?.id === clip?.id);
  }

  // Fetches one source of a clip (the clip, 15 s of its context, or all of it) and shows it in the player.
  async _play(clip, source, stillCurrent) {
    this._revoke();
    this._source = source;
    this._peaks = null;
    const token = ++this._audioToken;
    this._audioState = clip ? "loading" : "idle";
    this._render();
    if (!clip) return;
    try {
      const res = await this._hass.callWS(sourceMessage(clip.id, source));
      if (!stillCurrent() || token !== this._audioToken) return; // another clip or source was picked meanwhile
      const bytes = base64ToBytes(res.wav_base64);
      this._audioUrl = URL.createObjectURL(new Blob([bytes], { type: res.content_type || "audio/wav" }));
      this._audioState = "ready";
      this._autoplay = true;
      this._error = "";
      this._render();
      this._decodePeaks(bytes, token);
    } catch (err) {
      if (!stillCurrent() || token !== this._audioToken) return;
      this._audioState = "error";
      this._error = err; // translated when drawn, so a language change applies
      this._render();
    }
  }

  // The shape of the sound, from the audio itself; if the browser cannot decode it the bars stay flat and it still plays.
  async _decodePeaks(bytes, token) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    let ctx = null;
    try {
      ctx = new AC();
      const buf = await ctx.decodeAudioData(bytes.buffer.slice(0));
      if (token !== this._audioToken) return;
      this._peaks = peaks(buf.getChannelData(0), BARS);
      const svg = barsSvg(this._peaks);
      this.shadowRoot.querySelectorAll(".wave .base, .wave .played").forEach((el) => { el.innerHTML = svg; });
    } catch (err) {
      /* flat bars */
    } finally {
      try { await ctx?.close(); } catch (err) { /* already closed */ }
    }
  }

  _wirePlayer() {
    const root = this.shadowRoot;
    const audio = root.getElementById("audio");
    const play = root.getElementById("play");
    const wave = root.getElementById("wave");
    const clock = root.getElementById("clock");
    if (!audio || !play || !wave || !clock) return;
    const update = () => {
      const d = Number.isFinite(audio.duration) ? audio.duration : 0;
      const t = audio.currentTime || 0;
      wave.style.setProperty("--p", d ? `${Math.min(100, (t / d) * 100).toFixed(2)}%` : "0%");
      clock.textContent = `${formatClock(t)} / ${formatClock(d)}`;
      play.dataset.state = audio.paused ? "paused" : "playing";
      play.setAttribute("aria-label", this._t(audio.paused ? "play" : "pause"));
    };
    ["timeupdate", "loadedmetadata", "play", "pause", "ended"].forEach((e) => audio.addEventListener(e, update));
    play.onclick = () => {
      if (!audio.paused) { audio.pause(); return; }
      if (audio.ended) audio.currentTime = 0;
      audio.play().catch(() => {});
    };
    const seek = (fraction) => { if (audio.duration) audio.currentTime = Math.min(1, Math.max(0, fraction)) * audio.duration; };
    wave.onclick = (e) => { const r = wave.getBoundingClientRect(); seek((e.clientX - r.left) / r.width); };
    wave.onkeydown = (e) => {
      if (e.key === "ArrowRight") { audio.currentTime = Math.min(audio.duration || 0, audio.currentTime + 1); e.preventDefault(); }
      if (e.key === "ArrowLeft") { audio.currentTime = Math.max(0, audio.currentTime - 1); e.preventDefault(); }
      if (e.key === " ") { play.click(); e.preventDefault(); }
    };
    if (this._autoplay) { this._autoplay = false; audio.play().catch(() => {}); }
    update();
  }

  // ---- saving: one clip of the list ----
  async _save() {
    const msg = labelMessage(this._selected?.id, this._answers);
    if (!msg || this._saving) return;
    this._lock(this._t("saving"));
    try {
      await this._hass.callWS(msg);
      const saved = this._selected;
      saved.labelled = true;
      this._saving = false;
      const next = nextUnlabelled(this._clips, saved.id);
      this._note = "saved"; // a key: translated when drawn
      this._scrollPending = true;
      if (next) await this._select(next, true); // draws the next clip once: a second draw would cut its audio
      else this._render();
    } catch (err) {
      this._saving = false;
      this._error = err; // translated when drawn, so a language change applies
      this._render();
    }
  }

  // Locks the action buttons without redrawing, so the audio that is playing is not restarted.
  _lock(text) {
    this._saving = true;
    this._error = "";
    const root = this.shadowRoot;
    const save = root.getElementById("save");
    if (save) { save.disabled = true; save.textContent = text; }
    const skip = root.getElementById("skip");
    if (skip) skip.disabled = true;
  }

  // ---- "Escute e pontue" ----
  async _startBatch() {
    this._error = "";
    this._note = "";
    try {
      this._batch = new ListenBatch(await this._hass.callWS(ListenBatch.request(this._kind)));
    } catch (err) {
      this._error = err; // translated when drawn, so a language change applies
      this._render();
      return;
    }
    await this._showBatchClip();
  }

  async _showBatchClip() {
    const b = this._batch;
    this._error = "";
    if (!b || b.done) {
      this._revoke();
      this._audioState = "idle";
      this._render();
      return;
    }
    const clip = b.current;
    await this._play(clip, "clip", () => this._batch === b && b.current?.id === clip.id);
  }

  async _batchSave() {
    const b = this._batch;
    const msg = b?.saveMessage();
    if (!msg || this._saving) return;
    this._lock(this._t("saving"));
    try {
      await this._hass.callWS(msg);
      this._saving = false;
      b.markSaved();
      this._scrollPending = true;
      await this._showBatchClip();
    } catch (err) {
      this._saving = false;
      this._error = err; // translated when drawn, so a language change applies
      this._render();
    }
  }

  async _batchSkip() {
    this._batch.skip();
    this._scrollPending = true;
    await this._showBatchClip();
  }

  async _leaveBatch() {
    this._batch = null;
    this._revoke();
    this._audioState = "idle";
    this._selected = null;
    this._error = "";
    await this._load();
  }

  // ---- views ----
  _menuHtml() {
    return showMenuButton(this._narrow, this._hass?.dockedSidebar)
      ? `<button class="iconbtn" id="menu" aria-label="${esc(this._t("menu"))}">${ICON.menu}</button>` : "";
  }

  _playerHtml(clip) {
    const ready = this._audioState === "ready";
    const bars = barsSvg(this._peaks || FLAT);
    const sources = listenSources(clip, this._t);
    const picker = sources.length > 1
      ? `<div class="sources" role="group" aria-label="${esc(this._t("what_listen"))}">${sources.map((s) =>
        `<button class="src" data-source="${s.key}" aria-pressed="${this._source === s.key}">${esc(s.label)}</button>`).join("")}</div>`
      : `<div class="sources" style="margin:0 0 16px"></div>`;
    return `<div class="player">
        <button class="play" id="play" data-state="paused" aria-label="${esc(this._t("play"))}"${ready ? "" : " disabled"}>${ICON.play}${ICON.pause}</button>
        <div class="wave" id="wave" role="slider" tabindex="${ready ? 0 : -1}" aria-label="${esc(this._t("seek"))}" data-state="${this._audioState}">
          <div class="base">${bars}</div><div class="played">${bars}</div></div>
        <span class="clock" id="clock">0:00 / 0:00</span>
        ${ready ? `<audio id="audio" src="${this._audioUrl}" preload="auto"></audio>` : ""}
      </div>${picker}`;
  }

  _questionsHtml(answers) {
    return QUESTIONS.map((q) => `<fieldset><legend>${esc(this._t(q.text))}</legend><div class="opts">
      ${q.options.map(([v, key]) => `<label class="opt${v === "unknown" ? " unknown" : ""}"><input type="radio" name="${q.key}" value="${v}"${answers[q.key] === v ? " checked" : ""}>${esc(this._t(key))}</label>`).join("")}
      </div></fieldset>`).join("");
  }

  _kindHtml(clip) {
    return `<span class="kind" data-kind="${esc(clip.kind)}"><i class="dot"></i>${esc(kindLabel(clip.kind, this._t))}</span>`;
  }

  // The error of the last action, in the language of the page now (the error keeps its code, not its text).
  _errorText() { return this._error ? errorText(this._error, this._t) : ""; }

  _statusHtml() {
    if (this._error) return `<div class="status err" role="alert">${esc(this._errorText())}</div>`;
    return `<div class="status" role="status">${esc(this._note ? this._t(this._note) : "")}</div>`;
  }

  // The clip card of the list view.
  _clipCardHtml(clip) {
    const back = this._compact ? `<button class="back" id="back">${esc(this._t("back_list"))}</button>` : "";
    const complete = answersComplete(this._answers);
    return `<div class="card"><div class="inner">${back}
        <div class="head"><h2>${esc(clipTitle(clip, this._hass?.language))}</h2>${this._kindHtml(clip)}</div>
        ${this._playerHtml(clip)}${this._questionsHtml(this._answers)}</div>
        <div class="actions">${this._statusHtml()}
          <div class="btns"><button class="cta" id="save"${complete && !this._saving ? "" : " disabled"}>${esc(this._t("save"))}</button></div></div></div>`;
  }

  // The clip card of "Escute e pontue", or its summary.
  _batchCardHtml() {
    const b = this._batch;
    if (b.empty) {
      return `<div class="card"><div class="empty"><b>${esc(this._t("nothing_title"))}</b>${esc(this._t(this._kind ? "nothing_body_kind" : "nothing_body"))}
        ${this._error ? `<div class="err">${esc(this._errorText())}</div>` : ""}<br><button class="cta" id="back">${esc(this._t("back"))}</button></div></div>`;
    }
    if (b.done) {
      const skipped = b.skipped ? this._t(b.skipped > 1 ? "done_skipped_many" : "done_skipped_one", { n: b.skipped }) : "";
      return `<div class="card"><div class="summary"><span class="big">${esc(this._t("done_of", { saved: b.saved, total: b.clips.length }))}</span>
        <p>${esc(this._t("done_labelled"))}${esc(skipped)}.</p>
        ${this._error ? `<div class="status err" role="alert">${esc(this._errorText())}</div>` : ""}
        <div class="btns"><button class="cta" id="more">${esc(this._t("more"))}</button><button class="ghost" id="back">${esc(this._t("back"))}</button></div></div></div>`;
    }
    const clip = b.current;
    return `<div class="card"><div class="inner">
        <div class="progress"><div class="ticks" role="img" aria-label="${esc(this._t("progress_aria", { progress: b.progressText }))}">${b.ticks.map((s) => `<i class="tick" data-s="${s}"></i>`).join("")}</div>
          <span class="count">${esc(b.progressText)}</span></div>
        <div class="head"><h2>${esc(clipTitle(clip, this._hass?.language))}</h2>${this._kindHtml(clip)}</div>
        ${this._playerHtml(clip)}${this._questionsHtml(b.answers)}</div>
        <div class="actions">${this._statusHtml()}
          <div class="btns"><button class="cta" id="save"${b.canSave && !this._saving ? "" : " disabled"}>${esc(this._t("save_next"))}</button>
          <button class="ghost" id="skip"${this._saving ? " disabled" : ""}>${esc(this._t("skip"))}</button></div></div></div>`;
  }

  _listHtml(rows) {
    if (rows.length) {
      return rows.map((c) => `<button class="row" data-id="${esc(c.id)}" data-kind="${esc(c.kind)}" aria-current="${this._selected?.id === c.id}">
        <i class="dot"></i><span><span class="when">${esc(clipTitle(c, this._hass?.language))}</span><span class="sub">${esc(kindLabel(c.kind, this._t))}</span></span>
        <span class="len">${c.labelled ? `<span class="done" title="${esc(this._t("labelled"))}" aria-label="${esc(this._t("labelled"))}">&#10003;</span>` : ""}${typeof c.seconds === "number" ? esc(secondsText(c.seconds, this._hass?.language)) : ""}</span></button>`).join("");
    }
    if (this._error) return `<div class="empty err"><b>${esc(this._t("list_failed"))}</b>${esc(this._errorText())}</div>`;
    if (this._clips.length) {
      return `<div class="empty"><b>${esc(this._t("all_labelled_title"))}</b>${esc(this._t("all_labelled_body"))}</div>`;
    }
    return `<div class="empty"><b>${esc(this._t("none_title"))}</b>${esc(this._t("none_body"))}</div>`;
  }

  _render() {
    const root = this.shadowRoot;
    root.innerHTML = this._batch ? this._batchView() : this._listView();
    this._wire(root);
    if (this._scrollPending) { this._scrollPending = false; scrollToClip(root); }
  }

  _batchView() {
    const b = this._batch;
    const leave = b.empty || b.done ? "" : `<button class="ghost" id="leave">${esc(this._t("leave"))}</button>`;
    return `<style>${CSS}</style><div class="${this._compact ? "compact" : ""}" style="display:contents">
      <div class="top">${this._menuHtml()}<h1>${esc(this._t("listen"))}</h1>${leave}</div>
      <div class="body one"><div class="stage">${this._batchCardHtml()}</div></div></div>`;
  }

  _listView() {
    const rows = this._visible();
    const pane = paneFor(this._compact, Boolean(this._selected));
    const chips = KINDS.map(([v]) =>
      `<button class="chip" data-kind-filter="${v}" aria-pressed="${v === this._kind}">${esc(this._t(KIND_CHIPS[v]))}</button>`).join("");
    const list = `<div class="list">${this._listHtml(rows)}</div>`;
    const stage = `<div class="stage">${this._selected ? this._clipCardHtml(this._selected)
      : `<div class="card"><div class="empty"><b>${esc(this._t("pick_title"))}</b>${esc(this._t("pick_body"))}<br>
         <button class="cta" id="listen-empty">${esc(this._t("listen"))}</button></div></div>`}</div>`;
    return `<style>${CSS}</style><div class="${this._compact ? "compact" : ""}" style="display:contents">
      <div class="top">${this._menuHtml()}<h1>${esc(this._t("title"))}</h1>
        <button class="cta" id="listen">${esc(this._t("listen"))}</button>
        <div class="filters"><div class="chips" role="group" aria-label="${esc(this._t("kind_filter"))}">${chips}</div>
          <label class="toggle"><input type="checkbox" id="open"${this._onlyOpen ? " checked" : ""}>${esc(this._t("only_open"))}</label>
          <button class="chip" id="refresh">${esc(this._t("refresh"))}</button></div></div>
      <div class="body${pane === "both" ? "" : " one"}">${pane === "detail" ? stage : pane === "list" ? list : list + stage}</div></div>`;
  }

  _wire(root) {
    const on = (id, fn) => { const el = root.getElementById(id); if (el) el.onclick = fn; };
    on("menu", () => this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })));
    on("listen", () => this._startBatch());
    on("listen-empty", () => this._startBatch());
    on("refresh", () => this._load());
    on("save", () => (this._batch ? this._batchSave() : this._save()));
    on("skip", () => this._batchSkip());
    on("more", () => this._startBatch());
    on("leave", () => this._leaveBatch());
    on("back", () => (this._batch ? this._leaveBatch() : this._select(null)));
    const open = root.getElementById("open");
    if (open) open.onchange = (e) => { this._onlyOpen = e.target.checked; this._render(); };
    root.querySelectorAll("[data-kind-filter]").forEach((b) => {
      b.onclick = () => { this._kind = b.dataset.kindFilter; this._load(); };
    });
    root.querySelectorAll(".row").forEach((b) => {
      b.onclick = () => this._select(this._clips.find((c) => c.id === b.dataset.id));
    });
    root.querySelectorAll(".src").forEach((b) => {
      b.onclick = () => {
        const clip = this._current();
        if (!clip || b.dataset.source === this._source) return;
        const still = () => this._current()?.id === clip.id;
        this._play(clip, b.dataset.source, still);
      };
    });
    root.querySelectorAll("input[type=radio]").forEach((r) => {
      // no re-render here: it would restart the audio that is playing
      r.onchange = () => {
        this._answerStore()[r.name] = r.value;
        const ok = this._batch ? this._batch.canSave : answersComplete(this._answers);
        const save = root.getElementById("save");
        if (save) save.disabled = !ok || this._saving;
        const status = root.querySelector(".status");
        if (status && !this._error) status.textContent = "";
      };
    });
    this._wirePlayer();
  }
}

customElements.define("friday-labels", FridayLabels);
