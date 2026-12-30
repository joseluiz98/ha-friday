"""Cut requests and the sentences of the brain wait: their wiring in bot.py (it cannot be imported in tests)."""
import ast
import asyncio
import importlib.util
import json
import logging
import os
import types
import unittest

import brain_wait
import cut_request
import satelite_modo as sm
import takeover as to

HERE = os.path.dirname(os.path.abspath(__file__))
IN_CONTAINER = importlib.util.find_spec("pipecat") is not None
with open(os.path.join(HERE, "bot.py"), encoding="utf-8") as f:
    SOURCE = f.read()


def compiled(name, inside=None, **names):
    """A class or a function of bot.py (a method with `inside`), compiled alone with what it closes over."""
    tree = ast.parse(SOURCE)
    if inside:
        tree = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == inside)
    node = next(n for n in ast.walk(tree) if getattr(n, "name", None) == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "bot.py", "exec"), names)
    return names[name]


def cut(text="como eu faço para apagar o abajur do"):
    c = cut_request.CutRequest()
    c.turn_started()
    c.turn_ended(nothing_seen=True)
    c.heard(text)
    return c


class TestSource(unittest.TestCase):
    def test_every_tool_passes_the_guard(self):
        self.assertIn("takeover_session.refuse = pedido_cortado.refuse", SOURCE)
        self.assertLess(SOURCE.index("mcp._call_tool_text = takeover_session.mcp_call("),
                        SOURCE.index("llm.register_function("))
        for i, line in enumerate(SOURCE.split("\n")):
            if "llm.register_function(" in line:
                self.assertIn("takeover_session.tool(", "\n".join(SOURCE.split("\n")[i:i + 3]), line)

    def test_the_transcript_is_read_before_anything_can_drop_the_message(self):
        body = SOURCE[SOURCE.index("async def _mensagem_vigiada(message):"):]
        self.assertLess(body.index("pedido_cortado.heard("), body.index("corte.filter(message)"))

    def test_the_turn_that_saw_nothing_tells_the_guard_and_the_gate(self):
        seen = []
        f = compiled("_turno_sem_pedido", pedido_cortado=types.SimpleNamespace(turn_ended=lambda nothing_seen: seen.append(nothing_seen)),
                     portao=types.SimpleNamespace(turno_vazio=lambda t: seen.append(t)))
        f(3)
        self.assertEqual(seen, [True, 3])
        self.assertIn("on_empty=_turno_sem_pedido)", SOURCE)

    def test_the_sentences_go_only_to_a_satellite_that_knows_them(self):
        self.assertIn("if turn_cfg.in_scope and sm.wait_sentences(corpo):", SOURCE)  # in_scope: a person, no whisper
        self.assertLess(SOURCE.index("asyncio.create_task(acompanhar_espera(tarefa))"),
                        SOURCE.index("sp.esperar_com_janela("))


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestSession(unittest.IsolatedAsyncioTestCase):
    async def test_a_cut_request_runs_no_tool_and_the_model_gets_the_fact(self):
        session, ran, results = to.Session("voz-x"), [], []
        session.refuse = cut().refuse

        async def handler(params):
            ran.append(params.function_name)

        async def callback(result, **kw):
            results.append((result, kw))
        await session.tool(handler)(types.SimpleNamespace(function_name="volume_do_satelite", result_callback=callback))
        self.assertEqual(ran, [])
        self.assertIs(results[0][0]["feito"], False)
        self.assertEqual(results[0][1], {})  # the model runs again: she asks

        async def call(name, arguments):
            ran.append(name)
            return "done"
        text = await session.mcp_call(call)("intent__HassTurnOff", {"name": "Ar"})
        self.assertIs(json.loads(text)["result"]["ok"], False)
        self.assertEqual(ran, [])
        self.assertEqual(await session.mcp_call(call)("homeassistant__GetLiveContext", {}), "done")

    async def test_with_no_guard_or_a_complete_request_the_tools_run(self):
        async def call(name, arguments):
            return "done"
        session = to.Session("voz-x")
        self.assertEqual(await session.mcp_call(call)("intent__HassTurnOff", {}), "done")
        session.refuse = cut("desligar o ventilador").refuse
        self.assertEqual(await session.mcp_call(call)("intent__HassTurnOff", {}), "done")


