"""Announcements in sync: the Sendspin server that the satellites' announcement players connect to (spec 2026-12-23).

A player is paired with the token that its satellite hands out, which is also how a player is tied to a satellite.
It shares the event loop with the live voice conversations, so nothing here may block it."""
import asyncio
import contextlib
import json
import logging
import os
import tempfile
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiosendspin.models.types import PairMethod
from aiosendspin.noise import FileServerPairingStore, Identity, decode_psk_token
from aiosendspin.noise.pairing import PairingAttempt
from aiosendspin.server import (
    AudioFormat, ClientConnectedEvent, ClientCredentialMismatchEvent, ClientDisconnectedEvent, SendspinServer,
)

SERVER_NAME = "friday-announcements"
PLAYER_ROLE = "player@v1"
FORMAT = AudioFormat(sample_rate=48000, bit_depth=16, channels=2)
FRAME_BYTES = 4
CHUNK_BYTES = 4800 * FRAME_BYTES  # 100 ms
MAX_AHEAD_US = 10_000_000
TAIL_US = 700_000  # stream/end drops what a player has buffered, so the end waits past the last sample
CONNECT_TIMEOUT_S = 5.0
PAIRING_TIMEOUT_S = 20.0
FIRST_COMMIT_TIMEOUT_S = 5.0
CLOSE_TIMEOUT_S = 2.0
STOP_TIMEOUT_S = 5.0  # `done` ends after the group stops, and the next announcement waits for `done`
FETCH_INTERVAL_S = 2.0  # any device in the network can connect, and a fetch asks every satellite
FETCH_MISS_INTERVAL_S = 10.0  # after a fetch with no match: an unknown device must not keep the satellites busy
FETCH_TIMEOUT_S = 15.0
RETRY_FIRST_S = 15.0  # a player that stays connected raises no event, so its pairing is tried again on a timer
RETRY_MAX_S = 600.0

log = logging.getLogger("announce_stream")


class StreamError(Exception):
    """The announcement cannot go out as a stream."""


@dataclass
class Playback:
    satellites: list[str]
    start_delay_ms: int
    # Ends after the last sample plus 0.7 s and never raises. Cancelling it stops the stream, so a wait that can be
    # cancelled (wait_for, timeout) goes through asyncio.shield.
    done: asyncio.Task


async def _no_players() -> dict[str, str]:
    return {}


def _duration_us(pcm: bytes) -> int:
    return len(pcm) // FRAME_BYTES * 1_000_000 // FORMAT.sample_rate


async def _gone_within(gone: asyncio.Event, seconds: float) -> bool:
    try:
        async with asyncio.timeout(seconds):
            await gone.wait()
    except TimeoutError:
        return False
    return True


def _write_private(path: str, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")  # mkstemp creates it 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def _set_aside(path: str, error: Exception) -> None:
    os.replace(path, path + ".bad")
    os.chmod(path + ".bad", 0o600)
    # the type only: the file holds secrets
    log.warning("%s is not readable (%s), kept as .bad; the server starts without it",
                os.path.basename(path), type(error).__name__)


async def _open_pairings(path: str) -> FileServerPairingStore:
    try:
        return await FileServerPairingStore.open(path)
    except OSError:
        raise
    except Exception as error:  # the library raises several types for a damaged file
        _set_aside(path, error)
        return await FileServerPairingStore.open(path)


def _load_state(state_dir: str) -> tuple[Identity, dict[str, str]]:
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    os.chmod(state_dir, 0o700)
    key_path = os.path.join(state_dir, "identity.key")
    identity = None
    try:
        with open(key_path, "rb") as f:
            identity = Identity.from_private_bytes(f.read())
    except FileNotFoundError:
        pass
    except ValueError as error:
        _set_aside(key_path, error)
    if identity is None:
        identity = Identity.generate()
        # a pairing is bound to the identity: a player refuses the handshake of a new one that offers an old pairing
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(state_dir, "pairings.json"))
        _write_private(key_path, identity.private_bytes)
    players = {}
    try:
        with open(os.path.join(state_dir, "players.json"), encoding="utf-8") as f:
            players = dict(json.load(f))
    except FileNotFoundError:
        pass
    except (ValueError, TypeError):
        log.warning("players.json is not readable, the players are paired again")
    return identity, players


