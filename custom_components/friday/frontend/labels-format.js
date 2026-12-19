// Pure helpers of the "Rótulos de voz" page (no DOM): texts, the four questions, the payload and error messages.

export const KINDS = [
  ["", "Todos os tipos"],
  ["activation", "Ativações"],
  ["near_miss", "Quase ativações"],
  ["barred", "Recusadas"],
  ["gate", "Áudio do portão de voz"],
  ["session", "Sessões guiadas"],
];

export const QUESTIONS = [
  { key: "who", text: "Quem está falando?", options: [
    ["owner", "Dono da casa"], ["resident2", "Outro morador"], ["visitor", "Visita"],
    ["tv", "TV ou outro aparelho"], ["nobody", "Ninguém (só ruído)"], ["unknown", "Não sei"]] },
  { key: "for_her", text: "A fala era para a Friday?", options: [
    ["yes", "Sim"], ["no", "Não"], ["unknown", "Não sei"]] },
  { key: "wake_said", text: "A pessoa disse \"Friday\"?", options: [
    ["yes", "Sim"], ["no", "Não"], ["unknown", "Não sei"]] },
  { key: "whole", text: "O trecho está inteiro?", options: [
    ["whole", "Inteiro"], ["cut_start", "Cortou o começo"], ["cut_end", "Cortou o final"],
    ["tv_attached", "Veio com TV junto"], ["unknown", "Não sei"]] },
];

export function kindLabel(kind) {
  const hit = KINDS.find(([k]) => k === kind);
  return hit ? hit[1] : String(kind ?? "");
}

export function clipTitle(clip) {
  const d = new Date(clip.at);
  const when = Number.isNaN(d.getTime()) ? String(clip.at ?? "")
    : d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  return when;
}

export function clipSubtitle(clip) {
  const parts = [kindLabel(clip.kind)];
  if (clip.sat) parts.push(clip.sat);
  if (typeof clip.seconds === "number") parts.push(`${String(clip.seconds).replace(".", ",")} s`);
  return parts.join(" · ");
}

export function answersComplete(answers) {
  return QUESTIONS.every((q) => q.options.some(([v]) => v === answers?.[q.key]));
}

// The websocket message for "Salvar"; null while a question is unanswered ("Não sei" counts as an answer).
export function labelMessage(clipId, answers) {
  if (!answersComplete(answers)) return null;
  return { type: "friday/labels/label", clip: clipId, ...Object.fromEntries(QUESTIONS.map((q) => [q.key, answers[q.key]])) };
}

export function nextUnlabelled(clips, currentId) {
  const i = clips.findIndex((c) => c.id === currentId);
  const after = clips.slice(i + 1).find((c) => !c.labelled);
  return after ?? clips.find((c) => !c.labelled && c.id !== currentId) ?? null;
}

export function base64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}

export function errorText(err) {
  switch (err?.code) {
    case "not_connected": return "O servidor da F.R.I.D.A.Y. não está conectado agora.";
    case "agent_unreachable": return "O servidor não respondeu.";
    case "not_found": return "Este trecho não existe mais no servidor.";
    case "too_large": return "Este trecho é longo demais para tocar aqui.";
    case "unauthorized": return "Só administradores podem usar esta página.";
    case "invalid_format": return "O servidor recusou o pedido.";
    default: return "Não foi possível falar com o servidor.";
  }
}

export const BATCH_SIZE = 10;

// "Escute e pontue": one batch of clips drawn by the server, answered one at a time. Nothing counts as saved until
// the page has the server's OK (markSaved); skipping saves nothing.
export class ListenBatch {
  constructor(clips) {
    this.clips = clips;
    this.index = 0;
    this.answers = {};
    this.saved = 0;
    this.skipped = 0;
    this.outcomes = []; // "saved" | "skipped", one per clip already left behind
  }

  static request(kind) {
    const msg = { type: "friday/labels/list", sample: BATCH_SIZE };
    if (kind) msg.kind = kind;
    return msg;
  }

