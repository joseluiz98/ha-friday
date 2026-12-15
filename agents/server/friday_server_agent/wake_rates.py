"""Room wake rates for the voice learning (Task 11b, owner 15/12), computed at night.

After a voice learning the satellite uploads the word's base .onnx and the verifier it just trained
(`POST /v1/training/wake_rates?sat_id=…`, the satellite's OTA bearer, multipart `meta`/`model`/`verifier`). The answer
comes at once: the hours of this satellite's ambient on the VM and whether a job was queued (only with at least
MIN_HOURS; otherwise the old result is dropped, so a later learning never applies a stale rate). During the night
(NIGHT_HOURS, local time) the agent runs the queued jobs one at a time: `wakeword-trainer:1` scores the ambient from
the nightly feature cache (`featcache_nightly.sh`: the extractor ran once per day) at the fixed verifier entry 0.2 for
each word threshold; `friday-asr:1` transcribes ±7 s around each new fire with the local Whisper medium, with no prompt
(a prompt with the words made it write "Sexta-feira" over TV and silence, 15/12). A fire whose text has one of the
satellite's wake words is a call and is dropped. The result (no-word fires per hour by threshold) waits for the next
learning: `GET /v1/training/wake_rates?sat_id=…&word=…`. Transcripts are kept per satellite (only new fires are
transcribed) and follow the 30-day audio retention. Both containers run with no network, read-only, nice 15 inside,
low CPU shares.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from typing import Awaitable, Callable

from aiohttp import web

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
ASR_TIMEOUT_S = 3 * 3600    # medium ~10 s per fire; what is left goes on the next night (the cache keeps the rest)
# how Whisper writes the wake words: the forms of the 14/12 analysis scripts, not widened by hand (owner 15/12)
SPOKEN = {"friday": ("friday", "fraide", "fridei", "fraidei", "frida"),
          "sexta_feira": ("sexta-feira", "sexta feira", "sextafeira")}


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def has_wake_word(text: str, words: list[str]) -> bool:
    t = _norm(text or "")
    for w in words:
        for v in SPOKEN.get(w, (w.replace("_", "-"), w.replace("_", " "))):
            if v in t:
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
    """Moments to transcribe: every fire at any threshold, merged within MERGE_S."""
    out: list[tuple[str, float]] = []
    for f, t in sorted({(x["f"], float(x["t"])) for x in fires}, key=lambda p: _abs(*p)):
        if not out or _abs(f, t) - _abs(*out[-1]) > MERGE_S:
            out.append((f, t))
    return out


def _event_of(f: str, t: float, evs: list[tuple[str, float]]) -> tuple[str, float] | None:
    a = _abs(f, t)
    best = min(evs, key=lambda e: abs(_abs(*e) - a), default=None)
    return best if best is not None and abs(_abs(*best) - a) <= MERGE_S else None


def rates(fires: list[dict], transcripts: dict, words: list[str], hours: float, thresholds=THRESHOLDS) -> dict:
    evs = events(fires)
    out = {"hours": round(float(hours), 1), "rates": {}, "fires": {}, "no_word": {}}
    for lp in thresholds:
        mine = [x for x in fires if abs(float(x["L"]) - lp) < 1e-6]
        merged: list[tuple[str, float]] = []
        for x in sorted(mine, key=lambda x: _abs(x["f"], x["t"])):
            if not merged or _abs(x["f"], x["t"]) - _abs(*merged[-1]) > MERGE_S:
                merged.append((x["f"], float(x["t"])))
        no_word = 0
        for f, t in merged:
            e = _event_of(f, t, evs)
            if not has_wake_word(transcripts.get(key(*e), "") if e else "", words):
                no_word += 1
        k = f"{lp:g}"
        out["fires"][k], out["no_word"][k] = len(merged), no_word
        out["rates"][k] = round(no_word / hours, 4) if hours > 0 else None
    return out


def _name(job: str) -> str:
    return "friday-wake-rates-" + os.path.basename(job)


def _docker(job: str, sat: str, image: str, mounts: list[str], script: str, *args: str, memory: str = "3g") -> list[str]:
    cmd = ["docker", "run", "--rm", "--name", _name(job), "--network", "none", "--read-only", "--tmpfs", "/tmp", "--cpu-shares", "128",
           "--cpus", "2", "--memory", memory, "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "TZ=UTC", "-e", "HF_HUB_OFFLINE=1", "-v", f"{job}:/job"]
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
                   "/code/transcribe_fires.py", memory="4g")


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
        ths = list(THRESHOLDS) + ([float(meta["previous"])] if isinstance(meta.get("previous"), (int, float)) else [])
        with open(os.path.join(job, "model.onnx"), "wb") as f:
            f.write(model)
        with open(os.path.join(job, "verifier.pkl"), "wb") as f:
            f.write(verifier)
        _save(os.path.join(job, "meta.json"), {"thresholds": ths})
        os.chmod(job, 0o755)  # the containers' user reads the job folder
        _run(score_command(job, sat, float(meta.get("voice_threshold") or 0.6)), job, SCORE_TIMEOUT_S)
        scored = _load(os.path.join(job, "fires.json"))
        fires, hours = scored.get("fires") or [], float(scored.get("hours") or 0.0)
        cache_path = os.path.join(STATE, f"{sat}-transcripts.json")
        cache = _load(cache_path)
        need = [{"f": f, "t": t} for f, t in events(fires) if key(f, t) not in cache]
        if need:
            _save(os.path.join(job, "need.json"), {"events": need})
            try:
                _run(asr_command(job, sat), job, ASR_TIMEOUT_S)
            finally:  # what was transcribed stays, even when the night ended first
                for e in read_ndjson(os.path.join(job, "asr.ndjson")):
                    cache[key(e["f"], e["t"])] = e.get("txt") or ""
                amb = set(os.listdir(os.path.join(INCOMING, sat, "gravacoes", "ambiente")))
                _save(cache_path, {k: v for k, v in cache.items() if k.split("@")[0] in amb})  # follows the 30-day audio
            missing = [1 for f, t in events(fires) if key(f, t) not in cache]
            if missing:
                raise RuntimeError(f"{len(missing)} fires not transcribed")
        out = rates(fires, cache, list(meta.get("words") or [meta["word"]]), hours, ths)
        out.update(ok=True, transcribed=len(need), seconds=round(time.monotonic() - t0))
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
    """Queue tonight's job (the newest upload replaces an older one); under MIN_HOURS drop the old result instead."""
    queue, results = queue or QUEUE, results or RESULTS
    word = meta["word"]
    if hours < MIN_HOURS:
        try:
            os.remove(_slot(results, sat, word) + ".json")
        except OSError:
            pass
        return False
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


