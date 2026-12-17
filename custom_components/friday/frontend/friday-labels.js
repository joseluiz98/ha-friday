import {
  KINDS, QUESTIONS, clipTitle, clipSubtitle, labelMessage, answersComplete, nextUnlabelled, base64ToBytes, errorText,
} from "./labels-format.js";

// "Rótulos de voz": admin-only page. Lists the clips the server holds, plays one, asks four questions and saves.
// Everything goes through websocket commands (friday/labels/*); the audio becomes a blob in this page, never a URL.
const CSS = `
  :host { display: block; height: 100%; background: var(--primary-background-color); color: var(--primary-text-color);
          font-family: var(--paper-font-body1_-_font-family, inherit); }
  .bar { display: flex; align-items: center; gap: 12px; padding: 12px 16px; background: var(--app-header-background-color, var(--primary-color));
         color: var(--app-header-text-color, #fff); }
  .bar h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
  .bar select, .bar button, .bar label { color: inherit; font: inherit; }
  .bar select { background: rgba(255,255,255,.15); border: 0; border-radius: 6px; padding: 6px 8px; }
  .bar select option { color: #000; }
  .bar button { background: rgba(255,255,255,.15); border: 0; border-radius: 6px; padding: 6px 12px; cursor: pointer; }
  .main { display: grid; grid-template-columns: minmax(260px, 360px) 1fr; height: calc(100% - 52px); }
  .main.narrow { grid-template-columns: 1fr; height: auto; }
  .list { overflow: auto; border-right: 1px solid var(--divider-color); }
  .row { display: block; width: 100%; text-align: left; background: none; border: 0; border-bottom: 1px solid var(--divider-color);
         padding: 10px 14px; color: inherit; font: inherit; cursor: pointer; }
  .row:hover { background: var(--secondary-background-color); }
  .row.sel { background: var(--secondary-background-color); box-shadow: inset 3px 0 var(--primary-color); }
  .row b { display: block; font-weight: 500; }
  .row small { color: var(--secondary-text-color); }
  .tick { float: right; color: var(--success-color, #43a047); }
  .detail { padding: 16px 20px; overflow: auto; max-width: 720px; }
  audio { width: 100%; margin: 8px 0 16px; }
  fieldset { border: 0; padding: 0; margin: 0 0 16px; }
  legend { font-weight: 500; padding: 0; margin-bottom: 6px; }
  .opts { display: flex; flex-wrap: wrap; gap: 8px; }
  .opts label { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border: 1px solid var(--divider-color);
                border-radius: 18px; cursor: pointer; }
  .opts label:has(input:checked) { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .opts input { position: absolute; opacity: 0; pointer-events: none; }
  .opts label:has(input:focus-visible) { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .save { background: var(--primary-color); color: var(--text-primary-color, #fff); border: 0; border-radius: 6px;
          padding: 10px 24px; font: inherit; cursor: pointer; }
  .save:disabled { opacity: .45; cursor: default; }
  .msg { margin: 10px 0; color: var(--secondary-text-color); }
  .err { margin: 10px 0; color: var(--error-color, #db4437); }
  .empty { padding: 24px; color: var(--secondary-text-color); }
`;

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

