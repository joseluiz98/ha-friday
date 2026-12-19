"""Room wake rates for the voice learning (Task 11b, owner 15/12), computed by the VM at night.

Two loopback calls from the program, both answered at once:
- `POST /v1/local/wake_rates` after a learning approves a word, or in the morning step when the VM measured another
  verifier: the agent uploads that verifier and the word's base model to the VM (`POST /v1/training/wake_rates`, OTA
  bearer, pinned certificate); the VM queues the job for the night and answers the hours of room audio it has.
- `POST /v1/local/wake_rates/result {word}` at the start of the next learning and in the morning step: the VM's last
  result for the word (no-word fires per hour by word threshold).
Files are read only from the models folder. Never raises; never logs the token.
"""
from __future__ import annotations

import json
import logging
import os

LOG = logging.getLogger("friday_satellite_agent.wake_rates")
MODELS = "/home/jose/modelos"
MAX_FILE = 8 << 20
TIMEOUT_S = 120  # the VM only stores the upload; the job runs at night


def _read(path, models_dir: str) -> bytes | None:
    if not isinstance(path, str):
        return None
    real = os.path.realpath(path)
    if os.path.dirname(real) != os.path.realpath(models_dir) or not os.path.isfile(real):
        return None
    if os.path.getsize(real) > MAX_FILE:
        return None
    with open(real, "rb") as f:
        return f.read()


async def upload(updater, body: dict, models_dir: str = MODELS) -> dict:
    try:
        s, token = updater.settings(), updater.token()
        if not (s["url"] and s["fingerprint"] and token):
            return {"ok": False, "error": "no_credentials"}
        model, verifier = _read(body.get("model"), models_dir), _read(body.get("verifier"), models_dir)
        word = body.get("word")
        if model is None or verifier is None or not isinstance(word, str):
            return {"ok": False, "error": "bad_request"}
        meta = {"word": word, "words": [w for w in body.get("words") or [] if isinstance(w, str)],
                "voice_threshold": body.get("voice_threshold")}
        dev = body.get("device")
        if isinstance(dev, str) and dev.strip():
            meta["device"] = dev.strip()[:40]  # the VM's notices name the satellite (owner 16/12)
        prev = body.get("previous")
        if isinstance(prev, (int, float)) and not isinstance(prev, bool):
            meta["previous"] = prev  # the threshold in use gets a rate too (it may be kept)
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("meta", json.dumps(meta))
        form.add_field("model", model, filename="model.onnx", content_type="application/octet-stream")
        form.add_field("verifier", verifier, filename="verifier.pkl", content_type="application/octet-stream")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as http:
            async with http.post(f"{s['url']}/v1/training/wake_rates", params={"sat_id": updater.sat_id},
                                 data=form, headers={"Authorization": f"Bearer {token}"},
                                 ssl=updater.http._ssl(s["fingerprint"])) as r:
                if r.status != 200:
                    return {"ok": False, "error": f"http {r.status}"}
                return await r.json()
    except Exception as err:  # noqa: BLE001 - offline VM, timeout: the program keeps the threshold in use
        LOG.warning("room wake rates failed: %s", type(err).__name__)
        return {"ok": False, "error": type(err).__name__}


async def result(updater, body: dict) -> dict:
    try:
        s, token = updater.settings(), updater.token()
        if not (s["url"] and s["fingerprint"] and token):
            return {"ok": False, "error": "no_credentials"}
        word = body.get("word")
        if not isinstance(word, str):
            return {"ok": False, "error": "bad_request"}
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as http:
            async with http.get(f"{s['url']}/v1/training/wake_rates", params={"sat_id": updater.sat_id, "word": word},
                                headers={"Authorization": f"Bearer {token}"},
                                ssl=updater.http._ssl(s["fingerprint"])) as r:
                if r.status == 404:
                    return {"ok": False, "error": "none"}
                if r.status != 200:
                    return {"ok": False, "error": f"http {r.status}"}
                return await r.json()
    except Exception as err:  # noqa: BLE001
        LOG.warning("room wake rates result failed: %s", type(err).__name__)
        return {"ok": False, "error": type(err).__name__}