@unittest.skipUnless(IN_CONTAINER, "needs pipecat: runs in the friday image (scripts/test-all.sh)")
class TestFrames(unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_home_command_does_not_close_the_conversation(self):
        import pipecat.frames.frames as fr
        from pipecat.observers.base_observer import BaseObserver
        for refused, closes in ((False, True), (True, False)):
            sent = []

            async def tell(message):
                sent.append(message)
            cls = compiled("SinaisDoSatelite", BaseObserver=BaseObserver, sm=sm, FramePushed=object, logger=logging,
                           FunctionCallInProgressFrame=fr.FunctionCallInProgressFrame, TranscriptionFrame=fr.TranscriptionFrame,
                           _QUADROS_FIM_DE_FERRAMENTA=(fr.FunctionCallResultFrame,), brain_wait=brain_wait, BotStoppedSpeakingFrame=fr.BotStoppedSpeakingFrame)
            o = cls(tell, sm.ContadorFerramentas(), lambda: refused)
            call = dict(function_name="intent__HassTurnOff", tool_call_id="1", arguments={})
            for frame in (fr.FunctionCallInProgressFrame(**call),
                          fr.FunctionCallResultFrame(result='{"result": {"ok": true}}', **call),  # only a success closes
                          fr.BotStoppedSpeakingFrame()):
                await o.on_push_frame(types.SimpleNamespace(first_push=True, frame=frame))
            self.assertEqual(sm.MSG_ENCERRAR_COMANDO_CASA in sent, closes)

    async def test_a_home_command_that_failed_does_not_close_the_conversation(self):
        import pipecat.frames.frames as fr
        from pipecat.observers.base_observer import BaseObserver
        for ok, error, closes in (("true", None, True), ("false", None, False), ("true", "boom", False),
                                  (None, None, False)):  # None: the call was cancelled
            sent = []

            async def tell(message):
                sent.append(message)
            cls = compiled("SinaisDoSatelite", BaseObserver=BaseObserver, sm=sm, FramePushed=object, logger=logging,
                           FunctionCallInProgressFrame=fr.FunctionCallInProgressFrame, TranscriptionFrame=fr.TranscriptionFrame,
                           _QUADROS_FIM_DE_FERRAMENTA=(fr.FunctionCallResultFrame, fr.FunctionCallCancelFrame),
                           brain_wait=brain_wait, BotStoppedSpeakingFrame=fr.BotStoppedSpeakingFrame)
            o = cls(tell, sm.ContadorFerramentas())
            call = dict(function_name="script__music_play", tool_call_id="1")
            for frame in (fr.FunctionCallInProgressFrame(arguments={}, **call),
                          fr.FunctionCallResultFrame(arguments={}, result='{"result": {"ok": %s}}' % ok, error=error, **call)
                          if ok else fr.FunctionCallCancelFrame(**call),
                          fr.BotStoppedSpeakingFrame()):
                await o.on_push_frame(types.SimpleNamespace(first_push=True, frame=frame))
            self.assertEqual(sm.MSG_ENCERRAR_COMANDO_CASA in sent, closes, (ok, error))
            self.assertEqual(sm.msg_command_failed(True) in sent, not closes, (ok, error))

    async def test_the_record_has_one_line_for_the_request_and_its_answer(self):
        import registro_conversas as rc
        import pipecat.frames.frames as fr
        from datetime import datetime
        from pipecat.observers.base_observer import BaseObserver
        lines = []
        cls = compiled("RegistroObserver", BaseObserver=BaseObserver, rc=rc, FramePushed=object, brain_wait=brain_wait,
                       TTSTextFrame=fr.TTSTextFrame, FunctionCallInProgressFrame=fr.FunctionCallInProgressFrame,
                       TranscriptionFrame=fr.TranscriptionFrame, BotStoppedSpeakingFrame=fr.BotStoppedSpeakingFrame,
                       datetime=datetime, json=json, logger=logging, GRAVADOR=types.SimpleNamespace(enviar=lines.append))

        class Turns:
            def __init__(self):
                self.seen = []

            def usuario(self, text, t):
                self.seen.append(text)

            def ela(self, text):
                self.seen.append(text)

            def ferramenta(self, *a):
                self.seen.append(a[0])

            def ela_parou(self, t):
                line, self.seen = self.seen, []
                return line
        o = cls(Turns())

        def spoken(text, wait):
            f = fr.TTSTextFrame(text, aggregated_by="sentence")
            if wait:
                f.wait_sentence = True
            pairs = []
            for kind in (fr.BotStartedSpeakingFrame, fr.BotStoppedSpeakingFrame):
                a, b = kind(), kind()
                a.broadcast_sibling_id, b.broadcast_sibling_id = b.id, a.id
                pairs += [a, b]
            return [f] + pairs
        for f in [fr.TranscriptionFrame("pergunta", "u", "t"),
                  fr.FunctionCallInProgressFrame(function_name="perguntar_ao_cerebro", tool_call_id="1", arguments={}),
                  *spoken(brain_wait.NOTICES[0][1], True), *spoken("resposta", False)]:
            await o.on_push_frame(types.SimpleNamespace(first_push=True, frame=f))
        self.assertEqual(lines, [["pergunta", "perguntar_ao_cerebro", "resposta"]])

    async def test_a_ready_sentence_has_the_frames_of_her_speech(self):
        import pipecat.frames.frames as fr
        from pipecat.processors.frame_processor import FrameDirection
        from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame
        say = compiled("dizer", "SegurarFalaDepoisDoVolume", FrameDirection=FrameDirection, _quadros=fr,
                       TTSTextFrame=fr.TTSTextFrame, TTSStoppedFrame=fr.TTSStoppedFrame, brain_wait=brain_wait,
                       sm=sm, RTVIServerMessageFrame=RTVIServerMessageFrame)
        out = []

        async def push(frame, direction):
            self.assertEqual(direction, FrameDirection.DOWNSTREAM)
            out.append(frame)
        pcm = bytes(brain_wait.CHUNK_BYTES * 2 + 10)
        await say(types.SimpleNamespace(push_frame=push), "Só um momento.", pcm)
        self.assertEqual(out.pop(0).data, {"evento": "wait_sentence"})  # before any sound
        self.assertTrue(brain_wait.Sentence().owns(out[1]))
        self.assertEqual([type(f).__name__ for f in out],
                         ["TTSStartedFrame", "TTSTextFrame"] + ["TTSAudioRawFrame"] * 3 + ["TTSStoppedFrame"])
        self.assertEqual(out[1].text, "Só um momento.")
        self.assertIs(out[1].append_to_context, False)
        self.assertEqual(b"".join(f.audio for f in out[2:5]), pcm)
        self.assertEqual({(f.sample_rate, f.num_channels) for f in out[2:5]}, {(24000, 1)})


if __name__ == "__main__":
    unittest.main()
