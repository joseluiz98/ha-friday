"""cd /srv/friday/app && /opt/pc/bin/python -m unittest test_takeover -v
v0.4.15: a late, much louder satellite takes over; the first session keeps its connection but nothing of it counts."""
import asyncio
import importlib.util
import json
import os
import re
import unittest
from types import SimpleNamespace

import satelite_modo as sm
import takeover as to
import voice_skills as vs

IN_CONTAINER = importlib.util.find_spec("pipecat") is not None  # pipecat only exists in the friday image
if IN_CONTAINER:
    from mcp.client.session_group import StreamableHttpParameters
    from mcp.types import TextContent
    from pipecat.frames.frames import (
        InputAudioRawFrame,
        InputTextRawFrame,
        LLMTextFrame,
        OutputAudioRawFrame,
        TTSAudioRawFrame,
        TTSStoppedFrame,
        TTSTextFrame,
        UserStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.services.llm_service import LLMService
    from pipecat.services.mcp_service import MCPClient

    import whisper_mode as wm
    from test_whisper_mode import D, FakeLLM, audio_of, joined, ligar, numbered_frames

HERE = os.path.dirname(os.path.abspath(__file__))


class SupersededTest(unittest.TestCase):
    def setUp(self):
        self.s, self.calls = to.Superseded(), []

    def callback(self):
        self.calls.append(1)

    def test_mark_then_register_runs_once(self):
        self.s.mark("a1")
        self.s.register("a1", self.callback)
        self.s.mark("a1")
        self.assertEqual(len(self.calls), 1)

    def test_register_then_mark_runs_once(self):
        self.s.register("a1", self.callback)
        self.assertEqual(self.calls, [])
        self.s.mark("a1")
        self.s.mark("a1")
        self.assertEqual(len(self.calls), 1)

    def test_unregister_stops_it(self):
        self.s.register("a1", self.callback)
        self.s.unregister("a1")
        self.s.mark("a1")
        self.s.unregister("never registered")
        self.assertEqual(self.calls, [])

    def test_the_65th_mark_evicts_the_oldest(self):
        for i in range(65):
            self.s.mark(f"c{i}")
        self.s.register("c0", self.callback)
        self.assertEqual(self.calls, [])
        self.s.register("c1", self.callback)
        self.assertEqual(len(self.calls), 1)

    def test_a_claim_without_id_is_never_marked(self):
        self.s.mark(None)
        self.s.register(None, self.callback)
        self.assertEqual(self.calls, [])

    def test_a_failing_callback_does_not_reach_the_arbiter(self):
        def boom():
            raise RuntimeError("callback")
        self.s.register("a1", boom)
        self.s.mark("a1")


class TextsTest(unittest.TestCase):
    def test_closing_message(self):
        self.assertEqual(sm.MSG_ENCERRAR_TAKEOVER, {"evento": "encerrar", "motivo": "takeover"})

    def test_claim_id_from_the_offer(self):
        self.assertEqual(sm.claim_id({"claim_id": "abc"}), "abc")
        for body in (None, {}, {"claim_id": ""}, {"claim_id": 3}):
            self.assertIsNone(sm.claim_id(body))

    def test_not_run_is_a_failed_call_stated_without_the_mechanism(self):
        self.assertFalse(vs.call_succeeded(to.NOT_RUN))
        self.assertFalse(vs.call_succeeded(to.NOT_RUN_TEXT))
        text = json.dumps(to.NOT_RUN, ensure_ascii=False).lower()
        for word in ("satélite", "cérebro", "servidor", "takeover"):
            self.assertNotIn(word, text)


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class SupersededSessionTest(unittest.IsolatedAsyncioTestCase):
    async def chain(self, session):
        """PiSpeechTurns -> DropSupersededInput -> FakeLLM, the order of the pipeline (the voice gate aside)."""
        llm = FakeLLM()
        drop = to.DropSupersededInput(session)
        await ligar(drop)
        drop.push_frame = llm.push
        turns = wm.PiSpeechTurns(ready=lambda: llm.ready, preroll=(llm, 1.5, 0.5),
                                 widen_preroll=lambda s: setattr(llm, "_user_audio_preroll_secs", s))
        await ligar(turns)
        turns.push_frame = drop.process_frame
        return turns, drop, llm

    async def test_held_turn_superseded_before_ready_reaches_nothing(self):
        session = to.Session("voz-x")
        turns, _, llm = await self.chain(session)
        await turns.started()
        for f in numbered_frames():  # 2 s
            await turns.process_frame(f, D)
        session.supersede()
        llm.ready = True
        await asyncio.sleep(0.2)
        await turns.stopped()
        await asyncio.sleep(0.2)
        self.assertEqual(llm.out, [])
        self.assertEqual((bytes(llm.window), bytes(llm.preroll)), (b"", b""))

    async def test_a_late_start_after_superseded_leaves_the_preroll_empty(self):
        session = to.Session("voz-x")
        turns, _, llm = await self.chain(session)
        for f in numbered_frames():
            await turns.process_frame(f, D)
        session.supersede()
        llm.ready = True
        await asyncio.sleep(0.2)
        await turns.started()
        await asyncio.sleep(0.2)
        self.assertEqual(llm.out, [])

    async def test_audio_already_in_the_preroll_is_never_flushed(self):
        session = to.Session("voz-x")
        turns, drop, llm = await self.chain(session)
        llm.ready = True
        frames = numbered_frames(10)
        for f in frames:  # reaches the model outside a turn: its pre-roll
            await drop.process_frame(f, D)
        self.assertEqual(bytes(llm.preroll), joined(frames))
        session.supersede()
        await drop.process_frame(UserStartedSpeakingFrame(), D)
        await drop.process_frame(UserStoppedSpeakingFrame(), D)
        self.assertEqual(bytes(llm.window), b"")
        self.assertEqual(joined(audio_of(llm.out)), joined(frames))  # nothing after

    async def test_a_live_session_is_untouched(self):
        turns, _, llm = await self.chain(to.Session("voz-x"))
        llm.ready = True
        frames = numbered_frames()
        await turns.started()
        for f in frames:
            await turns.process_frame(f, D)
        self.assertEqual(bytes(llm.window), joined(frames))

    async def test_output_drops_her_audio_and_text_only(self):
        session = to.Session("voz-x")
        out = to.DropSupersededOutput(session)
        seen = await ligar(out)
        speech = [OutputAudioRawFrame(audio=b"\x01\x00", sample_rate=24000, num_channels=1),
                  TTSAudioRawFrame(audio=b"\x01\x00", sample_rate=24000, num_channels=1),
                  TTSTextFrame("oi", aggregated_by="sentence"), LLMTextFrame("oi")]
        for f in speech:
            await out.process_frame(f, D)
        self.assertEqual(len(seen), 4)
        seen.clear()
        session.supersede()
        end = TTSStoppedFrame()
        for f in speech + [end]:
            await out.process_frame(f, D)
        self.assertEqual(seen, [end])

    async def test_input_keeps_other_frames(self):
        session = to.Session("voz-x")
        session.supersede()
        drop = to.DropSupersededInput(session)
        seen = await ligar(drop)
        text = InputTextRawFrame(text="x")
        await drop.process_frame(InputAudioRawFrame(audio=b"\x01\x00", sample_rate=16000, num_channels=1), D)
        await drop.process_frame(text, D)
        self.assertEqual(seen, [text])


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class LeavingSessionTest(unittest.IsolatedAsyncioTestCase):
    """26/12 (one_conversation.py): the person went to another satellite."""
    def audio(self):
        return InputAudioRawFrame(audio=b"\x01\x00", sample_rate=16000, num_channels=1)

    async def test_the_open_turn_goes_to_the_end_and_nothing_after_it(self):
        session = to.Session("s1")
        drop = to.DropSupersededInput(session)
        seen = await ligar(drop)
        start, last, stop = UserStartedSpeakingFrame(), self.audio(), UserStoppedSpeakingFrame()
        await drop.process_frame(start, D)
        session.leave(True)
        self.assertTrue(session.turn_open)
        await drop.process_frame(last, D)
        await drop.process_frame(stop, D)
        self.assertFalse(session.turn_open)
        for f in (UserStartedSpeakingFrame(), self.audio(), UserStoppedSpeakingFrame()):
            await drop.process_frame(f, D)
        self.assertEqual([f for f in seen if f in (start, last, stop)], [start, last, stop])
        self.assertEqual(len(seen), 3)
        self.assertFalse(session.turn_open)

    async def test_it_hears_again_when_the_person_comes_back(self):
        session = to.Session("s1")
        drop = to.DropSupersededInput(session)
        seen = await ligar(drop)
        session.leave(True)
        await drop.process_frame(self.audio(), D)
        self.assertEqual(seen, [])
        session.leave(False)
        back = self.audio()
        await drop.process_frame(back, D)
        self.assertEqual(seen, [back])


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class GuardedToolsTest(unittest.IsolatedAsyncioTestCase):
    class Params:
        def __init__(self):
            self.results = []

        async def result_callback(self, result, *, properties=None):
            self.results.append((result, properties))

    async def test_tool_runs_while_live_and_not_after(self):
        session, ran = to.Session("voz-x"), []

        async def handler(params):
            ran.append(params)

        guarded = session.tool(handler)
        await guarded(self.Params())
        session.supersede()
        after = self.Params()
        await guarded(after)
        self.assertEqual(len(ran), 1)
        ((result, properties),) = after.results
        self.assertEqual(result, to.NOT_RUN)
        self.assertFalse(properties.run_llm)

    async def test_mcp_call_runs_while_live_and_not_after(self):
        session, ran = to.Session("voz-x"), []

        async def call(name, args):
            ran.append(name)
            return "ok"

        guarded = session.mcp_call(call)
        self.assertEqual(await guarded("HassTurnOn", {}), "ok")
        session.supersede()
        self.assertEqual(json.loads(await guarded("HassTurnOff", {})), {"result": to.NOT_RUN})
        self.assertEqual(ran, ["HassTurnOn"])

    async def test_running_counts_the_tools_at_work_also_when_they_fail(self):
        session, seen = to.Session("voz-x"), []

        async def handler(params):
            seen.append(session.running)
            raise RuntimeError("x")

        async def call(name, args):
            seen.append(session.running)
            return "ok"

        with self.assertRaises(RuntimeError):
            await session.tool(handler)(self.Params())
        await session.mcp_call(call)("HassTurnOn", {})
        self.assertEqual((seen, session.running), ([1, 1], 0))

    async def test_a_tool_that_already_ran_is_logged(self):
        from loguru import logger
        lines = []
        sink = logger.add(lines.append, format="{message}")
        self.addCleanup(logger.remove, sink)
        quiet = to.Session("voz-quiet")
        quiet.supersede()
        busy = to.Session("voz-busy")

        async def handler(params):
            pass

        await busy.tool(handler)(self.Params())
        busy.supersede()
        found = [l.strip() for l in lines if "tool already ran" in l]
        self.assertEqual(found, ["takeover [voz-busy]: tool already ran"])


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class SupersededHomeToolTest(unittest.IsolatedAsyncioTestCase):
    """The Home Assistant tools through Pipecat's own path: schemas from `MCPClient.tools()`, handlers registered by the
    model service, and the guard put on the client afterwards, as bot.py does. Only the MCP server session is fake."""

    class Server:
        def __init__(self):
            self.calls = []

        async def list_tools(self):
            tool = SimpleNamespace(name="HassTurnOn", description="turns on",
                                   input_schema={"type": "object", "properties": {}})
            return SimpleNamespace(tools=[tool])

        async def call_tool(self, name, arguments=None):
            self.calls.append(name)
            return SimpleNamespace(content=[TextContent(type="text", text="done")])

    async def call(self, llm):
        results = []

        async def result_callback(result, *, properties=None):
            results.append(result)

        await llm._functions["HassTurnOn"].handler(SimpleNamespace(
            function_name="HassTurnOn", arguments={}, tool_call_id="call-1", result_callback=result_callback))
        return results

    async def test_registered_handler_of_a_superseded_session_does_not_reach_the_server(self):
        mcp = MCPClient(server_params=StreamableHttpParameters(url="http://127.0.0.1:9/api/mcp"))
        server = self.Server()
        mcp._active_session, mcp._session_requested = server, True  # already "connected": nothing opens a socket
        tools = await mcp.tools()
        session = to.Session("voz-x")
        mcp._call_tool_text = session.mcp_call(mcp._call_tool_text)  # after the schemas exist, as in bot.py
        llm = LLMService()
        llm._register_advertised_tool_handlers(tools)  # what the service does with the context's tools
        self.assertEqual(await self.call(llm), ["done"])  # control: this path does reach the server
        self.assertEqual(server.calls, ["HassTurnOn"])
        session.supersede()
        self.assertEqual(await self.call(llm), [to.NOT_RUN_TEXT])
        self.assertEqual(server.calls, ["HassTurnOn"])


class WiringTest(unittest.TestCase):
    """bot.py does not boot in tests: the wiring is checked in the source."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
            cls.src = f.read()

    def test_arbiter_marks_the_superseded_claim(self):
        self.assertIn("on_takeover=lambda sid, claim_id: SUPERSEDED.mark(claim_id)", self.src)

    def test_every_voice_tool_is_guarded(self):
        calls = re.findall(r"llm\.register_function\(\s*[^,]+,\s*([^,)\n]+)", self.src)
        self.assertGreater(len(calls), 10)
        self.assertEqual([c for c in calls if not c.startswith("takeover_session.tool(")], [])
        self.assertIn("mcp._call_tool_text = takeover_session.mcp_call(mcp._call_tool_text)", self.src)

    def test_processors_sit_next_to_the_model_and_the_output(self):
        pipeline = self.src[self.src.index("pipeline = Pipeline("):self.src.index("worker = PipelineWorker(")]
        order = ["*([portao] if portao else [])", "to.DropSupersededInput(takeover_session)", "\n            llm,",
                 "to.DropSupersededOutput(takeover_session)", "transport.output()"]
        places = [pipeline.index(x) for x in order]
        self.assertEqual(places, sorted(places))
        between = pipeline[places[1]:places[2]].split("\n")
        self.assertEqual([l.strip() for l in between if l.strip()], ["to.DropSupersededInput(takeover_session),"])  # right before

    def test_session_registers_its_claim_and_unregisters(self):
        run = self.src.index("await runner.run()")
        self.assertIn("SUPERSEDED.register(claim, on_superseded)", self.src[run - 200:run])
        finally_block = self.src[run:self.src.index("def _registrar_ram")]
        self.assertIn("SUPERSEDED.unregister(claim)", finally_block)

    def test_connecting_after_the_takeover_gets_only_the_closing_message(self):
        start = self.src.index("async def on_client_connected")
        body = self.src[start:self.src.index("async def on_client_disconnected")]
        check = body.index("if takeover_session.superseded:")
        self.assertLess(check, body.index("LLMRunFrame()"))
        self.assertLess(check, body.index("context.add_message(inicial)"))
        self.assertIn("sm.MSG_ENCERRAR_TAKEOVER", body[check:body.index("context.add_message(inicial)")])
        self.assertNotIn("runner.cancel", body)

    def test_a_brain_answer_is_not_spoken_into_a_superseded_session(self):
        self.assertIn("if not takeover_session.superseded and await sp.esperar_silencio(estado, ", self.src)


if __name__ == "__main__":
    unittest.main()
