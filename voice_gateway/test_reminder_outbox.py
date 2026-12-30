import asyncio
import json
import os
import tempfile
import unittest

import reminder_outbox as ro


class Outbox(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.sent, self.down, self.clock = os.path.join(folder.name, "o.json"), [], True, [1_800_000_000.0]

    def box(self):
        async def send(text):
            if self.down:
                raise RuntimeError("no network")
            self.sent.append(text)
        return ro.Outbox(self.path, send, now=lambda: self.clock[0], retry_s=0.01)

    async def test_the_text_goes_out_when_telegram_is_back_also_after_a_restart(self):
        self.box().add("pagar o imposto")
        await asyncio.sleep(0.05)
        self.assertEqual(self.sent, [])
        self.down = False
        again = self.box()
        again.start()
        await asyncio.sleep(0.05)
        self.assertEqual(self.sent[:1], ["Lembrete de 15/01 às 05:00, que não saiu na hora: pagar o imposto"])
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), [])

    async def test_the_order_is_kept_and_an_old_text_is_dropped(self):
        box = self.box()
        box.add("a")
        self.clock[0] += ro.KEEP_S + 1
        box.add("b")
        box.add("c")
        self.down = False
        await box.flush()
        self.assertEqual([text[-1] for text in self.sent], ["b", "c"])

    async def test_a_broken_file_is_an_empty_one(self):
        for bad in ("{", "{}", '[1, {"text": 1}]'):
            with open(self.path, "w", encoding="utf-8") as fh:
                fh.write(bad)
            box = self.box()
            box.start()
            await box.flush()
        self.assertEqual(self.sent, [])

    def test_which_runs_were_not_delivered(self):
        run = {"action": "finished", "status": "ok", "summary": "x", "deliveryStatus": "unknown", "deliveryError": "Network"}
        self.assertTrue(ro.not_delivered(run))
        for good in ({**run, "deliveryStatus": "delivered"}, {**run, "deliveryError": None}, {**run, "summary": ""},
                     {**run, "status": "error"}, None):
            self.assertFalse(ro.not_delivered(good), good)

    async def test_a_disk_error_does_not_stop_the_reminder(self):
        ro.Outbox("/proc/none/o.json", None).add("x")


class Wiring(unittest.TestCase):
    """bot.py is read, not imported: it needs the whole voice program."""

    def test_the_route_keeps_what_telegram_did_not_take(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py"), encoding="utf-8") as fh:
            source = fh.read()
        route = source.split('@app.post("/reminder")', 1)[1].split("@app.", 1)[0]
        self.assertIn("cc.failed_reminder(evento) if pedido is None else None", route)
        self.assertEqual(route.count("REMINDER_OUTBOX.add("), 2)
        self.assertIn("REMINDER_OUTBOX.start()", source)
        self.assertIn("    registrar_reminder_outbox(app_do_runner)\n", source)
