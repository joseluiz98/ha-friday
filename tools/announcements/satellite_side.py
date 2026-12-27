"""Runs on a satellite: the real AnnouncePlayer, driven by JSON lines on stdin, events on stdout.

The player ends when stdin ends, so a lost ssh link leaves nothing running."""
import asyncio
import json
import os
import sys
import time

FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FOLDER)
from announce_player import AnnouncePlayer  # noqa: E402

DEADLINE_S = 70


def emit(ev, **fields):
    print(json.dumps(dict(ev=ev, **fields)), flush=True)


def note_pid(pid):
    with open(os.path.join(FOLDER, "pids"), "a") as f:
        f.write(f"{pid}\n")


async def note_children(player):
    known = None
    while True:
        if player._proc is not None and player._proc.pid != known:
            known = player._proc.pid
            note_pid(known)
        await asyncio.sleep(0.05)


async def watch(player, n):
    """The start and the end of one playback, as the satellite program sees them."""
    if await player.wait_start(DEADLINE_S):
        emit("start", n=n, t=time.time())
        if await player.wait_end(DEADLINE_S):
            emit("end", n=n, t=time.time())


async def serve(player):
    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    watching = None
    while line := await reader.readline():
        message = json.loads(line)
        cmd = message["cmd"]
        if cmd == "time":
            emit("time", t=time.time())
        elif cmd == "start":
            await player.start()
            emit("started", running=player.running)
        elif cmd == "token":
            emit("token", token=await player.token())  # to the test server only, never to a log
        elif cmd in ("arm", "silence"):
            if watching:
                watching.cancel()
            if cmd == "silence":
                player.silence(message["hold_s"])
            player.arm()  # after a cut: a start from here on is from the new child
            watching = asyncio.create_task(watch(player, message["n"]))
            emit("armed", n=message["n"])
        elif cmd == "quit":
            break


async def main():
    server, name, output = sys.argv[1:4]
    if output != "null":
        sys.exit("refused: the only output of this check is 'null'")
    note_pid(os.getpid())
    player = AnnouncePlayer(os.path.join(FOLDER, "friday-announce-player"), os.path.join(FOLDER, "player"), server,
                            name, port=8949, output=output, log=lambda line: print(line, file=sys.stderr, flush=True))
    children = asyncio.create_task(note_children(player))
    try:
        await asyncio.wait_for(serve(player), DEADLINE_S)
    finally:
        await player.close()
        children.cancel()


asyncio.run(main())