class FridayLabels extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._narrow = false;
    this._clips = [];
    this._kind = "";
    this._onlyOpen = true;
    this._selected = null;
    this._answers = {};
    this._audioUrl = null;
    this._audioState = "idle"; // idle | loading | ready | error
    this._note = "";
    this._error = "";
    this._saving = false;
    this._inited = false;
    this.attachShadow({ mode: "open" });
  }

  set hass(hass) {
    this._hass = hass;
    if (this._inited) return;
    this._inited = true;
    this._render();
    this._load();
  }
  get hass() { return this._hass; }

  set narrow(v) { this._narrow = !!v; if (this._inited) this._render(); }
  get narrow() { return this._narrow; }
  set panel(_) {}
  set route(_) {}

  disconnectedCallback() { this._revoke(); }

  _revoke() {
    if (this._audioUrl) URL.revokeObjectURL(this._audioUrl);
    this._audioUrl = null;
  }

  async _load() {
    this._error = "";
    this._note = "";
    try {
      const msg = { type: "friday/labels/list", limit: 200 };
      if (this._kind) msg.kind = this._kind;
      this._clips = await this._hass.callWS(msg);
    } catch (err) {
      this._clips = [];
      this._error = errorText(err);
    }
    if (this._selected && !this._clips.some((c) => c.id === this._selected.id)) this._select(null);
    this._render();
  }

  _visible() {
    return this._onlyOpen ? this._clips.filter((c) => !c.labelled || c.id === this._selected?.id) : this._clips;
  }

  async _select(clip) {
    this._revoke();
    this._selected = clip;
    this._answers = {};
    this._note = "";
    this._error = "";
    this._audioState = clip ? "loading" : "idle";
    this._render();
    if (!clip) return;
    try {
      const res = await this._hass.callWS({ type: "friday/labels/audio", clip: clip.id });
      if (this._selected?.id !== clip.id) return; // another clip was picked meanwhile
      const blob = new Blob([base64ToBytes(res.wav_base64)], { type: res.content_type || "audio/wav" });
      this._audioUrl = URL.createObjectURL(blob);
      this._audioState = "ready";
    } catch (err) {
      if (this._selected?.id !== clip.id) return;
      this._audioState = "error";
      this._error = errorText(err);
    }
    this._render();
  }

  async _save() {
    const msg = labelMessage(this._selected?.id, this._answers);
    if (!msg || this._saving) return;
    this._saving = true;
    this._error = "";
    this._render();
    try {
      await this._hass.callWS(msg);
      const saved = this._selected;
      saved.labelled = true;
      this._saving = false;
      const next = nextUnlabelled(this._clips, saved.id);
      if (next) await this._select(next);
      this._note = "Rótulo salvo.";
      this._error = "";
    } catch (err) {
      this._saving = false;
      this._error = errorText(err);
    }
    this._render();
  }

  _render() {
    const rows = this._visible();
    const sel = this._selected;
    const list = rows.length
      ? rows.map((c) => `<button class="row${sel?.id === c.id ? " sel" : ""}" data-id="${esc(c.id)}">
          ${c.labelled ? '<span class="tick" title="com rótulo">&#10003;</span>' : ""}<b>${esc(clipTitle(c))}</b><small>${esc(clipSubtitle(c))}</small></button>`).join("")
      : this._error ? `<div class="empty err">${esc(this._error)}</div>`
      : `<div class="empty">${this._clips.length ? "Nenhum trecho sem rótulo neste filtro." : "Nenhum trecho guardado neste filtro."}</div>`;
    const detail = sel ? this._detailHtml(sel) : `<div class="empty">Escolha um trecho na lista.</div>`;
    this.shadowRoot.innerHTML = `<style>${CSS}</style>
      <div class="bar"><h1>Rótulos de voz</h1>
        <select id="kind" aria-label="Tipo de trecho">${KINDS.map(([v, t]) => `<option value="${v}"${v === this._kind ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>
        <label><input type="checkbox" id="open"${this._onlyOpen ? " checked" : ""}> só sem rótulo</label>
        <button id="refresh">Atualizar</button></div>
      <div class="main${this._narrow ? " narrow" : ""}"><div class="list">${list}</div><div class="detail">${detail}</div></div>`;
    const root = this.shadowRoot;
    root.getElementById("kind").onchange = (e) => { this._kind = e.target.value; this._load(); };
    root.getElementById("open").onchange = (e) => { this._onlyOpen = e.target.checked; this._render(); };
    root.getElementById("refresh").onclick = () => this._load();
    root.querySelectorAll(".row").forEach((b) => { b.onclick = () => this._select(this._clips.find((c) => c.id === b.dataset.id)); });
    root.querySelectorAll("input[type=radio]").forEach((r) => {
      // no re-render here: it would restart the audio that is playing
      r.onchange = () => {
        this._answers[r.name] = r.value;
        const button = root.getElementById("save");
        if (button) button.disabled = !answersComplete(this._answers) || this._saving;
      };
    });
    const save = root.getElementById("save");
    if (save) save.onclick = () => this._save();
  }

  _detailHtml(clip) {
    const player = this._audioState === "ready" ? `<audio controls autoplay src="${this._audioUrl}"></audio>`
      : this._audioState === "loading" ? `<div class="msg">Carregando o áudio…</div>` : "";
    const questions = QUESTIONS.map((q) => `<fieldset><legend>${esc(q.text)}</legend><div class="opts">
      ${q.options.map(([v, t]) => `<label><input type="radio" name="${q.key}" value="${v}"${this._answers[q.key] === v ? " checked" : ""}>${esc(t)}</label>`).join("")}
      </div></fieldset>`).join("");
    return `<h2>${esc(clipTitle(clip))}</h2><div class="msg">${esc(clipSubtitle(clip))}</div>${player}${questions}
      <button class="save" id="save"${answersComplete(this._answers) && !this._saving ? "" : " disabled"}>${this._saving ? "Salvando…" : "Salvar"}</button>
      ${this._note ? `<div class="msg">${esc(this._note)}</div>` : ""}${this._error ? `<div class="err">${esc(this._error)}</div>` : ""}`;
  }
}

customElements.define("friday-labels", FridayLabels);
