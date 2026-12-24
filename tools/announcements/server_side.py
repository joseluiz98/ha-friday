"""Runs on the VM, in the gateway image: the real AnnounceStream, driven by JSON lines on stdin, events on stdout."""
import asyncio
import json
import logging
import os
import socket
import sys
import time
import wave

from announce_stream import FORMAT, AnnounceStream, StreamError

FOLDER = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(FOLDER, "state")
DEADLINE_S = 70


def emit(ev, **fields):
    print(json.dumps(dict(ev=ev, **fields)), flush=True)


def silence_wav(seconds):
    """A generated WAV of digital silence: no sound, even on a wrong output."""
    path = os.path.join(FOLDER, f"silence-{seconds}.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(FORMAT.channels)
        w.setsampwidth(FORMAT.bit_depth // 8)
        w.setframerate(FORMAT.sample_rate)
        w.writeframes(bytes(seconds * FORMAT.sample_rate * FORMAT.channels * FORMAT.bit_depth // 8))
    with wave.open(path, "rb") as r:
        return r.readframes(r.getnframes())


def free_port(host):
    for port in range(18937, 18957):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                pass
    raise OSError("no free port")


def state_files():
    """What a new pairing would rewrite."""
    found = {}
    for name in ("players.json", "pairings.json"):
        try:
            found[name] = os.stat(os.path.join(STATE, name)).st_mtime_ns
        except FileNotFoundError:
            found[name] = None
    return found


async def main():
    host, port = sys.argv[1], int(sys.argv[2])
    port = port or free_port(host)
    answers, fetches, tasks = asyncio.Queue(), 0, set()

    async def fetch_player():
        nonlocal fetches
        fetches += 1
        emit("fetch")
        return await answers.get()

    async def ended(playback):
        await asyncio.shield(playback.done)
        emit("done")

    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    before = state_files()
    stream = AnnounceStream(STATE, host, port, fetch_player)
    await stream.start()
    emit("ready", port=port, state=before)
    try:
        async with asyncio.timeout(DEADLINE_S):
            while line := await reader.readline():
                message = json.loads(line)
                cmd = message["cmd"]
                if cmd == "time":
                    emit("time", t=time.time())
                elif cmd == "tokens":
                    answers.put_nowait(message["tokens"])
                elif cmd == "connected":
                    emit("connected", satellites=sorted(stream.connected()))
                elif cmd == "state":
                    emit("state", state=state_files(), fetches=fetches)
                elif cmd == "play":
                    try:
                        playback = await stream.play(message["satellites"], silence_wav(message["seconds"]))
                    except StreamError as error:
                        emit("playing", satellites=[], error=str(error))
                        continue
                    emit("playing", satellites=sorted(playback.satellites), error=None)
                    tasks.add(asyncio.create_task(ended(playback)))
                elif cmd == "quit":
                    break
    finally:
        await stream.close()


logging.basicConfig(level=logging.ERROR, format="server %(name)s: %(message)s")
logging.getLogger("announce_stream").setLevel(logging.WARNING)
asyncio.run(main())
