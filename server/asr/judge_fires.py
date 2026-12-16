"""Room wake rates, judge half (Task 11b, owner 15/12). Runs in friday-asr:1 with no network, started by the server
agent at night (`friday_server_agent.wake_rates`). Reads /job/need.json {"events": [{"f", "t"}]} (ambient file name
and second of a wake-word fire) and, for each, scores how likely each wake word was said: the local Whisper medium
encodes −1.5 s/+0.5 s around the fire, and the decoder gives the sum of the log-probabilities of the word's spoken
forms forced after the start of a transcript (no prompt, no hotwords); the best form counts. Appends one line per event
to /job/judge.ndjson ({"f", "t", "scores": {word: float}}) as it goes: a run stopped at the end of the night keeps
what it did. No text is written. Chosen on the owner's 14/12 labels over transcription (medium without prompt kept
58/75 calls; this score keeps 72/75 with 30/31 TV fires rejected, leave-one-out)."""
import json, os, wave

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import pad_or_trim
from faster_whisper.tokenizer import Tokenizer

RATE, BEFORE, AFTER = 16000, 1.5, 0.5
FORMS = {"friday": (" Friday", "Friday"), "sexta_feira": (" Sexta-feira", "Sexta-feira")}


def read(path):
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def window(folder, names, f, t):
    a = read(os.path.join(folder, f))
    ini, fim = int((t - BEFORE) * RATE), int((t + AFTER) * RATE)
    i = names.index(f) if f in names else -1
    if ini < 0 and i > 0:  # the call may start in the previous 5-min file
        p = read(os.path.join(folder, names[i - 1]))
        a, ini, fim = np.concatenate([p, a]), ini + len(p), fim + len(p)
    return a[max(0, ini):fim].astype(np.float32) / 32768


def forced(model, enc, prompt, ids):
    """Sum of log P(ids[j] | prompt + ids[:j]). logits[0][j] predicts ids[j]; max_length counts the prompt and
    needs room for one more step, or the last position is not returned."""
    r = model.model.generate(enc, [prompt + ids], max_length=len(prompt) + len(ids) + 2, return_logits_vocab=True,
                             beam_size=1)[0]
    total = 0.0
    for j, tid in enumerate(ids):
        x = np.asarray(r.logits[0][j], dtype=np.float64).reshape(-1)
        x = x - x.max()
        total += float(x[tid] - np.log(np.exp(x).sum()))
    return total


def main():
    need = json.load(open("/job/need.json"))["events"]
    names = sorted(n for n in os.listdir("/g") if n.endswith(".wav"))
    m = WhisperModel("medium", device="cpu", compute_type="int8", cpu_threads=2, download_root="/models")
    tok = Tokenizer(m.hf_tokenizer, True, task="transcribe", language="pt")
    prompt = list(tok.sot_sequence) + [tok.no_timestamps]
    forms = {w: [tok.encode(v) for v in vs] for w, vs in FORMS.items()}
    out = open("/job/judge.ndjson", "a", encoding="utf-8")
    for e in need:
        try:
            x = window("/g", names, e["f"], float(e["t"]))
            enc = m.encode(pad_or_trim(m.feature_extractor(x)))
            scores = {w: round(max(forced(m, enc, prompt, ids) for ids in idss), 3) for w, idss in forms.items()}
        except Exception as err:  # noqa: BLE001 - a broken wav must not lose the others
            out.write(json.dumps({"f": e["f"], "t": e["t"], "error": type(err).__name__}) + "\n")
            out.flush()
            continue
        out.write(json.dumps({"f": e["f"], "t": e["t"], "scores": scores}) + "\n")
        out.flush()
    out.close()


if __name__ == "__main__":
    main()
