"""Room wake rates, scoring half (Task 11b, owner 15/12). Runs in wakeword-trainer:1 with no network, started by the
server agent (`friday_server_agent.wake_rates`) after a satellite's voice learning:

  wake_rates_score.py <sat_id> <voice_threshold>     reads /job/{meta.json,model.onnx,verifier.pkl}, writes /job/fires.json
(`hours`, `hours_by_day` = {"YYYYMMDD": hours} by the date in the ambient file name, and `fires`).

Reuses the nightly feature cache (featcache_nightly.sh: the expensive extractor ran once per day of ambient), so only
the word head and the verifier run here. For every whole-day cache of this satellite whose wav is still on the VM
(30-day retention), each 80 ms frame gets the base score; from the fixed verifier entry (0.2) the verifier's score
replaces it, as on the satellite (`palavra_modelo.entrada_do_verificador`); the satellite's detector (one fire per
crossing, re-armed under 0.2, voice gate over the last 6 frames) gives the fire times at each word threshold."""
import collections, json, os, re, sys

ENTRY, REARM, STEP, VOICE_WINDOW = 0.2, 0.2, 0.08, 6
_DAY = re.compile(r"^amb\d{8}_(sat-[0-9a-f]{6})\.json$")


def day_caches(names, sat):
    return sorted(n for n in names if (m := _DAY.match(n)) and m.group(1) == sat)


def composite(base, verifier_scores):
    return [verifier_scores.get(k, b) if b >= ENTRY else b for k, b in enumerate(base)]


def voice_window(vad, n=VOICE_WINDOW):
    d, out = collections.deque(maxlen=n), []
    for v in vad:
        d.append(float(v))
        out.append(max(d))
    return out


def fire_times(scores, voice, threshold, voice_threshold):
    """DetectorPalavra (patience 1): fires once when score >= threshold with voice; re-arms below REARM."""
    out, armed = [], True
    for k, (s, v) in enumerate(zip(scores, voice)):
        if s < REARM:
            armed = True
        elif armed and s >= threshold and v >= voice_threshold:
            armed = False
            out.append(round(k * STEP, 2))
    return out


def day_of(name):
    m = re.search(r"(\d{8})_", name)
    return m.group(1) if m else ""


def main(sat, voice_threshold, job="/job", audio="/g", cache_dir="/fc"):
    import pickle
    import numpy as np
    import onnxruntime as ort
    sys.path.insert(0, "/code")
    import featcache as fc
    meta = json.load(open(os.path.join(job, "meta.json")))
    ths = [float(x) for x in meta["thresholds"]]
    so = ort.SessionOptions(); so.intra_op_num_threads = 2; so.inter_op_num_threads = 1
    s = ort.InferenceSession(os.path.join(job, "model.onnx"), so, providers=["CPUExecutionProvider"])
    ver = pickle.load(open(os.path.join(job, "verifier.pkl"), "rb"))
    wavs = set(os.listdir(audio))
    hours, by_day, fires = 0.0, collections.defaultdict(float), []
    for name in day_caches(os.listdir(cache_dir), sat):
        stem = os.path.join(cache_dir, name[:-5])
        cache = json.load(open(stem + ".json"))
        emb = np.load(stem + ".emb.npy", mmap_mode="r"); vad = np.load(stem + ".vad.npy")
        for it in cache["arquivos"]:
            if it["nome"] not in wavs or not it["passos"]:
                continue
            hours += float(it["dur"]) / 3600
            by_day[day_of(it["nome"])] += float(it["dur"]) / 3600
            w = fc.janelas(emb, it["linha0"], it["passos"])
            base = np.concatenate([s.run(None, {s.get_inputs()[0].name: np.ascontiguousarray(w[i:i + 8192])})[0].reshape(-1)
                                   for i in range(0, len(w), 8192)])
            ks = np.nonzero(base >= ENTRY)[0]
            vs = {}
            if len(ks):
                p = ver.predict_proba(np.ascontiguousarray(w[ks]))[:, -1]
                vs = {int(k): float(x) for k, x in zip(ks, p)}
            sc = composite([float(b) for b in base], vs)
            vz = voice_window(vad[it["vad0"]:it["vad0"] + it["passos"]])
            for th in ths:
                for t in fire_times(sc, vz, th, voice_threshold):
                    fires.append({"L": th, "f": it["nome"], "t": float(t)})
    with open(os.path.join(job, "fires.json"), "w") as f:
        json.dump({"hours": float(hours), "hours_by_day": by_day, "fires": fires}, f)


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]))
