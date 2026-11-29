import { causeText, rowsFromHistory, fmt, activationEntities, satelliteLabel, playNote, contextName, contextState, recordingDay, label } from "./activations-format.js";

const PERIODS = [[24, "24 h"], [72, "3 d"], [168, "7 d"]];
const ALL_TYPES = ["conversation", "rejected", "shadow"];

class FridayActivationsCard extends HTMLElement {
  // No entity configured: the card discovers every satellite activation entity itself.
  static getStubConfig() { return {}; }

  setConfig(config) {
    this._config = config;
    this._fixed = config.entity ? (Array.isArray(config.entity) ? config.entity : [config.entity]) : null;
    this._entities = this._fixed ?? (this._hass ? activationEntities(this._hass.states) : []);
    this._off = new Set();
    this._sig = undefined;
    this._hours = config.hours ?? 24;
    this._types = new Set(config.types ?? ALL_TYPES);
    this._rows = [];
    this._error = "";
    this._notes = {};
    this._ctx = {};  // {entityId: {day: Set(file names)}} of the days listed through the Media source
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
    if (this._hass) this.hass = this._hass;
  }

  getCardSize() { return 6; }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (!this._fixed) this._entities = activationEntities(hass.states);
    // The signature covers the entity list too, so a satellite appearing or going away reloads.
    const sig = this._entities.map((e) => `${e}@${hass.states[e]?.last_changed}`).join("|");
    if (sig !== this._sig) {
      this._sig = sig;
      this._load();
    }
  }

  async _load() {
    const hass = this._hass;
    if (!hass || !this._entities) return;
    if (!this._entities.length) { this._rows = []; this._error = ""; return this._render(); }
    const end = new Date();
    const start = new Date(end.getTime() - this._hours * 3600e3);
    try {
      const resp = await hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(), end_time: end.toISOString(),
        entity_ids: this._entities, minimal_response: false, no_attributes: false,
        significant_changes_only: false,
      });
      this._rows = rowsFromHistory(resp, this._entities);
      this._error = "";
    } catch (err) {
      this._error = err?.message ?? "history unavailable";
    }
    this._render();
    await this._loadContext();
  }

  // Which context files exist: one Media source listing per satellite and day, only for days not listed yet.
  async _loadContext() {
    const wanted = new Map();  // `${entityId}|${day}` -> [entityId, day]
    for (const r of this._rows) {
      const day = recordingDay(r.recording);
      if (day && contextName(r.recording) && !this._ctx[r.entityId]?.[day]) wanted.set(`${r.entityId}|${day}`, [r.entityId, day]);
    }
    let changed = false;
    for (const [entityId, day] of wanted.values()) {
      const dev = this._deviceId(entityId);
      if (!dev) continue;
      try {
        const res = await this._hass.callWS({ type: "media_source/browse_media", media_content_id: `media-source://friday/${dev}/${day}` });
        const names = new Set((res?.children ?? []).map((c) => String(c.media_content_id).split("/").pop()));
        (this._ctx[entityId] = this._ctx[entityId] ?? {})[day] = names;
        changed = true;
      } catch (err) { /* satellite offline: the day stays unknown and the button stays enabled */ }
    }
    if (changed) this._render();
  }

  _deviceId(entityId) { return this._hass.entities?.[entityId]?.device_id; }

  async _play(ev) {
    const btn = ev.currentTarget;
    const key = btn.dataset.key;
    const [entityId, name] = [btn.dataset.entity, btn.dataset.rec];  // Context buttons carry the context file name
    const dev = this._deviceId(entityId);
    this._notes[key] = "";
    if (!dev) { this._notes[key] = "satellite offline"; return this._render(); }
    try {
      const { path } = await this._hass.callWS({
        type: "auth/sign_path", path: `/api/friday/recording/${dev}/${encodeURIComponent(name)}`,
      });
      const res = await fetch(path);
      if (!res.ok) this._notes[key] = res.status === 404 && name.startsWith("contexto_") ? label(this._hass, "activation_context_missing", "no context recording") : playNote(res.status);
      else {
        this._src = this._src ?? new Audio();
        this._src.src = URL.createObjectURL(await res.blob());
        await this._src.play();
      }
    } catch (err) {
      this._notes[key] = "satellite offline";
    }
    this._render();
  }

  _toggleSat(entityId) {
    this._off.has(entityId) ? this._off.delete(entityId) : this._off.add(entityId);
    this._render();
  }

  _toggle(type) {
    this._types.has(type) ? this._types.delete(type) : this._types.add(type);
    this._render();
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const cutoff = Date.now() - this._hours * 3600e3;
    const rows = this._rows.filter((r) => this._types.has(r.type) && !this._off.has(r.entityId)
      && r.when.getTime() >= cutoff);
    const label = (entityId) => (this._hass ? satelliteLabel(this._hass, entityId) : entityId);
    const sats = this._entities.length > 1
      ? `<div class="bar">${this._entities.map((e) =>
        `<button class="chip ${this._off.has(e) ? "" : "on"}" data-sat="${esc(e)}">${esc(label(e))}</button>`).join("")}</div>`
      : "";
    const chips = ALL_TYPES.map((t) =>
      `<button class="chip ${this._types.has(t) ? "on" : ""}" data-type="${t}">${t}</button>`).join("");
    const periods = PERIODS.map(([h, l]) =>
      `<button class="chip ${this._hours === h ? "on" : ""}" data-hours="${h}">${l}</button>`).join("");
    const body = rows.map((r) => {
      const key = `${r.entityId}|${r.when.getTime()}`;
      const extra = [
        r.verifierScore !== null ? `verifier ${fmt(r.verifierScore)}` : "",
        r.whisper ? "whisper" : "",
      ].filter(Boolean).join(" · ");
      const play = r.recording
        ? `<button class="play" data-key="${esc(key)}" data-entity="${esc(r.entityId)}" data-rec="${esc(r.recording)}">&#9654;</button>` : "";
      const state = contextState(r.recording, this._ctx[r.entityId]);
      const ctxLabel = label(this._hass, "activation_context", "Context");
      const ctx = state === "none" ? "" : `<button class="ctx" data-key="${esc(key)}" data-entity="${esc(r.entityId)}" data-rec="${esc(contextName(r.recording))}" title="${esc(ctxLabel)}">${esc(ctxLabel)}</button>`;
      return `<div class="row"><span class="t">${r.when.toLocaleTimeString([], { hour12: false })}</span>
        <span class="s">${esc(label(r.entityId))}</span>
        <span class="w">${esc(r.word ?? "—")}</span><span class="b ${esc(r.type)}">${esc(r.type)}</span>
        <span class="c">${esc(causeText(r.cause))}</span>
        <span class="n">${fmt(r.score)} / ${fmt(r.threshold)}</span>
        <span class="n">voice ${fmt(r.voice)} / ${fmt(r.voiceThreshold)}</span>
        <span class="x">${esc(extra)}</span>${play}${ctx}
        <span class="note">${esc(this._notes[key] ?? "")}</span></div>`;
    }).join("") || `<div class="empty">No activations.</div>`;
    this.shadowRoot.innerHTML = `<style>
      .card{padding:12px;background:var(--ha-card-background,var(--card-background-color));border-radius:var(--ha-card-border-radius,12px);color:var(--primary-text-color)}
      .bar{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
      .chip{border:1px solid var(--divider-color);background:none;color:inherit;border-radius:14px;padding:3px 10px;cursor:pointer}
      .chip.on{background:var(--primary-color);color:var(--text-primary-color,#fff)}
      .row{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;padding:6px 0;border-top:1px solid var(--divider-color);font-size:.9em}
      .t{font-variant-numeric:tabular-nums}.b{border-radius:4px;padding:0 6px;background:var(--secondary-background-color)}
      .b.rejected{color:var(--error-color)}.b.shadow{color:var(--secondary-text-color)}
      .s{border-radius:4px;padding:0 6px;border:1px solid var(--divider-color)}
      .c,.x,.note{color:var(--secondary-text-color)}.note{color:var(--error-color)}
      .play{border:none;background:var(--primary-color);color:var(--text-primary-color,#fff);border-radius:50%;width:28px;height:28px;cursor:pointer}
      .ctx{border:1px solid var(--primary-color);background:none;color:var(--primary-color);border-radius:14px;padding:3px 10px;cursor:pointer}
      .empty,.err{padding:12px;color:var(--secondary-text-color)}.err{color:var(--error-color)}
    </style><div class="card">${sats}<div class="bar">${chips}<span style="flex:1"></span>${periods}</div>
      ${this._error ? `<div class="err">${esc(this._error)}</div>` : ""}${body}</div>`;
    this.shadowRoot.querySelectorAll("[data-type]").forEach((b) => b.addEventListener("click", () => this._toggle(b.dataset.type)));
    this.shadowRoot.querySelectorAll("[data-sat]").forEach((b) => b.addEventListener("click", () => this._toggleSat(b.dataset.sat)));
    this.shadowRoot.querySelectorAll("[data-hours]").forEach((b) => b.addEventListener("click", () => { this._hours = Number(b.dataset.hours); this._load(); }));
    this.shadowRoot.querySelectorAll(".play,.ctx").forEach((b) => b.addEventListener("click", (e) => this._play(e)));
  }
}

customElements.define("friday-activations-card", FridayActivationsCard);
window.customCards = window.customCards ?? [];
window.customCards.push({ type: "friday-activations-card", name: "F.R.I.D.A.Y. activations",
  description: "Satellite wake-word activations with details and playback" });
