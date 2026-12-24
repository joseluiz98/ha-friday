"""Runs where silent_check.sh runs: starts the server on the VM and a player on each satellite over ssh, and judges.

Prints one line for each of the six checks. A pairing token passes through this process in memory only."""
import argparse
import asyncio
import json
import shlex
import sys
import time

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5"]
SIDS = ("sat-a", "sat-b")
CHECKS = ("both pair", "both start", "one silenced, the other ends", "silenced one is back and gets no audio",
          "second announcement has both", "both connect again after a server restart")
DEADLINE_S = 50
START_SPREAD_S = 1.0
FIRST_S, SECOND_S = 8, 2  # seconds of audio
CUT_AFTER_S, HOLD_S, BACK_S = 1.5, 1.0, 4.0


class Remote:
    """One helper over ssh. Each event waits in the queue of its name."""

    def __init__(self, label):
        self.label, self.queues, self.offset = label, {}, 0.0
        self.on_event, self.proc = {}, None

    async def start(self, target, command):
        self.proc = await asyncio.create_subprocess_exec(
            *SSH, target, command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        while line := await self.proc.stdout.readline():
            try:
                message = json.loads(line)
                name = message["ev"]
            except (ValueError, TypeError, KeyError):
                continue
            if name in self.on_event:
                self.on_event[name]()
            else:
                self.queue(name).put_nowait(message)
        for queue in self.queues.values():
            queue.put_nowait(None)

    def queue(self, name):
        return self.queues.setdefault(name, asyncio.Queue())

    async def send(self, cmd, **fields):
        self.proc.stdin.write((json.dumps(dict(cmd=cmd, **fields)) + "\n").encode())
        await self.proc.stdin.drain()

    async def get(self, name, timeout=10.0):
        if self.reader.done() and self.queue(name).empty():
            raise RuntimeError(f"{self.label} ended")
        try:
            message = await asyncio.wait_for(self.queue(name).get(), timeout)
        except TimeoutError:
            raise RuntimeError(f"no '{name}' from {self.label} in {timeout:.0f} s") from None
        if message is None:
            raise RuntimeError(f"{self.label} ended")
        return message

    async def ask(self, cmd, answer, timeout=10.0, **fields):
        await self.send(cmd, **fields)
        return await self.get(answer, timeout)

    async def measure_clock(self):
        """Its clock minus ours, from the sample with the shortest round trip."""
        samples = []
        for _ in range(7):
            sent = time.time()
            theirs = (await self.ask("time", "time"))["t"]
            back = time.time()
            samples.append((back - sent, theirs - (sent + back) / 2))
        self.offset = min(samples)[1]

    async def stop(self):
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
            await asyncio.wait_for(self.proc.wait(), 6)
        except (TimeoutError, OSError, RuntimeError):
            if self.proc.returncode is None:
                self.proc.kill()
                await self.proc.wait()
        self.reader.cancel()


class Check:
    def __init__(self, args):
        self.args, self.done, self.failed = args, 0, False
        self.satellites = [Remote("satellite a"), Remote("satellite b")]
        self.server, self.servers, self.host, self.port = None, [], None, 0
        self.fetches, self.token_requests = set(), 0

    def report(self, ok, detail):
        print(f"{'ok  ' if ok else 'FAIL'} {CHECKS[self.done]}: {detail}", flush=True)
        self.done += 1
        self.failed |= not ok

    async def start_server(self, hand_out):
        """`hand_out` answers each request of the server for the pairing tokens."""
        self.server = Remote(f"server {len(self.servers) + 1}")
        self.servers.append(self.server)

        def asked():
            self.token_requests += 1
            # A task: the answer waits for the satellites, and the reader of the server must go on.
            self.fetches.add(asyncio.create_task(hand_out()))

        self.server.on_event["fetch"] = asked
        command = (f"sudo docker run --rm -i --network host --name {self.args.name}-{len(self.servers)} "
                   f"--user $(id -u):$(id -g) -v {shlex.quote(self.args.vm_dir)}:/w -e PYTHONDONTWRITEBYTECODE=1 "
                   f"--entrypoint /opt/pc/bin/python {shlex.quote(self.args.image)} -u /w/server_side.py "
                   f"{self.host} {self.port}")
        await self.server.start(self.args.vm, command)
        ready = await self.server.get("ready", 20)
        self.port = ready["port"]
        return ready["state"]

    async def vm_address(self):
        """The address of the VM in the network of the house: the one that our ssh reached."""
        proc = await asyncio.create_subprocess_exec(
            *SSH, self.args.vm, 'echo "$SSH_CONNECTION"', stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE)
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
        words = out.decode().split()
        if len(words) != 4:
            raise RuntimeError("the VM did not tell its address")
        return words[2]

    async def hand_out_tokens(self):
        tokens = {}
        for sid, satellite in zip(SIDS, self.satellites):
            token = (await satellite.ask("token", "token"))["token"]
            if token:
                tokens[sid] = token
        await self.server.send("tokens", tokens=tokens)

    async def hand_out_nothing(self):
        await self.server.send("tokens", tokens={})

    async def connected(self):
        return set((await self.server.ask("connected", "connected"))["satellites"])

    async def until_connected(self, wanted, timeout):
        end = time.monotonic() + timeout
        while not wanted <= (now := await self.connected()):
            if time.monotonic() > end:
                raise RuntimeError(f"connected after {timeout:.0f} s: {sorted(now) or 'none'}")
            await asyncio.sleep(0.1)

    async def arm(self, n):
        for satellite in self.satellites:
            await satellite.ask("arm", "armed", n=n)

    async def event(self, satellite, name, n, timeout):
        """The time of this event of playback `n`, in our clock; None without it."""
        end = time.monotonic() + timeout
        while True:
            try:
                message = await satellite.get(name, max(0.05, end - time.monotonic()))
            except RuntimeError:
                return None
            if message["n"] == n:
                return message["t"] - satellite.offset

    async def play(self, seconds):
        answer = await self.server.ask("play", "playing", satellites=list(SIDS), seconds=seconds)
        if answer["error"] or set(answer["satellites"]) != set(SIDS):
            raise RuntimeError(f"the server played on {answer['satellites']} ({answer['error']})")

    async def run(self):
        a, b = self.satellites
        self.host = await self.vm_address()
        await self.start_server(self.hand_out_tokens)
        for name, satellite, (target, folder) in zip("ab", self.satellites, self.args.satellite):
            await satellite.start(target, f"python3 -B {shlex.quote(folder)}/satellite_side.py "
                                          f"{self.host}:{self.port} silent-check-{name} {self.args.output}")
        for remote in (self.server, a, b):
            await remote.measure_clock()
        began = time.monotonic()
        for satellite in self.satellites:
            if not (await satellite.ask("start", "started"))["running"]:
                raise RuntimeError(f"the player of {satellite.label} is not running")
        await self.until_connected(set(SIDS), 20)
        self.report(True, f"{time.monotonic() - began:.1f} s after the players started")

        await self.arm(1)
        await self.play(FIRST_S)
        starts = [await self.event(s, "start", 1, 6) for s in self.satellites]
        if None in starts:
            raise RuntimeError(f"no start event on {'a' if starts[0] is None else 'b'}")
        spread = abs(starts[0] - starts[1])
        clocks = [(s.offset - self.server.offset) * 1000 for s in self.satellites]
        self.report(spread <= START_SPREAD_S, f"{spread * 1000:.0f} ms apart (limit 1000 ms; clocks of a and b "
                    f"{clocks[0]:+.0f} and {clocks[1]:+.0f} ms from the VM, corrected)")

        await asyncio.sleep(CUT_AFTER_S)
        cut = time.monotonic()
        await a.ask("silence", "armed", hold_s=HOLD_S, n=2)  # n=2: what a hears after the cut
        gone, back = False, None
        while back is None and time.monotonic() - cut < BACK_S + 0.5:
            now = await self.connected()
            gone |= SIDS[0] not in now
            if gone and SIDS[0] in now:
                back = time.monotonic() - cut
            await asyncio.sleep(0.1)
        end_b = await self.event(b, "end", 1, FIRST_S + 3)
        if end_b is None:
            self.report(False, "b had no end event")
        else:
            lasted = end_b - starts[1]
            self.report(lasted >= FIRST_S - 0.5, f"a cut after {CUT_AFTER_S} s, b ended {lasted:.1f} s after its "
                        f"start ({FIRST_S} s of audio)")
        await self.server.get("done", FIRST_S + 3)
        heard = await self.event(a, "start", 2, 1.0)
        said = "no start event" if heard is None else "IT STARTED AGAIN"
        if back is None:
            self.report(False, f"not connected again in {BACK_S:.0f} s (seen gone: {gone}); {said}")
        else:
            self.report(back <= BACK_S and heard is None, f"connected again in {back:.1f} s (hold {HOLD_S:.0f} s), "
                        f"{said} for that announcement")

        await self.until_connected(set(SIDS), 5)
        await self.arm(3)
        await self.play(SECOND_S)
        starts = [await self.event(s, "start", 3, 6) for s in self.satellites]
        ends = [await self.event(s, "end", 3, SECOND_S + 4) for s in self.satellites]
        await self.server.get("done", SECOND_S + 4)
        if None in starts or None in ends:
            self.report(False, f"start events {[t is not None for t in starts]}, "
                        f"end events {[t is not None for t in ends]}")
        else:
            self.report(abs(starts[0] - starts[1]) <= START_SPREAD_S,
                        f"both started ({abs(starts[0] - starts[1]) * 1000:.0f} ms apart) and ended")

        before = (await self.server.ask("state", "state"))["state"]
        requests = self.token_requests
        began = time.monotonic()
        await self.server.send("quit")
        await self.server.stop()
        loaded = await self.start_server(self.hand_out_nothing)  # a new pairing needs a token: it gets none
        await self.until_connected(set(SIDS), 20)
        took = time.monotonic() - began
        after = (await self.server.ask("state", "state"))["state"]
        requests = self.token_requests - requests
        same = before == loaded == after and None not in after.values()
        self.report(same and not requests, f"{took:.1f} s from the stop of the old server, token requests "
                    f"{requests}, pairing files {'unchanged' if same else 'CHANGED'}")


async def main():
    parser = argparse.ArgumentParser()
    for name in ("--output", "--vm", "--vm-dir", "--image", "--name"):
        parser.add_argument(name, required=True)
    parser.add_argument("--satellite", nargs=2, action="append", required=True)
    args = parser.parse_args()
    if args.output != "null":
        sys.exit("refused: the only output of this check is 'null'")
    check = Check(args)
    try:
        await asyncio.wait_for(check.run(), DEADLINE_S)
    except Exception as error:
        reason = "time limit" if isinstance(error, TimeoutError) else str(error)
        while check.done < len(CHECKS):
            check.report(False, reason)
            reason = "not reached"
    finally:
        for task in check.fetches:
            task.cancel()
        for remote in [*check.satellites, *check.servers]:
            await remote.stop()
    return 1 if check.failed else 0


sys.exit(asyncio.run(main()))
