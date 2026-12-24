"""The announcement player process (spec 2026-12-23 §7). The "binary" is a small script made by each test: no sound.
cd satellite/program && TMPDIR=$(mktemp -d) python3 -m unittest -q test_announce_player"""
import asyncio
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest

from announce_player import AnnouncePlayer

PAIRING = "SP:not-a-real-pairing-word"

FAKE = '''#!{python}
import json, os, subprocess, sys, time
REC = {rec!r}
args = sys.argv[1:]
with open(os.path.join(REC, "calls.ndjson"), "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[0] == "pair-token":
    if os.path.exists(os.path.join(REC, "pairing_hangs")):
        time.sleep(30)
    print("pairing: {pairing}")
    sys.exit(0)
with open(os.path.join(REC, "pids"), "a") as f:
    f.write(str(os.getpid()) + "\\n")
print("fake player up", flush=True)
def take(name):
    try:
        os.unlink(os.path.join(REC, name))
        return True
    except FileNotFoundError:
        return False
while True:
    if take("spam"):
        for n in range(100):
            print("cannot connect, trying again", flush=True)
        open(os.path.join(REC, "spam.done"), "w").close()
    if os.path.exists(os.path.join(REC, "die_always")) or take("exit"):
        sys.exit(1)
    for name in ("start", "stop"):
        if take(name):
            subprocess.run(["/bin/sh", "-c", args[args.index("--hook-" + name) + 1]])
            open(os.path.join(REC, name + ".done"), "w").close()
    time.sleep(0.01)
'''


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.rec = os.path.join(self.d, "rec")
        os.mkdir(self.rec)
        self.folder = os.path.join(self.d, "my player")  # a space: every path in a hook must be quoted
        self.source = os.path.join(self.d, "friday-announce-player")
        self.write_binary()
        self.lines, self.players = [], []

    async def asyncTearDown(self):
        for player in self.players:
            await player.close()
        for pid in self.pids():
            self.assertFalse(alive(pid), "a player process is left")

    def write_binary(self, extra=""):
        with open(self.source, "w") as f:
            f.write(FAKE.format(python=sys.executable, rec=self.rec, pairing=PAIRING) + extra)
        os.chmod(self.source, 0o644)

    def make(self, **kwargs):
        player = AnnouncePlayer(self.source, self.folder, "192.0.2.1:8937", "sat-test", log=self.lines.append,
                                **kwargs)
        self.players.append(player)
        return player

    async def started(self, **kwargs):
        player = self.make(**kwargs)
        await player.start()
        await self.until(lambda: self.pids(), "the player did not come up")
        return player

    def touch(self, name):
        open(os.path.join(self.rec, name), "w").close()

    def pids(self):
        try:
            with open(os.path.join(self.rec, "pids")) as f:
                return [int(line) for line in f.read().split()]
        except FileNotFoundError:
            return []

    def calls(self):
        with open(os.path.join(self.rec, "calls.ndjson")) as f:
            return [json.loads(line) for line in f]

    def run_hook_without_the_loop(self, name):
        """Makes the child run its hook and waits for its end with no await: the loop does not read the FIFO."""
        done = os.path.join(self.rec, name + ".done")
        self.touch(name)
        limit = time.monotonic() + 5
        while not os.path.exists(done):
            self.assertLess(time.monotonic(), limit, "the hook did not run")
            time.sleep(0.01)
        os.unlink(done)

    async def hook_free(self, name):
        """A trigger of the fake child that runs no hook."""
        done = os.path.join(self.rec, name + ".done")
        self.touch(name)
        await self.until(lambda: os.path.exists(done), "the player did not answer")
        os.unlink(done)

    async def hook(self, name):
        done = os.path.join(self.rec, name + ".done")
        self.touch(name)
        await self.until(lambda: os.path.exists(done), "the hook did not run")
        os.unlink(done)

    async def until(self, condition, message, timeout=5.0):
        limit = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > limit:
                self.fail(message)
            await asyncio.sleep(0.01)


