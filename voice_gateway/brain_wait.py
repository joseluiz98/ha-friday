"""A short sentence while the brain works for a long time (28/12/2026).

On a satellite, a request to the brain takes 24 s in the middle case, and more than 35 s in 79 of 261 turns. On 27/12
she was silent for 62 s. The light tells that she works, but only to a person who looks at it.

The sentences are fixed, with her voice, and no model writes them: a text to the voice model in the middle of a tool
call can give another call, or nothing. The audio is made once for each voice and speed, and kept in a cache."""
import asyncio
import io
import time
import wave

import anuncios

# (seconds after the request, what she says)
NOTICES = ((5.0, "Deixa eu ver, só um momento."), (30.0, "Ainda estou vendo isso, já te conto."))
JUST_SPOKE_S = 4.0  # she said something by herself a moment ago ("deixa eu ver"): the first sentence adds nothing
RATE = 24000
CHUNK_BYTES = RATE * 2 // 50  # 20 ms, mono


async def audio_of(text, tts, cache, make) -> bytes:
    """PCM 24 kHz mono. `make(tts, text)` calls the speech service when the cache has no file."""
    key = anuncios.chave(tts, "wait\n" + text)  # not the key of an announcement: that file is 48 kHz stereo
    kept = await asyncio.to_thread(cache.ler, key)
    if kept:
        with wave.open(io.BytesIO(kept)) as w:
            return w.readframes(w.getnframes())
    pcm = await make(tts, text)
    file = io.BytesIO()
    with wave.open(file, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    await asyncio.to_thread(cache.gravar, key, file.getvalue())
    return pcm


async def accompany(task, *, audio, say, quiet, muted, last_spoke, notices=NOTICES, sleep=asyncio.sleep,
                    clock=time.monotonic):
    """Runs beside `task` (the request to the brain) and ends with it.
    `audio(text)` gives the PCM, `say(text, pcm)` plays it, `quiet()` = nobody speaks now, `muted()` = say nothing
    any more, `last_spoke()` = when her last speech ended (or None)."""
    began = clock()
    for n, (after, text) in enumerate(notices):
        pcm = None
        try:
            pcm = await audio(text)  # before the moment comes: the first time, the service takes some seconds
        except Exception:  # noqa: BLE001 - no audio, no sentence; the answer of the brain does not depend on it
            pass
        while not task.done() and clock() - began < after:
            await sleep(0.1)
        while not task.done() and not muted() and not quiet():
            await sleep(0.1)
        if task.done() or muted():
            return
        spoke = last_spoke()
        if pcm is None or (n == 0 and spoke is not None and clock() - spoke < JUST_SPOKE_S):
            continue
        await say(text, pcm)
