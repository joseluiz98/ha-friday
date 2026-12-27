"""announce_stream with a real server and real players on 127.0.0.1, no audio device."""
import asyncio
import contextlib
import json
import logging
import os
import socket
import stat
import tempfile
import threading
import unittest
from unittest import mock

from aiosendspin.client import SendspinClient
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, Roles
from aiosendspin.noise import (
    Identity, InMemoryClientPairingStore, PairingPsk, PSKPairingToken, encode_psk_token,
)
from aiosendspin.noise.keys import psk_id_for

import announce_stream
from announce_stream import AnnounceStream, StreamError

A, B = "sat-0a1b2c", "sat-0d1e2f"
BYTES_PER_S = 192_000


class Errors(logging.Handler):
    """Keeps warnings off the test output and fails the test on any logged error."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.records = []

    def emit(self, record):
        self.records.append(record.getMessage())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def until(cond, seconds=5.0):
    async with asyncio.timeout(seconds):
        while not cond():
            await asyncio.sleep(0.02)


class Link:
    """TCP proxy in front of the server, to lose a link with no goodbye."""

    def __init__(self, port):
        self.port, self.writers, self.pumps, self.stalled = port, [], set(), False

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def _handle(self, reader, writer):
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.writers += [writer, up_writer]
        for source, sink in ((reader, up_writer), (up_reader, writer)):
            self.pumps.add(asyncio.create_task(self._pump(source, sink)))

    async def _pump(self, source, sink):
        with contextlib.suppress(OSError):
            while (data := await source.read(65536)) and not self.stalled:
                sink.write(data)
        if not self.stalled:
            sink.close()

    def cut(self):
        """Both ends see the connection die."""
        for writer in self.writers:
            writer.transport.abort()

    def freeze(self):
        """Nothing passes and nothing closes, as when Wi-Fi is lost with no FIN."""
        self.stalled = True

    async def close(self):
        self.server.close()
        self.cut()
        for task in self.pumps:
            task.cancel()
        await asyncio.gather(*self.pumps, return_exceptions=True)
        await self.server.wait_closed()


class Player:
    """One satellite's player: its identity and pairing store outlive each connection."""

    def __init__(self):
        self.identity = Identity.generate()
        self.lose_pairing()
        self.unpaired_access = False
        self.client = None
        self.clients = []
        self.timestamps, self.samples = [], 0

    def lose_pairing(self):
        """A player that keeps its identity and starts again with an empty store, so with a new token."""
        self.psk, self.store = os.urandom(32), InMemoryClientPairingStore()

    @property
    def id(self):
        return self.identity.peer_id

    @property
    def token(self):
        return encode_psk_token(PSKPairingToken(self.id, self.psk))

    async def connect(self, port):
        await self.store.set_pairing_psk(PairingPsk(psk_id_for(self.psk), self.psk))
        self.client = SendspinClient(
            self.identity, "player", [Roles.PLAYER], pairing_store=self.store,
            player_support=ClientHelloPlayerSupport(
                supported_formats=[SupportedAudioFormat(codec=AudioCodec.PCM, channels=2, sample_rate=48000,
                                                        bit_depth=16)],
                buffer_capacity=2_000_000))
        self.clients.append(self.client)
        await self.client.set_unpaired_access(enabled=self.unpaired_access)
        self.client.add_audio_chunk_listener(self._chunk)
        await self.client.connect(f"ws://127.0.0.1:{port}/sendspin")

    def _chunk(self, timestamp_us, data, _format, _send_ahead):
        self.timestamps.append(timestamp_us)
        self.samples += len(data) // 4

    async def close(self):
        for client in self.clients:
            await client.disconnect()


class AnnounceStreamTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1.0
        self.errors = Errors()
        logging.getLogger().addHandler(self.errors)
        self.addCleanup(logging.getLogger().removeHandler, self.errors)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = os.path.join(folder.name, "state")
        self.tokens, self.fetches, self.fetch_error = {}, 0, None
        self.port = free_port()
        self.patch("FETCH_MISS_INTERVAL_S", 0)  # the wait after a fetch with no match has its own test
        self.players, self.links = [], []
        self.stream = None
        await self.restart()

    async def asyncTearDown(self):
        for player in self.players:
            await player.close()
        for link in self.links:
            await link.close()
        await self.stream.close()
        self.assertEqual(self.errors.records, [])

    async def fetch(self):
        self.fetches += 1
        if self.fetch_error:
            raise self.fetch_error
        return dict(self.tokens)

    def patch(self, name, value):
        patcher = mock.patch.object(announce_stream, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def quick_retries(self, first=0.05, longest=0.2):
        self.patch("FETCH_INTERVAL_S", 0)
        self.patch("RETRY_FIRST_S", first)
        self.patch("RETRY_MAX_S", longest)

    async def restart(self):
        if self.stream:
            await self.stream.close()
        self.stream = AnnounceStream(self.state, "127.0.0.1", self.port, self.fetch)
        await self.stream.start()

    def player(self, sid=None):
        player = Player()
        self.players.append(player)
        if sid:
            self.tokens[sid] = player.token
        return player

    async def link(self):
        link = Link(self.port)
        self.links.append(link)
        return link, await link.start()

    async def join(self, *sids, port=None):
        players = [self.player(sid) for sid in sids]
        for player in players:
            await player.connect(port or self.port)
        await until(lambda: self.stream.connected() >= set(sids))
        return players

    def state_json(self, name):
        with open(os.path.join(self.state, name), encoding="utf-8") as f:
            return json.load(f)

    # pairing

    async def test_unknown_player_gets_no_role_and_is_not_connected(self):
        player = self.player()
        player.unpaired_access = True
        await player.connect(self.port)
        await until(lambda: self.fetches == 1)
        await asyncio.sleep(0.3)
        self.assertEqual(self.stream.connected(), set())
        self.assertEqual(self.stream._server.get_client(player.id).active_roles, ())

    async def test_player_with_a_known_token_is_paired_and_mapped(self):
        [a] = await self.join(A)
        self.assertEqual(self.stream.connected(), {A})
        self.assertEqual(self.state_json("players.json"), {a.id: A})

    async def test_a_player_is_connected_only_after_its_map_is_on_disk(self):
        write, writing, release = announce_stream._write_private, threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_write(path, data):
            if path.endswith("players.json"):
                writing.set()
                release.wait(10)
            write(path, data)

        self.patch("_write_private", slow_write)
        a = self.player(A)
        await a.connect(self.port)
        await until(writing.is_set)
        client = self.stream._server.get_client(a.id)
        # ready to play in all but the map, so only the map can hold it back
        await until(lambda: client.available and not client.awaits_role_state("player") and client.active_roles)
        self.assertEqual(self.stream.connected(), set())
        release.set()
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.state_json("players.json"), {a.id: A})

    async def test_a_failed_attempt_does_not_stop_the_next_one(self):
        self.fetch_error = OSError("satellite did not answer")
        a = self.player(A)
        await a.connect(self.port)
        await until(lambda: self.fetches == 1)
        await a.client.disconnect()
        self.fetch_error = None
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})

    async def test_a_player_that_lost_its_pairing_is_paired_again(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        a.lose_pairing()
        self.tokens[A] = a.token
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.fetches, 2)

    async def test_a_player_that_lost_its_pairing_still_needs_a_known_token(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        a.lose_pairing()
        self.tokens.clear()
        await a.connect(self.port)
        await until(lambda: self.fetches == 2)
        await asyncio.sleep(0.3)
        self.assertEqual(self.stream.connected(), set())

    async def test_many_unknown_players_share_the_fetches_and_leave_nothing_behind(self):
        with mock.patch.object(announce_stream, "FETCH_INTERVAL_S", 1.0):
            unknown = [self.player() for _ in range(12)]
            await asyncio.gather(*(player.connect(self.port) for player in unknown))
            await until(lambda: not self.stream._tasks)
            self.assertLessEqual(self.fetches, 3)
            self.assertEqual(len(self.stream._pairing_locks), 0)
            # one that is known, right after a fetch: paired on this same connection
            before = self.fetches
            await self.join(A)
            self.assertEqual(self.fetches, before + 1)

    async def test_a_corrupt_players_file_means_pairing_again(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        await self.stream.close()
        with open(os.path.join(self.state, "players.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        await self.restart()
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.state_json("players.json"), {a.id: A})

    async def test_an_unreadable_state_file_is_set_aside_and_the_server_starts_clean(self):
        self.quick_retries()
        [a] = await self.join(A)
        await a.client.disconnect()
        for name, content in (("identity.key", b"short"), ("pairings.json", b"{not json"),
                              ("pairings.json", b"[]"), ("pairings.json", b'{"records": {"x": {}}}')):
            await self.stream.close()
            path = os.path.join(self.state, name)
            with open(path, "wb") as f:
                f.write(content)
            with self.assertLogs("announce_stream", logging.WARNING) as logs:
                await self.restart()
            self.assertEqual(len([line for line in logs.output if name in line]), 1, logs.output)
            with open(path + ".bad", "rb") as f:
                self.assertEqual(f.read(), content)  # one file, replaced each time
            self.assertEqual(stat.S_IMODE(os.stat(path + ".bad").st_mode), 0o600)
            await a.connect(self.port)
            await until(lambda: self.stream.connected() == {A})
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            await a.client.disconnect()

    async def test_a_state_file_reaches_the_disk_before_it_takes_the_name(self):
        calls, fsync, replace = [], os.fsync, os.replace

        def record_fsync(fd):
            calls.append("fsync")
            fsync(fd)

        def record_replace(source, target):
            calls.append("replace")
            replace(source, target)

        with mock.patch.object(os, "fsync", record_fsync), mock.patch.object(os, "replace", record_replace):
            announce_stream._write_private(os.path.join(self.state, "x"), b"1")
        self.assertEqual(calls, ["fsync", "replace"])

    # a first pairing that fails is tried again

    async def test_an_empty_first_fetch_is_tried_again_with_no_reconnect(self):
        self.quick_retries()
        a = self.player()
        self.tokens.clear()
        with self.assertLogs("announce_stream", logging.DEBUG) as logs:
            await a.connect(self.port)
            await until(lambda: self.fetches >= 3)
            self.tokens[A] = a.token
            await until(lambda: self.stream.connected() == {A})
            await until(lambda: not self.stream._retries)
        warnings = [r for r in logs.records if r.levelno >= logging.WARNING]
        self.assertEqual(len(warnings), 1, logs.output)
        for secret in (a.token, a.psk.hex(), a.id):
            self.assertNotIn(secret, "\n".join(logs.output))

    async def test_every_kind_of_failed_first_pairing_is_tried_again(self):
        self.quick_retries()

        async def hang():
            self.fetches += 1
            await asyncio.Event().wait()

        self.patch("FETCH_TIMEOUT_S", 0.1)
        for kind in ("error", "timeout", "malformed"):
            a = self.player()
            sid = f"sat-{kind}"
            if kind == "error":
                self.fetch_error = OSError("no answer")
            elif kind == "timeout":
                self.stream._fetch_player = hang
            else:
                self.tokens[sid] = "SP:malformed"
            before = self.fetches
            await a.connect(self.port)
            await until(lambda: self.fetches > before)
            await asyncio.sleep(0.15)
            self.fetch_error, self.stream._fetch_player = None, self.fetch
            self.tokens[sid] = a.token
            await until(lambda: sid in self.stream.connected())

    async def test_the_wait_between_tries_doubles_up_to_the_limit(self):
        self.assertEqual((announce_stream.RETRY_FIRST_S, announce_stream.RETRY_MAX_S), (15.0, 600.0))
        self.quick_retries(0.01, 0.04)
        waits, gone_within = [], announce_stream._gone_within

        async def record(gone, seconds):
            waits.append(seconds)
            return await gone_within(gone, seconds)

        self.patch("_gone_within", record)
        a = self.player()
        await a.connect(self.port)
        await until(lambda: len(waits) >= 5)
        self.assertEqual(waits[:5], [0.01, 0.02, 0.04, 0.04, 0.04])
        self.assertEqual(len(self.stream._retries), 1)

    async def test_a_retry_ends_when_the_player_leaves_and_at_close(self):
        self.quick_retries(60, 60)
        a, b = self.player(), self.player()
        await a.connect(self.port)
        await b.connect(self.port)
        await until(lambda: len(self.stream._retries) == 2)
        tasks = [task for task, _ in self.stream._retries.values()]
        await a.client.disconnect()
        await until(lambda: sum(task.done() for task in tasks) == 1)
        self.assertEqual(len(self.stream._retries), 1)
        async with asyncio.timeout(3):
            await self.stream.close()
        self.assertTrue(all(task.done() for task in tasks))

    async def test_a_fetch_with_no_match_makes_the_next_one_wait_longer(self):
        self.patch("FETCH_INTERVAL_S", 0)
        self.patch("FETCH_MISS_INTERVAL_S", 0.8)
        times, fetch = [], self.fetch

        async def timed():
            times.append(asyncio.get_running_loop().time())
            return await fetch()

        self.stream._fetch_player = timed
        await self.join(A)
        await self.join(B)  # after a match, the short interval
        self.assertLess(times[1] - times[0], 0.6)
        await self.player().connect(self.port)
        await until(lambda: len(times) == 3)
        await asyncio.sleep(0.05)
        await self.join("sat-late")  # a real player still pairs
        self.assertGreaterEqual(times[3] - times[2], 0.75)

    async def test_start_on_a_busy_port_raises_stream_error(self):
        other = AnnounceStream(self.state, "127.0.0.1", self.port, self.fetch)
        with self.assertRaises(StreamError):
            await other.start()
        self.errors.records.clear()  # the library logs the busy port as an error
        await other.close()

    async def test_close_during_a_pairing_does_not_hang_or_leak(self):
        async def fetch():
            self.fetches += 1
            await asyncio.Event().wait()

        await self.stream.close()
        self.stream = AnnounceStream(self.state, "127.0.0.1", self.port, fetch)
        await self.stream.start()
        a = self.player(A)
        await a.connect(self.port)
        await until(lambda: self.fetches == 1)
        tasks = set(self.stream._tasks)
        async with asyncio.timeout(3):
            await self.stream.close()
        self.assertTrue(tasks)
        self.assertTrue(all(task.done() for task in tasks))

    async def test_pairing_and_map_survive_a_restart_without_fetching_again(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        await self.restart()
        self.fetch_error = AssertionError("must not fetch")
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.fetches, 1)

    async def test_a_mapped_player_with_no_pairing_record_is_paired_again(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        await self.stream.close()
        os.remove(os.path.join(self.state, "pairings.json"))
        await self.restart()
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.fetches, 2)

    async def test_a_paired_player_with_no_map_entry_is_paired_again(self):
        [a] = await self.join(A)
        await a.client.disconnect()
        await self.stream.close()
        os.remove(os.path.join(self.state, "players.json"))
        await self.restart()
        await a.connect(self.port)
        await until(lambda: self.stream.connected() == {A})
        self.assertEqual(self.state_json("players.json"), {a.id: A})

    async def test_new_identity_for_the_same_satellite_replaces_the_old_one(self):
        [old] = await self.join(A)
        await old.client.disconnect()
        new = self.player(A)
        await new.connect(self.port)
        await until(lambda: self.state_json("players.json") == {new.id: A})
        self.assertEqual(list(self.state_json("pairings.json")["records"]), [new.id])

    async def test_state_files_are_private_and_the_token_is_never_logged(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            [a] = await self.join(A)
            await (await self.stream.play([A], bytes(BYTES_PER_S // 10))).done
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o700)
        for name in ("identity.key", "pairings.json", "players.json"):
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, name)).st_mode), 0o600, name)
        text = "\n".join(logs.output)
        for secret in (a.token, a.token[4:], a.psk.hex(), repr(a.psk)):
            self.assertNotIn(secret, text)

    async def test_a_player_that_is_not_ready_is_not_connected(self):
        [a] = await self.join(A)
        await a.client.send_available(available=False)
        await until(lambda: A not in self.stream.connected())
        await a.client.send_available(available=True)
        await until(lambda: A in self.stream.connected())
        # After pairing the server holds the role until the player reports its state, and `available` is still the
        # old value. The hold is too short to catch from outside, so it is set by hand.
        self.stream._server.get_client(a.id)._roles_awaiting_state.add("player")
        self.assertEqual(self.stream.connected(), set())

    # playback

    async def test_play_starts_both_players_at_the_same_timestamp(self):
        a, b = await self.join(A, B)
        playback = await self.stream.play([A, B], bytes(BYTES_PER_S // 2))
        self.assertEqual(sorted(playback.satellites), [A, B])
        self.assertGreater(playback.start_delay_ms, 0)
        self.assertFalse(playback.done.done())
        await playback.done
        self.assertEqual(a.timestamps[0], b.timestamps[0])
        self.assertEqual((a.samples, b.samples), (24_000, 24_000))
        # done waits past the last sample: stream/end drops what a player has not played yet
        end_us = a.timestamps[0] + 500_000
        self.assertGreaterEqual(a.client.compute_server_time(a.client.now_us()), end_us + 500_000)

    async def test_play_leaves_out_a_player_that_was_not_chosen(self):
        a, b = await self.join(A, B)
        await (await self.stream.play([A, B], bytes(BYTES_PER_S // 10))).done
        got = b.samples
        playback = await self.stream.play([A], bytes(BYTES_PER_S // 10))
        self.assertEqual(playback.satellites, [A])
        await playback.done
        self.assertEqual((a.samples, b.samples), (9600, got))

    async def test_a_player_killed_in_the_middle_does_not_stop_the_other(self):
        link, port = await self.link()
        [a] = await self.join(A, port=port)
        [b] = await self.join(B)
        playback = await self.stream.play([A, B], bytes(2 * BYTES_PER_S))
        await until(lambda: a.samples)
        link.cut()
        await playback.done
        self.assertEqual(b.samples, 96_000)

    async def test_a_player_that_reconnects_during_the_playback_gets_no_audio(self):
        link, port = await self.link()
        [a] = await self.join(A, port=port)
        await self.join(B)
        playback = await self.stream.play([A, B], bytes(2 * BYTES_PER_S))
        await until(lambda: a.samples)
        link.cut()
        await until(lambda: A not in self.stream.connected())
        before = a.samples
        await a.connect(self.port)
        await until(lambda: A in self.stream.connected())
        self.assertFalse(playback.done.done())
        await playback.done
        self.assertEqual(a.samples, before)

    async def test_a_player_that_replaces_a_link_still_open_gets_no_audio(self):
        link, port = await self.link()
        [a] = await self.join(A, port=port)
        [b] = await self.join(B)
        playback = await self.stream.play([A, B], bytes(2 * BYTES_PER_S))
        await until(lambda: a.samples)
        link.freeze()
        await asyncio.sleep(0.2)
        self.assertIn(A, self.stream.connected())  # the server has not seen the loss
        before = a.samples
        await a.connect(self.port)
        await until(lambda: A in self.stream.connected())
        self.assertFalse(playback.done.done())
        await playback.done
        self.assertEqual((a.samples, b.samples), (before, 96_000))

    async def test_a_single_player_that_replaces_its_link_gets_no_audio(self):
        link, port = await self.link()
        [a] = await self.join(A, port=port)
        playback = await self.stream.play([A], bytes(2 * BYTES_PER_S))
        await until(lambda: a.samples)
        link.freeze()
        await asyncio.sleep(0.2)
        before = a.samples
        await a.connect(self.port)
        await until(lambda: A in self.stream.connected())
        await playback.done  # it was the only player, so there is nothing left to play to
        self.assertEqual(a.samples, before)

    async def test_a_playback_ends_when_its_only_player_is_lost(self):
        link, port = await self.link()
        [a] = await self.join(A, port=port)
        playback = await self.stream.play([A], bytes(10 * BYTES_PER_S))
        link.cut()
        async with asyncio.timeout(3):
            await playback.done

    async def test_play_with_a_player_gone_plays_on_the_rest(self):
        a, b = await self.join(A, B)
        await a.client.disconnect()
        await until(lambda: A not in self.stream.connected())
        playback = await self.stream.play([A, B, "sat-ffffff"], bytes(BYTES_PER_S // 10))
        self.assertEqual(playback.satellites, [B])
        await playback.done
        self.assertEqual(b.samples, 4800)

    async def test_play_with_nobody_raises_stream_error(self):
        with self.assertRaises(StreamError):
            await self.stream.play([A], bytes(BYTES_PER_S // 10))

    async def test_play_with_no_audio_raises_stream_error(self):
        await self.join(A)
        with self.assertRaises(StreamError):
            await self.stream.play([A], b"")

    async def test_a_play_before_the_last_one_ended_is_not_cut_by_it(self):
        a, b = await self.join(A, B)
        first = await self.stream.play([A, B], bytes(2 * BYTES_PER_S))
        second = await self.stream.play([A, B], bytes(BYTES_PER_S))
        before = a.samples
        await first.done
        self.assertFalse(second.done.done())
        await second.done
        self.assertGreaterEqual(a.samples - before, 40_000)
        self.assertEqual(a.timestamps[-1], b.timestamps[-1])

    async def test_close_inside_play_does_not_hang_or_leak(self):
        await self.join(A, B)
        commit, entered = AnnounceStream._commit, asyncio.Event()

        async def slow_commit(stream, piece):
            entered.set()
            await asyncio.sleep(0.3)
            return await commit(stream, piece)

        with mock.patch.object(AnnounceStream, "_commit", staticmethod(slow_commit)):
            playing = asyncio.create_task(self.stream.play([A, B], bytes(10 * BYTES_PER_S)))
            await entered.wait()
            async with asyncio.timeout(3):
                await self.stream.close()
                with self.assertRaises(StreamError):
                    await playing
        self.assertIsNone(self.stream._done)

    async def test_a_group_stop_that_hangs_does_not_keep_done_open(self):
        await self.join(A)
        playback = await self.stream.play([A], bytes(BYTES_PER_S // 10))
        group = self.stream._group

        async def hang():
            await asyncio.Event().wait()

        with mock.patch.object(announce_stream, "STOP_TIMEOUT_S", 0.1), mock.patch.object(group, "stop", hang):
            async with asyncio.timeout(3):
                await playback.done
        self.assertEqual(len(self.errors.records), 1)
        self.errors.records.clear()

    async def test_close_in_the_middle_of_a_playback_ends_it(self):
        await self.join(A)
        playback = await self.stream.play([A], bytes(10 * BYTES_PER_S))
        async with asyncio.timeout(3):
            await self.stream.close()
        self.assertTrue(playback.done.done())
        self.assertIsNone(playback.done.exception())


if __name__ == "__main__":
    unittest.main()