class TestInstallAndArguments(Base):
    async def test_installs_the_binary_executable_and_replaces_a_changed_one(self):
        player = await self.started()
        installed = os.path.join(self.folder, "friday-announce-player")
        self.assertEqual(stat.S_IMODE(os.stat(installed).st_mode), 0o755)
        await player.close()
        self.write_binary(extra="# a newer release\n")
        os.chmod(installed, 0o600)
        os.unlink(os.path.join(self.rec, "pids"))
        await self.started()
        with open(installed) as f, open(self.source) as g:
            self.assertEqual(f.read(), g.read())
        self.assertEqual(stat.S_IMODE(os.stat(installed).st_mode), 0o755)

    async def test_no_binary_stays_off_without_error(self):
        os.unlink(self.source)
        player = self.make()
        await player.start()
        self.assertFalse(player.running)
        self.assertIsNone(await player.token())
        player.arm()
        player.silence(1.0)
        self.assertEqual(len(self.lines), 1, self.lines)

    async def test_no_server_stays_off(self):
        player = AnnouncePlayer(self.source, self.folder, None, "sat-test", log=self.lines.append)
        await player.start()
        self.assertFalse(player.running)
        self.assertFalse(os.path.exists(self.folder))

    async def test_a_folder_that_cannot_be_made_leaves_it_off(self):
        with open(self.folder, "w") as f:
            f.write("a file where the folder goes")
        player = self.make()
        await player.start()
        self.assertFalse(player.running)
        self.assertEqual(len(self.lines), 1, self.lines)

    async def test_a_binary_that_cannot_run_is_logged_once_and_retried(self):
        with open(self.source, "w") as f:
            f.write("#!/nonexistent/interpreter\n")
        delays = []

        async def sleep(seconds):
            delays.append(seconds)
            await asyncio.sleep(0.01)

        player = self.make(sleep=sleep)
        await player.start()
        await self.until(lambda: len(delays) >= 3, "no retry")
        self.assertFalse(player.running)
        self.assertEqual(len(self.lines), 1, self.lines)

    async def test_arguments(self):
        await self.started()
        args = self.calls()[0]

        def value(flag):
            return args[args.index(flag) + 1]

        self.assertEqual(value("-s"), "192.0.2.1:8937")
        self.assertEqual(value("--port"), "8948")
        self.assertEqual(value("-o"), "voice")
        self.assertEqual(value("-n"), "sat-test")
        self.assertEqual(value("--buffer-ms"), "200")
        self.assertIn("--fixed-volume", args)
        self.assertNotIn("--allow-unpaired", args)
        for flag in ("--config", "--state-dir", "--control-socket"):
            self.assertEqual(os.path.dirname(value(flag)), self.folder, flag)
        self.assertEqual(os.path.getsize(value("--config")), 0)
        self.assertIn("echo start > '", value("--hook-start"))
        self.assertIn("echo end > '", value("--hook-stop"))

    async def test_output_goes_to_a_log_emptied_at_each_start(self):
        await self.started(sleep=lambda seconds: asyncio.sleep(0.01))
        path = os.path.join(self.folder, "player.log")
        await self.until(lambda: os.path.getsize(path), "no output")
        self.touch("exit")
        await self.until(lambda: len(self.pids()) == 2, "no restart")
        await self.until(lambda: os.path.getsize(path), "no output")
        with open(path) as f:
            self.assertEqual(f.read(), "fake player up\n")

    async def test_the_log_of_a_child_that_lives_long_is_capped(self):
        self.assertEqual(AnnouncePlayer.LOG_MAX_BYTES, 1024 * 1024)
        player = await self.started()
        player.LOG_MAX_BYTES, player.LOG_CHECK_S = 1000, 0
        path = os.path.join(self.folder, "player.log")
        for _ in range(2):
            await self.hook_free("spam")  # 2.9 kB each
            await self.until(lambda: os.path.getsize(path) <= 1000, "the log was not cut")
        player.LOG_MAX_BYTES = 1024 * 1024
        await self.hook_free("spam")
        # appended at the new end: a child that kept its old offset would leave a long file of zeros
        self.assertEqual(os.path.getsize(path), 100 * len("cannot connect, trying again\n"))
        self.assertEqual(len(self.pids()), 1)

    async def test_the_size_of_the_log_is_checked_once_a_minute(self):
        now, checks = [0.0], []
        player = self.make(clock=lambda: now[0])
        player._cap_log = lambda: checks.append(now[0])
        await player.start()
        for instant, seen in ((0.0, []), (59.0, []), (60.0, [60.0]), (119.0, [60.0]), (120.0, [60.0, 120.0])):
            now[0] = instant
            await asyncio.sleep(0.2)
            self.assertEqual(checks, seen, instant)

    async def test_pair_token_uses_the_same_empty_config(self):
        player = await self.started()
        self.assertEqual(await player.token(), PAIRING)
        run, ask = self.calls()[0], self.calls()[-1]
        self.assertEqual(ask[0], "pair-token")
        for flag in ("--config", "--control-socket"):
            self.assertEqual(ask[ask.index(flag) + 1], run[run.index(flag) + 1])

    async def test_pair_token_that_hangs_gives_none(self):
        self.assertEqual(AnnouncePlayer.TOKEN_TIMEOUT_S, 5.0)
        player = await self.started()
        player.TOKEN_TIMEOUT_S = 0.3
        self.touch("pairing_hangs")
        self.assertIsNone(await player.token())

    async def test_token_is_never_logged(self):
        player = await self.started()
        self.assertEqual(await player.token(), PAIRING)
        player.silence(0.05)
        await player.close()
        self.assertNotIn(PAIRING, "\n".join(self.lines))
        with open(os.path.join(self.folder, "player.log")) as f:
            self.assertNotIn(PAIRING, f.read())


