"""Announcements in sync, the wiring in bot.py (it cannot be imported in tests): its helpers, compiled from the source.

cd voice_gateway && python3 -m unittest -q test_announce_wiring"""
import __future__, ast, asyncio, contextlib, functools, importlib.util, io, os, socket, sys, tempfile, types
import unittest, wave
from unittest import mock

import anuncios as an
import local_config

HAS_STREAM = importlib.util.find_spec("aiosendspin") is not None
if HAS_STREAM:
    import announce_stream  # noqa: F401  (imported here, so that no test pays for it inside the event loop)

HERE = os.path.dirname(os.path.abspath(__file__))
SATS = {
    "sat-0a1b2c": {"senha": "a" * 43, "ip": "192.0.2.15"},
    "sat-0d1e2f": {"senha": "b" * 43, "ip": "192.0.2.16"},
    "sat-1a2b3c": {"senha": "c" * 43, "ip": "192.0.2.17"},
}


def tree():
    with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
        return ast.parse(f.read())


def compiled(name, inside=None, **env):
    """One function of bot.py (a method with `inside`), compiled alone with fakes for what it closes over."""
    scope = tree()
    if inside:
        scope = next(n for n in scope.body if isinstance(n, ast.ClassDef) and n.name == inside)
    node = next(n for n in scope.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "bot.py", "exec",
                 flags=__future__.annotations.compiler_flag), env)
    return env[name]


class Logger:
    def __init__(self):
        self.warnings = []

    def warning(self, text):
        self.warnings.append(text)


def starter(log, state_dir):
    return compiled("start_announce_stream", logger=log, local_config=local_config, ANNOUNCE_STREAM_DIR=state_dir)


