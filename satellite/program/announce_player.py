"""The satellite's own player for announcements in sync (spec 2026-12-23 §7): a second sendspin-cli, child of the
program. It only reports when a stream starts and ends; the program decides the rest, and cuts it by killing it.

Nothing here may stop or slow the program: a failure is logged and the satellite answers as one without a player."""
import asyncio
import filecmp
import json
import os
import shlex
import shutil
import stat
import subprocess
import threading
import time

BINARY = "friday-announce-player"
RESTART_MIN_S, RESTART_MAX_S = 1, 60
STABLE_S = 60  # a child that lived this long starts the restart waits again from the shortest
POLL_S = 0.05


class AnnouncePlayer:
    TOKEN_TIMEOUT_S = 5.0
    LOG_MAX_BYTES = 1024 * 1024
    LOG_CHECK_S = 60

    def __init__(self, source: str, folder: str, server: str, name: str, port: int = 8948,
                 output: str = "voice", log=print, sleep=asyncio.sleep, clock=time.monotonic):
        self.source, self.folder, self.server, self.name = source, folder, server, name
        self.port, self.output = port, output
        self._log_fn, self._sleep, self._clock = log, sleep, clock
        self._binary = os.path.join(folder, BINARY)
        # The player's default file is the music player's one, which 1.0.1 refuses: an empty one of its own.
        self._config = os.path.join(folder, "player.conf")
        self._socket = os.path.join(folder, "control.sock")
        self._log_path = os.path.join(folder, "player.log")
        self._fifo_path = os.path.join(folder, "events.fifo")
        # `silence` may come from any thread: the child is started, killed and reaped only under this lock
        self._lock = threading.Lock()
        self._proc, self._killed, self._hold_until, self._closing = None, False, 0.0, False
        self._task = self._fifo = None
        self._partial = b""
        self._started, self._ended = asyncio.Event(), asyncio.Event()
        self._spawn_failed = False

    def _log(self, event, **fields):
        self._log_fn(json.dumps(dict({"announce_player": event}, **fields)))

    async def start(self) -> None:
        if self._task is not None or self._closing or not self.server:
            return
        if not os.path.isfile(self.source):
            self._log("off", reason="no_binary")
            return
        try:
            await asyncio.to_thread(self._prepare)
            # Read and write: there is always a reader and a writer, so a hook never blocks and there is no EOF
            self._fifo = os.open(self._fifo_path, os.O_RDWR | os.O_NONBLOCK)
            asyncio.get_running_loop().add_reader(self._fifo, self._read_events)
        except Exception as e:
            self._log("off", reason=f"{type(e).__name__}: {e}")
            self._close_fifo()
            return
        first_try = asyncio.Event()
        self._task = asyncio.create_task(self._keep_running(first_try))
        await first_try.wait()

    def _prepare(self):
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        if not os.path.isfile(self._binary) or not filecmp.cmp(self.source, self._binary, shallow=False):
            shutil.copyfile(self.source, self._binary + ".tmp")
            os.chmod(self._binary + ".tmp", 0o755)
            os.replace(self._binary + ".tmp", self._binary)
        os.chmod(self._binary, 0o755)
        with open(self._config, "w"):
            pass
        os.makedirs(os.path.join(self.folder, "state"), mode=0o700, exist_ok=True)
        if os.path.exists(self._fifo_path) and not stat.S_ISFIFO(os.stat(self._fifo_path).st_mode):
            os.unlink(self._fifo_path)
        if not os.path.exists(self._fifo_path):
            os.mkfifo(self._fifo_path, 0o600)

    def _command(self):
        fifo = shlex.quote(self._fifo_path)
        return [self._binary, "--config", self._config, "-s", self.server, "--port", str(self.port),
                "-o", self.output, "-n", self.name, "--state-dir", os.path.join(self.folder, "state"),
                "--control-socket", self._socket, "--fixed-volume", "--buffer-ms", "200",
                "--hook-start", f"echo start > {fifo}", "--hook-stop", f"echo end > {fifo}"]

    def _spawn(self):
        with self._lock:
            if self._closing or self._clock() < self._hold_until:
                return None
            self._read_events(accept=False)  # nothing of the child before counts
            # appending: the child goes on at the new end after `_cap_log` empties the file
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            with open(os.open(self._log_path, flags, 0o600), "wb") as out:
                self._proc = subprocess.Popen(self._command(), stdin=subprocess.DEVNULL, stdout=out,
                                              stderr=subprocess.STDOUT)
            self._killed = False
            return self._proc

    def _cap_log(self):
        """A child lives for weeks and writes a line for each reconnect that fails."""
        try:
            if os.path.getsize(self._log_path) > self.LOG_MAX_BYTES:
                os.truncate(self._log_path, 0)
        except OSError:
            pass  # the file is only for a person to read

    async def _keep_running(self, first_try):
        wait = RESTART_MIN_S
        try:
            while not self._closing:
                held = self._hold_until - self._clock()
                if held > 0:
                    first_try.set()
                    await asyncio.sleep(min(held, POLL_S))
                    continue
                try:
                    proc = self._spawn()
                except OSError as e:
                    if not self._spawn_failed:
                        self._log("start_failed", error=f"{type(e).__name__}: {e}")
                    self._spawn_failed = True
                    first_try.set()
                    await self._sleep(wait)
                    wait = min(wait * 2, RESTART_MAX_S)
                    continue
                first_try.set()
                if proc is None:
                    continue
                self._spawn_failed, begun = False, self._clock()
                checked = begun
                while True:
                    with self._lock:
                        code, killed = proc.poll(), self._killed
                    if code is not None:
                        break
                    if self._clock() - checked >= self.LOG_CHECK_S:
                        checked = self._clock()
                        self._cap_log()
                    await asyncio.sleep(POLL_S)
                if self._clock() - begun >= STABLE_S:
                    wait = RESTART_MIN_S
                if killed:
                    continue  # our own cut: comes back after the hold, and is no failure
                self._read_events(accept=True)  # a start that it wrote just before it died
                if self._started.is_set():
                    self._ended.set()
                self._log("exited", code=code)
                await self._sleep(wait)
                wait = min(wait * 2, RESTART_MAX_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._log("off", reason=f"{type(e).__name__}: {e}")
            with self._lock:
                self._kill()
        finally:
            first_try.set()

    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and not self._killed and proc.returncode is None

    def _read_events(self, accept=None):
        """Takes what the hooks wrote. Without `accept`, it counts only while the child runs; an end counts only after
        a start, so the end of the stream before cannot end the new announcement."""
        if self._fifo is None:
            return
        data = b""
        try:
            while chunk := os.read(self._fifo, 4096):
                data += chunk
        except OSError:
            pass  # empty
        if accept is None:
            accept = self.running
        if not accept:
            self._partial = b""
            return
        *lines, self._partial = (self._partial + data).split(b"\n")
        for line in lines:
            if line == b"start":
                self._started.set()
            elif line == b"end" and self._started.is_set():
                self._ended.set()

    def arm(self) -> None:
        self._read_events(accept=False)
        self._started.clear()
        self._ended.clear()

    @staticmethod
    async def _wait(event, timeout):
        try:
            await asyncio.wait_for(event.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def wait_start(self, timeout: float) -> bool:
        return await self._wait(self._started, timeout)

    async def wait_end(self, timeout: float) -> bool:
        return await self._wait(self._ended, timeout)

    def _kill(self):
        """With the lock held."""
        if self._proc is None or self._proc.returncode is not None:
            return
        self._killed = True
        try:
            self._proc.kill()
        except OSError as e:
            self._log("kill_failed", error=f"{type(e).__name__}: {e}")

    def silence(self, hold_s: float) -> None:
        """Kills the player now and keeps it down for `hold_s`. Safe from any thread; never raises."""
        with self._lock:
            self._hold_until = max(self._hold_until, self._clock() + hold_s)
            self._kill()

    async def token(self) -> str | None:
        """The pairing token of the running player. Its output is never logged."""
        if not self.running:
            return None
        command = [self._binary, "pair-token", "--config", self._config, "--control-socket", self._socket]
        try:
            done = await asyncio.to_thread(subprocess.run, command, stdin=subprocess.DEVNULL, capture_output=True,
                                           timeout=self.TOKEN_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError) as e:
            self._log("pair_token_failed", error=type(e).__name__)
            return None
        for word in done.stdout.decode("ascii", "replace").split():
            if done.returncode == 0 and word.startswith("SP:"):
                return word
        self._log("pair_token_failed", code=done.returncode)
        return None

    def _close_fifo(self):
        if self._fifo is None:
            return
        try:
            asyncio.get_running_loop().remove_reader(self._fifo)
            os.close(self._fifo)
        except (OSError, RuntimeError, ValueError) as e:
            self._log("close_failed", error=f"{type(e).__name__}: {e}")
        self._fifo = None

    async def close(self) -> None:
        self._closing = True
        with self._lock:
            self._kill()
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._proc is not None:
            try:
                await asyncio.to_thread(self._proc.wait, 2.0)
            except subprocess.TimeoutExpired:
                self._log("close_failed", error="the player did not die")
        self._close_fifo()
