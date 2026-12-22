"""Texts whose exact words were measured with the voice model, or accepted by the owner without a measurement.

A small change in one of them made her silent in up to 37% of the tries (15/10/2026). When this test fails, restore the
text. To keep the new words, measure them (a paid run needs the owner's OK) or get the owner's decision, and write that
in `measured_texts.json` with the new sha256 that the failure prints."""
import hashlib
import json
import os
import unittest

import satelite_modo as sm

RECORD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "measured_texts.json")


def texts():
    out = {f"opening.{kind}": sm.mensagem_de_abertura("TEXT", None, kind)["content"] for kind in sm.MOTIVO_DA_ENTREGA}
    for name in ("arroz", None):
        timer = {"nome": name, "duracao_s": 600}
        out["opening.timer" if name else "opening.timer_no_name"] = sm.mensagem_de_abertura(None, timer)["content"]
    return out


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class TestMeasuredTexts(unittest.TestCase):
    maxDiff = None

    def test_the_words_are_the_ones_on_record(self):
        with open(RECORD, encoding="utf-8") as f:
            record = json.load(f)
        self.assertEqual(sorted(record), sorted(texts()), "each text needs a record, and each record a text")
        for name, text in texts().items():
            with self.subTest(name):
                self.assertTrue(record[name]["evidence"].strip())
                self.assertEqual(sha(text), record[name]["sha256"], f"{name} changed. New sha256: {sha(text)}\n{text}")


if __name__ == "__main__":
    unittest.main()
