"""Room wake rates, transcription half (Task 11b, owner 15/12). Runs in friday-asr:1 with no network, started by the
server agent at night (`friday_server_agent.wake_rates`). Reads /job/need.json {"events": [{"f", "t"}]} (ambient file
name and second of a wake-word fire), transcribes ±7 s around each from /g with the local Whisper medium and appends
one line per event to /job/asr.ndjson ({"f", "t", "txt"}) as it goes: a run stopped at the end of the night keeps what
it did. No initial_prompt and no hotwords: with the wake words given in advance Whisper wrote "Sexta-feira" over TV and
silence (15/12). The text stays on the VM, cached per satellite."""
import json, os, wave

import numpy as np
from faster_whisper import WhisperModel

RATE, AROUND = 16000, 7.0


def read(path):
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def window(folder, names, f, t):
    a = read(os.path.join(folder, f))
    ini, fim = int((t - AROUND) * RATE), int((t + AROUND) * RATE)
    i = names.index(f) if f in names else -1
    if ini < 0 and i > 0:  # the call may start in the previous 5-min file
        p = read(os.path.join(folder, names[i - 1]))
        a, ini, fim = np.concatenate([p, a]), ini + len(p), fim + len(p)
    return a[max(0, ini):fim].astype(np.float32) / 32768


def main():
    need = json.load(open("/job/need.json"))["events"]
    names = sorted(n for n in os.listdir("/g") if n.endswith(".wav"))
    m = WhisperModel("medium", device="cpu", compute_type="int8", cpu_threads=2, download_root="/models")
    out = open("/job/asr.ndjson", "a", encoding="utf-8")
    for e in need:
        try:
            x = window("/g", names, e["f"], float(e["t"]))
            segs, _ = m.transcribe(x, language="pt", vad_filter=True, beam_size=5)
            txt = " ".join(s.text.strip() for s in segs)
        except Exception as err:  # noqa: BLE001 - a broken wav must not lose the others
            txt = f"<error {type(err).__name__}>"
        out.write(json.dumps({"f": e["f"], "t": e["t"], "txt": txt}, ensure_ascii=False) + "\n")
        out.flush()
    out.close()


if __name__ == "__main__":
    main()