class AnnounceStream:
    def __init__(self, state_dir: str, host: str, port: int = 8937,
                 fetch_player: Callable[[], Awaitable[dict[str, str]]] = _no_players):
        """`fetch_player` returns {satellite id: pairing token} of the satellites that answered now."""
        self._state_dir, self._host, self._port, self._fetch_player = state_dir, host, port, fetch_player
        self._server: SendspinServer | None = None
        self._store: FileServerPairingStore | None = None
        self._players: dict[str, str] = {}  # client id -> satellite id
        # Weak: a lock goes away with the last task that uses it.
        self._pairing_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._fetch_lock = asyncio.Lock()
        self._next_fetch: asyncio.Task | None = None  # the fetch that has not asked the satellites yet
        self._fetched_at = float("-inf")
        self._fetch_missed = False  # the last fetch had no token for a player that waited for it
        # client id -> (the task that tries its pairing again, set when the client leaves)
        self._retries: dict[str, tuple[asyncio.Task, asyncio.Event]] = {}
        self._map_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._remove_listener = None
        self._group = None  # the group of the playback in progress
        self._stream = None
        self._done: asyncio.Task | None = None

    async def start(self) -> None:
        """Raises StreamError, with nothing left running, when the state or the port cannot be used."""
        try:
            await self._start()
        except Exception as error:
            raise StreamError(f"the announcement server did not start ({type(error).__name__})") from error

    async def _start(self) -> None:
        identity, self._players = await asyncio.to_thread(_load_state, self._state_dir)
        self._store = await _open_pairings(os.path.join(self._state_dir, "pairings.json"))
        server = SendspinServer(asyncio.get_running_loop(), identity, SERVER_NAME, pairing_store=self._store)
        self._remove_listener = server.add_event_listener(self._on_event)
        self._server = server  # set first: a player can connect before start_server returns
        try:
            # An empty address list: the server does not announce itself in the network.
            await server.start_server(port=self._port, host=self._host, advertise_addresses=[],
                                      discover_clients=False)
        except BaseException:
            self._server = None
            await server.close()
            raise

    async def close(self) -> None:
        if self._server is None:
            return
        server, self._server = self._server, None
        self._remove_listener()
        await self._end(self._group, self._stream)  # `done` sees the stopped stream and ends by itself
        if self._done is not None:
            await asyncio.wait([self._done], timeout=CLOSE_TIMEOUT_S)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        retries = [task for task, _ in self._retries.values()]  # after the pairings, which can start one
        for task in retries:
            task.cancel()
        await asyncio.gather(*retries, return_exceptions=True)
        await server.close()

    def connected(self) -> set[str]:
        """Satellite ids with a paired, connected player."""
        return set(self._connected_players())

    def _connected_players(self) -> dict:
        if self._server is None:
            return {}
        # A player is unavailable until its clock is in sync, and a stream that starts before that loses its start.
        # While its role waits for a state report, `available` is still the old value.
        return {self._players[c.client_id]: c for c in self._server.connected_clients
                if c.client_id in self._players and c.available and not c.awaits_role_state("player")
                and any(r.role_id == PLAYER_ROLE for r in c.active_roles)}

    # players coming and going

    def _on_event(self, server: SendspinServer, event) -> None:
        if isinstance(event, ClientDisconnectedEvent):
            if retry := self._retries.pop(event.client_id, None):
                retry[1].set()
            # The library keeps a player whose link died in its group and replays the stream to it on return.
            if client := server.get_client(event.client_id):
                self._spawn(client.ungroup())
        elif isinstance(event, ClientConnectedEvent):
            client = server.get_client(event.client_id)
            # A new link can replace one that the server still holds open, with no disconnect event. The task runs
            # before the server asks the new link for its state, and no audio goes to it before that.
            if client is not None and self._group is not None and client in self._group.clients:
                self._spawn(client.ungroup())
            self._spawn(self._pair(event.client_id))
        elif isinstance(event, ClientCredentialMismatchEvent):
            # The player no longer has the pairing that we hold, so it stays without a role until paired again.
            self._spawn(self._pair(event.client_id, forget=True))

    def _spawn(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._task_ended)

    def _task_ended(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            # The type only: the message of a pairing error could carry the token.
            log.error("announcement player task failed: %s", type(error).__name__)

    async def _pair(self, client_id: str, forget: bool = False, retry: bool = False) -> bool:
        lock = self._pairing_locks.setdefault(client_id, asyncio.Lock())
        async with lock:
            if forget:
                await self._store.remove_record(client_id)
            if client_id in self._players and await self._store.record_by_client_id(client_id) is not None:
                return True
            try:
                miss = await self._pair_unknown(client_id)
            except Exception as error:
                miss = f"the attempt failed ({type(error).__name__})"
            if miss is None:
                return True
            later = retry or client_id in self._retries
            log.log(logging.DEBUG if later else logging.WARNING,
                    "announcement player not paired: %s; tried again while it stays connected", miss)
            if not later:
                self._start_retry(client_id)
            return False

    def _start_retry(self, client_id: str) -> None:
        gone = asyncio.Event()
        task = asyncio.create_task(self._retry(client_id, gone))
        self._retries[client_id] = task, gone
        task.add_done_callback(lambda ended: self._retry_ended(client_id, ended))

    def _retry_ended(self, client_id: str, task: asyncio.Task) -> None:
        if (entry := self._retries.get(client_id)) and entry[0] is task:
            del self._retries[client_id]
        self._task_ended(task)

    async def _retry(self, client_id: str, gone: asyncio.Event) -> None:
        wait = RETRY_FIRST_S
        while not await _gone_within(gone, wait):
            client = self._server.get_client(client_id) if self._server else None
            if client is None or not client.is_connected or await self._pair(client_id, retry=True):
                return
            wait = min(wait * 2, RETRY_MAX_S)

    async def _pair_unknown(self, client_id: str) -> str | None:
        """None when paired, or why not. The reason never holds a token or a player id."""
        tokens = await self._tokens()
        malformed = []
        for sid, text in tokens.items():
            try:
                token = decode_psk_token(text)
            except ValueError:
                malformed.append(sid)
                continue
            if token.client_id == client_id:
                break
        else:
            self._fetch_missed = True
            if malformed:
                return f"malformed pairing token from {', '.join(malformed)}"
            return f"unknown player, not among {len(tokens)} satellite(s)"
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            while not ((client := self._server.get_client(client_id)) and client.is_connected):
                await asyncio.sleep(0.05)
        async with asyncio.timeout(PAIRING_TIMEOUT_S):
            await self._server.initiate_pairing(client_id, PairingAttempt(
                method=PairMethod.PAIRING_PSK, pairing_psk=token.pairing_psk, client_id=client_id))
        await self._map(client_id, sid)
        log.info("announcement player of %s paired", sid)

    async def _tokens(self) -> dict[str, str]:
        """The answer of a fetch that starts after this call, shared by all who wait for it."""
        if self._next_fetch is None:
            self._next_fetch = asyncio.create_task(self._fetch())
            self._tasks.add(self._next_fetch)
            # Those who wait log the failure.
            self._next_fetch.add_done_callback(
                lambda task: (self._tasks.discard(task), task.cancelled() or task.exception()))
        return await asyncio.shield(self._next_fetch)

    async def _fetch(self) -> dict[str, str]:
        async with self._fetch_lock:
            loop = asyncio.get_running_loop()
            # read again after each wait: a miss can be known only after the wait began
            while (wait := self._fetched_at - loop.time() + (
                    max(FETCH_INTERVAL_S, FETCH_MISS_INTERVAL_S) if self._fetch_missed else FETCH_INTERVAL_S)) > 0:
                await asyncio.sleep(wait)
            self._next_fetch, self._fetch_missed = None, False
            self._fetched_at = loop.time()
            async with asyncio.timeout(FETCH_TIMEOUT_S):
                return await self._fetch_player()

    async def _map(self, client_id: str, sid: str) -> None:
        async with self._map_lock:
            replaced = [c for c, s in self._players.items() if s == sid and c != client_id]
            for old in replaced:
                del self._players[old]
                await self._store.remove_record(old)
            players = {**self._players, client_id: sid}
            await asyncio.to_thread(_write_private, os.path.join(self._state_dir, "players.json"),
                                    json.dumps(players).encode())
            self._players = players  # last: a player in the map counts as connected, so the file must hold it by then

    # playback

    async def play(self, sids: list[str], pcm: bytes) -> Playback:
        """Plays 48 kHz stereo S16LE at the same instant on the connected players of `sids`.

        The caller awaits `done` before the next call: a new playback cuts the one in progress."""
        if not pcm or len(pcm) % FRAME_BYTES:
            raise StreamError("audio is not 48 kHz stereo S16LE")
        server = self._server
        online = self._connected_players()
        chosen = {sid: online[sid] for sid in sids if sid in online}
        if not chosen:
            raise StreamError("no announcement player is connected")
        group = stream = None
        try:
            clients = list(chosen.values())
            # Set before the members change, so that a player that reconnects from here on is taken out.
            self._stream = None
            group = self._group = clients[0].group
            for client in list(group.clients):
                if client not in clients:
                    await group.remove_client(client)
            for client in clients[1:]:
                if client.is_connected:
                    await group.add_client(client)
            joined = [sid for sid, c in chosen.items() if c.is_connected and c in group.clients]
            if not joined:
                raise StreamError("no announcement player is connected")
            if self._server is not server:
                raise StreamError("the announcement server is closing")
            asked_us = server.clock.now_us()
            stream = self._stream = group.start_stream()
            async with asyncio.timeout(FIRST_COMMIT_TIMEOUT_S):
                first_us = await self._commit(stream, pcm[:CHUNK_BYTES])
            if stream.is_stopped:  # a commit that is cut returns normally
                raise StreamError("the stream stopped before it started")
        except BaseException as error:
            await self._end(group, stream)
            if isinstance(error, Exception) and not isinstance(error, StreamError):
                raise StreamError(f"the stream did not start ({type(error).__name__})") from error
            raise
        self._done = asyncio.create_task(self._play_rest(server.clock, group, stream, pcm, first_us))
        return Playback(joined, round((first_us - asked_us) / 1000), self._done)

    @staticmethod
    async def _commit(stream, piece: bytes) -> int:
        stream.prepare_audio(piece, FORMAT)
        return await stream.commit_audio()

    async def _play_rest(self, clock, group, stream, pcm: bytes, first_us: int) -> None:
        try:
            end_us = first_us + _duration_us(pcm[:CHUNK_BYTES])
            for start in range(CHUNK_BYTES, len(pcm), CHUNK_BYTES):
                await stream.sleep_to_limit_buffer(MAX_AHEAD_US)
                await asyncio.sleep(0)  # a commit need not yield, and the voice shares this loop
                if stream.is_stopped:
                    return
                piece = pcm[start:start + CHUNK_BYTES]
                end_us = await self._commit(stream, piece) + _duration_us(piece)
            while not stream.is_stopped and clock.now_us() < end_us + TAIL_US:
                await asyncio.sleep(0.05)
        except Exception:
            if not stream.is_stopped:
                log.exception("announcement stream failed")
        finally:
            await self._end(group, stream)

    async def _end(self, group, stream) -> None:
        if group is not None:
            if self._stream is stream:
                self._group = self._stream = None
            elif self._group is group:
                return  # a newer playback took this group over
            try:
                async with asyncio.timeout(STOP_TIMEOUT_S):
                    await group.stop()
            except Exception:
                log.exception("announcement stream did not stop cleanly")
