"""Direção aprendida do feixe de escuta (spec tv-proof). python3 -m unittest -q test_escuta"""
import json
import os
import tempfile
import unittest

import escuta

AGORA = 1_000_000.0
DIA = 86400.0


def _grava(caminho, linhas):
    with open(caminho, "w") as f:
        for t, graus, feixe in linhas:
            f.write(json.dumps({"t": t, "deg": graus, "beam": feixe}) + "\n")


class TestRegistrar(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.p = os.path.join(self._dir.name, "escuta_direcoes.ndjson")

    def tearDown(self):
        self._dir.cleanup()

    def test_appends_line_with_beam(self):
        escuta.registrar(self.p, 178.04, "auto", AGORA)
        with open(self.p) as f:
            r = json.loads(f.read().splitlines()[0])
        self.assertEqual(r, {"t": AGORA, "deg": 178.0, "beam": "auto"})

    def test_prunes_beyond_7_days(self):
        _grava(self.p, [(AGORA - 8 * DIA, 10.0, "auto"), (AGORA - 1 * DIA, 20.0, "listen")])
        escuta.registrar(self.p, 30.0, "listen", AGORA)
        with open(self.p) as f:
            linhas = [json.loads(x) for x in f.read().splitlines()]
        self.assertEqual([r["deg"] for r in linhas], [20.0, 30.0])

    def test_no_tmp_file_left(self):
        escuta.registrar(self.p, 5.0, "auto", AGORA)
        self.assertFalse(os.path.exists(self.p + ".tmp"))


class TestRobustez(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.p = os.path.join(self._dir.name, "escuta_direcoes.ndjson")

    def tearDown(self):
        self._dir.cleanup()

    def test_nan_and_inf_lines_are_ignored_not_fatal(self):
        linhas = [(AGORA - 60, 178.0, "auto")] * 12
        with open(self.p, "w") as f:
            for t, g, b in linhas:
                f.write(json.dumps({"t": t, "deg": g, "beam": b}) + "\n")
            f.write('{"t": ' + str(AGORA - 60) + ', "deg": NaN, "beam": "auto"}\n')
            f.write('{"t": NaN, "deg": 100.0, "beam": "listen"}\n')
            f.write('{"t": ' + str(AGORA - 60) + ', "deg": Infinity, "beam": "listen"}\n')
        r = escuta.aprender(self.p, AGORA)
        self.assertEqual(r["samples"], 12)
        self.assertEqual(r["by_beam"], {"auto": 12, "listen": 0})
        self.assertAlmostEqual(r["theta_deg"], 175.0, delta=5.0)

    def test_registrar_ignores_non_finite_without_raise(self):
        escuta.registrar(self.p, float("nan"), "auto", AGORA)
        escuta.registrar(self.p, 10.0, "auto", float("inf"))
        self.assertFalse(os.path.exists(self.p))

    def test_expands_user_and_creates_parent_dir(self):
        antigo = os.environ.get("HOME")
        os.environ["HOME"] = self._dir.name
        try:
            escuta.registrar("~/satelite/estado/escuta_direcoes.ndjson", 42.0, "listen", AGORA)
        finally:
            if antigo is None:
                del os.environ["HOME"]
            else:
                os.environ["HOME"] = antigo
        destino = os.path.join(self._dir.name, "satelite", "estado", "escuta_direcoes.ndjson")
        self.assertTrue(os.path.exists(destino))
        self.assertEqual(escuta.aprender(destino, AGORA)["by_beam"], {"auto": 0, "listen": 1})


class TestAprender(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.p = os.path.join(self._dir.name, "escuta_direcoes.ndjson")

    def tearDown(self):
        self._dir.cleanup()

    def test_missing_file_is_empty(self):
        r = escuta.aprender(self.p, AGORA)
        self.assertIsNone(r["theta_deg"])
        self.assertEqual(r["samples"], 0)
        self.assertEqual(r["sectors"], [0] * 12)
        self.assertEqual(r["by_beam"], {"auto": 0, "listen": 0})
        self.assertIsNone(r["second_cluster_deg"])

    def test_needs_10_samples(self):
        _grava(self.p, [(AGORA - 60, 178.0, "auto")] * 9)
        r = escuta.aprender(self.p, AGORA)
        self.assertIsNone(r["theta_deg"])
        self.assertEqual(r["samples"], 9)

    def test_ten_samples_learn(self):
        _grava(self.p, [(AGORA - 60, 178.0, "auto")] * 10)
        r = escuta.aprender(self.p, AGORA)
        self.assertAlmostEqual(r["theta_deg"], 175.0, delta=5.0)

    def test_mode_handles_wraparound(self):
        _grava(self.p, [(AGORA - 60, g, "auto") for g in (355.0, 358.0, 2.0, 5.0)] * 3)
        r = escuta.aprender(self.p, AGORA)
        self.assertIsNotNone(r["theta_deg"])
        dif = min(r["theta_deg"], 360 - r["theta_deg"])
        self.assertLessEqual(dif, 10.0)

    def test_second_cluster_reported(self):
        _grava(self.p, [(AGORA - 60, 178.0, "auto")] * 12 + [(AGORA - 60, 250.0, "listen")] * 5)
        r = escuta.aprender(self.p, AGORA)
        self.assertAlmostEqual(r["theta_deg"], 175.0, delta=5.0)
        self.assertAlmostEqual(r["second_cluster_deg"], 250.0, delta=5.0)

    def test_second_cluster_needs_25_percent(self):
        _grava(self.p, [(AGORA - 60, 178.0, "auto")] * 15 + [(AGORA - 60, 250.0, "listen")] * 3)
        r = escuta.aprender(self.p, AGORA)
        self.assertIsNone(r["second_cluster_deg"])

    def test_counts_beams_sectors_and_window(self):
        _grava(self.p, [
            (AGORA - 60, 10.0, "auto"),
            (AGORA - 60, 100.0, "listen"),
            (AGORA - 60, 200.0, "listen"),
            (AGORA - 8 * DIA, 300.0, "auto"),  # fora da janela de 7 dias
        ])
        r = escuta.aprender(self.p, AGORA)
        self.assertEqual(r["samples"], 3)
        self.assertEqual(r["by_beam"], {"auto": 1, "listen": 2})
        self.assertEqual(r["sectors"][0], 1)   # 10 deg
        self.assertEqual(r["sectors"][3], 1)   # 100 deg
        self.assertEqual(r["sectors"][6], 1)   # 200 deg
        self.assertEqual(sum(r["sectors"]), 3)


class TestMoveu(unittest.TestCase):
    def test_moved_over_20_degrees(self):
        self.assertTrue(escuta.moveu(178, 200))
        self.assertFalse(escuta.moveu(178, 195))

    def test_wraparound_distance(self):
        self.assertTrue(escuta.moveu(355, 20))    # 25 graus
        self.assertFalse(escuta.moveu(355, 15))  # exatamente 20 graus: não passa


if __name__ == "__main__":
    unittest.main()