class TestStart(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log = Logger()

    async def start(self):
        return await starter(self.log, os.path.join(self._tmp.name, "state"))(None)

    async def test_missing_library_leaves_the_stream_off_and_the_gateway_starts(self):
        with mock.patch.dict(sys.modules, {"announce_stream": None}):
            self.assertIsNone(await self.start())
        self.assertEqual(len(self.log.warnings), 1)

    async def test_missing_vm_address_leaves_the_stream_off(self):
        fake = types.SimpleNamespace(AnnounceStream=lambda *a, **k: self.fail("must not be created"))
        with mock.patch.dict(sys.modules, {"announce_stream": fake}), \
                mock.patch.dict(os.environ, {"FRIDAY_LOCAL_CONFIG": "/nonexistent", "FRIDAY_VM_IP": ""}):
            self.assertIsNone(await self.start())
        self.assertEqual(len(self.log.warnings), 1)
        self.assertIn("FRIDAY_VM_IP", self.log.warnings[0])

    async def test_server_gets_the_state_folder_and_the_vm_address(self):
        made = []

        class Stream:
            def __init__(self, state_dir, host, fetch_player):
                made.append((state_dir, host, fetch_player))

            async def start(self):
                pass

        with mock.patch.dict(sys.modules, {"announce_stream": types.SimpleNamespace(AnnounceStream=Stream)}), \
                mock.patch.dict(os.environ, {"FRIDAY_VM_IP": "192.0.2.20"}):
            self.assertIsInstance(await self.start(), Stream)
        self.assertEqual(made, [(os.path.join(self._tmp.name, "state"), "192.0.2.20", None)])
        self.assertEqual(self.log.warnings, [])

    @unittest.skipUnless(HAS_STREAM, "needs aiosendspin")
    async def test_port_in_use_leaves_the_stream_off(self):
        with socket.socket() as busy:
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with contextlib.suppress(OSError):  # already taken: in use all the same
                busy.bind(("127.0.0.1", 8937))
                busy.listen()
            with mock.patch.dict(os.environ, {"FRIDAY_VM_IP": "127.0.0.1"}), \
                    self.assertLogs("aiosendspin.server.server", "ERROR"):
                self.assertIsNone(await self.start())
        self.assertEqual(len(self.log.warnings), 1)


class TestLifespan(unittest.IsolatedAsyncioTestCase):
    async def test_the_stream_lives_and_dies_with_the_app_and_keeps_the_other_lifespan(self):
        events = []

        class Stream:
            async def close(self):
                events.append("closed")

        async def start(fetch):
            events.append(("start", fetch))
            return Stream()

        @contextlib.asynccontextmanager
        async def before(app):
            events.append("runner up")
            yield
            events.append("runner down")

        env = dict(contextlib=contextlib, start_announce_stream=start, fetch_announce_players="fetch",
                   ANNOUNCE_STREAM=None)
        app = types.SimpleNamespace(router=types.SimpleNamespace(lifespan_context=before))
        register = compiled("registrar_announce_stream", **env)
        register(app)
        scope = register.__globals__
        async with app.router.lifespan_context(app):
            self.assertIsInstance(scope["ANNOUNCE_STREAM"], Stream)
        self.assertIsNone(scope["ANNOUNCE_STREAM"])
        self.assertEqual(events, ["runner up", ("start", "fetch"), "closed", "runner down"])

    def test_the_gateway_registers_it_and_the_deps_read_it(self):
        with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
            source = f.read()
        main = source.split('if __name__ == "__main__":')[1]
        self.assertIn("registrar_announce_stream(app_do_runner)", main)
        deps = source.split("class DepsAnuncio", 1)[1].split("async def telegram_direto", 1)[0]
        self.assertIn("return ANNOUNCE_STREAM", deps)
        self.assertIn("return ler_campainha(ANNOUNCE_CHIME)", deps)


class Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self.body


def fake_http(answers, calls):
    """aiohttp seen by bot.py: `answers` is {url: (status, body) or an exception}."""

    class Session:
        def __init__(self, timeout):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def _request(self, url, headers, **kw):
            calls.append((url, headers, self.timeout))
            answer = answers.get(url, ConnectionError(url))
            if isinstance(answer, BaseException):
                raise answer
            return Response(*answer)

        def get(self, url, headers):
            return self._request(url, headers)

        def post(self, url, data, headers):
            return self._request(url, headers)

    return types.SimpleNamespace(ClientSession=Session, ClientTimeout=lambda **kw: kw)


class TestFetchPlayers(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_player_asks_each_satellite_with_its_password(self):
        calls = []
        url = "http://{}:8700/announce_player".format
        answers = {url("192.0.2.15"): (200, {"token": "SP:test-a"}),
                   url("192.0.2.16"): TimeoutError(), url("192.0.2.9"): (200, {"token": "SP:test-b"}),
                   url("192.0.2.17"): (404, {})}

        class Deps:
            def __init__(self, sats):
                self.satelites = sats

            async def ip_wifi(self, sid):
                return {"sat-0d1e2f": "192.0.2.9", "sat-1a2b3c": "192.0.2.10"}.get(sid)

        fetch = compiled("fetch_announce_players", asyncio=asyncio, aiohttp=fake_http(answers, calls),
                         DepsAnuncio=Deps, REGISTRO_SATELITES=types.SimpleNamespace(current=lambda: SATS),
                         ANNOUNCE_PLAYER_LIMIT_S=10.0)
        self.assertEqual(await fetch(), {"sat-0a1b2c": "SP:test-a", "sat-0d1e2f": "SP:test-b"})
        self.assertEqual({(u, h["Authorization"]) for u, h, _ in calls},
                         {(url("192.0.2.15"), "Bearer " + "a" * 43), (url("192.0.2.16"), "Bearer " + "b" * 43),
                          (url("192.0.2.9"), "Bearer " + "b" * 43), (url("192.0.2.17"), "Bearer " + "c" * 43)})
        self.assertEqual({tuple(sorted(t.items())) for _, _, t in calls}, {(("sock_connect", 1.5), ("total", 6.0))})

    async def test_all_satellites_are_asked_at_the_same_time(self):
        waiting, everybody = [], asyncio.Event()

        class Deps:
            def __init__(self, sats):
                self.satelites = sats

            async def ip_wifi(self, sid):
                waiting.append(sid)
                if len(waiting) == len(SATS):
                    everybody.set()
                await everybody.wait()

        fetch = compiled("fetch_announce_players", asyncio=asyncio, aiohttp=fake_http({}, []), DepsAnuncio=Deps,
                         REGISTRO_SATELITES=types.SimpleNamespace(current=lambda: SATS), ANNOUNCE_PLAYER_LIMIT_S=10.0)
        self.assertEqual(await asyncio.wait_for(fetch(), 0.5), {})

    async def test_a_hanging_satellite_does_not_lose_the_answers_of_the_others(self):
        answers = {"http://192.0.2.16:8700/announce_player": (200, {"token": "SP:test-b"})}

        class Deps:
            def __init__(self, sats):
                self.satelites = sats

            async def ip_wifi(self, sid):
                await asyncio.Event().wait()  # Home Assistant does not answer

        two = {sid: SATS[sid] for sid in ("sat-0a1b2c", "sat-0d1e2f")}
        fetch = compiled("fetch_announce_players", asyncio=asyncio, aiohttp=fake_http(answers, []), DepsAnuncio=Deps,
                         REGISTRO_SATELITES=types.SimpleNamespace(current=lambda: two), ANNOUNCE_PLAYER_LIMIT_S=0.05)
        self.assertEqual(await asyncio.wait_for(fetch(), 0.5), {"sat-0d1e2f": "SP:test-b"})

    def test_the_limit_of_one_satellite_is_under_the_limit_of_the_fetch(self):
        node = next(n for n in tree().body if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", None) == "ANNOUNCE_PLAYER_LIMIT_S")
        self.assertEqual(ast.literal_eval(node.value), 10.0)


class TestSend(unittest.IsolatedAsyncioTestCase):
    async def test_the_header_goes_only_with_sync(self):
        calls = []
        answers = {"http://192.0.2.15:8700/announce": (200, {"resposta": "pronto"})}
        send = compiled("enviar", inside="DepsAnuncio", an=an, aiohttp=fake_http(answers, calls))
        for sync in (False, True):
            self.assertEqual(await send(None, "192.0.2.15", "a" * 43, "0123456789ab", b"RIFF", 0, sync=sync), "pronto")
        self.assertNotIn("X-Announcement-Sync", calls[0][1])
        self.assertEqual(calls[1][1]["X-Announcement-Sync"], "1")

    async def test_every_request_asks_for_english_answers(self):
        calls = []
        answers = {"http://192.0.2.15:8700/announce": (200, {"resposta": "playing"})}
        send = compiled("enviar", inside="DepsAnuncio", an=an, aiohttp=fake_http(answers, calls))
        for sync in (False, True):
            self.assertEqual(await send(None, "192.0.2.15", "a" * 43, "0123456789ab", b"RIFF", 0, sync=sync), "playing")
        self.assertEqual([headers["X-Announcement-Answers"] for _, headers, _ in calls], ["en", "en"])

    async def test_404_is_not_supported_and_other_status_is_error(self):
        for status, esperada in ((404, "not_supported"), (500, "error")):
            calls = []
            answers = {"http://192.0.2.15:8700/announce": (status, {})}
            send = compiled("enviar", inside="DepsAnuncio", an=an, aiohttp=fake_http(answers, calls))
            self.assertEqual(await send(None, "192.0.2.15", "a" * 43, "0123456789ab", b"RIFF", 0), esperada, status)


def wav(rate=48000, channels=2, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(bytes(channels * width * 10))
    return buf.getvalue()


class TestChime(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log = Logger()
        self.read = compiled("ler_campainha", functools=functools, wave=wave, logger=self.log)

    def file(self, name, data):
        path = os.path.join(self._tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_chime_is_read_once_and_must_be_48k_stereo_16_bit(self):
        good = self.file("good.wav", wav())
        self.assertEqual(self.read(good), bytes(40))
        os.unlink(good)
        self.assertEqual(self.read(good), bytes(40))  # read once
        self.assertEqual(self.log.warnings, [])
        for number, data in enumerate((wav(rate=44100), wav(channels=1), wav(width=1), b"not a wav", b"")):
            path = self.file(f"bad{number}.wav", data)
            with self.subTest(number=number):
                self.assertIsNone(self.read(path))
                self.assertIsNone(self.read(path))
                self.assertEqual(len(self.log.warnings), number + 1)

    def test_no_chime_file_is_none_with_one_warning(self):
        path = os.path.join(self._tmp.name, "absent.wav")
        self.assertIsNone(self.read(path))
        self.assertIsNone(self.read(path))
        self.assertEqual(len(self.log.warnings), 1)


if __name__ == "__main__":
    unittest.main()