class TestEvents(Base):
    async def test_start_and_end_events(self):
        player = await self.started()
        player.arm()
        await self.hook("start")
        self.assertTrue(await player.wait_start(2.0))
        await self.hook("stop")
        self.assertTrue(await player.wait_end(2.0))

    async def test_wait_start_times_out(self):
        player = await self.started()
        player.arm()
        self.assertFalse(await player.wait_start(0.1))
        self.assertFalse(await player.wait_end(0.1))

    async def test_arm_forgets_events_of_the_stream_before(self):
        player = await self.started()
        player.arm()
        await self.hook("start")
        await self.hook("stop")
        self.assertTrue(await player.wait_end(2.0))
        self.run_hook_without_the_loop("start")  # both still unread in the FIFO at the next arm
        self.run_hook_without_the_loop("stop")
        player.arm()
        self.assertFalse(await player.wait_start(0.1))
        self.assertFalse(await player.wait_end(0.1))

    async def test_a_stop_of_the_stream_before_does_not_end_the_new_one(self):
        player = await self.started()
        player.arm()
        await self.hook("stop")  # it arrives late, after arm and before the new start
        self.assertFalse(await player.wait_end(0.2))
        await self.hook("start")
        self.assertTrue(await player.wait_start(2.0))
        self.assertFalse(await player.wait_end(0.1))

    async def test_wait_end_ends_when_the_child_dies_during_the_stream(self):
        player = await self.started()
        player.arm()
        await self.hook("start")
        self.assertTrue(await player.wait_start(2.0))
        self.touch("exit")
        self.assertTrue(await player.wait_end(2.0))

    async def test_a_hook_of_a_killed_child_does_not_count(self):
        player = await self.started()
        player.arm()
        player.silence(1.0)
        with open(os.path.join(self.folder, "events.fifo"), "w") as f:
            f.write("start\nend\n")  # the shell of a hook that outlived its player
        self.assertFalse(await player.wait_start(0.2))


