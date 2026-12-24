// Pure helpers of the "Voice clip labels" page (no DOM): texts, the four questions, the payload and error messages.
// Every visible text is in TEXTS, in English and pt-BR. The lists below keep keys; the helpers take `t` to read them.
import { pickLanguage } from "./i18n.js";

// The texts of the page. Both languages must have the same keys (tests/frontend/labels-format.test.mjs).
export const TEXTS = {
  en: {
    title: "Voice clip labels", listen: "Listen and score", menu: "Open the menu", refresh: "Refresh",
    kind_filter: "Clip type", only_open: "only unlabelled", back_list: "‹ List", back: "Back", leave: "Leave",
    more: "10 more", save: "Save", saving: "Saving…", save_next: "Save and next", skip: "Skip",
    saved: "Label saved.", play: "Play", pause: "Pause", seek: "Audio position", what_listen: "What to listen to",
    labelled: "labelled", progress_aria: "Clip {progress}", pick_title: "Pick a clip",
    pick_body: "Or start a round of 10 clips without a label.", nothing_title: "Nothing to score",
    nothing_body: "No clips without a label.", nothing_body_kind: "No clips without a label of this type.",
    list_failed: "Could not list the clips", all_labelled_title: "All labelled here",
    all_labelled_body: 'Turn off "only unlabelled" to review the clips already labelled.',
    none_title: "No clips stored", none_body: "When the server has recordings of this type, they appear here.",
    done_of: "{saved} of {total}", done_labelled: "clips labelled", done_skipped_one: ", {n} skipped",
    done_skipped_many: ", {n} skipped",
    "kind.all": "All types", "kind.activation": "Activations", "kind.near_miss": "Near misses",
    "kind.barred": "Refused activations", "kind.gate": "Voice gate audio", "kind.session": "Guided sessions",
    "chip.all": "All", "chip.activation": "Activations", "chip.near_miss": "Near", "chip.barred": "Refused",
    "chip.gate": "Gate", "chip.session": "Sessions",
    "q.who": "Who is speaking?", "who.owner": "Home owner", "who.resident2": "Another resident",
    "who.visitor": "Visitor", "who.tv": "TV or other device", "who.nobody": "Nobody (only noise)",
    "who.unknown": "Not sure",
    "q.for_her": "Was it meant for Friday?", "for_her.yes": "Yes", "for_her.no": "No", "for_her.unknown": "Not sure",
    "q.wake_said": 'Did the person say "Friday"?', "wake_said.yes": "Yes", "wake_said.no": "No",
    "wake_said.unknown": "Not sure",
    "q.whole": "Is the clip complete?", "whole.whole": "Complete", "whole.cut_start": "Start cut off",
    "whole.cut_end": "End cut off", "whole.tv_attached": "Came with TV audio", "whole.unknown": "Not sure",
    "src.clip": "Clip", "src.tail": "Listen longer (15 s)", "src.full": "Context",
    "err.not_connected": "The F.R.I.D.A.Y. server is not connected right now.",
    "err.agent_unreachable": "The server did not answer.", "err.not_found": "This clip is no longer on the server.",
    "err.too_large": "This clip is too long to play here.", "err.unauthorized": "Only administrators can use this page.",
    "err.invalid_format": "The server refused the request.", "err.default": "Could not talk to the server.",
  },
  "pt-BR": {
    title: "Rótulos de voz", listen: "Escute e pontue", menu: "Abrir o menu", refresh: "Atualizar",
    kind_filter: "Tipo de trecho", only_open: "só sem rótulo", back_list: "‹ Lista", back: "Voltar", leave: "Sair",
    more: "Mais 10", save: "Salvar", saving: "Salvando…", save_next: "Salvar e próxima", skip: "Pular",
    saved: "Rótulo salvo.", play: "Tocar", pause: "Pausar", seek: "Posição do áudio", what_listen: "O que ouvir",
    labelled: "com rótulo", progress_aria: "Trecho {progress}", pick_title: "Escolha um trecho",
    pick_body: "Ou comece uma rodada de 10 trechos sem rótulo.", nothing_title: "Nada para pontuar",
    nothing_body: "Não há trechos sem rótulo.", nothing_body_kind: "Não há trechos sem rótulo neste tipo.",
    list_failed: "Não foi possível listar", all_labelled_title: "Tudo com rótulo por aqui",
    all_labelled_body: 'Desligue "só sem rótulo" para rever os trechos já rotulados.',
    none_title: "Nenhum trecho guardado", none_body: "Quando houver gravações deste tipo no servidor, elas aparecem aqui.",
    done_of: "{saved} de {total}", done_labelled: "trechos rotulados", done_skipped_one: ", {n} pulado",
    done_skipped_many: ", {n} pulados",
    "kind.all": "Todos os tipos", "kind.activation": "Ativações", "kind.near_miss": "Quase ativações",
    "kind.barred": "Recusadas", "kind.gate": "Áudio do portão de voz", "kind.session": "Sessões guiadas",
    "chip.all": "Todos", "chip.activation": "Ativações", "chip.near_miss": "Quase", "chip.barred": "Recusadas",
    "chip.gate": "Portão", "chip.session": "Sessões",
    "q.who": "Quem está falando?", "who.owner": "Dono da casa", "who.resident2": "Outro morador",
    "who.visitor": "Visita", "who.tv": "TV ou outro aparelho", "who.nobody": "Ninguém (só ruído)",
    "who.unknown": "Não sei",
    "q.for_her": "A fala era para a Friday?", "for_her.yes": "Sim", "for_her.no": "Não", "for_her.unknown": "Não sei",
    "q.wake_said": 'A pessoa disse "Friday"?', "wake_said.yes": "Sim", "wake_said.no": "Não",
    "wake_said.unknown": "Não sei",
    "q.whole": "O trecho está inteiro?", "whole.whole": "Inteiro", "whole.cut_start": "Cortou o começo",
    "whole.cut_end": "Cortou o final", "whole.tv_attached": "Veio com TV junto", "whole.unknown": "Não sei",
    "src.clip": "Trecho", "src.tail": "Ouvir mais (15 s)", "src.full": "Contexto",
    "err.not_connected": "O servidor da F.R.I.D.A.Y. não está conectado agora.",
    "err.agent_unreachable": "O servidor não respondeu.", "err.not_found": "Este trecho não existe mais no servidor.",
    "err.too_large": "Este trecho é longo demais para tocar aqui.", "err.unauthorized": "Só administradores podem usar esta página.",
    "err.invalid_format": "O servidor recusou o pedido.", "err.default": "Não foi possível falar com o servidor.",
  },
};

