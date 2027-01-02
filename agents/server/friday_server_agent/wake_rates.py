"""Room wake rates for the voice learning (Task 11b, owner 15/12), measured every night.

After a voice learning the satellite uploads the word's base .onnx and the verifier it just trained
(`POST /v1/training/wake_rates?sat_id=…`, the satellite's OTA bearer, multipart `meta`/`model`/`verifier`). The answer
comes at once: the hours of this satellite's ambient on the VM. The upload replaces the satellite's slot for that word
and drops the old result (it was measured with the old verifier). Every night (NIGHT_HOURS, local time) the agent runs
each slot once: `wakeword-trainer:1` scores the ambient from the nightly feature cache (`featcache_nightly.sh`: the
extractor ran once per day) at the fixed verifier entry 0.2 for each word threshold; `friday-asr:1` judges each new
fire moment with the local Whisper medium (`judge_fires.py`: the sum of the forced log-probabilities of the word's
spoken forms over −1.5 s/+0.5 s, no prompt). A fire whose score reaches the word's CUT is a call. From the no-word
fires per hour and the calls woken per threshold, `choose` gives the threshold the satellite applies in the morning
and at a voice learning (owner rule, 15/12).
The proposal also says how firmly the data support the choice (`support`: the rule run again on resampled days);
the satellite keeps its value while a move is not clear. Each night writes one line to the decision log
(`voice_decisions`, process `wake_threshold`) and the brake or "not judged" notice once. Scores are cached per satellite (only new fires are judged) and follow the 30-day audio
retention. Both containers run with no network, read-only, nice 15 inside, low CPU shares.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from typing import Awaitable, Callable

from aiohttp import web

from . import satellite_names

LOG = logging.getLogger("friday_server_agent.wake_rates")
INCOMING = os.environ.get("FRIDAY_WAKEWORD_INCOMING", "/srv/wakeword-data/incoming")
FEATCACHE = os.environ.get("FRIDAY_WWT_CACHE", "/srv/wwt-featcache")
WWT_CODE = os.environ.get("FRIDAY_WWT_CODE", "/opt/friday/wwt/training")
ASR_CODE = os.environ.get("FRIDAY_ASR_CODE", "/opt/friday/asr")
ASR_MODELS = os.environ.get("FRIDAY_ASR_MODELS", "/var/cache/friday-asr")
STATE = os.environ.get("FRIDAY_WAKE_RATES_STATE", "/srv/friday/state/wake-rates")
WORK = os.environ.get("FRIDAY_WAKE_RATES_WORK", "/var/tmp/friday-wake-rates")
SAT_ID = re.compile(r"^sat-[0-9a-f]{6}$")
WORD = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
THRESHOLDS = (0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.7)   # = verificador.LIMIARES_PALAVRA on the satellite
MIN_HOURS = 34              # = verificador.MIN_HORAS_AMBIENTE
NIGHT_HOURS = range(1, 6)   # 01:00–05:59 local; the house sleeps and the nightly cache (03:30/07:00) is not running yet
QUEUE = os.environ.get("FRIDAY_WAKE_RATES_QUEUE", "/srv/friday/state/wake-rates/queue")
RESULTS = os.environ.get("FRIDAY_WAKE_RATES_RESULTS", "/srv/friday/state/wake-rates/results")
MERGE_S = 6.0
MAX_UPLOAD = 20 << 20
SCORE_TIMEOUT_S = 1800      # 309 h of MK2 ambient scored in 112 s (15/12)
ASR_TIMEOUT_S = 3 * 3600    # medium ~9 s per fire; what is left goes on the next night (the cache keeps the rest)
# The judge's cut per word: sum of forced log-probabilities on the short crop (judge_fires.py). "friday": chosen on the
# owner's 14/12 labels (75 calls, 31 TV fires), with judge_fires.py itself: leave-one-out 72/75 calls kept, 30/31 TV
# rejected; at the cut on the whole set 70/75 and 31/31. A word with no cut has no labels yet ("sexta_feira"): its
# scores are kept, but the rule does not run for it.
CUTS = {"friday": -8.41}
CEILING_PER_H = 0.03        # no-word fires per hour (owner, 15/12)
MIN_RECALL = 0.95           # brake: highest threshold that still wakes 95% of the night's calls (owner 16/12; was 90%)
SUPPORT_RESAMPLES = 1000
SUPPORT_SEED = 26122026     # fixed: the same data always give the same support
SPOKEN_NAME = {"friday": "Friday", "sexta_feira": "Sexta-feira"}


def is_call(scores: dict | None, words: list[str]) -> bool:
    """A fire is a call when one of the satellite's words with a cut scores at or above it."""
    for w in words:
        v = (scores or {}).get(w)
        if w in CUTS and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= CUTS[w]:
            return True
    return False


