"""The request of friday-error-light (agents/satellite) through the real local port: urllib sends the JSON with no JSON
Content-Type."""
import asyncio, importlib.machinery, importlib.util, os, sys, tempfile, unittest
if importlib.util.find_spec("aiohttp") is None:  # the Pi venv and CI have it; a bare python does not
    raise unittest.SkipTest("needs aiohttp")
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "agents", "satellite",
                      "friday-error-light")
if not os.path.exists(SCRIPT):  # a satellite has the program without the repository
    raise unittest.SkipTest("needs the repository")
from aiohttp.test_utils import TestServer
import configuracao as c
import porta_local


def load_script():
    loader = importlib.machinery.SourceFileLoader("error_light_on_the_port", SCRIPT)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


class TestRingRedrawRequest(unittest.IsolatedAsyncioTestCase):
    async def test_the_port_takes_the_request_of_the_error_light(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "config.json")
        got = []
        server = TestServer(porta_local.criar_app(path, lambda: {}, lambda cfg: None,
                                                  comando_fn=lambda body: got.append(body) or {"ok": True}),
                            host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        c.gravar(path, dict(c.carregar(path), porta_local=server.port))
        script = load_script()
        script.CONFIG = path
        self.assertTrue(await asyncio.to_thread(script.redraw))
        self.assertEqual(got, [{"acao": "ring_redraw"}])