export const KINDS = [
  ["", "kind.all"],
  ["activation", "kind.activation"],
  ["near_miss", "kind.near_miss"],
  ["barred", "kind.barred"],
  ["gate", "kind.gate"],
  ["session", "kind.session"],
];

export const QUESTIONS = [
  { key: "who", text: "q.who", options: [
    ["owner", "who.owner"], ["resident2", "who.resident2"], ["visitor", "who.visitor"],
    ["tv", "who.tv"], ["nobody", "who.nobody"], ["unknown", "who.unknown"]] },
  { key: "for_her", text: "q.for_her", options: [
    ["yes", "for_her.yes"], ["no", "for_her.no"], ["unknown", "for_her.unknown"]] },
  { key: "wake_said", text: "q.wake_said", options: [
    ["yes", "wake_said.yes"], ["no", "wake_said.no"], ["unknown", "wake_said.unknown"]] },
  { key: "whole", text: "q.whole", options: [
    ["whole", "whole.whole"], ["cut_start", "whole.cut_start"], ["cut_end", "whole.cut_end"],
    ["tv_attached", "whole.tv_attached"], ["unknown", "whole.unknown"]] },
];

export function kindLabel(kind, t) {
  const hit = KINDS.find(([k]) => k === kind);
  return hit ? t(hit[1]) : String(kind ?? "");
}

// The date in the format of the person's own region ("en-GB" is not "en"); h23, or midnight can show as 24:05.
export function clipTitle(clip, language) {
  const d = new Date(clip.at);
  const when = Number.isNaN(d.getTime()) ? String(clip.at ?? "")
    : d.toLocaleString(language || "en", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
  return when;
}

// The length of a clip, with the decimal mark of the language: "2,5 s" in pt-BR, "2.5 s" in English.
export function secondsText(seconds, language) {
  const mark = pickLanguage(language) === "pt-BR" ? "," : ".";
  return `${String(seconds).replace(".", mark)} s`;
}

export function clipSubtitle(clip, t, language) {
  const parts = [kindLabel(clip.kind, t)];
  if (clip.sat) parts.push(clip.sat);
  if (typeof clip.seconds === "number") parts.push(secondsText(clip.seconds, language));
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

const ERROR_KEYS = {
  not_connected: "err.not_connected", agent_unreachable: "err.agent_unreachable", not_found: "err.not_found",
  too_large: "err.too_large", unauthorized: "err.unauthorized", invalid_format: "err.invalid_format",
};

export function errorText(err, t) {
  return t(ERROR_KEYS[err?.code] ?? "err.default");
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

// Short keys for the filter chips (the long ones stay in KINDS).
export const KIND_CHIPS = {
  "": "chip.all", activation: "chip.activation", near_miss: "chip.near_miss", barred: "chip.barred",
  gate: "chip.gate", session: "chip.session",
};

// Where a clip can be heard from. The clip itself always; its surrounding audio only when the server has it.
export function listenSources(clip, t) {
  const out = [{ key: "clip", label: t("src.clip") }];
  if (clip?.has_context) {
    out.push({ key: "tail", label: t("src.tail"), seconds: 15 });
    out.push({ key: "full", label: t("src.full") });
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