def key(f: str, t: float) -> str:
    return f"{f}@{round(float(t), 2)}"


def _abs(f: str, t: float) -> float:
    m = re.search(r"(\d{8})_(\d{6})", f)
    if not m:
        return t
    tm = time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    return time.mktime(tm) + t


def events(fires: list[dict]) -> list[tuple[str, float]]:
    """Moments to judge: every fire at any threshold, merged within MERGE_S."""
    out: list[tuple[str, float]] = []
    for f, t in sorted({(x["f"], float(x["t"])) for x in fires}, key=lambda p: _abs(*p)):
        if not out or _abs(f, t) - _abs(*out[-1]) > MERGE_S:
            out.append((f, t))
    return out


def _event_of(f: str, t: float, evs: list[tuple[str, float]]) -> tuple[str, float] | None:
    a = _abs(f, t)
    best = min(evs, key=lambda e: abs(_abs(*e) - a), default=None)
    return best if best is not None and abs(_abs(*best) - a) <= MERGE_S else None


def _merged(fires: list[dict], lp: float) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for x in sorted((x for x in fires if abs(float(x["L"]) - lp) < 1e-6), key=lambda x: _abs(x["f"], x["t"])):
        if not out or _abs(x["f"], x["t"]) - _abs(*out[-1]) > MERGE_S:
            out.append((x["f"], float(x["t"])))
    return out


def _day(f: str) -> str:
    m = re.search(r"(\d{8})_", f)
    return m.group(1) if m else ""


def _once(ths) -> list[float]:
    return list({f"{float(lp):g}": float(lp) for lp in ths}.values())


def rates(fires: list[dict], scores: dict, words: list[str], hours: float, thresholds=THRESHOLDS,
          hours_by_day: dict | None = None) -> dict:
    """No-word fires per hour and calls woken, per threshold. The calls are the fire moments (any threshold) that the
    judge marks; a call is woken at a threshold when that threshold fires within MERGE_S of it. With `hours_by_day`
    (from the scoring script) the result also has `by_day`: the same counts per day of audio, a call on the day of its
    event's file and a no-word fire on the day of its own file."""
    thresholds = _once(thresholds)  # a repeated one would count twice in `by_day`
    evs = events(fires)
    calls = [e for e in evs if is_call(scores.get(key(*e)), words)]
    out = {"hours": round(float(hours), 1), "rates": {}, "fires": {}, "no_word": {}, "woken": {}, "calls": len(calls)}
    by_day = None
    if isinstance(hours_by_day, dict) and hours_by_day:
        by_day = collections.defaultdict(lambda: {"hours": 0.0, "calls": 0, "woken": {}, "no_word": {}})
        for d, h in hours_by_day.items():
            by_day[d]["hours"] = float(h)
        for e in calls:
            by_day[_day(e[0])]["calls"] += 1
    for lp in thresholds:
        k = f"{lp:g}"
        merged = _merged(fires, lp)
        no_word, hit = 0, set()
        for f, t in merged:
            e = _event_of(f, t, evs)
            if e is not None and is_call(scores.get(key(*e)), words):
                hit.add(e)
            else:
                no_word += 1
                if by_day is not None:
                    by_day[_day(f)]["no_word"][k] = by_day[_day(f)]["no_word"].get(k, 0) + 1
        if by_day is not None:
            for e in hit:
                by_day[_day(e[0])]["woken"][k] = by_day[_day(e[0])]["woken"].get(k, 0) + 1
        out["fires"][k], out["no_word"][k] = len(merged), no_word
        out["woken"][k] = len(hit)
        out["rates"][k] = round(no_word / hours, 4) if hours > 0 else None
    if by_day is not None:
        out["by_day"] = dict(by_day)
    return out


