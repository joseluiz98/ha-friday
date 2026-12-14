// Pure helpers for friday-activations-card (no DOM, unit-tested with node --test).

const CAUSES = { verifier: "verifier", no_voice: "no human voice", patience: "patience" };

export function causeText(cause) {
  return CAUSES[cause] ?? (cause ? String(cause) : "");
}

// Note shown on the card for a non-OK answer of the recording proxy ("" when OK).
export function playNote(status) {
  if (status >= 200 && status < 300) return "";
  if (status === 404) return "recording not ready";
  if (status === 403) return "satellite refused";
  if (status === 502) return "satellite offline";
  return `error ${status}`;
}

export function fmt(x) {
  return x === null || x === undefined || Number.isNaN(Number(x)) ? "—" : Number(x).toFixed(2);
}

const ACTIVATION_RE = /^event\.friday_.*_activation$/;

// Every satellite activation event entity in a hass.states map, sorted.
export function activationEntities(states) {
  return Object.keys(states ?? {}).filter((k) => ACTIVATION_RE.test(k)).sort();
}

// Human label of the satellite behind an entity: device name_by_user, else name, else the entity id.
export function satelliteLabel(hass, entityId) {
  const deviceId = hass?.entities?.[entityId]?.device_id;
  const dev = deviceId ? hass?.devices?.[deviceId] : null;
  return dev?.name_by_user || dev?.name || entityId;
}

const num = (v) => (typeof v === "number" ? v : null);

// resp: compressed history response {entity_id: [{s, a, lu}]}; newest first.
export function rowsFromHistory(resp, entityIds) {
  const rows = [];
  for (const entityId of entityIds) {
    // 22/11: an event entity's state is the event's timestamp. Every entry reload or HA restart passes through
    // `unavailable` and restores the same state, which the history records again: same state = same event.
    const seen = new Set();
    for (const st of resp?.[entityId] ?? []) {
      const when = new Date(st.s);
      if (typeof st.s !== "string" || Number.isNaN(when.getTime()) || seen.has(st.s)) continue;
      seen.add(st.s);
      const a = st.a ?? {};
      rows.push({
        entityId,
        when,
        type: a.event_type ?? "",
        word: a.word ?? null,
        cause: a.cause ?? null,
        score: num(a.score),
        threshold: num(a.threshold),
        voice: num(a.voice),
        voiceThreshold: num(a.voice_threshold),
        verifierScore: num(a.verifier_score),
        whisper: a.whisper ?? null,
        recording: a.recording ?? null,
      });
    }
  }
  return rows.sort((x, y) => y.when - x.when);
}

// --- Context audio (the ~30 s before a clip, `contexto_<clip>`; the satellite writes it next to every kept clip
// except near-misses). The name is derived; whether the file exists comes from the day listing.
const STAMP = /(\d{8})_\d{6}\.wav$/;

export function contextName(recording) {
  if (!recording || recording.startsWith("contexto_") || recording.includes("quase_")) return null;
  return `contexto_${recording}`;
}

export function recordingDay(recording) {
  return STAMP.exec(recording ?? "")?.[1] ?? null;
}

// known: {day: Set(file names)} of the days that could be listed. "unknown" = day not listed (satellite offline):
// the button stays enabled and the click reports the real reason.
export const CONTEXT_YOUNG_MS = 60e3;

// "pending": the clip and its context are written ~1.5 s after the event, so a young row whose day was listed
// without its context is not missing yet (same idea as the "recording not ready" note of Play).
export function contextState(recording, known, whenMs, nowMs) {
  const ctx = contextName(recording);
  if (!ctx) return "none";
  const files = known?.[recordingDay(recording)];
  if (!files) return "unknown";
  if (files.has(ctx)) return "ready";
  return whenMs !== undefined && nowMs - whenMs < CONTEXT_YOUNG_MS ? "pending" : "none";
}

// Inline strings by the user's language (a custom card does not get the integration's translations).
const TEXT = {
  en: { activation_context: "Context", activation_context_missing: "no context recording", activation_context_pending: "context not ready yet" },
  pt: { activation_context: "Contexto", activation_context_missing: "sem áudio de contexto", activation_context_pending: "contexto ainda não está pronto" },
};

export function tr(hass, key) {
  const lang = String(hass?.locale?.language ?? hass?.language ?? "en").toLowerCase();
  return (TEXT[lang.startsWith("pt") ? "pt" : "en"])[key];
}

export const CONTEXT_RETRY_MS = 60e3;

// Which [entityId, day] listings to fetch now. A day is listed when never listed or when it is today (new clips keep
// arriving); a failed listing is not retried for CONTEXT_RETRY_MS. known: {entityId: {day: Set}}, failedAt: {"entity|day": ms}.
export function daysToList(rows, known, failedAt, now, today) {
  const out = new Map();
  for (const r of rows) {
    const day = recordingDay(r.recording);
    if (!day || !contextName(r.recording)) continue;
    const key = `${r.entityId}|${day}`;
    const listed = Boolean(known?.[r.entityId]?.[day]);
    if (listed && day !== today) continue;
    if (now - (failedAt?.[key] ?? -Infinity) < CONTEXT_RETRY_MS) continue;
    out.set(key, [r.entityId, day]);
  }
  return [...out.values()];
}

export function localDay(date) {
  const p = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}${p(date.getMonth() + 1)}${p(date.getDate())}`;
}

export const CONTEXT_PER_SATELLITE = 2;

// Runs `worker(item)` over items with at most `limit` in flight.
export async function pooled(items, limit, worker) {
  const out = [];
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) { const i = next++; out[i] = await worker(items[i]); }
  }));
  return out;
}
