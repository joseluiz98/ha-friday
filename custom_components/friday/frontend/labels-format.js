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

  markSaved() { this.saved += 1; this._advance(); }
  skip() { this.skipped += 1; this._advance(); }

  _advance() {
    this.index += 1;
    this.answers = {};
  }
}