class TestSilenceAndRestart(Base):
    async def test_silence_kills_now_and_the_child_returns_after_the_hold(self):
        player = await self.started()
        first = self.pids()[0]
        self.assertTrue(player.running)
        begin = time.monotonic()
        player.silence(1.5)
        self.assertFalse(player.running)
        while alive(first):  # no await: the kill does not need the loop
            self.assertLess(time.monotonic() - begin, 0.2)
            time.sleep(0.005)
        await asyncio.sleep(1.0 - (time.monotonic() - begin))
        self.assertFalse(player.running)
        self.assertEqual(len(self.pids()), 1)
        await self.until(lambda: player.running and len(self.pids()) == 2, "did not come back", 3.0)

    async def test_silence_from_another_thread(self):
        player = await self.started()
        first = self.pids()[0]
        thread = threading.Thread(target=player.silence, args=(0.3,))
        thread.start()
        thread.join()
        self.assertFalse(player.running)
        await self.until(lambda: not alive(first), "not killed", 0.5)

    async def test_a_second_call_keeps_the_later_instant(self):
        player = await self.started()
        player.silence(0.8)
        player.silence(0.05)
        await asyncio.sleep(0.4)
        self.assertFalse(player.running)
        await self.until(lambda: player.running, "did not come back", 2.0)

    async def test_silence_before_start_holds_the_first_start(self):
        player = self.make()
        player.silence(0.4)
        await player.start()
        self.assertFalse(player.running)
        await self.until(lambda: player.running, "did not come up", 2.0)

    async def test_a_silenced_child_does_not_grow_the_restart_wait(self):
        delays = []

        async def sleep(seconds):
            delays.append(seconds)

        player = await self.started(sleep=sleep)
        for n in range(2, 5):
            player.silence(0.05)
            await self.until(lambda: len(self.pids()) == n and player.running, "did not come back")
        self.assertEqual(delays, [])

    async def test_child_that_dies_is_restarted_with_a_growing_wait(self):
        delays, now = [], [1000.0]

        async def sleep(seconds):
            delays.append(seconds)
            if len(delays) == 9:
                os.unlink(os.path.join(self.rec, "die_always"))
            await asyncio.sleep(0)

        self.touch("die_always")
        player = await self.started(sleep=sleep, clock=lambda: now[0])
        await self.until(lambda: len(delays) == 9 and len(self.pids()) == 10 and player.running, "no restarts", 20)
        self.assertEqual(delays, [1, 2, 4, 8, 16, 32, 60, 60, 60])
        now[0] += 61  # alive for more than 60 s: the wait starts again
        self.touch("exit")
        await self.until(lambda: len(delays) == 10, "no restart")
        self.assertEqual(delays[-1], 1)

    async def test_a_cut_of_a_child_that_was_stable_forgets_the_old_wait(self):
        delays, now = [], [1000.0]

        async def sleep(seconds):
            delays.append(seconds)
            if len(delays) == 3:
                os.unlink(os.path.join(self.rec, "die_always"))
            await asyncio.sleep(0)

        self.touch("die_always")
        player = await self.started(sleep=sleep, clock=lambda: now[0])
        await self.until(lambda: len(delays) == 3 and len(self.pids()) == 4 and player.running, "no restarts")
        now[0] += 3600  # stable for hours, then cut
        player.silence(0.0)
        await self.until(lambda: len(self.pids()) == 5 and player.running, "did not come back")
        self.touch("exit")  # its next real failure, soon after
        await self.until(lambda: len(delays) == 4, "no restart")
        self.assertEqual(delays, [1, 2, 4, 1])

    async def test_close_leaves_no_process(self):
        player = await self.started()
        await player.close()
        await player.close()
        self.assertFalse(player.running)
        self.assertFalse(alive(self.pids()[0]))
        player.silence(0.0)
        await asyncio.sleep(0.2)
        self.assertEqual(len(self.pids()), 1)


if __name__ == "__main__":
    unittest.main()