def _at(d: dict, lp: float):
    for k, v in (d or {}).items():
        try:
            if abs(float(k) - lp) < 1e-6:
                return v
        except (TypeError, ValueError):
            continue
    return None


def _select(rate_by: dict, woken_by: dict, calls: int, ths: list[float]) -> tuple[float, bool] | None:
    """The ceiling and brake selection, for the night's counts and for each resample: (threshold, braked), or None
    when no threshold wakes MIN_RECALL of the calls. `ths` in ascending order."""
    ok = [lp for lp in ths if (_at(woken_by, lp) or 0) >= MIN_RECALL * calls]
    if not ok:
        return None
    brake = max(ok)
    target = next((lp for lp in ths if isinstance(_at(rate_by, lp), (int, float))
                   and _at(rate_by, lp) <= CEILING_PER_H), None)
    braked = target is None or target > brake
    return (brake if braked else target), braked


def support(by_day: dict, ths: list[float]) -> dict | None:
    """Share of the resamples of the days (with replacement, as many days as there are) in which the rule picks each
    threshold. A resample with no call, no hour or no threshold does not count. None when none counts."""
    days = [by_day[d] for d in sorted(by_day)]
    keys = [f"{lp:g}" for lp in ths]
    rng = random.Random(SUPPORT_SEED)
    wins: collections.Counter = collections.Counter()
    for _ in range(SUPPORT_RESAMPLES):
        pick = rng.choices(days, k=len(days))
        calls, hours = sum(d["calls"] for d in pick), sum(d["hours"] for d in pick)
        if not calls or hours <= 0:
            continue
        woken = {k: sum(d["woken"].get(k, 0) for d in pick) for k in keys}
        per_h = {k: round(sum(d["no_word"].get(k, 0) for d in pick) / hours, 4) for k in keys}
        chosen = _select(per_h, woken, calls, ths)
        if chosen is not None:
            wins[chosen[0]] += 1
    total = sum(wins.values())
    return {f"{lp:g}": round(n / total, 3) for lp, n in sorted(wins.items())} if total else None


def choose(r: dict, word: str, thresholds=THRESHOLDS) -> dict:
    """Owner rule (15/12): start from the lowest threshold and rise only while the no-word fires per hour are above
    CEILING_PER_H, only as far as needed; never above the brake, the highest threshold that still wakes MIN_RECALL
    of the calls the judge found (owner 16/12: 95%). Target above the brake: stop at the brake (`braked`). Returns
    {"threshold", "reason", "rate", "woken", "calls", "braked"}; threshold None = keep the value in use. With the
    per-day counts in `r` and a threshold chosen, also "support" (see `support`)."""
    out = {"threshold": None, "rate": None, "woken": None, "calls": r.get("calls"), "braked": False}
    if word not in CUTS:
        return dict(out, reason="not_judged")
    if float(r.get("hours") or 0) < MIN_HOURS:
        return dict(out, reason="room_audio")
    calls = int(r.get("calls") or 0)
    if calls == 0:
        return dict(out, reason="no_calls")  # the brake cannot be measured: nothing moves
    ths = sorted(thresholds)
    chosen = _select(r.get("rates"), r.get("woken"), calls, ths)
    if chosen is None:
        return dict(out, reason="no_calls")
    lp, braked = chosen
    out = dict(out, threshold=lp, rate=_at(r.get("rates"), lp), woken=_at(r.get("woken"), lp), braked=braked,
               reason="brake" if braked else "ceiling")
    shares = support(r["by_day"], ths) if r.get("by_day") else None
    return dict(out, support=shares) if shares else out


def _name(job: str) -> str:
    return "friday-wake-rates-" + os.path.basename(job)