def run_queued(runner=None, queue: str | None = None, results: str | None = None,
               now: Callable[[], float] = time.time) -> list[str]:
    """Runs every queued job (one at a time) and stores its result; returns the slots done. A failed job stays queued
    for the next night."""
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
        try:
            meta = _load(os.path.join(d, "meta.json"))
            with open(os.path.join(d, "model.onnx"), "rb") as f:
                model = f.read()
            with open(os.path.join(d, "verifier.pkl"), "rb") as f:
                verifier = f.read()
            out = runner(sat, meta, model, verifier)
        except Exception as err:  # noqa: BLE001 - container or file failure: try again next night
            LOG.warning("wake rates for %s failed: %s", slot, type(err).__name__)
            continue
        out = dict(out, computed_at=now(), word=meta.get("word"))
        _save(os.path.join(results, slot + ".json"), out)
        shutil.rmtree(d, ignore_errors=True)
        LOG.info("wake rates for %s: %s h, %s", slot, out.get("hours"), out.get("rates"))
        done.append(slot)
    return done


async def night_loop(period_s: float = 600, hour: Callable[[], int] = lambda: time.localtime().tm_hour,
                     runner=None) -> None:
    while True:
        if hour() in NIGHT_HOURS:
            try:
                await asyncio.to_thread(run_queued, runner)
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