  get empty() { return this.clips.length === 0; }
  get done() { return this.index >= this.clips.length; }
  get current() { return this.done ? null : this.clips[this.index]; }
  get progressText() { return `${Math.min(this.index + 1, this.clips.length)}/${this.clips.length}`; }
  get canSave() { return !this.done && answersComplete(this.answers); }
  get summaryText() { return `${this.saved} de ${this.clips.length} trechos rotulados.`; }

  answer(key, value) { this.answers[key] = value; }

  saveMessage() { return this.done ? null : labelMessage(this.current.id, this.answers); }

  // One mark per clip for the progress bar: what happened to the ones behind, then the current one, then the rest.
  get ticks() {
    return this.clips.map((_, i) => (i < this.outcomes.length ? this.outcomes[i] : i === this.index ? "current" : "todo"));
  }

  markSaved() { this.saved += 1; this.outcomes.push("saved"); this._advance(); }
  skip() { this.skipped += 1; this.outcomes.push("skipped"); this._advance(); }

  _advance() {
    this.index += 1;
    this.answers = {};
  }
}

// ---- layout and player helpers (pure) ----

export const COMPACT_MAX_WIDTH = 720; // px: at or below this, one column (mobile portrait is the MVP)

// One column on a phone; HA's own `narrow` flag (sidebar hidden) counts too.
export function isCompact(width, narrow) {
  return Boolean(narrow) || (typeof width === "number" && width > 0 && width <= COMPACT_MAX_WIDTH);
}

// What the list view shows: both panes side by side, or (compact) the list until a clip is picked, then the clip.
export function paneFor(compact, hasSelection) {
  if (!compact) return "both";
  return hasSelection ? "detail" : "list";
}

export function showMenuButton(narrow, dockedSidebar) {
  return Boolean(narrow) || dockedSidebar === "always_hidden";
}

// Short names for the filter chips (the long ones stay in KINDS).
export const KIND_CHIPS = {
  "": "Todos", activation: "Ativações", near_miss: "Quase", barred: "Recusadas", gate: "Portão", session: "Sessões",
};

// Where a clip can be heard from. The clip itself always; its surrounding audio only when the server has it.
export function listenSources(clip) {
  const out = [{ key: "clip", label: "Trecho" }];
  if (clip?.has_context) {
    out.push({ key: "tail", label: "Ouvir mais (15 s)", seconds: 15 });
    out.push({ key: "full", label: "Contexto" });
  }
  return out;
}

// The websocket message that fetches a source's audio.
export function sourceMessage(clipId, source) {
  if (source === "tail") return { type: "friday/labels/context", clip: clipId, seconds: 15 };
  if (source === "full") return { type: "friday/labels/context", clip: clipId };
  return { type: "friday/labels/audio", clip: clipId };
}

// `n` bars (0..1) from decoded samples: the largest absolute value in each slice, scaled so the loudest bar is 1.
// Silence stays flat; a bar never drops below `floor` so the shape of a quiet clip is still visible.
export function peaks(samples, n = 96, floor = 0.06) {
  const out = new Array(n).fill(floor);
  if (!samples || !samples.length || n < 1) return out;
  const size = samples.length / n;
  let top = 0;
  const raw = out.map((_, i) => {
    const from = Math.floor(i * size);
    const to = Math.max(from + 1, Math.floor((i + 1) * size));
    let m = 0;
    for (let j = from; j < to && j < samples.length; j += 1) m = Math.max(m, Math.abs(samples[j]));
    top = Math.max(top, m);
    return m;
  });
  if (top <= 0) return out;
  return raw.map((m) => Math.max(floor, m / top));
}

export function formatClock(seconds) {
  const s = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// Brings the clip card of the new clip to the top of the view. `scrollIntoView` works whatever scrolls (the window, the
// Home Assistant panel or the page's own stage), so no container is guessed. Reduced motion gets an instant jump.
export function scrollToClip(root, win = globalThis.window) {
  const card = root?.querySelector?.(".card");
  if (!card || typeof card.scrollIntoView !== "function") return false;
  const reduce = Boolean(win?.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  card.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });
  return true;
}