def _docker(job: str, sat: str, image: str, mounts: list[str], script: str, *args: str, memory: str = "3g") -> list[str]:
    cmd = ["docker", "run", "--rm", "--name", _name(job), "--network", "none", "--read-only", "--tmpfs", "/tmp", "--cpu-shares", "128",
           "--cpus", "2", "--memory", memory, "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "TZ=UTC", "-e", "ORT_DISABLE_TELEMETRY=1", "-e", "HF_HUB_OFFLINE=1", "-v", f"{job}:/job"]
    for m in mounts:
        cmd += ["-v", m]
    return cmd + ["--entrypoint", "nice", image, "-n", "15", "python", script, *args]


def score_command(job: str, sat: str, voice: float) -> list[str]:
    amb = os.path.join(INCOMING, sat, "gravacoes", "ambiente")
    return _docker(job, sat, "wakeword-trainer:1", [f"{FEATCACHE}:/fc:ro", f"{amb}:/g:ro", f"{WWT_CODE}:/code:ro"],
                   "/code/wake_rates_score.py", sat, str(voice))


def asr_command(job: str, sat: str) -> list[str]:
    amb = os.path.join(INCOMING, sat, "gravacoes", "ambiente")
    return _docker(job, sat, "friday-asr:1", [f"{ASR_MODELS}:/models:ro", f"{amb}:/g:ro", f"{ASR_CODE}:/code:ro"],
                   "/code/judge_fires.py", memory="4g")


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_ndjson(path: str) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue  # the last line of a stopped run may be cut
                if isinstance(d, dict) and "f" in d and "t" in d:
                    out.append(d)
    except OSError:
        pass
    return out


def _run(cmd: list[str], job: str, timeout: float) -> None:
    """A timeout stops the container too (killing the docker client alone leaves it running)."""
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", _name(job)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise


def run_job(sat: str, meta: dict, model: bytes, verifier: bytes) -> dict:
    """Blocking: two containers, then the count. Never leaves the uploaded files behind."""
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    job = tempfile.mkdtemp(prefix=f"{sat}-", dir=WORK)
    t0 = time.monotonic()
    try:
        ths = _once(list(THRESHOLDS) + ([meta["previous"]] if isinstance(meta.get("previous"), (int, float)) else []))
        with open(os.path.join(job, "model.onnx"), "wb") as f:
            f.write(model)
        with open(os.path.join(job, "verifier.pkl"), "wb") as f:
            f.write(verifier)
        _save(os.path.join(job, "meta.json"), {"thresholds": ths})
        os.chmod(job, 0o755)  # the containers' user reads the job folder
        _run(score_command(job, sat, float(meta.get("voice_threshold") or 0.6)), job, SCORE_TIMEOUT_S)
        scored = _load(os.path.join(job, "fires.json"))
        fires, hours = scored.get("fires") or [], float(scored.get("hours") or 0.0)
        cache_path = os.path.join(STATE, f"{sat}-judge.json")
        cache = _load(cache_path)
        need = [{"f": f, "t": t} for f, t in events(fires) if key(f, t) not in cache]
        if need:
            _save(os.path.join(job, "need.json"), {"events": need})
            try:
                _run(asr_command(job, sat), job, ASR_TIMEOUT_S)
            finally:  # what was judged stays, even when the night ended first
                for e in read_ndjson(os.path.join(job, "judge.ndjson")):
                    if isinstance(e.get("scores"), dict):
                        cache[key(e["f"], e["t"])] = e["scores"]
                amb = set(os.listdir(os.path.join(INCOMING, sat, "gravacoes", "ambiente")))
                _save(cache_path, {k: v for k, v in cache.items() if k.split("@")[0] in amb})  # follows the 30-day audio
            missing = [1 for f, t in events(fires) if key(f, t) not in cache]
            if missing:
                raise RuntimeError(f"{len(missing)} fires not judged")
        out = rates(fires, cache, list(meta.get("words") or [meta["word"]]), hours, ths, scored.get("hours_by_day"))
        out.update(ok=True, judged=len(need), seconds=round(time.monotonic() - t0))
        return out
    finally:
        shutil.rmtree(job, ignore_errors=True)


_DAY = re.compile(r"^amb\d{8}_(sat-[0-9a-f]{6})\.json$")


def ambient_hours(sat: str, featcache: str | None = None, incoming: str | None = None) -> float:
    """Hours of this satellite's ambient that a job would score: whole-day caches whose wav is still here."""
    featcache, incoming = featcache or FEATCACHE, incoming or INCOMING
    try:
        wavs = set(os.listdir(os.path.join(incoming, sat, "gravacoes", "ambiente")))
        names = sorted(n for n in os.listdir(featcache) if (m := _DAY.match(n)) and m.group(1) == sat)
    except OSError:
        return 0.0
    total = 0.0
    for n in names:
        for it in _load(os.path.join(featcache, n)).get("arquivos") or []:
            if isinstance(it, dict) and it.get("nome") in wavs and it.get("passos"):
                total += float(it.get("dur") or 0) / 3600
    return total


def _slot(root: str, sat: str, word: str) -> str:
    return os.path.join(root, f"{sat}__{word}")


def queue_job(sat: str, meta: dict, model: bytes, verifier: bytes, hours: float,
              queue: str | None = None, results: str | None = None) -> bool:
    """The newest upload replaces the satellite's slot for the word and drops its old result (measured with the old
    verifier). The slot stays: it runs again every night. `hours` only goes back to the satellite (the night job
    counts again and, under MIN_HOURS, keeps the value in use)."""
    queue, results = queue or QUEUE, results or RESULTS
    word = meta["word"]
    try:
        os.remove(_slot(results, sat, word) + ".json")
    except OSError:
        pass
    d = _slot(queue, sat, word)
    tmp = f"{d}.new{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, mode=0o700)
    for name, data in (("model.onnx", model), ("verifier.pkl", verifier)):
        with open(os.path.join(tmp, name), "wb") as f:
            f.write(data)
    _save(os.path.join(tmp, "meta.json"), meta)
    shutil.rmtree(d, ignore_errors=True)
    os.replace(tmp, d)
    return True


def result_of(sat: str, word: str, results: str | None = None) -> dict | None:
    r = _load(_slot(results or RESULTS, sat, word) + ".json")
    return r or None


def _night_of(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _device(sat: str, meta: dict) -> str:
    """The satellite's name for the owner: the room the Pi sent with the upload, else the name given in Home Assistant,
    else the id."""
    return satellite_names.naming(sat, meta.get("device"))


def _notices(outbox, sat: str, word: str, out: dict, results: str, device: str | None = None) -> None:
    """Brake and "not judged": one notice per episode and slot; the episode ends when the state changes."""
    path = os.path.join(results, "notified.json")
    seen = _load(path)
    slot = f"{sat}__{word}"
    p = out.get("proposal") or {}
    state = "brake" if p.get("braked") else ("not_judged" if p.get("reason") == "not_judged" else None)
    if seen.get(slot) == state:
        return
    name = SPOKEN_NAME.get(word, word)
    if outbox is not None and state == "brake":
        outbox.add("wake_threshold_braked", {"device": device or sat, "word": name, "threshold": p.get("threshold"),
                                             "rate": p.get("rate")})
    elif outbox is not None and state == "not_judged":
        outbox.add("wake_threshold_not_judged", {"device": device or sat, "word": name})
    if state is None:
        seen.pop(slot, None)
    else:
        seen[slot] = state
    _save(path, seen)


def _log(sat: str, meta: dict, out: dict) -> None:
    from . import voice_decisions
    p = out.get("proposal") or {}
    shares = p.get("support")
    try:
        voice_decisions.record(
            "wake_threshold", sat, meta.get("previous"), p.get("threshold"),
            {"word": meta.get("word"), "hours": out.get("hours"), "rate": p.get("rate"), "calls": p.get("calls"),
             "woken": p.get("woken"), "braked": bool(p.get("braked")), "judged": out.get("judged"),
             "support": " ".join(f"{k}:{v}" for k, v in shares.items()) if shares else None},
            False, f"{p.get('reason')}; the satellite applies it in the morning if the support is enough")
    except (OSError, ValueError) as err:
        LOG.warning("wake rates: decision not logged (%s)", type(err).__name__)


def run_queued(runner=None, queue: str | None = None, results: str | None = None,
               now: Callable[[], float] = time.time, outbox=None) -> list[str]:
    """Runs each slot once per night (one at a time), stores the result with the rule's proposal, logs the decision
    and sends the notices; returns the slots done. A failed slot is tried again on the next pass."""
    queue, results = queue or QUEUE, results or RESULTS
    runner = runner or run_job
    done = []
    try:
        slots = sorted(n for n in os.listdir(queue) if "__" in n and ".new" not in n)
    except OSError:
        return done
    for slot in slots:
        d = os.path.join(queue, slot)
        sat, _ = slot.split("__", 1)
        old = _load(os.path.join(results, slot + ".json"))
        if old.get("computed_at") and _night_of(float(old["computed_at"])) == _night_of(now()):
            continue  # already measured tonight
        try:
            meta = _load(os.path.join(d, "meta.json"))
            with open(os.path.join(d, "model.onnx"), "rb") as f:
                model = f.read()
            with open(os.path.join(d, "verifier.pkl"), "rb") as f:
                verifier = f.read()
            out = runner(sat, meta, model, verifier)
        except Exception as err:  # noqa: BLE001 - container or file failure: try again on the next pass
            LOG.warning("wake rates for %s failed: %s", slot, type(err).__name__)
            continue
        word = meta.get("word")
        out = dict(out, computed_at=now(), word=word, proposal=choose(out, word),
                   verifier_sha256=hashlib.sha256(verifier).hexdigest())
        _save(os.path.join(results, slot + ".json"), out)
        _log(sat, meta, out)
        _notices(outbox, sat, word, out, results, _device(sat, meta))
        LOG.info("wake rates for %s: %s h, %s, proposal %s", slot, out.get("hours"), out.get("rates"),
                 out["proposal"].get("threshold"))
        done.append(slot)
    return done


async def night_loop(outbox=None, period_s: float = 600, hour: Callable[[], int] = lambda: time.localtime().tm_hour,
                     runner=None) -> None:
    while True:
        if hour() in NIGHT_HOURS:
            try:
                await asyncio.to_thread(run_queued, runner, outbox=outbox)
            except Exception as err:  # noqa: BLE001
                LOG.warning("wake rates night run failed: %s", type(err).__name__)
        await asyncio.sleep(period_s)


def add_routes(app: web.Application, check: Callable[[str, str], bool], queue: str | None = None,
               results: str | None = None, hours_of: Callable[[str], float] | None = None) -> None:
    hours_of = hours_of or ambient_hours

    def _auth(request) -> str | None:
        sat = request.query.get("sat_id", "")
        h = request.headers.get("Authorization", "")
        return sat if SAT_ID.match(sat) and check(sat, h[7:] if h.startswith("Bearer ") else "") else None

    async def upload(request: web.Request) -> web.Response:
        sat = _auth(request)
        if sat is None:
            return web.Response(status=401)
        try:  # streamed with our own cap (the app's 1 MB body limit is for the small JSON routes)
            parts, total = {}, 0
            reader = await request.multipart()
            while (part := await reader.next()) is not None:
                data = bytearray()
                while chunk := await part.read_chunk(1 << 16):
                    total += len(chunk)
                    if total > MAX_UPLOAD:
                        raise ValueError("too large")
                    data += chunk
                parts[part.name] = bytes(data)
            meta = json.loads(parts["meta"])
            model, verifier = parts["model"], parts["verifier"]
        except Exception:  # noqa: BLE001 - malformed or oversized form
            return web.json_response({"ok": False, "error": "form"}, status=400)
        words = meta.get("words") if isinstance(meta, dict) else None
        if not (isinstance(meta, dict) and isinstance(meta.get("word"), str) and WORD.match(meta["word"])
                and isinstance(words, list) and all(isinstance(w, str) and WORD.match(w) for w in words)
                and model and verifier):
            return web.json_response({"ok": False, "error": "form"}, status=400)
        hours = round(await asyncio.to_thread(hours_of, sat), 1)
        queued = await asyncio.to_thread(queue_job, sat, meta, model, verifier, hours, queue, results)
        LOG.info("wake rates for %s/%s: %s h of ambient, queued=%s", sat, meta["word"], hours, queued)
        return web.json_response({"ok": True, "queued": queued, "hours": hours, "min_hours": MIN_HOURS})

    async def result(request: web.Request) -> web.Response:
        sat = _auth(request)
        if sat is None:
            return web.Response(status=401)
        word = request.query.get("word", "")
        if not WORD.match(word):
            return web.json_response({"ok": False, "error": "word"}, status=400)
        r = await asyncio.to_thread(result_of, sat, word, results)
        return web.json_response(r if r else {"ok": False, "error": "none"}, status=200 if r else 404)

    app.router.add_post("/v1/training/wake_rates", upload)
    app.router.add_get("/v1/training/wake_rates", result)
